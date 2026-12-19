"""Control the local platform from run.sh and the macOS application.

No HTTP control endpoints. Status can only open the loopback URL of this checkout.
Keep this module standard-library only so a clean checkout can bootstrap itself.
"""

from __future__ import annotations

import contextlib
import fcntl
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

from log import receipt_text
from process_identity import process_identity

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT.parent / "run.sh"
PYTHON = ".venv/bin/python"
LOGS = {"api": "api.log", "worker": "worker.log", "launcher": "launcher.log"}
COMMAND = re.compile(
    r"^(?:/\S*/|\.venv/bin/)?[Pp]ython(?:[0-9.]+)?\s+-m uvicorn main:app --host (\S+) --port (\d+)(?:\s|$)"
)


class Problem(RuntimeError):
    pass


class Instance(NamedTuple):
    pid: int
    birth: str
    host: str
    port: int

    @property
    def local(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "localhost") else self.host
        return f"http://{host}:{self.port}/"


def directories():
    state = Path(os.environ.get("FASTVIDEO_WORKER_STATE_DIR") or ROOT / "data")
    if not state.is_absolute():
        raise Problem("运行目录需要绝对路径")
    return state / "run", state / "logs"


def endpoint():
    host = os.environ.get("FASTVIDEO_HOST") or "127.0.0.1"
    raw = os.environ.get("FASTVIDEO_PORT") or "8000"
    if not re.fullmatch(r"[0-9]{1,5}", raw) or not 1 <= int(raw) <= 65535:
        raise Problem("端口应为 1 到 65535 的整数")
    if host != "localhost":
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            try:
                host = socket.gethostbyname(host)
            except OSError as exc:
                raise Problem("无法解析 FASTVIDEO_HOST") from exc
    return host, int(raw)


def process_cwd(pid):
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
            )
            return next(
                (
                    Path(row[1:]).resolve()
                    for row in out.stdout.splitlines()
                    if row.startswith("n/")
                ),
                None,
            )
        return Path(f"/proc/{pid}/cwd").resolve(strict=True)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    try:
        state = subprocess.run(
            ["ps", "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return not state.stdout.strip().startswith("Z")
    except (OSError, subprocess.SubprocessError):
        return True


def registration(run):
    """Legacy run.sh used a plain PID. Check the command and canonical cwd even then."""
    pidfile = run / "api.pid"
    stamp = run / "api.birth"
    if pidfile.is_symlink() or stamp.is_symlink():
        raise Problem("服务登记路径异常，已停止操作")
    try:
        record = pidfile.read_text().strip()
    except FileNotFoundError:
        return None
    if not re.fullmatch(r"[1-9][0-9]{0,9}", record) or not 1 < int(record) < 2**31:
        raise Problem("服务 PID 登记异常，请先检查运行目录")
    pid = int(record)
    if not alive(pid):
        return None
    identity = process_identity(pid)
    command = identity[1].removeprefix(f"{ROOT}/") if identity else ""
    match = COMMAND.match(command)
    if not identity or not match or process_cwd(pid) != ROOT:
        raise Problem(f"PID {pid} 的命令或目录与本项目不符，未操作该进程")
    birth = identity[0]
    if stamp.exists():
        expected = stamp.read_text().strip()
        if expected != f"{pid} {birth}":
            raise Problem(f"PID {pid} 启动时间与登记不一致，未操作该进程")
    host, port = match.groups()
    return Instance(pid, birth, host, int(port))


def _write(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(value + "\n")
    os.replace(f.name, path)


def register(run, pid):
    identity = process_identity(pid)
    if not identity:
        raise Problem("无法核验新服务的启动时间")
    _write(run / "api.birth", f"{pid} {identity[0]}")
    _write(run / "api.pid", str(pid))


def healthy(instance):
    """Bypass browser proxy settings. Never follow a redirect or accept an arbitrary HTTP 200."""
    target = "127.0.0.1" if instance.host in ("localhost", "0.0.0.0") else instance.host
    con = http.client.HTTPConnection(target, instance.port, timeout=1.2)
    try:
        con.request("GET", "/api/health", headers={"Connection": "close"})
        reply = con.getresponse()
        if reply.status != 200:
            return False
        data = json.loads(reply.read(4097))
        return (
            isinstance(data, dict)
            and data.get("ok") is True
            and type(data.get("project_count")) is int
        )
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        con.close()


def check_port(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as exc:
            raise Problem(f"端口 {port} 已被占用或地址不可用，未操作其他服务") from exc


def lan_addresses(instance):
    if instance.host == "localhost" or instance.host.startswith("127."):
        return []
    if instance.host != "0.0.0.0":
        return [instance.local]
    if sys.platform != "darwin":
        return []
    try:
        out = subprocess.run(
            ["/sbin/ifconfig", "-a"], capture_output=True, text=True, timeout=2, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return []
    addresses = []
    physical = False
    for line in out.stdout.splitlines():
        if line and not line[0].isspace():
            physical = bool(re.match(r"^(?:en|bridge)\d+:", line)) and "UP" in line
        if physical and line.strip().startswith("inet "):
            addr = ipaddress.IPv4Address(line.split()[1])
            if (
                addr.is_private
                and not addr.is_loopback
                and not addr.is_link_local
                and not addr.is_unspecified
            ):
                addresses.append(f"http://{addr}:{instance.port}/")
    return list(dict.fromkeys(addresses))


def describe(instance, ready):
    return dict(
        state="running" if ready else "starting",
        pid=instance.pid,
        host=instance.host,
        port=instance.port,
        url=instance.local if ready else "",
        lan=lan_addresses(instance) if ready else [],
        message="服务已就绪" if ready else "进程已登记，等待健康检查",
    )


def read_log(folder, key):
    if key not in LOGS:
        raise Problem("请选择平台、Worker 或启动日志")
    path = folder / LOGS[key]
    if path.is_symlink():
        raise Problem("日志路径异常")
    try:
        with path.open("rb") as f:
            offset = max(f.seek(0, 2) - 32768, 0)
            f.seek(offset)
            rows = f.read(32768).decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return ""
    if offset:
        rows = rows[1:]

    def clean(line):
        if re.search(
            r"初始口令是|初始密码|(?i:authorization|cookie|password|api[_-]?key|token|secret)\s*[:=]",
            line,
        ):
            return "[已隐藏含凭据的日志行]"
        return receipt_text(re.sub(r"(\S+)\?[^\s]+", r"\1?…", line))

    return "\n".join(clean(row) for row in rows[-100:])[-24000:]


@contextlib.contextmanager
def locked(folder):
    path = folder / "platform.lock"
    if path.is_symlink():
        raise Problem("运行锁路径异常")
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Problem("已有启停操作正在进行，请稍后刷新") from exc
        yield


def stop(run):
    current = registration(run)
    if current:
        if registration(run) != current:
            raise Problem("服务登记已变化，请刷新后重试")
        try:
            os.kill(current.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 30
        while alive(current.pid):
            if time.monotonic() >= deadline:
                raise Problem("API 尚未退出，已保留登记并取消后续启动")
            time.sleep(0.15)
    if registration(run) is not None:
        raise Problem("发现另一实例，取消后续操作")
    for name in ("api.pid", "api.birth"):
        (run / name).unlink(missing_ok=True)
    result = subprocess.run(
        ["/bin/bash", str(SCRIPT), "_stop-workers"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if result.returncode:
        raise Problem("Worker 没有完全停止，取消后续启动。" + receipt_text(result.stdout[-360:]))
    return dict(state="stopped", message="已停止 API 和 Worker")


def _command(host, port, extra):
    return [PYTHON, "-m", "uvicorn", "main:app", "--host", host, "--port", str(port), *extra]


def launch(run, logs, host, port):
    check_port(host, port)
    with (logs / "launcher.log").open("ab") as boot:
        boot.write(
            time.strftime("\n[%Y-%m-%d %H:%M:%S] ").encode() + f"启动 {host}:{port}\n".encode()
        )
        boot.flush()
        prepared = subprocess.run(
            ["/bin/bash", str(SCRIPT), "_prepare"],
            cwd=ROOT,
            stdout=boot,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if prepared.returncode:
            raise Problem("准备运行环境失败，请查看启动日志")
    env = dict(os.environ)
    env["FASTVIDEO_AUTO_START_WORKER"] = env.get("FASTVIDEO_AUTO_START_WORKER") or "1"
    with (logs / "api.log").open("ab") as stream:
        child = subprocess.Popen(
            _command(host, port, []),
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    try:
        register(run, child.pid)
    except (OSError, Problem):
        if child.poll() is None:
            child.terminate()
        raise
    return child


def operate(command, extra):
    run, logs = directories()
    if command == "logs":
        return dict(state="logs", message=read_log(logs, extra[0] if len(extra) == 1 else ""))
    if command != "foreground" and extra:
        raise Problem("启停命令使用 FASTVIDEO_HOST 和 FASTVIDEO_PORT 指定监听地址和端口")
    if command == "status":
        current = registration(run)
        if current:
            return describe(current, healthy(current))
        host, port = endpoint()
        check_port(host, port)
        return dict(state="stopped", message="平台已停止", host=host, port=port)
    if command not in ("start", "stop", "restart", "foreground"):
        raise Problem("未知操作")
    run.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    with locked(run):
        if command == "stop":
            return stop(run)
        if command == "foreground":
            # Keep the registered endpoint equal to uvicorn's actual flags.
            import argparse

            parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
            parser.add_argument("--host")
            parser.add_argument("--port")
            args, extra = parser.parse_known_args(extra)
            if args.host is not None:
                os.environ["FASTVIDEO_HOST"] = args.host
            if args.port is not None:
                os.environ["FASTVIDEO_PORT"] = args.port
        host, port = endpoint()
        if command == "restart":
            stop(run)
        current = registration(run)
        if command == "foreground":
            if current:
                raise Problem(f"API 已经在跑（PID {current.pid}），要重启请先 ./run.sh stop")
            check_port(host, port)
            register(run, os.getpid())
            print(f"→ http://{host}:{port}（日志位于 {logs / 'api.log'}）", flush=True)
            os.execv(PYTHON, _command(host, port, extra))
        child = None if current else launch(run, logs, host, port)
        deadline = time.monotonic() + 60
        while True:
            if child and child.poll() is not None:
                raise Problem("API 启动时退出，请查看平台日志")
            instance = registration(run)
            if (
                not instance
                or (child and instance.pid != child.pid)
                or (current and instance != current)
            ):
                raise Problem("启动过程中服务登记发生变化，请刷新状态")
            if healthy(instance):
                result = describe(instance, True)
                result["message"] = "已连接正在运行的平台" if current else "启动成功"
                return result
            if time.monotonic() >= deadline:
                raise Problem("等待就绪超时，未自动打开网页。请查看日志并刷新")
            time.sleep(0.35)


def main(argv):
    machine = bool(argv and argv[0] == "control")
    if machine:
        argv = argv[1:]
    command = argv[0] if argv else "status"
    try:
        if machine and command == "foreground":
            raise Problem("面板仅支持后台启动")
        result = operate(command, argv[1:])
    except (OSError, ValueError, Problem, subprocess.SubprocessError) as exc:
        result = dict(state="error", message=receipt_text(str(exc)))
    with contextlib.suppress(Problem):
        result["logDir"] = str(directories()[1])
    if machine:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(result["message"], result.get("url", ""))
    return int(result["state"] == "error")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
