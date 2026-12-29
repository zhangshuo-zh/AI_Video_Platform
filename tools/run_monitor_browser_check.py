"""独立运行监控。隔离库和浏览器，使用固定 API 回放，禁止真实生成、探测、写入。"""

import argparse
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as touch
import production_browser_check as bc

# 只在本测试页的 fetch 层替代读数，路由、权限、计时器与渲染仍走产品逻辑。
FIXTURE = (
    bc.FORM_RECORDER
    + r"""
window.frame=0;
window.fault='';
window.reads=[];
window.variant='active';
const mb=1024*1024;
const gb=1024*mb;
const usage=(pct,total)=>({percent:pct,used_bytes:total*pct/100,total_bytes:total,free_bytes:total*(100-pct)/100});
const sample=t=>{
  const cpu=t===59?43:t===4?96:Math.round(37+19*Math.sin(t/3)+11*Math.cos(t/1.51)+t%7);
  const memory=t===59?72:Math.round(54+t*.32+6*Math.sin(t/3.3));
  return {observed_at:1798182000+t*5,platform:'Darwin',cpu:{percent:cpu,cores:10,load_1m:3.45},
    memory:usage(memory,32*gb),swap:usage(t<8?0:t<22?6:t<45?13:16,2*gb),
    disk:usage(t<14?49:t<39?51:54,500*gb),cache:{total_bytes:81*gb,reclaimable_bytes:8*gb,candidate_count:3}};
};
const worker=()=>({
  online:true,live_count:2,history_count:0,needs_attention:1,expired_leases:0,oldest_queued_seconds:154,
  queue:{running:3,queued:8,by_resource:{
    text:{running:0,queued:0},image:{running:1,queued:2},video:{running:2,queued:5},
    audio:{running:0,queued:1},compose:{running:0,queued:0}}},
  workers:[{worker_id:'本机渲染',pid:2341,online:true,age_seconds:3,current_job_id:82},
    {worker_id:'视频执行',pid:2342,online:true,age_seconds:1,current_job_id:null}],
  running_jobs:[{id:82,model:'分镜细化',status:'running',started_seconds:83,capability:'video',
    progress_signal:{phase:'inference',value:67,state:'recent'}}],
  concurrency:{effective:{global:4,per:{text:2,image:2,video:2,audio:2,compose:1}}},
  alerts:[{code:'needs_attention',level:'warn',text:'1 条云端作业结果待核对。核对前不要重试，可能重复计费。'},
    {code:'run_timeout',level:'bad',job_id:82,text:'作业 #82 超过执行时限，请检查任务进度。'}]
});
const bill={local:{jobs:186,elapsed_ms:7242000},total_jobs:211,result_attention:1,pending_cloud:3,unpriced_jobs:2,
  currencies:[{currency:'CNY',total_micros:183270001,jobs:17,known:14,pending:3,
    by_capability:[{capability_label:'视频',jobs:13,total_micros:158270001},{capability_label:'图像',jobs:4,total_micros:25000000}]},
    {currency:'USD',total_micros:4520000,jobs:6,known:6,pending:0,
      by_capability:[{capability_label:'视频',jobs:6,total_micros:4520000}]}]};
const machines={items:[
  {id:11,enabled:true,display_name:'主线渲染 · 上海',gpu_name:'RTX 4090',cloud_provider:'autodl',vram_gb:24,
    health_state:'unknown',last_probe_state:'ok',last_probe_age_seconds:3660,last_probe_at:'2026-12-25 11:00:00',hourly_price_micros:1850000,currency:'CNY'},
  {id:12,enabled:true,display_name:'预览节点 · 北美',gpu_name:'L4',cloud_provider:'colab',vram_gb:24,
    health_state:'missing',last_probe_state:'missing',last_probe_age_seconds:14,last_probe_at:'2026-12-25 11:59:51'},
  {id:13,enabled:false,display_name:'已停用',cloud_provider:'autodl'},
  {id:14,enabled:true,display_name:'本机测试',cloud_provider:'local'},
  {id:15,enabled:true,display_name:'手工接入',cloud_provider:'manual'}]};
const failed=[{id:76,status:'failed',capability_label:'图像',model_code:'样例模型',error_label:'输入不完整',finished_at:'2026-12-25 11:25:10'},
              {id:72,status:'failed',capability_label:'视频',model_code:'样例模型',error_label:'服务超时',finished_at:'2026-12-24 21:40:00'}];
const reply=(data,status=200)=>Promise.resolve(new Response(JSON.stringify(data),{status,
    headers:{'Content-Type':'application/json','X-Total-Count':String(data.length||0)}}));
const send=window.fetch;
window.fetch=(input,init={})=>{
  const url=new URL(input.url||input,location.href), p=url.pathname;
  const method=init.method||'GET';
  reads.push([p,method]);
  if(method!=='GET'&&p!=='/api/context')return reply({detail:'监控不得写入'},405);
  if(window.fault===p)return reply({detail:'不可泄露的内部细节'},503);
  if(p==='/api/worker/status'){
    const w=worker();
    if(variant==='paused'){w.alerts=[];w.concurrency.effective.global=0;}
    if(variant==='idle'){w.alerts=[];w.queue.running=0;w.queue.queued=0;w.oldest_queued_seconds=null;}
    if(variant==='offline'){w.alerts=[{code:'worker_offline',level:'bad',text:'执行器离线，任务等待接入。'}];w.online=false;w.live_count=0;w.workers=[];}
    if(variant==='busy'||variant==='removed')w.alerts=[{code:'queue_stalled',level:'warn',text:'等待队列未推进'}];
    if(variant==='long'){
      w.alerts.push({code:'lease_expired',level:'warn',text:'请检查作业租约'});
      w.running_jobs[0].started_seconds++;
    }
    return reply(w);
  }
  if(p==='/api/system/resources'){
    const data=sample(frame);
    if(variant==='noswap')data.swap=usage(0,0);
    return reply(data);
  }
  if(p==='/api/jobs/costs')return reply(variant==='long'?{...bill,pending_cloud:4}:bill);
  if(p==='/api/engines'){
    const data=structuredClone(machines);
    if(variant==='removed')data.items=data.items.filter(row=>row.id!==12);
    if(variant==='long')data.items[1].display_name='<i>不能注入</i>'+('X'.repeat(106));
    return reply(data);
  }
  if(p==='/api/jobs' && url.searchParams.get('limit')==='5') return reply(failed);
  return send(input,init);
};
window.tickSample=async (n,mode='active',faultAt='')=>{
  window.frame=n;window.variant=mode;window.fault=faultAt;
  q('[data-run-link=refresh]').click();
  for(let i=0;i<120;i++){
    await new Promise(resolve=>setTimeout(resolve,5));
    if(q('[data-run-link=refresh]').getAttribute('aria-busy')!=='true')return true;
  }
  return false;
};
"""
)

MUTATIONS = (
    (
        "monitor-trends.js",
        "box.querySelector('[data-latest]').disabled = !sample;",
        "box.querySelector('[data-latest]').hidden = !sample;",
        "回看位置稳定",
    ),
    ("monitor.js", "if (el.dataset.mhInstance)", "if (false)", "刷新保留原实例焦点"),
    (
        "monitor-trends.js",
        "line.at(-1).at > 10",
        "line.at(-1).at > 500",
        "后台缺口断线",
    ),
    (
        "monitor-panels.js",
        "probeText(row.last_probe_state)",
        "probeText(row.health_state)",
        "历史探测独立",
    ),
    (
        "monitor-panels.js",
        "money(c.total_micros, c.currency)",
        "money(c.total_micros, 'CNY')",
        "原币精度",
    ),
    (
        "monitor-panels.js",
        "const limit = limits[key];",
        "const limit = w.concurrency.effective.global;",
        "分类上限",
    ),
    ("monitor.js", "stamp(el,true);", "stamp(el);", "失败保留上次读取时间"),
    ("monitor.js", "active.startsWith('instance:')", "false", "实例移除回到管理入口"),
)


def run(frontend=None, screens=None, before=False):
    with bc.isolated_browser(FIXTURE, frontend=frontend) as (c, token), closing(c.s):

        def test(name, expr, seconds=1.2):
            if bc.wait_for(c, "Boolean(" + expr + ")", timeout=seconds) is not True:
                raise AssertionError(
                    (
                        name,
                        c.eval("""[location.hash,window.__errs,innerWidth,document.documentElement.scrollWidth,
                    q('.run-page')?.innerText.slice(0,490)]"""),
                    )
                )
            print("通过", name, flush=True)

        def snap(name):
            bc.capture(c, screens, name, delay=130)

        pid = bc.api("/api/projects", token, "POST", {"name": "潮声档案"})["id"]
        episode = bc.api(
            f"/api/projects/{pid}/episodes", token, "POST", {"title": "归航"}
        )["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": episode})
        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#monitor")
        test(
            "首屏读取",
            """qa('[data-metric]').length===4 && qa('[data-sample]').length===5 &&
          qa('[data-sample]').every(e=>!e.dataset.error && !e.innerText.includes('正在读取'))""",
            8,
        )
        test(
            "回放使用固定数据",
            "reads.some(([p])=>p==='/api/jobs/costs') && q('[data-sample=cost]').innerText.includes('183.270001')",
        )
        if not before:
            test("分区时间来源", """qa('[data-read-time]').length===6 &&
                qa('[data-read-time]').every(el=>!!el.dateTime && el.innerText.includes(':'))
                && new Set(qa('[data-read-time=workers]').map(el=>el.dateTime)).size===1
                && q('[data-read-time=engines]').innerText.includes('缓存')""")
            test(
                "首个采样不伪造趋势",
                "!q('.run-curve') && q('[data-metric=cpu] strong').innerText==='48%' && q('[data-plot=cpu] i').style.width==='48%'",
            )
        assert c.eval("""(async()=>{for(let n=1;n<=59;n++){
            if(n>23&&n<28)continue;
            if(!await tickSample(n))return false;
            }return true})()""")
        if not before:
            layout = """qa('.run-plot,.run-legend,.run-legend span,.run-workers').map(el=>
                [el.offsetLeft,el.offsetTop,el.offsetWidth,el.offsetHeight])"""
            for w, h in [(1440, 900), (1024, 768), (390, 844)]:
                touch.size(c, w, h)
                initial = c.eval(layout)
                if w > 860:
                    touch.hover(c, "[data-plot=cpu]")
                else:
                    touch.tap(c, "[data-plot=cpu]")
                assert c.eval("q('[data-inspect]').innerText.includes('回看')")
                assert c.eval(layout) == initial, ("回看位置稳定", w, initial, c.eval(layout))
                assert c.eval("visible(q('[data-latest]')) && getComputedStyle(q('[data-latest]')).visibility==='visible'")
                if w > 860:
                    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
                else:
                    touch.tap(c, "[data-latest]")
                test("回看结束", """q('[data-inspect]').innerText.includes('最新') &&
                     q('[data-latest]').disabled && getComputedStyle(q('[data-latest]')).visibility==='hidden'""")
                assert c.eval(layout) == initial
                print("通过 回看位置稳定", w, flush=True)
        for width, height, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "night"),
            (1024, 768, "day"),
            (820, 1180, "night"),
            (390, 844, "day"),
            (320, 568, "night"),
        ]:
            touch.size(c, width, height, theme)
            if width in (1440, 1280):
                print(
                    width,
                    "云端第一条底边、五区最下沿、视窗高度",
                    c.eval("""[
                  Math.ceil(q('.run-engines [data-instance],.run-engines .run-line:nth-child(2)').getBoundingClientRect().bottom),
                  Math.ceil(Math.max(...qa('.run-panel').map(el=>el.getBoundingClientRect().bottom))),innerHeight]"""),
                )
            if not before:
                test(
                    f"{width} 宽度",
                    """[document.documentElement,...qa('.run-panel,.run-summary,.run-page,.run-stat')].every(
                    el=>el.scrollWidth<=el.clientWidth+1)&&!window.__errs.length""",
                )
            snap(("改前" if before else "改后") + f"-{width}")
        if before:
            return
        for target in ("workers", "engines", "cost", "incidents", "hardware"):
            touch.tap(c, f"[data-jump={target}]")
            test(
                "窄屏直达 " + target,
                f"""(()=>{{
                const panel=q('.run-{target}'), box=panel.querySelector('h2').getBoundingClientRect();
                return panel===document.activeElement && box.top>=q('.run-jumps').getBoundingClientRect().bottom
                  && box.bottom<innerHeight && q('.run-jumps').getBoundingClientRect().top>=51;
            }})()""",
            )
            if target in ("cost", "incidents"):
                snap("窄屏-" + target)
        touch.tap(c, "[data-plot=cpu]")
        test(
            "触摸回看",
            "visible(q('[data-latest]')) && q('[data-inspect]').innerText.includes('回看')",
        )
        touch.tap(c, "[data-latest]")
        test(
            "触摸返回最新",
            "!visible(q('[data-latest]')) && q('[data-metric=cpu] strong').innerText==='43%'",
        )
        touch.size(c, 1440, 900)
        c.eval("scrollTo(0,0)")
        test(
            "五区首屏可读",
            """qa('.run-panel').every(el=>el.getBoundingClientRect().bottom<=innerHeight)
            && qa('.run-alerts li').every(el=>el.getBoundingClientRect().bottom<=q('.run-alerts').getBoundingClientRect().bottom)""",
        )
        test(
            "分类上限",
            "q('[data-lane=video]')?.innerText.replace(/\\s/g,'')==='视频2/25' && q('[data-lane=video] i').style.width==='100%'",
        )
        test(
            "队列与全局等待",
            """q('[data-total=queued] strong').textContent==='8' && q('[data-total=running] strong').textContent==='3'
            && q('[data-total=wait] strong').innerText==='2 分 34 秒' && q('[data-total=limit] strong').textContent==='4'""",
        )
        test(
            "严重告警优先",
            "q('[data-alert-key]').dataset.alertKey.startsWith('run_timeout') && !!q('[data-goto-job=\"82\"]')",
        )
        test(
            "历史探测独立",
            """qa('[data-instance]').length===2 && q('[data-instance="11"]').innerText.includes('上次通过')
            && q('[data-instance="11"]').innerText.includes('待复查') && q('[data-instance="12"]').innerText.includes('连接失败')""",
        )
        test(
            "原币精度",
            """q('[data-fold=USD] strong').innerText==='$4.52' && q('[data-fold=CNY] strong').innerText==='¥183.270001'""",
        )
        test("账目口径", "qa('.run-bills b').map(e=>e.textContent).join(',')==='3,2,1'")
        test("后台缺口断线", "qa('[data-metric=cpu] .run-curve').length===2")
        test(
            "五分钟内峰值",
            "q('[data-metric=cpu] .run-amount span').textContent.includes('96%')",
        )
        c.eval("q('[data-span=\"60\"]').click()")
        test(
            "一分钟只看最近读数",
            "qa('[data-metric=cpu] .run-curve').length===1 && !q('[data-metric=cpu]').innerText.includes('96%')",
        )
        c.eval("""q('[data-span="300"]').click();const plot=q('[data-plot=cpu]');plot.focus();
                  plot.dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true}))""")
        test(
            "四图联动回看",
            """q('[data-inspect]').innerText.includes('回看') && q('[data-metric=cpu] strong').innerText==='48%'
              && q('[data-metric=memory] strong').innerText==='54%'""",
        )
        c.eval(
            "document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'End',bubbles:true}))"
        )
        test("回到最新", "q('[data-metric=cpu] strong').innerText==='43%'")
        c.eval(
            """q('[data-fold=CNY] summary').click();q('[data-fold=workers] summary').click()"""
        )
        test(
            "费用展开和任务进度",
            """q('[data-fold=CNY]').innerText.includes('158.270001') && q('[data-fold=workers]').innerText.includes('67%')
             && !q('[data-fold=workers]').innerText.includes('待命')""",
        )
        c.eval("scrollTo(0,document.documentElement.scrollHeight)")
        snap("展开明细")
        c.eval("q('[data-alert-key] button').focus();tickSample(60,'long')")
        test(
            "刷新保留焦点与展开",
            """document.activeElement===q('[data-alert-key] button')
            && q('[data-fold=CNY]').open && q('[data-fold=workers]').open && q('.run-bills b').textContent==='4'""",
        )
        c.eval("q('[data-fold=more-alerts] summary').click()")
        test("更多告警可展开", "visible(q('[data-fold=more-alerts] [data-alert-key]'))")
        test(
            "超长名称与转义",
            "!q('[data-instance] i') && q('[data-instance=\"12\"]').innerText.includes('<i>') && document.documentElement.scrollWidth<=innerWidth",
        )
        c.eval("""q('[data-mh-instance="12"]').focus();tickSample(61,'paused')""")
        test("刷新保留原实例焦点", """document.activeElement.dataset.mhInstance==='12'
             && !q('[data-instance="12"]').innerText.includes('<i>')""")
        test(
            "并发零值表示暂停",
            "q('.run-state').innerText.includes('暂停') && q('[data-total=limit] strong').textContent==='0'",
        )
        c.eval("tickSample(62,'noswap')")
        test(
            "未启用交换空间",
            "q('[data-metric=swap] strong').innerText==='—' && q('[data-metric=swap]').innerText.includes('未启用')",
        )
        c.eval("tickSample(63,'idle')")
        test(
            "空队列",
            "q('.run-state').innerText.includes('空闲') && q('[data-total=wait] strong').innerText==='—'",
        )
        c.eval("tickSample(64,'offline')")
        test(
            "离线保留积压",
            "q('.run-state').innerText.includes('离线') && q('[data-total=queued] strong').innerText==='8'",
        )
        c.eval("window.workerStamp=q('[data-read-time=workers]').dateTime;tickSample(65,'busy','/api/worker/status')")
        test("失败保留上次读取时间", """qa('[data-read-time=workers]').every(el=>
            el.dateTime===workerStamp && el.textContent.includes('上次'))""")
        test(
            "断线不冒充空闲",
            """q('[data-sample=workers]').dataset.error && !q('[data-alert-key]') &&
               q('[data-total=running] strong').textContent==='—' && !q('.run-page').innerText.includes('内部细节')""",
        )
        c.eval(
            "window.fault='';q('[data-sample=workers] [data-run-link=retry]').click()"
        )
        test("局部重读", "!!q('[data-job-status=queued]') && !q('[data-error]')")
        test("局部成功清除过期提示", """qa('[data-read-time=workers]').every(el=>!el.textContent.includes('上次'))""")
        assert c.eval(
            """(async()=>{for(let i=66;i<=126;i++)if(!await tickSample(i))return false;return true})()"""
        )
        test(
            "只留最近六十点",
            """q('[data-plot=cpu]').getAttribute('aria-valuemax')==='60'
             && qa('[data-metric=cpu] .run-curve').length===1""",
        )
        c.eval("tickSample(55)")
        test(
            "时间倒退不发布过期数据",
            "!!q('[data-sample=hardware][data-error]') && q('#run-time').textContent==='采样中断'",
        )
        c.eval("tickSample(127,'busy','/api/engines')")
        test(
            "云端不可读不影响曲线和费用",
            """!!q('[data-sample=engines][data-error]') && !!q('.run-curve') && !!q('[data-fold=USD]')""",
        )
        c.eval("tickSample(128,'busy','/api/jobs/costs')")
        test(
            "账本错误不误报免费",
            "!!q('[data-instance]') && !!q('[data-sample=cost][data-error]') && !q('.run-bills')",
        )
        c.eval("tickSample(129,'busy')")
        test("账本恢复", "!!q('.run-bills') && !q('[data-error]')")
        c.eval("""q('[data-mh-instance="12"]').focus();tickSample(130,'removed')""")
        test("实例移除回到管理入口", """!q('[data-instance="12"]')
            && document.activeElement===q('[data-run-link=instances]')""")
        test(
            "只读无探测",
            """!reads.some(([p,m])=>m!=='GET' && p!=='/api/context'||p.includes('/probe')) && !window.__errs.length""",
        )
        c.eval("q('[data-job-status=queued]').click()")
        test("告警定位等待清单", "q('#gen-status')?.value==='queued'", 6)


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
                run(copy)
            except AssertionError as failure:
                if failure.args[0][0] != expected:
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
        run(args.before, args.screenshots, bool(args.before))
