"""Run with the backend environment: python -m unittest tools.test_preview_web."""
from importlib import import_module
from pathlib import Path
import subprocess
import sys
import tempfile
import secrets
import unittest
from unittest.mock import patch

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.testclient import TestClient

web = import_module(".preview_web", __package__) if __package__ else import_module("preview_web")

PORT = 37219
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}
OPEN = "/__preview/open"
TOKEN = secrets.token_urlsafe(32)


async def backend(scope, receive, send):
    request = Request(scope, receive)
    response: Response
    if request.url.path == "/":
        page = (Path(__file__).resolve().parents[1] / "app/frontend/index.html").read_bytes()
        assert not ({"accept-encoding", "range", "if-none-match"} & set(request.headers))
        response = StreamingResponse(iter([page[:45], page[45:]]), media_type="text/html",
                                     headers={"ETag": "original"})
    else:
        response = JSONResponse(dict(request.headers))
    response.set_cookie("fv_session", "must-not-reach-browser")
    response.headers["Access-Control-Allow-Origin"] = "*"
    await response(scope, receive, send)


def client(peer="127.0.0.1"):
    return TestClient(web.wrap(backend, port=PORT, label='分支</title><script>bad()</script>',
                               mode="snapshot", token=TOKEN), base_url=BASE, client=(peer, 55555))


class PreviewBoundary(unittest.TestCase):
    def setUp(self):
        self.login = self.enterContext(patch.object(web, "_login", return_value="local-session"))
        self.browser = client()

    def exchange(self, browser):
        result = browser.post(OPEN, content=TOKEN, headers=ORIGIN)
        self.assertEqual(result.status_code, 204)
        self.assertIn("SameSite=strict", result.headers["set-cookie"])
        self.assertIn("HttpOnly", result.headers["set-cookie"])
        self.assertNotIn(TOKEN, result.headers["set-cookie"])
        return next(iter(browser.cookies.items()))

    def test_entry_and_session_required(self):
        self.assertEqual(self.browser.get("/__preview/health").json(), {"preview": True})
        launch = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                  "Sec-Fetch-Dest": "document"}
        page = self.browser.get(OPEN, headers=launch)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(TOKEN, page.text)
        self.assertLess(page.text.index("history.replaceState"), page.text.index("fetch("))
        self.assertNotIn("bad()</script>", page.text)
        self.assertEqual(self.browser.get("/", headers=launch).status_code, 403)
        for route in ("/", "/api/auth/me", "/js/app.js", "/files/1/a.png", OPEN + "?key=x"):
            self.assertEqual(self.browser.get(route, headers={"cookie": "fv_session=other"}).status_code, 401)
        self.assertEqual(self.browser.post(OPEN, content=TOKEN).status_code, 403)
        for body in ("wrong", TOKEN + "x", "x" * 4096):
            self.assertEqual(self.browser.post(OPEN, content=body, headers=ORIGIN).status_code, 403)
        self.login.assert_not_called()

    def test_loopback_and_origin(self):
        self.assertEqual(client("192.0.2.2").get(OPEN).status_code, 403)
        for headers in ({"host": "localhost:37219"}, {"origin": "null"},
                        {"origin": "http://127.0.0.1:37218"}, {"sec-fetch-site": "same-site"},
                        {"referer": BASE + ".example/"}, {"service-worker": "script"},
                        [("origin", BASE), ("origin", BASE)], [("host", BASE[7:])] * 2):
            self.assertEqual(self.browser.get(OPEN, headers=headers).status_code, 403, headers)
        self.assertEqual(self.browser.post(OPEN, content=TOKEN,
                         headers={**ORIGIN, "Sec-Fetch-Site": "cross-site"}).status_code, 403)
        self.login.assert_not_called()

    def test_cookie_boundary_and_restart(self):
        key, value = self.exchange(self.browser)
        result = self.browser.get("/api/auth/me", headers={
            "cookie": f"fv_session=production; unrelated=1; {key}={value}",
            "Authorization": "Bearer unrelated", "X-Forwarded-Host": "other"})
        self.assertEqual(result.json()["cookie"], "fv_session=local-session")
        self.assertFalse({"authorization", "x-forwarded-host"} & set(result.json()))
        self.assertFalse({"set-cookie", "access-control-allow-origin"} & set(result.headers))
        restarted = client()
        key2, _ = self.exchange(restarted)
        self.assertNotEqual(key, key2)
        for name in (key, key2):
            self.assertEqual(restarted.get("/", headers={"cookie": f"{name}={value}"}).status_code, 401)
        logout = self.browser.post("/api/auth/logout", headers=ORIGIN)
        self.assertIn("Max-Age=0", logout.headers["set-cookie"])
        self.assertNotIn("fv_session", logout.headers["set-cookie"])
        self.assertEqual(self.browser.get("/").status_code, 401)

    def test_shell_and_media(self):
        self.exchange(self.browser)
        page = self.browser.get("/", headers={"Range": "bytes=0-99", "If-None-Match": "original"})
        self.assertEqual(len(page.content), int(page.headers["content-length"]))
        self.assertNotIn("etag", page.headers)
        self.assertIn("<title>【本机预览 · 快照】", page.text)
        self.assertIn('<div class="avatar-wrap"><strong id="preview-badge"', page.text)
        self.assertNotIn("bad()</script>", page.text)
        policy = page.headers["content-security-policy"]
        self.assertIn("connect-src 'self'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        nonce = policy.split("'nonce-")[1].split("'")[0]
        self.assertIn(f'<script nonce="{nonce}">', page.text)
        self.assertNotIn("<script>", page.text)
        media = self.browser.get("/files/1/a.png", headers={"Range": "bytes=100-"})
        self.assertEqual(media.json()["range"], "bytes=100-")

    def test_local_edits_only(self):
        self.exchange(self.browser)
        for path in ("/api/projects", "/api/projects/1/assets", "/api/assets/1/images",
                     "/api/documents/1/content", "/api/context"):
            self.assertEqual(self.browser.post(path, headers=ORIGIN).status_code, 200, path)
            self.assertEqual(self.browser.post(path).status_code, 403)
        for path in ("/api/worker/process/start", "/api/worker/daemon", "/api/system/gc-execute",
                     "/api/models/probe", "/api/auth/login", "/api/auth/password", "/api/jobs", "/api/shots/1/media", "/api/projects/1/episodes/1/audio/mix",
                     "/api/agent/chatgpt/authorize", "/api/engines/2/launch", "/api/users",
                     "/api/projects/1/assets/import-inbox", "/api/workbench/1/training",
                     "/api/projects/%2e%2e/jobs", "/api/workbench/storage/clear-previews"):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                self.assertEqual(self.browser.request(method, path, headers=ORIGIN).status_code, 403, path)
        for path in ("/api/secrets", "/api/secret-values", "/api/agent/chatgpt/usage",
                     "/api/runtime-paths", "/api/engines/comfyui/checkpoints"):
            self.assertEqual(self.browser.get(path).status_code, 403, path)


class PreviewLogin(unittest.TestCase):
    def test_real_session_lifecycle(self):
        # 后台模块在导入时固定数据库路径。单独进程从空库初始化，只装载登录路由。
        code = """
import secrets
import sys
sys.path[:0] = ["tools", "app/backend"]
from fastapi import FastAPI
from starlette.testclient import TestClient
from preview_data import prepare
from preview_web import wrap
prepare("empty", None)
from routers.auth import router
app = FastAPI()
app.include_router(router)
origin = "http://127.0.0.1:37219"
headers = {"origin": origin}
token = secrets.token_urlsafe(32)
client = TestClient(wrap(app, port=37219, label="验证", token=token, mode="empty"),
                    base_url=origin, client=("127.0.0.1", 45678))
assert client.post("/__preview/open", content=token, headers=headers).status_code == 204
me = client.get("/api/auth/me")
user = me.json()["user"]
assert user["username"] == "preview" and user["is_superuser"] and not user["must_change_password"]
old = me.request.headers["cookie"]
assert client.post("/api/auth/logout", headers=headers).status_code == 200
assert client.get("/api/auth/me", headers={"cookie": old}).status_code == 401
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            env = {"HOME": str(root), "FASTVIDEO_DB": str(root / "platform.db"),
                   "FASTVIDEO_WORKSPACE": str(root / "workspace"),
                   "FASTVIDEO_FILES": str(root / "files"), "FASTVIDEO_TEST_SKIP_ENV": "1"}
            result = subprocess.run([sys.executable, "-IB", "-c", code], env=env, timeout=30,
                                    cwd=Path(__file__).resolve().parents[1],
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
