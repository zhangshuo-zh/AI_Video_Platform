"""顶栏和登录键盘回归。独立空库，真实按键，变异仅作用于一次性副本。"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import navigation_contract
import production_browser_check as bc

FRONTEND = bc.mc.H.FRONTEND
RECORDER = (
    bc.FORM_RECORDER
    + """
window.focused = s => document.activeElement === q(s);
window.topErrors = [];
addEventListener('error', e => topErrors.push(String(e.message)));
addEventListener('unhandledrejection', e => topErrors.push(String(e.reason)));
"""
)
VK = {"Enter": 13, "Space": 32, "Escape": 27, "ArrowUp": 38, "ArrowDown": 40, "Tab": 9, "End": 35, "Home": 36, "k": 75}


def key(c, name, modifiers=0):
    fields = {
        "key": " " if name == "Space" else name,
        "code": "KeyK" if name == "k" else name,
        "windowsVirtualKeyCode": VK[name],
        "nativeVirtualKeyCode": VK[name],
        "modifiers": modifiers,
    }
    text = {"Enter": "\r", "Space": " "}.get(name)
    c.cmd(
        "Input.dispatchKeyEvent",
        type="keyDown",
        **fields,
        **({"text": text, "unmodifiedText": text} if text else {}),
    )
    c.cmd("Input.dispatchKeyEvent", type="keyUp", **fields)


def check_context(c, test, await_true, pid, other, old_notice):
    """通过真实入口核对模块名、访问记录与 Worker 读取失败后同屏的各个状态。"""
    def search(text):
        key(c, "k", 2)
        c.cmd("Input.insertText", text=text)

    search("山海卷")
    test("sameName", f"""q('#cur-name').textContent==='#{pid} · 山海卷' &&
        [{pid},{other}].every(id=>qa('#palette-list .pal-item').some(el=>el.textContent==='项目 · #'+id+' · 山海卷'))""")
    key(c, "Escape")

    search("运行监控")
    test("monitorAliases", """JSON.stringify(qa('#palette-list .pal-item').map(el=>el.textContent))===
         JSON.stringify(['平台监控','产线中心 / 产线运行','模型中心 / 进程验证'])""")
    key(c, "ArrowDown")
    key(c, "Enter")
    await_true("document.body.dataset.view==='pipeline'")
    test("pipelineRoute", "q('#nav [data-v=pipeline] + .nav-sub .sub.on')?.textContent==='产线运行'")

    c.eval("q('#nav [data-v=assets]').click()")
    await_true("!!q('[data-asset-worker]')")
    search("最近")
    test("sidebarRecent", """qa('#palette-list .pal-item').slice(0,3).map(el=>el.dataset.v).join(',')===
         'assets,pipeline,overview'""")
    key(c, "Escape")
    c.eval("""(async()=>{
      const {api}=await import('/js/api.js');
      const {store}=await import('/js/store.js');
      const read=api.workerStatus;
      window.changeWorker=async online=>{
        api.workerStatus=async()=>{
          if(online===null) throw Error('临时中断');
          return {online,queue:{running:0,queued:2},workers:[],alerts:[]};
        };
        await store.loadWorker();
      };
      window.restoreWorker=()=>{api.workerStatus=read};
      await changeWorker(true);
    })()""")
    test("assetsOnline", """q('#worker-label').textContent==='Worker 在线' &&
        q('[data-asset-worker]').textContent==='Worker 在线' && !q('[data-asset-queue]').hidden""")
    c.eval("changeWorker(null)")
    test("assetsFailure", """q('#worker-label').textContent==='状态待更新' && q('#queue-label').textContent==='—' &&
        q('[data-asset-worker]').textContent==='状态待更新' && q('[data-asset-queue]').hidden""")
    c.eval("changeWorker(false)")
    test("assetsRecovery", """q('#worker-label').textContent==='Worker 离线' &&
        q('[data-asset-worker]').textContent==='Worker 离线'""")

    search("整季排产")
    key(c, "Enter")
    await_true("!!q('#sp-status-refresh')")
    c.eval("q('#sp-status-refresh').focus();changeWorker(null)")
    test("seasonFailure", """q('#worker-label').textContent==='状态待更新' &&
        !!q('.season-workers[data-worker-state=unknown]') && focused('#sp-status-refresh')""")
    c.eval("changeWorker(true)")
    test("seasonRecovery", """q('#worker-label').textContent==='Worker 在线' &&
        !!q('.season-workers[data-worker-state=online]') && focused('#sp-status-refresh')""")
    c.eval("restoreWorker();q('#bell-btn').click()")
    await_true(f"""!!q('.bell-item[data-id="{old_notice}"]')""")
    c.eval(f"""q('.bell-item[data-id="{old_notice}"]').click()""")
    await_true("document.body.dataset.view==='models'")
    test("legacyNotice", """location.hash==='#models/3' && q('[data-ml-sub="3"] h1')?.textContent==='进程验证'""")


def run(c, token, screens):
    results = {}

    def test(name, expr):
        result = c.eval("Boolean(" + expr + ")")
        results[name] = bool(result)
        print(("PASS " if result else "FAIL ") + name, flush=True)

    def await_true(expr):
        assert bc.wait_for(c, expr), (expr, c.eval("[location.hash,topErrors]"))

    def shot(name):
        if screens:
            bc.capture(c, screens, name)

    pid = bc.api("/api/projects", token, "POST", {"name": "山海卷", "description": "", "tags": []})["id"]
    other = bc.api("/api/projects", token, "POST", {"name": "山海卷", "description": "", "tags": []})["id"]
    from notifications import emit

    old_notice = emit(kind="worker_daemon", title="历史记录", audience="config_admins",
                      link_page="models", link_params={"sub": "运行监控"})
    one, two, three = [
        bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": title})["id"]
        for title in ("登临第一峰", "风雪故人来", "长夜与海上的船" * 8)
    ]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": one})
    bc.viewport(c, 1280, 800)
    c.cmd("Page.navigate", url=bc.BASE + "/#projects")
    await_true("!!document.querySelector('#btn-new-project') && !q('#ep-pick').disabled")
    c.eval("q('#ep-pick').focus()")
    key(c, "Enter")
    test(
        "episodeOpen",
        "!q('#ep-menu').hidden && q('#ep-pick').getAttribute('aria-expanded')==='true'",
    )
    print("episodeHeight", c.eval("qa('#ep-menu .pm-item').map(x=>x.offsetHeight)"))
    test(
        "episodeRow",
        "q('#ep-menu .pm-item')?.offsetHeight > 0 && q('#ep-menu .pm-item').offsetHeight<66 && q('#ep-menu').getBoundingClientRect().right<=innerWidth",
    )
    test(
        "episodeSelected",
        "focused('#ep-menu [aria-selected=true]') && q('#ep-pick').getAttribute('aria-controls')==='ep-menu'",
    )
    shot("episode")
    key(c, "End")
    test("episodeEnd", f"""focused('#ep-menu [data-id="{three}"]')""")
    key(c, "Home")
    key(c, "ArrowDown")
    test(
        "episodeArrow",
        f"""focused('#ep-menu [data-id="{two}"]') && q('#cur-episode').textContent.includes('1')""",
    )
    key(c, "Enter")
    bc.wait_for(c, "q('#cur-episode').textContent.includes('2')", timeout=1.2)
    test(
        "episodeCommit",
        "q('#cur-episode').textContent.includes('2') && q('#ep-menu').hidden && focused('#ep-pick')",
    )
    import time

    deadline = time.monotonic() + 1
    while time.monotonic() < deadline and bc.api("/api/context", token)["episode_id"] != two:
        time.sleep(0.05)
    test("episodePersisted", str(bc.api("/api/context", token)["episode_id"] == two).lower())
    c.eval("if(!q('#ep-menu').hidden)q('#ep-pick').click();q('#ep-pick').focus()")
    key(c, "ArrowUp")
    test("episodeArrowOpen", "!q('#ep-menu').hidden")
    key(c, "Escape")
    test("episodeEscape", "q('#ep-menu').hidden && focused('#ep-pick')")
    c.eval("q('#user-btn').focus()")
    key(c, "Space")
    test(
        "accountFocus",
        "focused('[data-act=pwd]') && q('#user-btn').getAttribute('aria-controls')==='user-menu'",
    )
    key(c, "ArrowUp")
    test("accountWrap", "focused('#user-menu [data-act=out]')")
    key(c, "Escape")
    test(
        "accountEscape",
        "q('#user-menu').hidden && focused('#user-btn') && q('#user-btn').getAttribute('aria-expanded')==='false'",
    )
    c.eval("if(!q('#user-menu').hidden)q('#user-btn').click();q('#user-btn').focus()")
    key(c, "Enter")
    key(c, "Tab")
    test("accountTab", "q('#user-menu').hidden && !focused('#user-btn')")
    c.eval("if(!q('#user-menu').hidden)q('#user-btn').click();q('#user-btn').focus()")
    key(c, "Enter")
    key(c, "Enter")
    test("accountPassword", "!q('#gate').hidden && focused('#gate-old') && q('.app').inert")
    if c.eval("q('#gate').hidden"):
        c.eval(
            "if(q('#user-menu').hidden) q('#user-btn').click();q('#user-menu [data-act=pwd]').click()"
        )
    bc.viewport(c, 740, 320)
    c.eval("q('#gate-psave').click()")
    await_true("!q('#gate-perr').hidden")
    shot("password")
    print(
        "passwordMetrics",
        c.eval(
            "(()=>{const g=q('#gate');return [getComputedStyle(g).overflowY,g.clientHeight,g.scrollHeight,q('#gate-form').getBoundingClientRect().top+g.scrollTop,q('#gate-pcancel').getBoundingClientRect().bottom]})()"
        ),
    )
    test(
        "gateScrollable",
        """(()=>{const g=q('#gate');return g.scrollHeight>g.clientHeight && ['auto','scroll'].includes(getComputedStyle(g).overflowY) && q('#gate-form').getBoundingClientRect().top+g.scrollTop>=0})()""",
    )
    c.eval("q('#gate').scrollTop=q('#gate').scrollHeight")
    test("gateBottom", "q('#gate-pcancel').getBoundingClientRect().bottom<=innerHeight")
    shot("password-end")
    c.eval("q('#gate-pcancel').focus()")
    key(c, "k", 2)
    test("gatePasswordBlocked", "q('#palette').hidden && focused('#gate-pcancel')")
    if not c.eval("q('#palette').hidden"):
        key(c, "Escape")
    c.eval("q('#gate-pcancel').click()")
    test("accountRestore", "q('#gate').hidden && !q('.app').inert && focused('#user-btn')")
    bc.viewport(c, 1280, 800)
    c.eval("q('#ep-pick').focus()")
    key(c, "k", 4)
    test(
        "paletteDialog",
        "focused('#palette-input') && !!q('#palette[role=dialog][aria-modal=true]') && q('.app').inert",
    )
    test(
        "palettePolicy",
        "qa('#palette-list .pal-item').length===16 && q('#palette-list [data-v=monitor]') && !q('#palette-list [data-v=shot]')",
    )
    expected = json.dumps(navigation_contract.PRIMARY_LABELS, ensure_ascii=False)
    test("moduleOrder", f"""[qa('#nav .nav-item').map(el=>el.dataset.label),
          qa('#palette-list .pal-item').map(el=>el.textContent)].every(items=>
          JSON.stringify(items)===JSON.stringify({expected}))""")
    key(c, "ArrowDown")
    test(
        "paletteOption",
        """q('#palette-input').getAttribute('role')==='combobox' && q('#palette-input').getAttribute('aria-label') &&
        q('#palette-input').getAttribute('aria-activedescendant')===q('#palette-list [aria-selected=true]')?.id && !!q('#palette-list .cur[data-v=production]')""",
    )
    key(c, "Tab", 8)
    test("paletteFocus", "focused('#palette-input')")
    c.eval("q('#palette-input').focus()")
    c.cmd("Input.insertText", text="不存在这个模块")
    test(
        "paletteEmpty",
        "!!q('#palette-list .pal-empty') && !q('#palette-input').hasAttribute('aria-activedescendant')",
    )
    key(c, "Enter")
    test("noResult", "focused('#palette-input') && document.body.dataset.view==='projects'")
    key(c, "Escape")
    test("paletteRestore", "q('#palette').hidden && focused('#ep-pick') && !q('.app').inert")
    c.eval("q('#ep-pick').focus()")
    key(c, "k", 2)
    c.cmd("Input.insertText", text="模块地图")
    shot("palette")
    key(c, "Enter")
    bc.wait_for(c, "document.body.dataset.view==='overview'", timeout=3)
    test(
        "paletteGo",
        "document.body.dataset.view==='overview' && q('#palette').hidden && !q('.app').inert",
    )
    check_context(c, test, await_true, pid, other, old_notice)
    key(c, "k", 2)
    c.eval("dispatchEvent(new CustomEvent('app:unauthorized'))")
    test(
        "expiredCleanup",
        "q('#palette').hidden && !q('#gate').hidden && focused('#gate-user') && q('.app').inert",
    )
    if not c.eval("q('#palette').hidden"):
        key(c, "Escape")
    c.eval("q('#gate-user').focus()")
    key(c, "k", 2)
    test("gateExpiredBlocked", "q('#palette').hidden && focused('#gate-user')")
    test("errors", "topErrors.length===0")
    # 使用隔离库里的管理员会话模拟首次进入，强改密不允许取消。
    from db import get_conn

    admin = bc.mc._admin_id()
    with get_conn() as conn:
        conn.execute("UPDATE app_user SET must_change_password=1 WHERE id=?", (admin,))
    c.eval("window.forceReloadCheck = true")
    bc.mc.reload_document(c, "#gate-password:not([hidden]) #gate-old")
    await_true(
        "!window.forceReloadCheck && !document.querySelector('#gate-password')?.hidden && !!document.querySelector('#gate-old')"
    )
    key(c, "k", 2)
    test(
        "forceBlocked", "q('#palette').hidden && focused('#gate-old') && q('#gate-pcancel').hidden"
    )
    c.cmd("Network.deleteCookies", name="fv_session", url=bc.BASE)
    c.eval("window.forceReloadCheck = true")
    bc.mc.reload_document(c, "#gate-login:not([hidden]) #gate-user")
    await_true(
        "!window.forceReloadCheck && !!document.querySelector('#gate-user') && !q('#gate').hidden && !q('#gate-login').hidden"
    )
    key(c, "k", 2)
    test("loginBlocked", "q('#palette').hidden && focused('#gate-user') && q('.app').inert")
    test("loginErrors", "topErrors.length===0")
    print("Errors", c.eval("topErrors"))
    return results


MUTATIONS = [
    (
        "js/app.js",
        "    current?.focus();",
        "    if (menu.id!=='user-menu') current?.focus();",
        "accountFocus",
    ),
    (
        "js/app.js",
        "ArrowDown: at + 1, ArrowUp: at - 1",
        "ArrowDown: at, ArrowUp: at - 1",
        "episodeArrow",
    ),
    (
        "js/app.js",
        "    if (!appStarted || !document.getElementById('gate').hidden || !pal.hidden) return;",
        "    if (!pal.hidden) return;",
        "gatePasswordBlocked",
    ),
    (
        "js/app.js",
        "    if (app.inert || document.querySelector('.modal:not([hidden]),dialog[open],.drawer:not([hidden])')) return;",
        "    if (document.querySelector('.modal:not([hidden]),dialog[open],.drawer:not([hidden])')) return;",
        "gatePasswordBlocked",
    ),
    (
        "js/app.js",
        "      target?.focus({ preventScroll: true });",
        "      void target;",
        "paletteRestore",
    ),
    ("js/app.js", "  dismissPalette?.(false);", "  void dismissPalette;", "expiredCleanup"),
    (
        "js/views/asset-workspaces.js",
        "  const w = store.confirmedWorker;",
        "  const w = store.worker;",
        "assetsFailure",
    ),
    (
        "js/notifications.js",
        "label === sub || entry.subAliases?.[label]?.includes(sub)",
        "label === sub",
        "legacyNotice",
    ),
    (
        "css/app.css",
        "var(--page-art), var(--bg);overflow-y:auto;overscroll-behavior:contain;",
        "var(--page-art), var(--bg);overflow-y:hidden;overscroll-behavior:contain;",
        "gateScrollable",
    ),
]


def verify_mutations(frontend):
    # 认证态和背景 inert 任一层都能挡快捷键。该用例一起撤掉两层以恢复旧行为。
    for i, (path, old, new, expected) in enumerate(MUTATIONS):
        if i == 3:
            continue
        with tempfile.TemporaryDirectory(prefix="fv-topbar-") as tmp:
            clone = Path(tmp) / "frontend"
            shutil.copytree(frontend, clone)
            changed = clone / path
            before = changed.read_text()
            assert before.count(old) == 1, old
            after = before.replace(old, new)
            if i == 2:
                _, old2, new2, _ = MUTATIONS[3]
                assert after.count(old2) == 1, old2
                after = after.replace(old2, new2)
            changed.write_text(after)
            assert old not in changed.read_text() and new in changed.read_text()
            if path.endswith(".js"):
                subprocess.run(["node", "--check", changed], check=True)
            proc = subprocess.run(
                [sys.executable, __file__, "--frontend", clone],
                text=True,
                capture_output=True,
                timeout=150,
                check=False,  # 变异副本预期退出 1，下面逐项检查失败原因。
            )
            assert proc.returncode == 1 and "FAIL " + expected in proc.stdout.splitlines(), (
                proc.stdout,
                proc.stderr,
            )
            report = json.loads(proc.stdout.splitlines()[-1])
            assert not report[expected] and report["errors"] and report["loginErrors"], report
            print("DETECTED", expected, [k for k, v in report.items() if not v], flush=True)
            assert (frontend / path).read_text() == before


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--frontend", type=Path, default=FRONTEND)
    p.add_argument("--screens", type=Path)
    p.add_argument("--mutations", action="store_true")
    args = p.parse_args()
    if args.mutations:
        verify_mutations(args.frontend)
        return
    with bc.isolated_browser(RECORDER, frontend=args.frontend.resolve()) as (c, token):
        print("Browser", c.cmd("Browser.getVersion")["product"])
        results = run(c, token, args.screens)
    print(json.dumps(results, ensure_ascii=False))
    if not all(results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
