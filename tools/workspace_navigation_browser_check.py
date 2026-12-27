"""在隔离 Chromium 中实测常驻导航、文稿目录、按需队列和独立监控。"""

import argparse
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as touch
import production_browser_check as bc
from operations_browser_check import session

SCRIPT = (
    bc.FORM_RECORDER
    + """
window.reads = [];
const start = window.setInterval, stop = window.clearInterval;
window.monitorTimers = new Set();
window.setInterval = (fn,ms,...args) => {
  const timer = start(fn, ms, ...args);
  if (ms===5000 && q('.run-page')) monitorTimers.add(timer);
  return timer;
};
window.clearInterval = id => { monitorTimers.delete(id); stop(id); };
window.samples = () => reads.filter(([path])=>path==='/api/system/resources').length;
const send = window.fetch;
window.fetch = (input, init={}) => {
  const path = new URL(input.url || input, location.href).pathname;
  reads.push([path, init.method || 'GET']);
  if(window.failHost && path==='/api/system/resources')
    return Promise.resolve(new Response('{"detail":"采样连接中断"}',{status:503}));
  return send(input, init);
};
window.hidePage = hidden => {
  Object.defineProperty(document,'hidden',{value:hidden,configurable:true});
  document.dispatchEvent(new Event('visibilitychange'));
};
window.fits = () => [document.documentElement,q('.topbar-in'),q('.run-page'),q('#right-dock')]
  .filter(visible).every(el=>el.scrollWidth<=el.clientWidth+1);
"""
)
READY = """qa('[data-metric]').length===4 && !q('[data-sample][data-error]')
  && qa('[data-sample]').every(el=>!el.innerText.includes('正在读取'))"""
MUTATIONS = (
    (
        "js/views/monitor.js",
        "const admin = store.can('system:config');",
        "const admin = true;",
        "只读权限",
    ),
    ("js/views/monitor.js", "clearInterval(timer);", "void timer;", "离开停止轮询"),
    (
        "js/views/writing-documents.js",
        "selection.docTreeCollapsed = !selection.docTreeCollapsed;",
        "selection.docTreeCollapsed = false;",
        "收起目录",
    ),
)


def seed(token):
    pid = bc.api("/api/projects", token, "POST", {"name": "潮声档案"})["id"]
    project = f"/api/projects/{pid}"
    eid = bc.api(project + "/episodes", token, "POST", {"title": "归航"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    for title, text in [
        ("灯塔来信", "最后一盏灯亮了。"),
        ("海雾散去", "风从北方来。"),
        (
            "雨后的码头",
            (
                "外景　旧港码头　黎明\n\n雨停了。栈桥尽头的灯还亮着，倒影被涌上来的浪揉碎。\n\n"
                "岑听澜把信封压在栏杆下，望向海面。一艘小船从薄雾里慢慢靠岸。\n\n"
                "船夫　　今天还去灯塔？\n\n岑听澜　不去了。我来接个人。\n\n船头轻轻一晃。她听见那段熟悉的口哨声。"
            ),
        ),
    ]:
        doc = bc.api(
            project + "/documents",
            token,
            "POST",
            {"episode_id": eid, "kind": "script", "title": title, "content": text},
        )
    return f"#writing/1/a{doc['id']}"


def run(screens=None, frontend=None, before=False):
    with bc.isolated_browser(SCRIPT, frontend=frontend) as (c, token), closing(c.s):

        def verify(label, condition, timeout=2):
            if not bc.wait_for(c, condition, timeout=timeout):
                details = c.eval("""[location.hash,innerWidth,window.__errs,
                  qa('[data-error]').map(el=>el.innerText),q('#view-root')?.innerText.slice(0,160),
                  [document.documentElement,...qa('.topbar-in,.run-page,#right-dock')].map(el=>[el.clientWidth,el.scrollWidth])]""")
                raise AssertionError((label, details))
            print("通过", label, flush=True)

        def click(selector):
            c.eval(f"q('{selector}').click()")

        def shot(name):
            bc.capture(c, screens, name, delay=180)

        route = seed(token)
        bc.viewport(c, 1280, 800)
        bc.mc.go(c, bc.BASE + "/" + route)
        verify("原稿深链", "visible(q('#doc-text'))", 8)
        for width, height, theme in [(1280, 800, "day"), (2560, 1440, "night")]:
            touch.size(c, width, height, theme)
            if not before:
                mode = "compact" if width == 1280 else "pinned"
                verify(
                    f"{width} 默认栏宽",
                    f"document.documentElement.dataset.sidebar==='{mode}' && fits()",
                )
                verify(
                    "唯一模块导航",
                    """!q('.take-nav,#dock-edge,#right-dock-edge') && visible(q('#sidebar-toggle'))
                  && qa('#nav .nav-item[aria-current]').length===1 && !!q('#nav .nav-item[data-v=writing].on')
                  && new Set(qa('#nav .nav-item').map(e=>e.dataset.v)).size===qa('#nav .nav-item').length""",
                )
            shot(("原版" if before else "文稿") + f"-{width}")
        if before:
            return
        click("#sidebar-toggle")
        verify("大屏手动收窄", "q('#sidebar').offsetWidth===76")
        touch.size(c, 1280, 800)
        verify("笔记本保持窄栏", "q('#sidebar').offsetWidth===76")
        click("#sidebar-toggle")
        verify("笔记本展开不挤出", "q('#sidebar').offsetWidth>=196 && fits()")
        touch.size(c, 2560, 1440)
        verify("宽度偏好独立", "q('#sidebar').offsetWidth===76")
        click("#sidebar-toggle")
        touch.size(c, 1280, 800)
        c.eval("window.beforeReload=true")
        c.cmd("Page.reload", ignoreCache=True)
        verify(
            "刷新恢复笔记本偏好",
            """!window.beforeReload && visible(q('#doc-text'))
          && q('#sidebar').offsetWidth>=196""",
            8,
        )
        click("#sidebar-toggle")
        c.eval("""window.editor=q('#doc-text'); window.original=editor.value;
            editor.focus();editor.value+='未保存';editor.dispatchEvent(new Event('input',{bubbles:true}));
            editor.setSelectionRange(2,7)""")
        intact = """editor===q('#doc-text') && editor.value===original+'未保存'
          && editor.selectionStart===2 && editor.selectionEnd===7"""
        click("#doc-tree-toggle")
        verify("收起目录", "!visible(q('#doc-directory')) && " + intact)
        click("#doc-tree-toggle")
        verify("展开保留正文与选区", "visible(q('#doc-directory')) && " + intact)
        click("#queue-toggle")
        verify(
            "仅按需查队列",
            "visible(q('#rd-list .rd-empty')) && !q('#rd-list').innerText.includes('正在') && !samples()",
        )
        shot("队列-1280")
        click("#rd-close")
        verify("关队列不重建编辑器", "q('#right-dock').hidden && " + intact)
        click("#worker-status")
        verify("离开提醒", "visible(q('[data-keep]'))")
        click("[data-keep]")
        verify(
            "管理员概览",
            READY + " && qa('[data-sample]').length===5 && !!q('[data-run-link=back]')",
            8,
        )
        verify(
            "监控不触发实例探测",
            "!reads.some(([p,m])=>p.startsWith('/api/engines')&&m!=='GET')",
        )
        c.eval("window.failHost=true")
        click("[data-run-link=refresh]")
        verify(
            "资源异常隔离",
            "!!q('[data-sample=hardware][data-error]') && !q('[data-sample=workers][data-error]')",
        )
        c.eval("window.failHost=false")
        click("[data-run-link=refresh]")
        verify("手动恢复", READY)
        c.eval("hidePage(true);window.n=samples()")
        c.eval("new Promise(r=>setTimeout(r,5300))")
        verify("后台不采样", "samples()===n")
        c.eval("hidePage(false)")
        verify(
            "前台恢复与趋势",
            READY + " && samples()>n && !!q('[data-metric=cpu] svg')",
            6,
        )
        for width, height, theme in [
            (2560, 1440, "night"),
            (1280, 800, "day"),
            (1024, 768, "day"),
            (820, 1180, "night"),
            (390, 844, "day"),
            (320, 568, "night"),
        ]:
            touch.size(c, width, height, theme)
            verify(f"监控 {width}", "fits() && visible(q('#queue-toggle')) && " + READY)
            shot(f"监控-{width}")
            if width <= 860:
                touch.tap(c, "#module-menu")
                verify(
                    "抽屉定位",
                    "!!q('#module-sheet:modal [data-v=monitor][aria-current]')",
                )
                shot(f"导航-{width}")
                touch.tap(c, "[data-menu-close]")
                touch.tap(c, "#queue-toggle")
                verify(
                    "触控队列",
                    "fits() && visible(q('#rd-monitor')) && !q('#module-sheet').open",
                )
                touch.tap(c, "#rd-close")
        touch.size(c, 1440, 900)
        click("[data-run-link=back]")
        verify(
            "回到同一剧本",
            f"location.hash==='{route}' && q('#doc-text')?.value===original+'未保存'",
            6,
        )
        click("#doc-save")
        verify("恢复后保存", "q('#doc-dirty')?.classList.contains('green')", 6)
        c.eval("window.n=samples()")
        c.eval("new Promise(r=>setTimeout(r,5300))")
        verify(
            "离开停止轮询",
            "samples()===n && !monitorTimers.size && !window.__errs.length",
        )
        click("#queue-toggle")
        click("#rd-monitor")
        verify("队列去监控", READY + " && q('#right-dock').hidden")
        click("[data-run-link=failures]")
        verify("定位失败清单", "q('#gen-status')?.value==='failed'", 8)
        click("#worker-status")
        verify("清单返回", READY, 5)
        click("[data-run-link=storage]")
        verify(
            "全站废片预览",
            """location.hash.startsWith('#models/5') && visible(q('#storage-cleaner #mc-gc-cleaner'))
            && !reads.some(([p])=>p.includes('gc-execute'))""",
            8,
        )
        click("#worker-status")
        verify("监控再次进入", READY)
        click("[data-run-link=operations]")
        verify(
            "兼容管理监控深链",
            "location.hash.startsWith('#models/3') && !!q('#mc-live')",
            8,
        )
        click("#worker-status")
        verify("管理页返回", READY + " && !window.__errs.length")
        c.cmd(
            "Network.setCookie",
            name="fv_session",
            value=session("audit.read", "viewer"),
            url=bc.BASE,
            path="/",
            httpOnly=True,
        )
        c.eval("window.beforeReload=true")
        c.cmd("Page.reload", ignoreCache=True)
        verify(
            "只读权限",
            """!window.beforeReload && qa('[data-metric]').length===4
             && !q('[data-run-link=storage],[data-run-link=operations],.run-engines')
             && !reads.some(([p])=>['/api/engines','/api/system/gc-preview'].includes(p))""",
            8,
        )
        verify("只读加载与前端异常", READY + " && !window.__errs.length", 5)
        shot("只读监控-1440")
        from repositories.users import users

        role = next(
            row for row in bc.api("/api/roles", token) if row["code"] == "viewer"
        )
        users.set_role_permissions(
            role["id"], [p for p in role["permissions"] if p != "job:read"]
        )
        c.eval("window.beforeReload=true")
        c.cmd("Page.reload", ignoreCache=True)
        verify(
            "无作业权限仅见概况",
            "!window.beforeReload && qa('[data-sample]').length===2 && " + READY,
            8,
        )
        click("#queue-toggle")
        verify(
            "无权限不读明细",
            """!visible(q('#rd-go-gen')) && q('#rd-list').innerText.includes('无作业')
            && !reads.some(([p])=>p==='/api/jobs'||p==='/api/jobs/costs') && !window.__errs.length""",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    args = parser.parse_args()
    if args.case is not None:
        path, old, new, label = MUTATIONS[args.case]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                run(frontend=copy)
            except AssertionError as failure:
                if failure.args[0][0] != label:
                    raise
                print("已拦截变异", label, flush=True)
            else:
                raise AssertionError("变异未检出 " + label)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        run(args.screenshots, args.before, bool(args.before))
