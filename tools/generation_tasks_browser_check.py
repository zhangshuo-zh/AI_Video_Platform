"""生成中心任务管理。使用临时库、真实列表和状态筛选，固定进度及日志，不调外部服务。"""

import argparse
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as touch
import production_browser_check as bc

SCRIPT = (
    bc.FORM_RECORDER
    + r"""
window.phaseValue=62;
window.fault='';
window.holdRetry=false;
window.logIndex=76;
window.requests=[];
const running=(id,phase,value,stale=false)=>({id,capability:'video',model:'样例视频',status:'running',
  started_seconds:137,worker_id:'W1',progress_signal:{phase,value,state:stale?'stale':'recent',idle_seconds:stale?240:3}});
const sample=()=>({online:true,queue:{running:3,queued:2,by_resource:{video:{running:2,queued:1},image:{running:1,queued:1}}},
 live_count:2,history_count:0,workers:[],oldest_queued_seconds:87,concurrency:{effective:{global:4,per:{image:2,video:2}}},
 alerts:[{code:'needs_attention',level:'warn',text:'有 1 条云端作业结果待核对，请先查原单。'},
  {code:'progress_stalled',level:'warn',job_id:6,text:'作业 #6 已有 240 秒未观测到进度变化，请检查当前阶段。'}],
 running_jobs:[running(9,'inference',phaseValue),running(8,'encode',127),running(6,'download',36,true)]});
const reply=(v,status=200)=>new Response(JSON.stringify(v),{status,headers:{'Content-Type':'application/json'}});
const send=window.fetch;
window.fetch=async(input,init={})=>{
 const p=new URL(input.url||input,location.href).pathname;
 requests.push([p,init.method||'GET']);
 if(p==='/api/worker/status')return reply(sample());
 if(p==='/api/worker/overview')return reply({status:sample(),worker_rows:[],log_included:false,errors:[]});
 if(p.endsWith('/logs')){
   if(fault==='hold' && p.endsWith('/9/logs')){
     window.oldSignal=init.signal;
     await new Promise(r=>window.releaseLog=r);
   }
   if(fault==='empty')return reply({text:'',size:0});
   if(fault==='logs')return reply({detail:'内部服务异常样例'},503);
   const text=Array.from({length:logIndex},(_,i)=>'14:12:'+String(i%60).padStart(2,'0')+'   '+p.split('/')[3]+'   正在处理第 '+(i+1)+' 帧 · '+(i===0?'<i>测试</i>':'视频合成')).join('\n');
   return reply({text,size:text.length,mtime:'2026-12-25 14:13:20',silent_seconds:3});
 }
 if(p.endsWith('/diagnosis') && fault==='diagnosis')return reply({detail:'不可展示的异常'},503);
 if(p.endsWith('/retry')&&holdRetry)await new Promise(r=>window.releaseRetry=r);
 return send(input,init);
};
"""
)


def seed(token):
    from db import get_conn
    from repositories.jobs import jobs

    pid = bc.api("/api/projects", token, "POST", {"name": "山海来信"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "雾港"})[
        "id"
    ]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    data = [
        ("succeeded", "image", "港口清晨的第一缕光"),
        ("succeeded", "video", "灯塔前的回眸"),
        ("queued", "image", "雨巷的倒影"),
        ("needs_attention", "video", "船只渐渐驶离码头"),
        ("failed", "image", "透过舷窗的晨光"),
        ("running", "image", "旧城街角的花店"),
        ("queued", "video", "海鸟掠过水面"),
        ("running", "video", "长镜头 · 港口日出"),
        ("running", "video", "镜头推进，雾气散开"),
    ]
    for i, (status, cap, prompt) in enumerate(data, 1):
        cloud = status == "needs_attention"
        row = jobs.create(
            {
                "project_id": pid,
                "episode_id": eid,
                "capability": cap,
                "kind": ("video_cloud" if cloud else "video_local")
                if cap == "video"
                else cap,
                "model_code": "镜头生成" if cap == "video" else "场景设定",
                "provider_code": "mock",
                "execution_mode": "cloud" if cloud else "local",
                "prompt_snapshot": prompt,
            }
        )
        assert row["id"] == i
        with get_conn() as db:
            db.execute(
                """UPDATE job SET status=?,prompt_snapshot=?,error_code=?,error_message=?,
             lease_until=CASE WHEN ?='running' THEN datetime('now','localtime','+1 hour') END,
             resources_json=CASE WHEN id=9 THEN '{"command":["engine","--case","测试"]}' ELSE resources_json END,
             queued_at='2026-12-25 14:10:00',elapsed_ms=?,cost_micros=?,currency=?,
             billable_status=?,attention_reason=? WHERE id=?""",
                (
                    status,
                    prompt,
                    "adapter_unavailable" if status == "failed" else None,
                    "当前引擎未就绪，请检查模型配置。" if status == "failed" else None,
                    status,
                    12710 if status in ("failed", "succeeded") else None,
                    3150000 if cloud else None,
                    "CNY" if cloud else None,
                    "pending_reconciliation" if cloud else "not_billable",
                    "供应商回执尚未确认，请勿重复提交。" if cloud else "",
                    i,
                ),
            )
    return pid


def exercise(frontend=None, shots=None, before=False):
    with bc.isolated_browser(SCRIPT, frontend=frontend) as (c, token), closing(c.s):

        def test(name, expr, timeout=4):
            if not bc.wait_for(c, expr, timeout=timeout):
                raise AssertionError(
                    (
                        name,
                        c.eval("""[location.hash,window.__errs,innerWidth,document.documentElement.scrollWidth,
                q('#gen-drawer-body')?.innerText.slice(0,260),q('.gen-view')?.innerText.slice(0,240)]"""),
                    )
                )
            print("通过", name, flush=True)

        js = c.eval

        def click(sel):
            js(f"""q('{sel}').click()""")

        def snap(name):
            bc.capture(c, shots, ("改前" if before else "改后") + "-" + name, delay=170)

        seed(token)
        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#generate")
        test(
            "隔离项目作业",
            "qa('#gen-rows [data-job]').length===9 && q('#gen-rows').innerText.includes('62%')",
            10,
        )
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            touch.size(c, w, h, theme)
            print(
                w,
                js("""(()=>{const t=q('.gen-table').parentElement,r=q('[data-job="9"]').getBoundingClientRect();
                return [t.scrollWidth-t.clientWidth,Math.floor(r.top),Math.ceil(r.bottom)]})()"""),
            )
            if not before:
                test(
                    f"{w} 队列布局",
                    """document.documentElement.scrollWidth<=innerWidth+1 &&
                  qa('.gen-alert,.gen-view .page-head,.cq-layout').every(e=>e.scrollWidth<=e.clientWidth+1)""",
                )
            snap(str(w))
        touch.size(c, 1440, 900)
        click('[data-open="5"]')
        test("失败详情", "!!q('#gen-drawer-body .drawer-err')")
        snap("失败")
        click("#gen-drawer-close")
        click('[data-open="9"]')
        test(
            "运行详情",
            "!!q('.log-block') && q('.log-block').innerText.includes('76 帧')",
        )
        snap("进度")
        if before:
            js("window.fault='logs';q('#gen-refresh').click()")
            test("改前故障复现", "q('.log-block')?.innerText.includes('还没有日志')")
            return

        test(
            "阶段百分比",
            """q('[data-job="9"] .task-meter i')?.style.width==='62%' &&
          q('[data-task-state=running] .task-meter i')?.style.width==='62%'""",
        )
        test(
            "编码保留帧数",
            """q('[data-job="8"]').innerText.includes('127 帧') && !q('[data-job="8"] .task-meter')""",
        )
        test(
            "停滞与失败原因",
            """q('[data-job="6"] .stale')?.innerText.includes('进度待检查') &&
           q('[data-reason="5"]')?.innerText.includes('运行时条件不足')""",
        )
        test(
            "核对先于重试",
            """visible(q('[data-reconcile="4"]')) && !q('[data-retry="4"]')""",
        )
        click("[data-task-jump=log]")
        test(
            "日志直达并跟随",
            """(()=>{const e=q('.log-block');return document.activeElement===q('[data-task-area=log]')
          && e.scrollTop>100 && e.scrollTop+e.clientHeight>=e.scrollHeight-2 && !e.querySelector('i')})()""",
        )
        js("""window.oldLog=q('.log-block');oldLog.scrollTop=84;
            window.staticRow=q('[data-job="5"]');q('.cmd-details').open=true""")
        test("翻阅暂停", "q('[data-follow]').getAttribute('aria-pressed')==='false'")
        js("window.logIndex++;window.phaseValue=77;q('#gen-refresh').click()")
        test(
            "新日志不冲掉阅读位置",
            """q('.log-block')===oldLog && oldLog.scrollTop===84 && !oldLog.innerText.includes('77 帧')
          && q('[data-log-note]').innerText.includes('新日志') && q('[data-task-state=running]').innerText.includes('77%')""",
        )
        test(
            "静态行和命令展开状态保留",
            """staticRow===q('[data-job="5"]') && q('.cmd-details').open &&
             q('[data-job="9"] .task-meter i').style.width==='77%'""",
        )
        click("[data-follow]")
        test(
            "回到日志末尾",
            "oldLog.innerText.includes('77 帧') && oldLog.scrollTop+oldLog.clientHeight>=oldLog.scrollHeight-2",
        )
        js("window.fault='logs';q('[data-log-refresh]').click()")
        test(
            "日志失败不冒充空白",
            """visible(q('[data-log-note]')) && q('[data-log-note]').innerText.includes('读取失败')
          && oldLog.innerText.includes('77 帧') && !q('#gen-drawer-body').innerText.includes('内部服务')""",
        )
        snap("日志断线")
        js("window.fault='';window.logIndex++;q('[data-log-refresh]').click()")
        test(
            "重读日志零写入",
            """q('[data-log-note]').hidden && oldLog.innerText.includes('78 帧')
           && !requests.some(([p,m])=>p.startsWith('/api/jobs')&&m!=='GET')""",
        )
        for w, h in [(820, 1180), (390, 844), (320, 568)]:
            touch.size(c, w, h, "night")
            for area in ("summary", "log", "cost", "params", "outputs"):
                touch.tap(c, f"[data-task-jump={area}]")
                test(
                    f"{w} 触摸{area}",
                    f"""(()=>{{
                 const box=q('[data-task-area={area}]').getBoundingClientRect();
                 const body=q('#gen-drawer-body');
                 return box.top>=body.getBoundingClientRect().top-1 && box.top<innerHeight-24
                  && q('[data-task-jump={area}]').getAttribute('aria-current')==='location'
                  && body.scrollWidth<=body.clientWidth+1 && q('.task-nav').scrollWidth<=innerWidth;
                 }})()""",
                )
                if area == "log" and w == 390:
                    test(
                        "窄屏重排行尾跟随",
                        "oldLog.scrollTop+oldLog.clientHeight>=oldLog.scrollHeight-2",
                    )
                    snap("手机日志")
        touch.size(c, 1440, 900)
        click("#gen-drawer-close")
        js(
            """q('[data-open-log="9"]').focus();window.phaseValue=0;q('#gen-refresh').click()"""
        )
        test(
            "零值与刷新回焦",
            """document.activeElement===q('[data-open-log="9"]') &&
              q('[data-job="9"] .task-meter i').style.width==='0%'""",
        )
        js("""window.fault='empty';q('[data-open-log="9"]').click()""")
        test(
            "空日志无跟随开关",
            "q('.log-block')?.innerText.includes('还没有日志') && q('[data-follow]').hidden",
        )
        js("window.fault='logs';q('[data-log-refresh]').click()")
        test(
            "空记录后断线不显示旧空态",
            """q('[data-log-note]')?.innerText.includes('读取失败')
          && !q('#gen-drawer-body').innerText.includes('还没有日志') && q('.log-block').hidden""",
        )
        js("window.fault='hold';q('[data-log-refresh]').click()")
        test("延迟读取", "typeof releaseLog==='function'")
        click("#gen-drawer-close")
        js("""window.fault='diagnosis';q('[data-reason="5"]').click()""")
        test(
            "诊断失败独立恢复",
            "visible(q('[data-reload-diagnosis]')) && visible(q('.drawer-err'))",
        )
        js("releaseLog();new Promise(r=>setTimeout(r,120))")
        test(
            "关闭中止请求且迟到日志不串单",
            """oldSignal.aborted && q('#gen-drawer-title').innerText==='作业 #5'
          && q('.log-block').innerText.includes('   5   ') && !q('.log-block').innerText.includes('   9   ')""",
        )
        js("window.fault='';q('[data-reload-diagnosis]').click()")
        test(
            "保留诊断与原话",
            """q('#gen-drawer-body').innerText.includes('执行器原话') &&
           q('#gen-drawer-body').innerText.includes('建议做法') && !q('[data-reload-diagnosis]')""",
        )
        click("#gen-drawer-close")
        js(
            """q('#gen-q').value='舷窗';q('#gen-q').dispatchEvent(new Event('input',{bubbles:true}))"""
        )
        test(
            "搜索一条", "qa('#gen-rows [data-job]').length===1 && !!q('[data-reason]')"
        )
        click("[data-queue-filter=queued]")
        test(
            "等待快捷筛选",
            "q('#gen-status').value==='queued' && qa('#gen-rows [data-job]').length===2",
        )
        click("[data-return-queue]")
        test("恢复搜索", "q('#gen-q').value==='舷窗' && !!q('[data-reason]')")
        click("[data-task-monitor]")
        test(
            "进入独立监控",
            "location.hash==='#monitor' && !!q('[data-total=running] button,button[data-total=running]')",
        )
        click("button[data-total=running]")
        test(
            "监控进行中范围",
            """qa('#gen-rows [data-job]').length===3 && q('#gen-status').value==='starting,running,cancel_requested'
             && !q('#gen-q').value && visible(q('[data-return-queue]'))""",
        )
        click("[data-return-queue]")
        test("监控回到原筛选", "q('#gen-q').value==='舷窗' && !!q('[data-reason]')")
        click("[data-task-monitor]")
        test("可见监控进度告警", """!!q('[data-goto-job="6"]')""")
        click('[data-goto-job="6"]')
        test(
            "告警直达对应日志",
            """q('#gen-drawer-title')?.innerText==='作业 #6' && visible(q('.log-block')) &&
           q('.log-block').innerText.includes('   6   ') && q('#gen-drawer-body').scrollTop>60""",
        )
        click("#gen-drawer-close")
        test(
            "日志回到原搜索",
            "q('#gen-drawer').hidden && q('#gen-q').value==='舷窗' && visible(q('#gen-row-retry-5'))",
        )
        for route, host in (
            ("overview", ".studio-map"),
            ("models/3", ".mc-alert-card"),
        ):
            js(f"location.hash='#{route}'")
            alert = host + ' [data-goto-job="6"][data-show-log]'
            test(route + " 进度告警", f"visible(q('{alert}'))", 8)
            click(alert)
            test(
                route + " 定位日志",
                """q('#gen-drawer-title')?.innerText==='作业 #6' &&
              q('[data-task-jump=log]')?.hasAttribute('aria-current') && q('.log-block').innerText.includes('   6   ')""",
            )
            click("#gen-drawer-close")
            test(
                route + " 保留搜索",
                """q('#gen-drawer').hidden && q('#gen-q').value==='舷窗'
              && visible(q('#gen-row-retry-5'))""",
            )
        js(
            "window.holdRetry=true;q('#gen-row-retry-5').click();q('#gen-row-retry-5').click()"
        )
        test(
            "连续点击只预览一次",
            """visible(q('[data-d-ok]')) && requests.filter(([p])=>p.endsWith('/retry-preview')).length===1 &&
          !requests.some(([p])=>p.endsWith('/retry'))""",
        )
        click("[data-d-cancel]")
        test(
            "取消不写入",
            "q('.ui-confirm').hidden && !requests.some(([p])=>p.endsWith('/retry'))",
        )
        click("#gen-row-retry-5")
        test("再次预览", "visible(q('[data-d-ok]'))")
        click("[data-d-ok]")
        test("请求提交中", "typeof releaseRetry==='function'")
        js("q('#gen-row-retry-5').click();q('#gen-refresh').click()")
        js("new Promise(r=>setTimeout(r,280))")
        test(
            "提交期间阻止重复预览",
            """requests.filter(([p])=>p.endsWith('/retry-preview')).length===2 &&
          requests.filter(([p])=>p.endsWith('/retry')).length===1 && q('.ui-confirm').hidden""",
        )
        js("window.holdRetry=false;releaseRetry()")
        test(
            "跟随新作业",
            """q('#gen-drawer-title').innerText==='作业 #10' && !!q('[data-task-state=queued]')
          && q('.job-attempts').textContent.includes('#5')""",
            8,
        )
        from repositories.jobs import jobs

        assert (
            jobs.get(5)["superseded_by_job_id"] == 10
            and jobs.get(10)["retry_of_job_id"] == 5
        )
        test(
            "无额外投递与异常",
            """!window.__errs.length && requests.filter(([p,m])=>p.startsWith('/api/jobs')&&m==='POST').length===1""",
        )
        snap("重试回执")


MUTATIONS = (
    (
        "generate-task.js",
        "const bar = stages.has(signal?.phase)",
        "const bar = false && stages.has(signal?.phase)",
        "阶段百分比",
    ),
    (
        "generate-task.js",
        "    if (following && pre.scrollHeight",
        "    if (false && following && pre.scrollHeight",
        "翻阅暂停",
    ),
    (
        "generate-task.js",
        "failed = !logs || typeof logs.text !== 'string';",
        "failed = false; logs ||= {text:''};",
        "日志失败不冒充空白",
    ),
    (
        "monitor.js",
        "const logId = btn.hasAttribute('data-show-log') ? id : null;",
        "const logId = null;",
        "告警直达对应日志",
    ),
    (
        "generate.js",
        "if (attempts.has(id) || !store.can('job:submit'))",
        "if ((attempts.has(id) && attempts.get(id) !== '提交中…') || !store.can('job:submit'))",
        "提交期间阻止重复预览",
    ),
)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.case is not None:
        path, old, new, expected = MUTATIONS[args.case]
        with bc.mutated_frontend("js/views/" + path, old, new) as copy:
            try:
                exercise(copy)
            except AssertionError as failure:
                if not failure.args or failure.args[0][0] != expected:
                    raise
                print("精确拦截", expected)
            else:
                raise AssertionError("变异未检出 " + expected)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, args.screenshots, bool(args.before))
