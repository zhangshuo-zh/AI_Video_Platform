"""两个项目、两个账号及同源双标签页通知。只在临时库中构造数据。"""
import argparse
import json
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import production_browser_check as bc
from platform_ui_browser_check import RECORDER, wait


def open_bell(c):
    c.eval("q('#bell-btn').click()")
    wait(c, "!!q('#bell-menu:not([hidden]) .bell-item')", "通知列表没有打开")


def second_tab(c):
    target = c.cmd("Target.createTarget", url="about:blank", background=True)["targetId"]
    port = c.s.getpeername()[1]
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
        tab = next(x for x in json.load(r) if x["id"] == target)
    other = bc.P.CDP(tab["webSocketDebuggerUrl"])
    for name in ("Page", "Runtime", "Network"):
        other.cmd(name + ".enable")
    other.cmd("Page.addScriptToEvaluateOnNewDocument", source=bc.mc.COLLECT_ERRORS + "\n" + RECORDER)
    bc.mc.go(other, bc.BASE + "/#generate")
    return other


def check(c, token, screens):
    import notifications
    from db import get_conn
    from repositories.users import sessions, users
    from security import new_session_token

    editor = users.create("bell_editor", "普通编辑", "!", role_codes=["editor"])
    second_token, digest = new_session_token()
    sessions.create(digest, editor["id"], (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))
    projects = [bc.api("/api/projects", token, "POST", {"name": title, "description": "", "tags": []})["id"]
                for title in ("通知甲", "通知乙")]
    with get_conn() as db:
        db.execute("UPDATE project SET owner_id=? WHERE id=?", (editor["id"], projects[1]))
        db.execute("DELETE FROM project_member WHERE project_id=?", (projects[1],))
    for project, title in zip(projects, ("仅甲可见", "仅乙可见"), strict=True):
        for _ in range(3):
            notifications.emit(kind="job_failed", audience=f"project:{project}", dedupe_key="same", title=title)
    bc.mc.go(c, bc.BASE + "/#generate")
    open_bell(c)
    assert c.eval("qa('.bell-item').length===1 && q('.bell-item').innerText.includes('仅甲可见')")
    other = second_tab(c)
    open_bell(other)
    c.cmd("Page.bringToFront")
    other.eval("q('#bell-read-all').click()")
    wait(other, "q('#bell-menu').hidden && q('#bell-dot').hidden", "第二页点已读")
    wait(c, "!!q('#bell-read-all')?.disabled && !q('.bell-item.unread')", "跨标签已读同步")
    print("两个标签页各显示一条，已读同步通过", flush=True)
    c.eval("""window.realFetch=fetch;window.offline=true;window.fetch=(input,init)=>{
      if (window.offline && String(input.url || input).includes('/api/notifications')) throw Error('断线');
      return realFetch(input,init);
    };q('#bell-btn').click();q('#bell-btn').click();""")
    wait(c, "!!q('.bell-retry') && q('#bell-menu').innerText.includes('上次同步于')", "断线要显示上次成功")
    assert c.eval("!q('.bell-item') && !q('#bell-read-all') && !!q('#bell-btn.is-stale')")
    bc.capture(c, screens, "通知断线")
    c.eval("offline=false;q('.bell-retry').click()")
    wait(c, "!!q('.bell-item') && !q('.bell-retry') && !q('#bell-btn.is-stale')", "通知重连")
    c.eval("""window.fetch=async(input,init)=>{
      const response=await realFetch(input,init);
      if (String(input.url || input).includes('/api/notifications')) {
        await new Promise(resolve=>{window.delayed=resolve;});
      }
      return response;
    };q('#bell-btn').click();q('#bell-btn').click();""")
    wait(c, "!!window.delayed", "模拟慢回包")
    c.eval("""(async()=>{
      const {stopNotifications}=await import('/js/notifications.js');
      stopNotifications();window.fetch=realFetch;delayed();
      await new Promise(r=>setTimeout(r,100));return true;
    })()""")
    assert c.eval("q('#bell-menu').hidden && !q('.bell-item') && q('#bell-dot').hidden")
    print("断线、恢复及失效会话慢响应通过", flush=True)
    other.cmd("Page.bringToFront")
    open_bell(other)
    other.cmd("Network.setCookie", name="fv_session", value=second_token, url=bc.BASE, path="/", httpOnly=True)
    other.eval("q('#bell-btn').click();q('#bell-btn').click()")
    wait(other, "q('#bell-menu').innerText.includes('账号已切换') && !q('.bell-item')", "旧标签不能看新账号")
    uid = bc.api("/api/auth/me", token)["user"]["id"]
    assert other.eval(f"""(async()=> (await fetch('/api/notifications/read?viewer_id={uid}',
       {{method:'POST',headers:{{'Content-Type':'application/json'}},body:'{{"ids":[]}}'}})).status)()""") == 409
    bc.mc.go(other, bc.BASE + "/#generate")
    open_bell(other)
    assert other.eval("""qa('.bell-item').length===1 && !!q('.bell-item.unread') &&
      q('.bell-item').innerText.includes('仅乙可见') && !q('#bell-menu').innerText.includes('仅甲可见')""")
    assert not other.eval("window.__errs"), other.eval("window.__errs")
    print("两账号项目隔离与旧标签误点全部已读拦截通过", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with bc.isolated_browser(RECORDER) as (browser, admin_token):
        check(browser, admin_token, args.screenshots)
