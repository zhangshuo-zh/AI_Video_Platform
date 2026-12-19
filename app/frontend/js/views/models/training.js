import {disposeMotion} from './training-motion.js';
import { fillAction, fillInput, updateInbox } from './training-fill.js';
import { createDiagnostics, diagnosticsPanel, repeatField } from './training-diagnosis.js';
import { auditSetup, auditPayload, evidence, holdout } from './training-review.js';
import { get, send } from '../../api.js';
import { jobTone, JOB_ACTIVE } from '../../validation.js';
import { store } from '../../store.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';

const stateNames = {queued:'排队中', starting:'准备中', running:'运行中', succeeded:'完成', failed:'失败',
  cancelled:'已取消', cancel_requested:'取消中', needs_attention:'需确认'};
const statusChip = status => `<span class="chip ${jobTone(status)}">${esc(stateNames[status] || status)}</span>`;
const size = bytes => bytes < 1024 ? bytes + ' B' : (bytes / 1048576).toFixed(2) + ' MiB';
const button = (op, label, extra='') => `<button type="button" class="btn" data-op="${op}" ${extra}>${label}</button>`;
const active = item => JOB_ACTIVE.includes(item?.status);

function jobButtons(t) {
  const id = `data-id="${t.id}"`;
  return `${button('logs','日志',id)}
    ${['queued','starting','running'].includes(t.status) ? button('cancel','取消',id) : ''}
    ${['failed','cancelled'].includes(t.status) ? button('retry','重新排队',id) : ''}`;
}

function task(t) {
  const c = t.comparison;
  const compare = c?.status === 'succeeded';
  return `<article class="wb-task">
    <div class="wb-line"><strong>#${t.id} · ${esc(t.name)}</strong>
      ${statusChip(t.status)}${jobButtons(t)}</div>
    ${active(t) ? `<progress max="1" value="${Number(t.progress)||0}"></progress>` : ''}
    ${t.error_message ? `<p>${esc(t.error_message)}</p>` : ''}
    ${c ? `<div class="wb-line">对照 #${c.id} · ${statusChip(c.status)} ${jobButtons(c)}</div>
      ${c.error_message ? `<p>${esc(c.error_message)}</p>` : ''}` : ''}
    ${compare ? evidence(c) : ''}
    ${t.approved ? `<p><strong>${t.tier==='release'?'正式版':'试验版 · 限对照'}</strong> · ${esc(t.approved)}</p>` : ''}
    <div class="wb-line">${t.status==='succeeded' && t.tier!=='release' && !active(c)
      ? button('compare',compare?'重新普通对照':'生成同种子对照',`data-id="${t.id}"`) +
        button('audit','多维审核',`data-id="${t.id}"`) +
        (compare && !t.approved ? button('approve','保存试验版',`data-id="${t.id}" data-compare="${c.id}"`) : '') +
        (compare && c.eligible && t.tier==='trial' ? button('release','发布正式版',`data-id="${t.id}" data-compare="${c.id}"`) : '') : ''}</div>
  </article>`;
}

function sampleCards(assets,items) {
  const labels=new Map(items.filter(x=>x.status==='approved').map(x=>[x.ref,x.name+' · '+x.label]));
  return assets.map((a,i)=>`<div class="wb-sample">
        <label><input type="checkbox" data-img="${i}"><img src="/files/${a.ref.split('/').map(encodeURIComponent).join('/')}?thumb=true" loading="lazy" alt="${esc(a.caption)}"><span>${esc(labels.get(a.ref)||a.caption)}</span></label>
        <input aria-label="第 ${i+1} 张标注" maxlength="512" value="${esc(a.caption)}" data-caption>${holdout(i,labels.has(a.ref))}${repeatField(i)}</div>`).join('') ||
        '<p>当前项目还没有参考图，请先到资产中心添加。</p>';
}

function trainer(data) {
  return `<section class="card"><h2>LoRA · 从资产参考图开始</h2>
    <p>选择同一主体的不同角度，逐张校对标注。第一张的标注用于对照出图。</p>
    ${data.issues.length ? `<p class="wb-warning">${data.issues.map(esc).join(' · ')}。仍可检查训练集。</p>` : ''}
    <form id="wb-plan">
      <div class="wb-fields">
        <label>名称<input name="name" required maxlength="48" placeholder="例如 岑听澜"></label>
        <label>底模<select name="base">${[['noobai-xl','NoobAI XL'],['sdxl','SDXL']].map(([key,name]) =>
          `<option value="${key}">${name}${data.bases[key]?'':' · 未安装'}</option>`).join('')}</select></label>
        <label>步数<input name="steps" type="number" value="500" min="1" max="5000" required></label>
        <label>秩 Rank<select name="rank">${[4,8,16,32,64].map(v=>`<option ${v===16?'selected':''}>${v}</option>`).join('')}</select></label>
        <label>训练分辨率<select name="resolution"><option>512</option><option selected>768</option><option>1024</option></select></label>
        <label>学习率<input name="lr" type="number" value="0.0001" min="0.000001" max="0.001" step="any" required></label>
        <label>随机种子<input name="seed" type="number" min="0" max="2147483647" value="42" required></label>
      </div>
      <div class="wb-line"><strong id="wb-count">已选 0 张</strong>至少 2 张，最多 100 张</div>
      <div class="wb-images">${sampleCards(data.assets,data.supplements)}</div>
      <div class="wb-line">${button('check','检查数据集与环境','disabled')}
      <button class="btn primary" type="button" data-op="train" disabled>加入训练队列</button></div>
      <p id="wb-confirm" role="status"></p>
    </form>${diagnosticsPanel()}${auditSetup()}</section>`;
}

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
  let data, proof='', timer, busy=false, parts=[], generation=0;
  host.innerHTML = `<div class="wb-line"><strong>${esc(store.current?.name || '当前项目')}</strong>
    ${button('refresh','刷新')}<span id="wb-note" role="status">正在读取…</span></div>
    <div id="wb-main" class="${training?'wb-grid':''}"></div>`;
  const $ = sel => host.querySelector(sel);
  const note = msg => { if(valid()) $('#wb-note').textContent=msg; };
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
    grid.innerHTML=sampleCards(selectedAssets,data.supplements);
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
  async function load(adopt=null) {
    const mark=++generation;
    clearTimeout(timer);
    timer=null;
    const response = await get(endpoint,opts);
    if (!valid() || mark!==generation) return;
    data = response;
    if (!training) { $('#wb-main').innerHTML = storage(data); return; }
    data.supplements??=[];
    if (!$('#wb-plan')){
      selectedAssets=data.assets;
      $('#wb-main').innerHTML = trainer(data) +
        '<section class="card"><section id="wb-inbox"><h3></h3><div data-inbox></div><details><summary>已审核记录</summary><div data-history></div></details></section><h2>训练与复核</h2><div id="wb-jobs"></div><pre id="wb-log"></pre></section>';
    } else if(adopt || JSON.stringify(data.assets)!==JSON.stringify(selectedAssets)) refreshSamples(adopt);
    updateInbox($('#wb-inbox'),data.supplements);
    diagnostics.sync();
    $('#wb-jobs').innerHTML = data.tasks.map(task).join('') || '<p>尚无训练任务</p>';
    scheduleRefresh();
  }
  function scheduleRefresh(){
    if(!valid()||timer) return;
    if(data.tasks.some(t=>active(t)||active(t.comparison))||data.supplements.some(x=>active({status:x.job_status})||active(x.repair))){
      timer=setTimeout(()=>{if(valid()) load().catch(err=>note(err.message));},5000);
    }
  }
  function plan() {
    const form=$('#wb-plan');
    if (!form.reportValidity()) return null;
    const fields=Object.fromEntries(new FormData(form));
    for(const key of ['steps','rank','lr','seed','resolution']) fields[key]=Number(fields[key]);
    fields.samples=Array.from(host.querySelectorAll('[data-img]:checked'),box=>({
      ...selectedAssets[Number(box.dataset.img)],repeat:Number(box.closest('.wb-sample').querySelector('[data-repeat]').value),caption:box.closest('.wb-sample').querySelector('[data-caption]').value.trim()
    }));
    return fields;
  }
  const diagnostics=training?createDiagnostics(host,endpoint,opts,valid,()=>data.supplements):null;
  let selectedAssets=[];
  host.oninput=event=>{
    if(training) fillInput(host,event.target);
    if(event.target.matches('[data-wb-view]')){
      const box=event.target.closest('.wb-sample').querySelector('[data-img]');
      box.disabled=!!event.target.value;
      if(box.disabled) box.checked=false;
    }
    diagnostics?.invalidate(event.target);
    if(event.target.matches('[data-img],[data-wb-view]')){
      const card=event.target.closest('.wb-sample');
      card.querySelector('[data-repeat]').disabled=!card.querySelector('[data-img]').checked;
    }
    if(!event.target.closest('#wb-plan')) return;
    if(!training || !$('#wb-plan')) return;
    const n=host.querySelectorAll('[data-img]:checked').length;
    $('#wb-count').textContent='已选 '+n+' 张';
    $('[data-op="check"]').disabled=n<2 || n>100;
    $('[data-op="train"]').disabled=true;
    $('#wb-confirm').textContent='';
    proof='';
  };
  async function action(b) {
    const {op,id,index,compare}=b.dataset;
    const post=(url,body)=>send('POST',url,body,opts);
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
      if(valid()) $('#wb-log').textContent=r.text || '暂无日志';
      return;
    }
    if(op==='check'||op==='train'){
      const payload=plan();
      if(!payload) return;
      const signature=JSON.stringify(payload);
      if(op==='check'){
        const r=await post(endpoint+'/check',payload);
        if(!valid() || signature!==JSON.stringify(plan())) return;
        $('#wb-confirm').textContent=r.count+' 张图片通过校验 · '+(r.issues.join(' · ')||'环境就绪');
        proof=r.issues.length?'':signature;
        $('[data-op="train"]').disabled=!proof;
        return;
      }
      if(proof!==signature) throw Error('参数有变化，请重新检查');
      await post(endpoint,payload);
      proof=''; b.disabled=true;
      $('#wb-confirm').textContent='已提交，进度见训练与复核。';
    } else if(op==='vision'){
      const result=await get(endpoint+'?vision=true',opts);
      if(!valid()) return;
      const select=$('#wb-vision');
      diagnostics.invalidate(select);
      select.replaceChildren(new Option('请选择本机模型',''));
      for(const [key,name] of Object.entries(result.models)) select.add(new Option(name,key));
      if(select.length===1) throw Error('未找到可用模型，请在本机启动已登记的 Ollama 视觉模型');
      return;
    } else if(op==='audit'||op==='compare'){
      if(op==='audit') $('.wb-audit').open=true;
      const body=op==='audit'?auditPayload(host,selectedAssets):undefined;
      if(body && !await confirmDanger({body:'将生成 6 张图并在本机审核 3 次，最新结果将作为发布依据。继续吗？'})) return;
      if(!valid()) return;
      await post(endpoint+'/'+id+'/compare',body);
    } else if(op==='approve'||op==='release'){
      const release=op==='release';
      if(!await confirmDanger({body:release?'已人工核对三组留出图与所有风险项，允许平台制作用此正式版？':'确认保存试验版到本机 ComfyUI？仅限验证，平台生产任务仍会拦截。'})) return;
      if(!valid()) return;
      await post(endpoint+'/'+id+'/approve/'+compare+'?tier='+(release?'release':'trial'));
    } else if(['cancel','retry'].includes(op)){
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
    const b=event.target.closest('[data-op]');
    if(!b || busy || !valid()) return;
    busy=true;note('处理中…');
    try { await action(b); note(''); } catch(err) {note(err.message);} finally {busy=false;}
  };
  load().then(()=>{if(valid())note('');}).catch(err=>note(err.message));
  return ()=>{clearTimeout(timer);controller.abort();disposeMotion(host);host.onclick=null;host.oninput=null;};
}
