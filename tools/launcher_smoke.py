"""End-to-end launcher regression on a private copy. LAN and macOS GUI checks are opt-in."""

import argparse
import concurrent.futures
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from launcher_check import ROOT, TestPlatform

http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait_ready(lab, child):
    for _ in range(80):
        if child.poll() is not None:
            raise AssertionError("前台进程异常退出")
        if lab.pid.exists():
            try:
                with http.open(lab.url + "api/health", timeout=1) as r:
                    if json.load(r)["ok"] is True:
                        return
            except OSError:
                pass
        time.sleep(0.3)
    raise AssertionError("前台 API 未就绪")


def verify_guardrails(lab):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", lab.port))
        sock.listen()
        assert "占用" in lab.control("start", ok=False)["message"]
        assert not lab.pid.exists()
    with subprocess.Popen(["/bin/sleep", "30"]) as other:
        try:
            lab.pid.write_text(str(other.pid))
            for mode in ["start", "stop", "restart", "status"]:
                assert "不符" in lab.control(mode, ok=False)["message"]
            assert other.poll() is None
        finally:
            lab.pid.unlink(missing_ok=True)
            other.terminate()
    print("通过　端口冲突和无关进程拒绝接管", flush=True)


def verify_legacy(lab):
    with subprocess.Popen(
        [lab.app / "run.sh"],
        env=lab.env,
        cwd=lab.home,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            wait_ready(lab, child)
            worker = lab.wait_worker()
            assert lab.stamp.exists()
            lab.stamp.unlink()  # old run.sh registered just the PID
            assert lab.control("start")["pid"] == child.pid
            assert lab.worker() == worker
            subprocess.run(
                [lab.app / "run.sh", "stop"],
                env=lab.env,
                cwd=lab.home,
                timeout=60,
                check=True,
                capture_output=True,
            )
            child.wait(timeout=6)
            lab.stopped()
        finally:
            if child.poll() is None:
                child.terminate()
    print("通过　前台启动、旧版 PID 复用及命令行停止", flush=True)


def verify_lifecycle(lab, lan):
    # Dispatch simultaneously without accepting an unexplained error.
    def click(_):
        proc = subprocess.run(
            [lab.app / "run.sh", "control", "start"],
            env=lab.env,
            cwd=lab.home,
            capture_output=True,
            timeout=100,
        )
        data = json.loads(proc.stdout)
        if proc.returncode:
            assert data["state"] == "error" and "正在进行" in data["message"]
            return None
        return data["pid"]

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        pids = set(pool.map(click, range(2))) - {None}
    old = lab.control("status")
    assert {old["pid"]} == pids and old["url"] == lab.url and not old["lan"]
    old_worker = lab.wait_worker()
    with http.open(lab.url, timeout=5) as response:
        assert 'id="gate-pass"' in response.read().decode()
    for name in ["api", "launcher", "worker"]:
        logs = lab.control("logs", name)
        assert (
            logs["state"] == "logs"
            and lab.env["FASTVIDEO_ADMIN_PASSWORD"] not in logs["message"]
        )
    assert lab.control("logs", "../../api", ok=False)["state"] == "error"
    print("通过　并发启动只保留一个 API 和 Worker、登录页、三种日志", flush=True)
    if lan:
        opened = lab.control("restart", FASTVIDEO_HOST="0.0.0.0")
        assert opened["host"] == "0.0.0.0" and opened["url"] == lab.url
        assert opened["pid"] != old["pid"] and lab.wait_worker() != old_worker
        addresses = opened["lan"]
        if sys.platform == "darwin":
            assert addresses, "请连接可信局域网，再执行 --lan"
            with http.open(addresses[0] + "api/health", timeout=4) as r:
                assert json.load(r)["ok"] is True
        print("通过　全接口监听，本机实测可用内网地址数", len(addresses), flush=True)
    final = lab.control("restart")
    assert final["pid"] not in pids and final["url"] == lab.url and not final["lan"]
    assert lab.wait_worker() != old_worker
    lab.control("stop")
    lab.stopped()
    print("通过　重启回本机、停止与端口回收", flush=True)


def verify_panel(lab, output):
    sys.path.insert(0, str(ROOT / "app"))
    from macos.build import compile_swift

    output.mkdir(parents=True, exist_ok=True)
    controller = lab.root / "PanelSmoke"
    cache = lab.root / "cache"
    compile_swift(controller, cache, testing=True)
    icons = lab.root / "preview.iconset"
    icons.mkdir()
    subprocess.run(
        [
            "/usr/bin/xcrun",
            "swift",
            "-module-cache-path",
            cache,
            ROOT / "app/macos/Icon.swift",
            icons,
        ],
        check=True,
    )
    subprocess.run(
        [controller, lab.app / "run.sh", output, icons / "icon_256x256.png"],
        env=lab.env,
        timeout=200,
        check=True,
    )
    assert lab.control("status")["state"] == "running"
    print("通过　关闭面板后平台仍在线，Worker", lab.wait_worker(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lan", action="store_true", help="在可信网络短时开放临时测试端口"
    )
    parser.add_argument("--panel", type=Path, help="实测 macOS 窗口，指定预览输出目录")
    args = parser.parse_args()
    if not __debug__:
        parser.error("不能使用 Python -O 跳过断言")
    if args.panel and sys.platform != "darwin":
        parser.error("原生面板测试仅支持 macOS")
    with tempfile.TemporaryDirectory(prefix="fv-launcher-smoke-") as tmp:
        lab = TestPlatform(Path(tmp))
        try:
            verify_guardrails(lab)
            verify_legacy(lab)
            verify_lifecycle(lab, args.lan)
            if args.panel:
                verify_panel(lab, args.panel.resolve())
        finally:
            lab.control("stop")
            lab.stopped()
        print("通过　已核实隔离副本停止，端口释放", flush=True)


if __name__ == "__main__":
    main()
