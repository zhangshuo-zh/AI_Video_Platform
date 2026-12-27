"""隔离库真实触发分镜检查失败，修复同一镜，重试到人工签字为止。不启动 Worker。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + """
const oldTimer=window.setInterval;
window.setInterval=(fn,ms,...args)=>{
 if(ms===12000) window.pollLine=fn;
 return oldTimer.call(window,fn,ms,...args);
};
const fetchLine=window.fetch;
window.windowErrors=[];
window.fetch=async(input,opts={})=>{
 const path=new URL(input.url||input,location.href).pathname;
 const write=opts.method==='POST';
 if(write && path.endsWith('/retry')) window.retryBody=JSON.parse(opts.body||'{}');
 if(window.preFail && path.endsWith('/precheck')) throw new Error('预检断线');
 if(window.tplFail && path.endsWith('/pipeline/templates')) throw new Error('模板中断');
 if(window.forbidEpisode && path.endsWith('/episodes')) {window.windowErrors.push(path);throw new Error('不应读取');}
 if(window.rejectList && !write && path.endsWith('/pipeline/runs')) throw new Error('连接中断');
 if(window.hold===path) await new Promise(resolve=>{window.release=resolve});
 const r=await fetchLine(input,opts);
 if(window.wrong===path && !write) {
    const data=await r.json();
    return Response.json({...data,id:data.id+200});
 }
 return r;
};
window.fire=(el,key)=>{el.value=key;el.dispatchEvent(new Event('input',{bubbles:true}))};
window.row=()=>q('[data-current-detail] .pl-node');
window.chosen=()=>q('[data-open-run][aria-pressed=true]')?.dataset.openRun;
window.resetTop=()=>{q('#view-root').scrollTop=0;scrollTo(0,0)};
"""
)
SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "night"),
    (1024, 768, "day"),
    (820, 1180, "night"),
    (390, 844, "day"),
    (320, 568, "night"),
    (844, 390, "day"),
]


def seed(token):
    import services
    from db import get_conn
    from repositories.pipeline import pipeline_repo

    def post(path, **body):
        return bc.api("/api/" + path, token, "POST", body)

    pid = post("projects", name="潮汐异动", art_style="2d")["id"]
    tpl = next(
        t
        for t in bc.api("/api/pipeline/templates", token)
        if t["name"] == "标准漫剧单集生产"
    )
    rows = []
    path = f"projects/{pid}"
    for i, title in enumerate(["海岸的铜铃", "暮色中的灯塔", "雾中归船", "星落长堤"]):
        eid = post(path + "/episodes", title=title)["id"]
        if i != 3:
            services.create_document(
                pid, eid, "script", title, "潮水退去，铜铃响起。", "验收"
            )
        shots = [
            post(f"episodes/{eid}/shots", summary=t, prompt=t, duration=4)["id"]
            for t in lib.desk.NAMES
        ]
        if i == 0:
            with get_conn() as conn:
                conn.execute("UPDATE shot SET prompt='' WHERE id=?", (shots[3],))
        template_id = tpl["id"]
        if i == 3:
            template_id = pipeline_repo.ensure_template(
                name="正文确认",
                version=1,
                description="核对冻结文稿",
                definition={
                    "nodes": [{"key": "gate", "type": "human_gate", "depends_on": []}]
                },
                builtin=False,
            )["id"]
        run = post(path + "/pipeline/runs", episode_id=eid, template_id=template_id)
        if i == 0:
            assert run["finished_at"] and run["status"] == "failed"
            broken = next(
                n for n in run["nodes"] if n["error_code"] == "shots_incomplete"
            )
            with get_conn() as conn:
                conn.execute(
                    "UPDATE shot SET prompt='逆光回眸' WHERE id=?", (shots[3],)
                )
        if i == 1:
            post(f"pipeline/runs/{run['id']}/pause")
        if i == 2:
            post(f"pipeline/runs/{run['id']}/cancel", reason="改用新版本")
        assert not any(n["job_id"] for n in run["nodes"])
        rows.append((run["id"], eid))
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": rows[0][1]})
    return pid, rows, broken["id"]


def exercise(c, token, data, case, folder, old, classic=False):
    _pid, rows, bid = data
    (failed, ep), (paused, _), (cancelled, _), (absent, _) = rows
    js = c.eval

    def check(label, expr):
        if (
            bc.wait_for(c, "Boolean(" + expr + ")", timeout=6 if case == "ok" else 2)
            is not True
        ):
            raise AssertionError(
                (
                    label,
                    js(
                        "[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,880)]"
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(selector):
        expr = f"q({json.dumps(selector)}).click()"
        result = c.cmd("Runtime.evaluate", expression=expr, userGesture=True)
        assert "exceptionDetails" not in result, selector

    def select(num):
        click(f'[data-open-run="{num}"]')
        check(
            "选中运行 " + str(num),
            f"q('#pl-detail h2')?.textContent.includes('运行 #{num}')",
        )

    def cap(name):
        bc.capture(
            c,
            folder,
            ("改前-" if old else "改后-") + ("原版-" if classic else "") + name,
            180,
        )

    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?line={case}#pipeline")
    lib.wait(
        c, f"location.search==='?line={case}' && !!window.q && !!q('[data-open-run]')"
    )
    if classic:
        check(
            "原版先显示运行记录", "!!q('table[data-records=runs]') && !q('.flow-desk')"
        )
        js("window.preFail=true")
        click("[data-new-run]")
        check(
            "旧版也要预检有效才能提交",
            "visible(q('[data-precheck-again]')) && q('[data-pl-ok]').disabled",
        )
        js("window.preFail=false")
        click("[data-precheck-again]")
        check(
            "重试预检保留目标分集",
            f"visible(q('[data-pl-ok]')) && q('#pl-ep').value==='{ep}'",
        )
        click("[data-pl-cancel]")
        select(failed)
        check("原版可定位检查节点", f"q('#pl-detail [data-retry-node=\"{bid}\"]')")
        cap("运行")
        click("[data-pl-layout]")
    check("流程工作区加载", "!!q('[data-current-detail] .pl-node')")
    select(failed)
    check(
        "失败定位到分镜检查",
        f"row()?.dataset.plKey==='check_shots' && !!row().querySelector('[data-retry-node=\"{bid}\"]')"
        if not old
        else "!!q('[data-current-detail] [data-retry-node]')",
    )
    if old or case == "ok":
        for w, h, mode in SIZES:
            lib.size(c, w, h, mode)
            js("resetTop()")
            if not old:
                check(
                    f"{w} 屏内布局",
                    """q('#view-root').scrollWidth<=q('#view-root').clientWidth+1 &&
                  document.documentElement.scrollWidth<=innerWidth+1 && ['#pl-detail','.pl-checkpoint','.flow-runs','.flow-stages','.dep-lens','.pl-node'].every(s=>
                  q(s) && q(s).getBoundingClientRect().right<=innerWidth+1 && q(s).scrollWidth<=q(s).clientWidth+2)""",
                )
                check(
                    f"{w} 选中项可见",
                    """(()=>{let list=q('.flow-list')?.getBoundingClientRect(),sel=q('[data-open-run][aria-pressed=true]')?.getBoundingClientRect();
                 if(!list || !sel) return false;
                 return sel.right<=list.right+1&&sel.left>=list.left-1})()""",
                )
            cap(f"运行-{w}")
        lib.size(c, 1440, 900, "day")
    if old:
        return
    current = bc.api(f"/api/pipeline/runs/{failed}", token)
    check(
        "首屏可读到原始失败原因", "q('.pl-why')?.innerText.includes('镜 04 没有提示词')"
    )
    check(
        "进度按展开节点计",
        f"q('[role=progressbar][aria-label=节点进度]').ariaValueNow==='{current['progress']['percent']:g}'",
    )
    check(
        "无效重试不展示",
        "!q('[data-pause]') && !!row().querySelector('[data-fix-shot]')",
    )
    js(f"""fire(q('[data-run-query]'),'#{failed}')""")
    check(
        "按编号精确检索",
        f"qa('[data-open-run]:not([hidden])').length===1 && chosen()==='{failed}' && visible(q('[data-open-run=\"{failed}\"]'))",
    )
    js("fire(q('[data-run-query]'),'')")
    click("[data-run-filter=paused]")
    check(
        "暂停和已收尾分开",
        f"qa('[data-open-run]:not([hidden])').length===1 && visible(q('[data-open-run=\"{paused}\"]')) && visible(q('[data-reset-filter]'))",
    )
    click("[data-reset-filter]")
    click('[data-graph-key="check_assets"]')
    check(
        "下游未就绪不允许重试",
        "row()?.dataset.plKey==='check_assets' && !row().querySelector('[data-retry-node]')",
    )
    click(".pl-next [data-pl-jump]")
    check(
        "一键跳回失败节点",
        "row()?.dataset.plKey==='check_shots' && document.activeElement===row()",
    )
    click("[data-live-fold=allNodes] summary")
    click("[data-node-filter=issue]")
    check(
        "待处理只含真正异常",
        "qa('[data-all-nodes]>li').length===1 && q('[data-all-nodes]>li').dataset.plKey==='check_shots'",
    )
    click("[data-node-filter=all]")
    js("fire(q('[data-node-query]'),'4')")
    fourth = [n["node_key"] for n in current["nodes"] if n["shot_seq"] == 4]
    assert len(fourth) == 5
    check(
        "查找第四镜不串到其他镜",
        f"JSON.stringify(qa('[data-all-nodes]>li').map(n=>n.dataset.plKey))===JSON.stringify({json.dumps(fourth)})",
    )
    click("[data-live-fold=timeline] summary")
    click("[data-event-issues]")
    check(
        "记录仅显示异常与重试",
        "!visible(q('[data-event-kind=normal]')) && visible(q('[data-event-kind=issue]'))",
    )
    click("[data-event-kind=issue] [data-pl-jump]")
    check(
        "事件回到确切节点",
        "document.activeElement===row() && row().dataset.plKey==='check_shots'",
    )
    click("[data-live-fold=allNodes] summary")
    click("[data-live-fold=timeline] summary")
    select(absent)
    check(
        "冻结缺稿不提供无效重试",
        "row()?.querySelector('[data-fix-document]') && !row().querySelector('[data-retry-node]') && row().innerText.includes('重新编排')",
    )
    cap("补稿")
    select(cancelled)
    check(
        "取消不可恢复",
        "!!q('.pl-checkpoint[data-condition=cancelled]') && !q('[data-pause]') && !q('[data-retry-node]')",
    )
    select(paused)
    check(
        "暂停同步不会误导为推进",
        "q('[data-advance]')?.innerText==='同步结果' && q('[data-pause]')?.innerText==='恢复'",
    )
    if case != "ok":
        return
    js("resetTop()")
    cap("暂停")
    js("window.rejectList=true;window.pollLine()")
    check(
        "断网保留上次的详情并提示",
        "visible(q('.pl-sync-error')) && visible(q('[data-pause]'))",
    )
    js("window.rejectList=false;window.pollLine()")
    check("联网自动消除过期标记", "q('.pl-sync-error')?.hidden")
    js(f"window.wrong='/api/pipeline/runs/{paused}';window.pollLine()")
    check(
        "错号回包不能覆盖当前详情",
        f"visible(q('.pl-sync-error')) && chosen()==='{paused}' && !!q('.pl-checkpoint[data-condition=paused]')",
    )
    js("window.wrong='';window.pollLine()")
    check("重新同步当前记录", "q('.pl-sync-error')?.hidden")
    js(f"window.hold='/api/pipeline/runs/{paused}';window.lastPanel=q('#pl-detail');void 0")
    click(f'[data-open-run="{paused}"]')
    check("延迟读取已挂起", "!!window.release")
    check("重选运行同步期间保留详情", "window.lastPanel?.isConnected && visible(q('[data-pause]'))")
    select(failed)
    js("window.hold='';window.release();new Promise(r=>setTimeout(r,120))")
    check(
        "晚到回包不改当前选中项",
        f"chosen()==='{failed}' && row()?.dataset.plKey==='check_shots'",
    )
    click("[data-current-detail] [data-retry-node]")
    check(
        "重试前确认影响范围",
        """visible(q('[data-d-ok]')) && ['冻结','派发','费用'].every(t=>
        q('[data-d-ok]').closest('.modal').innerText.includes(t))""",
    )
    js("q('[data-d-ok]').click();q('[data-d-ok]')?.click()")
    check(
        "复查后停在人工审核",
        "q('.pl-checkpoint[data-condition=waiting_review]') && !!q('[data-current-detail] [data-go-review]')",
    )
    result = bc.api(f"/api/pipeline/runs/{failed}", token)
    assert [n["id"] for n in result["nodes"] if n["retry_count"]] == [bid]
    assert sum(n["retry_count"] for n in result["nodes"]) == 1
    assert not any(n["job_id"] for n in result["nodes"])
    check("仅一次提交", "calls.filter(p=>p.endsWith('/retry')).length===1")
    check("绑定用户确认的重试轮次", "window.retryBody?.expected_retry_count===0")
    check("明确整稿签字范围", "q('.pl-checkpoint').innerText.includes('整份文稿')")
    cap("续跑")
    click("[data-pause]")
    check("真实暂停", "q('[data-pause]')?.innerText==='恢复'")
    click("[data-advance]")
    check(
        "同步回执仍为暂停",
        "q('.bar.ok')?.innerText.includes('同步结果') && q('[data-pause]')?.innerText==='恢复'",
    )
    click("[data-pause]")
    check(
        "恢复后依然等待签字",
        "q('[data-pause]')?.innerText==='暂停' && q('.pl-checkpoint[data-condition=waiting_review]')",
    )
    assert bc.api(f"/api/pipeline/runs/{failed}", token)["status"] == "waiting_review"
    js("window.tplFail=true")
    js(f"{lib.NAVIGATE}('pipeline',{{sub:0}})")
    check(
        "模板读取异常仍可处理已开运行",
        "q('.empty.err [data-retry]') && !q('[data-new-run]') && row() && visible(q('[data-pause]'))",
    )
    js("window.tplFail=false;window.forbidEpisode=true")
    js("""(async()=>{const {store}=await import('/js/store.js');store.permissions=['job:read'];
      const {renderView}=await import('/js/router.js');await renderView('pipeline',{sub:0});})()""")
    check(
        "只读可查看，不可派发取消或重试",
        "row() && !q('[data-new-run],[data-advance],[data-pause],[data-cancel],[data-retry-node]')",
    )
    check(
        "无脚本错误与生成调用",
        "!__errs.length && !windowErrors.length && !calls.some(p=>p.endsWith('/jobs'))",
    )


MUTATIONS = [
    ("pipeline-desk.js", "b.dataset.openRun === q.slice(1)", "true", "按编号精确检索"),
    ("pipeline-desk.js", "r.paused && !isClosed(r)", "isClosed(r)", "暂停和已收尾分开"),
    (
        "pipeline-progress.js",
        "target.error_message?.trim()",
        "target.error_code?.trim()",
        "首屏可读到原始失败原因",
    ),
    (
        "pipeline-progress.js",
        "Number(p.percent)",
        "Number(p.total)",
        "进度按展开节点计",
    ),
    (
        "pipeline-progress.js",
        "group === 'issue' && !isIssue(n)",
        "group === 'issue' && isIssue(n)",
        "待处理只含真正异常",
    ),
    (
        "pipeline-progress.js",
        "n.shot_seq === Number(term)",
        "n.shot_seq !== Number(term)",
        "查找第四镜不串到其他镜",
    ),
    (
        "pipeline-progress.js",
        "failures.includes(e.event_type) ? 'issue'",
        "false ? 'issue'",
        "记录仅显示异常与重试",
    ),
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--shots", type=Path)
    p.add_argument("--classic", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--mutations", action="store_true")
    group.add_argument("--before", type=Path)
    args = p.parse_args()
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if args.classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
    )
    with tempfile.TemporaryDirectory() as temp:
        front = (
            shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "web")
            if args.mutations
            else args.before
        )
        with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            data = seed(token)
            if args.mutations:
                for no, (name, source, wrong, title) in enumerate(MUTATIONS):
                    target = front / "js/workspace" / name
                    original = target.read_text()
                    assert original.count(source) == 1, source
                    try:
                        target.write_text(original.replace(source, wrong))
                        exercise(c, token, data, no, None, False)
                    except AssertionError as e:
                        if e.args[0][0] != title:
                            raise
                        print("精确拦截", title, flush=True)
                    else:
                        raise AssertionError("漏拦 " + title)
                    finally:
                        target.write_text(original)
            exercise(c, token, data, "ok", args.shots, bool(args.before), args.classic)


if __name__ == "__main__":
    main()
