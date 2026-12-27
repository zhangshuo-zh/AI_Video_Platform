/** 权重按需盘点，完整性校验只在手动检查分片时进行。 */
import { get, send } from '../../api.js';
import { escapeHtml as esc } from '../../util.js';
import { action, bytes, icon, listView, shell, tag } from './storage-list.js';

export const inventory='/api/workbench/storage/inventory';
const partsPath='/api/workbench/downloads/parts';
const folders={base:'基础模型',lora:'LoRA',download:'托管下载'};
const dirState={ok:'已读取',partial:'未扫完',unavailable:'目录不可用'};

export function modelPanels(pid){
  return `<section class="sg-panel" data-sg-panel="weights" hidden>
    <div class="sg-title"><div><h3>${icon('models')}模型权重</h3><p>按已配置目录只读盘点，硬链接只计一次。版本按当前项目的文件名匹配。</p></div>
    <div class="sg-actions">${action('repo','模型仓库 ↗')}${pid?action('training','训练中心 ↗'):''}${action('weights','重新盘点')}</div></div>
    <div class="sg-stats" data-sg-sources role="status"></div>
    <div data-weights hidden>${shell('权重','文件名、模型名、训练号',[['','全部目录'],...Object.entries(folders),['match','有同名版本']])}</div>
    <p class="sg-foot">基础模型与 LoRA 最多查看四级子目录，托管下载只看顶层。每个目录树最多检查 1.2 万个条目，跳过隐藏项与符号链接。文件名匹配不能证明内容一致。</p>
  </section>
  <section class="sg-panel" data-sg-panel="cache" hidden>
    <div class="sg-title"><div><h3>${icon('sub-grid')}缩略图缓存 <span data-sg-memory></span></h3>
    <p>仅清空当前 API 进程内存，下次查看时重建。原图保留，磁盘空间不变。</p></div>
    ${action('clear','清空缩略图','disabled')}</div>
    <div class="sg-title"><div><h3>${icon('sub-box')}下载分片</h3>
    <p>检查完整模型并逐段比对，耗时取决于文件大小。续传中、未登记、占用或校验失败的分片会保留。</p></div>
    ${action('scan','检查分片','','primary')}</div>
    <p data-sg-parts role="status" class="sg-stats">尚未检查 · 只检查平台管理的本机下载。</p>
    <div id="wb-parts" hidden>${shell('分片','下载名、登记编号',[['','全部下载'],['eligible','已核验'],['keep','需保留']])}</div>
  </section>`;
}

function weightRow(item){
  const v=item.version;
  return `<div role="listitem" class="sg-row">
    <span class="sg-kind">${icon(item.kind==='lora'?'sub-train':'sub-box')}</span>
    <div class="sg-name"><strong>${esc(item.name)}</strong><small>${tag(folders[item.kind])}
      ${new Date(item.modified*1000).toLocaleDateString('zh-CN')} ${v?' · 同名'+(v.tier==='release'?'正式版':'试验版')+' #'+v.id+' · '+esc(v.name):''}</small></div>
    <b>${bytes(item.bytes)}</b>
    <div class="sg-actions">${v?action('version','查看版本 ↗',`data-point-id="${v.id}-${v.checkpoint_step}"`):
      action(item.kind==='lora'?'repo':'catalog','模型仓库 ↗','','ghost')}</div></div>`;
}

function partRow(item){
  const ok=!item.reason&&item.proof;
  return `<div role="listitem" class="sg-row">
    <span class="sg-kind">${icon(ok?'sub-shield-check':'sub-pin')}</span>
    <div class="sg-name"><strong>${esc(item.name)}</strong><small>${tag(ok?'已核验':'保留',ok?'good':'')}
      ${esc(item.reason||'完整模型与冗余分片一致')}</small></div><b>${ok?bytes(item.bytes):'—'}</b>
    <div class="sg-actions">${ok?action('remove','清理分片',`data-item="${item.index}"`,'danger'):''}</div></div>`;
}

export function modelStorage(host,{pid,valid,perform,opts,loadSpace}){
  const q=s=>host.querySelector(s), weightBox=q('[data-weights]'), partBox=q('#wb-parts');
  let parts=[],ready=false,scanning=false;
  const weights=listView(weightBox,{row:weightRow,empty:'在可读取目录内没有找到常见权重文件。',
    match:(r,m)=>!m||(m==='match'?!!r.version:r.kind===m)});
  const downloads=listView(partBox,{row:partRow,empty:'没有发现平台管理的下载分片。',
    match:(r,m)=>!m||m===(r.reason?'keep':'eligible')});
  async function checkWeights(){
    const button=q('[data-op=weights]'), status=q('[data-sg-sources]');
    if(button.disabled)return;
    button.disabled=true;
    weightBox.hidden=true;
    status.textContent='正在盘点本机目录…';
    try{
      const result=await get(inventory+'?weights=true'+(pid?'&project_id='+pid:''),opts);
      if(!valid())return;
      status.innerHTML=result.sources.map(r=>{
        const n=result.items.filter(x=>x.kind===r.kind).length;
        return tag(`${folders[r.kind]} · ${r.status==='ok'?n+' 个':dirState[r.status]}${r.skipped?' · 跳过 '+r.skipped:''}`,r.status==='ok'?'':'warm');
      }).join(' ');
      weights.replace(result.items.map(r=>({...r,date:r.modified,search:[r.name,r.version?.name,r.version?.id].join(' ')})));
      ready=true;
      weightBox.hidden=false;
    }catch(e){if(valid())status.textContent='读取失败，请重新盘点。'+e.message;}
    finally{button.disabled=false;}
  }
  async function scan(){
    if(scanning)return;
    scanning=true;
    const status=q('[data-sg-parts]'), button=q('[data-op=scan]');
    button.disabled=true;
    partBox.hidden=true;
    parts=[];
    downloads.replace([]);
    status.textContent='正在核对完整模型和分片，请稍候…';
    try{
      const result=await get(partsPath,opts);
      if(!valid())return;
      parts=result.items;
      downloads.replace(parts.map((r,index)=>({...r,index,name:r.name||r.id,search:[r.name,r.id].join(' '),bytes:r.reason?null:r.bytes})));
      status.textContent=`${result.eligible} 项可清理 · ${bytes(result.bytes)}　${parts.length-result.eligible} 项保留 · 清理分片后无法恢复`;
      partBox.hidden=false;
      button.textContent='重新检查';
    }catch(e){if(valid())status.textContent='检查中断，请重新检查。'+e.message;}
    finally{button.disabled=scanning=false;}
  }
  // 分片没有可靠的创建日期，不提供无效的时间排序。
  partBox.querySelector('option[value=date]').remove();
  function open(op,b){
    if(op==='scan')return scan();
    if(op==='weights')return checkWeights();
    if(op==='clear')return perform(b,{title:'清空缩略图缓存？',okText:'清空内存缓存',danger:false,
      body:'仅清空当前 API 进程的缩略图，下次查看时重新生成。'},async()=>{
      await send('POST','/api/workbench/storage/clear-previews?confirm=thumbnails',{},opts);
      return '已清空当前进程的缩略图缓存，原图保留。';
    },loadSpace);
    if(op!=='remove')return;
    const r=parts[b.dataset.item];
    if(!r?.proof||r.reason||scanning)return;
    return perform(b,{title:'永久清理下载分片？',okText:'清理分片',
      body:`${esc(r.name)} · ${bytes(r.bytes)}<br>只移除已核验的冗余分片，完整模型保留。分片无法恢复。`},async()=>{
      const result=await send('POST',partsPath+'/'+r.id,{proof:r.proof},opts);
      return '已移除分片 '+bytes(result.removed)+'。'+(result.reason||'完整模型保留。');
    },()=>Promise.all([scan(),loadSpace()]));
  }
  return {open,show:()=>{if(!ready)checkWeights();}};
}
