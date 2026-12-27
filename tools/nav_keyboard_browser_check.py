"""常驻导航、模块抽屉与顶栏队列的真实键鼠门禁。
使用空库和前端临时副本。变异仅更改副本，必须命中指定断言。

用法：python3 tools/nav_keyboard_browser_check.py [--mutations]
（缺后端依赖时会自动用 `app/backend/.venv` 的解释器重执行自己）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness as H


def _ensure_backend_deps() -> None:
    """进程内要 import 仓储造会话／种子，一路到 pydantic。缺了就换 venv 解释器重跑。"""
    try:
        import pydantic  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    target = Path(H.backend_python())
    # 比字符串而不是 resolve()：venv 的 bin/python 是软链，resolve() 后两边会变成
    # 同一个真实文件，"已经在 venv 里"永远判不出来，于是无限重执行。
    if Path(sys.executable) == target:
        raise SystemExit("这个解释器连 pydantic 都没有，后端 venv 里那份也一样："
                         "先按 requirements.txt 装依赖再跑")
    entry = sys.argv[0] if str(sys.argv[0]).endswith(".py") else __file__
    os.execv(str(target), [str(target), str(Path(entry).resolve()), *sys.argv[1:]])


_ensure_backend_deps()

TMP = H.temp_dir("fv-nav-")
FRONTEND = TMP / "frontend"
PORT = H.free_port()
BASE = f"http://127.0.0.1:{PORT}"

COLLECT_ERRORS = """
window.__fvErrors = [];
addEventListener('error', (e) => window.__fvErrors.push(String(e.message)));
addEventListener('unhandledrejection',
  (e) => window.__fvErrors.push('promise: ' + String(e.reason)));
"""


def prepare_env() -> None:
    """临时库 + 临时前端副本。副本是变异用的：只改它，工作区不动。"""
    TMP.mkdir(parents=True, exist_ok=True)
    for key, sub in [("FASTVIDEO_DB", "platform.db"), ("FASTVIDEO_FILES", "files"),
                     ("FASTVIDEO_JOBS", "jobs"), ("FASTVIDEO_WORKSPACE", "workspace")]:
        os.environ[key] = str(TMP / sub)
    H.prepare_backend_db(TMP / "platform.db", copy_live=False)
    shutil.copytree(H.FRONTEND, FRONTEND)


def _admin_id() -> int:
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
        raise SystemExit("副本库里没有可用的 admin 账号")
    return int(row["id"])


def mint_admin_session(token_hash: str) -> None:
    from datetime import datetime, timedelta

    from db import get_conn
    from repositories.users import sessions

    admin = _admin_id()
    sessions.create(token_hash, admin,
                    (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"))
    # 干净库里 bootstrap 建出来的 superadmin 带 must_change_password=True，
    # deps.py 那道闸门会把业务接口全 403。这是验收副本库，清掉标志不代表放宽生产。
    with get_conn() as conn:
        conn.execute("UPDATE app_user SET must_change_password = 0 WHERE id = ?", (admin,))


def start_service():
    """起服务，并把静态目录指到临时副本（变异只发生在副本上）。"""
    setup = (
        f"from pathlib import Path; import config; config.FRONTEND_DIR=Path({str(FRONTEND)!r}); "
        f"import uvicorn; uvicorn.run('main:app', host='127.0.0.1', port={PORT}, log_level='warning')"
    )
    return subprocess.Popen([str(H.backend_python()), "-c", setup], cwd=str(H.BACKEND),
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)


def wait_server() -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE}/api/health", timeout=1) as resp:
                if resp.status == 200:
                    return
        except OSError:
            time.sleep(0.25)
    raise SystemExit("服务 30s 内没起来")


# 键盘事件：走 CDP 的输入管线（真事件），不是页面里 dispatchEvent 的假键盘——
# 后者不触发按钮的默认动作，"Enter 能按开"这件事会验成假绿。
KEYS = {
    "Tab": ("Tab", "Tab", 9, None),
    "Enter": ("Enter", "Enter", 13, "\r"),
    "Space": (" ", "Space", 32, " "),
    "Escape": ("Escape", "Escape", 27, None),
    "ArrowDown": ("ArrowDown", "ArrowDown", 40, None),
    "ArrowUp": ("ArrowUp", "ArrowUp", 38, None),
    "ArrowRight": ("ArrowRight", "ArrowRight", 39, None),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, None),
}


def press(cdp, name: str, times: int = 1) -> None:
    key, code, vk, text = KEYS[name]
    for _ in range(times):
        params = {"type": "keyDown", "key": key, "code": code,
                  "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
        if text is not None:
            params["text"] = text
            params["unmodifiedText"] = text
        cdp.cmd("Input.dispatchKeyEvent", **params)
        cdp.cmd("Input.dispatchKeyEvent", type="keyUp", key=key, code=code,
                windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)
        time.sleep(0.12)


def go(cdp, url: str) -> None:
    """换页必须整页重载：变异副本须忽略浏览器缓存。"""
    cdp.cmd("Page.navigate", url=url)
    time.sleep(0.5)
    cdp.cmd("Page.reload", ignoreCache=True)
    time.sleep(1.8)


class ReportedDict(dict):
    """边算边打印：跑到一半抛异常时，已经验过的那些也得看得见。"""

    def __init__(self, report):
        super().__init__()
        self._report = report

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self._report(key, bool(value))


def run_checks(cdp, report=lambda name, ok: None) -> dict:
    checks = ReportedDict(report)

    def ev(code):
        result = cdp.cmd("Runtime.evaluate", expression=code,
                         awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(json.dumps(result["exceptionDetails"], ensure_ascii=False)[:400])
        return result.get("result", {}).get("value")

    def wait_for(code, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if ev(code):
                return True
            time.sleep(0.15)
        return False

    cdp.cmd("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
    go(cdp, BASE)
    if not wait_for("!!document.querySelector('.nav-item')"):
        raise RuntimeError("侧栏没渲染出来")

    # ---------- 一、导航项是真按钮 ----------
    checks["nav_items_are_buttons"] = ev("""(() => {
      const items = [...document.querySelectorAll('.nav-item')];
      return items.length >= 10
        && items.every((el) => el.tagName === 'BUTTON' && el.type === 'button');
    })()""")
    checks["nav_subs_are_buttons"] = ev("""(() => {
      const subs = [...document.querySelectorAll('.nav-sub .sub')];
      return subs.length >= 6 && subs.every((el) => el.tagName === 'BUTTON');
    })()""")

    # 主栏常驻。Tab 首站直接切换栏宽，紧凑时仅保留一级项。
    ev("document.activeElement?.blur()")
    press(cdp, "Tab")
    checks["tab_lands_on_toggle"] = ev("document.activeElement.id==='sidebar-toggle'")
    checks["compact_visible"] = ev("""document.querySelector('#sidebar').offsetWidth>0 &&
      !document.querySelector('#sidebar').inert && document.documentElement.dataset.sidebar==='compact'""")
    press(cdp, "Enter")
    checks["enter_expands_sidebar"] = ev("""document.documentElement.dataset.sidebar==='pinned'
      && document.querySelector('#sidebar-toggle').ariaExpanded==='true'""")
    press(cdp, "Space")
    checks["space_restores_compact"] = ev("""document.documentElement.dataset.sidebar==='compact'
      && document.querySelector('#sidebar-toggle').ariaExpanded==='false'""")
    press(cdp, "Tab")
    checks["tab_reaches_nav"] = ev("document.activeElement.matches('#sidebar .nav-item')")
    checks["no_edge_triggers"] = ev("!document.querySelector('#dock-edge,#right-dock-edge,.take-nav')")
    ev("""(() => {
      const item = document.querySelector('.nav-item[data-v="assets"]');
      item.focus(); item.click(); return true;
    })()""")
    wait_for("document.querySelector('.nav-item.on')?.dataset.v === 'assets'")
    inline = ev("""(() => {
      const on = document.querySelector('.nav-item.on');
      const sub = on?.parentElement.querySelector('.nav-sub .sub');
      const box = sub?.closest('.nav-sub');
      const vis = box ? getComputedStyle(box).display : 'no-sub';
      if (sub) sub.focus();
      return JSON.stringify({
        active: on?.dataset.v || null,
        vis,
        focused: sub ? document.activeElement === sub : null,
      });
    })()""")
    info = json.loads(inline) if isinstance(inline, str) else {}
    checks["compact_inline_subs_not_focusable"] = (
        info.get("vis") == "none" and info.get("focused") is False)
    if not checks["compact_inline_subs_not_focusable"]:
        print("    诊断：", inline, flush=True)

    # ---------- 四、方向键移动，→ 进二级抽屉，回车切二级页 ----------
    before = ev("document.activeElement.dataset.v")
    press(cdp, "ArrowDown")
    after = ev("document.activeElement.dataset.v")
    checks["arrow_moves_between_items"] = bool(before and after and before != after)

    ev("""(() => {
      const item = [...document.querySelectorAll('.nav-item')]
        .find((el) => el.dataset.v === 'writing');
      item.focus();
      return true;
    })()""")
    press(cdp, "ArrowRight")
    checks["arrow_right_enters_sheet"] = wait_for(
        "document.activeElement.matches('#module-sheet[open] .sub')")
    press(cdp, "Enter")
    checks["enter_opens_sub_page"] = wait_for(
        "location.hash.startsWith('#writing/1') || location.hash.startsWith('#writing/0')")
    time.sleep(0.4)

    # 从常驻栏指定的模块打开，Esc 关闭应将焦点交回同一按钮。
    ev("document.querySelector('#nav .nav-item.on').focus()")
    press(cdp, "ArrowRight")
    checks["escape_setup_focus_inside"] = ev("document.activeElement.matches('#module-sheet[open] .sub')")
    press(cdp, "Escape")
    checks["escape_returns_focus_to_entry"] = wait_for("""
      !document.querySelector('#module-sheet').open && document.activeElement.matches('#sidebar .nav-item.on')""")
    # ---------- 六、固定展开：一级项与当前模块的二级项可聚焦，别的不可 ----------
    ev("document.getElementById('sidebar-toggle').click()")
    time.sleep(0.4)
    checks["pinned_sidebar_focusable"] = ev("""(() => {
      const s = document.getElementById('sidebar');
      const item = s.querySelector('.nav-item');
      item.focus();
      return !s.hasAttribute('inert') && document.activeElement === item;
    })()""")
    checks["active_module_subs_focusable"] = ev("""(() => {
      const on = document.querySelector('.nav-item.on');
      if (!on) return false;
      const sub = on.parentElement.querySelector('.nav-sub .sub');
      if (!sub) return false;
      sub.focus();
      return document.activeElement === sub;
    })()""")
    checks["other_module_subs_not_focusable"] = ev("""(() => {
      const others = [...document.querySelectorAll('.nav-group')]
        .filter((g) => !g.querySelector('.nav-item.on'));
      const sub = others.map((g) => g.querySelector('.nav-sub .sub')).find(Boolean);
      if (!sub) return false;
      sub.focus();
      return document.activeElement !== sub
        && getComputedStyle(sub).visibility === 'hidden';
    })()""")
    # 还原成紧凑模式，后面的用例按默认形态验
    ev("document.getElementById('sidebar-toggle').click()")
    time.sleep(0.4)

    # ---------- 七、右侧浮窗：收起 inert，入口是按钮，回车开、Esc 还焦 ----------
    checks["right_dock_closed_inert"] = ev(
        "document.getElementById('right-dock').hasAttribute('inert')")
    checks["right_entry_is_focusable_button"] = ev("""(() => {
      const e = document.getElementById('queue-toggle');
      e.focus();
      return e.tagName === 'BUTTON' && !e.hasAttribute('aria-hidden')
        && document.activeElement === e && e.getAttribute('aria-expanded') === 'false';
    })()""")
    press(cdp, "Enter")
    checks["right_enter_opens_panel"] = wait_for("""(() => {
      const d = document.getElementById('right-dock');
      return d.classList.contains('open') && !d.hasAttribute('inert')
        && d.contains(document.activeElement);
    })()""")
    press(cdp, "ArrowRight")
    checks["right_tabs_arrow_switch"] = ev("""(() => {
      const sel = document.querySelector('#rd-tabs [data-rd-tab][aria-selected="true"]');
      return !!sel && document.activeElement === sel && sel.dataset.rdTab === 'procs';
    })()""")

    # ---------- 八、轮询重画不把焦点从列表条目上摘走 ----------
    # 干净库没有作业，列表是空态。用页面里的 api 引用换掉 jobs()（同一个模块实例，
    # 浮窗调用的就是它），再等两拍轮询，量"焦点还在同一条上、内容已经变了"。
    # 先把栏切回「队列」：上一步的方向键把面板停在「进程」上了。
    ev("document.querySelector('#rd-tabs [data-rd-tab=\"jobs\"]').click()")
    time.sleep(0.3)
    # 无头浏览器把页面报成 hidden（实测 document.visibilityState === 'hidden'），
    # 而浮窗轮询与全站其它轮询一样"后台一拍都不发"——这条用例要量的是**重画时的
    # 焦点**，不是后台节流（后者另有记录），所以把 hidden 打个桩只让前台分支跑起来。
    # 打完桩立刻按真实路径开合一次，让 pollTimer 在"前台"下跑起来。
    ev("""(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
      return document.hidden === false;
    })()""")
    ev("document.getElementById('right-dock').classList.contains('open')")
    ev("""(async () => {
      const { api } = await import('/js/api.js');
      window.__jobs = [{ id: 42, status: 'queued', capability: 'video',
                         project_id: null, prompt_snapshot: '第一版提示词' }];
      api.jobs = async () => ({ items: window.__jobs });
      return true;
    })()""")
    rendered = wait_for(
        "!!document.querySelector('#rd-list [data-job-id=\"42\"]')", timeout=6)
    checks["right_list_renders_stub"] = rendered
    if not rendered:
        print("    诊断：", ev("""(async () => {
          const { api } = await import('/js/api.js');
          const called = await api.jobs({ limit: 6 });
          return JSON.stringify({
            open: document.getElementById('right-dock').classList.contains('open'),
            tab: document.querySelector('#rd-tabs [data-rd-tab].on')?.dataset.rdTab,
            hidden: document.hidden,
            vis: document.visibilityState,
            patched: api.jobs.toString().includes('__jobs'),
            called: (called.items || []).map((x) => x.id),
            text: (document.querySelector('#rd-list') || {}).textContent,
          });
        })()"""), flush=True)
        return checks
    ev("document.querySelector('#rd-list [data-job-id=\"42\"]').focus()")
    ev("""window.__jobs = [{ id: 42, status: 'running', capability: 'video',
                          project_id: null, prompt_snapshot: '第二版提示词' }]; true""")
    time.sleep(3.6)      # 等一拍轮询真的重画
    checks["poll_keeps_focus_on_item"] = ev("""(() => {
      const row = document.querySelector('#rd-list [data-job-id="42"]');
      return !!row && document.activeElement === row;
    })()""")
    checks["poll_applies_new_content"] = ev(
        "document.querySelector('#rd-list').textContent.includes('第二版提示词')")

    press(cdp, "Escape")
    checks["right_escape_returns_focus"] = wait_for("""(() => {
      const d = document.getElementById('right-dock');
      return !d.classList.contains('open') && d.hasAttribute('inert')
        && document.activeElement.id === 'queue-toggle';
    })()""")

    # 两侧贴边都不能打断工作。点击顶栏打开、移动鼠标不会意外收起，点击外部会关闭。
    def mouse(x, y):
        for event in ("mousePressed", "mouseReleased"):
            cdp.cmd("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)

    for x in (1, 1439):
        cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=300)
        time.sleep(.4)
    checks["edges_do_not_open_panels"] = ev("""document.querySelector('#right-dock').hidden
        && !document.querySelector('#module-sheet').open && document.querySelector('#sidebar').offsetWidth>0""")
    pos = ev("""(()=>{const r=document.querySelector('#queue-toggle').getBoundingClientRect();
        return [r.x+r.width/2,r.y+r.height/2]})()""")
    mouse(*pos)
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=100, y=220)
    time.sleep(.5)
    checks["mouse_click_opens_and_stays"] = ev("""!document.querySelector('#right-dock').hidden
        && document.querySelector('#queue-toggle').ariaExpanded==='true'""")
    mouse(100, 53)
    checks["outside_click_closes"] = ev("document.querySelector('#right-dock').hidden")

    checks["no_js_errors"] = not (ev("window.__fvErrors || []") or [])
    checks["modal_restores_sidebar_and_closed_queue"] = ev("""(async () => {
      const modal = document.createElement('div');
      modal.className = 'modal';
      document.querySelector('main').append(modal);
      await new Promise(resolve => setTimeout(resolve, 0));
      modal.remove();
      await new Promise(resolve => setTimeout(resolve, 0));
      return !document.getElementById('sidebar').inert
        && document.getElementById('right-dock').inert;
    })()""")
    cookie = cdp.cmd("Network.getCookies", urls=[BASE])["cookies"]
    cdp.cmd("Network.deleteCookies", name="fv_session", url=BASE)
    go(cdp, BASE)
    checks["login_gate_blocks_app"] = wait_for(
        "!document.getElementById('gate').hidden && document.querySelector('.app').inert")
    press(cdp, "Tab")
    checks["login_tab_stays_outside_app"] = ev(
        "!document.querySelector('.app').contains(document.activeElement)")
    for item in cookie:
        if item["name"] == "fv_session":
            cdp.cmd("Network.setCookie", name="fv_session", value=item["value"],
                    url=BASE, path="/", httpOnly=True)
    return checks


# 变异：直接回退这次的每一处关键保护，要求**指定的那条**断言变红。
# 只改临时副本；跑完还原（脚本自己在 finally 里做）。
MUTATIONS = {
    "nav_item_back_to_div": (
        "js/app.js",
        '<button type="button" class="nav-item" data-v=',
        '<div class="nav-item" data-v=',
        "nav_items_are_buttons",
    ),
    "drop_sidebar_toggle": (
        "js/app.js",
        "toggle.setAttribute('aria-expanded', String(expanded));",
        "toggle.setAttribute('aria-expanded', 'false');",
        "enter_expands_sidebar",
    ),
    "drop_compact_sub_hidden": (
        "css/navigation.css",
        ".nav-section-t,.nav-lbl,.nav-sub) {display:none}",
        ".nav-section-t,.nav-lbl) {display:none}",
        "compact_inline_subs_not_focusable",
    ),
    "drop_right_dock_inert": (
        "js/right-dock.js",
        "  setInert(dock, 'right-dock', true);\n  edge.addEventListener",
        "  edge.addEventListener",
        "right_dock_closed_inert",
    ),
    "drop_right_keyboard_entry": (
        "js/right-dock.js",
        "tabsEl.querySelector('.on').focus({ preventScroll: true });",
        "",
        "right_enter_opens_panel",
    ),
    "drop_poll_focus_restore": (
        "js/right-dock.js",
        "    (next || dock).focus({ preventScroll: true });",
        "",
        "poll_keeps_focus_on_item",
    ),
    "drop_escape_refocus": (
        "js/ui/module-sheet.js",
        "source.focus({ preventScroll:true })",
        "trigger.focus()",
        "escape_returns_focus_to_entry",
    ),
}


def main() -> int:
    prepare_env()
    from security import new_session_token

    token, token_hash = new_session_token()
    mint_admin_session(token_hash)

    service = start_service()
    chrome = None
    results: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("  OK  " if ok else "  FAIL") + f" {name}"
              + (f"  · {detail}" if detail else ""), flush=True)

    try:
        wait_server()
        import proto_cdp_check as P

        chrome, cdp = P.launch_browser()
        cdp.cmd("Page.enable")
        # 无头浏览器默认把页面当成"后台"（document.hidden=true），而浮窗轮询与
        # 全站其它轮询一样，后台一拍都不发——"轮询重画不摘焦点"那条会因此空转。
        # 把页面生命周期显式置成 active，量的才是前台的真实行为。
        cdp.cmd("Page.setWebLifecycleState", state="active")
        cdp.cmd("Page.addScriptToEvaluateOnNewDocument", source=COLLECT_ERRORS)
        cdp.cmd("Runtime.enable")
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCookie", name="fv_session", value=token,
                url=BASE, path="/", httpOnly=True)

        checks = run_checks(cdp, check)
        if not all(checks.values()):
            return 1

        if "--mutations" in sys.argv or "--mutation" in sys.argv:
            wanted = (sys.argv[sys.argv.index("--mutation") + 1]
                      if "--mutation" in sys.argv else None)
            for label, (rel, old, new, expected) in MUTATIONS.items():
                if wanted and label != wanted:
                    continue
                target = FRONTEND / rel
                original = target.read_text()
                if old not in original:
                    check(f"变异锚点存在：{label}", False, rel)
                    return 1
                target.write_text(original.replace(old, new, 1))
                try:
                    result = run_checks(cdp)
                    assert result[expected] is False, f"变异假绿：{label}（{expected}）"
                    print(f"  变异已验红：{label} → {expected}", flush=True)
                finally:
                    target.write_text(original)
        print(f"\n{sum(ok for ok in checks.values())}/{len(checks)} 通过")
        return 0
    finally:
        H.stop(chrome)
        H.stop(service)


if __name__ == "__main__":
    sys.exit(main())
