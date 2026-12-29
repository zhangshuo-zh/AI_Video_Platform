"""06A 首次立项。隔离空库，按 --mutation 在临时前端副本移除创建入口。"""

import argparse
import json
import os
import urllib.request
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path

import library_touch_browser_check as screen
import production_browser_check as bc
from module_map_browser_check import RECORDER

CREATE = ".map-empty [data-home-create]"
PROJECTS = ".map-empty [data-go=projects]"
MODULES = "details[data-home-modules]"
MISSING = "空库首屏缺少创建入口"
CLOSED = "location.hash==='#projects' && q('#new-modal')?.hidden===true"
NO_HISTORY = """!calls.some(([p])=>p==='/api/jobs'||p==='/api/project-cards')"""
NO_WRITE = (
    """!calls.some(([p,m])=>m!=='GET' && (p.startsWith('/api/projects') || p==='/api/context'))"""
)


@contextmanager
def stale_home(c):
    """保留一个空库首页，让前台标签页完成真实建项后再回来。"""
    target = c.cmd("Target.createTarget", url="about:blank", background=True)["targetId"]
    try:
        port = c.s.getpeername()[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
            tab = next(item for item in json.load(response) if item["id"] == target)
        other = bc.P.CDP(tab["webSocketDebuggerUrl"])
        with closing(other.s):
            other.cmd("Page.enable")
            other.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source=bc.mc.COLLECT_ERRORS + "\n" + RECORDER,
            )
            other.cmd("Page.navigate", url=bc.BASE + "/?stale#overview")
            bc.mc.wait_document(other, "stale", CREATE, 0)
            yield other
    finally:
        c.cmd("Target.closeTarget", targetId=target)
        c.cmd("Page.bringToFront")


def inspect(c, token, folder):
    def check(label, expression):
        if bc.wait_for(c, f"Boolean({expression})", 5) is not True:
            raise AssertionError(
                label,
                c.eval("""[location.hash,window.__errs,
                q('#view-root')?.innerText.slice(0,400),document.activeElement?.id,calls]"""),
            )
        print("通过", label, flush=True)

    def navigate(suffix, ready):
        previous = c.eval("performance.timeOrigin")
        c.cmd("Page.navigate", url=bc.BASE + "/" + suffix)
        bc.mc.wait_document(c, suffix, ready, previous)

    def enter(suffix):
        navigate(suffix, ".studio-map .map-empty")
        c.eval("import('/js/store.js').then(({store})=>{window.st=store})")
        check("首页保留普通项目入口且不拉历史", f"visible(q('{PROJECTS}')) && {NO_HISTORY}")

    def plain(selector):
        assert bc.P.click(c, selector) == "clicked"
        check("普通入口不自动新建", CLOSED + " && !__errs.length")

    bc.viewport(c, 1440, 900)
    enter("")
    check(
        "裸地址在关闭桌面试点时进入空库首页",
        "!st.pilotEnabled('desktop_preparation') && !st.projects.length && visible(q('.studio-map'))",
    )
    # 单独定位缺失属性，布局或文案失败不能算作拦截了该变异。
    if c.eval(f"!!q('{CREATE}')") is not True:
        raise AssertionError(MISSING)
    check(
        "创建操作唯一且直说用途",
        f"qa('[data-home-create]').length===1 && q('{CREATE}').innerText.trim()==='创建第一个项目'",
    )
    for width, height in ((1440, 900), (320, 693)):
        for theme in ("day", "night"):
            screen.size(c, width, height, theme)
            check(
                f"{width} {theme} 创建操作首屏可达、页面无横溢、模块默认收起",
                f"""(()=>{{
                    const el=q('{CREATE}'), r=el.getBoundingClientRect();
                    return visible(el) && r.top>=0 && r.bottom<=innerHeight &&
                        r.left>=0 && r.right<=innerWidth &&
                        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)) &&
                        visible(q('{PROJECTS}')) && q('{MODULES}')?.open===false &&
                        document.documentElement.scrollWidth<=innerWidth &&
                        q('.map-empty').scrollWidth<=q('.map-empty').clientWidth+1;
                }})()""",
            )
            bc.capture(c, folder, f"首次立项-{width}-{theme}")

    check("空库不拉作业历史和项目卡片", NO_HISTORY)
    c.eval("""(async()=>{
        const {store}=await import('/js/store.js');
        store.worker={online:false,queue:{queued:3,running:0},alerts:[
          {code:'worker_offline',text:'队列等待中'},
          {code:'concurrency_paused',text:'暂停领取'}]};
        window.dispatchEvent(new Event('app:worker'));
    })()""")
    check(
        "离线和并发告警可同时查看",
        """qa('[data-board-alerts] .gen-alert').length===2 &&
          q('[data-board-queue]').innerText.includes('3') && !!q('[data-monitor-target]')""",
    )
    screen.touch_control(c, CREATE)
    check(
        "一次触屏进入项目中心并聚焦原新建表单",
        """location.hash==='#projects' && visible(q('#new-modal #np-name')) &&
          document.activeElement===q('#np-name') && visible(q('#np-cancel'))""",
    )
    assert bc.P.click(c, "#np-cancel") == "clicked"
    check("取消不写入项目和上下文", f"{CLOSED} && {NO_WRITE} && !__errs.length")
    bc.mc.reload_document(c, "#new-modal", ignore_cache=False)
    check("普通刷新不会重开弹窗", f"{CLOSED} && {NO_WRITE} && !__errs.length")
    assert bc.api("/api/projects?status=all", token) == []

    # 改查询串以强制新文档，避免只改 hash 时复用项目中心的旧视图。
    bc.viewport(c, 1440, 900)
    enter("?direct#overview")
    check("直达地图仍可首次立项", f"visible(q('{CREATE}')) && !q('{MODULES}').open")
    assert bc.P.click(c, MODULES + " > summary") == "clicked"
    module = MODULES + " .mod[data-go=projects]"
    check("展开后显示普通模块", f"q('{MODULES}').open && visible(q('{module}'))")
    check("展开目录保留平台能力", "visible(q('.mod-board [data-go=monitor]'))")
    plain(module)
    c.eval("st.permissions=st.permissions.filter(code=>code!=='project:write');window.calls=[]")
    c.eval(screen.NAVIGATE + "('overview',{})")
    check(
        "只读账户不渲染创建入口，仍可浏览项目",
        f"""!st.can('project:write') && !q('[data-home-create]') &&
              visible(q('{PROJECTS}')) && {NO_HISTORY}""",
    )
    plain(PROJECTS)

    # 复用请求记录器的 503，仅注入启动文档。用户点击重新加载时真正读取隔离库。
    fault = c.cmd("Page.addScriptToEvaluateOnNewDocument", source="window.fail='/api/projects'")
    try:
        navigate("?unavailable", "[data-project-retry]")
        check(
            "首次读取项目 503 明示可重试，不误报空库",
            """calls.some(([p,m])=>p==='/api/projects' && m==='GET') && !q('[data-home-create]') &&
                 q('#view-root').innerText.includes('暂时无法读取项目列表') && !__errs.length""",
        )
    finally:
        c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=fault["identifier"])
    previous = c.eval("performance.timeOrigin")
    assert bc.P.click(c, "[data-project-retry]") == "clicked"
    bc.mc.wait_document(c, "unavailable", CREATE, previous)
    check(
        "重新加载恢复首次立项",
        f"""visible(q('{CREATE}')) && !q('[data-project-retry]') &&
          calls.some(([p,m])=>p==='/api/projects' && m==='GET') && {NO_WRITE} && !__errs.length""",
    )

    enter("?create#overview")
    c.eval("window.fail='/api/projects';q('[data-home-create]').click()")
    check(
        "二次读取项目失败不自动打开", "visible(q('.project-load-error')) && q('#new-modal').hidden"
    )
    with stale_home(c) as stale:
        enter("?submit#overview")
        c.eval("q('[data-home-create]').click()")
        check("回到创建表单", "visible(q('#np-name'))")
        c.eval("q('#np-name').value='封存样片';q('#np-create').click();q('#np-create').click()")
        check(
            "首个项目只建一次",
            """q('#new-modal')?.hidden && st.current?.name==='封存样片' &&
              calls.filter(([p,m])=>p==='/api/projects' && m==='POST').length===1""",
        )
        [project] = bc.api("/api/projects?status=all", token)
        stale.cmd("Page.bringToFront")
        stale.eval("window.calls=[]")
        assert bc.P.click(stale, CREATE) == "clicked"
        assert (
            bc.wait_for(
                stale,
                f"""{CLOSED} && !q('[data-first-project],.project-load-error') &&
            !!q('#proj-rows tr[data-id="{project["id"]}"]') &&
            calls.some(([p,m])=>p==='/api/projects' && m==='GET') && {NO_WRITE} && !__errs.length""",
            )
            is True
        ), stale.eval("[location.hash,window.__errs,calls,q('#view-root')?.innerText.slice(0,300)]")
        print("通过 另一标签页已建项，过期首页点击时重读列表且不自动打开表单", flush=True)

    navigate("?active", ".pt-queue")
    check("已有在产项目仍进工作台", "document.body.dataset.view==='production' && !!q('.pt-queue')")

    bc.api(f"/api/projects/{project['id']}/status", token, "PATCH", {"status": "archived"})
    enter("?archive#overview")
    check(
        "仅有归档项目时提示归档，有写权限也不显示首次立项",
        """st.can('project:write') && st.projects.length===1 && !st.activeProjects.length &&
             q('.map-empty').innerText.includes('归档') && !q('[data-home-create]') && !__errs.length""",
    )
    plain(PROJECTS)

    # 真实的只读账号与无角色账号，使用隔离库短时会话。
    from datetime import datetime, timedelta

    from repositories.users import sessions, users
    from security import new_session_token

    for role in ("viewer", "none"):
        user = users.create(
            "home_" + role, "首页演练", "!", role_codes=["viewer"] if role == "viewer" else []
        )
        value, digest = new_session_token()
        sessions.create(
            digest,
            user["id"],
            (datetime.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"),
        )
        c.cmd(
            "Network.setCookie",
            name="fv_session",
            value=value,
            url=bc.BASE,
            path="/",
            httpOnly=True,
        )
        if role == "viewer":
            enter("?viewer")
            check(
                "只读用户获得加入指引",
                """!q('[data-home-create]') && !st.can('project:write') &&
                  q('.map-empty').innerText.includes('协作人')""",
            )
        else:
            navigate("?denied", "[data-project-retry]")
            check(
                "读取权限不足不能误报空库",
                """!!q('[data-project-retry]') && !q('[data-home-create]')
                  && q('#view-root').innerText.includes('没有读取项目列表的权限')""",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    patch = (
        bc.mutated_frontend("js/views/overview.js", " data-home-create>", " data-home-missing>")
        if args.mutation
        else nullcontext()
    )
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "0"
    with (
        patch as frontend,
        bc.isolated_browser(RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        try:
            inspect(c, token, args.screenshots)
        except AssertionError as exc:
            if not args.mutation or exc.args != (MISSING,):
                raise
            print("精确拦截", MISSING)
        else:
            if args.mutation:
                raise AssertionError("创建入口缺失未被拦截")


if __name__ == "__main__":
    main()
