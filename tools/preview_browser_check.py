"""双预览实机验收。在 macOS 任务根执行，使用隔离临时目录及独立 Chrome。"""

from contextlib import closing
from importlib import import_module
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import preview_manager as manager

browser = import_module("proto_cdp_check")
harness = import_module("_harness")


def request(info, path, body=None, **headers):
    with closing(
        http.client.HTTPConnection(manager.HOST, info["port"], timeout=10)
    ) as conn:
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        return (
            response.status,
            response.read(),
            response.getheader("Set-Cookie", "").split(";")[0],
        )


def authenticate(info):
    origin = "http://127.0.0.1:" + str(info["port"])
    code, _, cookie = request(info, "/__preview/open", info["token"], Origin=origin)
    assert code == 204 and cookie.startswith("avp_preview_"), code
    return dict(Cookie=cookie, Origin=origin, **{"Content-Type": "application/json"})


def browser_check(path, info):
    entry = path / "entry.html"
    manager.entry_page(path, info)
    proc, cdp = browser.launch_browser()
    try:
        cdp.cmd("Page.navigate", url=entry.as_uri())
        for _ in range(100):
            if cdp.eval(
                "location.pathname==='/' && document.body?.innerText.includes('雾港来信')"
            ):
                break
            time.sleep(0.15)
        else:
            raise AssertionError(
                cdp.eval(
                    "[location.pathname,document.title,document.body?.innerText.slice(0,180)]"
                )
            )
        for width in [1440, 390]:
            cdp.cmd(
                "Emulation.setDeviceMetricsOverride",
                width=width,
                height=884,
                deviceScaleFactor=1,
                mobile=width < 500,
            )
            time.sleep(0.4)
            present = cdp.eval("""(() => {
              const el=document.querySelector('#preview-badge');
              const r=el?.getBoundingClientRect();
              return [document.title.startsWith('【本机预览'),!!r&&r.width>0&&r.left>=0&&
              r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,
              !!el?.title.includes('A-演示'),document.documentElement.scrollWidth<=innerWidth+1]
            })()""")
            assert all(present), (width, present)
            print("Chrome", width, present)
        assert cdp.eval("fetch('/api/projects').then(r=>r.status)") == 200
        assert cdp.eval("fetch('/api/jobs',{method:'POST'}).then(r=>r.status)") == 403
    finally:
        harness.stop(proc)


def sandbox_check(root, here, tmp):
    sentinel = tmp / "outside"
    sentinel.write_text("unreachable")
    data = manager.folder(tmp / "private")
    python = root / "app/backend/.venv/bin/python"
    policy = manager.profile(python, here / "app", data, tmp / "stop", None)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        probe.listen()
        subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                policy,
                str(python),
                "-IB",
                "-c",
                """
import socket,sys
from pathlib import Path
outside = Path(sys.argv[1])
for op in (outside.read_text, lambda: outside.write_text('changed'),
           lambda: socket.create_connection(('127.0.0.1',int(sys.argv[2])),1)):
    try: op()
    except PermissionError: continue
    raise AssertionError('sandbox allowed forbidden operation')
Path('inside').write_text('ok')
""",
                str(sentinel),
                str(probe.getsockname()[1]),
            ],
            check=True,
            cwd=data,
            env=manager.environment(data),
        )
    assert (
        sentinel.read_text() == "unreachable" and (data / "inside").read_text() == "ok"
    )


def main():
    here = Path(__file__).resolve().parents[1]
    root = Path(sys.executable).parents[4].resolve()
    assert (
        sys.platform == "darwin" and (root / "app/backend/.venv/bin/python").is_file()
    )
    if not __debug__:
        raise SystemExit("请勿禁用断言")
    with tempfile.TemporaryDirectory(prefix="avp-pair-", dir="/private/tmp") as temp:
        tmp = Path(temp)
        sandbox_check(root, here, tmp)
        manager.BASE = manager.folder(tmp / "instances")

        def command(name, *args):
            meta = manager.folder(tmp / name)

            def write(f, obj):
                f.write_text(json.dumps(obj))

            manager.run(root, lambda: (here, name, meta), write, list(args))
            return manager.BASE / manager.task_id(here, name, meta)

        def read(path):
            return json.loads((path / "instance.json").read_text())

        try:
            a = command("A", "start", "--no-open", "--label", "A-演示")
            b = command("B", "start", "--mode", "empty", "--no-open")
            x, y = read(a), read(b)
            assert x["port"] != y["port"]
            ca, cb = authenticate(x), authenticate(y)
            assert request(y, "/api/projects", Cookie=ca["Cookie"])[0] == 401
            assert request(y, "/api/projects", b'{"name":"cross"}', **ca)[0] == 403
            assert request(x, "/api/projects", Host="example.invalid")[0] == 403
            assert request(y, "/api/projects", **cb)[:2] == (200, b"[]")
            assert request(y, "/api/projects", b'{"name":"B-only"}', **cb)[0] in (
                200,
                201,
            )
            assert b"B-only" not in request(x, "/api/projects", **ca)[1]
            try:
                command("A", "clean")
            except SystemExit as exc:
                assert "stop" in str(exc)
            else:
                raise AssertionError("clean accepted a running instance")
            browser_check(a, x)
            for bad in ("0", "8000", str(x["port"])):
                try:
                    command("B", "restart", "--port", bad, "--no-open")
                except SystemExit:
                    assert manager.ready(y)
                else:
                    raise AssertionError("invalid port accepted")
            with closing(
                http.client.HTTPConnection(manager.HOST, y["port"], timeout=3)
            ) as keep:
                keep.request("GET", "/__preview/health")
                assert keep.getresponse().read()
                command("B", "restart", "--no-open")
            assert read(b)["port"] == y["port"]
            assert request(read(b), "/api/projects", **cb)[0] == 401
            assert (
                b"B-only"
                in request(read(b), "/api/projects", **authenticate(read(b)))[1]
            )
            assert manager.ready(x)
            command("B", "stop")
            assert manager.ready(x)
            command("B", "clean")
            assert not b.exists()
        finally:
            for path in manager.BASE.glob("*/instance.json"):
                manager.stop(path.parent, read(path.parent))
    print("双实例、凭据、端口、文件与网络隔离通过")


MUTATIONS = {"移除预览标识": "桌面标识可见性", "允许跨实例 Origin": "跨端口写入拦截"}
if __name__ == "__main__":
    main()
