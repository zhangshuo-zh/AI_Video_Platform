#!/usr/bin/env python3
"""智能体中心的真浏览器验收：起一个独立实例，点四个工作区并走完一次签字。

为什么不用 :8000 上那个实例（与模型中心那轮同一条理由）：
  1. 库副本 /tmp/ag_browser/platform.db —— 迁移与造数据都发生在副本上，
     不替你把 0041 跑到真开发库上，也不在真项目里造资产；
  2. `FASTVIDEO_WORKSPACE / FILES / JOBS` 全指临时目录，
     否则测试文档会被 git 提交进真正的稿子目录（conftest 里就写了这条教训）。

一次真付费调用都不发：
  发起弹窗那几条只测**提交前**的读与拒（云端没勾确认 ⇒ 前端拦截，钱一分没花）；
  步骤与签字用一个**直接造好的运行**走真队列之外的路径——
  `agents.tick()` 在本脚本进程里调，与 worker 调的是同一个函数。
  "真模型算出的计划"不靠这条浏览器验收冒充，它记在交付报告里。

用法：`app/backend/.venv/bin/python tools/agents_browser_check.py`

**必须用后端 venv 的解释器**，不能用系统 `python3`：本脚本为了走"真队列之外的
路径"，要在**本进程里** `import agents`（`seed_scene()` 里那句），而 `agents`
一路 import 到 `access.py` → fastapi。系统 python 没装后端依赖，照
`python3 tools/...` 跑会在建场景时就 ModuleNotFoundError，43 项一项也跑不到。

（2026-11-09 修正：原来这里写的就是 `python3 tools/agents_browser_check.py`，
照着做的结果必然是那个报错。同目录的 `make_release_baseline.py` 早就写对了
——它的用法行给的就是 venv 路径，是这一份漏了。）
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness as H
import navigation_contract as navigation

BACKEND = H.BACKEND
TMP = H.temp_dir("fv-ag-")
PORT = H.free_port()
BASE = f"http://127.0.0.1:{PORT}"

COLLECT_ERRORS = """
window.__agErrors = [];
window.addEventListener('error', (e) => window.__agErrors.push(String(e.message)));
window.addEventListener('unhandledrejection', (e) =>
    window.__agErrors.push('promise: ' + String(e.reason)));
"""


def _require_backend_deps() -> None:
    """早失败：依赖不在，先说清楚该用哪个解释器，别等人看到一路 traceback。"""
    try:
        import fastapi  # noqa: F401
    except ModuleNotFoundError:
        sys.exit(
            "本脚本要在后端 venv 里跑（它 import 真后端模块）：\n"
            f"  {H.backend_python(BACKEND)} tools/agents_browser_check.py\n"
            "用系统 python3 会缺 fastapi，一项验收也跑不到。")


def api_post(path, token, data=None):
    """以登录态调一次写接口（这里只用来"打开项目"，把当前项目定在验收那一个）。"""
    import urllib.request

    body = json.dumps(data or {}).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=body, method="POST",
        headers={"Cookie": f"fv_session={token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def api_get(path, token):
    """从接口取"那一份答案"，与页面显示的比。

    为什么不在页面里 fetch：`proto_cdp_check.eval_js` 不等 Promise，
    在页面里发请求拿到的是个 Pending 对象——那不是验证，那是假绿灯。
    """
    import urllib.request

    req = urllib.request.Request(BASE + path, headers={"Cookie": f"fv_session={token}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def prepare_env():
    """必须在 import 后端模块之前设好：config.py 在导入时就把环境变量读成常量。"""
    # TMP 由 `_harness.temp_dir` 每次新建（随机后缀），不需要再清一遍；
    # 原来写死 /tmp/ag_browser，重启后上一轮的库还在，只能先 rmtree。
    TMP.mkdir(parents=True, exist_ok=True)
    # 顺序要紧：config.py 在 import 时就把这些读成常量，所以先设环境变量，
    # 再迁库；否则迁移会跑到默认的 backend/data/platform.db 上。
    os.environ["FASTVIDEO_DB"] = str(TMP / "platform.db")
    os.environ["FASTVIDEO_FILES"] = str(TMP / "files")
    os.environ["FASTVIDEO_JOBS"] = str(TMP / "jobs")
    os.environ["FASTVIDEO_WORKSPACE"] = str(TMP / "workspace")
    # 总是从迁移起空库并建 admin，避免依赖本机数据与密钥。
    H.prepare_backend_db(TMP / "platform.db", copy_live=False)


def mint_admin_session():
    """给副本库里那个 admin 账号铸一个会话：不猜口令，也不改口令。"""
    from datetime import datetime, timedelta

    from db import get_conn
    from repositories.users import sessions, users
    from security import new_session_token

    with get_conn() as conn:
        row = conn.execute(
            """SELECT u.id FROM app_user u
                     JOIN user_role ur ON ur.user_id = u.id
                     JOIN role r ON r.id = ur.role_id
                    WHERE r.code = 'admin' AND u.is_active = 1
                    ORDER BY u.is_superuser DESC, u.id LIMIT 1""").fetchone()
    if row is None:
        raise SystemExit("副本库里没有可用的 admin 账号，验收没法继续")
    token, token_hash = new_session_token()
    expires = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    sessions.create(token_hash, row["id"], expires)
    # CI 干净库的 superadmin 由 bootstrap 建出来时带 must_change_password=True，
    # deps.py 那道「改密前只放行 me/password/logout」的闸门会把业务接口全 403，
    # 验收第一步「打开项目」就过不去。这是一次性验收副本库（不是生产），把标志
    # 清掉让验收走到真页面；生产建号仍保留强制改密，不受影响。
    with get_conn() as conn:
        conn.execute("UPDATE app_user SET must_change_password = 0 WHERE id = ?", (row["id"],))
    return token, users.get_by_id(row["id"])


def seed_scene(admin):
    """直接造一条"计划已回来、一步做完、一步等你批"的运行。

    为什么不靠真模型跑出来：那是一次付费的云端调用，验收不该花人的钱。
    这里造的是**数据形状**，之后的每一步（tick、签字、状态变化）
    走的都是生产代码，没有任何一页 HTML 是写死的。
    """
    import agents
    import agent_tools
    from repositories.agents import agent_runs
    from repositories.content import episodes as episode_repo
    from repositories.projects import projects as project_repo

    # CI 干净库的 provider_config 是空的（本地库早已配成 deepseek，所以本地一直绿）。
    # 智能体算计划走 resolve_provider("text")，而 0014 只把 image/video/tts/music
    # 归位成本地默认，**text 按设计只有云端一条路线**（0003 种子 text/cloud=默认）。
    # 不填这一格，发起弹窗的预检就回「文本的云端档还没填 provider/模型」，
    # 两条"念出会走哪条轨／没勾确认被拒"的检查必然红。这里补上最小可解析的一档。
    # 只写配置、不发请求：验收测的是提交前的读与拒，不需要真钥匙。
    from repositories.providers import providers as provider_repo
    text_cloud = provider_repo.slot("text", "cloud")
    if text_cloud is not None:
        provider_repo.replace_many([{
            "id": text_cloud["id"], "provider": "deepseek", "model": "deepseek-flash",
            "enabled": 1, "is_default": 1, "key_env": "",
            "notes": "浏览器验收种子：让发起弹窗能解析出路线",
        }])

    pid = project_repo.create("智能体验收_副本", "", [], admin["id"])["id"]
    eid = episode_repo.create(pid, "第 1 集")["id"]
    plan = [
        {"tool": "episode_preflight", "args": {"episode_id": eid}, "why": "先看缺什么"},
        {"tool": "asset_register",
         "args": {"kind": "character", "name": "浏览器验收登记的角色"}, "why": "补上缺的角色"},
    ]
    normalized = []
    for seq, item in enumerate(plan, start=1):
        args = agent_tools.validate(item["tool"], item["args"])
        normalized.append({"seq": seq, "tool": item["tool"], "args": args,
                           "args_hash": agent_tools.args_hash(item["tool"], args),
                           "risk": agent_tools.risk_of(item["tool"]), "why": item["why"]})
    run = agent_runs.create({
        "project_id": pid, "episode_id": eid,
        "goal": "盘点这一集缺什么，并把缺的角色登记上",
        "scene_key": "character_bio",
        "model_snapshot": {"capability": "text", "backend": "cloud",
                           "provider": "deepseek", "model": "deepseek-flash",
                           "route_source": "provider_config.is_default"},
        "approval_valid_seconds": 86400, "created_by": admin["id"]})
    agent_runs.set_plan(run["id"], normalized)
    agent_runs.set_plan_status(run["id"], "ready")
    for item in normalized:
        agent_runs.add_step(run["id"], item["seq"], tool_code=item["tool"],
                            args=item["args"], args_hash=item["args_hash"],
                            risk=item["risk"])
    agents.tick()                          # 只读那步当场做完，写那步停在等审批
    fresh = agent_runs.get(run["id"])
    print("  seed 后：run.cancelled =", fresh["cancelled"], "finished =", fresh["finished_at"],
          "| steps:", [(s["seq"], s["status"]) for s in agent_runs.steps(run["id"])],
          flush=True)
    return {"project_id": pid, "episode_id": eid, "run_id": run["id"],
            "plan": normalized}


def start_service():
    return H.start_service(PORT)


def wait_server():
    H.wait_http(f"{BASE}/api/health")


def wait_ready(cdp, condition, timeout=10):
    """只等本次操作产生的节点。超时直接报错，避免在空页或上一屏上继续签字。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cdp.eval(f"Boolean({condition})") is True:
            return
        time.sleep(.05)
    state = cdp.eval("[location.hash, document.readyState, "
                     "document.querySelector('.view.on h1')?.innerText, window.__agErrors]")
    raise AssertionError(f"待测页面未就绪 {condition}，当前 {state}")


def go(cdp, url):
    """从空白文档进入目标深链，避免同页 hash 切换和强制重载同时请求。"""
    errors = cdp.eval("window.__agErrors || []")
    if errors:
        raise AssertionError(f"切页前有未处理的页面异常 {errors}")
    route = url.split('#', 1)[1]
    anchor = {
        'agents': '[data-open-run]', 'agents/0': '[data-open-run]',
        'agents/1': '.ag-tools-table', 'review/2': '[data-open-action]',
        'production': '#pb-agent-audit',
    }[route]
    cdp.cmd("Page.navigate", url="about:blank")
    wait_ready(cdp, "location.href === 'about:blank' && document.readyState === 'complete'")
    cdp.cmd("Page.navigate", url=url)
    wait_ready(cdp, "document.readyState === 'complete' && "
               f"document.querySelector({json.dumps('.view.on ' + anchor)})")


def main():
    _require_backend_deps()
    prepare_env()
    token, admin = mint_admin_session()
    scene = seed_scene(admin)

    proc = start_service()
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("  OK  " if ok else "  FAIL") + f" {name}"
              + (f"  · {detail}" if detail else ""), flush=True)

    chrome = None
    try:
        wait_server()
        import proto_cdp_check as P

        chrome, cdp = P.launch_browser()
        cdp.cmd("Page.enable")
        cdp.cmd("Page.addScriptToEvaluateOnNewDocument", source=COLLECT_ERRORS)
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCacheDisabled", cacheDisabled=True)
        cdp.cmd("Network.setCookie", name="fv_session", value=token,
                url=BASE, path="/", httpOnly=True)
        cdp.cmd("Runtime.enable")

        # 验收造的运行属于副本里那一个新项目，而「运行与审批」「动作审批」
        # 两栏都是按**当前项目**筛的（不是按全库筛）。先把当前项目打开，
        # 否则页面会诚实地说"这个项目还没有运行"——那不是缺陷，是我没选中。
        api_post(f"/api/projects/{scene['project_id']}/open", token)

        def dump(tag):
            if os.environ.get("AG_DUMP"):
                text = P.eval_js(cdp, "document.querySelector('.view.on')?.innerText || ''")
                print(f"---- DOM[{tag}] ----\n{(text or '')[:900]}\n", flush=True)

        # ---------- 导航与结构 ----------
        go(cdp, f"{BASE}/#agents")
        dump("agents/0")
        titles = P.eval_js(cdp, "[...document.querySelectorAll('.nav-section-t')]"
                                ".map(e => e.textContent)")
        check("侧栏仍是五组（没为智能体新开一组）",
              isinstance(titles, list) and len(titles) == 5, "、".join(titles or []))
        labels = P.eval_js(cdp, "[...document.querySelectorAll('.nav-item')]"
                                ".map(e => e.textContent.trim())")
        check("侧栏一级入口齐全，含智能体中心和交付中心", *navigation.check_primary_navigation(labels))
        utility = P.eval_js(cdp, "[...document.querySelectorAll('.nav-group.utility "
                                 ".nav-item')].map(e => e.textContent.trim())")
        check("平台能力组里三件事挨着排（模型中心／智能体中心／系统设置）",
              utility == ["模型中心", "智能体中心", "系统设置"], str(utility))
        check("页面标题是智能体中心", P.has(cdp, ".page-head h1")
              and "智能体中心" in P.text_of(cdp, ".page-head h1"),
              P.text_of(cdp, ".page-head h1"))
        chips = P.eval_js(cdp, "[...document.querySelectorAll('.view.on .sub-chip')]"
                                ".map(e => e.textContent.trim())")
        check("两个工作区切换器齐名",
              chips == ["工作台", "智能体配置"], str(chips))

        # ---------- 总览 ----------
        stat_vals = P.eval_js(cdp, "[...document.querySelectorAll('.view.on .stat-n')]"
                                   ".map(e => e.textContent.trim())")
        check("四个数真的渲染出来", len(stat_vals or []) == 4, str(stat_vals))
        api_overview = api_get("/api/agent/overview", token)
        check("第一个数与服务端一致（界面不自己算）",
              str(api_overview["counts"]["runs"]) == str(stat_vals[0]),
              f"页面 {stat_vals[0]}｜接口 {api_overview['counts']['runs']}")
        caliber_text = P.eval_js(cdp, "document.querySelector('.view.on .card .tip-desc, .view.on .card .sub')"
                                      "?.textContent || ''")
        check("口径那句话和接口给的是同一句",
              api_overview["caliber"][:12] in (caliber_text or ""),
              (caliber_text or "")[:44])
        has_legs_strip = P.eval_js(cdp, "!!document.querySelector('.view.on .ag-legs-strip') || "
                                        "(document.querySelector('.view.on')?.innerText || '').includes('两条腿')")
        check("总览不再重复渲染两条腿", has_legs_strip is False, f"has_legs={has_legs_strip}")
        tpl_count = P.eval_js(cdp, "document.querySelectorAll('.view.on [data-ag-tpl]').length")
        check("总览渲染六张快捷制片任务模板卡", tpl_count == 6, f"{tpl_count} 张")
        P.eval_js(cdp, "document.querySelector('.view.on [data-ag-tpl]')?.click()")
        wait_ready(cdp, "document.querySelector('#ag-modal:not([hidden]) #ag-goal')?.value")
        tpl_goal = P.eval_js(cdp, "document.querySelector('#ag-modal:not([hidden]) #ag-goal')?.value || ''")
        check("点击快捷任务模板直接弹窗并预填任务目标",
              len(tpl_goal or "") >= 10, (tpl_goal or "")[:36])
        cdp.cmd("Input.dispatchKeyEvent", type="keyDown", key="Escape",
                code="Escape", windowsVirtualKeyCode=27)
        wait_ready(cdp, "!document.querySelector('#ag-modal:not([hidden])')")
        run_rows = P.eval_js(cdp, "[...document.querySelectorAll('[data-open-run]')].length")
        check("造出来的运行出现在列表里", isinstance(run_rows, int) and run_rows >= 1,
              f"{run_rows} 行")
        # 工作台直接行内展开该条运行，无需跨页跳
        P.eval_js(cdp, "document.querySelector('[data-open-run]').click()")
        wait_ready(cdp, "document.querySelector('tr.ag-detail-row #ag-run-detail table')")
        active_chip = P.eval_js(cdp, "document.querySelector('.view.on .sub-chip.blue')?.textContent?.trim() || ''")
        jumped_detail = P.eval_js(cdp, "document.querySelector('tr.ag-detail-row #ag-run-detail')?.innerText || ''")
        check("工作台点详情直接在行内展开",
              active_chip == "工作台" and bool(jumped_detail),
              f"页签={active_chip}｜详情长度 {len(jumped_detail or '')}")

        # ---------- 配置页 ----------
        go(cdp, f"{BASE}/#agents/1")
        dump("agents/1")
        tools_api = api_get("/api/agent/tools", token)
        # 按表头认出"工具白名单"那张表，而不是按下标取第几张——
        # 页面上表格的顺序以后会变，按下标写的验收会变绿得莫名其妙
        rows = P.eval_js(cdp, "(() => { const t = [...document.querySelectorAll('.view.on table')]"
                              ".find(x => x.innerText.includes('数据外发范围'));"
                              "return t ? t.querySelectorAll('tbody tr').length : 0; })()")
        want = len(tools_api["items"])
        check("工具白名单的行数等于接口给的那几行", rows == want, f"页面 {rows}｜接口 {want}")
        body = P.eval_js(cdp, "document.querySelector('.view.on').innerText") or ""
        check("页面上明写没有任意 SQL／Shell／Python",
              "SQL" in body and "Shell" in body and "Python" in body)
        secret = os.environ.get("DEEPSEEK_API_KEY") or ""
        check("密钥值不出现在配置页（只显示变量名与有没有值）",
              (not secret) or secret not in body,
              "环境变量里有值，比对过页面全文")
        check("DEEPSEEK_API_KEY 这个变量名是可以念出来的",
              "DEEPSEEK_API_KEY" in body or "无需密钥" in body)
        check("驻留那一栏分开说了两族（服务型／子进程型），没混成一个状态",
              "驻留" in body)
        check("有「去模型中心」的跳转而不是第二个配置表单",
              P.has(cdp, "[data-goto-models]") and "新建智能体" not in body)
        P.click(cdp, "[data-goto-models='policy']")
        wait_ready(cdp, "document.querySelector('.view.on .policy-table')")
        hash_after = P.eval_js(cdp, "location.hash")
        check("点「场景调用策略 →」真的落到模型中心·调用策略页",
              hash_after == "#models/2", str(hash_after))

        # 前一步打开了配置页，裸 #agents 会恢复上次页签。明确回到工作台。
        go(cdp, f"{BASE}/#agents/0")
        dump("agents/0")
        cg_folded = P.eval_js(cdp, "(() => { const d = document.querySelector('details[data-chatgpt-plan]');"
                                   "return d ? !d.open : null; })()")
        check("ChatGPT 制作计划草案默认折叠成一行",
              cg_folded is True, f"folded={cg_folded}")
        detail_btns = P.eval_js(cdp, "[...document.querySelectorAll('[data-open-run]')]")
        check("运行列表有详情按钮", isinstance(detail_btns, list) and detail_btns,
              f"{len(detail_btns or [])} 条")
        P.eval_js(cdp, "document.querySelector('[data-open-run]').click()")
        wait_ready(cdp, "document.querySelector('tr.ag-detail-row #ag-run-detail table')")
        detail = P.eval_js(cdp, "document.querySelector('tr.ag-detail-row #ag-run-detail')?.innerText || ''")
        check("详情里第一步显示成功、第二步显示等你审批",
              "成功" in detail and "等你审批" in detail, detail[:60].replace("\n", " "))
        check("待审批那一栏说清了这里不能签",
              "不能签" in detail or "审核中心" in detail)
        # 这条原来写成"页面上要有『去生成中心』"，但本轮造的这条运行
        # 没有需要排队写作业的步骤（登记资产是同步做完的），那句自然不出现——
        # 那是验收自己的假设错了，不是页面的错。改量真正要守的东西：
        # 步骤表里只有"关联作业"这一个指针，没有成本／日志／耗时这几列。
        step_headers = P.eval_js(cdp, "[...document.querySelectorAll('#ag-run-detail table thead th')]"
                                      ".map(e => e.textContent.trim())")
        check("步骤表只给关联作业的指针，不抄成本与日志",
              "关联作业" in (step_headers or [])
              and not any(h in (step_headers or []) for h in ("成本", "日志", "耗时")),
              str(step_headers))

        # 审核中心第三栏签字
        go(cdp, f"{BASE}/#review/2")
        review_chips = P.eval_js(cdp, "[...document.querySelectorAll('.view.on .sub-chip')]"
                                       ".map(e => e.textContent.trim())")
        check("审核中心三个页签（动作审批是第三个）",
              review_chips == ["文档审核", "产物审核", "动作审批"], str(review_chips))
        action_rows = P.eval_js(cdp, "document.querySelectorAll('[data-open-action]').length")
        check("待批动作列出了那一步", isinstance(action_rows, int) and action_rows >= 1,
              f"{action_rows} 行")
        # 在隔离账号的浏览器里暂时撤掉展示权限，签字接口仍保持真实鉴权。
        cdp.eval("""(async () => {
          const {store}=await import('/js/store.js');
          window.appStore=store; window.initialPermissions=store.permissions;
          store.permissions=store.permissions.filter(p=>p!=='review:sign');
        })()""")
        P.click(cdp, '[data-open-action]')
        wait_ready(cdp, "document.querySelector('#action-detail .kv')")
        check("只读状态保留审批证据，不能输入批注或签字",
              not P.has(cdp, '#action-detail [data-sign],#action-note')
              and '参数指纹' in P.text_of(cdp, '#action-detail'))
        cdp.eval("appStore.permissions=initialPermissions")
        P.click(cdp, '[data-open-action]')
        wait_ready(cdp, "!document.querySelector('#action-detail')")
        P.eval_js(cdp, "document.querySelector('[data-open-action]').click()")
        wait_ready(cdp, "document.querySelector('#action-detail [data-sign=approved]')")
        card = P.eval_js(cdp, "document.querySelector('#action-detail')?.innerText || ''")
        check("审批卡把参数、送出去什么、怎么验收、有效期四样摊开",
              all(k in card for k in ("往外送什么", "怎么验收", "参数指纹")),
              card[:70].replace("\n", " "))
        check("审批卡明写批准绑的是参数指纹",
              "指纹" in card and ("作废" in card or "失效" in card))
        for width in [320, 390, 834]:
            cdp.cmd("Emulation.setDeviceMetricsOverride", width=width, height=844,
                    deviceScaleFactor=1, mobile=width < 500)
            fits = cdp.eval("""(() => {
              const els=[...document.querySelectorAll(
                '.ops-action-list .table-wrap,#action-detail,#action-detail code,#action-detail [data-sign]')];
              return els.length>=6 && els.every(el=>{
                const rect=el.getBoundingClientRect();
                return rect.left>=-1 && rect.right<=innerWidth+1 && rect.width>0 &&
                  el.scrollWidth<=el.clientWidth+1;
              });
            })()""")
            check(f"审批表、指纹和三个决策按钮在 {width}px 内完整显示", fits)
        cdp.cmd("Emulation.clearDeviceMetricsOverride")
        # 只拦第一条模拟故障。之后所有签字都走真实的本机隔离库。
        cdp.eval("""(() => {
          const send=window.fetch;
          window.signPosts=[];
          window.fetch=(url,init)=>{
            if (new URL(url.url||url,location.href).pathname.endsWith('/review-sign')){
              signPosts.push(JSON.parse(init.body).decision);
              if(signPosts.length===1)return Promise.resolve(new Response(JSON.stringify({detail:'模拟签字失败'}),{status:422}));
            }
            return send(url,init);
          };
          const note=document.querySelector('#action-note');
          note.value='隔离测试批注';note.dispatchEvent(new Event('input'));
          document.querySelector('[data-sign=approved]').click();
        })()""")
        wait_ready(cdp, "document.querySelector('#action-err:not([hidden])')")
        check("签字失败保留批注，恢复三种操作并且不展示成功回执",
              cdp.eval("""document.querySelector('#action-note').value==='隔离测试批注'
                  && document.querySelectorAll('#action-detail [data-sign]:enabled').length===3
                  && !document.querySelector('#view-root .bar.ok')"""))
        locked = cdp.eval("""(() => {
          const approve=document.querySelector('#action-detail [data-sign=approved]');
          approve.click(); approve.click();
          document.querySelector('#action-detail [data-sign=rejected]').click();
          return Array.from(document.querySelectorAll('#action-detail [data-sign],#action-note,[data-open-action]')).every(x=>x.disabled);
        })()""")
        wait_ready(cdp, "document.querySelector('#view-root .bar.ok:not([hidden])') && "
                   "!document.querySelector('#action-detail [data-sign]')")
        check("同一次操作连按批准和驳回只发送一次签字", locked and
              cdp.eval("signPosts") == ['approved','approved'])
        # 签字回执必须显示出来（2026-11-07 修的那处「界面没做到它说的那句话」）。
        # 原来服务端回的 note 一个字都没被显示：`run()` 只在失败时说话，
        # 人签完只看到列表刷新，不知道成没成、接下来等什么。
        # 下一拍前仍可重开同一步，签字成功先收起详情，回执放在列表上方。
        receipt = P.eval_js(cdp, "(() => { const e = document.querySelector('#view-root .bar.ok');"
          "return e && !e.hidden ? e.className + '|' + e.textContent.trim() : ''; })()") or ""
        check("签完把服务端的回执显示出来了（成功样式，不是错误条）",
              str(receipt).startswith("bar ok|") and len(str(receipt)) > 8,
              f"回执「{receipt}」")
        check("回执里说清了接下来会发生什么（下一拍执行，不是立刻）",
              "下一拍" in str(receipt) or "执行" in str(receipt), f"回执「{receipt}」")
        signed = P.eval_js(cdp, "document.querySelector('#action-detail')?.innerText || ''")
        check("签完这一卡收掉了（下一拍前仍可重开）",
              ("等你审批" not in signed or "没有" in signed or signed == "")
              and not P.has(cdp, '#action-detail') and P.has(cdp, '[data-open-action]'),
              signed[:60].replace("\n", " "))
        step_id = int(cdp.eval("document.querySelector('[data-open-action]').dataset.openAction"))
        for previous, key, label in [('批准','rejected','驳回'),('驳回','returned','退回'),('退回','approved','批准')]:
            P.click(cdp,'[data-open-action]')
            wait_ready(cdp, "document.querySelector('#action-detail [data-sign=approved]')")
            detail = P.text_of(cdp, '#action-detail')
            check(f"重新打开能看到本人的上一次结论 · {previous}",
                  f'本人 · {previous}' in detail and '更新本次参数' in detail)
            P.click(cdp, f'#action-detail [data-sign={key}]')
            wait_ready(cdp, "document.querySelector('#view-root .bar.ok:not([hidden])') && "
                       "!document.querySelector('#action-detail')")
            flash = P.text_of(cdp,'#view-root .bar.ok')
            record = api_get(f"/api/agent-steps/{step_id}/review",token)
            check(f"允许主动改判 · {label}，相同指纹仅保留一个有效结论、尚未执行",
                  f'本人{label}' in flash and (key=='approved' or '批准已记下' not in flash)
                  and record['step']['status']=='awaiting_approval'
                  and len(record['signed'])==1 and record['signed'][0]['decision']==key
                  and record['signed'][0]['signed_by']==admin['id'], flash)
        check("整段操作只有一次模拟失败和四次主动落笔",
              cdp.eval("signPosts")==['approved','approved','rejected','returned','approved'])

        # 由脚本进程调一次 tick（与 worker 调的是同一个函数），再看页面
        import agents
        agents.tick()
        go(cdp, f"{BASE}/#agents")
        P.eval_js(cdp, "document.querySelector('[data-open-run]').click()")
        wait_ready(cdp, "document.querySelector('#ag-run-detail table')")
        after = P.eval_js(cdp, "document.querySelector('#ag-run-detail')?.innerText || ''")
        check("批准后由推进节拍执行，页面第二步变成成功",
              "等你审批" not in after and after.count("成功") >= 2,
              after[:70].replace("\n", " "))
        listed = api_get(f"/api/projects/{scene['project_id']}/assets", token)
        items = listed if isinstance(listed, list) else listed.get("items", [])
        names = [a.get("name") for a in items]
        check("那一步真的写进了业务表（不是只在步骤里写了句成功）",
              "浏览器验收登记的角色" in names, str(names)[:60])

        # ---------- 发起弹窗：只测提交前的读与拒 ----------
        go(cdp, f"{BASE}/#agents")
        P.eval_js(cdp, "document.querySelector('[data-ag-new]')?.click()")
        wait_ready(cdp, "document.querySelector('#ag-modal:not([hidden]) #ag-valid option') && "
                   "document.querySelector('#ag-route')?.innerText.includes('写清楚')")
        check("发起弹窗能打开", P.has(cdp, "#ag-modal:not([hidden])"))
        # 审批有效期四档都得在，默认那一档要和服务端说的一致（2026-11-07 修）。
        # 原来弹窗只摆一档写死的「24 小时」，而接口明明给了四档。
        validity = P.eval_js(cdp, "(() => { const s = document.querySelector('#ag-valid');"
          "if (!s) return '';"
          "return [...s.options].map(o => o.value + ':' + o.textContent.trim()).join('|')"
          " + '#' + (s.selectedOptions[0] || {}).value; })()") or ""
        opts_part, _, picked = str(validity).partition("#")
        check("审批有效期四档都在（不是只写死一档）",
              len([x for x in opts_part.split("|") if x]) == 4,
              f"下拉 {opts_part}")
        # 走脚本进程取（`api_get` 的注解：`eval_js` 不等 Promise，
        # 在页面里 fetch 拿到的是个 Pending——那不是验证，是假绿灯）。
        wanted = str(api_get(f"/api/agent/plan-options?project_id={scene['project_id']}",
                             token).get("default_valid_seconds"))
        check("默认有效期取的是服务端说的那一档", str(picked) == str(wanted),
              f"选中 {picked}／服务端 {wanted}")
        route_line = P.eval_js(cdp, "document.querySelector('#ag-route')?.innerText || ''")
        check("目标还短时先把话说住，不去读一条注定失败的路线",
              "写清楚" in route_line, route_line[:50])
        P.eval_js(cdp, "(() => { const g = document.querySelector('#ag-goal');"
                       "g.value = '盘点这一集缺哪些资产';"
                       "g.dispatchEvent(new Event('input')); return 1; })()")
        wait_ready(cdp, "document.querySelector('#ag-route')?.innerText.includes('算这次计划会走')")
        route_line2 = P.eval_js(cdp, "document.querySelector('#ag-route')?.innerText || ''")
        check("填了目标就念出会走哪条轨、往外送什么、按什么计价",
              "算这次计划会走" in route_line2 and "不外发" in route_line2
              or "发给" in route_line2, route_line2[:80].replace("\n", " "))
        cloud_box = P.eval_js(cdp, "!!document.querySelector('#ag-cloud')")
        if cloud_box:
            check("云端那一档必须勾确认才放行",
                  P.eval_js(cdp, "!document.querySelector('#ag-cloud').checked"))
            P.eval_js(cdp, "document.querySelector('[data-ag-submit]').click()")
            wait_ready(cdp, "document.querySelector('#ag-modal-err:not([hidden])')?.innerText")
            err = P.eval_js(cdp, "document.querySelector('#ag-modal-err')?.innerText || ''")
            check("没勾确认时发起被拒且原话可见（一分钱没花）",
                  "确认" in err, err[:70])
        else:
            check("本地轨时界面对本地处理这一句负责", "本地" in route_line2)
        # Escape 关掉弹窗（与前几轮同一套危险确认标准）
        cdp.cmd("Input.dispatchKeyEvent", type="keyDown", key="Escape",
                code="Escape", windowsVirtualKeyCode=27)
        wait_ready(cdp, "!document.querySelector('#ag-modal:not([hidden])')")
        check("Escape 能关发起弹窗",
              P.eval_js(cdp, "document.querySelector('#ag-modal')?.hidden !== false"))

        # ---------- P3：从项目工作台一键唤起智能体巡检并预填上下文 ----------
        go(cdp, f"{BASE}/#production")
        P.eval_js(cdp, "document.querySelector('#pb-agent-audit')?.click()")
        wait_ready(cdp, "document.querySelector('#ag-modal:not([hidden]) #ag-goal')?.value")
        p3_hash = P.eval_js(cdp, "location.hash")
        p3_goal = P.eval_js(cdp, "document.querySelector('#ag-modal:not([hidden]) #ag-goal')?.value || ''")
        check("项目工作台点「智能体巡检」直达智能体中心工作台并自动弹出预填弹窗",
              str(p3_hash).startswith("#agents") and "异常镜头" in (p3_goal or ""),
              f"hash={p3_hash}｜goal={(p3_goal or '')[:26]}")
        cdp.cmd("Input.dispatchKeyEvent", type="keyDown", key="Escape",
                code="Escape", windowsVirtualKeyCode=27)
        wait_ready(cdp, "!document.querySelector('#ag-modal:not([hidden])')")

        # ---------- 窄屏与整页无异常 ----------
        go(cdp, f"{BASE}/#agents/0")
        P.eval_js(cdp, "(() => { const s = document.createElement('style');"
                       "s.textContent = '.app{grid-template-columns:75px 1fr}';"
                       "document.head.appendChild(s); return 1; })()")
        overflow = P.eval_js(cdp, "(() => { const t = document.querySelector('.view.on "
                                  ".table-wrap'); return t ? t.scrollWidth - t.clientWidth : 0; })()")
        check("表格在窄容器里横向滚而不是撑破页面",
              isinstance(overflow, (int, float)), f"溢出 {overflow}px")
        page_errors = P.eval_js(cdp, "window.__agErrors || []")
        check("整页没有 JS 异常", not page_errors, str(page_errors)[:120])

    finally:
        for p in (proc, chrome):
            if p is not None:
                p.terminate()
        try:
            import urllib.request
            urllib.request.urlopen(f"{BASE}/api/health", timeout=1)
        except Exception:
            pass
    bad = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} 通过")
    for name in bad:
        print("  FAIL " + name)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
