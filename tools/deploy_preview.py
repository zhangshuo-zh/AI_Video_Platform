"""本机可信预览助手。只从已安装副本调用，调用方持有维护锁及预览 BASE/lock。"""

from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile


_SEAL = "initial-state.json"
_CORE = {"initialized", "lease", "server.log", "stop"}
_NAVIGATION = {
    "session": ("token_hash", "user_id", "created_at", "expires_at", "last_seen_at"),
    "user_context": ("user_id", "project_id", "episode_id", "updated_at"),
}


def _check(condition, reason):
    if not condition:
        raise RuntimeError("保留预览：" + reason)


def _node(path, device, directory=False):
    st = path.lstat()
    _check(
        st.st_dev == device
        and st.st_uid == os.getuid()
        and (
            stat.S_ISDIR(st.st_mode)
            if directory
            else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
        ),
        "目录、文件归属或链接异常",
    )
    return st


def _root(path):
    _check(
        re.fullmatch("[0-9a-f]{24}", path.name) and path.resolve() == path,
        "实例地址不符",
    )
    device = path.parent.lstat().st_dev
    for item in (path.parent, path):
        _check(not _node(item, device, True).st_mode & 0o077, "实例目录权限异常")
    return device


def _read(path, device, maximum=8192):
    st = _node(path, device)
    _check(st.st_size <= maximum, "预览文件超出检查范围")
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as f:
        _check(os.path.samestat(st, os.fstat(f.fileno())), "文件发生变化")
        data = f.read(maximum + 1)
        _check(len(data) == st.st_size, "文件大小变化")
        return data


def _info(path, branch, device):
    names = set(os.listdir(path))
    _check("KEEP" not in names, "存在 KEEP 标记")
    _check(
        names <= _CORE | {"data", "instance.json", "entry.html", "browser", _SEAL},
        "实例目录含未知文件",
    )
    if "browser" in names:
        _node(path / "browser", device, True)
        _check(
            not os.path.lexists(path / "browser/SingletonLock"),
            "请先关闭独立预览浏览器",
        )
    info = json.loads(_read(path / "instance.json", device))
    _check(
        set(info) == {"branch", "port", "mode", "label", "token", "run"}
        and info["branch"] == branch
        and info["mode"] in ("demo", "empty")
        and type(info["port"]) is int
        and 8101 <= info["port"] <= 8999
        and re.fullmatch("[0-9a-f]{32}", info["run"])
        and re.fullmatch("[a-zA-Z0-9_-]{43}", info["token"])
        and _read(path / "initialized", device).decode() == info["mode"],
        "归属、模式或登记异常，快照不自动清理",
    )
    _check(
        _read(path / "stop", device) in (b"", info["run"].encode())
        and not _read(path / "lease", device),
        "停机或租约文件异常",
    )
    if "entry.html" in names:
        url = f"http://127.0.0.1:{info['port']}/__preview/open#{info['token']}"
        expected = (
            '<!DOCTYPE html><meta charset="utf-8"><script>location.replace('
            + json.dumps(url)
            + ")</script>"
        )
        _check(_read(path / "entry.html", device) == expected.encode(), "入口页有变动")
    return info


def _database(path):
    # 只在 WAL 为空时读取主库，禁止 SQLite 在预览目录中创建或更改日志。
    digest = hashlib.sha256()

    def add(item):
        digest.update(repr(item).encode() + b"\n")

    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        _check(
            db.execute("PRAGMA quick_check(1)").fetchall() == [("ok",)], "数据库异常"
        )
        for row in db.execute("SELECT * FROM sqlite_schema ORDER BY rowid"):
            add(row)
        tables = db.execute("PRAGMA main.table_list").fetchall()
        _check(tables, "无法确认数据表清单")
        for _, name, kind, *_ in sorted(tables):
            if kind == "view" or name == "sqlite_schema":
                continue
            _check(
                kind == "table" and re.fullmatch("[a-zA-Z0-9_]+", name), "未知数据表"
            )
            rows = db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')
            columns = tuple(column[0] for column in rows.description)
            # 只在列清单完全匹配时略过技术表，避免后续新业务字段被忽略。
            if _NAVIGATION.get(name) == columns[1:]:
                continue
            add(name)
            for row in rows:
                # 启动时 INSERT OR IGNORE 内置模板会推进自增序列。
                # 模板本身和其他表的序列仍逐项比较。
                if (
                    name == "sqlite_sequence"
                    and columns[1:] == ("name", "seq")
                    and row[1] == "pipeline_template"
                ):
                    row = row[:2]
                if name == "project" and "last_opened_at" in columns:
                    i = columns.index("last_opened_at")
                    row = row[:i] + row[i + 1 :]
                add(row)
    return digest.hexdigest()


def _walk(folder, device):
    _node(folder, device, True)
    for child in sorted(folder.iterdir()):
        directory = stat.S_ISDIR(child.lstat().st_mode)
        st = _node(child, device, directory)
        yield child, st
        if directory:
            yield from _walk(child, device)


def _state(path, info, device):
    data = path / "data"
    db = data / "platform.db"
    files: dict[str, object] = {}
    for child, st in _walk(data, device):
        name = str(child.relative_to(data))
        if stat.S_ISDIR(st.st_mode):
            files[name] = None
        elif name == "platform.db-wal":
            _check(not st.st_size, "数据库预写日志未清空")
        elif name == "platform.db-shm":
            # 本机 SQLite 在关闭最后一个连接后仍可能保留 WAL 索引。
            header = _read(child, device, 32768)
            _check(
                len(header) == 32768
                and int.from_bytes(header[:4], "little") == 3007000
                and header[:48] == header[48:96],
                "数据库共享索引异常",
            )
        elif child != db:
            files[name] = hashlib.sha256(_read(child, device, 8 * 1024**2)).hexdigest()
    _check(0 < _node(db, device).st_size <= 64 * 1024**2, "数据库大小异常")
    files[db.name] = _database(db)
    return dict(
        version=1,
        instance=path.name,
        mode=info["mode"],
        branch=info["branch"],
        label=info["label"],
        device=device,
        directory=path.stat().st_ino,
        controls={name: _node(path / name, device).st_ino for name in _CORE},
        files=files,
    )


def seal(path, info):
    """仅首次启动、健康检查成功且未开放浏览器入口时调用，既有实例不补记。"""
    if info["mode"] == "snapshot":
        return
    device = _root(path)
    _check(_info(path, info["branch"], device) == info, "初次登记不匹配")
    state = _state(path, info, device)
    data = path / "data"
    _check(
        set(os.listdir(data))
        <= {"platform.db", "platform.db-wal", "platform.db-shm", "files", "workspace"}
        and not (data / "files").is_file()
        and (not (data / "files").exists() or not any((data / "files").iterdir())),
        "首次初始化含意外数据",
    )
    with os.fdopen(
        os.open(path / _SEAL, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as f:
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())


def _lsof(*args):
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-F", "pfnT", *args],
        capture_output=True,
        timeout=15,
    )
    # macOS 的 +D 即使找到了匹配项也可能返回 1。必须正向看到指定的租约文件。
    _check(
        result.returncode in (0, 1) and not result.stderr and result.stdout,
        "无法确认占用情况",
    )
    return result.stdout.decode().splitlines()


def _idle(path, info, lease=None):
    records = _lsof("+D", str(path))
    if lease is not None:
        _check(
            records == [f"p{os.getpid()}", f"f{lease.fileno()}", f"n{path}/lease"],
            "预览文件仍被占用",
        )
        return
    net = _lsof("-iTCP:" + str(info["port"]))
    pids = [s for s in net if s.startswith("p")]
    _check(
        len(pids) == 1
        and [s for s in records if s.startswith("p")] == pids
        and f"n{path}/lease" in records
        and [s for s in net if s.startswith("n")] == [f"n127.0.0.1:{info['port']}"]
        and [s for s in net if s.startswith("TST=")] == ["TST=LISTEN"]
        and [s for s in net if s.startswith("TQR=")] == ["TQR=0"],
        "预览有活动连接、其他占用或监听身份不符",
    )


def _verify(path, branch, state):
    device = _root(path)
    info = _info(path, branch, device)
    _check(_SEAL in os.listdir(path), "缺少首次启动基线")
    saved = json.loads(_read(path / _SEAL, device, 512 * 1024))
    _check(
        (state is None or saved == state) and _state(path, info, device) == saved,
        "实例、文稿、素材或业务数据已变化",
    )
    if (path / "browser").exists():
        # 整个浏览器目录都会移至私有归档，递归检查归属和链接，不读取浏览记录。
        for _ in _walk(path / "browser", device):
            pass
    return info, saved


def _archive(path, state):
    archive = path.parent.with_name(path.parent.name + "-retired")
    archive.mkdir(mode=0o700, exist_ok=True)
    _check(
        not _node(archive, state["device"], True).st_mode & 0o077
        and shutil.rmtree.avoids_symlink_attacks,
        "归档目录或清理能力异常",
    )
    return archive


def _retire(path, state, info, lease):
    # 先改名移出活跃实例集合，失败时留下隔离现场。浏览器中可能有未提交的草稿。
    target = Path(tempfile.mkdtemp(prefix=path.name + "-", dir=_archive(path, state)))
    pending = target / path.name
    path.rename(pending)
    try:
        _idle(pending, info, lease)
        _check(
            _verify(pending, state["branch"], state)[0] == info,
            "移动期间预览登记发生变化",
        )
    except Exception:
        if not os.path.lexists(path):
            pending.rename(path)
            target.rmdir()
        raise
    browser = target / "browser"
    if (pending / "browser").exists():
        (pending / "browser").rename(browser)
    shutil.rmtree(pending)
    if browser.exists():
        return browser
    target.rmdir()
    return None


@contextmanager
def guard(path, branch, manager):
    """入口参数由已校验的任务元数据生成。完成 Git 清理后在 with 内显式调用回调。"""
    _check(
        path.parent == manager["BASE"]
        and path.resolve() == path
        and re.fullmatch("[0-9a-f]{24}", path.name),
        "非当前预览根",
    )
    try:
        path.lstat()
    except FileNotFoundError:
        yield lambda: None
        return

    info, state = _verify(path, branch, None)
    _archive(path, state)
    if manager["busy"](path):
        _check(manager["ready"](info), "无法确认当前运行实例")
        _idle(path, info)
        _check(
            _verify(path, branch, state)[0] == info and manager["ready"](info),
            "停止前预览发生变化",
        )
        _idle(path, info)
        manager["stop"](path, info)

    with os.fdopen(
        os.open(path / "lease", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def confirm():
            _archive(path, state)
            _idle(path, info, lease)
            _check(
                _verify(path, branch, state)[0] == info
                and os.fstat(lease.fileno()).st_ino == state["controls"]["lease"],
                "预览登记或租约发生变化",
            )

        def finish():
            _check(not lease.closed, "已离开清理保护范围")
            confirm()
            return _retire(path, state, info, lease)

        confirm()
        yield finish
