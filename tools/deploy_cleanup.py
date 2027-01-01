"""Retire only the registered publisher after verified local maintenance.

This is a library installed with the trusted owner tools. No command line, no
discovery by ancestry, and no access to the publisher's code as executable code.
"""

from contextlib import contextmanager
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess


class Hold(RuntimeError):
    """Retain a task when any safety predicate is unknown."""


def check(ok, reason):
    if not ok:
        raise Hold(reason)


def private(path):
    st = path.lstat()
    check(
        path.resolve(strict=True) == path
        and stat.S_ISREG(st.st_mode)
        and st.st_uid == os.getuid()
        and st.st_nlink == 1
        and not st.st_mode & 0o077,
        "记录路径、权限或文件类型异常",
    )
    return json.loads(path.read_text())


def stamp(path):
    s = path.lstat()
    return [s.st_dev, s.st_ino, getattr(s, "st_birthtime", None)]


def idle(path):
    proc = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-Fp", "+D", str(path)],
        cwd=path.parent,
        capture_output=True,
        timeout=30,
    )
    check(
        proc.returncode == 1 and not proc.stdout and not proc.stderr,
        "任务被进程占用或无法确认空闲",
    )


# Only ordinary CPython import caches can accompany a published source file.
# Narrower than Git's ignore rules. Never load a .pyc or import a task module.
CACHE = re.compile(
    r"((?:app/backend|tools)/(?:[a-zA-Z_]\w*/)*)__pycache__/([a-zA-Z_]\w*)\.cpython-[0-9]+\.pyc",
    re.ASCII,
)


def cache_inventory(path, rows):
    result = {}
    checked = set()
    total = 0
    for row in rows:
        name = row[3:]
        if not row.startswith("!! ") or not CACHE.fullmatch(name):
            continue
        file = path / name
        directory = file.parent
        check(len(result) < 2048 and "__pycache__" not in Path(name).parts[:-2],
              "缓存数量或层级异常")
        check(file.resolve(strict=True) == file, "缓存路径含链接")
        for node in (directory, file):
            info = node.lstat()
            check(
                info.st_uid == os.getuid() and info.st_dev == path.stat().st_dev
                and not info.st_mode & 0o022,
                "缓存归属或权限异常",
            )
            checked.add(str(node))
        st = file.lstat()
        total += st.st_size
        check(
            stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and not st.st_mode & 0o111
            and 16 < st.st_size <= 8 * 1024**2 and total <= 64 * 1024**2,
            "缓存类型或大小异常",
        )
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
            check(os.path.samestat(st, os.fstat(src.fileno())), "缓存文件已变化")
            buf = src.read(st.st_size + 1)
        check(len(buf) == st.st_size, "缓存长度变化")
        result[name] = [
            stamp(directory), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns,
            st.st_size, hashlib.sha256(buf).hexdigest(),
        ]
    # The macOS system Python lacks os.listxattr. Only the OS provenance
    # marker is routine. Preserve tags, resource forks and other extra data.
    nodes = sorted(checked)
    for i in range(0, len(nodes), 128):
        group = nodes[i:i + 128]
        attrs = subprocess.run(
            ["/usr/bin/xattr", "-v", "-s", *group], capture_output=True, text=True, timeout=10,
        )
        check(
            attrs.returncode == 0 and not attrs.stderr
            and set(attrs.stdout.splitlines()) <= {p + ": com.apple.provenance" for p in group},
            "缓存含附加数据或无法核验",
        )
    return result


# Runs only in the verified interpreter, with no task or site imports.
# Compile the published bytes using their pre-move filename, but never execute them.
_REBUILD = """
import base64, hashlib, importlib.util, json, sys
from importlib._bootstrap_external import _code_to_timestamp_pyc

def rebuild(filename, payload, mtime):
    raw = base64.b64decode(payload, validate=True)
    code = compile(raw, filename, 'exec', dont_inherit=True)
    content = _code_to_timestamp_pyc(code, mtime, len(raw))
    return [importlib.util.cache_from_source(filename), hashlib.sha256(content).hexdigest()]

print(json.dumps([rebuild(*item) for item in json.load(sys.stdin)]))
"""


def verify_bytecode(python, original, sources, inventory):
    inputs, expected = [], []
    for name, entry in sorted(inventory.items()):
        folder, stem = CACHE.fullmatch(name).groups()
        source = folder + stem + ".py"
        check(source in sources, "缓存无对应的已发布源码")
        payload, mtime = sources[source]
        inputs.append([str(original / source), payload, mtime])
        expected.append([str(original / name), entry[-1]])
    proc = subprocess.run(
        [str(python), "-ISB", "-c", _REBUILD], cwd=python.parent,
        env={"PATH": "/usr/bin:/bin"}, input=json.dumps(inputs), text=True,
        capture_output=True, timeout=45,
    )
    check(
        proc.returncode == 0 and json.loads(proc.stdout) == expected,
        "无法按已发布源码逐字节复现 Python 缓存",
    )


def exact(path, listing, inventory):
    """Compare real disk contents, independent of timestamps and Git filters."""
    pending = {}
    for item in listing.split("\0"):
        if not item:
            continue
        attrs, name = item.split("\t", 1)
        mode, kind, digest = attrs.split()
        check(
            mode in ("100644", "100755") and kind == "blob",
            "不自动处理特殊文件或子模块",
        )
        pending[name] = (mode, digest)

    check(not pending.keys() & inventory.keys(), "缓存与已跟踪文件冲突")
    required = {
        folder + stem + ".py"
        for folder, stem in (CACHE.fullmatch(name).groups() for name in inventory)
    }
    check(len(required) == len(inventory), "同一源码对应多个缓存")
    source_bytes = 0
    sources = {}
    remaining = set(inventory)

    def fail(err):
        raise err

    for base, dirs, files in os.walk(path, onerror=fail):
        folder = Path(base)
        check(
            not any((folder / d).is_symlink() or (folder / d).is_mount() for d in dirs),
            "存在链接或挂载目录",
        )
        check(dirs or files, "存在额外空目录")
        for name in files:
            f = folder / name
            if f == path / ".git":
                continue
            rel = f.relative_to(path).as_posix()
            st = f.lstat()
            if rel in remaining:
                check(
                    stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                    and inventory[rel][:-1] == [
                        stamp(folder), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns,
                        st.st_size,
                    ],
                    "缓存文件已变化",
                )
                remaining.remove(rel)
                continue
            check(
                rel in pending and stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
                "存在未登记文件、链接或特殊文件",
            )
            mode, expected = pending.pop(rel)
            digest = hashlib.sha1(f"blob {st.st_size}\0".encode())
            with f.open("rb") as src:
                if rel in required:
                    source_bytes += st.st_size
                    check(st.st_size <= 8 * 1024**2 and source_bytes <= 64 * 1024**2,
                          "待核验源码过大")
                    content = src.read(st.st_size + 1)
                    check(len(content) == st.st_size, "源码长度变化")
                    digest.update(content)
                    sources[rel] = (base64.b64encode(content).decode("ascii"), int(st.st_mtime))
                else:
                    for part in iter(lambda: src.read(1024 * 1024), b""):
                        digest.update(part)
            check(
                digest.hexdigest() == expected
                and bool(st.st_mode & stat.S_IXUSR) == (mode == "100755"),
                "工作树实际内容与目标提交不同",
            )
    check(not pending and not remaining, "工作树文件不完整")
    return sources


@contextmanager
def lock(path):
    check(not path.is_symlink(), "锁路径异常")
    with path.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Task:
    def __init__(self, flow, head):
        self.flow = flow
        self.head = flow["oid"](head)
        self.root = flow["ROOT"]
        self.git = flow["git"]
        self.release = flow["RELEASE"]
        self.lib = flow["LIB"]
        self.folder = self.release["STATE"] / "published-tasks" / self.head
        self.review = runpy.run_path(str(self.lib.parents[1] / "bin/dev-review"))
        self.manager = runpy.run_path(str(self.lib / "preview_manager.py"))

    def identity(self, path, branch):
        self.flow["topic"](branch)
        check(path == self.flow["TASKS"] / branch.replace("/", "--"), "任务路径异常")
        info, head, _, _ = self.review["register"](path)
        check(
            info["branch"] == branch and head == self.head, "当前任务提交或分支已变化"
        )
        record = self.review["STATE"] / (
            self.review["digest"](info["instance"]) + ".json"
        )
        meta = Path(info["instance"][1])
        check(
            meta.parent == self.root / ".git/worktrees" and meta.resolve() == meta,
            "不是主仓独立工作树",
        )
        evidence = private(meta / "avp-reviewed.json")
        tested = private(meta / "avp-tested.json")
        check(
            evidence["head"] == self.head
            and evidence["key"] == tested["key"]
            and tested["key"]["tree"] == self.git("rev-parse", self.head + "^{tree}"),
            "任务验收证据已变化",
        )
        data = dict(
            head=self.head,
            branch=branch,
            registration=private(record),
            directory=stamp(path),
            metadata=stamp(meta),
            preview=self.manager["task_id"](path, branch, meta),
            tested=tested,
            reviewed=evidence,
        )
        return data, meta, record

    def remember(self, path, branch, base):
        data, _, _ = self.identity(path, branch)
        check(data["tested"]["key"]["base"] == base, "发布基线不一致")
        check(self.folder.resolve() == self.folder, "发布记录目录异常")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        try:
            data["bytecode"] = cache_inventory(path, self.status(path))
        except Exception:
            # A failed inventory must never erase the original publisher binding.
            data["bytecode"] = None
            print("登记时缓存未通过核验，保留本次任务")
        self.flow["write_json"](self.folder / "receipt.json", data)
        print("已登记本次发布任务", branch, self.head)

    def synced(self, previous):
        check(
            self.release["original_ready"]() == self.head
            and self.git("rev-parse", "origin/main") == self.head
            and self.git("ls-remote", "--heads", "origin", "refs/heads/main").split()
            == [self.head, "refs/heads/main"],
            "本机或主仓版本已变化",
        )
        endpoint = self.release["idle"]()
        check(previous != self.head, "未发生本次更新")
        logs = self.release["STATE"] / "deploy"
        for file in sorted(logs.glob("*.json"), reverse=True):
            if (
                file.stat().st_mtime_ns
                < (self.folder / "receipt.json").stat().st_mtime_ns
            ):
                continue
            data = private(file)
            if data.get("verified") == self.head and data.get("previous") == previous:
                backup = Path(data["backup"])
                check(
                    data["endpoint"] == list(endpoint)
                    and backup.parent == self.release["STATE"] / "backups"
                    and backup.resolve() == backup
                    and backup.is_file()
                    and backup.stat().st_size,
                    "服务或备份与复验记录不符",
                )
                return
        raise Hold("缺少匹配的本机复验记录")

    def status(self, path):
        status = self.git(
            "status", "--porcelain", "-z", "--ignored", "--untracked-files=all",
            "--ignore-submodules=none", cwd=path,
        )
        return [row for row in status.split("\0") if row]

    def check_status(self, path, inventory):
        rows = self.status(path)
        check(sorted(rows) == sorted("!! " + name for name in inventory),
              "存在未提交、未跟踪或未登记的忽略文件")
        check(cache_inventory(path, rows) == inventory, "缓存清单或内容变化")

    def inspected(self, path, branch, meta, inventory, tested):
        ref = "refs/heads/" + branch
        rows = self.git("worktree", "list", "--porcelain", "-z").split("\0\0")
        matches = [
            r.split("\0")
            for r in rows
            if "branch " + ref in r.split("\0")
            or "worktree " + str(path) in r.split("\0")
        ]
        check(
            matches
            == [["worktree " + str(path), "HEAD " + self.head, "branch " + ref]],
            "任务有锁或分支登记不唯一",
        )
        allowed = {
            "HEAD",
            "ORIG_HEAD",
            "COMMIT_EDITMSG",
            "commondir",
            "gitdir",
            "index",
            "logs",
            "logs/HEAD",
            "refs",
            "codex-archive.config",
            "avp-guard.inc",
            "avp-test.lock",
            "avp-reviewed.json",
            "avp-tested.json",
        }
        for entry in meta.iterdir():
            check(
                entry.name in allowed and not entry.is_symlink(),
                "任务有额外元数据、锁或未完成操作",
            )
            if entry.name in ("refs", "logs"):
                check(
                    all(
                        entry.name == "logs"
                        and f.name == "HEAD"
                        and f.is_file()
                        and not f.is_symlink()
                        for f in entry.iterdir()
                    ),
                    "任务有私有引用或其他日志",
                )
            else:
                check(entry.is_file(), "任务元数据类型异常")
        check(
            not self.git(
                "for-each-ref",
                "refs/worktree",
                "refs/rewritten",
                "refs/bisect",
                cwd=path,
            ),
            "任务含私有引用",
        )
        check(
            self.git(
                "for-each-ref",
                "--format=%(refname) %(objectname) %(symref)%(upstream)",
                ref,
            ).strip()
            == ref + " " + self.head,
            "任务分支或跟踪关系异常",
        )
        check(
            self.git("rev-parse", "--absolute-git-dir", cwd=path) == str(meta)
            and self.git("rev-parse", "HEAD", cwd=path) == self.head,
            "工作树登记已变化",
        )
        self.check_status(path, inventory)
        check(
            all(
                row.startswith("H ")
                for row in self.git("ls-files", "-v", "-z", cwd=path).split("\0")
                if row
            ),
            "存在跳过检查的文件",
        )
        check(
            not self.git("diff", "--cached", "--name-only", "-z", self.head, cwd=path),
            "暂存区发生变化",
        )
        listing = self.git("ls-tree", "-rz", self.head)
        sources = exact(path, listing, inventory)
        if inventory:
            python = self.flow["SUITE"]["PY"].resolve(strict=True)
            check(str(python) == tested["key"]["python"], "验收解释器已变化")
            verify_bytecode(python, self.flow["TASKS"] / branch.replace("/", "--"), sources, inventory)
            self.check_status(path, inventory)
            exact(path, listing, inventory)
        idle(path)

    def finish(self, previous):
        data = private(self.folder / "receipt.json")
        inventory = data.pop("bytecode", {})
        check(isinstance(inventory, dict), "登记时缓存核验失败")
        branch = data["branch"]
        self.flow["topic"](branch)
        path = self.flow["TASKS"] / branch.replace("/", "--")
        identity, meta, record = self.identity(path, branch)
        check(identity == data, "发布后工作树、会话或证据已变化")
        check(not (self.folder / "result.json").exists(), "此发布已处理")
        key = "includeIf.gitdir:" + str(meta) + ".path"
        include = str(meta / "avp-guard.inc")
        check(
            self.git("config", "--local", "--get-all", key) == include,
            "任务钩子规则不符",
        )
        base = self.manager["folder"](self.manager["BASE"])
        preview = runpy.run_path(str(self.lib / "deploy_preview.py"))
        with lock(meta / "avp-test.lock"), lock(base / "lock"):
            self.synced(previous)
            self.inspected(path, branch, meta, inventory, data["tested"])
            with preview["guard"](
                base / data["preview"], branch, self.manager
            ) as cleanup:
                self.synced(previous)
                check(self.identity(path, branch)[0] == data, "发布任务登记已变")
                self.inspected(path, branch, meta, inventory, data["tested"])
                self.remove(
                    path, branch, meta, record, key, include, data, cleanup, previous, inventory
                )

    def remove(self, path, branch, meta, record, key, include, data, cleanup, previous, inventory):
        # Move first into a private directory. Recheck after the move to catch
        # changes during preflight, including files that Git itself ignores.
        ref = "refs/heads/" + branch
        base = data["tested"]["key"]["base"]
        self.git("merge-base", "--is-ancestor", base, self.head)
        self.git(
            "bundle", "create", str(self.folder / "recovery.bundle"), ref, "^" + base
        )
        self.git("bundle", "verify", str(self.folder / "recovery.bundle"))
        check(
            self.git(
                "bundle", "list-heads", str(self.folder / "recovery.bundle")
            ).split()
            == [self.head, ref],
            "恢复包与任务不匹配",
        )
        self.synced(previous)
        moved = self.folder / "checkout"
        check(
            self.identity(path, branch)[0] == data and not os.path.lexists(moved),
            "任务登记或隔离位置已变化",
        )
        self.git("worktree", "move", str(path), str(moved))
        try:
            check(
                stamp(moved) == data["directory"] and stamp(meta) == data["metadata"],
                "实例变化",
            )
            self.inspected(moved, branch, meta, inventory, data["tested"])
            check(
                self.git("rev-parse", "HEAD") == self.head
                and not os.path.lexists(path),
                "主线或原路径发生变化",
            )
            self.git("worktree", "remove", str(moved))
        except (Exception, SystemExit):
            print("移除中断，核对原位置与隔离位置", path, moved)
            if (
                not os.path.lexists(path)
                and moved.is_dir()
                and not moved.is_symlink()
                and stamp(moved) == data["directory"]
                and stamp(meta) == data["metadata"]
            ):
                self.git("worktree", "move", str(moved), str(path))
            raise
        check(
            not os.path.lexists(moved)
            and not os.path.lexists(meta)
            and not os.path.lexists(path),
            "工作树移除未确认，保留分支",
        )
        check(
            not any(
                r == "branch " + ref
                for r in self.git("worktree", "list", "--porcelain", "-z").split("\0")
            ),
            "分支被其他工作树使用",
        )
        self.git("update-ref", "--no-deref", "-d", ref, self.head)
        self.git("config", "--local", "--fixed-value", "--unset", key, include)
        check(private(record) == data["registration"], "桌面登记已变化")
        record.unlink()
        retained = cleanup()
        self.flow["write_json"](
            self.folder / "result.json",
            dict(
                branch=branch,
                head=self.head,
                root=str(path),
                bytecode_files=len(inventory),
                bytecode_bytes=sum(item[-2] for item in inventory.values()),
                browser=str(retained) if retained else None,
            ),
        )
        print("本机复验后已清理", branch, path, "恢复记录", self.folder, flush=True)
        if retained:
            print("浏览器资料已隔离保留", retained)


def dispatch(flow, action, head, *args):
    """A cleanup failure must never retry or downgrade a successful release."""
    try:
        task = Task(flow, head)
        if action == "remember":
            task.remember(*args)
        elif action == "finish":
            task.finish(*args)
        else:
            raise Hold("未知清理阶段")
    except (Exception, SystemExit) as exc:
        reason = (
            str(exc)
            if isinstance(exc, (Hold, ValueError, RuntimeError, SystemExit))
            else type(exc).__name__
        )
        print("任务清理未完成，保留剩余现场，请核对发布记录：", reason, flush=True)
