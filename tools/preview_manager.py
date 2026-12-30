"""Local-only, task-scoped macOS preview supervisor. Never import task code here."""

import argparse
from contextlib import nullcontext
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import runpy
import shutil
import socket
import subprocess
import time

LIB = Path(__file__).resolve().parent
BASE = Path.home() / ".local/state/avp-previews"
HOST = "127.0.0.1"


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def folder(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.stat()
    require(
        path.resolve() == path
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077,
        "预览目录权限或路径异常",
    )
    return path


def task_id(here, branch, meta):
    stat = meta.stat()
    key = [str(here), branch, str(meta), stat.st_dev, stat.st_ino, stat.st_birthtime]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:24]


def reserve(port):
    require(port is None or 8101 <= port <= 8999, "仅可指定 8101–8999")
    for candidate in [port] if port else range(8101, 9000):
        sock = socket.socket()
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((HOST, candidate))
            sock.listen(128)
            return sock
        except OSError:
            sock.close()
    raise SystemExit("预览端口已占用，请换端口")


def profile(python, app, data, control, source):
    # Only the short-lived importer sees the selected offline input.
    def rule(kind, path):
        return f"({kind} {json.dumps(str(path), ensure_ascii=False)})"

    readable = [
        "/usr",
        "/System",
        "/opt/homebrew",
        "/private/etc",
        "/private/var/db",
        python.resolve().parents[1],
        python.parents[1],
        app,
        LIB,
        data,
    ]
    read = [rule("subpath", p) for p in readable]
    read += [
        rule("literal", p)
        for p in ("/", "/dev/null", "/dev/random", "/dev/urandom", control)
    ]
    if source:
        read.append(rule("literal", source))
        for name in ("files", "workspace"):
            path = source.parent / name
            if path.is_dir() and path.resolve() == path:
                read.append(rule("subpath", path))
    return f"""(version 1)
(deny default)
(allow file-read-metadata sysctl-read)
(allow file-read* {" ".join(read)})
(allow file-write* {rule("subpath", data)} (literal "/dev/null"))
(allow process-fork)
(allow process-exec {rule("literal", python.resolve())} {rule("subpath", Path("/opt/homebrew/bin/git").resolve().parents[1])})
(allow network-inbound (local ip "localhost:*"))
"""


def environment(data):
    env = dict(
        HOME=str(data),
        TMPDIR=str(data),
        LANG="en_US.UTF-8",
        PATH="/opt/homebrew/bin:/usr/bin:/bin",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        FASTVIDEO_ALLOW_MOCK="1",
        FASTVIDEO_TEST_SKIP_ENV="1",
        FASTVIDEO_AUTO_START_WORKER="0",
        FASTVIDEO_ADMIN_PASSWORD=secrets.token_urlsafe(32),
    )
    for name, child in {
        "DB": "platform.db",
        "FILES": "files",
        "WORKSPACE": "workspace",
        "JOBS": "jobs",
        "WORKER_STATE_DIR": "worker",
        "SHOT_DETAIL_DIR": "shot_qc",
    }.items():
        env["FASTVIDEO_" + name] = str(data / child)
    return env


def busy(path):
    with (path / "lease").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True


def ready(info):
    conn = http.client.HTTPConnection(HOST, info["port"], timeout=0.6)
    try:
        conn.request("GET", "/__preview/health")
        response = conn.getresponse()
        return (
            response.status == 200
            and response.getheader("X-Preview-Run") == info["run"]
        )
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def status(path, info):
    state = (
        ("ready" if ready(info) else "starting/unhealthy") if busy(path) else "stopped"
    )
    return dict(
        task=info["branch"],
        label=info["label"],
        mode=info["mode"],
        url=f"http://{HOST}:{info['port']}/",
        state=state,
        id=path.name,
    )


def stop(path, info):
    if busy(path):
        (path / "stop").write_text(info["run"])
        for _ in range(160):
            if not busy(path):
                return
            time.sleep(0.1)
        raise SystemExit("预览仍在退出，保留现场；不会按 PID 强停")


def entry_page(path, info):
    require(busy(path) and ready(info), "预览未就绪")
    entry = path / "entry.html"
    url = f"http://{HOST}:{info['port']}/__preview/open#{info['token']}"
    entry.write_text(
        '<!DOCTYPE html><meta charset="utf-8"><script>location.replace('
        + json.dumps(url)
        + ")</script>"
    )
    return entry


def launch(path, info):
    entry = entry_page(path, info)
    browser = folder(path / "browser")
    subprocess.run(
        [
            "/usr/bin/open",
            "-na",
            "Google Chrome",
            "--args",
            "--user-data-dir=" + str(browser),
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-background-networking",
            entry.as_uri(),
        ],
        check=True,
    )


def snapshot_id(source, root, tasks):
    require(
        source.is_absolute()
        and source.resolve() == source
        and source.is_file()
        and source.suffix in (".db", ".sqlite", ".sqlite3"),
        "请选择绝对路径的离线数据库",
    )
    for parent in source.parents:
        require(
            not any(parent.samefile(protected) for protected in (root, BASE, tasks)),
            "禁止读取正式平台、任务或预览数据目录",
        )
    st = source.stat()
    require(st.st_nlink == 1 and st.st_uid == os.getuid(), "快照必须独立且属于本人")
    for suffix in ("-wal", "-journal"):
        side = Path(str(source) + suffix)
        require(
            not side.is_symlink() and not (side.exists() and side.stat().st_size),
            "快照有活动日志",
        )
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def start(root, here, path, info, source, port, write_json, reserved=None):
    python = root / "app/backend/.venv/bin/python"
    app = here / "app"
    require(
        app.resolve() == app and (app / "backend").resolve() == app / "backend",
        "任务路径含链接",
    )
    data = folder(path / "data")
    db = data / "platform.db"
    require(not db.is_symlink(), "不允许数据库链接")
    require(
        db.exists() == (path / "initialized").exists(),
        "预览数据库不完整，请检查后 clean",
    )
    ctl = path / "stop"
    ctl.write_text("")
    with (
        nullcontext(reserved) if reserved else reserve(port) as sock,
        (path / "lease").open("a") as lease,
        (path / "server.log").open("ab") as log,
    ):
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info.update(
            run=secrets.token_hex(16),
            port=sock.getsockname()[1],
            token=secrets.token_urlsafe(32),
        )

        def child(kind, snapshot=None):
            policy = profile(python, app, data, ctl, snapshot)
            return [
                "/usr/bin/sandbox-exec",
                "-p",
                policy,
                str(python),
                "-IB",
                str(LIB / "preview_runtime.py"),
                kind,
                str(app),
                str(ctl),
            ]

        env = environment(data)
        kwargs = dict(cwd=data, env=env, stdout=log, stderr=log)
        fresh = not db.exists()
        if fresh:
            require(
                not (path / "instance.json").exists(), "缺失已登记的数据库，不自动覆盖"
            )
            require(not any(data.iterdir()), "上次初始化未完成，请检查日志后 clean")
            before = snapshot_id(source, root, here.parent) if source else None
            init = subprocess.run(
                child("init", source),
                input=json.dumps(
                    dict(mode=info["mode"], source=str(source) if source else None)
                ).encode(),
                timeout=120,
                **kwargs,
            )
            require(init.returncode == 0 and db.is_file(), f"初始化失败，见 {log.name}")
            if source:
                require(
                    before == snapshot_id(source, root, here.parent),
                    "导入期间快照发生变化，请 clean",
                )
            (path / "initialized").write_text(info["mode"])
        require(
            (path / "initialized").read_text() == info["mode"],
            "数据模式不符，请检查后 clean",
        )
        write_json(path / "instance.json", info)
        process = subprocess.Popen(
            child("serve"),
            stdin=subprocess.PIPE,
            start_new_session=True,
            pass_fds=(lease.fileno(), sock.fileno()),
            **kwargs,
        )
        assert process.stdin is not None
        process.stdin.write(
            json.dumps(dict(info, fd=sock.fileno(), lease=lease.fileno())).encode()
        )
        process.stdin.close()
    for _ in range(200):
        if process.poll() is not None:
            break
        if busy(path) and ready(info):
            if fresh and info["mode"] in ("demo", "empty"):
                try:
                    runpy.run_path(str(LIB / "deploy_preview.py"))["seal"](path, info)
                except (Exception, SystemExit) as exc:
                    print("首次预览基线缺失，将保留现场", type(exc).__name__)
            return
        time.sleep(0.1)
    stop(path, info)
    raise SystemExit(f"预览启动失败，见 {path / 'server.log'}")


def run(root, context, write_json, argv):
    os.umask(0o077)
    p = argparse.ArgumentParser(prog="avp-flow serve", allow_abbrev=False)
    commands = p.add_subparsers(dest="action", required=True)
    for name in ("list", "status", "open", "stop", "clean"):
        commands.add_parser(name)
    for name in ("start", "restart"):
        sub = commands.add_parser(name)
        sub.add_argument("--no-open", action="store_true")
        sub.add_argument("--port", type=int)
        if name == "start":
            sub.add_argument("--mode", choices=["demo", "empty", "snapshot"])
            sub.add_argument("--snapshot", type=Path)
            sub.add_argument("--label")
    args = p.parse_args(argv)
    folder(BASE)
    with (BASE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "list":
            for f in sorted(BASE.glob("*/instance.json")):
                if re.fullmatch("[0-9a-f]{24}", f.parent.name) and f.resolve() == f:
                    print(
                        json.dumps(
                            status(f.parent, json.loads(f.read_text())),
                            ensure_ascii=False,
                        )
                    )
            return
        here, branch, meta = context()
        path = BASE / task_id(here, branch, meta)
        require(path.resolve() == path, "实例目录含链接")
        if not path.exists() and args.action != "start":
            print("未创建预览")
            return
        folder(path)
        for item in (
            "lease",
            "stop",
            "server.log",
            "instance.json",
            "entry.html",
            "initialized",
        ):
            f = path / item
            require(
                not f.is_symlink()
                and (not f.exists() or (f.is_file() and f.stat().st_nlink == 1)),
                "预览控制文件异常",
            )
        record = path / "instance.json"
        info = json.loads(record.read_text()) if record.exists() else None
        if info:
            require(
                info["branch"] == branch
                and type(info["port"]) is int
                and 8101 <= info["port"] <= 8999,
                "预览归属或端口不符",
            )
        if args.action == "clean":
            require(not busy(path), "请先 stop")
            require(
                not os.path.lexists(path / "browser/SingletonLock"),
                "请先关闭独立预览浏览器",
            )
            shutil.rmtree(path)
            print("仅已清理当前任务的预览数据")
            return
        if args.action != "stop":
            marker = path / "initialized"
            db = path / "data/platform.db"
            require(
                (not info and not marker.exists() and not os.path.lexists(db))
                or (
                    info
                    and marker.is_file()
                    and db.is_file()
                    and not db.is_symlink()
                    and marker.read_text() == info["mode"]
                    and info["mode"] in ("demo", "snapshot", "empty")
                ),
                "预览数据和模式登记不匹配，禁止启动，请核实后 clean",
            )
        source = None
        if not info:
            require(args.action == "start", "没有可恢复的预览，请先 start")
            mode = args.mode or "demo"
            source = args.snapshot
            require(
                (mode == "snapshot") == bool(source),
                "snapshot 需指定 --snapshot 离线数据库",
            )
            label = args.label or branch
            require(0 < len(label) <= 80 and label.isprintable(), "预览名称无效")
            info = dict(branch=branch, mode=mode, label=label)
        elif args.action == "start":
            require(
                not args.snapshot
                and args.mode in (None, info["mode"])
                and args.label in (None, info["label"])
                and args.port in (None, info["port"]),
                "已有实例，切换数据需先 stop、clean",
            )
        if args.action in ("stop", "restart"):
            port_change = args.action == "restart" and args.port not in (
                None,
                info["port"],
            )
            with reserve(args.port) if port_change else nullcontext() as reserved:
                stop(path, info)
                (path / "entry.html").unlink(missing_ok=True)
                if args.action == "restart":
                    start(
                        root, here, path, info, None, info["port"], write_json, reserved
                    )
        if args.action == "start" and not busy(path):
            if source:
                snapshot_id(source, root, here.parent)
            start(
                root,
                here,
                path,
                info,
                source,
                args.port if args.port is not None else info.get("port"),
                write_json,
            )
        print(json.dumps(status(path, info), ensure_ascii=False))
        if args.action == "open" or (
            args.action in ("start", "restart") and not args.no_open
        ):
            launch(path, info)
