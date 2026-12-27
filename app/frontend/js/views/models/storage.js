/** 项目文件与可恢复隔离区。全站废片、模型目录和下载校验独立按需加载。 */
import { ASSET_KIND_LABELS } from '../../enums.js';
import { get, send } from '../../api.js';
import { gotoEntry } from '../../goto.js';
import { getParam } from '../../navstate.js';
import { store } from '../../store.js';
import { projectLabel } from '../../project-label.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';
import { setAssetDetailSection } from '../asset-entry.js';
import { mountGc } from './storage-gc.js';
import { inventory, modelPanels, modelStorage } from './storage-models.js';
import { action, bytes, icon, listView, shell, statusLabel, tag, total, types } from './storage-list.js';

const kinds={temp:'临时',preview:'预览',intermediate:'中间版本',delivery:'正式或未分类'};
const fileModes=[['','全部文件'],['eligible','可隔离'],['pin','手动保留'],['protected','不可隔离'],['asset','资产参考图'],...Object.entries(kinds)];
const tabs=[['files','项目文件','projects'],['weights','模型权重','sub-box'],['cache','缓存清理','sub-grid'],['gc','废片清理','sub-film'],['archive','隔离恢复','retry']];

function layout(pid){
  return `<div class="sg-context"><strong>${esc(projectLabel(store.current, store.projects)||'未选择项目')}</strong>
    <div class="sg-actions">${pid?action('assets','资产中心 ↗'):action('catalog','模型仓库 ↗')}
    ${action('monitor','平台监控 ↗')}${action('refresh',icon('retry')+'刷新','title="刷新磁盘与项目文件"')}</div></div>
    <div class="sg-overview">
      <div class="sg-volume" data-space>正在读取存储卷…</div>
      <button type="button" class="sg-metric" data-jump="files">项目产物<strong data-files>—</strong><small data-eligible>—</small></button>
      <button type="button" class="sg-metric" data-jump="archive">项目隔离区<strong data-archive>—</strong><small data-restores>隔离仍占空间</small></button>
      <button type="button" class="sg-metric" data-jump="gc">全站废片估算<strong data-reclaim>—</strong><small data-cache>—</small></button>
    </div>
    <div class="sg-tabs" data-storage-tabs role="group" aria-label="存储分类">
      ${tabs.map(([key,label,symbol])=>`<button type="button" data-storage-tab="${key}" aria-pressed="false">${icon(symbol)}${label}</button>`).join('')}
    </div>
    <div id="wb-note" class="sg-note" role="status"></div>
    <div class="sg-body">
      <section class="sg-panel" data-sg-panel="files" hidden>
        <div class="sg-title sg-inline"><h3>${icon('projects')}项目文件</h3>
          ${pid?action('references','资产参考图','','ghost'):''}</div>
        <p class="sg-days" data-days></p>
        <p class="sg-note" data-read role="status"></p>
        <div data-files-list hidden>${shell('项目文件','文件、资产名、作业号',fileModes)}</div>
      </section>
      ${modelPanels(pid)}
      <section id="storage-cleaner" class="sg-panel" data-sg-panel="gc" hidden><div class="sg-gc" id="mc-gc-cleaner"></div></section>
      <section class="sg-panel" data-sg-panel="archive" hidden>
        <div class="sg-title"><div><h3>${icon('retry')}隔离恢复</h3><p>仅恢复本项目曾隔离的文件。恢复时复核内容，同名不覆盖，恢复后自动保留。永久删除的废片与分片无法在此找回。</p></div>
        ${action('recent','查看保留项')}</div>
        <p class="sg-note" data-read role="status"></p>
        <div data-archive-list hidden>${shell('隔离文件','文件名、作业号',[['','全部隔离项'],['ready','可恢复'],['issue','需检查']])}</div>
      </section>
    </div>`;
}

function assetRow(r){
  const unavailable=r.files.filter(f=>f.bytes==null).length;
  return `<div class="sg-row" role="listitem">
    <span class="sg-kind">${icon('assets')}</span><div class="sg-name"><strong>${esc(r.name)}</strong>
      <small>${tag(ASSET_KIND_LABELS[r.kind]||'资产')} ${r.files.length} 张参考图${unavailable?' · '+unavailable+' 张待核实':''} · ${esc(r.files.map(f=>f.name).join('、'))}</small></div>
    <b>${bytes(r.bytes)}</b><div class="sg-actions">${action('asset','查看参考图 ↗',`data-asset="${r.id}"`)}</div></div>`;
}

function fileRow(r){
  if(r.files)return assetRow(r);
  const archived=r.archived, allowed=!r.reason;
  const time=(archived?r.updated_at:r.created_at)?.slice(0,10);
  const job=store.can('job:read')?action('job','#'+r.job+' ↗',`data-job="${r.job}" aria-label="查看作业 #${r.job}"`,'ghost'):'#'+r.job;
  const label=archived?r.recoverable?'可恢复':'需检查':allowed?'可隔离':r.pinned?'已保留':'不可隔离';
  const kind=archived?'retry':r.pinned?'sub-pin':allowed?'sub-film':'sub-shield-check';
  const flag=tag(label,archived&&!r.recoverable?'warm':allowed||r.recoverable?'good':r.pinned?'accent':'');
  const state=r.status==='succeeded'?'成功':statusLabel[r.status]||r.status;
  const info=archived?'隔离于 '+time:[types[r.capability]||r.capability,state,time].filter(Boolean).join(' · ');
  const reason=r.reason==='手动保留'||r.recoverable?'':r.reason;
  const data=`data-item="${r.index}"`;
  const buttons=archived?action('restore','恢复原位',data+(r.recoverable?'':' disabled'),'primary'):
    (r.proof.length?action(r.pinned?'unpin':'pin',r.pinned?'取消保留':'保留',data):'')+
    (allowed?action('isolate','移入隔离区',data):'');
  return `<div class="sg-row" data-output="${r.job}" role="listitem">
    <span class="sg-kind">${icon(kind)}</span>
    <div class="sg-name"><strong>${esc(r.name)}</strong><small>${flag} ${esc(kinds[r.kind])} · ${esc(info)}${reason?' · '+esc(reason):''}</small></div>
    <b>${bytes(r.bytes)}</b><div class="sg-actions">${job}${buttons}</div></div>`;
}

function spaceBar({disk:d,floor}){
  if(!d.total_bytes)return '暂时无法读取存储卷容量，请刷新重试。';
  const low=d.free_bytes<floor;
  return `<div class="sg-line"><strong>${icon('sub-storage')}数据盘 · 已用 ${d.percent}%</strong>
    ${tag(low?'低于保留线':'可用 '+bytes(d.free_bytes),low?'warm':'good')}</div>
    <div class="sg-meter" role="meter" aria-label="数据盘占用率" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${d.percent}">
    <i style="width:${d.percent}%" class="${low?'low':''}"></i></div>
    <div class="sg-line"><small>${bytes(d.used_bytes)} / ${bytes(d.total_bytes)}</small><small>${low?'可用 '+bytes(d.free_bytes)+' · ':''}保留线 ${bytes(floor)}</small></div>`;
}

export function mountStorage(root,signal){
  const host=root.querySelector('#wb-panel'),pid=store.currentId,user=store.user;
  const valid=()=>host.isConnected&&!signal?.aborted&&user===store.user&&pid===store.currentId&&store.can('system:config');
  const opts={signal,timeoutMs:120000}, endpoint=`/api/workbench/${pid}/storage`;
  const q=s=>host.querySelector(s),all=s=>host.querySelectorAll(s);
  host.innerHTML=layout(pid);
  const note=q('#wb-note');
  const files=listView(q('[data-files-list]'),{row:fileRow,empty:'本项目还没有可查看的作业文件或参考图。',
    match:(r,m)=>!m||(r.files?m==='asset':m==='pin'?r.pinned:m==='protected'?!!r.reason:m==='eligible'?!r.reason:m===r.kind)});
  const archive=listView(q('[data-archive-list]'),{row:fileRow,empty:'隔离区为空。移入隔离区的项目文件会在这里显示。',
    match:(r,m)=>!m||r.recoverable===(m==='ready')});
  let outputs=[],gc,busy=false,revision=0,sample=0,tab='';
  const models=modelStorage(host,{pid,opts,valid,perform,loadSpace});
  async function loadSpace(){
    const mark=++sample;
    const clear=q('[data-op=clear]');
    clear.disabled=true;
    try{
      const data=await get(inventory,opts);
      if(!valid()||mark!==sample)return;
      q('[data-space]').innerHTML=spaceBar(data);
      q('[data-reclaim]').textContent=bytes(data.cache.reclaimable_bytes);
      q('[data-cache]').innerHTML=`${esc(String(data.cache.candidate_count))} 条 <span>· 作业目录 ${bytes(data.cache.total_bytes)}</span>`;
      const {count,limit}=data.thumbnails;
      q('[data-sg-memory]').textContent=`${count} / ${limit} 张`;
      clear.disabled=!count;
    }catch(e){
      if(!valid()||mark!==sample)return;
      q('[data-space]').textContent='磁盘读取失败，请刷新重试。'+e.message;
      q('[data-reclaim]').textContent='—';
      q('[data-cache]').textContent='读取失败';
      q('[data-sg-memory]').textContent='无法读取，请刷新';
    }
  }
  async function loadFiles(){
    const mark=++revision;
    outputs=[];
    for(const el of all('[data-read]'))el.textContent=pid?'正在核对文件…':'请先选择项目。';
    for(const el of all('[data-files-list],[data-archive-list]'))el.hidden=true;
    if(!pid)return;
    const references=q('[data-op=references]');
    references.disabled=true;
    try{
      const data=await get(endpoint,opts);
      if(!valid()||mark!==revision)return;
      outputs=data.items;
      const working=[],held=[];
      outputs.forEach((r,index)=>{
        const key=[r.name,r.job,r.provider,kinds[r.kind],r.reason].join(' ');
        (r.archived?held:working).push({...r,index,date:r.archived?r.updated_at:r.created_at,search:key});
      });
      const priority=r=>!r.reason?0:r.pinned?1:2;
      working.sort((a,b)=>priority(a)-priority(b));
      held.sort((a,b)=>Number(b.recoverable)-Number(a.recoverable)||b.updated_at.localeCompare(a.updated_at));
      const refs=data.assets.map(a=>({...a,bytes:a.files.every(f=>f.bytes===null)?null:total(a.files),
        search:[a.name,a.id,...a.files.map(f=>f.name)].join(' ')}));
      q('[data-files]').textContent=bytes(total(working));
      q('[data-eligible]').innerHTML=`${esc(String(data.eligible))} 项可隔离 <span>· ${bytes(data.bytes)}</span>`;
      q('[data-archive]').textContent=bytes(total(held));
      q('[data-restores]').textContent=`${held.filter(r=>r.recoverable).length} / ${held.length} 项可恢复`;
      const d=data.days;
      q('[data-days]').textContent=`临时 ${d.temp} 天 · 预览 ${d.preview} 天 · 中间版本 ${d.intermediate} 天。隔离可恢复，仍占空间。`;
      const missing=refs.some(r=>r.files.some(f=>f.bytes==null));
      references.textContent=`资产参考图 · ${missing?'已核实 ':''}${bytes(total(refs))}`;
      files.replace([...working,...refs]);
      archive.replace(held);
      for(const el of all('[data-read]'))el.textContent='';
      for(const el of all('[data-files-list],[data-archive-list]'))el.hidden=false;
      references.disabled=false;
    }catch(e){
      if(!valid()||mark!==revision)return;
      references.textContent='资产参考图';
      q('[data-days]').textContent='';
      for(const el of all('[data-files],[data-eligible],[data-archive],[data-restores]'))el.textContent='—';
      for(const el of all('[data-read]'))el.textContent='读取失败，请刷新重试。'+e.message;
    }
  }

  async function refresh(){
    q('[data-op=refresh]').disabled=true;
    await Promise.all([loadFiles(),loadSpace()]);
    if(valid()){
      q('[data-op=refresh]').disabled=false;
      host.dataset.storageReady='';
    }
  }
  function show(key){
    if(!tabs.some(([k])=>k===key))key='files';
    if(tab==='gc'&&key!=='gc')gc?.leave();
    tab=key;
    for(const panel of all('[data-sg-panel]'))panel.hidden=panel.dataset.sgPanel!==key;
    for(const button of all('[data-storage-tab]'))button.setAttribute('aria-pressed',String(button.dataset.storageTab===key));
    if(key==='weights')models.show();
    if(key==='gc'){
      if(!gc)gc=mountGc(q('#mc-gc-cleaner'),signal,{onChange:refresh});
      else gc.open();
    }
  }

  async function perform(button,confirm,write,reload){
    if(busy||!valid())return;
    busy=true;
    let started=false;
    try{
      if(confirm&&!await confirmDanger({...confirm,scope:host}))return;
      if(!valid()||!button.isConnected||button.closest('[hidden]'))return;
      started=true;
      host.setAttribute('aria-busy','true');
      button.disabled=true;
      note.textContent='正在复核，请稍候…';
      const message=await write();
      if(valid())note.textContent=message;
    }catch(e){
      if(valid())note.textContent='请核对最新记录。'+e.message;
    }finally{
      if(valid()&&started){
        await reload();
        if(valid()&&note.getBoundingClientRect().top<60)note.scrollIntoView({block:'start'});
      }
      host.removeAttribute('aria-busy');
      busy=false;
    }
  }

  function change(op,button){
    const row=outputs[button.dataset.item];
    if(!row||(op==='restore'&&!row.recoverable)||(op==='isolate'&&row.reason))return;
    const {job,name,proof}=row;
    const details={
      isolate:['移入隔离区？','移入隔离区','移出作业目录，可在隔离恢复中找回。不会释放磁盘空间。','已移入隔离区，可在「隔离恢复」找回。'],
      restore:['恢复到原位置？','恢复原位','核对文件内容，保留已有同名文件。恢复后自动保留。','已恢复原位并自动保留。'],
      unpin:['取消手动保留？','取消保留','不立即删除。符合清理条件的文件会重新进入可选清单。','已取消手动保留。'],
      pin:[null,null,null,'已手动保留，整条作业已排除在废片清理之外。'],
    }[op];
    const [title,okText,description,receipt]=details;
    const confirm=title&&{title,okText,danger:false,body:`作业 #${job} · ${esc(name)} · ${bytes(row.bytes)}<br>${description}`};
    return perform(button,confirm,async()=>{
      await send('POST',endpoint,{action:op,job,name,proof},opts);
      return name+' · '+receipt;
    },()=>{
      gc?.invalidate();
      if(tab==='gc')gc.open();
      return refresh();
    });
  }

  host.addEventListener('click',event=>{
    const b=event.target.closest('button');
    if(!b||!valid()||b.disabled||b.closest('.sg-gc'))return;
    const {storageTab,jump,op,asset,job,pointId}=b.dataset;
    if(storageTab||jump){
      if(jump==='files')files.reset();
      if(jump==='archive')archive.reset();
      show(storageTab||jump);
      if(matchMedia('(max-width:960px),(max-height:640px)').matches)q('[data-storage-tabs]').scrollIntoView({block:'start'});
      return;
    }
    if(busy)return;
    if(op==='references')return files.reset('asset');
    if(op==='recent'){show('files');return files.reset('pin');}
    if(op==='refresh'){
      gc?.invalidate();
      if(tab==='gc')gc.open();
      note.textContent='';
      return refresh();
    }
    if(op==='asset'||op==='assets')return gotoEntry({module:'assets',sub:0,asset_id:Number(asset)||undefined,
      onEnter:asset?()=>setAssetDetailSection('refs'):undefined});
    if(op==='repo'||op==='catalog')return gotoEntry({module:'models',sub:0,param:op==='repo'?'lora':undefined});
    if(op==='training'||op==='version')return gotoEntry({module:'models',sub:4,param:pointId?'v'+pointId:'queue'});
    if(op==='monitor')return gotoEntry({module:'monitor'});
    if(op==='job'&&store.can('job:read'))return gotoEntry({module:'generate',project_id:pid,job_id:Number(job)});
    if(['pin','unpin','restore','isolate'].includes(op))return change(op,b);
    models.open(op,b);
  });
  show(getParam('models'));
  refresh();
}
