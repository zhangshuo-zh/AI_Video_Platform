"""项目库操作、跨页返回、归档和删除失败恢复。仅操作全新临时库和模拟故障。"""

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import project_center_browser_check as center

bc = center.bc
screen = center.screen
MUTATIONS = {
    "arrow": (
        "workspace/project-directory.js",
        "const columns = split < 0 ? rows.length : split;",
        "const columns = 1;",
        "按实际列数下移",
    ),
    "batch": (
        "views/projects.js",
        "if (issueOnly && picked.size && box)",
        "if (false)",
        "批选不切项目",
    ),
    "enter": ("views/projects.js", "else next.focus();", "else npCreate.click();", "回车不提交"),
    "invite": (
        "workspace/project-create.js",
        "input.checked = false;",
        "input.checked = true;",
        "取消指定同名账号",
    ),
    "trail": (
        "workspace/directory-return.js",
        "button.onclick = event => {",
        "button.onclick = event => { return;",
        "回项目原行",
    ),
    "focus": (
        "workspace/directory-return.js",
        "if (watch.signal.aborted ||",
        "if (false ||",
        "迟到的进度不抢焦点",
    ),
    "archive": (
        "store.js",
        "unsavedFallback = { user, project: next };",
        "unsavedFallback = null;",
        "回退写入失败可补存",
    ),
    "delete": (
        "views/projects.js",
        "okBtn.disabled = !pending?.ready ||",
        "okBtn.disabled = !pending ||",
        "清点未完成禁止删除",
    ),
}


def exercise(c, token, data, shots, before):
    js = c.eval
    pid, other, signed = data["pid"], data["foreign"], data["signed"]
    current, latest = data["episode"], data["last"]
    version = "原版" if before else "新版"

    def row(ident):
        return f'#proj-rows tr[data-id="{ident}"]'

    def test(name, expr, seconds=5):
        if bc.wait_for(c, f"Boolean({expr})", seconds) is not True:
            raise AssertionError(
                name,
                js("""[location.hash,st.currentId,st.currentEpisodeId,
                document.activeElement?.outerHTML.slice(0,200),window.__errs,window.calls.slice(-7),
                q('#view-root')?.innerText.slice(0,430)]"""),
            )
        print("通过", name, flush=True)

    def click(selector):
        el = f"q({json.dumps(selector)})"
        assert bc.wait_for(c, f"visible({el})") is True, selector
        js(el + ".click()")

    def key(name, code):
        for kind in ("rawKeyDown", "keyUp"):
            c.cmd(
                "Input.dispatchKeyEvent", type=kind, code=name, key=name, windowsVirtualKeyCode=code
            )

    def shot(name):
        bc.capture(c, shots, version + "-" + name)

    def context(ident, episode=None):
        saved = bc.api("/api/context", token)
        assert saved["project_id"] == ident and saved["episode_id"] == episode, saved

    js("""window.pRows=()=>qa('#proj-rows tr[data-id]:not([hidden])');
    window.writes=(m,path)=>calls.filter(([p,method])=>p===path&&m===method).length;
    window.onScreen=el=>!!el&&el.getBoundingClientRect().top>=48&&el.getBoundingClientRect().bottom<=innerHeight;
    window.room=()=>document.documentElement.scrollWidth<=innerWidth;
    window.calls=[]""")
    screen.size(c, 1280, 800)
    js("pRows()[0].focus();window.firstY=pRows()[0].offsetTop")
    key("ArrowDown", 40)
    print("首排下移后所在序号", js("pRows().indexOf(document.activeElement)+1"))
    if not before:
        test(
            "按实际列数下移",
            """document.activeElement===pRows().find(r=>r.offsetTop>firstY)
           &&pRows().filter(r=>r.offsetTop===firstY).length===3""",
        )
        key("ArrowUp", 38)
        key("ArrowRight", 39)
        test("左右相邻", "pRows()[1]===document.activeElement")
        key("ArrowDown", 40)
        test("末行缺列", "pRows().at(-1)===document.activeElement")
        screen.size(c, 820, 1180)
        js("pRows()[0].focus()")
        key("ArrowDown", 40)
        test("平板重排", "pRows()[2]===document.activeElement")
        click("[data-list]")
        js("pRows()[0].focus()")
        key("ArrowDown", 40)
        test("清单逐行", "pRows()[1]===document.activeElement")
        click("[data-grid]")
        js("field('#proj-search','短剧');pRows()[0].focus()")
        key("ArrowRight", 39)
        test("只在可见项目间移动", "pRows().length===2&&pRows()[1]===document.activeElement")
        js("field('#proj-search','');q('tr.sel .row-pick').focus()")
        key("ArrowDown", 40)
        test("不抢子控件按键", "document.activeElement.matches('.row-pick')")

    screen.size(c, 1440, 900)
    js("window.scrollTo(0,0);document.activeElement.blur()")
    shot("项目库")
    if not before:
        test(
            "待核对与失败颜色分离",
            """getComputedStyle(q('tr.sel .pc-check')).color!==
          getComputedStyle(q('tr.sel .pc-alert:not(.pc-check)')).color""",
        )
    click("#btn-new-project")
    test("协作候选已载入", "qa('[data-np-member]').length===3")
    js(f"""field('#np-name','新项目');field('#np-find','studio1');
       q('[data-np-member="{data["uid1"]}"]').click();field('#np-find','studio2');
       q('[data-np-member="{data["uid2"]}"]').click();field('#np-find','林川');
       window.fail='POST /api/projects';q('#np-name').focus()""")
    shot("跨搜索邀请")
    key("Enter", 13)
    print("仅按回车发出的建项请求", js("writes('POST','/api/projects')"))
    if before:
        return
    test("回车不提交", "document.activeElement.id==='np-tags'&&!writes('POST','/api/projects')")
    key("Enter", 13)
    test("标签回车下一项", "document.activeElement.id==='np-desc'&&!writes('POST','/api/projects')")
    test(
        "可核对全部账号",
        """qa('#np-chosen button').length===2&&q('#np-chosen').innerText.includes('@studio1')
        &&q('#np-chosen').innerText.includes('@studio2')&&q('#np-create').innerText.includes('2 人')""",
    )
    screen.size(c, 390, 844, "night")
    js("q('#np-chosen').scrollIntoView({block:'center'})")
    shot("手机邀请")
    js("qa('#np-chosen button').find(b=>b.innerText.includes('@studio1')).click()")
    test(
        "取消指定同名账号",
        f"""!q('[data-np-member="{data["uid1"]}"]').checked&&q('[data-np-member="{data["uid2"]}"]').checked
       &&q('#np-create').innerText.includes('1 人')&&document.activeElement.innerText.includes('@studio2')&&room()""",
    )
    click("#np-cancel")
    click("#btn-new-project")
    test(
        "不在草稿中保留邀请",
        "qa('[data-np-member]').length===3&&!q('[data-np-member]:checked')&&q('#np-chosen').hidden",
    )
    click("#np-cancel")
    js("window.fail=null;window.calls=[]")
    click(row(pid) + " .row-pick")
    click(row(other) + " .proj-main")
    test(
        "批选不切项目",
        f"qa('.row-pick:checked').length===2&&st.currentId==={pid}&&!writes('PUT','/api/context')",
    )
    js(f"""q('{row(other)}').focus()""")
    key("Enter", 13)
    test(
        "批选键盘增减不切项目",
        f"qa('.row-pick:checked').length===1&&st.currentEpisodeId==={current}&&!writes('PUT','/api/context')",
    )
    click("[data-batch=clear]")

    js("field('#proj-search','短剧')")
    click("#pc-filter")
    link = row(other) + " .pc-alert"
    click(link)
    test(
        "手机进入对应项目异常队列",
        f"""q('#gen-status')?.value==='recovery-failed'&&q('#gen-project')?.value==='{other}'
        && q('.directory-return')?.innerText.includes('#{other} ')&&onScreen(q('.directory-return button'))&&room()""",
    )
    context(other)
    if shots:
        test("暂存提示已退场", "!qa('.toast-item').some(visible)", 10)
    test("手机返回按钮可触达", "q('[data-directory-back]').getBoundingClientRect().height>=44")
    shot("手机队列返回")
    js("window.calls=[]")
    click(".directory-return button")
    test(
        "回项目原行",
        f"""document.activeElement===q('{link}')&&onScreen(q('{link}'))&&
        q('#proj-search').value==='短剧'&&q('#pc-filter').getAttribute('aria-pressed')==='true'&&
        st.currentId==={other}&&!writes('PUT','/api/context')""",
    )
    context(other)
    shot("手机回项目")
    click(link)
    test("可再次进入", "!!q('.directory-return')")
    js("window.hold='GET /api/project-cards';window.resume=null")
    click(".directory-return button")
    test("进度正在读取", "!!window.resume&&!!q('#proj-search')")
    js("q('#proj-search').focus()")
    key("Home", 36)
    js("resume()")
    test("刷新完毕", "q('#pc-phase')?.disabled===false")
    test("迟到的进度不抢焦点", "document.activeElement.id==='proj-search'")
    click(link)
    test("待核对变化", "visible(q('.directory-return button'))")
    js(f"window.omit={other}")
    click(".directory-return button")
    test(
        "原卡不再匹配不清筛选",
        """q('#proj-msg')?.innerText.includes('原项目')&&q('#proj-search').value==='短剧'
        &&document.activeElement.id==='proj-count'""",
    )
    js("window.omit=null")
    screen.size(c, 1440, 900)
    click("[data-pc-map]")
    delivery = f'[data-map-row="{signed}"] .map-delivered'
    click(delivery)
    test(
        "工作台标明当前项目",
        f"""visible(q('[data-project-desk="{signed}"] #panel-deliver'))&&
        q('[data-directory-back]')?.innerText.includes('返回模块地图')&&
        q('[data-project-desk] .page-head p')?.innerText.includes('#{signed} ')&&!q('.directory-return')""",
    )
    shot("工作台返回")
    for w, h in ((320, 568), (390, 844), (820, 1180), (1280, 800), (2560, 1440)):
        screen.size(c, w, h, "night" if w in (390, 2560) else "day")
        test(
            f"工作台入口 {w}",
            """room() && onScreen(q('[data-directory-back]')) &&
          q('[data-directory-back]').scrollWidth<=q('[data-directory-back]').clientWidth+1""",
        )
        if w == 390:
            shot("手机工作台")
    screen.size(c, 1440, 900)
    js("window.calls=[]")
    click("[data-directory-back]")
    test(
        "返回精确交付行",
        f"""q('{delivery}')===document.activeElement&&st.currentId==={signed}&&!writes('PUT','/api/context')""",
    )
    click("[data-map-urgent]")
    failed = f'[data-map-task=failed][data-map-owner="{other}"]'
    click(failed)
    test(
        "地图进入另一项目队列",
        f"""q('#gen-project')?.value==='{other}'&&visible(q('.directory-return button'))""",
    )
    click(".directory-return button")
    test(
        "保留地图异常条件",
        f"""q('[data-map-urgent]')?.getAttribute('aria-pressed')==='true'
        &&document.activeElement===q('{failed}')""",
    )
    click("[data-map-today]")
    job = f'[data-map-job="{latest}"]'
    click(job)
    test("最近作业打开正确详情", f"""q('#gen-drawer-title')?.innerText==='作业 #{latest}'""")
    click("#gen-drawer-close")
    test(
        "关闭详情后入口还在",
        "visible(q('.directory-return button'))&&!visible(q('#gen-drawer-close'))",
    )
    click(".directory-return button")
    test(
        "返回最近作业保留今日范围",
        f"""document.activeElement===q('{job}')&&q('[data-map-today]').getAttribute('aria-pressed')==='true'""",
    )
    context(other, data["target"])
    click(delivery)
    test("进入工作台", "!!q('[data-directory-back]')")
    js("route('overview').then(()=>route('production'))")
    test("普通导航清理来源", "!!q('[data-project-desk]')&&!q('[data-directory-back]')")
    js("route('projects')")
    test("项目库加载完毕", "q('#pc-phase')?.disabled===false")
    click("[data-pc-reset]")
    click("[data-status=active]")

    js("window.calls=[];window.fail='PUT /api/context'")
    click(f'[data-more="{signed}"]')
    click("#row-menu [data-act=archive]")
    click("[data-d-ok]")
    test(
        "回退写入失败可补存",
        f"""visible(q('[data-pc-unsaved] button'))&&st.currentId!=={signed}&&
        writes('PATCH','/api/projects/{signed}/status')===1&&writes('PUT','/api/context')===1""",
    )
    fallback = js("st.currentId")
    shot("归档补存")
    click("[data-pc-unsaved] button")
    test(
        "补存失败保留入口",
        "writes('PUT','/api/context')===2&&visible(q('[data-pc-unsaved] button'))",
    )
    js("""window.fail=null;window.hold='PUT /api/context';window.resume=null;
        q('[data-pc-unsaved] button').click();q('[data-pc-unsaved] button').click()""")
    test(
        "补存防重复",
        "!!window.resume&&writes('PUT','/api/context')===3&&q('[data-pc-unsaved] button').disabled",
    )
    js("resume()")
    test(
        "补存不重复归档",
        f"""!q('[data-pc-unsaved]')&&writes('PATCH','/api/projects/{signed}/status')===1""",
    )
    context(fallback)
    click("[data-status=archived]")
    click(row(signed) + " [data-pc-restore]")
    test("恢复不反切", f"""st.currentId==={fallback}&&visible(q('{row(signed)} .pc-stage'))""")
    context(fallback)

    # 使用单独的空项目，清点与删除均不接触任何已有库或文件。
    empty = bc.api("/api/projects", token, "POST", {"name": "隔离删除样例"})["id"]
    js("route('projects')")
    test("读取隔离空项目", f"""visible(q('{row(empty)} .pc-routes button'))""")
    js(f"""window.hold='GET /api/projects/{empty}/summary';window.resume=null;window.calls=[]""")
    click(f'[data-more="{empty}"]')
    click("#row-menu [data-act=delete]")
    test("清点请求已挂起", "!!window.resume")
    js("field('#del-confirm','隔离删除样例')")
    test("清点未完成禁止删除", "q('#del-ok').disabled")
    js("resume()")
    test("清点和确认匹配可继续", "visible(q('#del-ok'))")
    js(f"""window.fail='DELETE /api/projects/{empty}';q('#del-ok').click()""")
    test(
        "删除失败要求重新核对",
        """visible(q('#del-confirm'))&&!q('#del-confirm').value&&q('#del-ok').disabled""",
    )
    js("""window.fail=null;window.resume=null;
      const wrapped=window.fetch;
      window.fetch=async(input,opts)=>{
        if(opts?.method==='DELETE')await new Promise(r=>window.resume=r);
        return wrapped(input,opts);
      };
      field('#del-confirm','隔离删除样例');q('#del-ok').click();q('#del-ok').click()""")
    test(
        "删除中锁住确认和取消",
        """!!window.resume&&q('#del-confirm').disabled&&q('#del-cancel').disabled&&
        q('#del-ok').getAttribute('aria-busy')==='true'&&q('#del-ok').innerText.includes('删除中')""",
    )
    js("resume()")
    test(
        "只删除隔离样例且无额外请求",
        f"""!q('{row(empty)}')&&writes('DELETE','/api/projects/{empty}')===2&&
        !window.__errs.length&&st.currentId==={fallback}""",
    )
    c.cmd("Page.reload", ignoreCache=True)
    test(
        "强制重载后选择一致且无旧来源",
        f"""!!window.q&&!!q('.pc-current[data-pc-for="{fallback}"]')
        &&!q('[data-pc-unsaved],.directory-return')&&!window.__errs.length""",
    )
    context(fallback)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", type=Path)
    mode.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    source = (
        bc.mutated_frontend("js/" + change[0], *change[1:3])
        if change
        else nullcontext(args.baseline)
    )
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1")
    with (
        source as frontend,
        bc.isolated_browser(center.RECORDER, frontend=frontend) as (client, session),
        closing(client.s),
    ):
        fixture = center.seed(session)
        center.start(client, fixture)
        try:
            exercise(client, session, fixture, args.screenshots, args.baseline)
        except AssertionError as exc:
            if not change or exc.args[0] != change[-1]:
                raise
            print("精确拦截", change[-1])
        else:
            if change:
                raise AssertionError("漏拦 " + change[-1])
