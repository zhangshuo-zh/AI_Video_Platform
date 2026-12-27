import { planDraft } from './training-draft.js';
import {bindHands} from '../../hand-quality.js';
import {mountAtlas} from './training-atlas.js';
import { correctionDraft } from '../../workspace/training-correction.js';
import {disposeMotion} from './training-motion.js';
import { fillAction, fillInput, updateInbox } from './training-fill.js';
import { createDiagnostics } from './training-diagnosis.js';
import { confirmUpload, executionPicker, sweepRequest } from './training-cloud.js';
import { auditPayload } from './training-review.js';
import { get, send } from '../../api.js';
import { getParam } from '../../navstate.js';
import { gotoEntry } from '../../goto.js';
import { trainer, sampleCards, manageDataset } from './training-studio.js';
import { resultDesk, tryReleased } from './training-results.js';
import { showInstances } from './instances.js';
import { JOB_ACTIVE } from '../../validation.js';
import { store } from '../../store.js';
import { projectLabel } from '../../project-label.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';

const button = (op, label, extra='') => `<button type="button" class="btn" data-op="${op}" ${extra}>${label}</button>`;
const active = item => JOB_ACTIVE.includes(item?.status);

export function mountWorkbench(root) {
  const pid = store.currentId, user=store.user;
  const host = root.querySelector('#wb-panel');
  if (!pid) { host.textContent='请先选择项目'; return; }
  const endpoint = '/api/workbench/' + pid + '/training';
  const controller = new AbortController();
  const opts = {signal:controller.signal};
  const valid = () => host.isConnected && !controller.signal.aborted && pid===store.currentId && user===store.user && store.can('system:config');
  let desk, results, data, draftCache, lastInbox,  checkedCloud, proof='', timer, busy=false, generation=0;
  host.classList.add('ls-studio');
  const target=String(getParam('models')??'');
  host.innerHTML = `<div class="wb-line ls-toolbar"><strong>${esc(projectLabel(store.current, store.projects) || '当前项目')}</strong>
    <button type="button" class="btn" data-tracking>进度与入库</button><button type="button" class="btn" data-hq-open aria-expanded="false">手部质检</button><button type="button" class="btn" data-atlas-open aria-expanded="false" aria-controls="ls-atlas">道具标准库</button>${button('models','版本库 ↗','title="打开模型仓库中本项目的试验版和正式版"')+button('monitor','平台监控 ↗')}${button('refresh','刷新')}<span id="wb-note" role="status">正在读取…</span></div>
    <section class="card hq-box" data-hand-check hidden></section><section class="card ls-atlas" id="ls-atlas" data-atlas hidden></section>
    <div class="ts-warning" data-read-error role="status" hidden></div>
    <div id="wb-main" class="ls-main"></div>`;
  bindHands(host,pid,controller.signal);
  mountAtlas(host,endpoint,opts,valid,()=>data?.subjects||[]);
  const $ = sel => host.querySelector(sel);
  const note = msg => { if(valid()) $('#wb-note').textContent=msg; };
  let checkHint='', checkRevision=0;
  // 预检凭据、提交按钮和页首提示同步更新。筛选与费用试算不改变训练方案。
  function setCheck(hint, signature='', cloud=null) {
    checkRevision++;
    proof=signature;
    checkedCloud=cloud;
    checkHint=hint;
    $('[data-op=train]').disabled=!proof;
    $('[data-next]').textContent=hint;
  }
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
    const key=a=>JSON.stringify([a.asset,a.ref]);
    desk.scope.resetUndo();
    for(const card of host.querySelectorAll('.wb-sample')){
      const box=card.querySelector('[data-img]');
      if(!box) continue;
      previous.set(key(selectedAssets[Number(box.dataset.img)]),{
        order:card.dataset.planOrder,checked:box.checked,caption:card.querySelector('[data-caption]').value,
        repeat:card.querySelector('[data-repeat]').value,view:card.querySelector('[data-wb-view]').value});
    }
    selectedAssets=data.assets;
    const grid=$('.wb-images');
    grid.innerHTML=sampleCards(selectedAssets,data.supplements,data.subjects);
    for(const card of grid.querySelectorAll('.wb-sample')){
      const box=card.querySelector('[data-img]');
      const asset=selectedAssets[Number(box.dataset.img)], {ref}=asset, prior=previous.get(key(asset));
      const angle=card.querySelector('[data-wb-view]');
      if(!angle.disabled||!prior?.view)previous.delete(key(asset));
      if(prior){
        if(prior.order!=null)card.dataset.planOrder=prior.order;
        card.querySelector('[data-caption]').value=prior.caption;
        if(!angle.disabled)angle.value=prior.view;
        card.querySelector('[data-repeat]').value=prior.repeat;
        box.disabled=!!angle.value;
      }
      box.checked=!box.disabled&&(!!prior?.checked||data.supplements.some(item=>item.id===adopt&&item.ref===ref));
      card.querySelector('[data-repeat]').disabled=!box.checked;
    }
    const lost=Array.from(previous.values()).filter(item=>item.checked||item.view).length;
    if(lost){
      const banner=$('[data-source-note]');
      banner.hidden=false;
      banner.textContent=lost+' 张已选素材被移除或用途已变化，已取消相应选择。请核对训练图和留出图，重新预检。';
    }
    const first=grid.querySelector('[data-img]');
    if(first) first.dispatchEvent(new Event('input',{bubbles:true}));
    else {
      setCheck('下一步 · 选训练图');
      $('[data-op=check]').disabled=true;
      $('#wb-count').textContent='已选 0 张';
      $('#wb-report').replaceChildren();
    }
  }
  async function load(adopt=null,savedId=null) {
    const mark=++generation;
    clearTimeout(timer);
    timer=null;
    let response;
    try { response=await get(endpoint,opts); }
    catch(err){
      if(!valid()||mark!==generation)return;
      const banner=$('[data-read-error]');
      banner.hidden=false;
      banner.textContent=(data?'更新中断，正在显示上一次记录。':'读取失败。')+err.message+' · 可点刷新重试';
      if(desk){
        setCheck('更新中断 · 请刷新后重新预检');
        $('#wb-confirm').textContent='请刷新并重新预检。';
        scheduleRefresh();
      }
      return;
    }
    if (!valid() || mark!==generation) return;
    $('[data-read-error]').hidden=true;
    const previous=data;
    data = response;
    data.supplements??=[];
    const first=!$('#wb-plan');
    if (first){
      selectedAssets=data.assets;
      $('#wb-main').innerHTML=trainer(data);
      diagnostics=createDiagnostics(host,endpoint,opts,valid,()=>data.supplements);
      desk=manageDataset(host,controller.signal,()=>data,enter,Number(getParam('models'))||0,()=>checkHint);
      results=resultDesk(host,()=>data,enter,endpoint,controller.signal);
      draftCache=planDraft(host,pid,desk,()=>data,controller.signal);
    } else {
      const sourceChanged=JSON.stringify([data.assets,data.subjects,data.supplements.filter(x=>x.status==='approved').map(x=>x.ref)])!==
        JSON.stringify([selectedAssets,previous.subjects,previous.supplements.filter(x=>x.status==='approved').map(x=>x.ref)]);
      if(sourceChanged||adopt) refreshSamples(adopt);
      if(previous.cloud?.profile!==data.cloud?.profile){
        $('.ls-node')?.remove();
        $('.ls-presets').insertAdjacentHTML('beforebegin',executionPicker(data.cloud));
        const banner=$('[data-source-note]');
        banner.hidden=false;
        banner.textContent=(banner.textContent||'')+'执行节点已变化，已切回本机，请重新选择执行位置。';
      }
      if(JSON.stringify([previous.cloud,previous.bases,previous.issues])!==JSON.stringify([data.cloud,data.bases,data.issues])){
        setCheck('环境变化 · 请重新预检');
        $('#wb-confirm').textContent='环境配置已变化，请重新预检。';
      }
    }
    desk.init(first,savedId);
    const inbox=JSON.stringify(data.supplements);
    if(lastInbox!==inbox){updateInbox($('#wb-inbox'),data.supplements);lastInbox=inbox;}
    diagnostics.sync();
    results.refresh();
    if(first){
      if(/^v\d+-\d+$/.test(target)||/^j\d+$/.test(target)){
        const located=target[0]==='v'?results.focus(target.slice(1)):results.focus(null,Number(target.slice(1)));
        if(!located){
          $('[data-read-error]').hidden=false;
          $('[data-read-error]').textContent='该记录不在本项目当前清单中。请按作业编号到生成中心核对。';
        }
      }else if(target==='queue') enter(3);
    }
    if(adopt) enter(0);
    scheduleRefresh();
  }
  function scheduleRefresh(){
    if(!valid()||timer) return;
    if(data.tasks.some(t=>active(t)||active(t.comparison)||t.points?.some(p=>active(p.comparison)))||data.supplements.some(x=>active({status:x.job_status})||active(x.repair))){
      timer=setTimeout(()=>{
        timer=null;
        if(!valid())return;
        if(busy){scheduleRefresh();return;}
        load().catch(err=>{note(err.message);scheduleRefresh();});
      },5000);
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
    if(!desk) return;
    if(event.target.matches('[data-batch-mode],[data-batch-text],[data-batch-repeat]'))return;
    if(event.target.matches('[data-find-sample],[data-owner-filter],[data-picked],[data-rate],[data-duration],[data-saved],[data-sample-mode]')){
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
    if(!event.target.closest('#wb-plan') && !event.target.matches('#wb-prop,#wb-vision')) return;
    if(!event.target.matches('#wb-vision'))draftCache.edit();
    setCheck('');
    desk.sync();
    $('#wb-confirm').textContent='';
  };
  async function action(b) {
    const {op,id,compare,step='0',set}=b.dataset;
    const key=id+'-'+step;
    const post=(url,body)=>send('POST',url,body,body?.cloud?{...opts,timeoutMs:120000}:opts);
    if(set){
      const saved=Number($('[data-saved]').value);
      if(set==='resume'||set==='discard'){
        if((set==='discard'||draftCache.dirty())&&!await confirmDanger({body:set==='discard'?'丢弃此页签暂存的训练草稿？':'恢复将覆盖本页当前编辑，继续吗？'})) return;
        if(!valid())return;
        if(set==='resume'){
          draftCache.recover();
          $('#wb-confirm').textContent='已恢复选图和参数，执行位置为本机。请核对后预检。';
        } else draftCache.discard();
        return;
      }
      if(set==='save'){
        if(!plan() || $('[data-set=save]').disabled) return;
        const payload=desk.recipe();
        const r=await post(endpoint+'/datasets',payload);
        if(valid()) {
          await load(null,r.id);
          if(valid()){
            const msg='已保存个人训练集 #'+r.id+(draftCache.save(payload)?'，可随时载入。':'。本页仍有未保存的修改。');
            $('#wb-confirm').textContent=msg;
            $('[data-guidance]').textContent=msg;
          }
        }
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
    if(op==='models') return gotoEntry({module:'models',sub:0,param:'lora'});
    if(op==='job'&&store.can('job:read')) return gotoEntry({module:'generate',sub:0,project_id:pid,job_id:Number(id)});
    if(op==='monitor') return gotoEntry({module:'monitor'});
    if(op==='pair') return results.pair(key);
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
      results.board.logs(id,'正在读取…');
      try{
        const r=await get('/api/jobs/'+id+'/logs',opts);
        if(valid()&&!$('.ts-log').hidden)results.board.logs(id,r.text||'暂无日志');
      } catch(err) {
        if(valid()&&!$('.ts-log').hidden)results.board.logs(id,'日志读取失败 · '+err.message);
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
        setCheck('正在预检…');
        const revision=checkRevision;
        $('#wb-confirm').textContent=payload.cloud?'正在核对底模、独立留出图和节点显存…':'';
        let r;
        try { r=await post(endpoint+'/check',payload); }
        catch(err){
          if(!valid() || revision!==checkRevision) return;
          setCheck('预检失败 · 请重试');
          throw err;
        }
        if(!valid() || revision!==checkRevision) return;
        if(signature!==JSON.stringify(request())){
          setCheck('参数变化 · 请重新预检');
          $('#wb-confirm').textContent='';
          return;
        }
        $('#wb-confirm').textContent=payload.cloud?`${r.gpu} · 可用 ${(r.free_mib/1024).toFixed(1)} GiB · ${r.count} 张训练 / 3 张本机留出`:r.count+' 张图片通过校验 · '+(r.issues.join(' · ')||'环境就绪');
        $('[data-source-note]').hidden=true;
        $('[data-source-note]').textContent='';
        if(r.issues.length) setCheck('请检查训练环境');
        else setCheck('预检通过 · 可以提交',signature,payload.cloud?r:null);
        return;
      }
      if(proof!==signature) throw Error('参数有变化，请重新检查');
      if(payload.cloud){
        if(!checkedCloud || !await confirmDanger({title:'云端训练与自动评测',body:esc(confirmUpload(payload,checkedCloud)),okText:'确认上传并训练'}) || !valid()) return;
        if(proof!==signature || signature!==JSON.stringify(request())) throw Error('请重新检查云端方案');
        payload.confirm=checkedCloud.confirm;
      }
      setCheck('正在提交训练…');
      const r=await post(endpoint,payload);
      if(!valid()) return;
      enter(3);
      setCheck('已提交 #'+r.id);
      $('#wb-confirm').textContent='已提交，进度见训练与复核。';
    } else if(op==='vision'){
      if($('[data-cloud]')?.value) setCheck('请重新预检');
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
    } else return;
    if(valid()) await load();
  }
  host.onclick=async event=>{
    const stage=event.target.closest('[data-stage]');
    if(stage&&desk) {enter(Number(stage.dataset.stage));return;}
    if(event.target.closest('[data-tracking]')&&results){
      enter(3);results.board.reset();
      $('#wb-jobs').scrollIntoView({block:'start'});return;
    }
    const preview=event.target.closest('[data-preview-index]');
    if(preview) {desk.preview(Number(preview.dataset.previewIndex));return;}
    const b=event.target.closest('[data-op],[data-set]');
    if(!b || busy || !valid()) return;
    busy=true;note('处理中…');
    try { await action(b); note(''); } catch(err) {
      if(!valid()) return;
      if(b.dataset.op==='train') setCheck('提交未确认 · 请核对任务记录');
      if(b.dataset.op==='check'||b.dataset.op==='train') $('#wb-confirm').textContent=err.message;
      note(err.message);
    } finally {busy=false;}
  };
  host.addEventListener('keydown',event=>{
    if(event.key==='Enter' && event.target.matches('#wb-plan input')) event.preventDefault();
  },opts);
  load().then(()=>{if(valid())note('');}).catch(err=>note(err.message));
  return ()=>{draftCache?.keep();clearTimeout(timer);controller.abort();disposeMotion(host);host.onclick=null;host.oninput=null;};
}
