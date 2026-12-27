"""成片详情轮询。真 Chromium、空库项目，固定详情回执和计时器，不发起合成。"""
import argparse
from contextlib import closing

import production_browser_check as bc

# 只控制详情的定时读取，路由加载、接口超时和其余页面定时器使用浏览器时钟。
# 模拟延迟响应有意不理会 AbortSignal，验证前端本身也能拒收旧版本。
INSTALL = r"""
(async (project, episode) => {
  const {renderView} = await import('/js/router.js');
  const request = window.fetch.bind(window);
  const schedule = window.setTimeout.bind(window);
  const cancel = window.clearTimeout.bind(window);
  const planned = new Map(), inflight = [];
  const listeners = new Set();
  for (const method of ['addEventListener', 'removeEventListener']) {
    const listen = document[method].bind(document);
    document[method] = (name, fn, options) => {
      if (name === 'visibilitychange' && fn.name === 'resume') {
        if (method === 'addEventListener') listeners.add(fn);
        else listeners.delete(fn);
      }
      return listen(name, fn, options);
    };
  }
  let key = 0, hidden = false;
  const row = (id, status='queued') => ({
    id, project_id:project, episode_id:episode, episode_seq:1, episode_title:'回放',
    version:id, status, status_label:status, params:{mode:'standard'}, timeline:{shots:[]},
    shot_count:0, audio_count:0, created_at:'2026-01-01'
  });
  window.setTimeout = (fn, ms, ...args) => {
    if (fn.name!=='resumeDetail') return schedule(fn,ms,...args);
    planned.set(--key, {ms, fire:()=>fn(...args)});
    return key;
  };
  window.clearTimeout = id => { if(!planned.delete(id)) cancel(id) };
  Object.defineProperty(document,'hidden',{get:()=>hidden, configurable:true});
  window.poll = {
    reads:[], planned, inflight, listeners,
    open:id=>renderView('composition',{project,episode,param:id,sub:0}),
    leave:()=>renderView('projects'),
    show(value) {
      hidden = !value;
      document.dispatchEvent(new Event('visibilitychange'));
    },
    tick() {
      const [id, timer]=planned.entries().next().value;
      planned.delete(id);
      timer.fire();
    },
    reply(id,status) {
      const index = inflight.findIndex(r=>r.id===id);
      if(index<0) throw Error('没有对应的待返回详情');
      const result=row(id,status);
      if(status==='other-episode') result.episode_id+=1;
      inflight.splice(index,1)[0].resolve(Response.json(result,{status:status==='offline'?503:200}));
      return new Promise(done=>schedule(done,0));
    },
    delay:()=>planned.size===1 && planned.values().next().value.ms,
    view:()=>q('#cp-detail-host [data-composition-id]')?.dataset
  };
  window.fetch = (input,opt={})=>{
    const path=new URL(input.url || input,location.href).pathname;
    if(path===`/api/projects/${project}/compositions`) return Promise.resolve(Response.json([row(41),row(42)]));
    const match=path.match(/^\/api\/compositions\/(41|42)$/);
    if(!match) return request(input,opt);
    return new Promise(resolve=>{
      const read={id:Number(match[1]),signal:opt.signal,resolve};
      poll.reads.push(read);
      inflight.push(read);
    });
  };
  return poll.open(41);
})
"""

MUTATIONS = {
    "fast": ("quickReads < 5", "quickReads < 4", "前五次快查各 600 毫秒"),
    "slow": ("quickReads < 5", "quickReads < 6", "第六次及其后回到 1800 毫秒"),
    "pause": ("if (!document.hidden) timer =", "timer =", "隐藏期间收到回执不再预约"),
    "wake": ("clearTimeout(timer);\n      resumeDetail();", "clearTimeout(timer);", "前台立即补读一次"),
    "overlap": ("if (!waiting || !present()", "if (!present()", "未收到回执时不重叠"),
    "late": ("if (!present() || !host.isConnected) return;\n        if (d.id",
             "if (d.id", "旧版本迟到不新增计时器"),
    "dispose": ("signal.addEventListener('abort', () => clearTimeout(timer), { once: true });",
                "", "卸载取消预约"),
    "listener": ("document.removeEventListener('visibilitychange', resume);", "", "换版移除原监听"),
}


def exercise(frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token), closing(c.s):
        project = bc.api("/api/projects", token, "POST", {"name": "轮询验证"})["id"]
        episode = bc.api(f"/api/projects/{project}/episodes", token, "POST", {"title": "回放"})["id"]
        bc.api("/api/context", token, "PUT", {"project_id": project, "episode_id": episode})
        c.cmd("Page.navigate", url=bc.BASE + "/#projects")
        assert bc.wait_for(c, "document.body?.dataset.view==='projects'"), "项目页"
        js = c.eval
        assert js(f"{INSTALL}({project},{episode})") is True
        assert js("poll.reads.length===1 && poll.inflight[0].id===41 && !poll.planned.size")
        assert js("poll.listeners.size===1")
        js("poll.reply(41,'queued')")
        assert js("poll.view()?.status==='queued'"), js("q('#cp-detail-host')?.innerText")
        for i, status in enumerate(("starting", "running", "running", "running", "running", "cancel_requested")):
            if i < 5:
                assert js("poll.delay()===600"), "前五次快查各 600 毫秒"
            else:
                assert js("poll.delay()===1800"), "第六次及其后回到 1800 毫秒"
            js("poll.tick()")
            assert js("poll.inflight.length===1 && !poll.planned.size"), "慢响应期间不重复预约"
            js(f"poll.reply(41,'{status}')")
            assert js(f"poll.view().status==='{status}' && poll.reads.length==={i+2}")
        assert js("poll.delay()===1800"), "长任务间隔稳定"
        print("通过 · 首次读取后 5 次 600 ms，转入 1800 ms，状态不变也能继续追踪", flush=True)

        js("poll.show(false)")
        assert js("!poll.planned.size && !poll.inflight.length"), "转入后台撤销预约"
        js("poll.show(true)")
        assert js("poll.reads.length===8 && poll.inflight.length===1 && !poll.planned.size"), "前台立即补读一次"
        js("poll.show(false);poll.show(true);poll.show(false)")
        assert js("poll.reads.length===8 && poll.inflight.length===1"), "未收到回执时不重叠"
        js("poll.reply(41,'running')")
        assert js("!poll.planned.size && !poll.inflight.length"), "隐藏期间收到回执不再预约"
        js("poll.show(true)")
        assert js("poll.reads.length===9 && poll.inflight.length===1")
        print("通过 · 后台暂停、前台唤醒、在途切换不并发、隐藏期间收回执", flush=True)

        assert js("poll.open(42)") is True
        assert js("poll.listeners.size===1"), "换版移除原监听"
        assert js("poll.inflight.length===2 && poll.inflight[0].signal.aborted && poll.inflight[1].id===42")
        js("poll.reply(41,'running')")
        assert js("!poll.planned.size && !poll.view() && poll.inflight.length===1"), "旧版本迟到不新增计时器"
        js("poll.reply(42,'offline')")
        assert js("visible(q('#cp-detail-host [data-retry]')) && !poll.planned.size")
        js("poll.show(false);poll.show(true)")
        assert js("poll.reads.length===10"), "503 不自动重试"
        js("q('#cp-detail-host [data-retry]').click();poll.reply(42,'other-episode')")
        assert js("visible(q('#cp-detail-host [data-retry]')) && !poll.planned.size && !poll.view()")
        js("q('#cp-detail-host [data-retry]').click();poll.reply(42,'succeeded')")
        js("poll.show(false);poll.show(true)")
        assert js("""poll.view()?.compositionId==='42' && poll.view().status==='succeeded'
            && poll.reads.length===12 && !poll.planned.size && !poll.inflight.length"""), "成功停查"
        print("通过 · 换版取消、迟到丢弃、503 手动重读、异集拦截和成功停查", flush=True)

        assert js("poll.open(41)") is True
        js("poll.reply(41,'running')")
        assert js("poll.delay()===600"), "新挂载重置快查预算"
        assert js("poll.leave()") is True
        assert js("poll.listeners.size===0"), "卸载移除全局监听"
        js("poll.show(false);poll.show(true)")
        assert js("!poll.planned.size && poll.reads.length===13 && !poll.inflight.length"), "卸载取消预约"
        assert not js("window.__errs"), js("window.__errs")
        print("通过 · 卸载清理与重新进入，页面异常为零", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        original, change, expected = MUTATIONS[args.mutation]
        target = "js/ui/visible-poll.js" if args.mutation == "listener" else "js/views/composition.js"
        with bc.mutated_frontend(target, original, change) as copy:
            try:
                exercise(copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("精确拦截", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
    else:
        exercise()
