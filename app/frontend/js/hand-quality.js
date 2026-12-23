/** Shared grip checks for the project sample library and training studio. */
import {get,request,send} from './api.js';
import {store} from './store.js';
import {escapeHtml as esc,confirmDanger} from './util.js';

const names={reversal:'左右手不符',wrist:'疑似折腕',grip:'握持异常',switch:'手型突变'};
const side={Right:'右',Left:'左'};
const label=h=>side[h.arm]+'臂 · '+(side[h.hand]?side[h.hand]+'手':'手型待核');
const issues=h=>h.issues.map(k=>names[k]).join('、')||(!h.mirror?'待复核':'未见明显冲突');
function stats(r) {
  return '<div class="hq-counts">'+Object.entries(names).map(([k,name])=>
    `<span class="${r.counts[k]?'hq-risk':''}">${name} <b>${r.counts[k]}</b></span>`).join('')+'</div>';
}
function evidence(group) {
  if(!group.length)return '<p class="hint">没有可关联的手部证据，请复核原画。</p>';
  return [...group].sort((a,b)=>a.center[0]-b.center[0]).map(h=>
    `<p class="${h.issues.length?'hq-risk':''}">横坐标 ${Math.round(h.center[0])} · ${label(h)} · ${issues(h)}
    <small>${h.mirror?'镜像一致':'手型待确认'}${h.retry?' · 本帧补检':''} · ${h.angle==null?'腕角证据不足':'投影转角 '+h.angle+'°'} · 伸展指 ${h.extended}</small></p>`).join('');
}

function still(row,base,can) {
  const r=row.report, crop=r.focus?.box;
  function tile(key,title) {
    const url=base+'/'+row.id+'/'+key;
    const detail=crop?`<svg viewBox="${crop[0]} ${crop[1]} ${crop[2]-crop[0]} ${crop[3]-crop[1]}" role="img" aria-label="${title}局部">
       <image href="${url}" width="${r.size[0]}" height="${r.size[1]}"/></svg>`:`<img src="${url}" alt="${title}">`;
    return `<figure><a href="${url}" target="_blank" rel="noopener">${detail}${title} ↗</a></figure>`;
  }
  return `<div class="hq-top"><strong>${esc(row.title)}</strong><small>${esc(row.created)}</small></div>
    ${stats(r)}<div class="hq-compare">${tile('source','原始画面')}${row.proposed?tile('proposal','局部候选 · 待复核'):''}</div>
    ${row.focused?`<a target="_blank" rel="noopener" href="${base}/${row.id}/focus">查看原始截图 ↗</a>`:''}
    <div class="hq-signals">${evidence(r.rows[0])}</div>
    ${row.proposed?`<details><summary>候选复测 · 改动 ${r.repairs[0].pixels} 像素</summary>${evidence(r.repairs[0].after)}</details>`:
      '<p class="hint">未生成候选。请使用相同机位的正确握姿作为参考。</p>'}
    ${can?'<button type="button" class="btn sm" data-hq-delete>移出手部样本</button>':''}`;
}

function showClip(host,out,file,urls) {
  const r=out.report;
  const source=URL.createObjectURL(file);
  urls.push(source);
  let fixed;
  if(out.video){
    fixed=URL.createObjectURL(new Blob([Uint8Array.from(atob(out.video),c=>c.charCodeAt(0))],{type:'video/mp4'}));
    urls.push(fixed);
  }
  const jumps=[];
  for(const [k,name] of Object.entries(names)){
    for(let i=0;i<r.rows.length;i++){
      const has=f=>r.rows[f]?.some(h=>h.issues.includes(k));
      if(!has(i))continue;
      const first=i;
      while(has(i+1))i++;
      jumps.push(`<button class="btn sm" type="button" data-hq-jump="${first}">${name} ${first}${i>first?'–'+i:''}</button>`);
    }
  }
  host.innerHTML=`${stats(r)}
    <p class="hint">共 ${r.rows.length} 帧 · 无关联证据 ${r.unknown} 帧 · 候选改动 ${Object.keys(r.repairs).length} 帧 · 从 0 编号${r.limited?' · 已达复测次数上限':''}</p>
    ${r.unconfirmed?.length?'<p class="hq-risk">编码后未确认第 '+r.unconfirmed.join('、')+' 帧，已保留整段原画。</p>':''}
    <div class="hq-top">${jumps.join('')}</div>
    <div class="hq-compare"><figure><video muted controls playsinline src="${source}"></video>原片</figure>
    ${fixed?`<figure><video muted controls playsinline src="${fixed}"></video><a href="${fixed}" download="hand-proposal.mp4">保存静音候选</a></figure>`:''}</div>
    <label class="hq-top">同步定位<input aria-label="同步定位" type="range" min="0" max="${r.rows.length-1}" value="0"><output></output></label>
    <div class="hq-signals"></div>`;
  const slider=host.querySelector('input'),videos=host.querySelectorAll('video');
  function position(f){
    slider.value=f;
    host.querySelector('output').textContent='第 '+f+' 帧'+(r.repairs[f]?' · 已生成候选':' · 原画');
    host.querySelector('.hq-signals').innerHTML=evidence(r.rows[f]);
  }
  function jump(f){
    for(const v of videos){v.pause();v.currentTime=(f+.15)/r.fps;}
    position(f);
  }
  for(const b of host.querySelectorAll('[data-hq-jump]'))b.onclick=()=>jump(+b.dataset.hqJump);
  for(const v of videos)v.ontimeupdate=()=>{if(!v.paused)position(Math.min(r.rows.length-1,Math.floor(v.currentTime*r.fps)));};
  slider.oninput=()=>jump(+slider.value);
  position(0);
}

export function mountHands(host,pid,signal) {
  const can=store.can('review:sign');
  const path='/api/projects/'+pid+'/quality/',base=path+'hand-samples';
  const active=()=>host.isConnected&&!signal.aborted&&pid===store.currentId;
  const $=key=>host.querySelector('[data-hq-'+key+']');
  host.innerHTML=`<div class="hq-top"><strong>手部质检样本</strong><button type="button" class="btn sm" data-hq-refresh>刷新</button></div>
    <p class="hint">按人物肩肘与手指核对左右，点击异常区间定位。遮挡和透视会影响判断。候选不会覆盖原片或改变交付判定。</p>
    <div class="hq-grid"><div><div data-hq-list class="hq-top"></div>
    ${can?`<fieldset data-hq-tools><legend>检查握剑动作</legend>
      <label>全图 PNG 或短片 MP4<input data-hq-file type="file" accept="image/png,video/mp4"></label>
      <label>样本名称<input data-hq-name type="text" maxlength="100" placeholder="默认用文件名"></label>
      <label>局部截图 · 可选<input data-hq-focus type="file" accept="image/png"></label>
      <label>参考来源<select data-hq-reuse><option value="">自动查找邻帧 / 指定参考</option></select></label>
      <label>同机位正确握姿 · 可选<input data-hq-ref type="file" accept="image/png"></label>
      <button class="btn primary" type="button" data-hq-run disabled>检查并加入样本库</button>
      <small>静态全图入库。视频仅预览，支持 H.264，最多 121 帧、32 MiB。</small>
    </fieldset>`:''}</div>
    <article><p data-hq-status class="hint" role="status"></p><div data-hq-result></div></article></div>`;
  const result=$('result'), status=$('status'), urls=[];
  let generation=0, busy=false, items=[];
  function clear(){
    result.querySelectorAll('video').forEach(v=>{v.pause();v.removeAttribute('src');v.load();});
    urls.splice(0).forEach(u=>URL.revokeObjectURL(u));
    result.replaceChildren();
  }
  signal.addEventListener('abort',clear,{once:true});
  function lock(value){
    busy=value;
    $('refresh').disabled=value;
    if(can)$('tools').disabled=value;
    for(const b of $('list').children)b.disabled=value;
  }
  function show(row){
    if(!active())return;
    clear();
    for(const b of $('list').children)b.setAttribute('aria-pressed',String(+b.dataset.hqId===row.id));
    result.innerHTML=still(row,base,can);
    status.textContent='项目内独立样本 · 不计入成片策略分母';
    if(can)$('delete').onclick=async()=>{
      if(busy||!await confirmDanger({title:'移出手部样本',body:row.title+' 将从项目样本库移出，无法撤销。',okText:'确认移出'})||!active())return;
      await execute(async()=>{await send('DELETE',base+'/'+row.id,undefined,{signal});await load();});
    };
  }
  async function load(select){
    const data=await get(base,{signal});
    if(!active())return;
    items=data.items;
    $('list').replaceChildren(...items.map(row=>{
      const b=document.createElement('button');
      b.type='button';b.className='btn sm';b.dataset.hqId=row.id;b.textContent=row.title;
      b.onclick=()=>{if(!busy)show(row);};return b;
    }));
    if(can){
      const pick=$('reuse');pick.length=1;
      for(const item of items)if(item.proposed)pick.add(new Option(item.title,item.id));
      $('ref').disabled=false;
    }
    const row=items.find(r=>r.id===select)||items[0];
    if(row)show(row);else status.textContent='本项目还没有手部样本。';
  }
  async function execute(job){
    if(!active()||busy)return;
    const rev=++generation;
    lock(true);clear();status.textContent='正在读取或复核画面…';
    try{await job();}catch(e){if(active()&&generation===rev)status.textContent=e.message;}
    finally{if(active()&&generation===rev)lock(false);}
  }
  $('refresh').onclick=()=>execute(load);
  if(can){
    const video=()=>/\.mp4$/i.test($('file').files[0]?.name||'')||$('file').files[0]?.type==='video/mp4';
    $('tools').onchange=()=>{
      clear();
      status.textContent='';
      for(const b of $('list').children)b.setAttribute('aria-pressed','false');
      for(const key of ['name','focus'])$(key).closest('label').hidden=video();
      $('ref').disabled=!!$('reuse').value;
      $('run').disabled=!$('file').files.length;
      $('run').textContent=video()?'检查短片 · 不入库':'检查并加入样本库';
    };
    $('run').onclick=()=>execute(async()=>{
      const file=$('file').files[0],body=new FormData(), clip=video();
      body.set('file',file);
      if(!clip){
        body.set('title',$('name').value.trim()||file.name.slice(0,100));
        if($('focus').files[0])body.set('focus',$('focus').files[0]);
      }
      if($('reuse').value)body.set('reuse',$('reuse').value);
      else if($('ref').files[0])body.set('reference',$('ref').files[0]);
      const out=await request(clip?path+'hand-check':base,{method:'POST',signal,body},{timeoutMs:500000});
      if(!active())return;
      if(!clip){await load(out.id);return;}
      status.textContent=out.video?'短片检查完成 · 编码后已复测改动帧，拖动滑块同步定位':'短片检查完成 · 未输出候选，保留原片';
      showClip(result,out,file,urls);
    });
  }
  execute(load);
}

export function bindHands(root,pid,signal){
  const toggle=root.querySelector('[data-hq-open]'),host=root.querySelector('[data-hand-check]');
  let controller;
  function close(){
    controller?.abort();
    controller=null;
    host.hidden=true;
    host.replaceChildren();
    toggle.setAttribute('aria-expanded','false');
  }
  toggle.onclick=()=>{
    if(!host.hidden)return close();
    if(signal.aborted)return;
    controller=new AbortController();
    toggle.setAttribute('aria-expanded','true');
    host.hidden=false;
    mountHands(host,pid,controller.signal);
  };
  signal.addEventListener('abort',close,{once:true});
}
