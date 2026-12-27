"""真实视图 + 可控的模拟接口，验证编辑时序、项目切换和工作台入口。"""
from __future__ import annotations

import argparse
import base64
import json
import shutil
import time
from pathlib import Path

import _harness as H
from proto_cdp_check import CDP


MUTATIONS = {
    "summary": ("writing-summary.js", "edited || targetInput.value !== initial || ", "", "protectSummary"),
    "save": ("writing-editor.js", "if (changed()) return false;", "", "protectDuringSave"),
    "profiles": ("generate.js", "revision === profileRevision && pid === project.value", "true", "latestTemplates"),
    "billing": ("overview.js", "status: 'needs_attention'", "status: 'failed'", "billingFilter"),
}


def check(cdp: CDP, directory: Path | None) -> dict:
    cdp.eval("""(async()=>{
      document.body.innerHTML='<main style="margin:0;width:100%"><div id="view-root" style="padding:24px"></div></main>';
      const shell=new DOMParser().parseFromString(await (await fetch('/index.html')).text(),'text/html');
      document.body.prepend(shell.querySelector('symbol').parentElement);
      const sheet=document.createElement('link');
      sheet.rel='stylesheet';sheet.href='/css/app.css';
      await new Promise((resolve,reject)=>{sheet.onload=resolve;sheet.onerror=reject;document.head.append(sheet)});
      const {store}=await import('/js/store.js'),{api}=await import('/js/api.js');
      const {setSub}=await import('/js/navstate.js');
      const writing=(await import('/js/views/writing.js')).default;
      const root=document.querySelector('#view-root'),q=s=>root.querySelector(s);
      const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
      const wait=async fn=>{for(let i=0;i<200;i++){if(fn())return; await new Promise(r=>setTimeout(r,15))}
        throw Error('等待超时 '+fn)};
      const checks={};
      window.probe={store,api,root,q,tick,wait,checks};
      store.projects=[{id:1,name:'潮汐异动',status:'active'},{id:2,name:'云海之上',status:'active'}];
      store.currentId=1;store.currentEpisodeId=12;store.permissions=['doc:write','job:read','job:submit'];
      store.load=async()=>store;
      api.documents=async()=>[{id:71,title:'第一章 · 归潮',summary:'旧码头上的钟停在了十二点。',kind:'novel',
        episode_id:12,status:'draft',rel_path:'test.md',created_at:'2026-12-15',updated_at:'2026-12-15'}];
      api.docContent=async()=>({content:'听澜站在海边，等最后一班船。',version:'v1'});
      api.assets=async()=>[];api.lockDocument=async()=>({state:'ok'});
      api.episodes=async()=>[{id:12,title:'归潮',seq:1,status:'draft'}];
      setSub('writing',0);root.innerHTML=await writing.render();probe.dispose=writing.mount(root);
      const type=(el,text)=>{el.value=text;el.dispatchEvent(new Event('input',{bubbles:true}))};
      probe.type=type;
      const input=q('#doc-brief-summary-input'),ai=q('#doc-brief-summary-ai');
      const keys=[];let resolve;
      api.projectSummaryOptions=async()=>({execution_mode:'local',health_state:'ok'});
      api.projectSummarySubmit=async(pid,payload)=>{
        keys.push(payload.idempotency_key);
        if(keys.length===1)throw Error('模拟响应中断');
        return {job_id:keys.length};
      };
      api.projectSummaryJob=()=>new Promise(r=>resolve=r);
      q('#doc-brief-edit').click();ai.click();await tick();ai.click();
      await wait(()=>resolve);
      checks.stableSubmission=!!keys[0]&&keys[0]===keys[1];
      type(input,'海水退去后，听澜在旧码头捡到一枚逆行的怀表。');
      resolve({ready:true,summary:'潮水退去，沉入海底的钟楼重新浮出水面。'});
      await tick();
      checks.protectSummary=input.value.startsWith('海水退去') && !!q('.brief-suggestion');
    })()""")

    def capture(name):
        if directory:
            cdp.eval("document.fonts.ready.then(()=>true)")
            time.sleep(0.65)
            directory.mkdir(parents=True, exist_ok=True)
            raw = cdp.cmd("Page.captureScreenshot", format="png")["data"]
            (directory / f"{name}.png").write_bytes(base64.b64decode(raw))

    capture("writing")
    cdp.eval("""(async()=>{
      const {q,root,checks,api,store,tick,wait,type}=probe;
      const input=q('#doc-brief-summary-input'),ai=q('#doc-brief-summary-ai');
      q('[data-apply]')?.click();
      checks.applySuggestion=input.value.startsWith('潮水退去');
      let release,sent;
      api.patchDocument=(_,body)=>{sent=body;return new Promise(r=>release=r)};
      type(input,'第一版');q('#doc-brief-save').click();type(input,'第二版');
      type(q('#doc-brief-outro-input'),'新结尾');
      release({});await tick();
      checks.protectDuringSave=sent.summary==='第一版' && input.value==='第二版' &&
         q('#doc-brief-outro-input').value==='新结尾' && !q('#doc-brief-edit-area').hidden;
      if(q('#doc-brief-edit-area').hidden)q('#doc-brief-edit').click();
      let reply;
      api.projectSummaryJob=()=>new Promise(r=>reply=r);
      ai.click();await wait(()=>reply);
      q('#doc-brief-cancel').click();q('#doc-brief-edit').click();type(input,'重开后输入');
      reply({ready:true,summary:'不应回填'});await tick();
      checks.cancelSummary=input.value==='重开后输入'&&!q('.brief-suggestion');
      api.projectSummaryJob=async()=>({ready:true,summary:'正常回填'});
      ai.click();await wait(()=>!ai.disabled);
      checks.autoFill=input.value==='正常回填';
      q('#doc-brief-save').click();release({});await tick();
      checks.normalSave=q('#doc-brief-summary').textContent==='正常回填'&&q('#doc-brief-edit-area').hidden;
      probe.dispose?.();
      const generate=(await import('/js/views/generate.js')).default;
      window.EventSource=class {addEventListener(){}close(){}};
      api.jobs=async()=>({total:0,items:[]});api.jobCosts=async()=>null;store.readWorker=async()=>null;
      api.providerOptions=api.currentProviders=api.knowledgeAffixes=async()=>[];
      api.modelScenes=async()=>({items:[]});
      const pending=[];
      api.generationProfiles=id=>new Promise((resolve,reject)=>pending.push({id,reject,done:()=>resolve([
        {id:+id,name:id==='1'?'潮汐异动 · 远景':'云海之上 · 拂晓',project_id:+id,capability:'video'},
        {id:11,name:'电影宽幅',project_id:null,capability:'video'}])}));
      const generation=new AbortController();
      root.innerHTML=await generate.render({signal:generation.signal});
      const dispose=generate.mount(root,generation.signal);
      probe.dispose=()=>{generation.abort();dispose?.()};await tick();
      q('#gen-new').click();await tick();
      const project=q('#jm-project'),templates=q('#jm-template');
      const select=value=>{project.value=value;project.dispatchEvent(new Event('change',{bubbles:true}))};
      select('2');pending[1].done();await tick();pending[0].done();await tick();
      checks.latestTemplates=project.value==='2'&&templates.options[1]?.value==='2'&&templates.options[2]?.value==='11';
      select('1');checks.clearOld=templates.disabled && templates.options.length===1;
      pending[2].reject(Error('中断'));await tick();
      checks.retryVisible=!q('#jm-template-retry').hidden;
      q('#jm-template-retry').click();pending[3].done();await tick();
      checks.retrySuccess=templates.options[1]?.value==='1'&&!templates.disabled;
      select('2');select('1');pending[5].done();await tick();pending[4].done();await tick();
      checks.backToFirst=templates.options[1]?.value==='1';
      document.documentElement.dataset.theme='night';
    })()""")
    capture("generate")
    cdp.eval("""(async()=>{
      const {api,store,root,q,tick,checks,wait}=probe;
      probe.dispose?.();
      const overview=(await import('/js/views/overview.js')).default;
      let resolveWorker,called=0;
      store.worker={online:true,queue:{queued:2,running:1}};
      store.loadWorker=()=>new Promise(resolve=>resolveWorker=resolve);
      api.dashboard=async()=>{called++;return null};
      api.workbench=async()=>{called++;return {counts:{review_documents:1,review_artifacts:4,
        jobs_failed:2,needs_attention:1,signed_ready:12,runs_active:0}}};
      const limited=overview.render();resolveWorker();const restricted=await limited;
      const noReview=!restricted.includes('data-summary-card="review"');
      store.permissions.push('review:read','doc:read','project:read');
      called=0;
      const rendering=overview.render();await tick();checks.parallel=called===2;resolveWorker();
      root.innerHTML=await rendering;overview.mount(root);
      checks.moduleNav=!!q('button.mod[data-go="writing"]') && !!q('.mod-icon use[href="#ic-writing"]');
      checks.cards=noReview && root.querySelectorAll('.wb-card').length===5 && q('.wb-card b').textContent==='5';
      Array.from(root.querySelectorAll('.wb-card')).find(el=>el.textContent.includes('结果待核对')).click();
      const {renderView}=await import('/js/router.js');
      store.loadWorker=async()=>store.worker;
      await wait(()=>q('#gen-status'));
      checks.billingFilter=q('#gen-status').value==='needs_attention';
      await renderView('overview');
      q('.wb-card.bad').click();
      await wait(()=>q('#gen-status'));
      checks.failureFilter=q('#gen-status').value==='failed';
      await renderView('overview');
      document.documentElement.dataset.theme='day';
    })()""")
    capture("overview")
    cdp.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, mobile=True, deviceScaleFactor=1)
    result = cdp.eval("""(async()=>{
      document.documentElement.dataset.theme='night';
      const meta=document.createElement('meta');meta.name='viewport';meta.content='width=device-width,initial-scale=1';
      document.head.append(meta);await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      probe.checks.mobile=Array.from(probe.root.querySelectorAll('.wb-card')).every(el=>
          el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=390);
      return probe.checks;
    })()""")
    capture("overview-mobile")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutate", choices=MUTATIONS)
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    frontend = H.temp_dir("fv-workflow-state-") / "frontend"
    shutil.copytree(H.FRONTEND, frontend)
    (frontend / "probe.html").write_text('<!doctype html><meta charset="utf-8"><body></body>')
    if args.mutate:
        filename, old, new, expected = MUTATIONS[args.mutate]
        path = frontend / "js/views" / filename
        source = path.read_text()
        assert old in source
        path.write_text(source.replace(old, new, 1))
    port = H.free_port()
    server = H.serve_static(frontend, port)[0]
    debug = H.free_port()
    chrome = H.launch_chrome(debug, H.temp_dir("fv-workflow-state-"))
    try:
        cdp = CDP(H.wait_cdp(debug))
        cdp.cmd("Page.enable")
        cdp.cmd("Runtime.enable")
        cdp.cmd("Page.navigate", url=f"http://127.0.0.1:{port}/probe.html")
        time.sleep(0.35)
        checks = check(cdp, args.screens)
        print(json.dumps(checks, ensure_ascii=False))
        if args.mutate:
            assert checks.get(expected) is False, expected
            print("变异已验红", expected)
            return
        assert len(checks) == 18 and all(checks.values()), checks
        print(f"{len(checks)}/{len(checks)} 通过")
    finally:
        H.stop(chrome)
        server.shutdown()


if __name__ == "__main__":
    main()
