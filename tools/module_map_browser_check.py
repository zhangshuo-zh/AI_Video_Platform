"""模块地图。临时库和独立浏览器，项目、签字、重试链通过平台只读聚合。"""

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import library_touch_browser_check as screen
import production_browser_check as bc
import production_desk_browser_check as desk

RECORDER = (
    bc.FORM_RECORDER
    + """
window.calls=[];
const send = window.fetch;
window.fetch=async(input,init={})=>{
 const url=new URL(input.url||input,location.href);
 const path=url.pathname;
 calls.push([path,init.method||'GET',url.search]);
 if(window.fail===path) return new Response('{}',{status:503,headers:{'Content-Type':'application/json'}});
 const held=window.hold===path;
 if(held) {
    window.hold=null;
    window.oldTotals=q('[data-map-totals]');
    window.heldSignal=init.signal;
 }
 const response=await send(input,init);
 if(held) {
    const data=await response.json();
    await new Promise(r=>window.resume=r);
    window.released=true;
    return Response.json(data);
 }
 if(window.omit && path==='/api/project-cards')
    return Response.json((await response.json()).filter(card=>card.project_id!==window.omit));
 return response;
};
"""
)


def seed(token):
    import services
    from db import get_conn
    from repositories.compositions import compositions
    from repositories.jobs import jobs
    from repositories.reviews import reviews
    from tests.test_production import _succeeded_video_job

    admin = bc.mc._admin_id()

    def project(name, count):
        pid = bc.api("/api/projects", token, "POST", dict(name=name, art_style="2d"))["id"]
        eids = [
            bc.api(f"/api/projects/{pid}/episodes", token, "POST", dict(title=f"风起 {i + 1}"))[
                "id"
            ]
            for i in range(count)
        ]
        return pid, eids

    signed, eps = project("长风渡口", 3)
    for eid in eps[:2]:
        job = _succeeded_video_job(signed, eid, None, "mock", "mock-1")
        compositions.create(
            project_id=signed,
            episode_id=eid,
            pipeline_run_id=None,
            version=1,
            timeline={"mode": "standard"},
            params={"mode": "standard"},
            job_id=job["id"],
            created_by=None,
        )
        reviews.upsert_sign(
            project_id=signed,
            target_kind="job",
            target_id=job["id"],
            gate_id=None,
            base_version=services.artifact_version(job),
            anchor="artifact",
            decision="approved",
            note="",
            user_id=admin,
        )
    recovered, res = project("云端邮局", 1)
    foreign, fs = project("萤火列车", 4)
    archived, _ = project("已封存的旧片", 0)
    with get_conn() as conn:
        conn.execute("UPDATE project SET status='archived' WHERE id=?", (archived,))
    pid, episodes, ids = desk.seed(token)
    with get_conn() as conn:
        conn.execute("UPDATE job SET queued_at=datetime('now','localtime','-1 day')")

    def record(p, e, status, parent=None):
        jid = jobs.create(
            dict(
                project_id=p,
                episode_id=e,
                capability="video",
                kind="video_local",
                execution_mode="local",
                provider_code="mock",
                model_code="mock-1",
                created_by=admin,
                prompt_snapshot="首页不应展示这段提示词",
            )
        )["id"]
        # 只还原历史，不测试执行器。已恢复的失败须从异常中排除，提交历史仍需可查。
        with get_conn() as conn:
            conn.execute(
                "UPDATE job SET status=?,retry_of_job_id=? WHERE id=?", (status, parent, jid)
            )
            if parent:
                conn.execute("UPDATE job SET superseded_by_job_id=? WHERE id=?", (jid, parent))
        return jid

    old = record(recovered, res[0], "failed")
    record(recovered, res[0], "succeeded", old)
    record(pid, episodes[1], "queued")
    last = record(foreign, fs[2], "failed")
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=episodes[1]))
    return dict(
        pid=pid,
        episode=episodes[1],
        signed=signed,
        recovered=recovered,
        foreign=foreign,
        target=fs[2],
        last=last,
        old=old,
        attention=ids[-1],
        archived=archived,
    )


def start(c, data):
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + "/?home=start#overview")
    assert (
        bc.wait_for(c, f"""!!window.q && visible(q('[data-map-project="{data["pid"]}"]'))""", 10)
        is True
    ), c.eval("[document.body.innerText,window.__errs]")


def shots(c, folder, label):
    for w, h, theme in [
        (1440, 900, "day"),
        (1280, 800, "day"),
        (2560, 1440, "night"),
        (820, 1024, "day"),
        (390, 844, "night"),
    ]:
        screen.size(c, w, h, theme)
        c.eval("window.scrollTo(0,0)")
        bc.capture(c, folder, f"{label}-{w}")
        print(
            w,
            c.eval("""({首屏:q('.prep-recent')?.getBoundingClientRect().bottom,
        待办:qa('[data-map-task]').length,卷动:document.documentElement.scrollWidth-innerWidth,
        请求:calls.filter(([p])=>p.endsWith('/production')||p==='/api/project-cards'||p==='/api/jobs').map(([p])=>p),
        错误:window.__errs})"""),
        )
    screen.size(c, 1440, 900, "day")


def inspect(c, token, data, folder):
    pid, foreign, signed = data["pid"], data["foreign"], data["signed"]
    latest, old = data["last"], data["old"]
    js = c.eval

    def test(label, expression):
        if bc.wait_for(c, f"Boolean({expression})", 6) is not True:
            detail = js("""[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,750),
              document.activeElement?.outerHTML.slice(0,140),q('.toast')?.textContent,
              window.oldTotals?.textContent,window.heldSignal?.aborted,window.released]""")
            raise AssertionError(label, detail)
        print("通过", label, flush=True)

    def click(selector):
        s = json.dumps(selector)
        assert bc.wait_for(c, f"visible(q({s}))", 7) is True, selector
        js(f"q({s}).click()")

    def home(ready=True):
        js(screen.NAVIGATE + "('overview',{})")
        if ready:
            test("返回模块地图", "visible(q('[data-map-job]')) && visible(q('.map-delivered'))")

    def context(project, episode=None):
        ctx = bc.api("/api/context", token)
        assert ctx["project_id"] == project and (episode is None or ctx["episode_id"] == episode), (
            ctx
        )

    row = f'[data-map-row="{signed}"]'
    failed = f'[data-map-task=failed][data-map-owner="{foreign}"]'
    current = f'[data-map-task=failed][data-map-owner="{pid}"]'
    test(
        "读取真实项目与最新作业",
        f"""qa('[data-map-row]').length===4 &&
      !!q('[data-map-job="{latest}"]')&& !!q('{row} .map-delivered') &&
      !q('[data-map-row="{data["archived"]}"]')""",
    )
    test(
        "签字交付按集加总",
        f"""q('{row} .map-delivered').innerText.includes('2 / 3 集') &&
        Math.abs(parseFloat(q('{row} .pc-bar i').style.width)-200/3)<.01 &&
        q('[data-map-delivered]').innerText.includes('目标版已签 2 / 16 集')""",
    )
    test(
        "交付与制作阶段独立",
        f"""q('{row} .map-focus small')?.textContent==='0 / 3 集'&&
          q('[data-map-row="{pid}"] .map-focus small')?.textContent==='可用 2 / 12 镜'""",
    )
    test(
        "重试链去重和跨项目异常",
        f"""q('[data-map-critical] b').textContent==='3 组 · 2 个项目'&&
        q('{failed} b')?.textContent==='1'&&q('{current} b')?.textContent==='2'&&q('{current}').dataset.mapAmount==='2'&&
        !q('[data-map-owner="{data["recovered"]}"][data-map-task=failed]') &&
        q('[data-map-task=attention]').closest('[data-map-priority]').dataset.mapPriority==='0'""",
    )
    test(
        "历史原单和重试结果并列，隐藏提示词",
        f"""q('[data-map-job="{old}"]').innerText.includes('已重试')&&
       q('[data-map-job="{old + 1}"]').innerText.includes('已成功')&&
       !q('.studio-map').innerHTML.includes('首页不应展示')&&
       q('[data-map-job]').innerText.includes('第 3 集')""",
    )
    test(
        "首屏单次工作台、卡片和历史，各项目明细与导出不预取",
        """
       ['/api/jobs','/api/project-cards','/api/workbench'].every(url=>calls.filter(([p])=>p===url).length===1)&&
       calls.filter(([p])=>p.endsWith('/production')).length===1&&!calls.some(([p])=>p.endsWith('/dashboard'))""",
    )
    click("[data-map-today]")
    test(
        "只看本日提交",
        f"""qa('[data-map-job]').map(b=>+b.dataset.mapJob).join()==='{latest},{latest - 1},{latest - 2},{old}'""",
    )
    click("[data-map-today]")
    test("还原昨天记录", f"""!!q('[data-map-job="{data["attention"]}"]')""")
    click("[data-map-filter=current]")
    click("[data-map-urgent]")
    test(
        "当前项目与异常交集",
        f"""qa('[data-map-task]:not([hidden])').length===2&&
          !visible(q('{failed}'))&&visible(q('{current}'))&&!visible(q('[data-map-task=documents]'))""",
    )
    click("[data-map-critical]")
    test(
        "首页紧急异常可跨出当前范围",
        f"""visible(q('{failed}'))&&
       q('[data-map-count]').textContent.includes('3 组')&&document.activeElement===q('.map-tasks')""",
    )
    click("[data-map-urgent]")
    test(
        "筛选不写入不重发",
        """visible(q('[data-map-task=documents]'))&&
       calls.filter(([p])=>p==='/api/jobs'||p==='/api/project-cards').length===2&&
       !calls.some(([p,m])=>m!=='GET'&&/jobs|context|projects/.test(p))""",
    )
    context(pid, data["episode"])
    if folder:
        shots(c, folder, "新版")
    for w, h in [
        (320, 693),
        (390, 844),
        (768, 1024),
        (820, 1180),
        (1024, 768),
        (1280, 800),
        (1440, 900),
        (2560, 1440),
    ]:
        for theme in ("day", "night"):
            screen.size(c, w, h, theme)
            test(
                f"{w} {theme} 布局",
                """document.documentElement.scrollWidth<=innerWidth &&
            qa('.map-pulse,.map-lead,.map-portfolio,.map-tasks,.map-history,.map-list,.map-slate,.map-records,.mod-board,.mod').every(
                el=>el.scrollWidth<=el.clientWidth+1) && qa('.mod-title').length>5 &&
            qa('.mod-title').every(el=>el.getBoundingClientRect().height<1.65*parseFloat(getComputedStyle(el).fontSize)) &&
            (innerWidth<1241 || Math.abs(q('.map-project').getBoundingClientRect().top-q('.map-tasks').getBoundingClientRect().top)<1)""",
            )
            if w == 390 and theme == "night" or w == 1440 and theme == "day":
                for anchor, name in [
                    (".map-tasks", "待办"),
                    (".map-portfolio", "进度"),
                    (".map-history", "记录"),
                    (".mod-board", "模块"),
                ]:
                    click(f'.map-jumps [data-map-jump="{anchor}"]')
                    test(
                        f"{w} 直达{name}",
                        f"""document.activeElement===q('{anchor}')&&
                     q('{anchor}').getBoundingClientRect().top>=45&&q('{anchor}').getBoundingClientRect().top<innerHeight-32""",
                    )
                    bc.capture(c, folder, f"{name}-{w}", 100)
    screen.size(c, 1440, 900)
    js("window.scrollTo(0,0)")
    click(".map-pulse [data-go=monitor]")
    test("进入独立平台监控", "location.hash==='#monitor' && !!q('[data-total]')")
    home()
    click(".gen-alerts [data-monitor-target]")
    test("离线告警打开平台监控", "location.hash==='#monitor' && !!q('[data-total]')")
    home()
    click("[data-map-queue]:not([data-map-queue=queued])")
    test(
        "全机运行只看在途",
        "q('#gen-status')?.value==='starting,running,cancel_requested'&&q('#gen-project')?.value===''",
    )
    home()
    click("[data-map-queue=queued]")
    test(
        "全机等待队列清除旧项目",
        "q('#gen-status')?.value==='queued' && q('#gen-project')?.value===''",
    )
    home()
    click(failed)
    test(
        "跨项目失败组只定位未恢复原单",
        f"""q('#gen-status')?.value==='recovery-failed' &&
         q('#gen-project')?.value==='{foreign}'&&!!q('#gen-rows [data-job="{latest}"]')""",
    )
    context(foreign)
    home()
    click(current)
    test(
        "换项目仍对应本项目异常",
        f"""q('#gen-status')?.value==='recovery-failed'&&q('#gen-project')?.value==='{pid}'""",
    )
    home()
    click(f'[data-map-job="{latest}"]')
    test(
        "原单抽屉与项目队列同步",
        f"""q('#gen-drawer-title')?.innerText==='作业 #{latest}'&&
        q('#gen-project')?.value==='{foreign}'&&q('#gen-status')?.value===''""",
    )
    context(foreign, data["target"])
    bc.capture(c, folder, "历史定位")
    click("#gen-drawer-close")
    home()
    click(row + " .map-delivered")
    test(
        "交付进入正确项目工作台", f"""visible(q('[data-project-desk="{signed}"] #panel-deliver'))"""
    )
    context(signed)
    home()
    click(f'[data-map-row="{pid}"] .map-focus')
    test("制作异常进入目标阶段", f"""visible(q('[data-project-desk="{pid}"] #panel-video'))""")
    context(pid)
    home()
    click(".map-portfolio [data-go=projects]")
    test("进入项目中心", "location.hash==='#projects'&&visible(q('[data-pc-summary]'))")
    home()
    # 故障采用真实结果缺项、网络失败及延迟返回，分别验证降级与恢复。
    js(f"window.calls=[];window.omit={foreign}")
    home(False)
    test(
        "卡片缺项不冒充已交付或零异常",
        f"""visible(q('[data-map-missing]')) &&
        q('[data-map-delivered]').textContent.includes('1 项未读')&&
        q('[data-map-critical]').innerText.includes('部分未读')&&q('{row} .map-delivered').innerText.includes('2 / 3 集')&&
        !q('[data-map-row="{foreign}"] .map-delivered') && visible(q('[data-map-job]'))""",
    )
    bc.capture(c, folder, "部分未读")
    click("[data-map-filter=current]")
    js("window.omit=null;window.anchor=q('.map-list')")
    click("[data-map-missing]")
    test(
        "仅补缺项，原位保留筛选",
        f"""q('[data-map-delivered]').textContent.includes('2 / 16')&&
        calls.filter(([p])=>p==='/api/project-cards').map(a=>a[2])[1]==='?ids={foreign}'&&
        q('.map-list')===window.anchor&&q('{failed}')?.hidden&&q('[data-map-count]').innerText.includes('4 组')""",
    )
    click("[data-map-filter=all]")
    js("window.fail='/api/jobs'")
    home(False)
    test(
        "记录离线不误报没有记录",
        "visible(q('[data-map-retry-jobs]'))&&visible(q('.map-focus'))&&q('[data-map-today]').disabled",
    )
    js("window.fail=null")
    click("[data-map-retry-jobs]")
    test("记录原位恢复", "visible(q('[data-map-job]'))&&!q('[data-map-today]').disabled")
    js("window.fail='/api/workbench'")
    home(False)
    test(
        "待办离线仍能定位原单与进度",
        f"""visible(q('.map-unread [data-reload-board]')) &&
        visible(q('{failed}'))&&visible(q('[data-map-stage=video]'))&&visible(q('[data-map-job]'))""",
    )
    js("window.fail=null")
    click(".map-unread [data-reload-board]")
    test("重读待办恢复", "visible(q('[data-map-task=documents]'))&&!q('.map-unread')")
    test("前一轮卡片已完成", "qa('.map-delivered').length===4 && !q('.map-unread')")
    js("window.hold='/api/project-cards'")
    home(False)
    test(
        "卡片慢响应不阻塞首页",
        """!!window.resume && window.oldTotals===q('[data-map-totals]') &&
        window.oldTotals.textContent.includes('正在核对') && !q('.map-delivered')&&
        visible(q('[data-map-job]')) && visible(q('[data-map-stage]'))""",
    )
    click(".map-portfolio [data-go=projects]")
    test("延迟期间离开首页", "!!q('[data-pc-summary] .pc-delivery')")
    test("离页取消该批次请求", "window.heldSignal?.aborted===true")
    js("window.resume();new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))")
    test(
        "旧响应不能覆盖工作区",
        """window.released && !window.oldTotals.isConnected && window.oldTotals.textContent.includes('正在核对')&&
        !!q('[data-pc-summary] .pc-delivery')&&!q('[data-map-row]')""",
    )
    js("""(async()=>{const {store}=await import('/js/store.js');
      window.st=store;window.perms=store.permissions;
      store.permissions=perms.filter(code=>!['job:read','system:config'].includes(code));window.calls=[];})()""")
    home(False)
    test(
        "无作业权限不请求历史或显示异常入口",
        """visible(q('.map-delivered'))&&
       !q('[data-map-job],.map-history,[data-map-critical],[data-map-urgent],[data-map-task=failed],[data-map-task=attention]')&&
       !calls.some(([p])=>p==='/api/jobs') && visible(q('.map-pulse [data-go=monitor]'))""",
    )
    js("st.permissions=perms")
    for i in range(10):
        name = f"待立项 · {i}" if i else "超长项目名<em>不可解析</em>" + "长" * 40
        bc.api("/api/projects", token, "POST", dict(name=name, art_style="2d"))
    js("st.load().then(()=>{window.calls=[]})")
    home()
    test(
        "14 项目严格两批，不逐项拉分集",
        """qa('[data-map-row] .map-delivered').length===14 &&
       calls.filter(([p])=>p==='/api/project-cards').map(a=>new URLSearchParams(a[2]).getAll('ids').length).join()==='12,2'&&
       calls.filter(([p])=>p.endsWith('/production')).length===1&&
       !q('.map-name em')&&q('.map-portfolio').innerText.includes('暂无分集')""",
    )
    screen.size(c, 320, 693, "night")
    test(
        "超长名称小屏无横溢",
        """q('.map-slate').scrollWidth<=q('.map-slate').clientWidth+1&&
           document.documentElement.scrollWidth<=innerWidth&&q('.map-slate').scrollHeight>q('.map-slate').clientHeight""",
    )
    screen.size(c, 1440, 900)
    js("window.oldRow=q('[data-map-row]')")
    click("[data-map-refresh]")
    test(
        "手动刷新恢复数据",
        """!window.oldRow.isConnected&&qa('[data-map-row] .map-delivered').length===14&&
        q('[data-map-critical] b')?.textContent==='3 组 · 2 个项目'""",
    )
    click("[data-map-filter=current]")
    click("[data-map-urgent]")
    click("[data-map-today]")
    js("window.oldRow=q('[data-map-row]')")
    click("[data-map-refresh]")
    test(
        "刷新保留项目、作业异常和今日筛选",
        """!window.oldRow.isConnected&&
        q('[data-map-today]').getAttribute('aria-pressed')==='true'&&qa('[data-map-job]').length===4&&qa('[data-map-row] .map-delivered').length===14&&
        q('[data-map-urgent]').getAttribute('aria-pressed')==='true'&&
        q('[data-map-filter=current]').getAttribute('aria-pressed')==='true'&&
        qa('[data-map-task]:not([hidden])').length===2""",
    )
    click("[data-prep-toggle]")
    test(
        "保留经典模式",
        "visible(q('.mod-board .mod')) && !q('.map-history,.map-portfolio,.map-pulse')",
    )
    click("[data-prep-toggle]")
    test(
        "新版恢复与零脚本错误",
        """!!q('[data-map-job]') && !!q('.map-delivered')&&
      !calls.some(([p,m])=>m!=='GET'&&p.startsWith('/api/jobs'))&& !window.__errs.length""",
    )
    js("st.projects=[];st.currentId=null;st.currentEpisodeId=null;window.calls=[]")
    home(False)
    test(
        "无项目仍可进入项目中心且不取历史",
        """visible(q('.map-empty [data-go=projects]'))&&
        !q('[data-map-critical],.map-portfolio,.map-history')&&
        !calls.some(([p])=>p==='/api/project-cards'||p==='/api/jobs')&&!window.__errs.length""",
    )


MUTATIONS = {
    "delivery": (
        "workspace/map-portfolio.js",
        "done: card.delivered",
        "done: card.episodes",
        "签字交付按集加总",
    ),
    "recovery": (
        "workspace/module-map.js",
        "recoveryActions(card.recovery)",
        "recoveryActions({})",
        "重试链去重和跨项目异常",
    ),
    "today": (
        "workspace/map-activity.js",
        "j.queued_at?.slice(0, 10) === day",
        "true",
        "只看本日提交",
    ),
    "job": (
        "workspace/map-activity.js",
        "job_id: job.id",
        "job_id: job.id - 1",
        "原单抽屉与项目队列同步",
    ),
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    patch = (
        bc.mutated_frontend("js/" + change[0], *change[1:3])
        if change
        else nullcontext(args.baseline)
    )
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="1")
    with (
        patch as frontend,
        bc.isolated_browser(RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        data = seed(token)
        start(c, data)
        if args.baseline:
            shots(c, args.screenshots, "原版")
            print(c.eval("q('.studio-map').innerText.slice(0,550)"))
            return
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
