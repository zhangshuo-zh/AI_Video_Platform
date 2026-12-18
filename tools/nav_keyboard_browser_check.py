#!/usr/bin/env python3
"""导航与右侧监工浮窗的键盘可达性门禁（真浏览器、真键盘事件）。

为什么单独一条：这两处是**壳**（`app.js` 的侧栏、`right-dock.js` 的浮窗），
不是某个视图。视图的键盘问题有 `production_browser_check` 那几个脚本兜着，
壳一直没有——2026-12-12 审查实测：一级导航是 `<div>`，键盘用户整页 Tab 下来
一个入口都进不去；Dock 收起时整条侧栏在屏幕外却仍能被 Tab 到；右侧浮窗的
感应条是 `aria-hidden` 的 `<div>`，键盘根本没有入口。

这条门禁只做三件事，每件都必须是**正反两面**都能验：

  1. 导航项是真 `<button>`，Tab 能停、Enter 能开；
  2. 看不见的东西不可聚焦——Dock 收起（`inert`）、Dock 模式里那排二级项
     （`visibility:hidden`）、右侧浮窗收起（`inert`）；
  3. 键盘打开后焦点落在该落的地方，收起后还回入口；轮询重画不把焦点摘走。

验收纪律：只读页面 + 临时库副本，写操作只发生在 `_harness.temp_dir()` 里；
前端在**临时副本**上跑，变异只改副本，工作区一个字节都不动。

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
        except Exception:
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
    """换页必须整页重载：应用没有 hashchange 监听，改 hash 不会换视图。"""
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

    # ---------- 二、Dock 收起：侧栏 inert，Tab 第一站是入口按钮 ----------
    checks["dock_closed_sidebar_inert"] = ev(
        "document.getElementById('sidebar').hasAttribute('inert')")
    ev("document.activeElement && document.activeElement.blur()")
    press(cdp, "Tab")
    checks["tab_lands_on_dock_entry"] = ev(
        "document.activeElement && document.activeElement.id === 'dock-edge'")
    checks["tab_skips_hidden_sidebar"] = ev(
        "!document.getElementById('sidebar').contains(document.activeElement)")

    # ---------- 三、回车打开 Dock，焦点送进当前项 ----------
    press(cdp, "Enter")
    checks["enter_opens_dock"] = wait_for("""(() => {
      const s = document.getElementById('sidebar');
      return s.classList.contains('dock-open') && !s.hasAttribute('inert');
    })()""")
    checks["dock_entry_aria_expanded"] = ev(
        "document.getElementById('dock-edge').getAttribute('aria-expanded') === 'true'")
    checks["focus_moved_into_nav"] = ev(
        "!!document.activeElement.closest('.nav-item')")

    # ---------- 三b、Dock 浮出时那排内联二级项仍不可聚焦 ----------
    # 它们是 height:0 的展示位，真正的二级入口是浮卡。这条在 Dock 模式下量：
    # `.nav-item.on + .nav-sub`（三个类）权重高过 `html[data-sidebar="dock"] .nav-sub`
    # （属性＋类），会把 visibility 翻回 visible——高度仍是 0，眼睛看不见但 Tab 进得去。
    # 先换到一个**有二级页**的模块：默认首屏是「项目工作台」，它没有二级项，
    # 拿它量这条永远量不到东西（假绿）。
    ev("""(() => {
      const item = document.querySelector('.nav-item[data-v="assets"]');
      item.focus(); item.click(); return true;
    })()""")
    wait_for("document.querySelector('.nav-item.on')?.dataset.v === 'assets'")
    inline = ev("""(() => {
      const on = document.querySelector('.nav-item.on');
      const sub = on?.parentElement.querySelector('.nav-sub .sub');
      const box = sub?.closest('.nav-sub');
      const vis = box ? getComputedStyle(box).visibility : 'no-sub';
      if (sub) sub.focus();
      return JSON.stringify({
        active: on?.dataset.v || null,
        vis,
        focused: sub ? document.activeElement === sub : null,
      });
    })()""")
    info = json.loads(inline) if isinstance(inline, str) else {}
    checks["dock_inline_subs_not_focusable"] = (
        info.get("vis") == "hidden" and info.get("focused") is False)
    if not checks["dock_inline_subs_not_focusable"]:
        print("    诊断：", inline, flush=True)

    # ---------- 四、方向键移动，→ 进二级浮卡，回车切二级页 ----------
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
    checks["arrow_right_enters_sub_flyout"] = wait_for(
        "!!document.activeElement.classList?.contains('dock-fly-sub')")
    press(cdp, "Enter")
    checks["enter_opens_sub_page"] = wait_for(
        "location.hash.startsWith('#writing/1') || location.hash.startsWith('#writing/0')")
    time.sleep(0.4)

    # ---------- 五、Esc 收起并把焦点还回入口 ----------
    # 先把"Dock 开着且焦点在侧栏里"这个前提摆正：上一步可能已经让焦点停在入口上，
    # 那样 Esc 收完焦点本来就在入口，这条断言会不验而绿（变异实测就这么假绿过一次）。
    checks["escape_setup_focus_inside"] = ev("""(() => {
      const sidebar = document.getElementById('sidebar');
      if (!sidebar.classList.contains('dock-open')) document.getElementById('dock-edge').click();
      const item = document.querySelector('.nav-item');
      item.focus();
      return sidebar.classList.contains('dock-open') && document.activeElement === item;
    })()""")
    press(cdp, "Escape")
    checks["escape_returns_focus_to_entry"] = wait_for("""(() => {
      const s = document.getElementById('sidebar');
      return !s.classList.contains('dock-open')
        && s.hasAttribute('inert')
        && document.activeElement.id === 'dock-edge';
    })()""")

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
      if (!sub) return true;      // 当前模块没有二级项，本条不适用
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
    # 还原成 Dock 模式，后面的用例按默认形态验
    ev("document.getElementById('sidebar-toggle').click()")
    time.sleep(0.4)

    # ---------- 七、右侧浮窗：收起 inert，入口是按钮，回车开、Esc 还焦 ----------
    checks["right_dock_closed_inert"] = ev(
        "document.getElementById('right-dock').hasAttribute('inert')")
    checks["right_entry_is_focusable_button"] = ev("""(() => {
      const e = document.getElementById('right-dock-edge');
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
        && document.activeElement.id === 'right-dock-edge';
    })()""")

    # ---------- 七b、鼠标那一路不能被键盘守卫拦死 ----------
    # 真鼠标事件：划过右边缘打开（悬停），点一下页签（浏览器会把焦点留在按钮上），
    # 再把鼠标移开——340ms 后照常收起。守卫如果只写"焦点在里面就不收"，
    # 鼠标用户点一次面板就再也收不掉了。
    # Escape 刚合起时面板还在平移，不能拿收起中的页签坐标点击展开后的面板。
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1430, y=300)
    hovered = wait_for("""(() => {
      const dock = document.getElementById('right-dock');
      return dock.classList.contains('open') && dock.getBoundingClientRect().right <= innerWidth
        && !dock.getAnimations().some(a => a.playState === 'running');
    })()""", timeout=3)
    pos = ev("""(() => {
      const dock = document.getElementById('right-dock');
      const tab = dock.querySelector('#rd-tabs [data-rd-tab].on');
      const t = tab.getBoundingClientRect();
      const x = Math.round(t.x + t.width / 2), y = Math.round(t.y + t.height / 2);
      return { x, y, hit: tab.contains(document.elementFromPoint(x, y)) };
    })()""")
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=pos["x"], y=pos["y"])
    time.sleep(0.2)
    cdp.cmd("Input.dispatchMouseEvent", type="mousePressed", x=pos["x"], y=pos["y"],
            button="left", clickCount=1)
    cdp.cmd("Input.dispatchMouseEvent", type="mouseReleased", x=pos["x"], y=pos["y"],
            button="left", clickCount=1)
    time.sleep(0.3)
    clicked = pos["hit"] and ev("""document.getElementById('right-dock').classList.contains('open')
        && document.activeElement.matches('#rd-tabs [data-rd-tab].on')""")
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=300, y=420)
    closed = wait_for("!document.getElementById('right-dock').classList.contains('open')", timeout=2)
    checks["mouse_hover_opens_and_leaving_closes"] = bool(hovered and clicked and closed)
    if not checks["mouse_hover_opens_and_leaving_closes"]:
        print("右侧面板", {"hovered": hovered, "pos": pos, "clicked": clicked, "closed": closed}, flush=True)

    # 侧栏同一套（只量悬停开合，不点导航项——点了会换视图）
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=6, y=300)
    opened = wait_for("document.getElementById('sidebar').classList.contains('dock-open')")
    cdp.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=700, y=420)
    time.sleep(0.9)
    checks["sidebar_hover_opens_and_leaving_closes"] = bool(opened) and ev(
        "!document.getElementById('sidebar').classList.contains('dock-open')")

    checks["no_js_errors"] = not (ev("window.__fvErrors || []") or [])
    checks["modal_preserves_closed_docks"] = ev("""(async () => {
      const modal = document.createElement('div');
      modal.className = 'modal';
      document.querySelector('main').append(modal);
      await new Promise(resolve => setTimeout(resolve, 0));
      modal.remove();
      await new Promise(resolve => setTimeout(resolve, 0));
      return document.getElementById('sidebar').inert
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
    "drop_sidebar_inert": (
        "js/app.js",
        "setInert(sidebar, 'sidebar', closed);",
        "setInert(sidebar, 'sidebar', false);",
        "dock_closed_sidebar_inert",
    ),
    "drop_dockmode_sub_hidden": (
        "css/app.css",
        "html[data-sidebar=\"dock\"] .nav-item.on + .nav-sub{\n    visibility:hidden;pointer-events:none;transition:none;\n  }",
        "",
        "dock_inline_subs_not_focusable",
    ),
    "drop_right_dock_inert": (
        "js/right-dock.js",
        "setInert(dock, 'right-dock', !open);",
        "setInert(dock, 'right-dock', false);",
        "right_dock_closed_inert",
    ),
    "drop_right_keyboard_entry": (
        "js/right-dock.js",
        "    openDock();\n    (tabsEl?.querySelector('[data-rd-tab].on') || dock).focus({ preventScroll: true });",
        "    openDock();",
        "right_enter_opens_panel",
    ),
    "drop_poll_focus_restore": (
        "js/right-dock.js",
        "    (next || dock).focus({ preventScroll: true });",
        "",
        "poll_keeps_focus_on_item",
    ),
    "drop_escape_refocus": (
        "js/app.js",
        "    syncInert();\n    keep?.focus();",
        "    syncInert();",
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

        chrome = H.launch_chrome(P.PORT)
        cdp = P.CDP(P.wait_for_target())
        cdp.cmd("Page.enable")
        # 无头浏览器默认把页面当成"后台"（document.hidden=true），而浮窗轮询与
        # 全站其它轮询一样，后台一拍都不发——"轮询重画不摘焦点"那条会因此空转。
        # 把页面生命周期显式置成 active，量的才是前台的真实行为。
        try:
            cdp.cmd("Page.setWebLifecycleState", state="active")
        except Exception:
            pass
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
