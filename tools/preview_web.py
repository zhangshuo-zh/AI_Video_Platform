"""本机预览的 ASGI 边界。只在隔离进程加载，不改平台登录和静态文件。"""
from __future__ import annotations

import hmac
import html
import re
import secrets
from datetime import datetime, timedelta

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_MODES = {"demo": "示例", "empty": "空白", "snapshot": "快照"}
_OPEN = "/__preview/open"
_ENTRY = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>本机预览</title><style>body{margin:12vh auto;padding:20px;max-width:32rem;
font:16px/1.7 system-ui;color:#244452;background:#f0f6f7}</style></head>
<body><h1>本机预览</h1><p role="status">正在打开隔离工作区…</p>
<script>
(async () => {
  const key = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  try {
    if (key && (await fetch(location.pathname, {
      method:'POST', body:key, credentials:'same-origin', redirect:'error'
    })).status === 204) return location.replace('/');
  } catch {}
  document.querySelector('[role=status]').textContent =
    '预览入口已失效，请从当前任务重新打开。无需输入平台密码。';
})();
</script></body></html>"""

# 靠现有账户按钮放置标识，移动端复用按钮占位，不改变顶栏高度和弹层定位。
_STYLE = """<style>
.topbar{box-shadow:inset 0 3px #e99731}
.topbar .avatar-wrap{display:flex;align-items:center;gap:8px}
#preview-badge{display:inline-flex;align-items:center;gap:7px;white-space:nowrap;
  background:#ffdf9c;color:#553507;border:1px solid #e8a648;border-radius:9px;
  font:650 12px/1.4 system-ui;padding:5px 9px;max-width:22vw;overflow:hidden}
#preview-badge small{font:500 12px/1.4 ui-monospace,monospace;overflow:hidden;text-overflow:ellipsis}
#preview-badge:before{content:'';width:7px;height:7px;flex:none;border-radius:50%;background:#ac5303}
#gate-login>*,#gate-password>*{display:none!important}
:is(#gate-login,#gate-password):after{content:'本机预览 · 请通过预览链接重新进入，无需平台密码。'}
@media(max-width:1199px){#preview-badge small{display:none}}
@media(max-width:960px){
  .topbar .avatar-wrap #user-btn{font-size:0;background:#ffdf9c;border-radius:10px}
  .avatar-wrap #preview-badge{position:absolute;inset:0;pointer-events:none;justify-content:center;
    gap:0;padding:0;font-size:12px;border-radius:10px}
  .avatar-wrap #preview-badge:before,.avatar-wrap #preview-badge span{display:none}
}
</style>"""


def _decorate(source: str, label: str, mode: str, nonce: str) -> str:
    label = html.escape(label)
    title = f"【本机预览 · {mode}】{label} · "
    badge = (f'<strong id="preview-badge" title="本机预览 · {mode} · {label}">'
             f'预览<span>· {mode}</span><small>{label}</small></strong>')
    target = '<div class="avatar-wrap">'
    if target in source:
        source = source.replace(target, target + badge, 1)
    else:
        source = re.sub(r"<body\b[^>]*>", lambda m: m[0] + badge, source, count=1, flags=re.I)
    if re.search(r"<title>", source, re.I):
        source = re.sub(r"<title>", lambda m: m[0] + title, source, count=1, flags=re.I)
    else:
        source = "<title>" + title + "</title>" + source
    watch = """<script>
    const previewPrefix = document.title.split('】')[0] + '】';
    new MutationObserver(() => {
      if (!document.title.startsWith(previewPrefix)) document.title = previewPrefix + document.title;
    }).observe(document.head, {childList:true, subtree:true, characterData:true});
    </script>"""
    source = source.replace("</head>", _STYLE + watch + "</head>", 1)
    return source.replace("<script>", f'<script nonce="{nonce}">')


def _login() -> str:
    # 准备进程已清空原有身份。缺少唯一的预览管理员时禁止回退到普通账号。
    from repositories.users import sessions, users
    from security import new_session_token

    user = users.get_by_username("preview")
    if (user is None or users.count() != 1 or not user["is_active"]
            or not user["is_superuser"] or user["must_change_password"]):
        raise RuntimeError("预览账户未就绪")
    session, digest = new_session_token()
    expires = datetime.now() + timedelta(hours=12)
    sessions.create(digest, user["id"], expires.strftime("%Y-%m-%d %H:%M:%S"))
    return session


# 只开放本地业务编辑。新增接口不会默认取得启动进程、提交作业等写权限。
_EDIT = re.compile(
    r"/api/(?:context|notifications/read|auth/logout|projects(?:/batch(?:-delete)?)?"
    r"|projects/[0-9]+(?:/(?:open|status|tags|cover|documents|episodes(?:/reorder)?"
    r"|assets(?:/batch-delete)?|audio-clips|knowledge/story(?:/[0-9]+)?|video-forecast))?"
    r"|documents/[0-9]+(?:/(?:content|lock|status|review-gate|review-sign))?"
    r"|episodes/[0-9]+(?:/(?:status|shots(?:/reorder)?|asset-presets|change-impact))?"
    r"|shots/[0-9]+(?:/(?:cut|duplicate))?"
    r"|assets/[0-9]+(?:/(?:cover|image-purpose|images|character-profile|variants))?"
    r"|asset-variants/[0-9]+(?:/images)?|audio-clips/[0-9]+)"
)
_PRIVATE = re.compile(
    r"/api/(?:agent/chatgpt|secret-values|secrets|runtime-paths|engines/comfyui"
    r"|workbench/downloads|worker/process|worker/daemon)(?:/.*)?"
)


def _allowed(path: str, method: str) -> bool:
    if "\\" in path or "//" in path or any(p in {".", ".."} for p in path.split("/")):
        return False
    if method in ("GET", "HEAD"):
        return not _PRIVATE.fullmatch(path)
    return method in ("POST", "PUT", "PATCH", "DELETE") and bool(_EDIT.fullmatch(path))


def _same_origin(request: Request, host: str) -> bool:
    headers = request.headers
    origin = "http://" + host
    origins = headers.getlist("origin")
    # 本地启动页从 file: 导航过来，入口本身无数据、无凭据，交换仍要求同源。
    launch = (request.scope["path"] == _OPEN and request.method == "GET" and not origins
              and not headers.getlist("referer") and headers.get("sec-fetch-mode") == "navigate"
              and headers.get("sec-fetch-dest") == "document")
    return (
        request.client is not None and request.client.host == "127.0.0.1"
        and headers.getlist("host") == [host]
        and (origins == [origin] or (not origins and request.method in {"GET", "HEAD"}))
        and (launch or headers.getlist("sec-fetch-site") in ([], ["same-origin"], ["none"]))
        and all(ref.startswith(origin + "/") for ref in headers.getlist("referer"))
        and "service-worker" not in headers
    )


def _protect(headers: MutableHeaders, nonce: str) -> None:
    headers["cache-control"] = "no-store"
    headers["referrer-policy"] = "same-origin"
    headers["x-content-type-options"] = "nosniff"
    headers["cross-origin-resource-policy"] = "same-origin"
    headers["cross-origin-opener-policy"] = "same-origin"
    headers["content-security-policy"] = (
        f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; img-src 'self' data: blob:; media-src 'self' blob: data:; "
        "connect-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )


def wrap(app: ASGIApp, *, port: int, label: str, token: str, mode: str) -> ASGIApp:
    host = f"127.0.0.1:{port}"
    mode_name = _MODES[mode]
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token):
        raise ValueError("预览入口需要随机 URL 安全令牌")
    cookie = "avp_preview_" + secrets.token_hex(12)
    signing_key = secrets.token_bytes(32)

    def signed(session: str) -> str:
        return session + "." + hmac.digest(signing_key, session.encode(), "sha256").hex()

    async def exchange(request: Request) -> Response:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > len(token):
                return Response(status_code=403)
            body.extend(chunk)
        if not hmac.compare_digest(body, token.encode()):
            return Response(status_code=403)
        session = await run_in_threadpool(_login)
        response = Response(status_code=204)
        response.set_cookie(cookie, signed(session), httponly=True, samesite="strict", max_age=43200)
        return response

    async def preview(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await app(scope, receive, send)
            return

        request = Request(scope, receive)
        path, method = scope["path"], request.method
        nonce = secrets.token_hex(20)
        response: Response
        if not _same_origin(request, host):
            response = Response(status_code=403)
        elif path == "/__preview/health" and method == "GET":
            response = JSONResponse({"preview": True})
        elif path == _OPEN and method == "GET" and not scope.get("query_string"):
            response = HTMLResponse(_decorate(_ENTRY, label, mode_name, nonce))
        elif path == _OPEN and method == "POST" and not scope.get("query_string"):
            response = await exchange(request)
        else:
            value = request.cookies.get(cookie, "")
            session = value.partition(".")[0]
            if not value or not value.isascii() or not hmac.compare_digest(value, signed(session)):
                response = JSONResponse({"detail": "请通过当前任务的预览链接进入"}, status_code=401)
            elif not _allowed(path, method):
                response = JSONResponse({"detail": "本机预览已禁用此操作"}, status_code=403)
            else:
                # 端口不隔离 Cookie。浏览器携带的其他会话、授权与代理头一律不传。
                headers = MutableHeaders(raw=list(scope["headers"]))
                for name in headers.keys():
                    if name in {"cookie", "authorization", "forwarded"} or name.startswith("x-forwarded-"):
                        del headers[name]
                headers["cookie"] = "fv_session=" + session
                if path.endswith(("/", ".html")) and not path.startswith(("/files/", "/api/")):
                    # 静态入口需要完整、未压缩的 HTML；媒体 Range 和 SSE 原样流送。
                    for name in ("accept-encoding", "range", "if-none-match", "if-modified-since"):
                        if name in headers:
                            del headers[name]
                await forward(dict(scope, headers=headers.raw), receive, send, nonce)
                return
        _protect(response.headers, nonce)
        await response(scope, receive, send)

    async def forward(scope: Scope, receive: Receive, send: Send, nonce: str) -> None:
        start: Message | None = None
        body = bytearray()

        async def relay(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name in headers.keys():
                    if name == "set-cookie" or name.startswith("access-control-"):
                        del headers[name]
                if scope["path"] == "/api/auth/logout" and message["status"] < 300:
                    logout = Response()
                    logout.delete_cookie(cookie, httponly=True, samesite="strict")
                    headers["set-cookie"] = logout.headers["set-cookie"]
                _protect(headers, nonce)
                if scope["method"] == "GET" and headers.get("content-type", "").startswith("text/html"):
                    start = message
                    return
            elif start is not None and message["type"] == "http.response.body":
                body.extend(message.get("body", b""))
                if message.get("more_body"):
                    return
                data = _decorate(body.decode(), label, mode_name, nonce).encode()
                headers = MutableHeaders(scope=start)
                for name in ("etag", "last-modified", "accept-ranges"):
                    if name in headers:
                        del headers[name]
                headers["content-length"] = str(len(data))
                await send(start)
                message = {"type": "http.response.body", "body": data}
            await send(message)

        await app(scope, receive, relay)

    return preview
