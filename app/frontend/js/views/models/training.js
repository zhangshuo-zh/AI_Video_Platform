import {bindHands} from '../../hand-quality.js';
import {mountAtlas} from './training-atlas.js';
import { correctionDraft } from '../../workspace/training-correction.js';
import {disposeMotion} from './training-motion.js';
import { fillAction, fillInput, updateInbox } from './training-fill.js';
import { createDiagnostics } from './training-diagnosis.js';
import { confirmUpload, sweepRequest } from './training-cloud.js';
import { auditPayload } from './training-review.js';
import { get, send } from '../../api.js';
import { getParam } from '../../navstate.js';
import { gotoEntry } from '../../goto.js';
import { trainer, sampleCards, manageDataset } from './training-studio.js';
import { resultDesk, tryReleased } from './training-results.js';
import { showInstances } from './instances.js';
import { JOB_ACTIVE } from '../../validation.js';
import { store } from '../../store.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';

const size = bytes => bytes < 1024 ? bytes + ' B' : (bytes / 1048576).toFixed(2) + ' MiB';
const button = (op, label, extra='') => `<button type="button" class="btn" data-op="${op}" ${extra}>${label}</button>`;
const active = item => JOB_ACTIVE.includes(item?.status);

function storage(data) {
  const kinds = {temp:'临时',preview:'预览',intermediate:'中间版本',delivery:'正式或未知'};
  return `<article class="card"><h2>项目产物</h2>
    <p>临时 ${data.days.temp} 天 · 预览 ${data.days.preview} 天 · 中间版本 ${data.days.intermediate} 天。隔离后可以恢复，不会立即释放空间。</p>
    <strong>${data.eligible} 项可隔离 · ${size(data.bytes)}</strong>
    <div class="wb-list">${data.items.map((item,i) => `<div class="wb-line">
      <span>#${item.job} · ${esc(item.name)} · ${kinds[item.kind]} · ${size(item.bytes)}</span>
      <span>${esc(item.reason || '可隔离')}</span>
      ${item.archived ? button('restore','恢复',`data-index="${i}"`) :
        (item.proof.length && item.kind !== 'delivery' ? button(item.pinned?'unpin':'pin',item.pinned?'取消保留':'保留',`data-index="${i}"`) : '') +
        (!item.reason ? button('isolate','移入隔离区',`data-index="${i}"`) : '')}</div>`).join('') || '当前没有可检查的产物'}</div>
    </article><article class="card"><h2>本机模型下载分片</h2><p>仅检查平台管理的下载，逐段核对完整权重后才能清理。检查可能耗时较长。</p>
    ${button('scan','预览冗余分片')}<div id="wb-parts"></div></article>`;
}

export function mountWorkbench(root, training) {
  const pid = store.currentId;
  const host = root.querySelector('#wb-panel');
  if (!pid) { host.textContent='请先选择项目'; return; }
  const endpoint = '/api/workbench/' + pid + (training ? '/training' : '/storage');
  const controller = new AbortController();
  const opts = {signal:controller.signal};
  const valid = () => host.isConnected && !controller.signal.aborted && pid===store.currentId;
  let desk, results, data, checkedCloud, proof='', timer, busy=false, parts=[], generation=0;
  host.classList.toggle('ls-studio',training);
  host.innerHTML = `<div class="wb-line ls-toolbar"><strong>${esc(store.current?.name || '当前项目')}</strong>
    ${training?'<button type="button" class="btn" data-hq-open aria-expanded="false">手部质检</button><button type="button" class="btn" data-atlas-open aria-expanded="false" aria-controls="ls-atlas">道具标准库</button>'+button('models','模型仓库 ↗'):''}${button('refresh','刷新')}<span id="wb-note" role="status">正在读取…</span></div>
    ${training?'<section class="card hq-box" data-hand-check hidden></section><section class="card ls-atlas" id="ls-atlas" data-atlas hidden></section>':''}
    <div id="wb-main"  class="${training?'ls-main':''}"></div>`;
  // Keep the mobile sub-navigation in place. The heading and controls share one line on desktop.
  if(training) {
    bindHands(host,pid,controller.signal);
    mountAtlas(host,endpoint,opts,valid,()=>data?.subjects||[]);
    const head=root.querySelector('.page-head');
    head.classList.add('ls-subnav');
    const title=head.querySelector('h1')||document.createElement('h1');
    title.textContent='LoRA 训练中心';
    host.querySelector('.ls-toolbar').prepend(title);
  }
  const $ = sel => host.querySelector(sel);
  const note = msg => { if(valid()) $('#wb-note').textContent=msg; };
  function enter(stage) {
    const hint=$('[data-stage-tip]');
    $('[data-next]').hidden=stage!==0;
    hint.hidden=stage===0;
    hint.textContent=['','先排查相近构图，再补足缺失视角',Number($('[data-counter="2"]').textContent)>1?'先选两个版本，再切换视角':'对照同一种子的底模与 LoRA','试验版仅供对照，正式版可用于生成'][stage];
    host.querySelectorAll('[data-pane]').forEach(el=>el.hidden=Number(el.dataset.pane)!==stage);
    host.querySelectorAll('[data-stage]').forEach(el=>el.setAttribute('aria-pressed',String(Number(el.dataset.stage)===stage)));
  }
  function refreshSamples(adopt){
    const previous=new Map();
    for(const card of host.querySelectorAll('.wb-sample')){
      const box=card.querySelector('[data-img]');
      if(!box) continue;
      previous.set(selectedAssets[Number(box.dataset.img)].ref,{
        checked:box.checked,caption:card.querySelector('[data-caption]').value,
        repeat:card.querySelector('[data-repeat]').value,view:card.querySelector('[data-wb-view]').value});
    }
    selectedAssets=data.assets;
    const grid=$('.wb-images');
    grid.innerHTML=sampleCards(selectedAssets,data.supplements,data.subjects);
    for(const card of grid.querySelectorAll('.wb-sample')){
      const box=card.querySelector('[data-img]');
      const {ref}=selectedAssets[Number(box.dataset.img)], prior=previous.get(ref);
      if(prior){
        card.querySelector('[data-caption]').value=prior.caption;
        card.querySelector('[data-wb-view]').value=prior.view;
        card.querySelector('[data-repeat]').value=prior.repeat;
        box.disabled=!!prior.view;
      }
      box.checked=!!prior?.checked||data.supplements.some(item=>item.id===adopt&&item.ref===ref);
      card.querySelector('[data-repeat]').disabled=!box.checked;
    }
    const first=grid.querySelector('[data-img]');
    if(first) first.dispatchEvent(new Event('input',{bubbles:true}));
    else {
      proof='';
      $('[data-op=check]').disabled=true;
      $('[data-op=train]').disabled=true;
      $('#wb-count').textContent='已选 0 张';
      $('#wb-report').replaceChildren();
    }
  }
  async function load(adopt=null,savedId=null) {
    const mark=++generation;
    clearTimeout(timer);
    timer=null;
    const response = await get(endpoint,opts);
    if (!valid() || mark!==generation) return;
    data = response;
    if (!training) { $('#wb-main').innerHTML = storage(data); return; }
    data.supplements??=[];
    const first=!$('#wb-plan');
    if (first){
      selectedAssets=data.assets;
      $('#wb-main').innerHTML=trainer(data);
      diagnostics=createDiagnostics(host,endpoint,opts,valid,()=>data.supplements);
      desk=manageDataset(host,controller.signal,()=>data,enter,Number(getParam('models'))||0);
      results=resultDesk(host,()=>data,enter,endpoint,controller.signal);
    } else if(adopt || JSON.stringify(data.assets)!==JSON.stringify(selectedAssets)) refreshSamples(adopt);
    desk.init(first,savedId);
    updateInbox($('#wb-inbox'),data.supplements);
    diagnostics.sync();
    results.refresh();
    if(first && /^v\d+-\d+$/.test(String(getParam('models')))) results.focus(String(getParam('models')).slice(1));
    if(adopt) enter(0);
    scheduleRefresh();
  }
  function scheduleRefresh(){
    if(!valid()||timer) return;
    if(data.tasks.some(t=>active(t)||active(t.comparison)||t.points?.some(p=>active(p.comparison)))||data.supplements.some(x=>active({status:x.job_status})||active(x.repair))){
      timer=setTimeout(()=>{if(valid()) load().catch(err=>note(err.message));},5000);
    }
  }
  function plan() {
    const form=$('#wb-plan');
    if (!form.reportValidity()) return null;
    return desk.recipe().plan;
  }
  let diagnostics;
  let selectedAssets=[];
  host.oninput=event=>{
    if(!training || !desk) return;
    if(event.target.matches('[data-find-sample],[data-owner-filter],[data-picked],[data-rate],[data-duration],[data-saved]')){
      desk.sync();
      return;
    }
    if(event.target.matches('[data-cloud]') && event.target.value) desk.act(event.target.value.startsWith('adaptive/')?'adaptive':'sweep');
    fillInput(host,event.target);
    if(event.target.matches('[data-wb-view]')){
      const box=event.target.closest('.wb-sample').querySelector('[data-img]');
      box.disabled=!!event.target.value;
      if(box.disabled) box.checked=false;
    }
    diagnostics.invalidate(event.target.id==='wb-plan' ? $('[data-img]')||$('#wb-prop') : event.target);
    if(event.target.matches('[data-img],[data-wb-view]')){
      const card=event.target.closest('.wb-sample');
      card.querySelector('[data-repeat]').disabled=!card.querySelector('[data-img]').checked;
    }
    if(!event.target.closest('#wb-plan') && !($('[data-cloud]')?.value && event.target.matches('#wb-prop,#wb-vision'))) return;
    desk.sync();
    $('[data-op="train"]').disabled=true;
    $('#wb-confirm').textContent='';
    proof='';
  };
  async function action(b) {
    const {op,id,index,compare,step='0',set}=b.dataset;
    const key=id+'-'+step;
    const post=(url,body)=>send('POST',url,body,body?.cloud?{...opts,timeoutMs:120000}:opts);
    if(set){
      const saved=Number($('[data-saved]').value);
      if(set==='save'){
        if(!plan() || $('[data-set=save]').disabled) return;
        const r=await post(endpoint+'/datasets',desk.recipe());
        if(valid()) {await load(null,r.id);$('#wb-confirm').textContent='已保存个人训练集 #'+r.id+'，可随时载入。';}
        return;
      }
      if(set==='restore'){
        const recipe=data.datasets.find(d=>d.id===saved);
        if(recipe && await confirmDanger({body:'载入将替换本页未保存的选图、留出图和参数。继续吗？'}) && valid()) desk.restore(recipe);
        return;
      }
      if(set==='forget'){
        if(!saved || !await confirmDanger({body:'移除个人训练集 #'+saved+'？资产原图与训练任务都会保留。'}) || !valid()) return;
        await send('DELETE',endpoint+'/datasets/'+saved,undefined,opts);
        if(valid()) await load();
        return;
      }
      if(set==='diagnose'){
        enter(1);
        await action($('[data-op=diagnose]'));
        return;
      }
      desk.act(set);
      return;
    }
    if(op==='node') return gotoEntry({module:'models',sub:1,onEnter:()=>showInstances()});
    if(op==='models') return gotoEntry({module:'models',sub:0});
    if(op==='review') return results.focus(key);
    if(op==='use') return tryReleased(data,key,pid,valid);
    if(op==='correct-set'){
      const t=data.tasks.find(t=>t.id===Number(id));
      const draft=correctionDraft(t,data.assets,data.supplements);
      const warn=draft.missing.length?'尚缺已审图 · '+draft.missing.join('、')+'。':'';
      if(await confirmDanger({title:'从已审素材创建纠偏草稿',body:`沿用 #${t.id} 的训练图、标注和三张留出图，加入 ${draft.added.length} 张已审补图，每张采样两次。${warn}将替换当前未保存的选择，执行位置恢复本机。`}) && valid()){
        desk.restore(draft);
        $('[data-next]').textContent=warn+'请核对发色、持握及腰挂标注，再选择云端纠偏。';
      }
      return;
    }
    if(op==='reuse'){
      const t=data.tasks.find(t=>t.id===Number(id));
      if(t?.plan && await confirmDanger({body:'沿用本轮选图和参数，清除留出设置并重新预检。继续吗？'}) && valid())
        desk.restore({plan:t.plan});
      return;
    }
    if(op.startsWith('fill-')){
      clearTimeout(timer);
      timer=null;
      try {
        await fillAction({op,button:b,host,endpoint,opts,valid,items:data.supplements,dataset:diagnostics.dataset(),reload:load});
      } finally {
        scheduleRefresh();
      }
      return;
    }
    if(['diagnose','identify','reset-tags'].includes(op)){
      try {await diagnostics.run(op,selectedAssets);}
      catch(err){if(valid()) $('#wb-diag-note').textContent=err.message;}
      return;
    }
    if(op==='refresh') return load();
    if(op==='logs') {
      const r=await get('/api/jobs/'+id+'/logs',opts);
      if(valid()) {
        $('#wb-log').hidden=false;
        $('#wb-log').textContent=r.text || '暂无日志';
        $('#wb-log').scrollIntoView({block:'nearest'});
      }
      return;
    }
    if(op==='setup-vision'){
      enter(1);
      $('.wb-audit').open=true;
      $('#wb-vision').focus();
      return;
    }
    if(op==='check'||op==='train'){
      const draft=plan();
      if(!draft) return;
      const request=()=>sweepRequest(host,desk.recipe().plan,selectedAssets);
      const payload=sweepRequest(host,draft,selectedAssets);
      const signature=JSON.stringify(payload);
      if(op==='check'){
        proof='';checkedCloud=null;
        $('[data-op="train"]').disabled=true;
        $('#wb-confirm').textContent=payload.cloud?'正在核对底模、独立留出图和节点显存…':'';
        const r=await post(endpoint+'/check',payload);
        if(!valid() || signature!==JSON.stringify(request())) return;
        checkedCloud=payload.cloud?r:null;
        $('#wb-confirm').textContent=payload.cloud?`${r.gpu} · 可用 ${(r.free_mib/1024).toFixed(1)} GiB · ${r.count} 张训练 / 3 张本机留出`:r.count+' 张图片通过校验 · '+(r.issues.join(' · ')||'环境就绪');
        proof=r.issues.length?'':signature;
        $('[data-next]').textContent=proof?'预检通过 · 可以提交':'请检查训练环境';
        $('[data-op="train"]').disabled=!proof;
        return;
      }
      if(proof!==signature) throw Error('参数有变化，请重新检查');
      if(payload.cloud){
        if(!checkedCloud || !await confirmDanger({title:'云端训练与自动评测',body:esc(confirmUpload(payload,checkedCloud)),okText:'确认上传并训练'}) || !valid()) return;
        if(proof!==signature || signature!==JSON.stringify(request())) throw Error('请重新检查云端方案');
        payload.confirm=checkedCloud.confirm;
        proof=''; b.disabled=true;
      }
      const r=await post(endpoint,payload);
      if(!valid()) return;
      enter(3);
      $('[data-next]').textContent='已提交 #'+r.id;
      proof=''; b.disabled=true;
      $('#wb-confirm').textContent='已提交，进度见训练与复核。';
    } else if(op==='vision'){
      if($('[data-cloud]')?.value) {proof='';$('[data-op=train]').disabled=true;}
      const result=await get(endpoint+'?vision=true',opts);
      if(!valid()) return;
      const select=$('#wb-vision');
      diagnostics.invalidate(select);
      select.replaceChildren(new Option('请选择本机模型',''));
      for(const [key,name] of Object.entries(result.models)) select.add(new Option(name,key));
      if(select.length===1) throw Error('未找到可用模型，请在本机启动已登记的 Ollama 视觉模型');
      return;
    } else if(op==='recheck-grid'){
      if(!await confirmDanger({body:'沿用原图及本机模型，重新审核本档的 18 张图。不会重新训练或上传，最新结果将作为发布依据。'})||!valid()) return;
      await post(endpoint+'/'+id+'/compare?step='+step);
    } else if(op==='audit'||op==='compare'){
      if(op==='audit' && !$('#wb-vision').value) {enter(1); $('.wb-audit').open=true;}
      const body=op==='audit'?auditPayload(host,selectedAssets):undefined;
      if(body && !await confirmDanger({body:'将生成 6 张图并在本机审核 3 次，最新结果将作为发布依据。继续吗？'})) return;
      if(!valid()) return;
      if(op==='compare' && !await confirmDanger({body:'将用本机 ComfyUI 生成两张同种子对照图。新对照会成为该检查点最新的审核依据，继续吗？'})) return;
      if(!valid()) return;
      await post(endpoint+'/'+id+'/compare?step='+step,body);
    } else if(op==='approve'||op==='release'){
      const release=op==='release';
      if(!await confirmDanger({body:release?'已人工核对三组留出图与所有风险项，允许平台制作用此正式版？':'确认保存试验版到本机 ComfyUI？仅限验证，平台生产任务仍会拦截。'})) return;
      if(!valid()) return;
      await post(endpoint+'/'+id+'/approve/'+compare+'?step='+step+'&tier='+(release?'release':'trial'));
    } else if(['cancel','retry'].includes(op)){
      if(op==='retry' && data.tasks.some(t=>t.id===Number(id) && t.execution_mode==='cloud')
        && (!await confirmDanger({body:'将按原编号查询云端。原编号从未启动时会按原授权上传并执行，已启动的任务只读取进度或取回结果。继续吗？'}) || !valid())) return;
      if(op==='cancel' && !await confirmDanger({body:'确认取消这项任务？'})) return;
      await post('/api/jobs/'+id+'/'+op);
    } else if(op==='scan'||op==='remove'){
      if(op==='remove'){
        if(!await confirmDanger({body:'仅删除已核验的冗余分片，删除后无法恢复。继续吗？'})) return;
        const item=parts[index];
        const result=await post('/api/workbench/downloads/parts/'+item.id,{proof:item.proof});
        if(result.reason) throw Error(result.reason);
      }
      const result=await get('/api/workbench/downloads/parts',opts);
      parts=result.items;
      if(valid()) $('#wb-parts').innerHTML=`<p>可清理 ${size(result.bytes)}</p>`+
        parts.map((p,i)=>`<div class="wb-line">${esc(p.name||p.id)} · ${esc(p.reason||size(p.bytes))}
        ${p.reason?'':button('remove','清理已核验分片',`data-index="${i}"`)}</div>`).join('');
      return;
    } else {
      if(op==='isolate'&&!await confirmDanger({body:'确认隔离这个文件？可在本页恢复。'})) return;
      const {job,name,proof}=data.items[index];
      await post(endpoint,{job,name,proof,action:op});
    }
    if(valid()) await load();
  }
  host.onclick=async event=>{
    const stage=event.target.closest('[data-stage]');
    if(stage) {enter(Number(stage.dataset.stage));return;}
    const preview=event.target.closest('[data-preview-index]');
    if(preview) {desk.preview(Number(preview.dataset.previewIndex));return;}
    const b=event.target.closest('[data-op],[data-set]');
    if(!b || busy || !valid()) return;
    busy=true;note('处理中…');
    try { await action(b); note(''); } catch(err) {
      if(b.dataset.op==='check'||b.dataset.op==='train') $('#wb-confirm').textContent=err.message;
      note(err.message);
    } finally {busy=false;}
  };
  if(training) host.addEventListener('keydown',event=>{
    if(event.key==='Enter' && event.target.matches('#wb-plan input')) event.preventDefault();
  },opts);
  load().then(()=>{if(valid())note('');}).catch(err=>note(err.message));
  return ()=>{clearTimeout(timer);controller.abort();disposeMotion(host);host.onclick=null;host.oninput=null;};
}
