"""Browser regressions with mocked APIs. Mutation flags must fail assertions."""

import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness as H
from proto_cdp_check import CDP

# Mutation mode works on an isolated static copy, never on production source.
MUTATIONS = {
    "--mutate-worker-flight": ("js/store.js", "if (!workerRequest) {", "if (true) {"),
    "--mutate-watch": ("js/views/asset-generation-watch.js", "clearTimeout(timer);", ""),
    "--mutate-late-poll": ("js/views/asset-generation-watch.js", "!isActive() || !Array.isArray(nextGens)", "!Array.isArray(nextGens)"),
    "--mutate-batch": ("js/views/generate-batch.js", "await refresh();", ""),
    "--mutate-retries": ("js/util.js", "root.querySelectorAll('[data-retry]')", "[root.querySelector('[data-retry]')]"),
    "--mutate-drawer": ("js/views/asset-job-drawer.js", "openAdJobId !== jobId || ", ""),
    "--mutate-submit": ("js/views/generate-submit.js", "if (submitBusy) return;", ""),
    "--mutate-bytes": ("js/util.js", "toFixed(i ? 1 : 0)", "toFixed(0)"),
    "--mutate-comfy-cache": ("js/store.js", "window.localStorage.removeItem(key);", ""),
    "--mutate-fallback": ("js/store.js", "this.resetProject(next);", "this.currentId = next;"),
    "--mutate-cleanup": ("js/router.js", "if (owner.signal.aborted) fn();", "if (owner.signal.aborted) return;"),
    "--mutate-stream": ("js/views/pipeline.js", "signal?.addEventListener('abort', closeEs, { once: true });", ""),
    "--mutate-doc-create": ("js/views/writing-documents.js", "}, { btn });", "});"),
    "--mutate-manual-create": ("js/views/writing-draft.js", "}, { btn: saveBtn });", "});"),
    "--mutate-quote": ("js/views/writing-model-picker.js", "escapeHtml(m.provider)", "escapeHtml(m.model)"),
    "--mutate-ref-limit": ("js/views/writing-context-picker.js", "pickedSet.size >= 2", "pickedSet.size >= 3"),
    "--mutate-asset-auto": ("js/views/asset-detail-ai.js", "|| local[0];", "|| textOpts[0];"),
    "--mutate-asset-retry": ("js/views/asset-batch-draw.js", "textModel.execution_mode !== 'local' || ", ""),
    "--mutate-asset-translate": ("js/views/asset-detail-ai.js", " && slot.backend === 'local' && slot.provider === 'ollama'", ""),
    "--mutate-shot-retry": ("js/views/writing-shots.js", "bindRetryButtons(root, refresh);", ""),
    "--mutate-shot-dialog": ("js/views/writing-shot-editor.js", "shotModal.hidden = true;", "shotModal.hidden = false;"),
    "--mutate-readonly": ("js/views/writing-editor.js", "权限\">${escapeHtml(st.curLabel)}", "权限\">错误状态"),
    "--mutate-save": (
        "js/views/writing-editor.js",
        "setDirty(ta.value !== submitted);",
        "setDirty(false);",
    ),
    "--mutate-context": ("js/store.js", "if (seq !== contextSeq) return;", ""),
}
frontend = H.FRONTEND
for flag, (file, old, new) in MUTATIONS.items():
    if flag in sys.argv:
        frontend = H.temp_dir("fv-editor-mutation-") / "frontend"
        shutil.copytree(H.FRONTEND, frontend)
        source = frontend / file
        assert old in source.read_text()
        source.write_text(source.read_text().replace(old, new, 1))
port = H.free_port()
debug = H.free_port()
server = H.serve_static(frontend, port)[0]
chrome = H.launch_chrome(debug, H.temp_dir("fv-review-"))
try:
    c = CDP(H.wait_cdp(debug))
    c.cmd("Page.enable")
    c.cmd("Runtime.enable")
    c.cmd("Page.navigate", url=f"http://127.0.0.1:{port}/css/app.css")
    time.sleep(0.5)
    security = c.eval("""(async()=>{
 const keys=['avp.comfyui.cache.instances','avp.comfyui.cache.ckpt.1'];
 keys.forEach(k=>localStorage.setItem(k,'private'));
 const {store}=await import('/js/store.js'), {api}=await import('/js/api.js');
 const {loadComfyInstances:instances,loadComfyCheckpoints:models}=await import('/js/comfyui.js');
 const original={...api}, clean=()=>keys.every(k=>localStorage.getItem(k)===null);
 const login=(id,permissions)=>store.setSession({user:{id},permissions});
 let calls=0,resolveModels,rejectInstances;
 try {
   const purged=clean();
   api.comfyuiInstances=async()=>{calls++;return [{endpoint:'internal'}]};
   api.comfyuiCheckpoints=async()=>{calls++;return {ok:true,endpoint:'internal'}};
   login(1,['system:config']);
   const admin=(await instances())[0].endpoint==='internal' && (await models()).endpoint==='internal' && clean();
   api.comfyuiInstances=()=>new Promise((_,reject)=>rejectInstances=reject);
   api.comfyuiCheckpoints=()=>new Promise(resolve=>resolveModels=resolve);
   const a=instances({force:true}), b=models({force:true});
   store.clearSession();login(2,[]);
   rejectInstances(Error('offline'));resolveModels({ok:true,endpoint:'internal'});
   const late=!(await a).length && !(await b).ok;
   const viewer=!(await instances()).length && !(await models()).ok && calls===2;
   login(3,['job:submit']);
   api.comfyuiInstances=async()=>[{endpoint:''}];
   api.comfyuiCheckpoints=async()=>({ok:true,checkpoints:['model']});
   const editor=(await instances())[0].endpoint==='' && (await models()).checkpoints[0]==='model' && clean();
   return {purged,admin,late,viewer,editor};
 } finally {Object.assign(api,original);store.clearSession()}
})()""")
    print(json.dumps(security, ensure_ascii=False))
    assert len(security) == 5 and all(security.values()), security
    worker = c.eval("""(async () => {
      const { store } = await import('/js/store.js');
      const { api } = await import('/js/api.js');
      const original = api.workerStatus;
      const requests = [];
      api.workerStatus = ({ signal }) => new Promise((resolve, reject) => {
        requests.push({ signal, resolve, reject });
      });
      try {
        const controller = new AbortController();
        const first = store.readWorker({ signal: controller.signal }).catch(err => err.name);
        const second = store.loadWorker();
        await Promise.resolve();
        const shared = requests.length === 1;
        controller.abort();
        const otherReaderSurvives = !requests[0].signal.aborted && await first === 'AbortError';
        requests.forEach(request => request.resolve({ online: true }));
        await second;
        const beforeReuse = requests.length;
        const cached = store.readWorker({ maxAge: 3000 });
        await Promise.resolve();
        const shellReusesFresh = requests.length === beforeReuse;
        requests.at(-1).resolve({ online: true });
        await cached;
        const only = new AbortController();
        const abandoned = store.readWorker({ signal: only.signal }).catch(err => err.name);
        await Promise.resolve();
        only.abort();
        const lastReaderCancels = requests.at(-1).signal.aborted && await abandoned === 'AbortError';
        requests.at(-1).resolve({ online: false });

        const old = store.loadWorker();
        await Promise.resolve();
        store.setSession({ user: { id: 2 }, permissions: [] });
        requests.at(-1).resolve({ online: true });
        await old;
        const sessionIsolated = store.worker === null;
        return { shared, otherReaderSurvives, shellReusesFresh, lastReaderCancels, sessionIsolated };
      } finally {
        api.workerStatus = original;
        store.clearSession();
      }
    })()""")
    print(json.dumps(worker))
    assert len(worker) == 5 and all(worker.values()), worker
    modules = c.eval("""(async()=>{
 const {api}=await import('/js/api.js'), {store}=await import('/js/store.js');
 const {fmtBytes,duration,stamp,bindRetryButtons,errorBox}=await import('/js/util.js');
 const {watchAssetGenerations}=await import('/js/views/asset-generation-watch.js');
 const {bindAssetJobDrawer}=await import('/js/views/asset-job-drawer.js');
 const batch=await import('/js/views/generate-batch.js');
 const {createJobSubmit}=await import('/js/views/generate-submit.js');
 const old={...api}, tick=()=>new Promise(r=>setTimeout(r,0));
 const root=document.createElement('main'); document.body.append(root);
 const find=s=>root.querySelector(s), checks={};
 try {
   store.setSession({user:{id:7},permissions:['job:submit','job:read']});
   checks.format=[null,0,512,1536,1572864,1610612736].map(fmtBytes).join('|')==='—|0 B|512 B|1.5 KB|1.5 MB|1.5 GB'
     && duration(119999)==='2 分 0 秒' && stamp('2026-01-01 12:23:45')==='2026-01-01 12:23';
   root.innerHTML=errorBox('A',Error('one'))+errorBox('B',Error('two'));
   let retries=0; bindRetryButtons(root,()=>retries++);
   root.querySelectorAll('[data-retry]').forEach(btn=>btn.click());
   checks.retryAll=retries===2;
   root.innerHTML='<div data-ad-gens-fold><button data-ad-job-open="7">7</button><button data-ad-job-open="8">8</button></div>'
     +'<div id="ad-job-drawer" hidden><button id="ad-job-drawer-close"></button><div id="ad-job-drawer-body"></div></div>';
   let finishOld;
   api.job=id=>id===7?new Promise(r=>finishOld=r):Promise.resolve({id,status:'failed',prompt_snapshot:'latest'});
   api.jobArtifacts=async()=>({items:[]});api.jobDiagnosis=async()=>null;
   bindAssetJobDrawer(root,()=>{});
   find('[data-ad-job-open="7"]').click();find('[data-ad-job-open="8"]').click();
   await tick();finishOld({id:7,status:'running',prompt_snapshot:'stale'});await tick();
   const body=find('#ad-job-drawer-body').textContent;
   find('#ad-job-drawer-close').click();
   checks.drawer=body.includes('latest')&&!body.includes('stale')&&find('#ad-job-drawer').hidden;
   const originalTimer=window.setTimeout, originalClear=window.clearTimeout;
   let pending=null, active=true, finish, painted=0;
   const opts={root,projectId:1,a:{id:3},cache:{gens:[{job_id:1,status:'running'}]},
     isActive:()=>active,pendingJobs:()=>[],renderRecentGensMarkup:()=>{painted++;return 'new'}};
   try {
     window.setTimeout=(fn,ms)=>{if(ms!==2500)return originalTimer(fn,ms);pending=fn;return -5};
     window.clearTimeout=id=>{if(id===-5)pending=null;else originalClear(id)};
     let stop=watchAssetGenerations(opts);
     const scheduled=!!pending;active=false;stop();await Promise.resolve();
     checks.timer=scheduled&&!pending;
     active=true;api.assetGenerations=()=>new Promise(r=>finish=r);
     stop=watchAssetGenerations(opts);pending();await Promise.resolve();
     active=false;stop();finish([{job_id:1,status:'succeeded'}]);await Promise.resolve();
     checks.latePoll=painted===0 && opts.cache.gens[0].status==='running';
   } finally {window.setTimeout=originalTimer;window.clearTimeout=originalClear}
   root.innerHTML='<button id="gen-batch-toggle"></button><button id="gen-batch-select-shown"></button>'
     +'<button id="gen-batch-retry-btn"></button><div id="gen-batch-receipt" role="alert">上次中断</div>'
     +'<div id="rows"><input type="checkbox" data-select-job="9">'
     +'<input type="checkbox" data-select-job="10"><input type="checkbox" data-select-job="11"></div>';
   let refreshed=0, sent;
   api.retryFailedJobs=async(pid,body)=>{sent=[pid,...body.job_ids];return {retried_count:1}};
   batch.bindJobBatch({root,rows:find('#rows'),state:{jobs:[
       {id:9,project_id:4,status:'failed',execution_mode:'local',retryable:true},
       {id:10,project_id:4,status:'failed',execution_mode:'cloud'},
       {id:11,project_id:4,status:'needs_attention',execution_mode:'local'}]},
     paint:()=>batch.syncBatchBar(root),refresh:async()=>refreshed++});
   find('#gen-batch-toggle').click();find('#gen-batch-select-shown').click();
   find('#gen-batch-retry-btn').click();document.querySelector('[data-d-ok]').click();await tick();
   const receipt=find('#gen-batch-receipt');
   checks.batch=sent?.join(',')==='4,9' && refreshed===1 && !batch.batchSelectMode && !batch.selectedJobIds.size
     && receipt.hidden && !receipt.childNodes.length;
   root.innerHTML='<button id="jm-submit"></button><div id="jm-error"></div><input id="jm-project" value="4">'
      +'<input id="jm-capability" value="text"><input id="jm-mode" value="default"><input id="jm-prompt" value="test">';
   let release, submitted=0, prechecks=0;
   api.precheckShot=()=>{prechecks++;return new Promise(r=>release=r)};
   api.submitJob=async()=>{submitted++;return {id:1}};
   const nop=()=>{};
   const submit=createJobSubmit({root,readParams:()=>({}),context:()=>({linked:{shotId:1}}),
       isCloud:()=>false,alive:()=>true,clearDraft:nop,closeJobModal:nop,paintDrafts:nop,refresh:nop,openDrawer:nop});
   const first=submit.submitJob();void submit.submitJob();
   const guarded=submit.busy() && find('#jm-submit').disabled && prechecks===1;
   if(prechecks===1){release({items:[]});await first}
   checks.doubleSubmit=guarded && submitted===1 && !submit.busy() && !find('#jm-submit').disabled;
   return checks;
 } finally {root.remove();store.clearSession();Object.assign(api,old)}
})()""")
    print(json.dumps(modules, ensure_ascii=False))
    assert len(modules) == 7 and all(modules.values()), modules
    lifecycle = c.eval("""(async()=>{
 const {store}=await import('/js/store.js');
 const {api}=await import('/js/api.js');
 const {renderView}=await import('/js/router.js');
 const {loadView}=await import('/js/views/index.js');
 const original={...api}, projects=await loadView('projects'), pipeline=await loadView('pipeline');
 const oldProjects={...projects}, oldRender=pipeline.render, oldSource=window.EventSource;
 const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
 try {
   const a={id:1,status:'active'}, b={id:2,status:'active'};
   api.projects=async()=>[a,b];
   await store.load();
   store.episodes=[{id:10}]; store.currentEpisodeId=10;
   await store.load();
   const same=store.currentEpisode?.id===10;
   let resolveOld,rejectOld,resolveContext;
   api.episodes=()=>new Promise(resolve=>resolveOld=resolve);
   api.context=()=>new Promise(resolve=>resolveContext=resolve);
   api.setContext=()=>new Promise((_,reject)=>rejectOld=reject);
   const oldEpisodes=store.loadEpisodes(1);
   await store.selectEpisode(11); await tick();
   api.projects=async()=>[{...a,status:'archived'},b];
   await store.load();
   const fallback=store.currentId===2 && !store.episodes.length && store.currentEpisodeId===null;
   resolveOld([{id:10}]); rejectOld(Error('late')); await oldEpisodes; await tick();
   const stale=store.currentId===2 && !store.episodes.length && store.currentEpisodeId===null;
   const context=store.loadContext();
   store.episodes=[{id:20}]; store.currentEpisodeId=20;
   api.projects=async()=>[]; await store.load();
   resolveContext({project_id:2,episode_id:20}); await context;
   const empty=store.currentId===null && !store.episodes.length && store.currentEpisodeId===null;
   api.projects=async()=>[b]; await store.load();
   document.body.innerHTML='<div id="view-root"></div>';
   const streams=[];
   window.EventSource=class extends EventTarget {
     constructor(){super();this.closed=0;streams.push(this)}
     close(){this.closed++}
   };
   let finish,late=0,sync=0;
   store.permissions=['job:read'];
   projects.render=async()=>'<section>projects</section>';
   projects.mount=()=>new Promise(resolve=>finish=()=>resolve(()=>late++));
   pipeline.render=async()=>'<section><span id="pl-sse-badge"></span></section>';
   await renderView('projects');
   await renderView('pipeline');
   finish(); await tick();
   const lateCleanup=late===1 && streams[0].closed===0;
   // 让真实产线 mount 等在详情请求，换页后不能等下一次 SSE 才关连接。
   pipeline.render=async()=>'<section><span id="pl-sse-badge"></span><button data-open-run="42"></button></section>';
   await renderView('pipeline');
   document.querySelector('[data-open-run]').click();
   let resolveDetail;
   api.pipelineRun=()=>new Promise(resolve=>resolveDetail=resolve);
   pipeline.render=async()=>'<section><span id="pl-sse-badge"></span><div id="pl-detail-host"></div></section>';
   await renderView('pipeline');
   pipeline.render=async()=>'<section><span id="pl-sse-badge"></span></section>';
   await renderView('pipeline');
   const streamClosed=streams.length===4 && streams.slice(0,3).every(es=>es.closed===1);
   resolveDetail({}); await tick();
   streams[2].dispatchEvent(new Event('open'));
   const isolated=streams[3].closed===0;
   projects.mount=()=>()=>sync++;
   await renderView('projects'); await renderView('projects');
   return {same,fallback,stale,empty,lateCleanup,streamClosed,isolated,
           syncCleanup:sync===1 && streams[3].closed===1};
 } finally {
   Object.assign(api,original);Object.assign(projects,oldProjects);
   pipeline.render=oldRender;window.EventSource=oldSource;
 }
})()""")
    print(json.dumps(lifecycle, ensure_ascii=False))
    assert len(lifecycle) == 8 and all(lifecycle.values()), lifecycle
    result = c.eval("""(async()=>{
 const {store}=await import('/js/store.js'); const {api}=await import('/js/api.js');
 let rejectFirst; let count=0; api.setContext=()=>++count===1?new Promise((_,r)=>rejectFirst=r):Promise.resolve({});
 store.currentId=1;store.currentEpisodeId=10;store.selectEpisode(11);store.selectEpisode(12);await new Promise(r=>setTimeout(r,0));rejectFirst(new Error('late failure'));await new Promise(r=>setTimeout(r,0));
 const episodeRace={expected:12,actual:store.currentEpisodeId};
 const {setSub}=await import('/js/navstate.js');const writing=(await import('/js/views/writing.js')).default;
 store.projects=[{id:1,name:'Test',status:'active'}];store.currentId=1;store.permissions=['doc:write'];
 api.documents=async()=>[{id:21,title:'Test',status:'draft',rel_path:'test.md'}];api.docContent=async()=>({content:'old',version:'v1'});api.lockDocument=async()=>({state:'ok'});store.load=async()=>store;
 store.permissions=[];setSub('writing',0);
 const viewer=document.createElement('div');
 viewer.innerHTML=await writing.render();
 const readonly=viewer.querySelector('#doc-text')?.readOnly && !viewer.querySelector('#doc-save')
   && viewer.querySelector('[title="只读角色没有编辑文档的权限"]')?.textContent==='草稿';
 store.permissions=['doc:write'];
 document.body.innerHTML='<div id="view-root"></div>';const root=document.querySelector('#view-root');root.innerHTML=await writing.render();writing.mount(root);
 const ta=root.querySelector('#doc-text');ta.value='submitted';ta.dispatchEvent(new Event('input'));
 let resolveSave;let sent;api.saveDocContent=(_id,text)=>{sent=text;return new Promise(r=>resolveSave=r)};
 root.querySelector('#doc-save').click();ta.value='typed while saving';ta.dispatchEvent(new Event('input'));resolveSave({version:'v2',changed:true,updated_at:'now',git_commit:'abc'});await new Promise(r=>setTimeout(r,0));
 const saveRace={sent,current:ta.value,status:root.querySelector('#doc-dirty').textContent};
 const switchAttempt=store.select(2);await new Promise(r=>setTimeout(r,0));document.querySelector('[data-cancel]')?.click();await switchAttempt;
 const projectProtected=store.currentId===1&&ta.value==='typed while saving';
 api.documents=async()=>[{id:22,title:'Other',status:'draft',rel_path:'other.md'}];api.docContent=async()=>({content:'other document',version:'v1'});await writing.render();
 const {submissionIdentity}=await import('/js/submission.js');const identity=submissionIdentity();
 const first=identity.key({prompt:'one'});const retry=identity.key({prompt:'one'});const changed=identity.key({prompt:'two'});
 const {setEditSession,guardEdit}=await import('/js/edit-session.js');let unsaved=true;
 setEditSession({dirty:()=>unsaved,matches:()=>false,save:async()=>{unsaved=false;},discard:()=>{unsaved=false;}});
 const cancelled=guardEdit({});document.querySelector('[data-cancel]').click();const cancelledResult=await cancelled;
 const saved=guardEdit({});document.querySelector('[data-save]').click();const savedResult=await saved;
 return {readonly,episodeRace,saveRace,stableKey:first===retry,changedKey:first!==changed,projectProtected,cancelProtected:!cancelledResult,saveLeaves:savedResult&&!unsaved};
})()""")
    print(json.dumps(result, ensure_ascii=False))
    assert result["readonly"], "只读用户应看到文档状态与只读正文"
    assert result["episodeRace"]["actual"] == 12
    assert result["saveRace"]["status"] == "未保存"
    assert all(
        result[k]
        for k in [
            "stableKey",
            "changedKey",
            "cancelProtected",
            "saveLeaves",
            "projectProtected",
        ]
    )
    writing_checks = c.eval("""(async()=>{
 const {store}=await import('/js/store.js'),{api}=await import('/js/api.js');
 const {setSub}=await import('/js/navstate.js');
 const writing=(await import('/js/views/writing.js')).default;
 const root=document.querySelector('#view-root'), q=s=>root.querySelector(s);
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const docs=[71,72,73,74].map(id=>({id,title:'文档'+id,kind:'novel',status:'draft',rel_path:id+'.md'}));
 const models=['local','cloud'].map((mode,i)=>({model:'m'+i,provider:'p'+i,execution_mode:mode,
   health_state:'ok',health_detail:'正常',unit:'million_token',unit_price_micros:8000000,currency:'CNY'}));
 const calls={};
 const quote=(scope,params={})=>{
   calls[scope]=params;
   return {...models[params.model==='m1'?1:0],available_models:models,estimated_quantity:0.01,
     max_tokens:1000,chars:5,context_chars:12,doc_title:'文档',source:'模拟价目',
     available_assets:[{id:501,name:'蓝桥',kind:'scene'}]};
 };
 api.documents=async()=>docs;
 api.docContent=async()=>({content:'测试稿件。',version:'v1'});
 api.assets=async()=>[];
 api.episodes=async()=>[{id:12,title:'第一集',seq:1,status:'draft'}];
 api.docAiOptions=async(id,p)=>quote('ai',p);
 api.projectDraftOptions=async(id,p)=>quote('nd',p);
 api.extractOptions=async(pid,did,p)=>quote('ex',p);
 store.currentId=1;store.currentEpisodeId=12;store.permissions=['doc:write'];
 setSub('writing',0);
 root.innerHTML=await writing.render();const dispose=writing.mount(root);
 const checks={};
 for(const [scope,open,close] of [['ai','#doc-ai','#ai-cancel'],['nd','[data-tree-ep-add="12"]','#nd-ai-cancel'],
                                 ['ex','#doc-extract','#ex-close']]){
   q(open).click();await tick();
   if(scope!=='ex'){
     q('[data-'+scope+'-asset="501"]').click();await tick();
     const refs='[data-'+scope+'-ref-doc]';
     while(root.querySelectorAll(refs+':checked').length<2){
       const choice=q(refs+':not(:checked):enabled');
       if(!choice)break;
       const prev=root.querySelectorAll(refs+':checked').length;
       choice.click();await tick();
       if(root.querySelectorAll(refs+':checked').length<=prev)break;
     }
     checks[scope+'Limit']=!!q(refs+':disabled') && !q(refs+':checked:disabled');
   }
   const input=q('#'+scope+'-instruction');
   input.value='保留要求';input.dispatchEvent(new Event('input'));
   const price=q('#'+scope+'-price');
   const wasFree=price.innerText.includes('免费');
   price.querySelector('details').open=true;
   q('[data-'+scope+'-model="m1"]').click();await tick();
   const p=calls[scope];
   checks[scope+'Quote']=wasFree && p.model==='m1' && p.provider==='p1' &&
     price.querySelector('details').open && price.textContent.includes('模拟价目')
     && q('#'+scope+'-instruction').value==='保留要求'
     && !!q('[data-'+scope+'-model="m1"][aria-pressed=true]')
     && (scope==='ex'||(p.asset_ids.join()==='501'&&p.ref_doc_ids.length===2));
   q(close).click();
 }
 const checkCreate = async (btn) => {
   let release, requests=0;
   const pending=new Promise(resolve=>{release=resolve});
   api.createDocument=()=>{requests++;return pending};
   btn.click();btn.click();
   const locked=btn.disabled && btn.getAttribute('aria-busy')==='true';
   release(null);await tick();
   return locked && requests===1 && !btn.disabled && !btn.hasAttribute('aria-busy');
 };
 checks.quickCreate=await checkCreate(q('[data-quick-shared-doc]'));
 q('[data-tree-ep-add=""]').click();
 q('#nd-title').value='手动稿';
 checks.manualCreate=await checkCreate(q('#nd-save'));
 q('#nd-cancel').click();
 dispose?.();
 setSub('writing',2);
 store.permissions=['doc:write','asset:read'];
 api.shots=api.assets=async()=>{throw new Error('模拟加载失败')};
 root.innerHTML=await writing.render();writing.mount(root);
 let count=0;
 const onRetry=()=>count++;
 window.addEventListener('app:refresh',onRetry);
 const retries=root.querySelectorAll('[data-retry]');
 retries.forEach(b=>b.click());
 window.removeEventListener('app:refresh',onRetry);
 // 摘要随镜头一起加载，镜头与资产各提供一次重试。
 checks.shotRetries=retries.length===2 && count===2;
 api.assets=api.shots=api.episodeAssetPresets=async()=>[];
 root.innerHTML=await writing.render();writing.mount(root);
 q('#shot-new-empty').click();await tick();
 const opened=!q('#shot-modal').hidden;
 q('#sm-cancel').click();
 checks.shotDialog=opened && q('#shot-modal').hidden;
 return checks;
})()""")
    print(json.dumps(writing_checks, ensure_ascii=False))
    assert len(writing_checks) == 9 and all(writing_checks.values()), writing_checks
    model_checks = c.eval("""(async()=>{
 const {api}=await import('/js/api.js');
 const {textModelOptions}=await import('/js/views/asset-detail-models.js');
 const {bindAssetAiEditor}=await import('/js/views/asset-detail-ai.js');
 const original={...api}, delay=window.setTimeout;
 const root=document.createElement('div'),q=s=>root.querySelector(s);
 const tick=()=>new Promise(r=>setTimeout(r,0));
 const cloud={capability:'text',backend:'cloud',provider:'chatgpt',model:'cloud',health_state:'ok'};
 const local={capability:'text',backend:'local',provider:'ollama',model:'local',health_state:'ok'};
 document.body.append(root);
 try {
   root.innerHTML=`<select id="ad-ai-model">${textModelOptions([])}</select>
     <button id="ad-rand-btn"></button><button id="ad-ai-refine"></button>
     <input id="ad-prompt" value="青衣"><span id="ad-ai-status"></span>
     <input id="ad-prompt-en"><button id="ad-ai-translate"></button>`;
   let calls=0,body;
   api.assetRandomCharacter=async(pid,data)=>{body=data;throw Error('模拟离线')};
   api.providerOptions=async()=>[cloud];
   api.assetRefinePrompt=api.assetGenerationSubmit=async()=>{calls++;throw Error('不应提交云端')};
   bindAssetAiEditor({root,a:{kind:'character'},currentKind:()=>'character',
     form:{recordFormSnapshot(){},onBasicFieldsChanged(){}}});
   const select=q('#ad-ai-model');
   q('#ad-rand-btn').click();await tick();
   const localAuto=select.textContent.includes('不会转云端') && body.execution_mode==='auto' && !body.provider_code;
   q('#ad-ai-refine').click();await tick();
   const noCloud=!calls && q('#ad-ai-status').textContent.includes('暂无可用的本地');
   document.querySelector('.modal:not([hidden]) [data-d-cancel]')?.click();await tick();
   calls=0;select.innerHTML=textModelOptions([cloud,local]);
   q('#ad-ai-refine').click();await tick();
   const staleSelection=select.value==='local|ollama|local' && !calls &&
     q('#ad-ai-status').textContent.includes('已不可用');
   const checks={localAuto,noCloud,staleSelection};
   // 缩短批次重试与队列轮询间隔，保留两轮事件处理与用户切换模型的时序。
   window.setTimeout=(fn,ms,...args)=>delay(fn,ms===1200 ? 0 : ms,...args);
   const paid={...cloud,provider:'gemini',model:'paid'};
   const sent=[],submit=[];
   const confirmButton=attr=>document.querySelector('.modal:not([hidden]) [data-d-'+attr+']');
   api.providerOptions=async()=>[local,paid];
   api.assetGenerationSubmit=async(pid,data)=>{submit.push(data);return {job_id:7}};
   api.assetGeneration=async()=>({status:'succeeded',fields:{consistency_prompt:'青衣旅人'}});
   api.assetTranslatePrompt=async(pid,data)=>{sent.push(data);return {}};
   select.innerHTML=textModelOptions([local,paid]);
   q('#ad-ai-refine').click();await tick();
   select.value='cloud|gemini|paid';await tick();await tick();
   checks.localSnapshot=submit[0]?.execution_mode==='local' && sent.length===1 &&
     sent[0].execution_mode==='local' && sent[0].model_code==='local';
   sent.length=0;
   q('#ad-ai-translate').click();await tick();
   const guarded=!!confirmButton('cancel') && !sent.length;
   confirmButton('cancel')?.click();await tick();
   checks.cloudCancel=guarded && !sent.length;
   sent.length=0;
   q('#ad-ai-translate').click();await tick();
   const awaitingConfirmation=!!confirmButton('ok') && !sent.length;
   confirmButton('ok')?.click();await tick();
   checks.cloudConfirm=awaitingConfirmation && sent.length===1 && sent[0].execution_mode==='cloud' && sent[0].model_code==='paid';
   sent.length=0;
   q('#ad-ai-refine').click();await tick();
   confirmButton('ok')?.click();await tick();await tick();
   checks.cloudNoAuto=submit[1]?.execution_mode==='cloud' && !sent.length;
   const {openBatchDrawDialog}=await import('/js/views/asset-batch-draw.js');
   const batch=async(model)=>{
     let attempts=0;
     api.providerOptions=async()=>[model,{...local,capability:'image',provider:'mock',model:'fixture'}];
     api.assetRandomCharacter=async()=>{attempts++;throw Object.assign(Error('模拟超时'),{status:504})};
     await openBatchDrawDialog({projectId:1});
     const field=id=>document.querySelector('#bd-'+id);
     field('cnt-char').value='1';field('cnt-scene').value=field('cnt-prop').value='0';
     field('start').click();
     if(model.backend==='cloud')field('cloud-yes').click();
     for(let n=0;n<10&&field('cancel').disabled;n++)await tick();
     field('cancel').click();
     return attempts;
   };
   checks.batchRetry=(await batch(local))===2 && (await batch(paid))===1;
   return checks;
 } finally {window.setTimeout=delay;Object.assign(api,original);root.remove()}
})()""")
    print(json.dumps(model_checks, ensure_ascii=False))
    assert len(model_checks) == 8 and all(model_checks.values()), model_checks
    print("50/50 通过")
finally:
    chrome.terminate()
    server.shutdown()
