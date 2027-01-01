"""验收／取证脚本的公共底座：临时目录、空闲端口、静态服务、无头 Chrome、CDP。

为什么要有它：`tools/` 下十几个脚本各自抄过同一段「起临时库 + 起端口 +
起无头 Chrome + 等它 ready」。抄的代价不是多几行，而是三处会各自漂：
端口写死（并行验收时会撞车）、Chrome 路径写死
macOS 的 `.app`（CI 的 ubuntu runner 直接跑不了）、临时目录写死
`/tmp/<name>`（容器里可能删不掉，本机重启后还留着上一轮的库）。

边界：这里只管「把进程／端口／浏览器准备好」，不碰任何业务断言。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import sqlite3
from collections.abc import MutableMapping
from contextlib import closing
import socket
import subprocess
import sys
import tempfile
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


# 包装器本身也要在导入后端模块前禁写，不能等到 --run 的子进程才隔离。
if __name__ == "__main__":
    sys.dont_write_bytecode = True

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
    root = base or os.environ.get("FASTVIDEO_CHECK_TMP") or tempfile.gettempdir()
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
    """后端有 venv 用 venv，CI 的干净 runner 退回当前解释器。"""
    venv = backend / ".venv" / "bin" / "python"
    return venv if venv.exists() else Path(sys.executable)


def _default_bytecode_policy(env: MutableMapping[str, str]) -> None:
    # Python 的 -B 不传给下一层。保留显式缓存前缀和已有禁写设置。
    if not env.get("PYTHONPYCACHEPREFIX") and not env.get("PYTHONDONTWRITEBYTECODE"):
        env["PYTHONDONTWRITEBYTECODE"] = "1"


def check_python_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """只给验收子进程设置默认值。传入裁剪过的环境时不混入父进程的其他变量。"""
    child = dict(os.environ if env is None else env)
    _default_bytecode_policy(child)
    return child


def ensure_browser_backend(fallback: str) -> None:
    """浏览器验收入口。解释器切换、分案重跑和后续子进程都要继承缓存隔离。"""
    _default_bytecode_policy(os.environ)
    try:
        import pydantic  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    target = backend_python()
    # venv 的 python 常是软链，resolve() 会误判已经切换过解释器。
    if Path(sys.executable) == target:
        raise SystemExit("后端 venv 缺少 pydantic，请先按 requirements.txt 安装依赖")
    # 被其他脚本导入时必须重跑最外层入口。
    entry = sys.argv[0] if str(sys.argv[0]).endswith(".py") else fallback
    os.execv(str(target), [str(target), str(Path(entry).resolve()), *sys.argv[1:]])


def start_service(port: int, python: Path | None = None,
                  backend: Path = BACKEND, *, frontend: Path | None = None,
                  stdout=subprocess.DEVNULL) -> subprocess.Popen:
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
        [str(python), *args], env=check_python_env(),
        cwd=str(backend), stdout=stdout, stderr=subprocess.STDOUT)


def start_worker(backend: Path = BACKEND, *, env: dict[str, str] | None = None) -> subprocess.Popen:
    """浏览器与场景验收共用的轮询 Worker，沿用调用方的隔离库和运行参数。"""
    return subprocess.Popen(
        [str(backend_python(backend)), "worker.py", "--poll", "0.2"],
        cwd=str(backend), env=check_python_env(env), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)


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


def _output_arg(arg: str, token: str, directory: Path) -> str:
    if arg == token:
        return str(directory)
    if arg.startswith(token + "/"):
        child = arg[len(token) + 1:]
        if not child or Path(child).name != child or child in (".", ".."):
            raise ValueError("占位符仅允许一个子文件名")
        return str(directory / child)
    return arg


def _run_check(script: str, args: list[str]) -> int:
    """父进程能拿到真实退出码，包括 atexit 无法区分的 SystemExit(1)。"""
    candidate = ROOT / script
    if (candidate.parent != ROOT / "tools" or candidate.resolve() != candidate or candidate.suffix != ".py"
            or candidate.is_symlink() or not candidate.is_file() or candidate == Path(__file__).resolve()):
        raise SystemExit("请指定本工作树 tools 目录中的验收脚本")
    maintenance = {"archive_catalog.py", "rotation_preview.py", "space_budget.py",
                   "site_recovery.py", "backup_portable.py", "backup_service.py",
                   "backup_vault.py", "backup_patrol.py", "deploy_cleanup.py", "deploy_preview.py"}
    if candidate.name.casefold() in maintenance or candidate.stat().st_nlink != 1:
        raise SystemExit("维护命令须单独运行，不能将归档和预演放入验收回收区")
    base = os.environ.get("FASTVIDEO_CHECK_TMP") or tempfile.gettempdir()
    # 一次性中间文件与长期交付分开。只有显式传入占位符才创建归档。
    archive = None
    if any(a.split("/", 1)[0] == "@evidence" for a in args):
        import evidence_index
        dest = Path(os.environ.get("FASTVIDEO_EVIDENCE_HOME") or Path.home() / ".local/state/avp-evidence")
        if not dest.is_absolute() or dest.resolve() != dest or dest.is_relative_to(ROOT):
            raise SystemExit("成果目录必须是工作树外的独立绝对路径，不能包含链接")
        for parent in (dest, *dest.parents):
            registry = parent.parent / f".fv-owned-{os.getuid()}"
            if parent.name == registry.name or os.path.lexists(registry / managed_storage._token(parent)):
                raise SystemExit("不能把交付成果放入已登记的临时目录")
        dest.mkdir(mode=0o700, parents=True, exist_ok=True)
        if dest.stat().st_uid != os.getuid() or dest.stat().st_mode & 0o077:
            raise SystemExit("成果目录须为本人私有目录（0700）")
        archive = Path(tempfile.mkdtemp(prefix=candidate.stem + "-", dir=dest))
        (archive / "KEEP").touch(mode=0o600, exist_ok=False)
        evidence = archive / "deliverables" / candidate.stem
        evidence.mkdir(parents=True)
        args = [_output_arg(a, "@evidence", evidence) for a in args]
        print(f"独立验收成果 {evidence}", file=sys.stderr, flush=True)
    session = managed_storage.TestRun("fv-check-", base)
    # 子脚本不要单独清理临时库或 Chrome 配置，待父进程按整轮结果处理。
    env = dict(os.environ, FASTVIDEO_CHECK_TMP=str(session.path), FASTVIDEO_KEEP_TMP="1",
               FASTVIDEO_CHECK_GROUP=session.data["nonce"], FASTVIDEO_PYTEST_TMPDIR=str(session.path))
    failed = True
    try:
        if any(a.split("/", 1)[0] == "@scratch" for a in args):
            scratch = session.path / ".out"
            scratch.mkdir()
            args = [_output_arg(a, "@scratch", scratch) for a in args]
        # 只接管本次新生成的工具缓存，保留调用者原缓存及所有外部成果。
        for key, name in (("MYPY_CACHE_DIR", "mypy"), ("RUFF_CACHE_DIR", "ruff"),
                          ("PYTHONPYCACHEPREFIX", "bytecode")):
            env[key] = str(session.path / "cache" / name)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run([sys.executable, "-B", str(candidate), *args], cwd=ROOT, env=env)
        if archive is not None:
            report, identities = evidence_index.inventory([archive / "deliverables"], {}, 1)
            report["exit_code"] = result.returncode
            evidence_index.write_report(archive / "index.json", report, identities)
        failed = result.returncode != 0
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    finally:
        session.finish(failed=failed)
        if session.path.is_dir():
            print(f"已保留验收临时目录 {session.path}", file=sys.stderr)


def _main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False,
                                     description="隔离运行验收脚本，或回收同一工作树和会话已过期且空闲的目录。")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--run", nargs=argparse.REMAINDER, help="tools/验收脚本.py [脚本参数...]")
    action.add_argument("--prune", action="store_true", help="回收已登记的临时目录")
    parser.add_argument("--dry-run", action="store_true", help="只预览回收范围")
    parser.add_argument("--keep", default="", help="保留指定前缀")
    options = parser.parse_args(argv)
    if options.run is not None:
        if not options.run or options.dry_run or options.keep:
            parser.error("--run 后应指定验收脚本，不能和清理参数混用")
        return _run_check(options.run[0], options.run[1:])
    root = Path(os.environ.get("FASTVIDEO_CHECK_TMP") or tempfile.gettempdir())
    removed, freed = prune_temp_dirs(root, keep_prefix=options.keep, dry_run=options.dry_run)
    verb = "将删除" if options.dry_run else "已删除"
    print(f"{verb} {removed} 个临时目录，约 {freed} MB（{root}）"
          + (f"；保留前缀 {options.keep}*" if options.keep else ""))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
