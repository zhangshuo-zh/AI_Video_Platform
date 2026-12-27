"""项目工作台。临时库、模拟作业与真实 Chromium，无 Worker 或供应商调用。"""

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import library_touch_browser_check as screen
import production_browser_check as bc

RECORDER = (
    bc.FORM_RECORDER
    + """
window.calls=[];
const send = window.fetch;
window.fetch=async(input, init={})=>{
 const path = new URL(input.url||input,location.href).pathname;
 calls.push([path,init.method||'GET']);
 if (window.hold === path) await new Promise(r=>window.resume=r);
 if (window.incomplete && path==='/api/jobs/retry-batch') {
   const body=window.incomplete;
   window.incomplete=null;
   return new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}});
 }
 const response = await send(input,init);
 if(path==='/api/jobs/retry-batch') window.retryReplies=(window.retryReplies||0)+1;
 return response;
};
"""
)


def seed(token, extra=0):
    import services
    from db import get_conn
    from repositories.jobs import jobs
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    admin = bc.mc._admin_id()
    pid = post("/api/projects", name="潮声手记", art_style="2d")
    titles = [
        "旧港归航",
        "灯塔以北",
        "海面上的信",
        "雾中回响",
        "冬潮",
        "沉入深蓝的约定",
        "岸上的人",
        "尾声 · 归途",
    ]
    episodes = [
        post(f"/api/projects/{pid}/episodes", title=t)
        for t in titles + [f"远航纪事 {i}" for i in range(extra)]
    ]
    first, second, third = episodes[:3]

    def shot(eid, title):
        return post(f"/api/episodes/{eid}/shots", summary=title, prompt=title, duration=3)

    for i, eid in enumerate(episodes[:4]):
        services.create_document(pid, eid, "script", titles[i], "暮色中，航标灯次第亮起。", "验收")
    _make_approved_video(pid, first, shot(first, "远帆"), admin, "blue")
    _make_approved_video(pid, second, shot(second, "夜航"), admin, "green")
    ids = []
    modes = [
        ("local", "failed"),
        ("local", "cancelled"),
        *[("local", "queued")] * 5,
        ("cloud", "failed"),
        ("cloud", "needs_attention"),
    ]
    # 还原既有作业状态。重投执行走真实接口，隔离库没有 Worker。
    for i, (mode, status) in enumerate(modes):
        sid = shot(second, f"海岸灯塔 {i + 1}")
        jid = jobs.create(
            dict(
                project_id=pid,
                episode_id=second,
                shot_id=sid,
                capability="video",
                kind="video_cloud" if mode == "cloud" else "video_local",
                execution_mode=mode,
                provider_code="mock",
                model_code="mock-1",
                created_by=admin,
                prompt_snapshot="掠过海岸",
            )
        )["id"]
        with get_conn() as conn:
            conn.execute(
                "UPDATE job SET status=?,error_code=? WHERE id=?",
                (status, "ADAPTER_ERROR" if status == "failed" else None, jid),
            )
        ids.append(jid)
    shot(third, "归途")
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=second))
    return pid, episodes, ids


def start(c, token, data, folder, label):
    pid, episodes, ids = data
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?desk={label}#production")
    screen.wait(
        c, f"window.q && visible(q('[data-project-desk=\"{pid}\"] #panel-all [data-open-tasks]'))"
    )
    print(
        label,
        c.eval("""({渲染分集行:qa('[data-project-episode]').length,
      工作台元素:qa('[data-project-desk] *').length,
      生产请求:calls.filter(([path])=>path.endsWith('/production')).length,
      显示:qa('[data-project-panel]:not([hidden]) [data-project-episode]').length})"""),
        flush=True,
    )
    if folder:
        for w, h, theme in [(1440, 900, "day"), (390, 844, "night")]:
            screen.size(c, w, h, theme)
            bc.capture(c, folder, f"{label}-{w}")
        screen.size(c, 1440, 900)


def inspect(c, token, data, folder, mutation=None):
    from db import get_conn

    pid, episodes, jobs = data
    first, second, third = episodes[:3]
    desk = "visible(q('[data-project-desk] [data-open-tasks]'))"
    count = "qa('[data-project-episode]').length"
    ids = "qa('[data-project-episode]').map(x=>Number(x.dataset.projectEpisode))"
    retries = "calls.filter(([p])=>p.endsWith('/retry-batch')).length"
    drawer = "q('#gen-drawer-title')?.textContent"
    js = c.eval

    def test(label, expression):
        if bc.wait_for(c, f"Boolean({expression})", 2.5 if mutation else 7) is not True:
            detail = js("""[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,680),
              document.activeElement?.outerHTML.slice(0,160),q('.toast')?.textContent]""")
            raise AssertionError(label, detail)
        print("通过", label, flush=True)

    def click(selector):
        screen.wait(c, f"visible(q({json.dumps(selector)}))")
        js(f"q({json.dumps(selector)}).click()")

    def task(eid):
        test(
            f"分集待办 {eid}",
            f"""q('#pb-shot-tasks') && JSON.parse(q('#pb-shot-tasks').dataset.board).episode_id==={eid}
          && !q('.pt-filters [role=status]').textContent.includes('正在')""",
        )
        assert bc.api("/api/context", token)["episode_id"] == eid

    def search(text):
        js(f"""q('#desk-search').value={json.dumps(text)};
             q('#desk-search').dispatchEvent(new Event('input',{{bubbles:true}}))""")

    def navigate(view, **options):
        js(f"{screen.NAVIGATE}({json.dumps(view)},{json.dumps(options)})")

    def sizes(scene):
        for w, h in (
            (320, 693),
            (390, 844),
            (820, 1180),
            (1024, 768),
            (1280, 800),
            (1440, 900),
            (2560, 1440),
        ):
            for theme in ["day", "night"]:
                screen.size(c, w, h, theme)
                test(
                    f"{scene} {theme} {w}",
                    """document.documentElement.scrollWidth<=innerWidth+1 &&
                  qa('#view-root .view,#view-root .btn,#view-root input,#view-root .project-panel,#view-root [data-task-stage],#view-root .pb-batch li')
                  .filter(el=>el.getClientRects().length&&!el.closest('[hidden],details:not([open])')).every(el=>{
                    const r=el.getBoundingClientRect();
                    return r.left>=-1&&r.right<=innerWidth+1&&el.scrollWidth<=el.clientWidth+2;
                  })""",
                )
                if (w, theme) in [
                    (390, "night"),
                    (820, "day"),
                    (1280, "day"),
                    (1440, "day"),
                    (2560, "night"),
                ]:
                    bc.capture(c, folder, f"{scene}-{w}", 150)
        screen.size(c, 1440, 900)

    test(
        "单阶段渲染", f"{count}==={min(len(episodes), 40)} && qa('[data-project-tab]').length===10"
    )
    if len(episodes) > 40:
        click("[data-pick-all]")
        test(
            "全选跨页结果",
            f"q('[data-desk-count]').textContent.includes('已选 {len(episodes)} 集')",
        )
        for w, h in ((1440, 900), (390, 844)):
            screen.size(c, w, h)
            js("qa('[data-open-tasks]')[27].scrollIntoView({block:'center'})")
            test(
                f"长列表选择栏可达 {w}",
                """(()=>{
              const rect=q('[data-desk-start]').getBoundingClientRect();
              return rect.top >= q('.topbar').getBoundingClientRect().bottom - 1 &&
              rect.bottom < qa('[data-open-tasks]')[27].getBoundingClientRect().top &&
              document.elementFromPoint(rect.left+8,rect.top+8)===q('[data-desk-start]')
            })()""",
            )
            bc.capture(c, folder, f"长清单-{w}")
        screen.size(c, 1440, 900)
        click('[data-desk-page="1"]')
        test(
            "翻页保留勾选",
            f"{ids}[0]==={episodes[40]} && qa('[data-pick-episode]:checked').length==={min(40, len(episodes) - 40)}",
        )
        search(f"第{len(episodes)}集")
        test("末页定位", f"{ids}.join()==='{episodes[-1]}' && q('[data-pick-all]').checked")
        click("[data-desk-clear]")
        test("清除含隐藏选择", "!visible(q('[data-desk-start]'))&&!q('[data-pick-all]').checked")
        click("[data-desk-reset]")
        test("分页无额外生产请求", "calls.filter(([p])=>p.endsWith('/production')).length===1")
        return

    test(
        "建议优先核对原单",
        f"q('[data-desk-lead]')?.dataset.deskLead==='attention' && q('.desk-focus').innerText.includes('作业 #{jobs[-1]}')",
    )
    test(
        "当前失败与待核对单列",
        """q('[data-recovery=failed] b')?.innerText==='2' &&
         q('[data-recovery=attention] b')?.innerText==='1' && q('#tab-video span').innerText==='2 / 12 镜'""",
    )
    if not mutation:
        sizes("全项目")
        screen.size(c, 390, 844, "night")
        click("[data-desk-list]")
        test(
            "窄屏直接到分集筛选",
            "document.activeElement.dataset.deskFilter==='all' && q('.desk-list').getBoundingClientRect().top<160",
        )
        bc.capture(c, folder, "分集定位-390")
        screen.size(c, 1440, 900)
        js("window.scrollTo(0,0)")
    click("[data-desk-filter=risk]")
    test(
        "异常按集去重",
        f"{ids}.join()==='{second}' && q('.desk-risk').innerText.includes('待核对 1 项')",
    )
    click("[data-desk-filter=attention]")
    test("需处理包含普通缺项", f"{ids}.join()==='{first},{second},{third}'")
    click("#tab-review")
    click("[data-desk-filter=risk]")
    test(
        "审核核对项独立于签字",
        f"{ids}.join()==='{second}' && q('#tab-review span').innerText==='2 / 2 镜'",
    )
    click("#tab-video")
    js("""q('#desk-search').value='dengta';
          q('#desk-search').dispatchEvent(new InputEvent('input',{isComposing:true}))""")
    test("中文输入法未上屏不筛空", f"{count}===8")
    search("灯塔")
    test(
        "按标题过滤且切换阶段不重查",
        f"""{ids}.join()==='{second}' && calls.filter(([p])=>p.endsWith('/production')).length===1 &&
        !calls.some(([p,m])=>p==='/api/context'&&m==='PUT')""",
    )
    assert bc.api("/api/context", token)["episode_id"] == second
    click("[data-pick-all]")
    search("旧港")
    test(
        "提示筛选外选择",
        "q('[data-desk-count]').innerText.includes('筛选外')&&!q('[data-pick-all]').checked",
    )
    click("[data-pick-all]")
    search("<img>")
    test("空结果可恢复", f"{count}===0 && visible(q('[data-desk-reset]'))&&!q('.desk-list img')")
    click("[data-desk-reset]")
    test(
        "保留明确选集",
        "q('[data-pick-all]').indeterminate && qa('[data-pick-episode]:checked').length===2",
    )
    bc.capture(c, folder, "视频阶段-选集")
    click("[data-desk-start]")
    task(first)
    test(
        "只读逐集不重投",
        f"q('.desk-sequence button').disabled&&!q('#pb-retry-failed')&&{retries}===0",
    )
    click(f'[data-desk-move="{second}"]')
    task(second)
    test(
        "逐集末尾边界",
        """q('.desk-sequence button:last-child')?.disabled &&
      q('[data-desk-back]').getAttribute('href')==='#production/video'""",
    )
    click("[data-desk-back]")
    test(
        "返回来源阶段和原分集",
        f"""{desk} && location.hash==='#production/video' &&
      document.activeElement.dataset.openTasks==='{second}' && qa('[data-pick-episode]:checked').length===2""",
    )
    click(f'[data-open-tasks="{second}"]')
    task(second)
    click("[data-task-stage=review]")
    test("本集进度回看全项目审核", f"{desk} && visible(q('#panel-review')) && {count}===8")
    if not mutation:
        click("[data-desk-to=projects]")
        item = f'#proj-rows tr[data-id="{pid}"] .pc-delivery'
        click(item)
        test("项目中心按项目打开交付", f"{desk}&&visible(q('#panel-deliver'))")
        click("[data-desk-to=overview]")
        test(
            "地图建议与工作台一致",
            f"""visible(q('[data-map-step]')) && q('.map-next').innerText.includes('作业 #{jobs[-1]}')""",
        )
        click("[data-map-stage=video]")
        test("模块地图按阶段返回", f"{desk}&&visible(q('#panel-video'))")
        click("[data-recovery=failed]")
        test(
            "生成中心只列项目当前失败",
            f"""q('#gen-project')?.value==='{pid}' && q('#gen-status')?.value==='recovery-failed' &&
            qa('#gen-rows [data-job]').map(e=>Number(e.dataset.job)).sort((a,b)=>a-b).join()==='{jobs[0]},{jobs[-2]}'""",
        )
        click(".pt-trail button")
        test("生成列表返回视频阶段", f"{desk}&&visible(q('#panel-video'))")
        click("[data-desk-to=generate]")
        test(
            "普通队列清除异常筛选并限本项目",
            f"""q('#gen-project')?.value==='{pid}' &&
            q('#gen-status')?.value==='' && q('#gen-rows [data-job="{jobs[2]}"]')""",
        )
        click(".pt-trail button")
        test("普通队列返回当前阶段", f"{desk}&&visible(q('#panel-video'))")
        click("[data-desk-lead]")
        test(
            "建议直达结果不明原单",
            f"{drawer}==='作业 #{jobs[-1]}' && visible(q('[data-reconcile=\"{jobs[-1]}\"]'))",
        )
        click(".pt-trail button")
        task(second)
        click("[data-desk-back]")
        screen.wait(c, desk)
        click("#tab-all")
        click(f'[data-project-pipeline="{third}"]')
        test(
            "空产线也切到目标分集",
            "location.hash.startsWith('#pipeline') && q('#view-root').innerText.includes('没有本集')",
        )
        assert bc.api("/api/context", token)["episode_id"] == third
        navigate("production", param=None)
        screen.wait(c, desk)
    click(f'[data-open-tasks="{second}"]')
    task(second)
    test("本机重投口径", "q('#pb-retry-failed')?.innerText.includes('（2）')")
    if not mutation:
        sizes("本集待办")
    click("[data-plan-filter=risk]")
    test(
        "分集异常排除等待",
        """q('[data-plan-filter=risk]').innerText.trim()==='异常与核对 4'&&
        q('[data-lead=attention]')&&!q('[data-task-group=running]')""",
    )
    click("#pb-retry-failed")
    test(
        "对话框说明范围",
        """q('[data-d-body]').innerText.includes('第 2 集')&&
          q('[data-d-body]').innerText.includes('50 镜') && q('[data-d-body]').innerText.includes('云端')""",
    )
    click("[data-d-cancel]")
    test("取消零请求", f"{retries}===0 && !q('#pb-retry-failed').disabled")
    if not mutation:
        # 计数看起来完整，实际缺少重投后的作业 ID，不能当成成功回执。
        partial = dict(
            project_id=pid,
            episode_id=second,
            capability="video",
            counts=dict(retried=1, skipped=0, shots=1),
            retried=[dict(shot_id=3, job_id=jobs[0])],
            skipped=[],
        )
        js(f"window.incomplete={json.dumps(partial)}")
        click("#pb-retry-failed")
        click("[data-d-ok]")
        test(
            "回执缺失先核对",
            f"""visible(q('[data-batch-check]')) && visible(q('[data-batch-queue]')) &&
            !q('#pb-retry-failed,#pb-retry-out') && {retries}===1""",
        )
        click("[data-batch-queue]")
        test(
            "回执缺失可核对项目队列",
            f"q('#gen-project')?.value==='{pid}'&&q('#gen-status')?.value===''",
        )
        click(".pt-trail button")
        task(second)
        click("[data-batch-check]")
        test("手动核对后可继续且没有自动补发", f"visible(q('#pb-retry-failed')) && {retries}===1")
        js("window.calls=[]")
    js("window.hold='/api/jobs/retry-batch';window.oldBtn=q('#pb-retry-failed')")
    click("#pb-retry-failed")
    click("[data-d-ok]")
    test("提交期间禁用", "!!window.resume && q('#pb-retry-failed').disabled")
    js("q('#pb-retry-failed').click();window.dispatchEvent(new CustomEvent('app:refresh'))")
    test(
        "重绘仍锁定",
        f"{retries}===1 && !window.oldBtn.isConnected && q('#pb-retry-failed')?.textContent.trim()==='正在重投…' && q('#pb-retry-failed').disabled",
    )
    js("window.hold=null;window.resume()")
    test(
        "全部跳过原因",
        """qa('#pb-retry-out li').length===10 && q('#pb-retry-out').innerText.includes('跳过 8 条')
        &&q('#pb-retry-out').innerText.includes('云端重试') && q('#pb-retry-out').innerText.includes('待核对的作业')""",
    )
    test(
        "同因合并保留每条",
        """qa('#pb-retry-out .pb-skipped p').length===4 &&
        qa('#pb-retry-out .pb-skipped li').length===8""",
    )
    click("[data-batch-close]")
    test(
        "收起回执保留数量",
        """!visible(q('#pb-batch-items')) && q('#pb-retry-out').innerText.includes('跳过 8 条')""",
    )
    click("[data-batch-close]")
    test("重新展开回执", "visible(q('#pb-batch-items'))")
    with get_conn() as conn:
        fresh = [
            tuple(row)
            for row in conn.execute(
                "SELECT retry_of_job_id,id FROM job WHERE retry_of_job_id IS NOT NULL ORDER BY id"
            )
        ]
    assert [a for a, b in fresh] == jobs[:2], fresh
    test(
        "每条新作业可定位",
        f"""qa('[data-batch-job]').length===12 && !!q('[data-batch-job="{fresh[0][1]}"]')
       && {retries}===1 && !q('#pb-retry-failed')""",
    )
    if not mutation:
        js("window.scrollTo(0,0)")
        sizes("重投回执")
    click(f'[data-batch-job="{fresh[0][1]}"]')
    test("新作业详情", f"{drawer}==='作业 #{fresh[0][1]}'")
    click(".pt-trail button")
    task(second)
    test("回执可回看", "visible(q('#pb-retry-out'))")
    click(f'[data-batch-job="{jobs[-1]}"]')
    test("待核对原单未重投", f"{drawer}==='作业 #{jobs[-1]}' && {retries}===1")
    navigate("production", param="tasks", episode=first)
    task(first)
    test("换集清空回执", "!q('#pb-retry-out, .pb-batch, #pb-retry-failed')")
    if not mutation:
        # 第三集加 51 条本机失败记录，既要验上限，还要验最后一条可继续。
        from repositories.jobs import jobs as repo

        uid = bc.mc._admin_id()
        originals = []
        for i in range(51):
            sid = bc.api(
                f"/api/episodes/{third}/shots",
                token,
                "POST",
                dict(summary=f"港口灯光 {i}", prompt="夜色", duration=2),
            )["id"]
            jid = repo.create(
                dict(
                    project_id=pid,
                    episode_id=third,
                    shot_id=sid,
                    capability="video",
                    kind="video_local",
                    execution_mode="local",
                    provider_code="mock",
                    model_code="mock-1",
                    created_by=uid,
                )
            )["id"]
            originals.append(jid)
        with get_conn() as conn:
            conn.executemany(
                "UPDATE job SET status='failed' WHERE id=?", [(jid,) for jid in originals]
            )
        navigate("production", param="tasks", episode=third)
        task(third)
        test("超过一批的可重投镜头", "q('#pb-retry-failed')?.dataset.count==='51'")
        click("#pb-retry-failed")
        click("[data-d-ok]")
        test(
            "上限 50 及剩余可继续",
            """q('#pb-retry-out')?.innerText.includes('重投 50 条、跳过 1 条') &&
             q('#pb-retry-out').innerText.includes('50 条的上限') && q('#pb-retry-failed')?.dataset.count==='1' &&
             qa('#pb-retry-out li').length===51""",
        )
        test(
            "最后一镜仍能回查", f"""visible(q('.pb-skipped [data-batch-job="{originals[-1]}"]'))"""
        )
        bc.capture(c, folder, "单批上限")
        js("window.hold='/api/jobs/retry-batch';window.resume=null;window.retryReplies=0")
        click("#pb-retry-failed")
        click("[data-d-ok]")
        screen.wait(c, "!!window.resume")
        navigate("production", param="tasks", episode=first)
        task(first)
        js("window.hold=null;window.resume()")
        # 等服务端确实写入后才检查旧响应和新的队列，避免把还没返回当成隔离成功。
        assert (
            bc.wait_for(
                c,
                f"""(async()=>{{
            const r=await fetch('/api/jobs?project_id={pid}&limit=200');
            return (await r.json()).some(x=>x.retry_of_job_id==={originals[-1]})
        }})()""",
            )
            is True
        )
        test(
            "迟到回执不覆盖其他集",
            f"""window.retryReplies===1 && q('#pb-shot-tasks') && JSON.parse(q('#pb-shot-tasks').dataset.board).episode_id==={first}
           && !q('#pb-retry-out, .pb-batch, #pb-retry-failed')""",
        )
        with get_conn() as conn:
            actual = conn.execute(
                "SELECT retry_of_job_id FROM job WHERE episode_id=? AND retry_of_job_id IS NOT NULL ORDER BY id",
                (third,),
            )
            assert [row[0] for row in actual] == originals
        print("通过 两批分别 50 与 1 条，无重复或遗漏")
    test("无脚本异常", "!window.__errs?.length")


MUTATIONS = {
    "risk": (
        "workspace/production-episodes.js",
        "item.flags.some(f => risk(f.row))",
        "item.flags.length > 0",
        "异常按集去重",
    ),
    "stage": ("workspace/production-episodes.js", "tab ? '/' + tab.key : ''", "''", "逐集末尾边界"),
    "hold": (
        "production-batch.js",
        "const busy = pending.has(key(board.episode_id));",
        "const busy = false;",
        "重绘仍锁定",
    ),
    "six": (
        "production-batch.js",
        "skippedRows(skipped)",
        "skippedRows(skipped.slice(0, 6))",
        "全部跳过原因",
    ),
    "job": (
        "production-batch.js",
        "jobLink(r.new_job_id, '新作业')",
        "jobLink(r.job_id, '新作业')",
        "每条新作业可定位",
    ),
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--extra", type=int, default=0)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.extra and args.extra < 33:
        parser.error("长清单测试需跨页，请至少增加 33 集")
    if args.mutation and (args.baseline or args.extra):
        parser.error("变异需在标准 8 集样例及临时前端副本中执行")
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
        data = seed(token, args.extra)
        start(c, token, data, args.screenshots, "原版" if args.baseline else "新版")
        if not args.baseline:
            try:
                inspect(c, token, data, args.screenshots, args.mutation)
            except AssertionError as exc:
                if not change or exc.args[0] != change[-1]:
                    raise
                print("精确拦截", change[-1])
            else:
                if change:
                    raise AssertionError("漏拦 " + change[-1])
        if args.baseline:
            c.eval(f"""q('[data-open-tasks="{data[1][1]}"]').click()""")
            screen.wait(c, "visible(q('#pb-retry-failed'))&&visible(q('[data-plan-start]'))")
            bc.capture(c, args.screenshots, "原版-分集")
            c.eval("q('#pb-retry-failed').click()")
            screen.wait(c, "visible(q('[data-d-ok]'))")
            c.eval("q('[data-d-ok]').click()")
            screen.wait(c, "visible(q('#pb-retry-out'))")
            print(c.eval("q('#pb-retry-out').innerText"))
            bc.capture(c, args.screenshots, "原版-回执")


if __name__ == "__main__":
    main()
