"""日常制作首页。复用临时库、合成作业和隔离 Chrome，变异仅改一次性前端副本。"""

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import library_touch_browser_check as screen
import module_map_browser_check as board
import production_browser_check as bc

ZERO = "手机显示唯一的零项摘要"
REVIEW = "仅有文稿权限时保留签字提醒且不计入产物"
OFFLINE = "首页和生成中心共用离线排队提示"
MUTATIONS = {
    "zero": ("js/views/overview.js", " data-home-zero>", " data-broken-zero>", ZERO),
    "review": (
        "js/views/overview.js", "go: 'review', tone: 'warn'", "go: 'review', tone: ''", REVIEW
    ),
    "offline": (
        "js/views/overview.js", "waiting: w?.queue?.queued", "waiting: undefined", OFFLINE
    ),
}
LAYOUT = """
(() => {
  const [project,tasks,progress,history,portfolio,context] =
    ['.map-project','.map-tasks','.map-progress','.map-history','.map-portfolio','[data-home-context]'].map(q);
  const [a,b,p,h,f,k]=[project,tasks,progress,history,portfolio,context].map(el=>el.getBoundingClientRect());
  return [project,tasks,progress,history,portfolio,context].every(visible) &&
    !project.contains(progress) && !tasks.contains(progress) &&
    (innerWidth<1241 || (Math.abs(a.top-b.top)<1 && a.right<=b.left+1)) &&
    p.top>=Math.max(a.bottom,b.bottom)-1 &&
    (history.compareDocumentPosition(portfolio)&Node.DOCUMENT_POSITION_FOLLOWING) &&
    (h.bottom<=f.top+1 || (Math.abs(h.top-f.top)<1 && h.right<=f.left+1)) &&
    k.top>=0 && k.bottom<=innerHeight && document.documentElement.scrollWidth<=innerWidth;
})()
"""
SUMMARY = """
(() => {
  const rows=qa('[data-home-zero]').filter(visible);
  const interactive='a,button,input,select,textarea,[role=button],[role=link],[tabindex],[data-go]';
  return rows.length===1 && !rows[0].matches(interactive) && !rows[0].querySelector(interactive) &&
    !qa('.wb-card.clear').some(el=>el.getClientRects().length) &&
    Array.from(rows[0].querySelectorAll('span')).every(el=>el.offsetHeight<=parseFloat(getComputedStyle(el).lineHeight)+1) &&
    document.documentElement.scrollWidth<=innerWidth;
})()
"""


def inspect(c, token, data, folder):
    js = c.eval
    pid, eid = data["pid"], data["episode"]

    def check(name, expr):
        if bc.wait_for(c, f"Boolean({expr})", 6) is not True:
            raise AssertionError(
                name,
                js("""[location.hash,window.__errs,innerWidth,
                q('#view-root')?.innerText.slice(0,750),calls.filter(([,m])=>m!=='GET')]"""),
            )
        print("通过", name, flush=True)

    def click(selector):
        target = f"q({json.dumps(selector)})"
        check(selector, f"visible({target})")
        js(f"{target}.click()")

    def refresh(setup):
        js(
            setup
            + ";window.oldPage=q('.studio-map');window.dispatchEvent(new CustomEvent('app:refresh'))"
        )
        check("已重新挂载首页", "!oldPage.isConnected && !!q('.studio-map')")

    def readonly():
        check(
            "只读且无脚本错误",
            "!calls.some(([p,m])=>p.startsWith('/api/')&&m!=='GET') && !window.__errs.length",
        )
        ctx = bc.api("/api/context", token)
        assert (ctx["project_id"], ctx["episode_id"]) == (pid, eid), ctx

    js("""(async()=>{
        const {store}=await import('/js/store.js');
        const {api}=await import('/js/api.js');
        window.st=store; window.perms=store.permissions;
        window.backend=api; window.originalBoard=api.workbench;
    })()""")
    check("试点真实卡片和制作历史", "visible(q('.map-delivered')) && visible(q('[data-map-job]'))")
    queued = js("st.confirmedWorker.queue.queued")
    assert queued > 0
    check(
        OFFLINE,
        f"""qa('.gen-alert').some(row=>row.innerText.includes('执行器离线') &&
            row.innerText.includes('{queued} 条作业正在排队') &&
            row.innerText.includes('无需重复提交') && !!row.querySelector('[data-monitor-target]'))""",
    )
    click("[data-prep-toggle]")
    check(
        "真实待办同时含零项与非零项",
        """!!q('.wb-grid .wb-card.clear') &&
        visible(q('.wb-card[data-job-status=failed]:not(.clear)'))""",
    )
    counts = bc.api("/api/workbench", token)["counts"]
    check(
        "累计失败保留真实数量",
        f"""+q('.wb-card[data-job-status=failed] b').innerText==={counts["jobs_failed"]} && qa('.wb-card').length===5""",
    )
    for width in (1440, 701):
        screen.size(c, width, 900)
        check(
            f"{width} 桌面原有零卡",
            """!visible(q('[data-home-zero]')) &&
            qa('.wb-card.clear').every(el=>el.getClientRects().length && el.getAttribute('aria-disabled')==='true')""",
        )
    for width in (700, 390, 320):
        screen.size(c, width, 844, "night" if width == 390 else "day")
        check(ZERO, "qa('[data-home-zero]').filter(visible).length===1")
        check(f"{width} 摘要不可交互且零卡不占位", SUMMARY)
        check(
            f"{width} 只合并零项，保留可操作的非零入口",
            """qa('.wb-card').every(el=>{
            const zero=el.classList.contains('clear');
            return zero===q('[data-home-zero]').innerText.includes(el.querySelector('span').innerText) &&
              (zero || (visible(el) && +el.querySelector('b').innerText>0 && el.getAttribute('aria-disabled')!=='true'));
        })""",
        )
        if width == 390:
            bc.capture(c, folder, "经典手机混合待办")
    refresh("""window.emptyBoard={projects:[],counts:{review_documents:0,review_artifacts:0,
        jobs_failed:0,needs_attention:0,signed_ready:0,runs_active:0}};
        backend.workbench=async()=>emptyBoard""")
    check(
        "成功读取全零仍有摘要",
        SUMMARY
        + """ && !qa('.wb-card').some(visible) &&
        ['待你签字','累计失败作业','结果待核对','已签字待合成','运行中产线']
          .every(label=>q('[data-home-zero]').innerText.includes(label))""",
    )
    refresh("""backend.workbench=async()=>({
        counts:{...emptyBoard.counts,review_documents:2,runs_active:1},
        projects:[{...st.current,review_documents:2,runs_active:1}]
    })""")
    check(
        "320 像素首尾两项有值时同排",
        SUMMARY
        + """ && innerWidth===320 && qa('[data-home-zero] span').length===3 && (()=>{
          const cards=qa('.wb-card').filter(visible);
          if(cards.map(el=>el.dataset.go).join()!=='review,pipeline') return false;
          const [a,b]=cards.map(el=>el.getBoundingClientRect());
          return Math.abs(a.top-b.top)<1 && a.right<=b.left+1 &&
              cards.map(el=>el.querySelector('b').innerText).join()==='2,1';
        })()""",
    )
    refresh("""st.permissions=perms.filter(code=>code!=='job:read');
        backend.workbench=async()=>({
          counts:{...emptyBoard.counts,review_documents:2,review_artifacts:3,jobs_failed:4},
          projects:[{...st.current,review_documents:2,review_artifacts:3,jobs_failed:4}]
        })""")
    check(
        REVIEW,
        """qa('.wb-card').length===1 &&
        q('.wb-card.warn[data-map-task=documents] b')?.innerText==='2' &&
        !!q('.mod[data-go=review] .mod-dot') && !q('.mod[data-go=generate] .mod-dot')""",
    )
    refresh("st.permissions=perms; backend.workbench=async()=>({projects:[]})")
    check("缺少整个计数对象不能算作全零", "visible(q('[data-reload-board]')) && !q('[data-home-zero]')")
    js("backend.workbench=async()=>emptyBoard")
    refresh("st.permissions=perms.filter(code=>code!=='job:read')")
    check(
        "权限收窄后只保留签字",
        SUMMARY
        + """ && q('[data-home-zero]').innerText.includes('待你签字') &&
        !/失败作业|待核对|待合成|运行中产线/.test(q('[data-home-zero]').innerText)""",
    )
    refresh("st.permissions=perms;window.fail='/api/workbench';backend.workbench=originalBoard")
    check("待办读取失败不宣称已清空", "visible(q('[data-reload-board]')) && !q('[data-home-zero]')")
    js("window.fail=null")
    click("[data-prep-toggle]")
    check(
        "试点恢复后显示正确项目与集",
        """visible(q('[data-map-job]')) && visible(q('.map-delivered')) &&
        !q('[data-home-resume]') && q('[data-home-context]')?.innerText.includes('潮声手记') &&
        /第\\s*2\\s*集|灯塔以北/.test(q('[data-home-context]').innerText)""",
    )
    check(
        "待办和阶段各自归属正确",
        f"""visible(q('[data-map-owner="{data["foreign"]}"][data-map-task=failed]')) &&
        qa('.map-progress [data-map-stage]').length===4 &&
        qa('.map-progress [data-map-stage]').every(el=>JSON.parse(el.dataset.mapLink).project_id==={pid})""",
    )
    for w, h in ((390, 844), (820, 1024), (1280, 720), (1440, 900)):
        screen.size(c, w, h, "night" if w == 390 else "day")
        js("window.scrollTo(0,0)")
        check(f"{w} 首屏归属、独立进度和历史优先", LAYOUT)
        bc.capture(c, folder, f"试点首页-{w}")
    readonly()

    # 按可见项目逐一核对。文稿审核人无权读取作业，其余计数缺席仍可确认文稿为空。
    refresh("""st.permissions=['project:read','review:read','doc:read'];
        window.docsOnly=st.activeProjects.map(({id,name})=>({id,name,review_documents:0}));
        window.docRows=docsOnly;
        backend.workbench=async()=>({projects:docRows,counts:{review_documents:0}})""")
    check(
        "文稿审核权限下每个在产项目明确为零",
        """docsOnly.length>1 && !q('.map-unread,.map-history') &&
            q('.map-tasks').innerText.includes('暂无待办')""",
    )
    for reason, rows in (
        ("丢失项目", "docsOnly.slice(1)"),
        ("缺少文稿计数", "docsOnly.map((row,i)=>i?row:{id:row.id,name:row.name})"),
    ):
        refresh("window.docRows=" + rows)
        check(
            reason + "时待办可重读且不报空",
            """visible(q('.map-tasks .map-unread [data-reload-board]')) &&
            !q('.map-tasks').innerText.includes('暂无待办')""",
        )
    refresh("st.permissions=perms; backend.workbench=originalBoard")
    check(
        "恢复待办和历史",
        "visible(q('[data-map-job]')) && visible(q('[data-map-task]')) && !q('.map-unread')",
    )

    click(".mod-board [data-go=audio]")
    click('#view-root [data-sub="1"]')
    music = f"""location.hash==='#audio/1' && q('#audio-kind')?.value==='music' &&
        +q('#audio-ep')?.value==={eid} && visible(q('#view-root [data-sub="1"][aria-current=page]'))"""
    check("通过音频中心进入本集音乐管理", music)
    for revoked in (False, True):
        click('#nav [data-v="overview"]')
        check(
            "返回地图显示音频入口",
            "visible(q('[data-home-resume]')) && q('[data-home-resume]').innerText.includes('音频中心')",
        )
        if revoked:
            # 路由一旦启动就会作废检查点，避免用旧 DOM 仍可见误判为未跳转。
            js("""import('/js/router.js').then(({navigationCheckpoint})=>{
                window.unchanged=navigationCheckpoint();
                st.permissions=perms.filter(code=>code!=='audio:read');
            })""")
        click("[data-home-resume]")
        if revoked:
            check(
                "临时撤销音频读取权限后旧按钮不能导航",
                "unchanged() && location.hash==='#overview' && visible(q('.studio-map'))",
            )
            js("st.permissions=perms")
        else:
            check("继续入口恢复音频二级页和当前集", music)
    readonly()

    def home():
        click('#nav [data-v="overview"]')
        check(
            "同项目同集返回项目工作台入口",
            """visible(q('[data-home-resume]')) &&
            q('[data-home-resume]').innerText.includes('项目工作台')""",
        )

    click('#nav [data-v="production"]')
    check("直接进入项目工作台", "document.body.dataset.view==='production' && !q('.studio-map')")
    home()
    bc.capture(c, folder, "继续工作")
    click("[data-home-resume]")
    check(
        "继续入口真实返回工作台", "document.body.dataset.view==='production' && !q('.studio-map')"
    )
    home()
    readonly()
    bc.mc.reload_document(c, "[data-map-job]")
    check(
        "刷新文档后同一集也不恢复旧入口",
        """!q('[data-home-resume]') &&
        q('[data-home-context]').innerText.includes('潮声手记') &&
        /第\\s*2\\s*集|灯塔以北/.test(q('[data-home-context]').innerText)""",
    )
    js("import('/js/store.js').then(({store})=>{window.st=store})")
    click('#nav [data-v="production"]')
    check("刷新后重新进入工作台", "document.body.dataset.view==='production' && !q('.studio-map')")
    home()
    # 只切换标签内的选择，不调用写回接口。换集和换项目分别从有入口的状态出发。
    refresh("st.currentEpisodeId=st.episodes.find(e=>e.seq===1).id")
    check(
        "换集后不沿用旧入口",
        """!q('[data-home-resume]') &&
        /第\\s*1\\s*集|旧港归航/.test(q('[data-home-context]').innerText)""",
    )
    click('#nav [data-v="production"]')
    check("第一集进入工作台", "document.body.dataset.view==='production' && !q('.studio-map')")
    home()
    refresh("st.currentEpisodeId=null")
    check("取消选集后不沿用旧入口", "visible(q('[data-home-context]')) && !q('[data-home-resume]')")
    refresh("st.currentEpisodeId=st.episodes.find(e=>e.seq===1).id")
    click('#nav [data-v="production"]')
    check(
        "再次选择第一集进入工作台", "document.body.dataset.view==='production' && !q('.studio-map')"
    )
    home()
    js(f"st.resetProject({data['foreign']});st.loadEpisodes({data['foreign']}).then(()=>true)")
    refresh(f"st.currentEpisodeId={data['target']}")
    check(
        "换项目后只显示新归属",
        """!q('[data-home-resume]') &&
        q('[data-home-context]').innerText.includes('萤火列车') &&
        !q('[data-home-context]').innerText.includes('潮声手记')""",
    )
    readonly()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    patch = bc.mutated_frontend(*change[:3]) if change else nullcontext()
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1")
    with (
        patch as frontend,
        bc.isolated_browser(board.RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        data = board.seed(token)
        board.start(c, data)
        try:
            inspect(c, token, data, args.screenshots)
        except AssertionError as exc:
            if not change or exc.args[0] != change[-1]:
                raise
            print("精确拦截", change[-1])
        else:
            if change:
                raise AssertionError("漏拦 " + change[-1])


if __name__ == "__main__":
    main()
