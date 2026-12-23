import {drawRepairCrop} from './training-repair-canvas.js';
import {bindParts,foreground,layerPanel,lockHint,names,originalPoint,partPanel,templateSpec} from './training-parts.js';
import { applyProposal, overlay, fitButton, fitPanel, fitVersion, locateRequest, protectionPanel, resolvedEdit, setupFit, showPreview } from './training-fit.js';
import { request, send } from '../../api.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';
import { fullReference as full } from './training-review.js';

const targets={crown:'发冠',pendant:'腰饰',sword:'佩剑',other:'其他细节'};
const jobImage=id=>'/api/jobs/'+id+'/artifacts/0';
const original=item=>item.ref?full(item.ref):jobImage(item.job);
const button=(id,label,extra='')=>`<button type="button" class="btn" data-op="fill-repair-${id}" ${extra}>${label}</button>`;
const board=(name,label)=>`<div data-board="${name}">
  <div class="wb-line"><strong>${label}</strong><select data-shape aria-label="${label}选区方式"><option value="rect">拖动框选</option><option value="polygon">逐点描边</option></select>
    <button type="button" class="btn" data-undo>撤销</button></div>
  <div class="wb-draw"><img alt="${label}" draggable="false"><svg aria-hidden="true"><polygon/></svg></div>
  ${name==='target'?protectionPanel+layerPanel:''}
  <label>原图坐标 <input data-points placeholder="左上 x,y 右下 x,y" autocomplete="off"></label>
  </div>`;

export function repairEditor(item) {
  if(!item.proof || !Array.isArray(item.repair_refs)) return '';
  return `<details class="wb-repair"><summary>局部修复${item.repair_count?' · 已采用 '+item.repair_count+' 次':''}</summary>
    <div class="wb-fields"><label>目标<select data-target>${Object.entries(targets).map(([v,t])=>`<option value="${v}">${t}</option>`).join('')}</select></label>
    <label>道具参考<select data-reference><option value="">不使用参考</option><option value="@current">从待修图取样 · 覆盖旧痕</option>${item.repair_refs.map((ref,i)=>`<option value="${esc(ref)}">#${i+1} ${esc(ref.split('/').pop())}</option>`).join('')}</select></label></div>
    ${fitPanel()}${partPanel(item)}
    <p data-manual-help>每次只圈一个部件，避开脸、头发与握剑的手。描边至少三点，自动闭合。可手填多组 x,y，用空格分隔。</p>
    <div class="wb-boards">${board('target','待修图')}${board('guide','道具参考')}</div>
    ${fitButton}
    <div data-alignment hidden><div class="wb-line"><label>顺时针旋转 ° <input type="number" min="-180" max="180" value="0" data-angle></label>
      <label><input type="checkbox" data-lock checked> 保留参考内部细节，只重绘接缝与剩余选区</label></div>
      <p data-align-help>清除旧痕时，取同图邻近干净底色或衣料。参考会缩放到目标外框。先检查比例和朝向，尤其留意旧簪尾和剑格是否完全覆盖。</p></div>
    <div class="wb-fields"><label>重绘强度<input type="number" data-denoise value="0.28" min="0.12" max="0.85" step="0.01"></label>
      <label>种子<input type="number" data-seed value="42" min="0" max="2147483647"></label></div>
    <textarea rows="2" data-prompt aria-label="重绘提示词" maxlength="512" placeholder="英文局部描述，留空使用道具模板"></textarea>
    <div class="wb-line">${button('preview','预览选区与接缝')}${button('queue','本机重绘')}</div>
    <div data-preview class="wb-local-pair"></div>
    <details><summary>导入外部修复结果</summary><p>仅接受同尺寸完整 PNG，选区外和锁定细节必须逐像素相符。请如实选择采用过的参考图。</p>
      <div class="wb-line"><input type="file" accept="image/png" data-result aria-label="完整修复图">${button('import','导入对照')}</div></details>
    </details>`;
}

function parse(text) {
  return text.trim()?text.trim().split(/\s+/).map(pair=>pair.split(',').map(v=>/^\d+$/.test(v)?Number(v):NaN)):[];
}

function installBoard(box,reset) {
  const image=box.querySelector('img'), svg=box.querySelector('svg'), input=box.querySelector('[data-points]');
  const mode=box.querySelector('select');
  let start=null;
  function paint(points){
    const [a,b]=points;
    const outline=points.length===2&&mode.value==='rect'&&!box.hasAttribute('data-axis')?[a,[b[0],a[1]],b,[a[0],b[1]]]:points;
    svg.querySelector('polygon').setAttribute('points',outline.map(p=>p.join(',')).join(' '));
    svg.querySelectorAll('circle').forEach(dot=>dot.remove());
    for(const [x,y] of points){
      const dot=document.createElementNS('http://www.w3.org/2000/svg','circle');
      dot.setAttribute('cx',x);
      dot.setAttribute('cy',y);
      dot.setAttribute('r',Math.max(image.naturalWidth/240,1));
      svg.append(dot);
    }
  }
  function show(points){
    input.value=points.map(p=>p.join(',')).join(' ');
    paint(points);
    reset();
  }
  function coord(e){
    return originalPoint(image,e);
  }
  svg.onpointerdown=e=>{
    if(e.button!==0||!image.naturalWidth||!image.complete) return;
    const point=coord(e);
    if(!point)return;
    if(mode.value==='polygon'){
      const points=parse(input.value);
      if(points.length<64&&points.every(validPoint)) show([...points,point]);
    } else {
      if(svg.hasPointerCapture(e.pointerId)===false && e.isTrusted) svg.setPointerCapture(e.pointerId);
      start=point;
      show([start]);
    }
  };
  svg.onpointermove=e=>{if(start) show([start,coord(e)]);};
  svg.onpointerup=e=>{if(start) show([start,coord(e)]);start=null;};
  svg.onpointercancel=()=>{start=null;show([]);};
  mode.onchange=()=>show([]);
  box.querySelector('[data-undo]').onclick=()=>show(mode.value==='polygon'?parse(input.value).filter(validPoint).slice(0,-1):[]);
  input.oninput=()=>{
    const points=parse(input.value);
    paint(points.length<=64&&points.every(validPoint)?points:[]);
  };
  image.onload=()=>svg.setAttribute('viewBox',`0 0 ${image.naturalWidth} ${image.naturalHeight}`);
  return url=>{
    start=null;
    show([]);
    box.hidden=!url;
    if(url) image.src=url;
    else image.removeAttribute('src');
  };
}

const validPoint=p=>p.length===2&&p.every(Number.isInteger);
function readBoard(box){
  const points=parse(box.querySelector('[data-points]').value);
  const polygon=box.querySelector('select').value==='polygon';
  if(!points.every(validPoint)||points.length>64||(polygon?points.length<3:points.length!==2))
    throw Error((box.dataset.board==='target'?'待修图':'参考图')+(polygon?'请沿轮廓选 3 到 64 个点':'请拖动框选两个对角'));
  return points;
}

function editSpec(card,item){
  const get=k=>card.querySelector('[data-'+k+']');
  const ref=get('reference').value;
  return {proof:item.proof,foreground:foreground(card),target:get('target').value,points:readBoard(get('board=target')),
    guide:ref?{ref,points:readBoard(get('board=guide')),angle:get('angle').valueAsNumber,lock:get('lock').checked}:null,
    prompt:get('prompt').value,denoise:get('denoise').valueAsNumber,seed:get('seed').valueAsNumber};
}

export function repairReview(item) {
  const draft=item.repair, stats=draft.stats;
  const active=['queued','starting','running','cancel_requested'].includes(draft.status);
  const label=names[draft.edit.part?.component]||targets[draft.edit.target];
  const discard=button('discard','放弃修复，保留原图');
  if(active) return `<p>正在重绘${label}，可离开本页。</p><button type="button" class="btn" data-op="cancel" data-id="${draft.job}">取消作业 #${draft.job}</button>`;
  if(!draft.proof||!stats) return `<p>${esc(draft.error||'未取得可核验结果，可放弃后重试')}</p>${discard}`;
  const after=draft.ref?full(draft.ref):jobImage(draft.job);
  const pair=(url,name)=>`<figure><figcaption>${name}</figcaption><a href="${url}" target="_blank" rel="noopener"><canvas aria-label="${name}"></canvas></a></figure>`;
  return `<section class="wb-repair"><strong>${label} · 局部对照</strong>
    <p>${draft.job?'本机重绘 #'+draft.job:'外部导入'} · 选区内变化 ${stats.changed} / ${stats.selected} 像素 · 区外 ${stats.outside}${stats.covered?' · 前景保留 '+stats.covered+' 像素':''}${stats.locked&&!draft.edit.part?' · 参考锁定 '+stats.locked+' 像素':''}</p>
    ${draft.edit.part?lockHint(stats.locked)+`<p>模板 #${draft.edit.part.template} · v${draft.edit.part.version} · ${label} · 参考区间 ${(draft.edit.part.span||[0,100]).join('–')}%</p>`:''}
    ${stats.layers?`<p>手指保护 ${stats.layers.hands||0} 像素 · 袖口保护 ${stats.layers.sleeves||0} 像素</p>`:''}
    <div class="wb-line"><label>同步查看 <select data-zoom><option value="context">局部及周边</option><option value="bounds">放大选区</option><option value="full">全图</option></select></label>
    ${draft.edit.guide?`<a href="${draft.edit.guide.ref==='@current'?original(item):full(draft.edit.guide.ref)}" target="_blank" rel="noopener">查看道具参考原图</a>`:''}</div>
    <div class="wb-local-pair">${pair(original(item),'修复前')}${pair(after,'修复后')}</div>
    <p>点图打开完整原图。核对接缝、旧轮廓残留、佩剑方向和挂点。采用后仍需重新审核四项。</p>
    <div class="wb-targets"><label><input type="checkbox" data-local-check="detail">细节、遮挡与挂点正确</label>
    <label><input type="checkbox" data-local-check="outside">脸、发色和侧身姿态保持一致</label></div>
    <textarea data-local-note aria-label="修复意见" maxlength="300" rows="2" placeholder="记录观察到的细节或返工原因（选填）"></textarea>
    <div class="wb-line">${button('adopt','采用并重新审核','disabled')}${discard}</div></section>`;
}

function compareImages(card,draft){
  const zoom=card.querySelector('[data-zoom]'), stats=draft.stats;
  const images=Array.from(card.querySelectorAll('.wb-local-pair canvas'),canvas=>({canvas,img:new Image()}));
  const checks=card.querySelectorAll('[data-local-check]');
  function sync(){
    const ready=images.every(({img})=>img.complete&&img.naturalWidth===stats.size[0]&&img.naturalHeight===stats.size[1]);
    card.querySelector('[data-op=fill-repair-adopt]').disabled=!ready||!Array.from(checks).every(c=>c.checked);
    if(!ready) return;
    const rect=zoom.value==='full'?[0,0,...stats.size]:stats[zoom.value];
    for(const {img,canvas} of images) drawRepairCrop(canvas,img,rect);
  }
  zoom.onchange=sync;
  checks.forEach(c=>{c.onchange=sync;});
  for(const {img,canvas} of images){
    img.onload=sync;
    img.onerror=()=>{card.querySelector('[data-fill-status]').textContent='完整图读取失败，请刷新后重试或放弃本次修复。';};
    img.src=canvas.parentElement.href;
  }
}

export function mountRepair(card,item){
  const editor=card.querySelector('details.wb-repair');
  if(card.querySelector('[data-zoom]')) compareImages(card,item.repair);
  if(!editor) return;
  const reset=setupFit(card);
  const select=editor.querySelector('[data-reference]');
  const guide=installBoard(editor.querySelector('[data-board=guide]'),reset);
  const target=installBoard(editor.querySelector('[data-board=target]'),reset);
  guide('');
  select.onchange=()=>{
    guide(select.value==='@current'?original(item):select.value?full(select.value):'');
    editor.querySelector('[data-alignment]').hidden=!select.value;
  };
  bindParts(card,item,{parse,reset,overlay});
  editor.ontoggle=()=>{
    if(editor.open&&!editor.querySelector('[data-board=target] img').hasAttribute('src')) target(original(item));
  };
}

export async function repairAction({op,card,item,path,opts,valid,reload,note}){
  const action=op.slice('fill-repair-'.length), url=path+'/repair';
  const current=()=>valid()&&card.isConnected;
  if(action==='template'||action==='remove'){
    const body=templateSpec(card,item.proof,parse,action==='remove'?'remove':'save');
    const exists=item.templates?.find(t=>t.id===body.template);
    const replacing=body.view?exists?.views?.[body.component]?.[body.view]!==undefined:exists&&body.component in exists.parts;
    if(replacing){
      const verb=action==='remove'?'移除':'更新';
      const target=body.view?'此视角':action==='remove'?'此部件及其附加视角':'此部件';
      if(!await confirmDanger({body:verb+target+'会使使用旧版的待审修复失效，原图保留。继续吗？'})||!current())return;
    }
    const result=await send('POST',url+'/template',body,opts);
    if(!current())return;
    await reload();
    if(!valid())return;
    const next=document.querySelector('[data-candidate="'+item.id+'"]');
    if(!next?.querySelector('details.wb-repair'))return;
    next.querySelector('details.wb-repair').open=true;
    const set=(selector,value)=>{
      const el=next.querySelector(selector);el.value=value;el.dispatchEvent(new Event('change'));
    };
    set('[data-fit-mode]','part');
    set('[data-preset]',result.id||'');
    set('[data-component]',body.component);
    if(body.view&&result.id){
      set('[data-part-view]',body.view);
      next.querySelector('[data-fill-status]').textContent=action==='remove'?'附加视角已移除，主视角保留':'附加视角已保存，自动跟踪可用。';
      return;
    }
    next.querySelector('[data-fill-status]').textContent=action==='remove'?'部件已移除':'部件已保存，可继续登记或贴合。';
    return;
  }
  if(action==='adopt'||action==='discard'){
    const {ticket,proof}=item.repair;
    const checked=Array.from(card.querySelectorAll('[data-local-check]:checked'),c=>c.dataset.localCheck);
    const reason=card.querySelector('[data-local-note]')?.value||'';
    note('正在核验版本…');
    await send('POST',url+'/review',{ticket,proof:item.proof,after:proof,action,checked,note:reason},opts);
  } else {
    const raw=editSpec(card,item);
    const version=fitVersion(card);
    if(action==='locate'){
      const body=locateRequest(card,raw);
      if(body.mode==='part'){
        body.part=templateSpec(card,item.proof,parse,'locate');
        body.seam=card.querySelector('[data-part-seam]').checked;
      }
      note('正在估算轮廓与角度…');
      const r=await send('POST',url+'/locate',body,opts);
      if(!current()) return;
      note('');
      if(version!==fitVersion(card)) return;
      applyProposal(card,r);
      const fullEdit=resolvedEdit(card,raw);
      if(fullEdit.preserve.length!==r.edit.preserve.length){
        const updated=await send('POST',url+'/preview',fullEdit,opts);
        if(current()&&version===fitVersion(card)) showPreview(card,updated);
      } else showPreview(card,r);
      return;
    }
    const edit=resolvedEdit(card,raw);
    if(action==='preview'){
      note('正在对齐参考…');
      const r=await send('POST',url+'/preview',edit,opts);
      if(!current()) return;
      note('');
      if(version===fitVersion(card)) showPreview(card,r);
      return;
    }
    if(action==='import'){
      const file=card.querySelector('[data-result]').files[0];
      if(!file||file.size>32*1024**2) throw Error('请选择不超过 32 MiB 的完整 PNG');
      const body=new FormData();
      body.append('file',file);
      body.append('spec',JSON.stringify(edit));
      note('正在检查选区外的像素…');
      await request(url+'/import',{method:'POST',signal:opts.signal,body},{timeoutMs:60000});
    } else if(action==='queue'){
      if(!await confirmDanger({body:`使用本机 ComfyUI 重绘${targets[edit.target]}？保留原图，完成后先做局部对照。`})||!current()||version!==fitVersion(card)) return;
      note('正在提交局部重绘…');
      await send('POST',url,edit,{...opts,timeoutMs:60000});
    } else throw Error('未知修复操作');
  }
  if(current()) await reload();
}
