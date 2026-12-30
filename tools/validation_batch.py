"""Local development checks and explicit handoffs. Never issue release evidence."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def require(ok, why):
    if not ok:
        raise SystemExit(why)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def read(path):
    st = path.lstat()
    require(
        path.is_file()
        and path.resolve() == path
        and st.st_uid == os.getuid()
        and not st.st_mode & 0o077
        and st.st_nlink == 1,
        "专项记录不安全",
    )
    return json.loads(path.read_text())


def instance(folder):
    st = folder.stat()
    return [str(folder), st.st_dev, st.st_ino, getattr(st, "st_birthtime", None)]


def command(flow, action, args):
    here, branch, meta = flow["context"]()
    git = flow["git"]

    def g(*a):
        return git(*a, cwd=here)

    require(
        g("config", "--get", "core.hooksPath") == str(flow["HOOKS"]), "任务钩子异常"
    )
    state = flow["RELEASE"]["STATE"] / "development"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        state.resolve() == state
        and state.stat().st_uid == os.getuid()
        and not state.stat().st_mode & 0o077,
        "专项目录不安全",
    )

    def current():
        require(
            flow["context"]() == (here, branch, meta)
            and g("config", "--get", "core.hooksPath") == str(flow["HOOKS"]),
            "任务或钩子变化",
        )
        require(
            not any(
                os.path.lexists(meta / name)
                for name in (
                    "MERGE_HEAD",
                    "rebase-merge",
                    "rebase-apply",
                    "CHERRY_PICK_HEAD",
                    "REVERT_HEAD",
                    "index.lock",
                    "locked",
                    "BISECT_START",
                    "sequencer",
                )
            ),
            "任务有锁或 Git 操作进行中",
        )
        require(
            not g("diff", "--name-only", "-z")
            and not g("ls-files", "--others", "--exclude-standard", "-z"),
            "请先核对并精确暂存改动",
        )
        return [branch, instance(meta), g("rev-parse", "HEAD"), g("write-tree")]

    with (meta / "avp-test.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        base = flow["latest"]("origin")
        ident = current()
        _, _, head, tree = ident
        g("merge-base", "--is-ancestor", base, head)
        key = flow["code_key"](tree, base)

        def unchanged():
            require(
                flow["latest"]("origin") == base
                and flow["code_key"](tree, base) == key
                and current() == ident,
                "任务、基线或环境已变化，请重新核实",
            )

        if action == "batch":
            require(
                head == base and tree == g("rev-parse", base + "^{tree}"),
                "仅在最新主线的干净新任务整合",
            )
            return combine(flow, state, args, base, here, unchanged)
        g("diff", "--check", base, tree)
        names = g("diff", "--no-renames", "--name-only", "-z", base, tree).split(chr(0))
        require(any(names), "没有暂存或已提交的任务改动")
        flow["safe_paths"](names)
        require(
            action in ("focus", "handoff")
            and args.groups
            and all(k in flow["SUITE"]["FOCUS_GROUPS"] for k in args.groups),
            "专项参数异常",
        )
        if action == "handoff":
            require(head == base, "已提交任务请保留历史，使用常规合并")
        groups = sorted(set(args.groups))
        receipt = dict(version=1, source=ident, key=key, groups=groups)
        for group in groups:
            match = dict(source=ident, key=key, group=group)
            path = state / ("focus-" + digest([ident[:2], group]) + ".json")
            if (
                not getattr(args, "fresh", False)
                and path.is_file()
                and read(path).get("match") == match
            ):
                print("复用专项", group, tree)
                continue
            if path.exists():
                read(path)
                path.unlink()
            result = flow["SUITE"]["focus"](here, tree, group)
            require(
                flow["code_key"](tree, base) == key and current() == ident,
                "专项期间任务或环境变化",
            )
            flow["write_json"](path, dict(match=match, result=result, time=time.time()))
            print("专项通过", group, tree)
        unchanged()
        if action == "handoff":
            token = digest(receipt)
            flow["write_json"](state / (token + ".json"), receipt)
            print("交接编号", token)
        print("仅供开发，不构成完整验收或发布授权")


def combine(flow, state, args, base, here, unchanged):
    ids = args.ids
    require(len(ids) >= 2 and len(set(ids)) == len(ids), "至少两个不同的交接编号")
    git = flow["git"]

    def source(token):
        require(re.fullmatch("[0-9a-f]{64}", token), "交接编号格式错误")
        data = read(state / (token + ".json"))
        require(digest(data) == token and data["version"] == 1, "交接记录已变化")
        branch, meta_id, head, tree = data["source"]
        flow["topic"](branch)
        flow["oid"](tree)
        p = flow["TASKS"] / branch.replace("/", "--")
        require(
            p != here
            and p.resolve() == p
            and head == base
            and data["key"] == flow["code_key"](tree, base),
            "来源任务、基线或环境已变化",
        )

        # Read other sessions without taking their index locks or writing their files.
        def s(*a):
            return git("--no-optional-locks", *a, cwd=p)

        meta = Path(s("rev-parse", "--absolute-git-dir"))
        require(
            meta.parent == flow["ROOT"] / ".git/worktrees"
            and meta.resolve() == meta
            and instance(meta) == meta_id
            and s("branch", "--show-current") == branch
            and s("rev-parse", "HEAD") == base
            and not s("diff", "--cached", "--name-only", "-z", tree)
            and not s("diff", "--name-only", "-z")
            and not s("ls-files", "--others", "--exclude-standard", "-z")
            and not any(
                os.path.lexists(meta / x)
                for x in (
                    "index.lock",
                    "MERGE_HEAD",
                    "locked",
                    "rebase-merge",
                    "rebase-apply",
                    "sequencer",
                    "CHERRY_PICK_HEAD",
                    "REVERT_HEAD",
                    "BISECT_START",
                )
            ),
            "来源任务发生变化，请重新交接",
        )
        for group in data["groups"]:
            stamp = read(
                state / ("focus-" + digest([data["source"][:2], group]) + ".json")
            )
            require(
                stamp["match"]
                == dict(source=data["source"], key=data["key"], group=group),
                "专项记录失效",
            )
        return data

    receipts = [source(i) for i in ids]

    def raw(*a, **kw):
        return subprocess.run(
            [flow["GIT"], "--no-replace-objects", *a],
            cwd=here,
            env=flow["ENV"],
            check=True,
            stdout=subprocess.PIPE,
            timeout=180,
            **kw,
        ).stdout

    touched = set()
    paths = set()
    patches = []
    for data in receipts:
        branch, _, _, tree = data["source"]
        names = set(
            git("diff", "--name-only", "--no-renames", "-z", base, tree)
            .strip(chr(0))
            .split(chr(0))
        )
        flow["safe_paths"](names)
        folded = {n.casefold() for n in names}
        require(
            all(names)
            and len(names) == len(folded)
            and not touched.intersection(folded),
            "来源文件重叠，请单独复核冲突",
        )
        touched.update(folded)
        paths.update(names)
        for n in names:
            # git apply alone can overwrite ignored files on some configurations.
            if not git("ls-tree", "-z", base, "--", ":(literal)" + n):
                require(not os.path.lexists(here / n), "新增路径已有本地数据")
        patches.append(
            raw(
                "diff",
                "--binary",
                "--full-index",
                "--no-textconv",
                "--no-ext-diff",
                "--no-renames",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                base,
                tree,
            )
        )
        print("来源", branch, tree, data["groups"], len(names), "文件")
    patch = b"".join(patches)
    raw("apply", "--index", "--check", "--whitespace=error", input=patch)
    if not args.apply:
        print("仅预检，整合目录未改动")
        return
    require([source(i) for i in ids] == receipts, "来源已变化")
    unchanged()
    require([source(i) for i in ids] == receipts, "来源已变化")
    require(
        git("rev-parse", "HEAD", cwd=here) == base
        and git("write-tree", cwd=here) == git("rev-parse", base + "^{tree}")
        and flow["context"]()[0] == here
        and git("branch", "--show-current", cwd=here).replace("/", "--") == here.name,
        "整合任务已变化",
    )
    raw("apply", "--index", "--whitespace=error", input=patch)
    tree = git("write-tree", cwd=here)
    actual = set(
        git("diff", "--name-only", "--no-renames", "-z", base, tree)
        .strip(chr(0))
        .split(chr(0))
    )
    require(
        actual == paths
        and git("rev-parse", "HEAD", cwd=here) == base
        and git("branch", "--show-current", cwd=here).replace("/", "--") == here.name,
        "整合范围变化，请保留现场",
    )
    for data in receipts:
        src = data["source"][-1]
        names = (
            git("diff", "--no-renames", "--name-only", "-z", base, src)
            .strip(chr(0))
            .split(chr(0))
        )
        require(
            not git(
                "diff",
                "--name-only",
                "-z",
                src,
                tree,
                "--",
                *(":(literal)" + n for n in names),
            ),
            "整合差异异常，保留现场",
        )
    flow["write_json"](
        state / ("batch-" + digest([str(here), ids, tree]) + ".json"),
        dict(ids=ids, base=base, tree=tree, target=str(here)),
    )
    print("整合已暂存", tree, "请复审并执行完整 test 及受影响专项。来源任务未清理。")
