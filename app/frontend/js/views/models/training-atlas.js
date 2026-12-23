import {get,request,send} from '../../api.js';
import {escapeHtml as esc,confirmDanger} from '../../util.js';
import {motionEditor,mountMotion,trackMotion,disposeMotion} from './training-motion.js';

const names={guard:'剑格正面',side:'剑格斜侧',grip:'剑柄',sheath:'鞘身正面',end:'鞘口端面',reverse:'鞘身背面'};

export function mountAtlas(host,endpoint,opts,valid,subjects) {
  const toggle=host.querySelector('[data-atlas-open]'), panel=host.querySelector('[data-atlas]');
  const list=endpoint+'/atlases';
  let seq=0, current, link;
  const el=key=>panel.querySelector('[data-atlas-'+key+']');
  const live=n=>valid()&&n===seq&&!panel.hidden;
  function clear() {
    seq++;
    disposeMotion(panel);
    current=null;
    if(link)URL.revokeObjectURL(link);
    link=null;
    el('content')?.replaceChildren();
  }
  function status(text) { if(valid()&&el('note')) el('note').textContent=text; }
  function refreshError(e,n) { if(live(n)) status(e.message); }
  async function show(items,id) {
    clear();
    const n=seq;
    const item=items.find(s=>s.id===Number(id));
    if(!item){status('还没有标准图。选择角色，导入包含六个视角的 .fvprop 标准包。');return;}
    status('正在核对参考图…');
    const path=list+'/'+item.id;
    try {
      const saved=await get(path,opts);
      if(!live(n))return;
      if(saved.proof!==item.proof||saved.version!==item.version)throw Error('标准图已变化，请重新读取');
      const pack=JSON.parse(saved.package);
      const card=el('content');
      const layers=pack.views;
      const preview={atlas:true,binding:saved.binding,character:item.character,proof:item.proof,templates:[{...item,parts:{guard:true,sheath:true},views:{guard:{side:true},sheath:{end:true,reverse:true}}}]};
      link=URL.createObjectURL(new Blob([saved.package],{type:'application/json'}));
      card.innerHTML=`<div class="ls-head"><h3>${esc(item.character)} · ${esc(item.name)}</h3>
        <small>v${item.version} · ${item.approved?'已确认':'待复核'} · ${esc(item.proof.slice(0,10))}</small>
        <a class="btn" download="佩剑标准图.fvprop" href="${link}">导出标准包</a>
        <button class="btn" type="button" data-atlas-sign>${item.approved?'退回试用':'确认标准图'}</button></div>
        <div class="ls-atlas-grid">${Object.entries(names).map(([key,name])=>
          `<button type="button" data-atlas-enlarge="${key}" aria-expanded="false">
            <img alt="${name}" src="data:image/png;base64,${layers[key].png}">
            <span>${name}</span><small>${layers[key].origin==='original'?'原图':'补绘'}</small></button>`).join('')}</div>
        <div hidden data-atlas-detail><img alt=""></div>
        ${motionEditor(preview)}`;
      current={item,path};
      mountMotion(card,preview);
      status(item.approved?'已确认的标准图仍只用于短片预览。':'可先预览。请核对补绘的纹样、方向与持剑手，确认后才标为标准。');
    }catch(e){refreshError(e,n);}
  }
  async function load(select) {
    clear();
    const n=seq;
    const picker=el('picker');
    picker.disabled=true;
    status('正在读取道具库…');
    try{
      const {items}=await get(list,opts);
      if(!live(n))return;
      picker.replaceChildren(...items.map(t=>new Option(t.character+' · '+t.name+' · '+(t.approved?'已确认':'待复核')+' · '+t.proof.slice(0,6),t.id)));
      if(select)picker.value=String(select);
      picker.disabled=!items.length;
      picker.onchange=()=>show(items,picker.value);
      await show(items,picker.value);
    }catch(e){refreshError(e,n);}
  }
  toggle.onclick=()=>{
    panel.hidden=!panel.hidden;
    toggle.setAttribute('aria-expanded',String(!panel.hidden));
    if(panel.hidden){clear();panel.replaceChildren();return;}
    panel.innerHTML=`<div class="ls-head"><h2>道具标准图</h2>
      <label>查看 <select data-atlas-picker></select></label>
      <button type="button" class="btn" data-atlas-refresh>刷新图库</button></div>
      <details><summary>导入标准包</summary>
        <div class="ls-line"><label>所属角色 <select data-atlas-owner><option value="">选择角色</option>
          ${subjects().filter(a=>a.kind==='character').map(a=>`<option value="${a.id}">${esc(a.name)}</option>`).join('')}</select></label>
          <input type="file" aria-label="标准图文件" accept=".fvprop" data-atlas-file>
          <button type="button" class="btn" data-atlas-import>导入试用</button></div>
        <small>仅导入独立道具参考包，最大 4 MiB。不会加入训练集。每个角色的相同内容只保存一次。</small>
      </details>
      <p role="status" data-atlas-note></p>
      <div data-atlas-content></div>`;
    load();
  };
  panel.oninput=e=>e.stopPropagation();
  panel.onclick=async e=>{
    e.stopPropagation();
    const button=e.target.closest('button');
    if(!button||button.disabled||!valid())return;
    const n=seq;
    try{
      if(button.matches('[data-atlas-refresh]'))return load();
      if(button.matches('[data-atlas-import]')){
        const asset=el('owner').value,file=el('file').files[0];
        if(!asset||!file||file.size>4194304)throw Error('请选择所属角色和 4 MiB 内的标准包');
        const body=new FormData();
        body.append('asset',asset);body.append('file',file);
        button.disabled=true;
        const result=await request(list,{method:'POST',body,signal:opts.signal});
        if(live(n)){el('file').value='';await load(result.id);}
        return;
      }
      if(!current)return;
      const {item,path}=current;
      if(button.matches('[data-atlas-sign]')){
        button.disabled=true;
        const text=item.approved?'退回试用，保留全部视角':'已核对六张图，确认为该角色的道具标准';
        if(!await confirmDanger({title:item.character+' · '+item.name,body:text+'？',okText:'确认'})||!live(n))return;
        await send('POST',path+'/review',{version:item.version,proof:item.proof,approved:!item.approved},opts);
        if(live(n))await load(item.id);
      }else if(button.matches('[data-atlas-enlarge]')){
        const show=button.getAttribute('aria-expanded')!=='true';
        for(const b of panel.querySelectorAll('[data-atlas-enlarge]'))b.setAttribute('aria-expanded',String(b===button&&show));
        el('detail').hidden=!show;
        el('detail').replaceChildren(button.querySelector('img').cloneNode());
      }else if(button.matches('[data-op="fill-track"]')){
        await trackMotion({card:el('content'),path,opts,valid:()=>live(n)});
      }
    }catch(err){refreshError(err,n);}
    finally{if(button.isConnected&&button.matches('[data-atlas-import],[data-atlas-sign]'))button.disabled=false;}
  };
  opts.signal.addEventListener('abort',clear,{once:true});
}
