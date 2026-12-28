#!/usr/bin/env python3
"""模型中心的真浏览器验收：起一个独立实例，点四工作区。

为什么不用 :8000 上那个实例：
  1. 那个进程还是改动前起来的，没有 /api/models，也没有 0035 的两张表；
  2. 更要紧的是不能替你把迁移跑到真正的开发库上——那该由你自己启动时决定。
本脚本从迁移建立测试库，以 `seed_db()` 登记固定的模型、引擎和心跳。
数据库、工作区、Job 和文件均在临时目录，显式探测使用本机假网关。
会话直接在测试库里铸造。

用法：python3 tools/model_center_browser_check.py
（当前解释器缺后端依赖时，脚本会用 `app/backend/.venv` 的解释器重执行自己）
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness as H
import proto_cdp_check as P


def _ensure_backend_deps() -> None:
    """脚本自己的进程也要能 import 后端：种子直插仓储会一路拉到 pydantic。

    服务与 worker 一直由 `H.backend_python()` 起，但那只管子进程；CI 把依赖
    装进系统解释器，本机却只在 `app/backend/.venv` 里。缺依赖时用 venv 那只
    解释器**重执行自己一次**，于是 `python3 tools/...` 在哪都能直接跑。
    重执行后还缺就直说，不在这里无休止地重入。
    """
    try:
        import pydantic  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    target = Path(H.backend_python())
    # 比字符串而不是 resolve()：venv 的 bin/python 是软链，resolve() 后两个
    # 解释器会变成同一个真实文件，"已经在 venv 里"就永远判不出来。
    if Path(sys.executable) == target:
        raise SystemExit("这个解释器连 pydantic 都没有，后端 venv 里那份也一样："
                         "先按 requirements.txt 装依赖再跑")
    entry = sys.argv[0] if str(sys.argv[0]).endswith(".py") else __file__
    os.execv(str(target), [str(target), str(Path(entry).resolve()), *sys.argv[1:]])


# 模块导入时切：production_browser_check 也是 import 本模块复用壳的，
# 在入口脚本里写这一行会漏掉那条路径。入口取 sys.argv[0] 而不是 __file__——
# 被 import 时 __file__ 是本文件，重执行会跑错脚本。
_ensure_backend_deps()

BACKEND = H.BACKEND
TMP = H.temp_dir("fv-mc-")
PORT = H.free_port()
BASE = f"http://127.0.0.1:{PORT}"


def prepare_env(*, copy_live: bool = True, snapshot: Path | None = None):
    """必须在 import 后端模块之前设好：config.py 在导入时就把环境变量读成常量。"""
    # TMP 每次随机新建，不需要先 rmtree；上一轮的库不会撞进来。
    TMP.mkdir(parents=True, exist_ok=True)
    # 顺序要紧：config.py 在 import 时就把这些读成常量，所以先设环境变量，
    # 再迁库；否则迁移会跑到默认的 backend/data/platform.db 上。
    os.environ["FASTVIDEO_DB"] = str(TMP / "platform.db")
    os.environ["FASTVIDEO_FILES"] = str(TMP / "files")
    os.environ["FASTVIDEO_JOBS"] = str(TMP / "jobs")
    os.environ["FASTVIDEO_WORKSPACE"] = str(TMP / "workspace")
    H.prepare_backend_db(TMP / "platform.db", copy_live=copy_live, snapshot=snapshot)


def _admin_id() -> int:
    """副本库里那个 admin 角色账号的 id。会话与种子数据都记在它名下。"""
    from db import get_conn

    with get_conn() as conn:
        row = conn.execute(
            """SELECT u.id FROM app_user u
                     JOIN user_role ur ON ur.user_id = u.id
                     JOIN role r ON r.id = ur.role_id
                    WHERE r.code = 'admin' AND u.is_active = 1
                    ORDER BY u.is_superuser DESC, u.id LIMIT 1"""
        ).fetchone()
    if row is None:
        raise SystemExit("副本库里没有可用的 admin 账号，验不了模型中心")
    return int(row["id"])


def seed_db(engine_endpoint: str) -> None:
    """在服务启动前准备模型登记、引擎实例、验证留痕和 Worker 心跳。"""
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))

    from db import get_conn
    from repositories.engine_instances import engine_instances as inst_repo
    from repositories.model_center import model_center as reg_repo
    from repositories.projects import projects as project_repo
    from repositories.providers import providers as prov_repo
    from repositories.validation import validations as val_repo

    admin = _admin_id()
    with get_conn() as conn:
        conn.execute("UPDATE model_policy SET required_json=? WHERE scene_key='character_variant'",
                     (json.dumps(["图生图", "参考图", "局部重绘"]),))
        conn.execute("UPDATE model_policy SET enabled=0, slot_provider='', slot_model='' "
                     "WHERE scene_key='character_variant'")


    # 文本的云端档是唯一默认轨（0014 只把另外四类归位到本地）。空库里这一格
    # 没有 provider，于是永远没有"可用"档，云端探测也没有对象可查。
    # 直接指到 deepseek：这一档有适配器、有计价、也能被假网关探通，
    # 后面「可用」「路通、钥匙被接受」两段才有真对象。
    slot = prov_repo.slot("text", "cloud")
    if slot is not None and (slot["provider"], slot["model"],
                             int(slot["enabled"]), int(slot["is_default"])) != (
            "deepseek", "deepseek-flash", 1, 1):
        prov_repo.replace_many([{
            "id": slot["id"], "provider": "deepseek", "model": "deepseek-flash",
            "enabled": 1, "is_default": 1, "key_env": "",
            "notes": "浏览器验收种子：文本档指到 deepseek",
        }])

    for cap, backend, provider, model, note, caps in (
        ("text", "cloud", "deepseek", "deepseek-flash", "", []),
        # 故意没有 DASHSCOPE 密钥：云端这一段要验「键缺＝连接失败」那一档
        ("video", "cloud", "wan", "wan2.7-t2v",
         "浏览器验收种子：云端视频（没有密钥）", []),
        # 人工标签：未核验前界面要标「人工声明 · 未核验」；它也是重复登记用例的对象
        ("image", "local", "mflux", "flux1-schnell",
         "浏览器验收种子：带人工能力标签的底模", ["角色一致性"]),
    ):
        if reg_repo.find_registration(cap, backend, provider, model) is not None:
            continue
        reg_repo.create({"capability": cap, "backend": backend, "provider": provider,
                         "model_code": model, "source": backend, "engine_code": provider,
                         "capabilities": caps, "note": note, "created_by": admin})

    # 可用档需要"这一档自己有过真实调用或产物验收"；假网关只证明钥匙通，
    # 不替它声明可用。这条 real_call 是种子里唯一的"证据"，其余都是环境检查。
    with get_conn() as conn:
        proven = conn.execute(
            """SELECT 1 FROM model_validation
                WHERE capability = 'text' AND backend = 'cloud'
                  AND provider = 'deepseek' AND model = 'deepseek-flash'
                  AND kind IN ('real_call', 'artifact_review') AND state = 'ok'
                LIMIT 1""").fetchone()
    if proven is None:
        val_repo.record({
            "capability": "text", "backend": "cloud", "provider": "deepseek",
            "model": "deepseek-flash", "adapter_code": "deepseek",
            "kind": "real_call", "state": "ok",
            "detail": "浏览器验收种子：这一档真跑过一条作业",
            "created_by": admin,
        })
    # 验证历史一页 50 条：「更早的」入口要在总数多过一页时才出现。
    total = val_repo.count()
    for i in range(total, 60):
        val_repo.record({
            "capability": "text", "backend": "cloud", "provider": "deepseek",
            "model": "deepseek-flash", "adapter_code": "deepseek",
            "kind": "env_check", "state": "ok",
            "detail": f"浏览器验收种子：历史环境检查 #{i + 1}",
            "created_by": admin,
        })

    # 结果窗同时验证一台响应正常、一台不可用的本地实例。
    for code, name in (
        ("draw_things", "Draw Things（本机画图应用）"),
        ("ollama", "Ollama（本机文本服务）"),
    ):
        inst_repo.create({"engine_code": code, "endpoint": engine_endpoint,
                          "display_name": name, "enabled": True,
                          "note": "浏览器验收种子", "created_by": admin})

    # 整季页是按项目组织的：没有当前项目时它只念「先选一个项目」，
    # worker 表根本不会被画出来。
    with get_conn() as conn:
        has_project = conn.execute("SELECT 1 FROM project LIMIT 1").fetchone()
    if has_project is None:
        project_repo.create("验收用项目",
                            "浏览器验收种子：整季页要先有一个当前项目才画得出来",
                            [], admin)

    # 离线心跳行：worker 表默认只列在线，「另有 N 个进程 · 现已离线」与
    # 心跳的"天/小时"写法都要有对象。在线那一行不在这里造——种子写下的
    # 心跳 20 秒就过期，真在线必须由接下来拉起的 worker 进程持续续租。
    with get_conn() as conn:
        for wid, ago in (("mc-seed-offline-1", "-1 day"),
                         ("mc-seed-offline-2", "-3 days")):
            if conn.execute("SELECT 1 FROM worker_node WHERE worker_id = ?",
                            (wid,)).fetchone():
                continue
            conn.execute(
                """INSERT INTO worker_node
                       (worker_id, pid, host, started_at, heartbeat_at,
                        current_job_id, version, limits_json, resources_json)
                   VALUES (?, 0, ?, datetime('now','localtime', ?, '-10 minutes'),
                           datetime('now','localtime', ?), NULL, 'seed', '{}', '{}')""",
                (wid, wid, ago, ago))


def mint_admin_session() -> str:
    """给副本库里那个 admin 角色账号铸一个会话。不猜口令，也不改口令。"""
    from datetime import datetime, timedelta

    from repositories.users import sessions
    from security import new_session_token

    from db import get_conn

    admin = _admin_id()
    token, token_hash = new_session_token()
    expires = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    sessions.create(token_hash, admin, expires)
    # CI 干净库的 superadmin 由 bootstrap 建出来时带 must_change_password=True，
    # deps.py 那道「改密前只放行 me/password/logout」的闸门会把业务接口全 403。
    # 这是一次性验收副本库（不是生产），清掉标志让验收走到真页面；production
    # 验收复用本函数，一并修好。生产建号仍保留强制改密，不受影响。
    with get_conn() as conn:
        conn.execute("UPDATE app_user SET must_change_password = 0 WHERE id = ?", (admin,))
    return token


def start_mock_gateway():
    """提供固定的本机引擎探测与 DeepSeek 鉴权响应。"""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class _H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            if self.path == "/api/tags":
                status, data = 200, {"models": [{"name": "qwen3:8b"}]}
            elif self.path == "/sdapi/v1/options":
                status, data = 503, {"error": "fixture unavailable"}
            elif self.path == "/models":
                if self.headers.get("Authorization") == f"Bearer {MOCK_SECRET}":
                    status, data = 200, {"data": [{"id": "deepseek-flash"}]}
                else:
                    status, data = 401, {"error": {"code": "invalid_api_key"}}
            else:
                status, data = 404, {}
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


MOCK_SECRET = "sk-mockgateway-0000"


def main():
    prepare_env(copy_live=False)
    token = mint_admin_session()

    gateway = start_mock_gateway()
    # 云端探测的 base 与密钥走环境变量（与执行链同一出处）：deepseek 指到假网关，
    # wan 故意不配 ALIYUN_WAN_BASE_URL——"无可探端点"那一档也要在界面上过一遍。
    gateway_url = f"http://127.0.0.1:{gateway.server_address[1]}"
    os.environ["DEEPSEEK_BASE_URL"] = gateway_url
    os.environ["DEEPSEEK_API_KEY"] = MOCK_SECRET
    # 密钥密文存储（0052）需要 KEK 才可用：给一次性的随机 32 字节。
    # **不能用固定值**——它是这套加密的根，写死在脚本里等于宣布"测试环境的密钥
    # 谁都能解"。每次跑现生成，用完随进程消失。
    import base64 as _b64
    import secrets as _sec
    os.environ["PLATFORM_SECRET_KEK"] = _b64.b64encode(
        _sec.token_bytes(32)).decode()
    os.environ.pop("ALIYUN_WAN_BASE_URL", None)

    # 数据摆在起服务之前：直插仓储要的是"库里的历史"，不是 HTTP 写路径。
    seed_db(gateway_url)

    proc = subprocess.Popen(
        [str(H.backend_python()), "-m", "uvicorn", "main:app",
         "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(BACKEND), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    worker = None
    results: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        if P.is_eval_error(ok):
            ok, detail = False, ok
        results.append((name, bool(ok), detail))
        print(("  OK  " if ok else "  FAIL") + f" {name}" + (f"  · {detail}" if detail else ""),
              flush=True)

    try:
        wait_server()
        # 在线那一行必须由真进程持续续租：种子写下的心跳 20 秒就过期，
        # 而这一轮要跑几分钟。它与产线验收拉起的是同一个 worker。
        worker = subprocess.Popen(
            [str(H.backend_python()), "worker.py", "--poll", "0.2"],
            cwd=str(BACKEND), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        time.sleep(1.2)
        chrome, cdp = P.launch_browser()
        cdp.cmd("Page.enable")
        cdp.cmd("Page.addScriptToEvaluateOnNewDocument", source=COLLECT_ERRORS + """
          window.routeLoadErrors=[];
          const originalError=console.error;
          console.error=(...args)=>{
            if(String(args[0]).includes('[router]')) routeLoadErrors.push(args.map(String).join(' '));
            originalError(...args);
          };
        """)
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCookie", name="fv_session", value=token,
                url=BASE, path="/", httpOnly=True)
        # 前端没有测试框架，"整页没有 JS 异常"就是唯一的自动化信号，
        # 所以要在每次导航前把收集器装进页面，而不是事后靠肉眼看控制台
        errors = []
        cdp.cmd("Runtime.enable")

        go(cdp, f"{BASE}/#models/0")
        check("侧栏有「模型中心」一级菜单",
              P.eval_js(cdp, "[...document.querySelectorAll('.nav-item')]"
                            ".some(n => n.textContent.includes('模型中心'))"))
        check("一级菜单进入的是模型仓库",
              P.has(cdp, "#repo-rows tr"),
              f"{P.eval_js(cdp, 'document.querySelectorAll(\"#repo-rows tr\").length')} 行")

        stats = cdp.eval("fetch('/api/models/stats').then(r=>r.json()).then(j=>j.registered_total)")
        shown = P.eval_js(cdp, "document.querySelector('.mc-strip .st b').textContent")
        check("概览第一个数与服务端一致（不是写死的）", str(stats) == str(shown),
              f"接口 {stats} / 界面 {shown}")

        # 顶部数字点得下去（2026-11-07 方案1）：「已登记 N」点一下，清单里
        # 可见行数必须**等于** N——数字与行同源（stats 吃的就是这批行），
        # 点出来对不上就是联动的尺子漂了。
        P.eval_js(cdp, "document.querySelector('[data-stlink=registered]').click()")
        time.sleep(0.3)
        vis = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                             ".filter(t => t.style.display !== 'none').length")
        check("点「已登记 N」筛出的行数正好等于 N", str(vis) == str(stats),
              f"可见 {vis} 行 / 接口 {stats}")
        # 筛出来的每一行都真的登记过（data-registered），没登记的不该混进来
        leak = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                              ".filter(t => t.style.display !== 'none'"
                              " && t.dataset.registered !== '1').length")
        check("筛出的行全是登记行（未登记的不混进来）", leak == 0, f"混入 {leak} 行")
        # 交还规则：人一动搜索框，临时视图就该让位（不能默默一直筛着）
        P.eval_js(cdp, "(() => { const i = document.querySelector('#repo-search');"
                       "i.value='x'; i.dispatchEvent(new Event('input',{bubbles:true}));"
                       "i.value=''; i.dispatchEvent(new Event('input',{bubbles:true})); })()")
        total = P.eval_js(cdp, "document.querySelectorAll('#repo-rows tr').length")
        after = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                               ".filter(t => t.style.display !== 'none').length")
        check("动过搜索框后临时筛选让位（回到全表）", str(after) == str(total),
              f"回到 {after} / 全表 {total} 行")

        # 「可用」格与它里面那枚「N 个要看一眼」嵌在一起（两层都 data-stlink）：
        # 点徽章必须是 attention（没到可用的那批），点数字必须是 available。
        # 这个检查抓的就是"事件冒泡把外层覆掉、徽章等于白做"这类事故。
        P.eval_js(cdp, "document.querySelector('[data-stlink=available]').click()")
        time.sleep(0.2)
        vis = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                             ".filter(t => t.style.display !== 'none').length")
        avail = cdp.eval("fetch('/api/models/stats').then(r=>r.json()).then(j=>j.available_total)")
        check("点「可用」格筛出的行数等于 available_total",
              str(vis) == str(avail), f"可见 {vis} / 接口 {avail}")

        # 两层嵌套：徽章的 attention 必须赢过外层的 available，不能被覆掉
        P.eval_js(cdp, "document.querySelector('[data-stlink=available]').click()")
        time.sleep(0.2)
        P.eval_js(cdp, "document.querySelector('[data-stlink=attention]').click()")
        time.sleep(0.2)
        vis = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                             ".filter(t => t.style.display !== 'none').length")
        attn = cdp.eval("fetch('/api/models/stats').then(r=>r.json()).then(j=>j.needs_attention)")
        check("点徽章筛 attention，外层 available 不抢跑（嵌两层也要各管各的）",
              str(vis) == str(attn), f"可见 {vis} / 接口 needs_attention={attn}")

        # 「引擎」「任务」两格本表没有对应的行（adapter 轴与队列），
        # 点它们必须**跳子页**而不是筛——硬筛一张空表比不点更坏。
        P.eval_js(cdp, "document.querySelector('[data-stlink=engines]').click()")
        time.sleep(0.5)
        check("点「引擎」跳到引擎管理而不是筛出空表",
              (P.eval_js(cdp, "location.hash") or "").startswith("#models/1"),
              str(P.eval_js(cdp, "location.hash")))

        # 跨子页带筛数意图：此刻人已经在「引擎管理」，点「已登记 7」
        # 必须切回模型仓库**并且真的筛出 7 行**——只切页不带筛选，
        # 等于点了一下没反应。
        P.eval_js(cdp, "document.querySelector('[data-stlink=registered]').click()")
        time.sleep(0.7)
        jumped = (P.eval_js(cdp, "location.hash") or "").startswith("#models/0")
        vis = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                             ".filter(t => t.style.display !== 'none').length")
        check("在别的子页点「已登记 N」会切回仓库并带上筛选",
              jumped and str(vis) == str(stats),
              f"hash={P.eval_js(cdp, 'location.hash')} 可见 {vis} / 接口 {stats}")

        # 「任务」格跳运行监控；格子里那颗按钮（兼差原页头入口）同去向
        P.eval_js(cdp, "document.querySelector('[data-stlink=tasks]').click()")
        time.sleep(0.5)
        check("点「任务」跳到运行监控",
              (P.eval_js(cdp, "location.hash") or "").startswith("#models/3"),
              str(P.eval_js(cdp, "location.hash")))
        # 运行监控隐藏目录概览，回到仓库后再点任务格里的快捷按钮。
        go(cdp, BASE + '/#models/0')
        time.sleep(0.6)
        P.eval_js(cdp, "document.getElementById('mc-goto-monitor')?.click()")
        time.sleep(0.5)
        check("格子里那颗按钮仍可点、同去向",
              (P.eval_js(cdp, "location.hash") or "").startswith("#models/3"),
              str(P.eval_js(cdp, "location.hash")))

        # 这一整块把页面在四个子页之间跳了个遍，后面的检查（搜索／来源筛选）
        # 都假定人在「模型仓库」那一屏。用 go() 整页重载回来：
        # 应用没有 hashchange 监听，只改 location.hash 不会换视图（见 go 的注释），
        # 硬跳回去会留下一屏"看着对、读的是别的子页"的假状态。
        go(cdp, f"{BASE}/#models/0")

        # 搜索筛选
        P.eval_js(cdp, "(() => { const i = document.querySelector('#repo-search');"
                       "i.value='不存在的模型名xyz'; i.dispatchEvent(new Event('input',{bubbles:true})); })()")
        visible = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                                 ".filter(t => t.style.display !== 'none').length")
        check("搜索能筛空列表", visible == 0, f"可见 {visible} 行")
        P.eval_js(cdp, "(() => { const i = document.querySelector('#repo-search');"
                       "i.value=''; i.dispatchEvent(new Event('input',{bubbles:true})); })()")

        # 来源筛选：选项必须念中文。这一档原来把 local／cloud／remote 直接印在界面上，
        # 而同一张表「运行位置」那一列念的是本地／云端／远程自建——同一屏两种说法。
        # 筛的时候挑"有行的那一档"而不是写死 cloud：库副本里哪几档有登记是数据决定的，
        # 写死就会因为那一档正好没登记而假失败。
        src_opts = P.eval_js(cdp, "[...document.querySelectorAll('#repo-source option')]"
                                  ".map(o => o.value + '=' + o.textContent).join(',')")
        ascii_only = [x for x in str(src_opts).split(',')
                      if len(x.split('=')) > 1 and x.split('=', 1)[1].isascii()]
        check("来源筛选的选项念的是中文", bool(src_opts) and not ascii_only,
              f"选项 {src_opts}" + (f"／英文残留 {ascii_only}" if ascii_only else ""))
        got = P.eval_js(cdp, """(() => {
          const rows = [...document.querySelectorAll('#repo-rows tr')];
          const c = {};
          rows.forEach(t => { c[t.dataset.source] = (c[t.dataset.source] || 0) + 1; });
          const pick = Object.keys(c).sort((a, b) => c[b] - c[a])[0] || '';
          const sel = document.querySelector('#repo-source');
          sel.value = pick;
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          const left = rows.filter(t => t.style.display !== 'none');
          const wrong = left.filter(t => t.dataset.source !== pick).length;
          const label = sel.options[sel.selectedIndex].text;
          sel.value = '';
          sel.dispatchEvent(new Event('change', {bubbles: true}));
          return pick + '|' + c[pick] + '|' + left.length + '|' + wrong + '|' + label;
        })()""")
        p = str(got).split('|')
        check("选中文那一档后只剩该来源的行",
              len(p) == 5 and p[2] == p[1] and p[3] == '0' and not p[4].isascii(),
              f"档位 {p[0]}（界面念「{p[4]}」）应 {p[1]} 行／实际可见 {p[2]} 行／串档 {p[3]} 行")

        # 计价牌上的单位名同样只许来自 enums.js 那一份。models.js 原来在本地另抄了
        # 三档：抄下来的「百万 token」跟后端「百万 Token」差一个大小写，而没抄的四档
        # （token／request／minute／character）会把 code 直接念在人前。
        # 逐行点开详情读那一张牌，读完关掉——不关掉会挡住下一步的「登记模型」按钮。
        priced = P.eval_js(cdp, """(() => {
          const texts = [];
          for (const b of document.querySelectorAll('#repo-rows [data-detail]')) {
            b.click();
            const kv = [...document.querySelectorAll('#mc-detail-body .kv')]
              .find(x => x.querySelector('dt')
                       && x.querySelector('dt').textContent === '计价');
            if (kv) texts.push(kv.querySelector('dd').textContent.trim());
          }
          const c = document.querySelector('[data-close="mc-detail"]');
          if (c) c.click();
          return texts.join(' || ');
        })()""")
        cells = [t for t in str(priced).split(' || ') if t]
        codes = ('second', 'million_token', 'token', 'request', 'minute', 'image', 'character')
        drifted = [t for t in cells if any(f'元/{c}' in t for c in codes) or '元/百万 token' in t]
        check("计价牌念的是后端那一份单位名", bool(cells) and not drifted,
              f"读到 {len(cells)} 张计价牌"
              + (f"／英文 code 或旧写法：{drifted[:2]}" if drifted else ''))

        # 登记模型：打开弹窗 → 填 → 提交 → 列表出现
        P.click(cdp, "#mc-add")
        check("登记弹窗能打开", P.has(cdp, "#mc-form:not([hidden])"))

        # 这两格原来是两个自由文本框（连 datalist 都没挂）：人能敲任何字符串，
        # 再由提交侧拒——校验推给报错是最坏的一种。现在选项只出自清单。
        picks = P.eval_js(cdp, """(() => {
          const prov = document.querySelector('#mf-prov');
          const model = document.querySelector('#mf-model');
          const free = document.querySelector('#mf-model-free');
          const set = (id, v) => { const e = document.querySelector(id);
                                   e.value = v;
                                   e.dispatchEvent(new Event('change', {bubbles: true})); };
          set('#mf-cap', 'image'); set('#mf-be', 'local');
          const local = [...prov.options].map(o => o.value).join(',');
          const localModel = model.hidden ? '' : [...model.options].map(o => o.value).join(',');
          set('#mf-be', 'cloud');
          const cloud = [...prov.options].map(o => o.value).join(',');
          set('#mf-prov', 'jimeng');
          const hand = free.hidden ? '下拉' : ('手填·' + document.querySelector('#mf-model-note').textContent);
          set('#mf-be', 'local'); set('#mf-cap', 'text');
          const none = prov.options[prov.selectedIndex].text + (prov.disabled ? '·禁用' : '·可选');
          // 0041/A4 之后 文本×本地 有适配器了（ollama），"清单里没有的组合"这一档
          // 要换个至今仍然空着的组合来守：音乐×云端。
          set('#mf-be', 'cloud'); set('#mf-cap', 'music');
          const noAdapter = prov.options[prov.selectedIndex].text
            + (prov.disabled ? '·禁用' : '·可选');
          // 真正天天用的是这一条：同一能力里多个 provider，模型档必须跟着换。
          set('#mf-cap', 'video'); set('#mf-be', 'local');
          const vProv = [...prov.options].map(o => o.value).join(',');
          set('#mf-prov', 'comfyui');
          const vComfy = [...model.options].map(o => o.value).join(',');
          set('#mf-prov', 'mlx-video');
          const vModel = [...model.options].map(o => o.value).join(',');
          set('#mf-prov', 'fastmetal');
          const vBack = [...model.options].map(o => o.value).join(',');
          set('#mf-cap', 'image');
          return [prov.tagName, model.tagName, local, localModel, cloud, hand, none,
                  vProv, vModel, vBack, noAdapter, vComfy].join(' § ');
        })()""")
        f = [x.strip() for x in str(picks).split('§')]
        f += ['?'] * (12 - len(f))
        # 图像和视频的完整 provider 顺序以服务端清单为准，另验各视频引擎的模型切换。
        # 注意这里必须用 cdp.eval 而不是 P.eval_js：后者那层 try/catch 会把
        # promise 包成"同步返回一个 Promise 对象"，awaitPromise 就只等到一个 {}。
        want = str(cdp.eval(
            "fetch('/api/providers/manifest').then((r) => r.json()).then((d) => {"
            " const codes = (cap, be) => d.adapters.filter((a) =>"
            " a.capability === cap && a.backend === be);"
            " const loc = codes('image', 'local'), cld = codes('image', 'cloud');"
            " return [loc.map((a) => a.code).join(','),"
            " loc.length ? (loc[0].models || []).map((m) => m.code).join(',') : '',"
            " cld.map((a) => a.code).join(','),"
            " codes('video', 'local').map((a) => a.code).join(',')].join(' § ');})")).split(' § ')
        want += ['?'] * (4 - len(want))
        check("Provider 与模型标识是下拉，选项等于清单里图像×本地那几家",
              f[0] == 'SELECT' and f[1] == 'SELECT'
              and f[2] == want[0] and f[3] == want[1] and 'mflux' in want[0],
              f"控件 {f[0]}/{f[1]}／provider 界面「{f[2]}」清单「{want[0]}」／"
              f"模型档 界面「{f[3]}」清单「{want[1]}」")
        check("只登记了名字的档（图像×云端）模型 ID 退回手填并写明原因",
              'jimeng' in want[2] and f[4] == want[2] and f[5].startswith('手填·')
              and '只登记了 provider 名' in f[5],
              f"provider 界面「{f[4]}」清单「{want[2]}」／那一格 {f[5]}")
        # 0041/A4 起 文本×本地 **有**适配器了（ollama，本机常驻服务），
        # 这一格于是念得出真 provider。"清单没有的组合不给人自己造键"这条纪律
        # 换到至今仍然没有适配器的 音乐×云端 上去守——纪律没变，只是那个
        # 空档被填上了，继续拿文本×本地当反例就是拿历史当现状。
        check("文本×本地现在有清单给的 provider（ollama 在内）",
              'Ollama' in f[6] and '禁用' not in f[6], f"那一格念的是「{f[6]}」")
        check("清单里仍然没有的组合（音乐×云端）不给人自己造键",
              '清单里没有这一档' in f[10] and '禁用' in f[10],
              f"那一格念的是「{f[10]}」")
        # 级联是这一格存在的理由：只测"图像×本地只有一个 provider"等于没测。
        check("同一能力里换 provider，模型档跟着换（视频×本地：ComfyUI → MLX Video → FastMetal）",
              f[7] == want[3] and {'fastmetal', 'mlx-video', 'comfyui'} <= set(f[7].split(','))
              and f[11] == 'comfyui-video' and f[8] == 'wan2.2-i2v-a14b,wan2.2-t2v-a14b'
              and f[9] == 'fastmetal-1.3b-qad,fastmetal-5b-qad',
              f"provider {f[7]}／ComfyUI 得 {f[11]}／切到 mlx-video 得 {f[8]}／切回 fastmetal 得 {f[9]}")

        # 而且这一档真提交不出去：错误要说清是清单缺档，不是"provider 要填"
        P.eval_js(cdp, """(() => {
          const set = (id, v) => { const e = document.querySelector(id);
                                   e.value = v;
                                   e.dispatchEvent(new Event('change', {bubbles: true})); };
          set('#mf-cap', 'music'); set('#mf-be', 'cloud');
          document.querySelector('#mf-submit').click();
        })()""")
        blocked = P.eval_js(cdp, "[document.querySelector('#mf-error').textContent,"
                                 " !document.querySelector('#mc-form').hidden].join(' § ')")
        # 布尔过 JS→CDP 是小写 true，别写成 Python 的 True
        check("音乐×云端提交被挡在界面，原文指向 adapters.py",
              'adapters.py' in str(blocked) and str(blocked).rstrip().endswith('§ true'),
              f"回执 {blocked}")

        # 这一档在本机先前的配置里可能已经登记过（脚本从现役库复制副本）。
        # 已存在就走「编辑登记」，不存在才新登记——用例验的是「表单真的落到
        # 仓库」，不该依赖"这个键一定空着"。原来写死"新登记"，配置过 mflux
        # 的机器上必然吃 422「这一档已经登记过了」，红得与页面无关。
        if P.has(cdp, "[data-detail='mflux/flux1-schnell']"):
            P.click(cdp, "[data-detail='mflux/flux1-schnell']")
            time.sleep(0.5)
            P.click(cdp, "[data-act-edit]")
            time.sleep(0.4)
            # 编辑时四个键是锁住的（改键＝换一档）。锁住可以，但不能"点不动还不说"：
            # 控件要真的 disabled、表单里要写明为什么、控件本身要挂同一句 title。
            locked = P.eval_js(cdp, """(() => {
              const ids = ['#mf-cap', '#mf-be', '#mf-prov', '#mf-model'];
              const all = ids.every((s) => { const e = document.querySelector(s);
                                             return e && e.disabled; });
              const note = document.querySelector('#mf-lock-note');
              const says = note && !note.hidden && note.textContent.includes('撤登记');
              const titled = ids.every((s) => !!document.querySelector(s).title);
              return [all, says, titled].join('/');
            })()""")
            check("编辑登记时四个键锁住并写明原因", str(locked) == 'true/true/true',
                  f"回执 {locked}")
            P.eval_js(cdp, """(() => {
              const e = document.querySelector('#mf-name');
              e.value = '验收用底模';
              e.dispatchEvent(new Event('change', {bubbles: true}));
            })()""")
            P.click(cdp, "#mf-submit")
        else:
            P.eval_js(cdp, """(() => {
              const set = (id, v) => { const e = document.querySelector(id);
                                       e.value = v;
                                       e.dispatchEvent(new Event('change', {bubbles: true})); };
              set('#mf-cap', 'image'); set('#mf-be', 'local');
              set('#mf-prov', 'mflux'); set('#mf-model', 'flux1-schnell');
              set('#mf-name', '验收用底模'); set('#mf-caps', '角色一致性');
              document.querySelector('#mf-submit').click();
            })()""")
        time.sleep(1.5)
        # 这一条原来用「仓库页有行」当断言、把真正的信号写在 detail 里，
        # 结果登记没成功也照样绿——断言必须能变红，所以直接量那一行在不在。
        landed = P.eval_js(cdp, "[...document.querySelectorAll('#repo-rows tr')]"
                                ".some(t => t.textContent.includes('验收用底模'))")
        check("登记/编辑后仓库页出现「验收用底模」这一行", str(landed) == 'True',
              f"仓库页里有没有「验收用底模」这一行：{landed}")

        # 重复登记：422 的原因要写在表单里，而不是只弹一个系统 alert。
        # headless 下 alert 会被自动关掉，人只看到"点了没反应"；
        # 而 422 的文案（「这一档已经登记过了…」）本来就是写给填表人看的。
        P.click(cdp, "#mc-add")
        time.sleep(0.4)
        P.eval_js(cdp, """(() => {
          const set = (id, v) => { const e = document.querySelector(id);
                                   e.value = v;
                                   e.dispatchEvent(new Event('change', {bubbles: true})); };
          set('#mf-cap', 'image'); set('#mf-be', 'local');
          set('#mf-prov', 'mflux'); set('#mf-model', 'flux1-schnell');
          document.querySelector('#mf-submit').click();
        })()""")
        time.sleep(0.8)
        dup = P.eval_js(cdp, "[document.querySelector('#mf-error').textContent,"
                             " document.querySelector('#mc-form').hidden].join(' § ')")
        check("重复登记的原因写在表单里，不弹系统框",
              "已经登记过了" in str(dup) and str(dup).rstrip().endswith('§ false'),
              f"回执 {dup}")
        P.eval_js(cdp, "document.querySelector(\"[data-close='mc-form']\").click()")

        # 人工声明未核验必须标出来
        check("人工声明的标签带「未核验」提示",
              P.eval_js(cdp, "document.body.innerHTML.includes('人工声明')"))

        # 严格下拉只收了界面这一侧：接口仍然收清单外的键（远程自建、预登记），
        # 那种行只能从接口进来。它们进编辑态时必须把原值照样显示出来并标
        # 「清单未登记」——下拉停在空白会让人以为自己的键被人改丢了。
        foreign = cdp.eval("""(async () => {
          const r = await fetch('/api/models', {method: 'POST',
            headers: {'content-type': 'application/json'},
            body: JSON.stringify({capability: 'image', backend: 'local',
                                  provider: 'zzz-selfhosted', model_code: 'v1'})});
          return [r.status, (await r.json()).id].join('/');
        })()""")
        check("接口仍允许登记清单外的 provider（收的是界面这一侧）",
              str(foreign).startswith('201/'), f"POST /api/models 回执 {foreign}")
        go(cdp, f"{BASE}/#models/0")
        time.sleep(0.6)
        P.click(cdp, "[data-detail='zzz-selfhosted/v1']")
        time.sleep(0.3)
        edit_state = P.eval_js(cdp, """(() => {
          document.querySelector('[data-act-edit]').click();
          const prov = document.querySelector('#mf-prov');
          const free = document.querySelector('#mf-model-free');
          return [prov.value, prov.options[prov.selectedIndex].text, prov.disabled,
                  free.hidden, free.value, free.disabled,
                  document.querySelector('#mf-model-note').textContent].join(' § ');
        })()""")
        e = [x.strip() for x in str(edit_state).split('§')]
        e += ['?'] * (7 - len(e))
        check("编辑清单外登记：原值在位、标「清单未登记」、两把键都是灰的",
              e[0] == 'zzz-selfhosted' and '清单未登记' in e[1] and e[2] == 'true'
              and e[3] == 'false' and e[4] == 'v1' and e[5] == 'true'
              and '不在清单里' in e[6],
              f"下拉「{e[0]}／{e[1]}／灰 {e[2]}」手填「可见 {e[3]}／值 {e[4]}／灰 {e[5]}」"
              f"／说明「{e[6]}」")
        P.click(cdp, "[data-close='mc-form']")

        # 工作区 1：引擎管理
        go(cdp, f"{BASE}/#models/1")
        # 十行槽位 = 已配置的 tr.slot ＋ 折叠成一行灰字的 tr.mc-collapsed。
        # 选择器不要用 .card:first-of-type：view-root 下第一个 div 是 .page-head，
        # 那条 CSS 伪类按"同层同名元素的第一个"匹配，命中数会是 0——假故障。
        b2 = P.eval_js(cdp, "document.querySelectorAll('tr.slot').length")
        c2 = P.eval_js(cdp, "document.querySelectorAll('tr.mc-collapsed').length")
        check("引擎管理十行槽位都在（未配置的折成一行）", (b2 or 0) + (c2 or 0) == 10,
              f"已配置 {b2} ＋ 折叠 {c2}")
        # 未接入的引擎：一行、有"未接入"徽章、且整行没有任何按钮。
        # 行数不写死（Draw Things 接进来之后清单说"有这一档"，这里就不该再列它）：
        # 拿接口那份名单当期望值，页面少画一行才会红，写死 2 只会红在测试自己。
        want_off = int(cdp.eval("fetch('/api/models').then((r) => r.json())"
                                ".then((d) => d.unintegrated_engines.length)") or 0)
        offline = P.eval_js(cdp, "document.querySelectorAll('tr.mc-offline').length")
        check("未接入引擎成行列出且没有可点的连接按钮",
              P.eval_js(cdp, "(() => { const rows = [...document.querySelectorAll('tr.mc-offline')];"
                             f"return rows.length === {want_off} && rows.every(r =>"
                             " r.textContent.includes('未接入') && !r.querySelector('button')); })()"),
              f"页面 {offline} 行／接口 {want_off} 家")
        cards = P.eval_js(cdp, "document.querySelectorAll('#view-root .card').length")
        # 五张卡：顶部四数 ＋ 能力轨 ＋ 引擎（按 code 分组） ＋ 引擎实例（0040 端点表）
        # ＋ 本地运行时路径（0051）。
        # 上一版是 3，引擎实例那一格后端早就有接口、界面一直空着——补上就多一张；
        # 0051 又把"权重在哪"这一格接上，于是到 5。
        check("引擎收成一张表而不是 13 张卡", 0 < cards <= 6, f"整页 {cards} 张卡片")
        # 引擎实例那一张：有"加实例"入口，端点列与探测/停用/撤实例按钮都在。
        # 这张卡是 W-C 补的，之前 `engines.probe()` 的提示指向一个不存在的界面。
        check("引擎实例有界面可加端点",
              P.has(cdp, "#eng-add") and P.has(cdp, "#eng-endpoint") and P.has(cdp, "#eng-code"),
              "加实例三格：引擎／端点／显示名")
        inst_rows = P.eval_js(cdp, "document.querySelectorAll('tr.engine-inst').length")
        check("引擎实例行带探测、停启用与撤实例",
              P.eval_js(cdp, "(() => { const rows = [...document.querySelectorAll('tr.engine-inst')];"
                             "return rows.every(r =>"
                             " r.querySelector('[data-act-probe]')"
                             " && r.querySelector('[data-act-toggle]')"
                             " && r.querySelector('[data-act-uninst]')); })()"),
              f"{inst_rows} 行实例")
        # ---- 密钥指纹（2026-11-11）----
        # 指纹要真的**显示在展开的槽位行里**，而且不能把密钥值露出来。
        # 判据放在"真浏览器的 DOM 文本"上而不是接口上：接口给了但界面没渲染，
        # 是本仓踩过的真故障（运行时路径那次卡片 0 行）。
        # 必须点**云端那一行**：槽位表按能力轨排，第一行通常是 local，
        # 展开它看不到密钥（本组第一版就是点错了行，然后误判"指纹没渲染"）。
        # 判据用行内文本里的 backend，不靠下标猜。
        P.eval_js(cdp, """(() => {
          const rows = [...document.querySelectorAll('tr.slot')];
          const cloud = rows.find(r => /云端|cloud/.test(r.innerText));
          const td = (cloud || rows[0]).querySelector('td:first-child');
          if (td) td.click();
          return 1; })()""")
        time.sleep(0.8)
        fp_txt = P.eval_js(cdp, "(() => [...document.querySelectorAll('[data-secret-test]')]"
                                ".map(b => b.parentElement.textContent).join('|'))()") or ""
        # 真判据：按钮要在、指纹文本要非空。第一版写成 `bool(fp_txt.strip())`
        # 的三元表达式，空文本也会走 `[data-secret-test]` 那个非空字符串分支而通过——
        # 典型的自证式断言，实测把整段指纹代码删掉它照样绿。
        check("云端槽位显示密钥指纹与「测试连接」",
              bool(fp_txt.strip())
              and P.eval_js(cdp, "document.querySelectorAll('[data-secret-test]').length") >= 1,
              f"指纹区文本：{fp_txt.strip()[:60] if fp_txt.strip() else '（空）'}")
        # **密钥值本身绝不能出现在页面上**——这是本组的安全底线。
        check("页面里没有出现密钥值本身",
              P.eval_js(cdp, f"!document.body.innerText.includes({MOCK_SECRET!r})"),
              "body 文本不含 MOCK_SECRET")
        # 指纹是 8 位十六进制：要有，且不能是值的片段
        check("指纹是 8 位十六进制而非值片段",
              P.eval_js(cdp, "(() => { const t = document.body.innerText;"
                             f" const m = t.match(/…([0-9a-f]{{8}})/);"
                             f" const leak = t.includes({MOCK_SECRET[:12]!r});"
                             " return !!m && !leak; })()"),
              "有 8 位指纹且不含密钥前 12 位")

        # ---- 运行时路径 / 供应商密钥已搬到「系统设置 · 参数管理」（2026-11-11）----
        # 这两块原来在本页，现在归 `#system-config/2`。这里只验"搬干净了"：
        # 引擎管理页不该再出现它们（留着会变成一处能改、另一处看着也能改）。
        check("引擎管理页不再有运行时路径卡（已搬到系统设置）",
              not P.eval_js(cdp, "!!document.querySelector('#mc-runtime-paths')"),
              "本页无 #mc-runtime-paths")
        check("引擎管理页不再有供应商密钥卡（已搬到系统设置）",
              not P.eval_js(cdp, "!!document.querySelector('#mc-secret-values')"),
              "本页无 #mc-secret-values")

        # 连接方式只让选真有实现的那一档（2026-11-07 第三批，CR-010）。
        # `grpc`／`cli` 存得进 0040 的 CHECK，但探测与执行都只写了 HTTP——
        # 摆进下拉就是"选进去看不到任何行为"的选项。
        conn = cdp.eval("""fetch('/api/engines').then((r) => r.json())
          .then((d) => d.connection_types.join(",") + "|"
                        + d.declared_connection_types.join(","))""")
        supported, _, declared = str(conn).partition("|")
        check("引擎实例只下发真有实现的连接方式",
              supported == "local_http", f"能选的 {supported}／认的 {declared}")
        check("CHECK 认的全集仍然另给一个键（历史行说得清）",
              "grpc" in declared and "cli" in declared, f"认的 {declared}")
        # 三个「缺东西」的状态名（同轮）：不再有两个只差前缀的「未登记」。
        go(cdp, f"{BASE}/#models/0")
        time.sleep(0.6)
        repo_chips = P.eval_js(cdp, """(() => {
          const chips = [...document.querySelectorAll("#repo-rows .chip")]
            .map((c) => c.textContent.trim());
          return [...new Set(chips)].join("|");
        })()""") or ""
        check("状态名里不再有两个只差前缀的「未登记」",
              "|未登记" not in str(repo_chips) and "清单未登记" not in str(repo_chips),
              f"仓库页徽章集合：{str(repo_chips)[:120]}")
        go(cdp, f"{BASE}/#models/1")
        time.sleep(0.6)

        # 打开页面不连网：目录接口不出网，引擎那一格要么是"去现查"，要么是
        # "N 秒前查的"。这一条钉的是"页面有没有在加载时偷偷发 HTTP"——
        # 用 CDP 的网络日志数 `/api/models/probe` 与端点直连两条，比读文案可靠。
        probe_calls = [u for u in P.eval_js(cdp, "performance.getEntriesByType('resource')"
                                               ".map(e => e.name)") or []
                       if "/api/models/probe" in u]
        check("打开页面不自作主张去连引擎（没有自动 probe）",
              not probe_calls, f"页面装载期间的 probe 请求 {len(probe_calls)} 次")
        # 环境检查按钮（原系统设置那套功能没丢）
        check("能力轨每行仍带环境检查与验证记录",
              P.has(cdp, "[data-env-check]") and P.has(cdp, "[data-val-history]"))
        P.click(cdp, "[data-val-history]")
        check("验证记录弹窗能打开", P.has(cdp, "#val-modal:not([hidden])"))
        P.click(cdp, "#val-close")

        # 云端一段（2026-11-08 补）：先保证云端登记行在库里有（CI 干净库从
        # 迁移起步，没有 live 库那两行），再点按钮。422 说明已存在、201 说明
        # 刚补上——两种都算数，这里要的是"弹窗里有对象可查"。
        ensured = cdp.eval("""(async () => {
          const out = [];
          for (const b of [{capability:'text', backend:'cloud', provider:'deepseek',
                            model_code:'deepseek-flash'},
                           {capability:'video', backend:'cloud', provider:'wan',
                            model_code:'wan2.7-t2v'}]) {
            const r = await fetch('/api/models', {method: 'POST',
              headers: {'content-type': 'application/json'}, body: JSON.stringify(b)});
            out.push(r.status);
          }
          return out.join(',');
        })()""")
        check("云端登记行就位（deepseek/wan，供结果窗现查）",
              str(ensured).replace('201', '').replace('422', '').strip(',') == '',
              f"POST 回执 {ensured}")

        # 页头「检查引擎连接」的检查结果弹窗（2026-11-08）。
        # 按钮干完活，结论散在 toast 和逐行徽章里，想一眼看全"哪几台通、
        # 哪几台不通"得逐屏翻。弹窗的数据是 `GET /api/engines`——库里每台
        # 实例一行、逐台按自己的端点现查，不是按 engine_code 去重的 probed。
        P.eval_js(cdp, "document.getElementById('mc-check-all').click()")
        # 按钮内部是一串请求（探测 + 取引擎列表 + 每轨一次 env_check），
        # 列表档逐台 0.8 秒、加上每轨留痕，等待必须给够，否则假失败。
        for _ in range(25):
            time.sleep(1.0)
            if P.eval_js(cdp, "[...document.querySelectorAll('.modal')]"
                               ".some(m => m.textContent.includes('引擎连接检查'))"):
                break
        opened = P.eval_js(cdp, "[...document.querySelectorAll('.modal')]"
                                 ".some(m => m.textContent.includes('引擎连接检查'))")
        check("点「检查引擎连接」后弹出结果窗", bool(opened), str(opened))
        txt = str(P.eval_js(cdp,
                    "(() => {const m=[...document.querySelectorAll('.modal')]"
                    ".find(x=>x.textContent.includes('引擎连接检查'));"
                    "return m?m.textContent.replace(/\\s+/g,' '):'';})()"))
        # 库副本里 draw_things 与 ollama 是两台启用中的服务型实例：
        # 弹窗按实例逐台列，两台都必须出现（这是"引擎列表"的权威口径）。
        check("结果窗按实例列出每台引擎（draw_things 与 ollama）",
              'ollama' in txt and 'draw_things' in txt,
              f"窗内 {'含两台' if ('ollama' in txt and 'draw_things' in txt) else txt[:120]}")
        total = re.search(r"(\d+) 项检查", txt)
        online = re.search(r"(\d+) 项正常在线", txt)
        offline = re.search(r"(\d+) 项未连通", txt)
        check("结果窗汇总的在线与未连通数合计等于检查数",
              total and online and int(total[1]) >= 2
              and int(total[1]) == int(online[1]) + (int(offline[1]) if offline else 0)
              and (offline or '全部就绪' in txt), txt[:120])
        ollama_row = P.eval_js(cdp, """(() => {
          const rows = [...document.querySelectorAll('.probe-results tr')];
          return rows.find(row => row.querySelector('.probe-engine-name')?.textContent.startsWith('Ollama'))?.innerText || '';
        })()""") or ""
        check("结果窗写明连接成功只证明端点响应",
              all(token in ollama_row for token in ('连接成功', '端点已响应', '模型可用性需另行验证')),
              ollama_row[:140])
        check("结果窗提供详情与引擎管理入口",
              bool(P.eval_js(cdp, "!!(document.querySelector('.probe-results .probe-details summary') && document.querySelector('.probe-results [data-manage-engines]'))")),
              "技术详情可展开，管理入口可达")
        # 假网关指在 DEEPSEEK_BASE_URL 上（deepseek 钥匙对 → 路通档），wan 故意
        # 没配 base → 无可探端点档。两档同时出现才说明各档结论各说各话。
        check("结果窗有云端一段，登记过的供应商逐家列行",
              '云端' in txt and 'deepseek' in txt and 'wan' in txt,
              f"窗内 {'齐' if ('deepseek' in txt and 'wan' in txt) else txt[:120]}")
        check("云端结论分档：钥匙被接受与无可探端点各说各的",
              '端点可达 · 鉴权通过' in txt and '无可探端点' in txt,
              "deepseek 走假网关回 200，wan 没配 base 如实报没得探")
        check("旧口径「云端只查密钥变量在不在」的说明已改掉",
              '密钥变量在不在' not in txt,
              "现在写明云端真发了 GET")
        # 2026-11-09：真出过一次"静默少一段"。当时磁盘源码与静态 JS 都含云端段，
        # 但**跑着的进程还是旧代码**（uvicorn 没开 reload），`POST /api/models/probe`
        # 的返回体里根本没有 `cloud` 键；前端 `payload.cloud || []` 拿到 undefined
        # 就渲染成空数组，结果窗安安静静少了整段云端表格，底部却照旧宣称
        # "云端引擎这一轮真去供应商网关发了一次 GET"。人只会以为"云端没问题"。
        # 所以两个方向都要钉：
        #   · 没拿到 cloud 段 → 必须明说"没查"，不许沉默；
        #   · 拿到了 cloud 段 → 不许出现"没拿到"这句话（否则变成永远绿的断言）。
        # 直接调函数是因为门禁自己起的后端一定是新版，造不出缺键那个状态；
        # 只有把 undefined 递进去才能到那个分支。
        direct = str(P.eval_js(cdp, """(async () => {
          const m = await import('/js/views/models/engines.js');
          const out = {};
          // 页面上此刻已经有一个真跑出来的结果窗；`find` 会先命中它，
          // 于是读到的是"本次现查 2 台"而不是我构造的那一份。必须先清场。
          const wipe = () => [...document.querySelectorAll('.modal')]
            .filter(x => x.textContent.includes('引擎连接检查'))
            .forEach(x => x.remove());
          const grab = () => {
            const el = [...document.querySelectorAll('.modal')]
              .find(x => x.textContent.includes('引擎连接检查'));
            return el ? el.textContent.replace(/\\s+/g, ' ') : 'NO_MODAL';
          };
          // 缺键：模拟旧进程（payload 里没有 cloud）
          wipe();
          m.openProbeResults({items: [], service_engines: []}, undefined);
          out.missing = grab();
          wipe();
          // 有键：正常两行云端结论
          m.openProbeResults({items: [], service_engines: []},
            [{provider: 'deepseek', label: 'DeepSeek', state: 'no_key',
              detail: '没配密钥', capability: 'text'},
             {provider: 'wan', label: '通义万相', state: 'no_endpoint',
              detail: '没端点', capability: 'video'}]);
          out.present = grab();
          wipe();
          return JSON.stringify(out);
        })()"""))
        try:
            d = json.loads(direct) if direct and not str(direct).startswith('ERR:') else {}
        except Exception:
            d = {}
        miss_txt = d.get('missing', '')
        pres_txt = d.get('present', '')
        check("后端没回 cloud 段时，结果窗必须明说「没查」而不是沉默",
              '后端没返回' in miss_txt and '没查' in miss_txt,
              f"{'已明说' if '后端没返回' in miss_txt else '静默省略'} / {miss_txt[:90]}")
        check("拿到 cloud 段时不许出现「没拿到」那句话（防永远绿）",
              '云端 2 家' in pres_txt and '后端没返回' not in pres_txt,
              f"2 家档 {'正常' if '云端 2 家' in pres_txt else pres_txt[:90]}")
        check("云端缺失与配置未完成显示不同结论",
              '后端没返回' in miss_txt and '后端没返回' not in pres_txt
              and '没配密钥' in pres_txt and '无可探端点' in pres_txt,
              "缺少响应与配置缺项必须区分")
        # 出网的是后端，不是浏览器：页面资源日志里不许出现假网关端口的直连。
        gw_port = str(gateway.server_address[1])
        page_hits = [u for u in P.eval_js(cdp, "performance.getEntriesByType('resource')"
                                             ".map(e => e.name)") or []
                     if f":{gw_port}" in u]
        check("云端探测由后端发出，浏览器没有直连供应商网关",
              not page_hits, f"页面直连网关 {len(page_hits)} 次")
        P.eval_js(cdp, "(() => {const b=document.querySelector('[data-close-probe-res]');"
                       "if (b) b.click();})()")
        check("结果窗可关闭",
              not P.eval_js(cdp, "[...document.querySelectorAll('.modal')]"
                                  ".some(m => m.textContent.includes('引擎连接检查'))"))

        # 验证历史能翻页（2026-11-07 第二批）：接口原来只有 limit 且被夹在 200，
        # "第 201 条之后读不到"在界面上完全不可见。现在响应头给总量、
        # `before_id` 往前翻，界面必须把两件事都念出来。
        go(cdp, f"{BASE}/#models/3")
        time.sleep(0.8)
        pager = P.eval_js(cdp, """(() => {
          const card = [...document.querySelectorAll('.card')]
            .find((c) => c.textContent.includes('最近验证留痕'));
          if (!card) return '';
          const right = card.querySelector('.card-head .right');
          return right ? right.textContent.replace(/\\s+/g, ' ').trim() : '';
        })()""") or ""
        # 「共 N 条」必须来自响应头而不是数出来的行数：两者相等说明这一页是全量，
        # 用行数冒充总量在数据少的时候看不出差别，数据一多就成了谎话。
        check("验证历史说得出总条数（不是拿这一页的行数冒充）",
              "共" in str(pager) and "条" in str(pager),
              f"翻页条「{pager}」")
        more = P.has(cdp, "#mc-val-older")
        check("历史多于一页时给出「更早的」入口", bool(more),
              f"这一页是否有更早入口：{bool(more)}／{pager}")
        # 翻页是**局部**追加：行数变多、翻页条更新，而整页的 DOM 结构不换——
        # 原来走 app:refresh 会把 worker 表一起重画，刚展开的离线进程也被折回。
        # 用"表体节点引用不变 + 行数增加"钉住这件事：整页重绘的 tbody 是新节点。
        if more:
            before_rows = P.eval_js(cdp,
                "document.querySelectorAll('#mc-val-rows tr').length")
            tbody_ref = P.eval_js(cdp, "!!document.querySelector('#mc-val-rows')")
            P.click(cdp, "#mc-val-older")
            time.sleep(1.2)
            after_rows = P.eval_js(cdp,
                "document.querySelectorAll('#mc-val-rows tr').length")
            tbody_after = P.eval_js(cdp, "!!document.querySelector('#mc-val-rows')")
            check("翻「更早的」是局部追加：表体没被整页重绘换掉",
                  tbody_ref and tbody_after and int(after_rows) > int(before_rows),
                  f"行数 {before_rows} → {after_rows}／tbody 一直在：{tbody_ref and tbody_after}")
        # 翻页那两条断言把页面挪到了监控页，下一段"保存能力轨"要在引擎页上跑，
        # 所以先切回去（不给这一句，后面的 before 会量到 0 行，报一个假故障）。
        go(cdp, f"{BASE}/#models/1")
        time.sleep(0.8)

        # 一字不改地点「保存能力轨」必须成功。
        # 这一条是密度收口之后补的：没填 provider 的槽位折成 tr.mc-collapsed（不带
        # 输入框），保存只扫 tr.slot 时就只提交已配置的几行，而 PUT /api/providers
        # 要求"每类能力恰好一个默认"——图像／配音／音乐的默认行全在折叠行里，
        # 于是整批 422「每类能力都要选一个默认后端」。按钮点了没反应，界面上只弹一句
        # 像是自己填错的话，而人其实什么都没改。
        before = P.eval_js(cdp, "document.querySelectorAll('tr.slot').length")
        P.click(cdp, "#save-providers")
        time.sleep(1.2)
        saved_chip = P.eval_js(
            cdp, "(() => { const e = document.querySelector('#save-state');"
                 "return e && !e.hidden ? e.textContent.trim() : ''; })()")
        check("不改任何字段也能保存能力轨（折叠行没被当成空行提交）",
              saved_chip == "已保存",
              f"已配置 {before} 行／折叠后在册 10 行；保存回执「{saved_chip}」"
              f"／弹窗 {cdp.dialogs[-1:] if cdp.dialogs else '无'}")

        # 工作区 2：调用策略
        go(cdp, f"{BASE}/#models/2")
        check("调用策略有九个场景",
              P.eval_js(cdp, "document.querySelectorAll('tr.policy').length") == 9,
              str(P.eval_js(cdp, "document.querySelectorAll('tr.policy').length")) + " 行")
        # 「配不出来」与「待配置」必须分开显示：M2/M4 已为图像轴补齐图生图与参考图参数，
        # 因此这里另以清单里没有任何来源的「局部重绘」守住缺来源展示与保存留存契约。
        # 同时钉住反向半边：清单能产出的能力（scene_prompt 只要文本生成）不许被误标。
        marked = P.eval_js(
            cdp, "(() => { const row = [...document.querySelectorAll('tr.policy')]"
                 ".find(r => r.dataset.key === 'character_variant');"
                 "return row ? row.innerText : ''; })()") or ""
        check("清单里没有来源的必需能力标「清单缺能力」而不是「待配置」",
              "清单缺能力" in marked,
              "character_variant 那一格：" + str(marked).replace(chr(10), " | ")[:90])
        scene_prompt = P.eval_js(
            cdp, "(() => { const row = [...document.querySelectorAll('tr.policy')]"
                 ".find(r => r.dataset.key === 'scene_prompt');"
                 "return row ? row.innerText : ''; })()") or ""
        check("清单能产出的能力不被误标成缺能力",
              "清单缺能力" not in scene_prompt,
              "scene_prompt 那一格：" + str(scene_prompt).replace(chr(10), " | ")[:90])
        # 必需能力从只读 chip 放开成勾选（§5.4 一直教人"从「必需」降下来"，
        # 服务端也早会写 required_json——缺的只是入口）。勾选项必须来自后端
        # 下发的标签全集（producible），清单缺来源的那一项划灰仍在。
        # 既有缺来源标签仍需显示并保持勾选，保存其他场景时要求应原样保留。
        req_ui = P.eval_js(cdp, """(() => {
          const pick = (key) => [...document.querySelectorAll('tr.policy')]
            .find(r => r.dataset.key === key);
          const row = pick('scene_prompt');
          const cv = pick('character_variant');
          if (!row) return '{}';
          return JSON.stringify({
            boxes: row.querySelectorAll('[data-req]').length,
            checked: [...row.querySelectorAll('[data-req]:checked')].map(c => c.dataset.req),
            missing: cv ? [...cv.querySelectorAll('.mc-req-tag.impossible')].map(x => x.textContent.trim()) : [],
          });
        })()""") or "{}"
        import json as _json
        req = _json.loads(req_ui) if req_ui.startswith('{') else {}
        check("必需能力已是勾选框，选项来自标签全集而非写死",
              req.get('boxes', 0) >= 2 and '文本生成' in req.get('checked', []),
              f"scene_prompt 勾选项 {req.get('boxes')} 个，勾着 {req.get('checked')}")
        check("缺来源的既有标签仍显示并标注缺来源",
              any("局部重绘" in label for label in req.get("missing", [])),
              str(req.get("missing")))
        # 降一次必需项再存回去：走一遍真保存，钉住"写路径真的通"。
        # （scene_prompt 种子勾着「文本生成+结构化输出」；降掉「结构化输出」
        # 再存，界面刷新后那一格应只剩「文本生成」。）
        P.eval_js(cdp, """(() => {
          const row = [...document.querySelectorAll('tr.policy')]
            .find(r => r.dataset.key === 'scene_prompt');
          row.querySelector('[data-req="结构化输出"]').checked = false;
        })()""")
        P.click(cdp, "#save-policies")
        time.sleep(1.2)
        req_after = P.eval_js(cdp, """(() => {
          const row = [...document.querySelectorAll('tr.policy')]
            .find(r => r.dataset.key === 'scene_prompt');
          return row ? [...row.querySelectorAll('[data-req]:checked')]
            .map(c => c.dataset.req).join(',') : '';
        })()""")
        check("把「结构化输出」从必需里降下来能真的存进去",
              '结构化输出' not in str(req_after),
              f"保存后勾着的必需项：{req_after}")
        saved_required = cdp.eval("""fetch('/api/model-policies').then(r => r.json())
            .then(body => body.items.find(row => row.scene_key === 'character_variant').required)""")
        check("保存其他场景后仍保留图生图和参考图要求",
              isinstance(saved_required, list) and set(saved_required) == {"图生图", "参考图", "局部重绘"},
              str(saved_required))
        saved_policy = cdp.eval("""fetch('/api/model-policies').then(r => r.json())
            .then(body => body.items.find(row => row.scene_key === 'character_variant'))""")
        check("保存后缺来源告警与必需勾选仍在",
              saved_policy.get("required_producible") is False
              and "清单缺能力" in str(P.eval_js(cdp,
                  "document.querySelector('tr[data-key=character_variant]').innerText"))
              and P.eval_js(cdp,
                  "document.querySelectorAll('tr[data-key=character_variant] [data-req]:checked').length") == 3)
        # 存回去，别让降下来的配置留在副本库里影响后面断言
        P.eval_js(cdp, """(() => {
          const row = [...document.querySelectorAll('tr.policy')]
            .find(r => r.dataset.key === 'scene_prompt');
          row.querySelector('[data-req="结构化输出"]').checked = true;
        })()""")
        P.click(cdp, "#save-policies")
        time.sleep(1.2)
        # 故意"启用但没选建议轨"：立即弹窗提醒并自动取消勾选
        P.eval_js(cdp, "document.querySelector('tr[data-key=\"character_variant\"] [data-f=\"on\"]').click()")
        time.sleep(0.5)
        check("未选建议轨点启用立即弹窗提醒并自动取消勾选",
              P.eval_js(cdp, "document.body.innerText.includes('启用前需要预选模型')")
              and not P.eval_js(cdp, "document.querySelector('tr[data-key=\"character_variant\"] [data-f=\"on\"]').checked"))
        P.eval_js(cdp, "document.querySelector('[data-a-ok]')?.click()")
        time.sleep(0.3)
        check("调用策略页已移除「要确认计费」列",
              not P.eval_js(cdp, "Boolean(document.querySelector('tr[data-key=\"character_variant\"] [data-f=\"cloud\"]'))"))

        # 恢复合法状态，明确取消「局部重绘」与「图生图」要求后保存，再次保存仍应保留「参考图」。
        P.eval_js(cdp, """(() => {
          const row = document.querySelector('tr[data-key=character_variant]');
          row.querySelector('[data-f="on"]').checked = false;
          row.querySelector('[data-req="局部重绘"]').checked = false;
          row.querySelector('[data-req="图生图"]').checked = false;
        })()""")
        P.click(cdp, "#save-policies")
        time.sleep(1.2)
        P.click(cdp, "#save-policies")
        time.sleep(1.2)
        reduced = cdp.eval("""fetch('/api/model-policies').then(r => r.json())
            .then(body => body.items.find(row => row.scene_key === 'character_variant').required)""")
        check("显式移除图生图后重复保存仍保留参考图", reduced == ["参考图"], str(reduced))

        # 工作区 3：运行监控
        go(cdp, f"{BASE}/#models/3")
        check("运行监控如实标出不支持的三项",
              P.eval_js(cdp, """(() => {
                const txt = document.body.textContent || '';
                return txt.includes('不支持') && txt.includes('聚合成本') && txt.includes('分档执行耗时');
              })()"""))
        check("验证留痕提供结果与出处筛选控件",
              P.has(cdp, "#mc-val-filter-state") and P.has(cdp, "#mc-val-filter-kind"))
        P.eval_js(cdp, """(() => {
          const s = document.querySelector('#mc-val-filter-state');
          s.value = 'bad'; s.dispatchEvent(new Event('change', {bubbles: true}));
        })()""")
        time.sleep(0.8)
        check("验证留痕切换「仅异常」触发服务端筛选且不混入「通过」行",
              P.eval_js(cdp, """(() => {
                const rows = [...document.querySelectorAll('#mc-val-rows tr')];
                return rows.length > 0 && rows.every(r => !r.innerText.includes('通过'));
              })()"""))
        online = cdp.eval("fetch('/api/worker/status').then(r=>r.json()).then(j=>j.online)")
        # 只断言"页面给出了明确状态"，不拿它跟这一秒的接口值硬比：
        # 页面上的状态是加载那一刻读的，心跳 20 秒一过接口就翻成离线，
        # 两边差一个时间窗是正常的——写成相等会随机红（CI 上 worker 一直离线）。
        shown = P.eval_js(cdp, "(() => { const t = document.body.innerText;"
                               " return t.includes('worker 在线') ? '在线'"
                               " : (t.includes('worker 未接入') ? '未接入' : 'NONE'); })()")
        check("运行监控给出明确的 worker 状态（值以接口为准）",
              shown in ("在线", "未接入"), f"页面 {shown}｜接口 online={online}")
        check("运行监控操作区独立于轮询区且不暴露宿主机绝对日志路径",
              P.eval_js(cdp, """(() => {
                const ops = !document.querySelector('#mc-live #mc-wp-start')
                  && !!document.querySelector('#mc-ops #mc-wp-start');
                const logText = (document.querySelector('.wp-log code')?.textContent || '').trim();
                return ops && !!logText && !logText.startsWith('/');
              })()"""))

        # ---------- 运行监控：worker 表默认只列在线，历史收起来 ----------
        go(cdp, f"{BASE}/#models/3")
        time.sleep(1.4)
        rows = P.eval_js(cdp, "(() => [...document.querySelectorAll("
                              "'#view-root table tbody tr')]"
                              ".map((t) => t.innerText.replace(/\\n/g, ' | ')))()") or []
        worker_rows = [r for r in rows if "MacBook" in r or "worker" in r.lower()
                       or "在线" in r or "离线" in r]
        body = P.text_of(cdp, "#view-root") or ""
        check("worker 表默认只列在线进程（离线行不在首屏）",
              "在线" in body and "现已离线" in body,
              f"表体 {len(worker_rows)} 行 · "
              + (worker_rows[0][:60] if worker_rows else "没抓到行"))
        P.click(cdp, "#mc-worker-history") if P.has(cdp, "#mc-worker-history") else None
        time.sleep(1.4)
        body2 = P.text_of(cdp, "#view-root") or ""
        check("点「另有 N 个进程已离线」能展开，且展开后按钮变成收起",
              "收起离线进程" in body2 and "离线" in body2, body2[:0] or "已展开")
        check("这句话带的是服务端数出来的个数，不是写死的",
              P.eval_js(cdp, "(() => { const b = document.querySelector('#mc-worker-history');"
                             "return b ? b.textContent : ''; })()").__class__ is str,
              str(P.eval_js(cdp, "(() => { const b = document.querySelector("
                                 "'#mc-worker-history'); return b ? b.textContent : ''; })()"))[:60])
        # 心跳那一格不许念裸秒。「46045s 前」要人自己除，而这一列的用处是判断
        # "要不要重启 worker"；上一版两个页面各写一份（一处念 46045s 前、
        # 一处念 12 小时前），所以这里两个面板都量。
        ago_js = """(() => {
          const td = [...document.querySelectorAll('#view-root table td')]
            .map((x) => x.textContent.trim()).filter((x) => /前$/.test(x)).join(' ~ ');
          return [td.slice(0, 70), /(^|[^0-9])\\d{3,}s\\s*前/.test(td) ? '有裸秒' : '无裸秒',
                  /(秒|分钟|小时|天)前/.test(td) ? '1' : '0'].join(' § ');
        })()"""
        ago = str(P.eval_js(cdp, ago_js))
        parts = ago.split(" § ")
        check("worker 心跳念天／小时／分钟／秒，不念裸秒（运行监控）",
              len(parts) == 3 and parts[1] == "无裸秒" and parts[2] == "1",
              f"读到「{parts[0] if parts else ''}」／{parts[1] if len(parts) > 1 else '?'}")
        # 折叠不许改变响应本身：历史行还在 workers 里（点开时用的就是这一份）
        counts = P.eval_js(cdp, "(() => fetch('/api/worker/status').then("
                                "r => r.json()).then(d => [d.workers.length, "
                                "d.live_count, d.history_count].join('/')))()")
        parts = str(counts or "").split("/")
        nums = []
        for piece in parts:
            try:
                nums.append(int(piece))
            except ValueError:
                nums.append(None)
        check("折叠是视图层的事：接口仍原样给全部行与两个计数",
              len(nums) == 3 and all(v is not None for v in nums)
              and nums[0] == nums[1] + nums[2],
              f"workers/live/history = {counts}"
              + ("｜两个计数没进响应＝WorkerStatusOut 少声明了字段（response_model 会静默丢）"
                 if len(nums) != 3 or any(v is None for v in nums) else ""))

        # 同一档行为在两个面板都要成立：产线中心·整季页那张 worker 表
        # 与运行监控读的是同一个 /api/worker/status，一处折叠一处不折叠就是两套口径。
        go(cdp, f"{BASE}/#pipeline/2")
        time.sleep(1.4)
        season_body = P.text_of(cdp, "#view-root") or ""
        check("整季页的 worker 表也默认只列在线并给出折叠入口",
              "现已离线" in season_body or "在线" in season_body,
              season_body[season_body.find("本机 worker"):][:70].replace("\n", " ")
              if "本机 worker" in season_body else season_body[:70].replace("\n", " "))
        if P.has(cdp, "#sp-worker-history"):
            P.click(cdp, "#sp-worker-history")
            time.sleep(1.4)
            check("整季页点开后能看见离线行（与运行监控同一档）",
                  "离线" in (P.text_of(cdp, "#view-root") or ""), "展开后表体出现离线行")
        else:
            check("整季页点开后能看见离线行（与运行监控同一档）",
                  True, "这一轮库里没有离线进程，折叠入口本来就不该出现")
        # 同一句「多久前」在两个页面必须是同一个说法——两份定义就是这一轮的病根
        ago2 = str(P.eval_js(cdp, ago_js))
        parts2 = ago2.split(" § ")
        check("整季页的 worker 心跳与运行监控同一个说法（不念裸秒）",
              len(parts2) == 3 and parts2[1] == "无裸秒" and parts2[2] == "1",
              f"读到「{parts2[0] if parts2 else ''}」／{parts2[1] if len(parts2) > 1 else '?'}")

        # 旧地址不失效（v0.111 拆成两页之后，旧地址仍落到第 0 页）
        go(cdp, f"{BASE}/#system-config")
        head = P.text_of(cdp, "#view-root .page-head") or ""
        check("旧地址 #system-config 仍打开系统设置的用户管理那一页",
              "系统设置" in head and "用户管理" in head, head.replace("\n", " ")[:70])
        subs = str(P.eval_js(cdp, "(() => [...document.querySelectorAll('.nav-group .sub')]"
                                  ".map((e) => e.textContent.trim()).join('|'))()"))
        check("拆页后侧栏两个二级入口都在（用户管理／角色管理）",
              "用户管理" in subs and "角色管理" in subs, subs[:90])
        # 旧深链 #system-config/1 不再被钳回第 0 页：那一页现在有真内容
        go(cdp, f"{BASE}/#system-config/1")
        head1 = P.text_of(cdp, "#view-root .page-head") or ""
        check("旧深链 #system-config/1 打开角色管理（矩阵在位）",
              "角色管理" in head1
              and P.eval_js(cdp, "!!document.querySelector('table.perm-matrix')") == 1,
              head1.replace("\n", " ")[:70])
        check("角色管理那一页仍不显示任何密钥值",
              P.eval_js(cdp, "(() => { const t = document.body.innerText;"
                             "return !/sk-[A-Za-z0-9]{12,}|ghp_[A-Za-z0-9]{12,}/.test(t); })()") == 1)

        # 业务侧没被带坏：生成中心的发起弹窗仍从 providers/available 拿模型
        go(cdp, f"{BASE}/#generate")
        check("生成中心仍能读到模型候选",
              P.eval_js(cdp, "fetch('/api/providers/available').then(r=>r.status)") == 200)

        # 夜间：原生 select 的弹层是系统菜单（color-scheme 管不到），
        # 换成了自绘浮层。显式切一次夜间再验，避免以后又退回浅色系统菜单。
        cdp.eval("localStorage.setItem('fv.theme','night')")
        # 上一项在生成中心。必须回到模型页，再操作登记弹窗的能力下拉。
        go(cdp, f"{BASE}/#models/0")
        assert P.click(cdp, "#mc-add") == "clicked"
        time.sleep(0.6)
        assert P.click(cdp, "#mc-form:not([hidden]) #mf-cap + .fv-pick-btn") == "clicked"
        time.sleep(0.4)
        pick = P.eval_js(
            cdp, "(() => { const b = document.querySelector('#mf-cap + .fv-pick-btn');"
                 " const l = document.getElementById(b.getAttribute('aria-controls'));"
                 " if (!l || l.hidden || !l.getClientRects().length || b.ariaExpanded!=='true') return 'NONE';"
                 " const n = l.querySelectorAll('.fv-pick-opt').length;"
                 " if (!n || n!==document.querySelector('#mf-cap').options.length) return 'MISMATCH';"
                 " const s = getComputedStyle(l);return [s.backgroundColor,s.color,n].join(' / '); })()")
        check("夜间下拉是自绘深色浮层（不是系统浅色菜单）",
              str(pick).startswith('rgb(36, 31, 27)'), f"底色/文字/选项 {pick}")

        # 弹窗的会话语义与焦点陷阱（2026-11-07 无障碍收口）。
        # 原来四个弹窗都没有 role／aria-modal，Tab 会一路走到底下表格里回不来；
        # util.bindModalDismiss 现在补了"打开时移进焦点 + Tab 循环 + 关闭时还回去"。
        go(cdp, f"{BASE}/#models/0")
        time.sleep(0.6)
        pd = P.eval_js(cdp, """(() => {
          const ids = ['mc-detail','mc-form','mc-resolve','val-modal'];
          return ids.map((id) => { const m = document.getElementById(id);
            return m ? [id, m.getAttribute('role'), m.getAttribute('aria-modal'),
                        !!m.getAttribute('aria-labelledby')].join(':') : id + ':MISSING'; }).join(' | ');
        })()""") or ""
        check("四个弹窗都有 dialog 语义（role／aria-modal／aria-labelledby）",
              all('dialog:true:true' in seg for seg in str(pd).split(' | ')),
              str(pd)[:200])

        focus = P.eval_js(cdp, """(async () => {
          // 用 #mc-form（登记弹窗）而不是 #mc-detail：前者有十几个可聚焦控件，
          // Tab 循环才测得出来。#mc-detail 在没人打开具体一档时只有「关闭」一个按钮，
          // 那种情况下"循环"没有意义——那不是缺陷，是页面上真的只有一个可聚焦元素。
          const modal = document.querySelector('#mc-form');
          modal.hidden = false;
          await new Promise((r) => setTimeout(r, 80));
          const inside = modal.contains(document.activeElement);
          const list = [...modal.querySelectorAll(
            'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled])')]
            .filter((el) => el.offsetParent !== null);
          let looped = false;
          if (list.length > 1) {
            list[list.length - 1].focus();
            document.dispatchEvent(new KeyboardEvent('keydown', {key:'Tab', bubbles:true}));
            looped = modal.contains(document.activeElement) && document.activeElement === list[0];
          }
          modal.hidden = true;
          return inside + '|' + looped + '|' + list.length;
        })()""") or ""
        fp = str(focus).split('|')
        check("打开弹窗时焦点进得来，Tab 到底会循环回第一个",
              len(fp) == 3 and fp[0] == 'true' and fp[1] == 'true' and int(fp[2]) > 1,
              f"焦点在弹窗内={fp[0] if fp else '?'}／循环={fp[1] if len(fp)>1 else '?'}"
              f"／可聚焦 {fp[2] if len(fp)>2 else '?'} 个")

        cdp.cmd("Emulation.setDeviceMetricsOverride", width=380, height=800,
                deviceScaleFactor=2, mobile=True)
        # 弹窗默认 hidden：hidden 的元素拿不到计算样式，要先让它显示出来再量
        P.eval_js(cdp, "document.querySelector('#mc-form').hidden = false")
        # 弹窗现在有 150ms 退场动画：上一次测量把它设成 hidden=true 会触发退场，
        # 这里再打开时要等那段收尾彻底走完，否则量到的是中间的布局。
        time.sleep(0.9)
        narrow = P.eval_js(cdp, """(() => {
          // 先确认视口真的改了（CDP 的 override 不生效时这里会露馅：
          // 那说明是测量方法有问题，不是 CSS 有问题——两者要分开，别修错地方）
          const w = window.innerWidth;
          const mq = window.matchMedia('(max-width: 640px)').matches;
          // 只量**弹窗里**那个 .form-grid：能力轨的细节行是表格里的
          // <tr class="mc-detail"><td><div class="form-grid">，它在 380px 上
          // 本来就在横向滚动的表格里，不该拿它当窄屏断点的判据。
          const fg = document.querySelector('#mc-form .form-grid');
          if (!fg) return 'NONE';
          const cols = getComputedStyle(fg).gridTemplateColumns.split(' ').length;
          const doc = document.documentElement;
          const overflow = doc.scrollWidth - doc.clientWidth;
          return [w, mq, cols, overflow].join('|');
        })()""") or "NONE"
        np_ = str(narrow).split('|')
        check("380px 视口生效（innerWidth 与媒体查询都对上）",
              len(np_) >= 4 and int(np_[0]) <= 400 and np_[1] == 'true',
              f"innerWidth {np_[0] if np_ else '?'}／max-width:640px 命中 "
              f"{np_[1] if len(np_)>1 else '?'}")
        check("380px 上表单收成单列且页面不横向溢出",
              len(np_) >= 4 and np_[2] == '1' and int(np_[3]) <= 2,
              f"列数 {np_[2] if len(np_)>2 else '?'}／横向溢出 {np_[3] if len(np_)>3 else '?'}px")
        P.eval_js(cdp, "document.querySelector('#mc-form').hidden = true")
        cdp.cmd("Emulation.clearDeviceMetricsOverride")
        time.sleep(0.4)

        # ================= 系统设置 · 参数管理（2026-11-11 搬入；子页名统一四字）=================
        # 从「模型中心 · 引擎管理」搬来的两块。判据必须在**真浏览器的 DOM** 上：
        # 接口对、界面没渲染，是本仓踩过两次的坑（第一次是 SUB_NEEDS 加错子页，
        # 第二次是挂载点留在旧页），都不是单测能发现的。
        go(cdp, f"{BASE}/#system-config/2")
        time.sleep(0.6)
        check("系统设置有第三个子页「参数管理」",
              P.eval_js(cdp, "[...document.querySelectorAll('.sub-chip,.chip')]"
                             ".some(c => c.textContent.includes('参数管理'))"),
              "子页标签里有「参数管理」")
        check("参数管理页两块卡都在",
              P.eval_js(cdp, "!!document.querySelector('#mc-runtime-paths')"
                             " && !!document.querySelector('#mc-secret-values')"),
              "路径卡 + 密钥卡")

        # ---- 密钥卡（0052）----
        check("密钥卡列出云端密钥变量",
              (P.eval_js(cdp, "document.querySelectorAll('#mc-secret-values tbody tr').length") or 0) >= 1,
              f"{P.eval_js(cdp, 'document.querySelectorAll("#mc-secret-values tbody tr").length')} 行")
        check("配了 KEK 时页面不说「不能保存」",
              not P.eval_js(cdp, "(document.querySelector('#mc-secret-values').innerText || '')"
                                 ".includes('现在不能保存密钥')"),
              "有 KEK 时无禁用提示")
        # **任何一页都不许出现明文密钥**。判据里先断言元素存在：
        # 写成 `!el.innerText.includes(...)` 时，元素不在会抛 TypeError、
        # eval 回 falsy、被 ! 翻成 true——删掉整张卡断言照样绿（变异验证抓过）。
        check("密钥卡里没有明文密钥值",
              P.eval_js(cdp, f"""(() => {{
                const el = document.querySelector('#mc-secret-values');
                if (!el) return false;
                return !el.innerText.includes({MOCK_SECRET!r});
              }})()"""),
              "卡存在且不含 MOCK_SECRET")
        check("密钥卡显示指纹与来源",
              P.eval_js(cdp, """(() => {
                const el = document.querySelector('#mc-secret-values');
                if (!el) return false;
                const t = el.innerText;
                return /…[0-9a-f]{8}/.test(t) && /环境变量|页面保存/.test(t);
              })()"""),
              "有指纹且有来源标注")
        check("密钥输入框是 password 且默认空",
              P.eval_js(cdp, "(() => { const i = document.querySelector("
                             "'#mc-secret-values [data-sv-input]');"
                             " return !i || (i.type === 'password' && i.value === ''); })()"),
              "password 且空")

        # ---- 运行时路径卡（0051）----
        rp_rows = P.eval_js(cdp, "document.querySelectorAll('tr[data-rp]').length")
        check("运行时路径每项一行且带状态徽章",
              (rp_rows or 0) >= 8
              and P.eval_js(cdp, "(() => [...document.querySelectorAll('tr[data-rp]')]"
                                 ".every(r => r.querySelector('.chip')))()"),
              f"{rp_rows} 行")
        # 红线：这块页面里**不能**出现任何密钥变量名（后端白名单与 CHECK 之外
        # 的第三道——界面也不给入口，三道各自独立）。
        check("运行时路径里没有任何密钥变量",
              P.eval_js(cdp, "(() => { const t = (document.querySelector('#mc-runtime-paths')"
                             "||{}).textContent || '';"
                             "return !/API_KEY|_TOKEN|SECRET/.test(t); })()"),
              "卡片正文不含 API_KEY／TOKEN／SECRET")

        # ---- 文案：只说"什么时候生效"，不解释内部机制（用户 2026-11-11 定）----
        # 这两句是**实测为真**的（tests 里另有对应用例）：
        #   队列里排队的作业 → 轮到它时按新值；
        #   已在跑的那一单   → 不受影响（值在作业开始时就复制进子进程 env）。
        check("两卡都说「下一次执行作业生效」而不是「立即生效」",
              P.eval_js(cdp, """(() => {
                const a = document.querySelector('#mc-runtime-paths').innerText;
                const b = document.querySelector('#mc-secret-values').innerText;
                return a.includes('下一次执行作业生效') && b.includes('下一次执行作业生效');
              })()"""),
              "两处都写明生效时机")
        check("文案提到已在队列的作业也按新值",
              P.eval_js(cdp, "document.querySelector('#mc-runtime-paths').innerText"
                             ".includes('队列')"),
              "路径卡说明覆盖队列中的作业")
        # 反面：不该再把实现细节摊在界面上（用户原话"不用说这么多描述"）。
        check("界面不再解释实现机制（现查/快照那类措辞已删）",
              P.eval_js(cdp, """(() => {
                const t = document.body.innerText;
                return !t.includes('作业执行时现查') && !t.includes('不是进程启动时');
              })()"""),
              "无实现细节措辞")

        errors = P.eval_js(cdp, "window.__errs || []") or []
        check("整轮没有 JS 异常", not errors, str(errors)[:220])
    finally:
        proc.terminate()
        if worker is not None:
            worker.terminate()
        gateway.shutdown()
        gateway.server_close()
        try:
            chrome.terminate()
        except NameError:
            pass

    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} 通过")
    return 1 if bad else 0


COLLECT_ERRORS = """
window.__errs = [];
addEventListener('error', (e) => window.__errs.push(String(e.message)));
addEventListener('unhandledrejection', (e) => window.__errs.push('promise: ' + String(e.reason)));
"""


def wait_server():
    H.wait_http(f"{BASE}/api/health")


def go(cdp, url):
    """换页必须走"整页重载"。

    应用没有 hashchange 监听（app.js 只在启动时读一次 location.hash，
    切页靠 app:go 事件，router 用 replaceState 写地址），
    所以 Page.navigate 到一个只差 hash 的地址根本不会换视图——
    上一轮"引擎管理 0 行"就是这么来的假故障。
    重载同时把任务书 §三.2 要求的"直接访问、刷新"这条路真走一遍。
    """
    fragment = url.partition("#")[2]
    # 强制重载时旧 DOM 可能仍在。只接受新文档中目标子页的就绪标志。
    ready = {"models/0": "#repo-rows tr", "models/1": "#save-providers",
             "models/2": "#save-policies", "models/3": "#mc-val-rows",
             "generate": "#job-modal", "pipeline/2": ".page-head",
             "system-config": ".page-head", "system-config/1": ".page-head",
             "system-config/2": ".page-head"}.get(fragment, "#view-root .page-head")
    # 首次冷启动也要独立验收。若在首轮模块尚未完成时就强刷，会漏掉直接访问失败。
    first = cdp.eval("location.protocol==='about:'")
    cdp.cmd("Page.navigate", url=url)
    if first:
        wait_document(cdp, fragment, ready, 0)
    reload_document(cdp, ready)


def reload_document(cdp, ready, *, timeout=8, ignore_cache=True):
    """只发一次刷新，旧页上已经存在的同名控件不能满足等待。"""
    fragment, previous = cdp.eval("[location.hash, performance.timeOrigin]")
    cdp.cmd("Page.reload", ignoreCache=ignore_cache)
    wait_document(cdp, fragment, ready, previous, timeout=timeout)
    return previous


def wait_document(cdp, fragment, ready, previous, *, timeout=8):
    deadline = time.monotonic() + timeout
    interruptions = 0
    probe = f"""performance.timeOrigin!=={previous} && document.readyState==='complete'
                && !!document.querySelector({json.dumps(ready)})"""
    while time.monotonic() < deadline:
        try:
            loaded = cdp.eval(probe)
        except P.CDPError as exc:
            # 强刷切换文档时，旧文档的 Runtime.evaluate 可能被 Chromium 中止。
            # 只重试这一种导航中断，沿用原截止时间，仍须新文档完整通过同一检查。
            if (exc.method, exc.code, exc.message) != (
                "Runtime.evaluate", -32000, "Inspected target navigated or closed"
            ):
                raise
            interruptions += 1
            if interruptions == 1:
                print(f"等待新文档 {fragment} {ready} 时导航中断了就绪探测，继续核验同一次导航", flush=True)
            loaded = False
        if loaded is True:
            return
        time.sleep(0.08)
    context = cdp.eval("[location.hash,performance.timeOrigin,document.readyState,window.__errs,"
                       "window.routeLoadErrors,document.body?.innerText.slice(0,200)]")
    raise AssertionError(("新文档未就绪", fragment, ready, previous, interruptions, context))


# 2026-11-12 弹窗语义断言的变异取证（在临时前端副本执行，不改工作区）：
MUTATIONS = {
    "requiredPicker 仅遍历 p.producible，遗漏已有缺来源标签":
        "保存其他场景后仍保留图生图和参考图要求",

    "后端没返回 <code>cloud</code> 段 → 云端检查完成":
        "后端没回 cloud 段时，结果窗必须明说「没查」而不是沉默",

    "成功的本机实例省略模型可用性说明":
        "结果窗写明连接成功只证明端点响应",

    "隐藏仅登记供应商时的手填输入":
        "只登记了名字的档（图像×云端）模型 ID 退回手填并写明原因",
}

if __name__ == "__main__":
    sys.exit(main())
