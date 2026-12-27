"""用临时库和 Chromium 检查空清单、慢响应、错误恢复及操作结果。无 Worker 或外部服务。"""

import argparse
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "status": (
        "js/api.js",
        "const detail = publicDetail(payload);",
        "const detail = text;",
        "代理页与校验信息",
    ),
    "slow": ("js/router.js", "  }, 350);", "  }, 3500);", "慢导航"),
    "empty": (
        "js/views/composition.js",
        "err ? '' : list.length ?",
        "list.length ?",
        "失败不显示空清单",
    ),
    "receipt": (
        "js/views/generate-profiles.js",
        "await reloadProfiles(`模板「${name}」已保存`);",
        "await reloadProfiles();",
        "保存与刷新分离",
    ),
    "timer": (
        "js/app.js",
        "el.addEventListener('focusin', () => toastPause(el));",
        "",
        "焦点暂停",
    ),
    "season": (
        "js/views/pipeline.js",
        "      btn.addEventListener('click', refresh);",
        "      if (currentSubTab('pipeline', TABS) !== 2) btn.addEventListener('click', refresh);",
        "整季重试",
    ),
    "height": ("css/app.css", "max-height:42vh;max-height:42dvh;", "", "短屏边界"),
}

PROBE = (
    bc.FORM_RECORDER
    + r"""
window.setup = async () => {
  const {renderView} = await import('/js/router.js');
  const {request} = await import('/js/api.js');
  const {run} = await import('/js/util.js');
  window.go = (id,sub=0) => renderView(id,{sub});
  window.pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
  window.note = (text,kind) => dispatchEvent(new CustomEvent('app:toast',{detail:{text,kind}}));
  window.clearNotes = async () => {qa('.toast-x').forEach(btn=>btn.click());await pause(315)};
  window.mode = '';
  window.writes = [];
  window.events = [];
  window.waits = [];
  const original=window.fetch;
  const proxy=()=>new Response('<!doctype html><html>FAULT-PAGE</html>',{status:503});
  window.fetch = async (url,opts={})=>{
    const path=new URL(url.url||url,location.href).pathname;
    const method=opts.method||'GET';
    if (path==='/feedback-probe') {
      if (mode==='abort') throw opts.signal.reason;
      if (mode==='offline') throw new TypeError('Failed to fetch');
      if (mode==='timeout') return new Promise((_,reject)=>opts.signal.addEventListener('abort',()=>reject(opts.signal.reason)));
      if (mode==='validation') return new Response(JSON.stringify({detail:[{loc:['body','name'],msg:'名称太长',input:'PRIVATE'}]}),{status:422});
      if (mode==='empty') return new Response(null,{status:204});
      if (mode==='json') return new Response('<html>internal</html>');
      if (mode==='forbidden') return new Response('{"detail":{"message":"角色无权修改"}}',{status:403});
      return proxy();
    }
    if (!path.startsWith('/api/')) return original(url,opts);
    events.push(method+' '+path);
    if (method!=='GET'&&path.startsWith('/api/jobs')) {
      writes.push(path); throw Error('禁止提交作业');
    }
    if (path.endsWith('/comfyui-workflow')) {
      if(mode==='drawer') return proxy();
      return new Response(JSON.stringify({workflow:{"1":{class_type:'CLIPTextEncode',inputs:{text:'灯下'}}}}));
    }
    if (path.endsWith('/job-reviews') && mode==='reviews') {
      return new Response(JSON.stringify([{job_id:99,capability:'image',capability_label:'关键帧',
        provider_code:'mock',model_code:'test',artifacts:[],counts:{},signatures:[],base_version:window.fileVersion}]));
    }
    if (path==='/api/generation-profiles') {
      if (method==='POST') {
        writes.push(path);
        if (mode==='reject') return new Response('{"detail":"模板名已存在，请换个名称。"}',{status:409});
        if (mode==='save') await new Promise(resolve=>waits.push(resolve));
      } else if (mode==='save'||mode==='list') return proxy();
      else if (mode==='late') return new Promise(resolve=>waits.push(()=>resolve(proxy())));
    }
    if (method==='GET' && path.endsWith('/reviews') && mode==='slow')
      await new Promise(resolve=>waits.push(resolve));
    if ((mode==='drawer' && /^\/api\/jobs\/\d+$/.test(path)) ||
        (mode==='all' && method==='GET' && !path.startsWith('/api/auth'))) return proxy();
    return original(url,opts);
  };
  window.probe = async () => {
    const read = async (name,method='GET',signal) => {
      mode=name;
      try {return await request('/feedback-probe',{method,signal},{timeoutMs:50})}
      catch(e){return [e.message,e.status,e.name,!!e.outcomeUnknown]}
    };
    const controller=new AbortController();controller.abort();
    const aborted=await read('abort','GET',controller.signal);
    const bad=await read('validation'), html=await read('html'), permission=await read('forbidden');
    const malformed=await read('json','POST'), offline=await read('offline'), timeout=await read('timeout','POST');
    const empty=await read('empty');
    mode='offline';await run('保存草稿',()=>request('/feedback-probe',{method:'POST'}));
    mode='';
    return [
      bad[0].includes('名称太长') && !/PRIVATE|object Object/.test(bad[0]) && bad[1]===422 &&
        html[1]===503 && !html[0].includes('FAULT-PAGE') && permission[0]==='角色无权修改',
      aborted[2]==='AbortError' && empty===null && offline[0].includes('连接') &&
        [malformed,timeout].every(e=>e[3]&&e[0].includes('核对')) &&
        q('.toast-item').innerText.includes('结果待确认') && !q('.toast-item').innerText.includes('失败')
    ];
  };
  window.hit = el=>{
    const b=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2));
  };
};
"""
)


def check(c, token, screens):
    from repositories.jobs import jobs

    pid = bc.api("/api/projects", token, "POST", {"name": "初夏短片"})["id"]
    bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "第一集"})
    jobs.create(
        {
            "project_id": pid,
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "test",
            "kind": "video_local",
            "capability": "video",
        }
    )
    failures = set()
    js = c.eval

    def wait(condition):
        assert bc.wait_for(c, f"Boolean({condition})"), (
            condition,
            js(
                "[location.hash,window.__errs,document.body.innerText.slice(0,220),window.events?.slice(-6)]"
            ),
        )

    def expect(value, name):
        if not value:
            failures.add(name)
            print("未通过", name, flush=True)

    def snap(label):
        bc.capture(c, screens, f"{theme}-{label}")

    for theme, width, height in [("day", 1280, 800), ("night", 390, 844)]:
        bc.viewport(c, width, height)
        init = c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source=f"localStorage.setItem('fv.theme','{theme}')",
        )
        c.cmd("Page.navigate", url=f"{bc.BASE}/?feedback={theme}#projects")
        wait(f"location.search==='?feedback={theme}' && window.q && q('#proj-sort')")
        c.cmd("Page.removeScriptToEvaluateOnNewDocument", identifier=init["identifier"])
        js("setup()")
        detail, outcome = js("probe()")
        expect(detail, "代理页与校验信息")
        expect(outcome, "断网与结果待确认")
        snap("offline")
        js("clearNotes()")
        js("mode='slow';window.pending=go('review');true")
        wait("waits.length===1")
        js("pause(460)")
        expect(js("q('.route-progress')?.innerText.includes('审核中心')"), "慢导航")
        snap("slow")
        js("waits.shift()();pending")
        expect(js("!q('.route-progress')"), "加载结束")
        js("mode='';go('projects')")
        js("mode='slow';window.pending=go('review');true")
        wait("waits.length===1")
        js("pause(400)")
        js("mode='';go('assets')")
        js("waits.shift()();pending")
        expect(
            js("!q('.route-progress') && document.body.dataset.view==='assets'"),
            "切页后清理",
        )
        for view, sub in (
            ("review", 0),
            ("review", 1),
            ("review", 2),
            ("system-config", 0),
            ("system-config", 1),
            ("agents", 0),
            ("pipeline", 0),
            ("pipeline", 2),
            ("composition", 0),
            ("models", 0),
        ):
            js(f"mode='all';go('{view}',{sub})")
            expect(
                js(
                    "!/还没有运行|还没有整季批次|还没有成片|暂无编排任务记录/.test(q('.view.on').innerText)"
                ),
                "失败不显示空清单",
            )
            if view == "agents":
                js("pause(180)")
                expect(
                    js("!q('[data-cg-account]')?.textContent.includes('正在读取')"),
                    "连接状态收尾",
                )
            if view == "review" and sub == 1:
                snap("review")
            if view == "composition":
                snap("composition")
            if not js("!!q('.view.on .err [data-retry]')"):
                expect(False, "读取可重试")
                continue
            js(
                "mode='';window.old=q('.view.on');q('.view.on .err [data-retry]').click()"
            )
            if not bc.wait_for(c, "!old.isConnected && !q('.view.on .empty.err')"):
                expect(
                    False, "整季重试" if view == "pipeline" and sub == 2 else "原页恢复"
                )
                continue
            expect(
                js(
                    f"document.body.dataset.view==='{view}' && !q('.view.on [data-page-retry]')"
                ),
                "原页恢复",
            )
        js("""mode='reviews';window.fileVersion='v1';go('review',1)""")
        wait("q('input[data-pick]')")
        js("q('input[data-pick]').click()")
        wait("q('#batch-review-note')")
        js("""q('#batch-review-note').value='先核对字幕';q('#batch-review-note').dispatchEvent(new Event('input'));
            mode='all';go('review',1)""")
        if js("!!q('.view.on .err [data-retry]')"):
            assert not js("!!q('[data-batch]')")
            js("mode='reviews';q('.view.on .err [data-retry]').click()")
            wait("q('input[data-pick]')")
            expect(
                js(
                    "q('input[data-pick]').checked && q('#batch-review-note')?.value==='先核对字幕'"
                ),
                "同版保留备注",
            )
            js("fileVersion='v2';go('review',1)")
            expect(
                js("!q('input[data-pick]').checked && !q('#batch-review-note')"),
                "换版清除选择",
            )
        else:
            expect(False, "同版保留备注")
        js("""(async()=>{
          mode='all';window.route=(await import('/js/router.js')).renderView;
          window.param=(await import('/js/navstate.js')).getParam;
          await route('delivery',{param:73});
        })()""")
        js("window.old=q('.view.on');q('.ship-desk [data-retry]').click()")
        wait("!old.isConnected")
        expect(js("Number(param('delivery'))===73"), "重读保留交付版本")
        js("mode='';go('generate')")
        wait("q('#gen-rows [data-open]')")
        js("mode='drawer';q('#gen-rows [data-open]').click()")
        wait("q('#gen-drawer-body .empty')")
        if js("!!q('#gen-drawer-body .err [data-retry]')"):
            js("mode='';q('#gen-drawer-body .err [data-retry]').click()")
            wait("q('#gen-drawer-body .kv-grid')")
            expect(
                js("!writes.length && !events.some(s=>s.includes('retry-preview'))"),
                "重读不提交",
            )
        else:
            expect(False, "详情恢复")
        js("""(async()=>{
          q('#gen-drawer-close').click();
          const {bindAssetJobDrawer}=await import('/js/views/asset-job-drawer.js');
          window.assetRoot=document.createElement('section');
          const job=q('#gen-rows [data-open]').dataset.open;
          assetRoot.innerHTML=`<div data-ad-gens-fold><button data-ad-job-open="${job}">详情</button></div>
            <div id="ad-job-drawer" hidden tabindex="-1"><button id="ad-job-drawer-close">关闭</button>
            <div id="ad-job-drawer-body"></div></div>`;
          document.body.append(assetRoot);
          bindAssetJobDrawer(assetRoot,()=>{});
          mode='drawer';q('[data-ad-job-open]').click();
        })()""")
        wait("q('#ad-job-drawer-body .empty')")
        if js("!!q('#ad-job-drawer-body .err [data-retry]')"):
            js("mode='';q('#ad-job-drawer-body .err [data-retry]').click()")
            wait("q('#ad-job-drawer-body .kv-grid')")
        else:
            expect(False, "资产详情恢复")
        js("""(async()=>{
          q('#ad-job-drawer-close').click();assetRoot.remove();mode='drawer';
          const {openComfyGraphModal}=await import('/js/comfyui-graph.js');
          await openComfyGraphModal({id:Number(q('#gen-rows [data-open]').dataset.open)});
        })()""")
        if js("!!q('[data-cg-modal-body] [data-retry]')"):
            js("mode='';q('[data-cg-modal-body] [data-retry]').click()")
            wait("q('[data-cg-modal-body] .cg-toolbar')")
        else:
            expect(False, "工作流恢复")
        expect(
            js("!writes.length && !events.some(s=>s.includes('retry-preview'))"),
            "重读不提交",
        )
        js("q('[data-cg-close]').click();mode='late';q('#gen-profiles').click()")
        wait("waits.length===1")
        js("q('#pf-close').click();mode='';q('#gen-profiles').click()")
        wait("!q('#pf-list .sk')")
        js("waits.shift()();pause(120)")
        expect(js("!q('#pf-list .empty.err')"), "过期失败")
        js("q('#pf-close').click();mode='list';q('#gen-profiles').click()")
        wait("q('#pf-list .empty')")
        js(
            f"q('#pf-name').value='角色预览-{theme}';q('#pf-params').value='{{\"steps\":4}}'"
        )
        snap("profiles")
        if js("!!q('#pf-list [data-retry]')"):
            js("mode='';q('#pf-list [data-retry]').click()")
            wait("!q('#pf-list .sk,#pf-list .err')")
            expect(
                js(
                    "q('#pf-name').value.startsWith('角色预览') && JSON.parse(q('#pf-params').value).steps===4"
                ),
                "列表重读保留草稿",
            )
        else:
            expect(False, "列表恢复")
        js("q('#pf-params').value='{';q('#pf-save').click()")
        expect(
            js(
                "document.activeElement===q('#pf-params') && q('#pf-params').getAttribute('aria-invalid')==='true' && !writes.length"
            ),
            "参数定位",
        )
        js("""q('#pf-params').value='{"steps":4}';q('#pf-params').dispatchEvent(new Event('input'));
           mode='reject';q('#pf-save').click()""")
        wait("q('#pf-error').textContent")
        expect(
            js(
                "q('#pf-name').value.startsWith('角色预览') && !q('#pf-save').disabled && q('#pf-error').textContent.includes('已存在')"
            ),
            "保存失败保留草稿",
        )
        # 不绑定模型的通用模板必须用空参数，真实保存入临时库，单独让后续 GET 返回 503。
        js("mode='save';q('#pf-params').value='{}';q('#pf-save').click()")
        wait("waits.length===1")
        expect(
            js(
                "q('#pf-save').disabled && q('#pf-save').getAttribute('aria-busy')==='true'"
            ),
            "保存防连击",
        )
        js("q('#pf-name').value='下一份草稿';waits.shift()();true")
        wait(
            "!q('#pf-save').disabled && (q('#pf-list .err')||q('#pf-error').textContent)"
        )
        expect(
            js(
                "q('#pf-list .err') && q('#pf-list').innerText.includes('已保存') && !q('#pf-error').textContent"
            ),
            "保存与刷新分离",
        )
        expect(js("q('#pf-name').value==='下一份草稿'"), "保留在途编辑")
        snap("receipt")
        if js("!!q('#pf-list .err [data-retry]')"):
            js("mode='';q('#pf-list [data-retry]').click()")
            wait("q('#pf-list [data-profile]')")
            expect(
                js(
                    f"q('#pf-list').innerText.includes('角色预览-{theme}') && writes.length===2"
                ),
                "重读不重复保存",
            )
        js("q('#pf-close').click();clearNotes()")
        js(
            "window.box=document.createElement('dialog');document.body.append(box);box.showModal();note('无法保存，请先核对模板名称。','err');pause(350)"
        )
        expect(js("hit(q('.toast-x'))"), "模态内可关闭")
        js("box.close();box.remove();pause(80)")
        expect(js("!!q('.toast-x') && hit(q('.toast-x'))"), "模态关闭后可操作")
        js("clearNotes()")
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        js("note('已保存','ok');q('.toast-x').focus()")
        assert js("document.activeElement===q('.toast-x')"), "关闭键无法聚焦"
        print(
            "焦点与计时",
            js(
                "[document.hasFocus(),document.activeElement.className,q('.toast-item').dataset.timer]"
            ),
            flush=True,
        )
        js("pause(3350)")
        expect(js("!!q('.toast-item:not(.toast-out)')"), "焦点暂停")
        js("document.activeElement.blur();clearNotes()")
        bc.viewport(c, 568, 320)
        js("""note('已保存','ok');note('当前仅部分可用','warn');note('清单已更新','info');
           note('无法读取记录。'+'很长的错误详情'.repeat(80),'err');
           note('无法读取记录。'+'很长的错误详情'.repeat(80),'err');pause(500)""")
        snap("stack")
        expect(
            js("""q('.toast-host').getBoundingClientRect().height<=innerHeight*.42+1 &&
            q('.toast-host').scrollWidth<=q('.toast-host').clientWidth &&
            hit(q('.tone-err .toast-x')) && q('.tone-err').dataset.count==='2'"""),
            "短屏边界",
        )
        js("clearNotes()")
        assert not js("window.__errs.length"), js("window.__errs")
        print(theme, sorted(failures), flush=True)
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutation", choices=MUTATIONS)
    group.add_argument("--frontend", type=Path)
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    ctx = bc.mutated_frontend(*change[:3]) if change else nullcontext(args.frontend)
    with (
        ctx as frontend,
        bc.isolated_browser(PROBE, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        result = check(c, token, args.screens)
    assert result == ({change[3]} if change else set()), result
    print("已拦截 " + change[3] if change else "双主题状态与恢复通过")
