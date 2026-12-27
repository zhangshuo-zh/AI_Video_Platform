"""智能体工作区隔离回归。历史作业是固定样本，不启动 Worker、规划引擎或推理服务。"""

import argparse
import json
import shutil
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import production_browser_check as bc

SIZES = [
    (1440, 900),
    (1280, 800),
    (2560, 1440),
    (1024, 768),
    (820, 1180),
    (390, 844),
    (320, 568),
    (844, 390),
]
SCRIPT = """
window.q=s=>document.querySelector(s);
window.qa=s=>[...document.querySelectorAll(s)];
window.onScreen=s=>!!q(s)?.getClientRects().length;
window.hit=s=>{let e=q(s);if(!onScreen(s)||e.disabled)throw Error(s);e.click()};
window.set=(s,v)=>{const el=q(s);el.value=v;for(const n of ['input','change'])el.dispatchEvent(new Event(n,{bubbles:true}))};
window.reads=[];window.writes=[];window.blocked=[];window.fail='';window.slow='';
const original=window.fetch;
window.fetch=async function(u,opt={}){
 const url=new URL(u.url||u,location), p=url.pathname, method=opt.method||'GET';
 if(url.origin!==location.origin){blocked.push('external');throw Error('非本机请求')}
 if(p.startsWith('/api/')&&method!=='GET'){
   if(p==='/api/context'&&method==='PUT')return original.apply(this,arguments);
   if(!(method==='POST' && new RegExp('^/api/agent/runs/[0-9]+/(pause|resume|cancel)$').test(p))){
     blocked.push(p);throw Error('unexpected '+p);
   }
   writes.push([method,p]);
 }else reads.push(p+url.search);
 if(fail&&p===fail)return Response.json({detail:'模拟中断'},{status:503});
 const res=await original.apply(this,arguments);
 if(slow===p)await new Promise(resolve=>{window.release=resolve});
 return res;
};
"""


def seed(token):
    import config
    import agent_tools
    from db import get_conn
    from repositories.agents import agent_runs as repo
    from repositories.jobs import jobs
    from repositories.providers import providers

    assert config.DB_PATH.resolve().is_relative_to(bc.mc.TMP.resolve())
    uid = bc.mc._admin_id()

    def post(url, **data):
        return bc.api(url, token, "POST", data)["id"]

    pid = post("/api/projects", name="潮汐异动", description="", tags=[])
    eid = post(f"/api/projects/{pid}/episodes", title="灯塔来信")
    another = post("/api/projects", name="雪线之外", description="", tags=[])
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    slot = providers.slot("text", "cloud")
    providers.replace_many(
        [
            dict(
                id=slot["id"],
                provider="deepseek",
                model="deepseek-flash",
                enabled=1,
                is_default=1,
                key_env="",
                notes="仅用于路线预览",
            )
        ]
    )
    jid = jobs.create(
        dict(
            project_id=pid,
            episode_id=eid,
            capability="text",
            kind="text",
            execution_mode="local",
            provider_code="mock",
            model_code="mock-1",
            created_by=uid,
        )
    )["id"]
    with get_conn() as db:
        db.execute("UPDATE job SET status='running',progress=.46 WHERE id=?", (jid,))
    d = dict(pid=pid, eid=eid, jid=jid, other=another)

    def make(name, goal, plan, project=pid, paused=False, finish=False):
        run = repo.create(
            dict(
                project_id=project,
                episode_id=eid if project == pid else None,
                goal=goal,
                scene_key="",
                model_snapshot=dict(backend="local", provider="ollama", model="qwen3:14b"),
                approval_valid_seconds=1800,
                created_by=uid,
            )
        )
        rid = d[name] = run["id"]
        repo.set_plan_status(rid, "ready")
        repo.add_event("run_created", run_id=rid, payload=dict(goal=goal))
        for n, (tool, status) in enumerate(plan, 1):
            args = (
                {"episode_id": eid}
                if tool.startswith("episode_")
                else {"prompt": "为灯塔守望者补写人物履历"}
            )
            if tool == "asset_register":
                args = dict(
                    kind="character", name="沈遥", summary="海岸灯塔的守望人，熟悉潮汐与海风。"
                )
            if tool == "consistency_scan":
                args = {}
            deadline = (
                (datetime.now() + timedelta(minutes=25)).strftime("%Y-%m-%d %H:%M:%S")
                if status == "awaiting_approval"
                else None
            )
            sid = repo.add_step(
                rid,
                n,
                tool_code=tool,
                args=args,
                args_hash=agent_tools.args_hash(tool, args),
                risk=agent_tools.risk_of(tool),
                status=status,
                approval_expires_at=deadline,
            )["id"]
            payload = dict(seq=n, tool_code=tool, risk=agent_tools.risk_of(tool))
            if status == "failed":
                repo.update_step(
                    sid,
                    dict(
                        error_code="missing_reference",
                        error_message="找不到灯塔的主参考图，请补齐后重新规划。",
                    ),
                )
                payload["code"] = "missing_reference"
            if status == "running":
                repo.update_step(sid, dict(job_id=jid))
            if status == "succeeded":
                repo.update_step(sid, dict(result_json={"镜头总数": 12, "缺少参考图": 2}))
            if status == "awaiting_approval":
                d[name + "Step"] = sid
            event = {
                "succeeded": "step_succeeded",
                "failed": "step_failed",
                "awaiting_approval": "approval_requested",
                "running": "step_started",
            }.get(status, "step_ready")
            repo.add_event(event, run_id=rid, step_id=sid, payload=payload)
        if paused:
            repo.set_will(rid, paused=True)
        if finish:
            repo.finish(rid)

    pre = ("episode_preflight", "succeeded")
    audit = ("episode_shot_audit", "succeeded")
    sign = ("asset_register", "awaiting_approval")
    make("foreign", "核对雪原营地的常驻角色", [sign], project=another)
    make("old", "复查雾海回声的历史对白", [pre], finish=True)
    for i in range(48):
        make("history", f"分镜巡检归档 · 第 {i + 1:02d} 批", [audit], finish=True)
    make(
        "done",
        "整理整集分镜和配音缺口",
        [pre, audit, ("episode_audio_audit", "succeeded")],
        finish=True,
    )
    make(
        "paused",
        "复查长镜头中的场景与道具连续性",
        [pre, ("episode_shot_audit", "pending")],
        paused=True,
    )
    make("failed", "修订暴雨夜灯塔的资产记录", [pre, ("asset_register", "failed")], finish=True)
    make("active", "生成沈遥的人物小传与视觉设定", [pre, ("text_job_submit", "running")])
    make("waiting", "盘点开场镜头，为守望人沈遥建立资产档案", [pre, audit, sign])
    return d


def visit(c, key, route="agents/0", ready="[data-open-run]"):
    c.cmd("Page.navigate", url=bc.BASE + f"/?agentcheck={key}#{route}")
    assert bc.wait_for(
        c, f"location.search==='?agentcheck={key}' && window.q && !!q('{ready}')", timeout=14
    ), c.eval("[location.hash,document.body.innerText.slice(-380),__errs]")


def series(c, d, out, old):
    js = c.eval
    for topic, route, ready in [
        ("工作台", "agents/0", "[data-open-run]"),
        ("详情", "agents/0/a" + str(d["waiting"]), "#ag-run-detail table"),
        ("配置", "agents/1", ".ag-tools-table"),
        ("编排", "agents/0", "[data-open-run]"),
    ]:
        visit(c, "screen" + topic.encode().hex(), route, ready)
        if not old:
            if topic == "配置":
                wait(c, "q('.ag-legs-table')")
            else:
                wait(c, "!q('.ax-bar [data-ax-refresh]').disabled")
        if topic == "编排":
            js("hit('[data-ag-tpl=asset-register]')")
            assert bc.wait_for(c, "q('#ag-route')?.textContent.includes('deepseek')", 12), js(
                "document.body.innerText.slice(-350)"
            )
        for w, h in SIZES:
            bc.viewport(c, w, h)
            theme = "night" if w in (390, 844, 1280) else "day"
            for _ in range(3):
                if js("document.documentElement.dataset.theme") == theme:
                    break
                js("q('.topbar [data-theme-toggle]').click()")
            assert bc.wait_for(c, f"document.documentElement.dataset.theme==='{theme}'")
            js("window.scrollTo({top:0,behavior:'instant'})")
            if topic == "详情":
                js("q('#ag-run-detail').scrollIntoView({block:'start',behavior:'instant'})")
            if topic == "编排":
                js("q('#ag-modal .modal-body').scrollTop=0")
            bc.capture(c, out, f"{topic}-{w}", delay=240)
            metrics = js("""(()=>{const y=s=>q(s)?Math.round(q(s).getBoundingClientRect().bottom+scrollY):null;
                return [document.documentElement.scrollWidth-innerWidth,y('[data-open-run]'),y('[data-ag-new]'),qa('[data-open-run]').length]})()""")
            print(topic, w, metrics, flush=True)
            assert old or metrics[0] <= 1, (topic, w, metrics)
            if not old:
                overflow = js(
                    """qa('.ax-center .table-wrap').filter(x=>x.scrollWidth>x.clientWidth+1).map(x=>[x.firstElementChild.className,x.scrollWidth,x.clientWidth])"""
                )
                assert not overflow, (topic, w, overflow)
                if topic == "工作台":
                    assert metrics[3] == 8 and (metrics[1] < h or h < 410), (w, h, metrics)
                if topic == "详情":
                    expect(
                        c,
                        "步骤行容纳内容 " + str(w),
                        """qa('.ax-steps tbody tr').length===3 &&
                       qa('.ax-steps tbody tr').every(t=>[...t.querySelectorAll('td,td>b,td>span,summary')].every(cell=>
                         cell.getBoundingClientRect().bottom<=t.getBoundingClientRect().bottom+1 &&
                         cell.scrollHeight<=cell.clientHeight+1 || !cell.clientHeight))""",
                    )
                    expect(
                        c,
                        "审批入口可见并可点 " + str(w),
                        """(()=>{const e=q('[data-goto-review]'),r=e.getBoundingClientRect();
                    return r.width>=65&&r.height>=26&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))})()""",
                    )
            assert not js("__errs.length||blocked.length||writes.length"), js(
                "[__errs,blocked,writes]"
            )


def wait(c, expr):
    assert bc.wait_for(c, "Boolean(" + expr + ")", timeout=9), (
        expr,
        c.eval("[location.hash,document.body.innerText.slice(-360),__errs,blocked]"),
    )


def expect(c, name, expr):
    assert c.eval("Boolean(" + expr + ")"), (
        name,
        c.eval("[location.hash,document.body.innerText.slice(-360),__errs,blocked]"),
    )
    print("通过", name, flush=True)


def open_run(c, which):
    c.eval(f"""hit('[data-open-run="'+ctx.{which}+'"]')""")
    wait(c, f"Number(q('#ag-run-detail')?.dataset.runId)===ctx.{which}")


def approval_focus(c):
    # 两个项目的入口都标记为审核中心第 2 页。只改变读取结果，不发送签字请求。
    js = c.eval
    js("""(async()=>{
      const {api}=await import('/js/api.js'), read=api.agentPending;
      window.order='localLast';
      api.agentPending=async opts=>{
        const data=await read(opts);
        const local=data.items.find(s=>s.id===ctx.waitingStep);
        const other=data.items.find(s=>s.id===ctx.foreignStep);
        if(order==='rename') other.goal+=' · 已更新';
        data.items=order==='reverse' ? [local,other] : order==='removed' ? [other] : [other,local];
        data.total=data.needs_signature=data.items.length;
        return data;
      };
      hit('[data-ax-mode=pending]');
    })()""")

    def refresh(order):
        js(f"order='{order}';document.dispatchEvent(new Event('visibilitychange'))")
        wait(c, "!q('.ax-bar [data-ax-refresh]').disabled")

    def enter():
        key = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13}
        c.cmd("Input.dispatchKeyEvent", type="keyDown", text="\r", **key)
        c.cmd("Input.dispatchKeyEvent", type="keyUp", **key)

    refresh("localLast")
    js("qa('.ax-sign [data-goto-review]')[1].focus()")
    same = """+document.activeElement.dataset.stepId===ctx.waitingStep &&
      +document.activeElement.dataset.runId===ctx.waiting && +document.activeElement.dataset.projectId===ctx.pid"""
    expect(c, "第二项为当前项目待签步骤", same)
    refresh("rename")
    expect(c, "审批刷新仍聚焦原步骤", "q('.ax-sign').innerText.includes('已更新') && " + same)
    refresh("reverse")
    expect(c, "审批换序追踪同一对象", "document.activeElement===q('.ax-sign [data-goto-review]') && " + same)
    refresh("removed")
    expect(
        c,
        "审批离队后聚焦列表入口",
        """qa('.ax-sign').length===1 && +q('.ax-sign [data-goto-review]').dataset.stepId===ctx.foreignStep
        && document.activeElement===q('[data-ax-mode=pending]')""",
    )
    enter()
    refresh("localLast")
    expect(c, "审批恢复不抢焦点", "document.activeElement===q('[data-ax-mode=pending]')")
    js("qa('.ax-sign [data-goto-review]')[1].focus()")
    refresh("rename")
    enter()
    wait(c, "q('#action-detail [data-sign=approved]')")
    expect(
        c,
        "键盘进入原审批且不签字",
        """+q('[data-agent-step].sel')?.dataset.agentStep===ctx.waitingStep
        && !writes.length && !blocked.length && !__errs.length""",
    )


def verify(c, key):
    visit(c, key)
    wait(c, "!q('.ax-bar [data-ax-refresh]').disabled")
    expect(
        c,
        "口径与轻量概览",
        """qa('.ax-metric .stat-n').map(e=>e.innerText).slice(0,3).join(',')==='55,1,2'
          && reads.includes('/api/agent/overview?summary=true') && !q('.ax-library').innerText.includes('零费用')
          && qa('[data-open-run]').length===8 && q('[data-ax-more]')""",
    )
    open_run(c, "waiting")
    expect(
        c,
        "审批期限与步骤",
        """q('#ag-run-detail').innerText.includes('30 分钟') &&
        Number(q('#ag-run-detail [data-goto-review]')?.dataset.stepId)===ctx.waitingStep &&
        !q('[data-sign]') && qa('#ag-run-detail [data-agent-to]').length===4""",
    )
    open_run(c, "active")
    expect(
        c,
        "关联作业进度",
        """q('#ag-run-detail').innerText.includes('46%') &&
        Number(q('[data-goto-job]')?.dataset.gotoJob)===ctx.jid""",
    )
    open_run(c, "done")
    expect(
        c,
        "终态禁操作",
        "!q('[data-ax-action]') && q('#ag-run-detail').textContent.includes('缺少参考图')",
    )
    wait(c, "!q('.ax-bar [data-ax-refresh]').disabled")
    approval_focus(c)
    visit(c, key + "scope", "agents/0/a" + str(c.eval("ctx.foreign")))
    wait(c, "q('.ag-detail-row .ax-error')||q('#ag-run-detail')")
    expect(
        c,
        "跨项目深链不展示详情",
        """!q('#ag-run-detail') && q('.ag-detail-row').innerText.includes('不属于当前项目')
        && !document.body.innerText.includes('雪原营地')""",
    )


def mutations(c, d, front):
    js = front / "js/views/agents.js"
    clean = js.read_text()
    for n, (source, mutation, target) in enumerate(
        [
            ("signal,summary:true", "signal,summary:false", "口径与轻量概览"),
            ("Number(d.approval_valid_seconds) / 60", "60", "审批期限与步骤"),
            ("Math.max(n,0)", "0", "关联作业进度"),
            ("!store.can('job:cancel') || ended(d);", "!store.can('job:cancel');", "终态禁操作"),
            ("d.project_id !== pid || d.id !== wanted", "d.id !== wanted", "跨项目深链不展示详情"),
            ("active && active.matches('[data-goto-review]')", "false", "审批刷新仍聚焦原步骤"),
            ("same || el.closest('.ax-queue')", "same || el", "审批离队后聚焦列表入口"),
        ]
    ):
        assert clean.count(source) == 1, source
        js.write_text(clean.replace(source, mutation))
        try:
            verify(c, "negative" + str(n))
        except AssertionError as exc:
            if exc.args[0][0] != target:
                raise
            print("变异精确拦截", target, flush=True)
        else:
            raise AssertionError("变异未检出 " + target)
        finally:
            js.write_text(clean)


def exercise(c, d, out):
    js = c.eval

    def check(name, expr):
        expect(c, name, expr)

    def ready():
        wait(c, "!q('.ax-bar [data-ax-refresh]').disabled")

    def snap(name, sel=None):
        if sel:
            js(f"q('{sel}').scrollIntoView({{block:'start',behavior:'instant'}})")
        elif name != "取消确认":
            js("window.scrollTo({top:0,behavior:'instant'})")
        bc.capture(c, out, name, delay=220)

    verify(c, "final")
    counts = js("""(async()=>{const load=async tail=>{let r=await fetch('/api/agent/overview'+tail);let a=await r.text();return [new TextEncoder().encode(a).length,JSON.parse(a).counts]};
      const a=await load(''),b=await load('?summary=true');return [a[0],b[0],JSON.stringify(a[1])===JSON.stringify(b[1])]})()""")
    print("同一隔离库完整/精简概览 UTF-8 字节与计数一致性", counts, flush=True)
    assert counts[0] > counts[1] and counts[2], counts
    visit(c, "history", "agents/0/a" + str(d["old"]), "#ag-run-detail")
    ready()
    check("深链跨过首批50条", "q('#ag-run-detail').innerText.includes('雾海回声')")
    js("""hit('[data-ax-close]');hit('[data-ax-page="1"]')""")
    check(
        "下一页",
        "qa('[data-open-run]').length===8&&Number(q('[data-open-run]').dataset.openRun)===ctx.waiting-8",
    )
    js("""hit('[data-ax-page="-1"]');set('[data-ax-search]','雾海回声');hit('[data-ax-more]')""")
    ready()
    check(
        "游标加载并保留搜索",
        """qa('[data-open-run]').length===1 && +q('[data-open-run]').dataset.openRun===ctx.old
        && !q('[data-ax-more]') && reads.some(u=>u.includes('before_id='))""",
    )
    js("""set('[data-ax-search]','');hit('[data-ax-inbox]')""")
    check(
        "跨项目审批队列与人工入口",
        """qa('.ax-sign').length===2 && q('[data-ax-list]').innerText.includes('雪线之外') &&
        qa('[data-goto-review]').some(e=>+e.dataset.projectId===ctx.other && +e.dataset.stepId===ctx.foreignStep)""",
    )
    snap("审批队列")
    js("""hit('[data-ax-mode=runs]');hit('[data-ax-filter=failed]')""")
    open_run(c, "failed")
    check(
        "失败定位、重新规划入口",
        "qa('[data-open-run]').length===1 && q('#ag-run-detail').innerText.includes('missing_reference') && q('[data-ag-replan]')",
    )
    js("hit('details[data-fold^=events]>summary')")
    snap("失败诊断", "#ag-run-detail")
    js("hit('[data-ag-replan]')")
    wait(c, "q('#ag-modal:not([hidden]) #ag-goal')")
    check(
        "重新规划只预填原目标和范围",
        "q('#ag-goal').value==='修订暴雨夜灯塔的资产记录' && +q('#ag-ep').value===ctx.eid && !writes.length",
    )
    js("""hit('[data-ag-close]');hit('[data-ax-filter=""]')""")
    ready()
    js("""slow='/api/agent/runs/'+ctx.waiting; hit('[data-open-run]')""")
    wait(c, "window.release")
    open_run(c, "active")
    js("slow='';release();new Promise(r=>setTimeout(r,190))")
    check(
        "旧详情迟到不覆盖选择",
        "Number(q('#ag-run-detail').dataset.runId)===ctx.active && location.hash.endsWith('/a'+ctx.active)",
    )
    js(
        "hit('details[data-fold^=step]>summary');hit('details[data-fold^=events]>summary');hit('[data-ax-refresh]')"
    )
    ready()
    check("刷新保留展开状态", "qa('#ag-run-detail details[open]').length===2")
    snap("作业进度", "#ag-run-detail")
    js("""window.num=()=>reads.filter(u=>u.startsWith('/api/agent/overview')).length;
        window.beforePoll=num(); Object.defineProperty(document,'hidden',{configurable:true,value:true});
        document.dispatchEvent(new Event('visibilitychange'))""")
    check("切到后台不拉取", "num()===beforePoll")
    js(
        """delete document.hidden;document.dispatchEvent(new Event('visibilitychange'));document.dispatchEvent(new Event('visibilitychange'))"""
    )
    ready()
    check(
        "回前台只刷新一次且保留详情",
        "num()===beforePoll+1 && qa('#ag-run-detail details[open]').length===2",
    )
    js("fail='/api/agent/pending';hit('[data-ax-refresh]')")
    ready()
    check(
        "局部故障保留任务",
        "qa('[data-open-run]').length===8 && q('#ag-run-detail') && q('[data-ax-clock]').innerText.includes('部分')",
    )
    js("hit('[data-ax-mode=pending]')")
    wait(c, "q('[data-ax-list] [data-ax-refresh]')")
    snap("局部重试")
    js("fail='';hit('[data-ax-list] [data-ax-refresh]')")
    ready()
    check("审批恢复", "!q('[data-ax-list] .ax-error')&&qa('.ax-sign').length===2")
    js("hit('[data-ax-mode=runs]')")
    open_run(c, "paused")
    js("fail='/api/agent/runs/'+ctx.paused+'/resume';hit('[data-ax-action=resume]')")
    wait(
        c,
        "q('[data-ax-notice]').textContent.includes('核对') && !q('[data-ax-action=resume]')?.disabled",
    )
    ready()
    check("写入失败核实状态后重试", "q('[data-ax-action=resume]') && writes.length===1")
    js("fail='';const el=q('[data-ax-action=resume]'); el.click();el.click()")
    wait(c, "q('[data-ax-action=pause]') && q('[data-ax-notice]').innerText.includes('进行中')")
    ready()
    check("连点继续单次提交", "writes.length===2")
    js("hit('[data-ax-action=pause]')")
    wait(c, "q('[data-ax-action=resume]')")
    ready()
    snap("暂停推进", "#ag-run-detail")
    open_run(c, "waiting")
    js("hit('[data-ax-action=cancel]')")
    wait(c, "onScreen('[data-d-cancel]')")
    check(
        "取消前核对后果",
        "q('[data-d-body]').innerText.includes('无法恢复') && q('[data-d-body]').innerText.includes('沈遥') && writes.length===3",
    )
    snap("取消确认")
    js("hit('[data-d-cancel]')")
    wait(c, "!onScreen('[data-d-cancel]')")
    check("撤回不写入", "writes.length===3&&q('[data-goto-review]')")
    js("hit('[data-ax-action=cancel]')")
    wait(c, "onScreen('[data-d-ok]')")
    js("hit('[data-d-ok]')")
    wait(c, "q('#ag-run-detail')?.innerText.includes('已取消') && !q('[data-ax-action]')")
    ready()
    check(
        "取消后审批同步退出",
        """writes.length===4 && q('[data-pending-count]').textContent==='1' &&
        q('[data-ax-inbox] .stat-n').innerText==='1' && !q('[data-goto-review]')""",
    )
    snap("取消回执")
    js("hit('[data-ax-config]')")
    wait(c, "q('.ag-tools-table')&&q('.ag-legs-table')")
    ready()
    js("beforePoll=num();document.dispatchEvent(new Event('visibilitychange'))")
    check("换页解绑工作台监听", "num()===beforePoll")
    js("hit('[data-ax-tool=review]')")
    check(
        "只看人工放行",
        """qa('.ag-tools-table tbody tr').length>0 && qa('.ag-tools-table tbody tr').every(r=>r.innerText.includes('人工放行'))""",
    )
    snap("授权工具")
    js("hit('[data-ax-tool=auto]')")
    check(
        "只看自动执行",
        """qa('.ag-tools-table tbody tr').length>0 && qa('.ag-tools-table tbody tr').every(r=>r.innerText.includes('自动执行'))""",
    )
    js("fail='/api/agent/configs';hit('[data-ax-refresh]')")
    ready()
    check("探活异常保留工具", "q('[data-ax-legs] [data-ax-refresh]') && q('.ag-tools-table')")
    js("fail='';hit('[data-ax-legs] [data-ax-refresh]')")
    ready()
    check(
        "探活恢复未丢失筛选",
        "q('.ag-legs-table') && q('[data-ax-tool=auto]').getAttribute('aria-pressed')==='true'",
    )
    check("只写隔离暂停继续和取消", "!blocked.length && writes.length===4 && !__errs.length")
    js("""(async()=>{const {store}=await import('/js/store.js');store.permissions=store.permissions.filter(p=>p!=='system:config');
      reads=[];const {renderView}=await import('/js/router.js');await renderView('agents',{sub:1})})()""")
    wait(c, "q('.ax-center')?.innerText.includes('需要系统配置权限')")
    check(
        "无配置权限不读旧通道或重新请求",
        "!q('.ag-legs-table') && !reads.some(u=>u.startsWith('/api/agent/configs') || u.startsWith('/api/agent/tools')) && !__errs.length",
    )
    print("智能体工作台演练全部通过")


def main(args):
    with tempfile.TemporaryDirectory(prefix="fv-agent-check-") as tmp:
        front = args.before
        if args.mutations:
            assert not args.before
            front = Path(tmp) / "web"
            shutil.copytree(bc.mc.H.FRONTEND, front)
        with bc.isolated_browser(SCRIPT, frontend=front) as (c, token), closing(c.s):
            d = seed(token)
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            c.cmd(
                "Page.addScriptToEvaluateOnNewDocument", source="window.ctx=" + json.dumps(d) + ";"
            )
            bc.viewport(c, 1440, 900)
            if args.screenshots:
                series(c, d, args.screenshots, bool(args.before))
            if not args.before:
                bc.viewport(c, 1440, 900)
                if args.mutations:
                    mutations(c, d, front)
                exercise(c, d, args.screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    main(parser.parse_args())
