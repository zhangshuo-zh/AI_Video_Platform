"""隔离 Chromium 验证生成中心批量重试。只创建两个空项目，队列和重试回执全部在浏览器内模拟。"""

import argparse
import os
from contextlib import closing
from pathlib import Path

os.environ.update(FASTVIDEO_TEST_SKIP_ENV="1", FASTVIDEO_AUTO_START_WORKER="0",
                  FASTVIDEO_ALLOW_MOCK="1", FASTVIDEO_PILOT_DESKTOP_PREPARATION="0")
import production_browser_check as bc


RECORDER = r"""
window.sent=[]; window.pending=[]; window.blocked=[];
const original=window.fetch;
window.fetch=async(input, options={})=>{
  const url=new URL(input.url||input,location.href);
  const method=options.method||input.method||'GET';
  if(url.origin!==location.origin) throw Error('禁止外部请求');
  if(url.pathname==='/api/jobs' && method==='GET'){
    const scope=Number(url.searchParams.get('project_id'));
    const jobs=[101,102,103,104].map((id,i)=>({
      id,project_id:i===1?2:window.thirdProject&&i===2?3:1,capability:'video',kind:'video_local',
      provider_code:'mock',model_code:'mock',status:'failed',retryable:true,
      retry_count:(window.settled && id===101) || (window.received && id===102) ? 1 : 0,
      execution_mode:i===3?'cloud':'local',prompt_preview:'隔离预览 '+id,
    })).filter(j=>!scope || j.project_id===scope);
    return Response.json(jobs,{headers:{'X-Total-Count':String(jobs.length)}});
  }
  const retry=url.pathname.match(/^\/api\/projects\/(\d+)\/jobs\/retry-failed$/);
  if(retry && method==='POST'){
    const ids=JSON.parse(options.body).job_ids;
    sent.push([Number(retry[1]),...ids]);
    return new Promise((resolve,reject)=>pending.push((receipt={retried_count:ids.length})=>{
        if(receipt===null) reject(new TypeError('Network connection lost'));
        else resolve(Response.json(receipt));
    }));
  }
  if(method!=='GET' && method!=='HEAD'){
    blocked.push([method,url.pathname]);throw Error('禁止写入');
  }
  return original(input,options);
};
"""

SETUP = """
(async()=>{
 const {store}=await import('/js/store.js');
 const {renderView}=await import('/js/router.js');
 const batch=await import('/js/views/generate-batch.js');
 const owner={user:store.user,permissions:store.permissions,roles:store.roles,pilots:store.pilots};
 Object.assign(window,{
   appStore:store, batch, owner, remount:()=>renderView('generate'),
   pick:id=>q('[data-select-job="'+id+'"]').click(),
   start:()=>q('#gen-batch-retry-btn').click(),
   accept:()=>q('[data-d-ok]').click(),
   nextReceipt:async()=>{
     pending.shift()();
     await new Promise(resolve=>setTimeout(resolve,0));
   },
 });
 return store.currentId===1 && store.can('job:submit') && store.can('job:read');
})()
"""


def exercise(c, token):
    for i in (1, 2):
        project = bc.api("/api/projects", token, "POST", {"name": f"批量验收 {i}"})
        assert project["id"] == i, "要求使用全新临时库"
    bc.api("/api/context", token, "PUT", {"project_id": 1, "episode_id": None})
    c.cmd("Page.navigate", url=bc.BASE + "/#generate")
    js = c.eval

    def wait(expr):
        result = bc.wait_for(c, expr, timeout=8)
        assert result is True, (expr, result, js("[sent,blocked,window.__errs]"))

    wait("qa('#gen-rows [data-job]').length===4")
    assert js(SETUP)
    selected = "q('[data-select-job=\"103\"]')?.checked && batch.selectedJobIds.size===1 && batch.selectedJobIds.get(103)===1"

    def prepare():
        wait("qa('#gen-rows [data-job]').length===4")
        js("""sent.length=0;
            if (!batch.batchSelectMode) q('#gen-batch-toggle').click();
            q('#gen-batch-clear-sel').click()""")
        wait("qa('[data-select-job]:enabled').length===3")
        js("pick(101); pick(102); start()")
        wait("visible(q('[data-d-ok]'))")

    def begin():
        prepare()
        js("accept()")
        wait("pending.length===1")
        assert js("sent") == [[1, 101]]

    def finish():
        js("nextReceipt()")
        wait("pending.length===1")
        assert js("sent") == [[1, 101], [2, 102]]
        js("nextReceipt()")
        wait("!q('#gen-batch-retry-btn').hasAttribute('aria-busy')")

    begin()
    js("q('[data-cq-status=failed]').click()")
    wait("q('[data-select-job=\"103\"]') && !batch.selectedJobIds.size")
    js("pick(103)")
    finish()
    wait(selected)
    print("PASS 状态筛选保留新选择，按确认时的两个项目分别提交", flush=True)

    begin()
    js("q('#gen-batch-clear-sel').click(); pick(103)")
    finish()
    wait(selected)
    print("PASS 同一筛选改选不被旧回执清空", flush=True)

    begin()
    js("window.settled=true; q('#gen-refresh').click()")
    wait("batch.selectedJobIds.size===1 && !batch.selectedJobIds.has(101)")
    finish()
    wait("q('#gen-batch-bar').hidden && !batch.batchSelectMode && !batch.selectedJobIds.size")
    js("window.settled=false; q('#gen-refresh').click()")
    print("PASS 轮询修剪首批完成行不会打断其余项目", flush=True)

    prepare()
    js("appStore.permissions=owner.permissions.filter(p=>p!=='job:submit');accept()")
    assert js("sent.length===0 && !pending.length")
    js("remount()")
    wait("qa('#gen-rows [data-job]').length===4 && !q('#gen-batch-toggle,[data-select-job]')")
    assert js("!batch.selectedJobIds.size && !batch.batchSelectMode")
    print("PASS 确认前撤销权限，禁止发送并清理批选", flush=True)

    for label, change in [
        ("重新挂载", "await remount();"),
        ("当前项目", "appStore.resetProject(2);"),
        ("项目筛选", "q('#gen-project').value='2'; q('#gen-project').dispatchEvent(new Event('change',{bubbles:true}));"),
        ("提交权限", "appStore.permissions=owner.permissions.filter(p=>p!=='job:submit');"),
        ("登录账号", "appStore.setSession({user:{id:990},permissions:['job:read','job:submit']});"),
    ]:
        js("appStore.resetProject(1); appStore.setSession(owner); remount()")
        wait("!!q('#gen-batch-toggle')")
        js("q('#gen-project').value=''; q('#gen-project').dispatchEvent(new Event('change',{bubbles:true}))")
        begin()
        js(f"(async()=>{{{change} await nextReceipt()}})()")
        assert js("sent") == [[1, 101]] and js("!pending.length"), label
        print(f"PASS {label}变化后停止旧批次的后续请求", flush=True)

    js("appStore.setSession({user:{id:991},permissions:['job:read']}); remount()")
    wait("qa('#gen-rows [data-job]').length===4 && !q('#gen-batch-toggle,[data-select-job]')")
    assert js("!batch.selectedJobIds.size && !batch.batchSelectMode && !blocked.length && !(window.__errs||[]).length")
    print("PASS 只读账号无批选入口，额外写入与页面异常均为零", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    args = parser.parse_args()
    with bc.isolated_browser(bc.FORM_RECORDER + RECORDER, frontend=args.frontend.resolve()) as (client, session), closing(client.s):
        exercise(client, session)
