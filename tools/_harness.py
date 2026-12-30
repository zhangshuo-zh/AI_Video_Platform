"""验收／取证脚本的公共底座：临时目录、空闲端口、静态服务、无头 Chrome、CDP。

为什么要有它：`tools/` 下十几个脚本各自抄过同一段「起临时库 + 起端口 +
起无头 Chrome + 等它 ready」。抄的代价不是多几行，而是三处会各自漂：
端口写死（8012 与 `production_scenario_check.py` 撞车）、Chrome 路径写死
macOS 的 `.app`（CI 的 ubuntu runner 直接跑不了）、临时目录写死
`/tmp/<name>`（容器里可能删不掉，本机重启后还留着上一轮的库）。

边界：这里只管「把进程／端口／浏览器准备好」，不碰任何业务断言。
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sqlite3
from contextlib import closing
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "app" / "backend"
FRONTEND = ROOT / "app" / "frontend"


def free_port() -> int:
    """让内核分配空闲端口：写死端口会撞上上一轮残留的服务或 Chrome。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def chrome_binary() -> str:
    """先认 CHROME_BIN，再看常见安装位置；找不到就明确说怎么办。"""
    env = os.environ.get("CHROME_BIN")
    if env:
        return env
    for path in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(path).exists():
            return path
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit("找不到 Chrome/Chromium；装一个，或用 CHROME_BIN 指向可执行文件")


# 共用归属登记与进程锁，永不凭名称猜测旧目录是否可删。
sys.path.insert(0, str(BACKEND))
try:
    import managed_storage
finally:
    sys.path.pop(0)
_TEMP_DIRS: list[managed_storage.TestRun] = []


def _cleanup_temp_dirs() -> None:
    while _TEMP_DIRS:
        _TEMP_DIRS.pop().finish(failed=getattr(sys, "last_exc", None) is not None)


atexit.register(_cleanup_temp_dirs)


def temp_dir(prefix: str = "fv-check-") -> Path:
    session = managed_storage.TestRun(prefix, os.environ.get("FASTVIDEO_CHECK_TMP"))
    _TEMP_DIRS.append(session)
    return session.path


def prune_temp_dirs(base: Path | str | None = None, *, keep_prefix: str = "",
                    dry_run: bool = False) -> tuple[int, int]:
    root = base or os.environ.get("FASTVIDEO_CHECK_TMP", ROOT / ".pytest-tmp")
    if not Path(root).is_dir():
        return 0, 0
    return managed_storage.reap(root, keep_prefix=keep_prefix, dry_run=dry_run)


class _StaticHandler(SimpleHTTPRequestHandler):
    # 浏览器并发取模块时复用回环连接，避免每个文件新开 TCP 连接造成随机重置。
    protocol_version = "HTTP/1.1"
    timeout = 30


def serve_static(root: Path = FRONTEND, port: int | None = None
                 ) -> tuple[ThreadingHTTPServer, int]:
    """起一个只读静态服务；返回 (httpd, port)，调用方负责 shutdown。"""
    port = port or free_port()
    handler = partial(_StaticHandler, directory=str(root))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, port


def launch_chrome(debug_port: int, profile: Path | None = None,
                  window: str = "1440,1000") -> subprocess.Popen:
    profile = profile or temp_dir("fv-chrome-")
    # Linux 桌面布局依赖鼠标与悬停能力。只在显式指定 Xvfb 的检查中使用窗口模式。
    display = ["--headless=new"]
    # 仅限本进程创建的临时验收配置，不让无头实例反复请求 macOS 登录钥匙串。
    if sys.platform == "darwin" and any(run.path == profile for run in _TEMP_DIRS):
        display.append("--use-mock-keychain")
    if os.environ.get("FASTVIDEO_CHECK_X11") == "1":
        if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
            raise RuntimeError("桌面检查需要 Linux X11 显示环境")
        display = ["--ozone-platform=x11"]
    return subprocess.Popen(
        [chrome_binary(), *display, "--disable-gpu", "--no-sandbox",
         "--no-first-run", "--no-default-browser-check",
         f"--user-data-dir={profile}", f"--remote-debugging-port={debug_port}",
         f"--window-size={window}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_http(url: str, timeout: float = 30.0, expect: int = 200) -> None:
    """轮询一个 HTTP 端点直到它给出 `expect`；超时就明确点名，不静默继续。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status == expect:
                    return
        except Exception:
            time.sleep(0.25)
    raise SystemExit(f"{url} 在 {timeout:.0f}s 内没起来")


def wait_cdp(debug_port: int, timeout: float = 30.0) -> str:
    """等 Chrome 的调试端口，返回第一个 page 的 WebSocket URL。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            data = json.loads(urllib.request.urlopen(
                f"http://127.0.0.1:{debug_port}/json", timeout=1).read())
            for tab in data:
                if tab.get("type") == "page":
                    return tab["webSocketDebuggerUrl"]
        except Exception:
            time.sleep(0.2)
    raise SystemExit(f"Chrome 调试端口 {debug_port} 没有可用页面")


def backend_python(backend: Path = BACKEND) -> Path:
    """后端该用哪个解释器：有 venv 用 venv，CI 的干净 runner 退回当前解释器。

    2026-11-09 体检：`start_service()` 里这段回退当初就是为了"写死 .venv/bin/python
    的脚本在 CI 里 FileNotFoundError"加的，但另有六个脚本（model_center_browser_check、
    production_browser_check、generate_scene_check、model_center_shots、
    production_scenario_check、production_shots）各自拼字符串起 uvicorn/worker，
    回退漏了它们。凡是要起后端进程的，都从这里取解释器，不要再拼 `.venv`。
    """
    venv = backend / ".venv" / "bin" / "python"
    return venv if venv.exists() else Path(sys.executable)


def start_service(port: int, python: Path | None = None,
                  backend: Path = BACKEND, *, frontend: Path | None = None) -> subprocess.Popen:
    """用后端自己的 venv 起 uvicorn；没有 venv（CI 的干净 runner）就退回当前解释器。

    原来写死 `.venv/bin/python`，CI 里 `pip install -r requirements.txt` 装的是
    系统解释器，于是三套浏览器验收永远进不了流水线。
    """
    if python is None:
        python = backend_python(backend)
    args = ["-m", "uvicorn", "main:app", "--host", "127.0.0.1",
            "--port", str(port), "--log-level", "warning"]
    if frontend is not None:
        # 只在测试子进程里切换静态资源目录，允许对临时前端副本验红。
        args = ["-c", (
            "import config, sys, uvicorn; from pathlib import Path; "
            "config.FRONTEND_DIR = Path(sys.argv[1]); "
            "uvicorn.run('main:app', host='127.0.0.1', port=int(sys.argv[2]), log_level='warning')"
        ), str(frontend.resolve(strict=True)), str(port)]
    return subprocess.Popen(
        [str(python), *args],
        cwd=str(backend), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)


def isolated_worker_env(root: Path) -> dict[str, str]:
    """守护策略、PID 和日志必须随验收库隔离，不能继承现役服务的启停开关。"""
    return {"FASTVIDEO_WORKER_STATE_DIR": str(root / "worker-state"),
            "FASTVIDEO_AUTO_START_WORKER": "0"}


def _copy_database(source: Path, dst: Path) -> None:
    """有事务日志时由 SQLite 读取一致快照。独立备份不在源目录创建辅助文件。"""
    source = source.resolve(strict=True)

    def standalone():
        return not any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))

    before = managed_storage.stamp(source.stat())
    frozen = standalone()
    uri = source.as_uri() + "?mode=ro" + ("&immutable=1" if frozen else "")
    # 独占创建，避免覆盖现有库或沿符号链接写入。
    with dst.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
    with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(dst)) as target:
        src.backup(target)
    if frozen and (not standalone() or before != managed_storage.stamp(source.stat())):
        raise RuntimeError("复制期间数据库发生变化，请重新获取快照")


def prepare_backend_db(dst: Path, backend: Path = BACKEND, *, copy_live: bool = True,
                       snapshot: Path | None = None) -> None:
    """优先复制显式快照，否则按 copy_live 选择现役库副本或空库。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(isolated_worker_env(dst.parent))
    live = snapshot if snapshot is not None else backend / "data" / "platform.db"
    use_live = snapshot is not None or (copy_live and live.exists())
    if use_live:
        _copy_database(live, dst)
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    from migrate import migrate
    migrate(verbose=False)
    if not use_live:
        from bootstrap import ensure_admin
        ensure_admin(verbose=False)


def stop(proc, grace: float = 5.0) -> None:
    """先 SIGTERM，等不到再 SIGKILL。所有脚本的 finally 都用这一个。"""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        proc.kill()


def _main(argv: list[str]) -> int:
    """`python tools/_harness.py --prune [--dry-run] [--keep PREFIX]`

    为什么收在这里：这些目录是这个模块建的，清理逻辑也该与它同住。
    另起一个 `clean_tmp.py` 会让"谁负责回收"变成两个人都不管的事。
    """
    if "--prune" not in argv:
        print("用法：python tools/_harness.py --prune [--dry-run] [--keep 前缀]")
        print("  仅回收 .pytest-tmp 下有归属记录、已过保留期且空闲的测试目录。")
        print("  当前进程建的目录由 atexit 自动删；这条只收历史遗留。")
        return 2
    dry = "--dry-run" in argv
    keep = ""
    if "--keep" in argv:
        idx = argv.index("--keep")
        if idx + 1 < len(argv):
            keep = argv[idx + 1]
    root = Path(os.environ.get("FASTVIDEO_CHECK_TMP", ROOT / ".pytest-tmp"))
    if not dry:
        # 先把自己这一轮会建的也登记上，免得 prune 时正连着别的东西
        _cleanup_temp_dirs()
    removed, freed = prune_temp_dirs(root, keep_prefix=keep, dry_run=dry)
    verb = "将删除" if dry else "已删除"
    print(f"{verb} {removed} 个临时目录，约 {freed} MB（{root}）"
          + (f"；保留前缀 {keep}*" if keep else ""))
    if dry:
        print("（--dry-run：什么都没动）")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
