import {escapeHtml as esc} from '../../util.js';

export const names={hilt:'剑柄',guard:'剑格',sheath:'剑鞘',pendant:'挂饰'};
// A small visible fragment can preserve colour without resolving an engraved motif.
// This hint never blocks a repair and is not a semantic identity score.
export function lockHint(pixels){
  if(!Number.isSafeInteger(pixels))return '';
  const caution=pixels<64?' · 可见细节很少，请放大核对或换更完整的视角':'';
  return `<p data-part-locked>部件参考锁定 ${pixels} 像素${caution}</p>`;
}
export const partViews={guard:{side:'侧面'},sheath:{end:'端面',reverse:'翻转背面'}};
const states=new WeakMap();
const opt=(v,t)=>'<option value="'+esc(String(v))+'">'+esc(t)+'</option>';
export function partPanel(item){
  return `<div data-parts hidden>
    <div class="wb-fields">
      <label>道具身份模板<select data-preset>${opt('','新建模板')+(item.templates||[]).map(t=>opt(t.id,t.name+' · v'+t.version)).join('')}</select></label>
      <label>部件<select data-component>${Object.entries(names).map(([k,v])=>opt(k,v)).join('')}</select></label>
    </div>
    <label data-aspect-picker hidden>部件视角<select data-part-view><option value="main">主视角</option></select></label>
    <label data-part-new>模板名<input data-part-name maxlength="40" placeholder="例如 观微佩剑"></label>
    <div class="wb-fields"><label>参考起点 %<input type="number" min="0" max="85" value="0" data-span-start></label>
      <label>参考终点 %<input type="number" min="15" max="100" value="100" data-span-end></label></div>
    <p>沿参考四角的上边到下边截取。出画时只贴可见一段，至少 15%。</p>
    <p data-part-info role="status"></p>
    <details data-part-editor>
      <summary>登记或更新参考部件</summary>
      <p>在独立参考上标四角。需要排除背景时，可再沿部件描边。更换目标后只需在待修图标四角。</p>
      <div class="wb-line">
        <button type="button" class="btn" data-outline-pen aria-pressed="false">沿参考部件描边</button>
        <button type="button" class="btn" data-outline-back>撤一点</button>
        <button type="button" class="btn" data-outline-clear>清除轮廓</button>
      </div>
      <label>可选轮廓 · 原图坐标<input data-contour autocomplete="off" placeholder="留空用四角，多边形至少 3 点"></label>
      <div class="wb-line">
        <button type="button" class="btn" data-op="fill-repair-template">保存部件</button>
        <button type="button" class="btn" data-op="fill-repair-remove" hidden>移除部件</button>
      </div>
    </details>
    <label><input type="checkbox" data-part-seam> 修补旧金属边缘</label>
  </div>`;
}

export const layerPanel=`<details data-layers>
  <summary>前景分层 · <span data-layer-count>手指与衣袖</span></summary>
  <p>选择工具，在挡住道具的手指或袖口上点一下。每类最多六点，降低容差可减少同色误选。</p>
  <div class="wb-line">
    <button class="btn" type="button" data-pen="hands" aria-pressed="false">点手指</button>
    <button class="btn" type="button" data-pen="sleeves" aria-pressed="false">点衣袖</button>
    <button class="btn" type="button" data-point-back>撤一点</button>
    <button class="btn" type="button" data-point-clear>清空</button>
  </div>
  <label>颜色容差<input data-tolerance type="number" min="12" max="64" value="36"></label>
  <p data-seed-note role="status"></p>
</details>`;

export function framePoint(element,e,[w,h],round=Math.floor){
  const box=element.getBoundingClientRect();
  if(!w||!h||!box.width||!box.height)return null;
  const px=(p,d,n)=>Math.min(n-1,Math.max(0,round(p*n/d)));
  return [px(e.clientX-box.left,box.width,w),px(e.clientY-box.top,box.height,h)];
}

export function originalPoint(img,e){
  return img.complete?framePoint(img,e,[img.naturalWidth,img.naturalHeight]):null;
}

const coordinates=points=>points.map(p=>p.join(',')).join(' ');
function field(input,value){
  input.value=value;
  input.dispatchEvent(new Event('input',{bubbles:true}));
}

export function bindParts(card,item,{parse,reset,overlay}){
  const get=k=>card.querySelector('[data-'+k+']');
  const mode=get('fit-mode'), list=get('preset'), component=get('component');
  const guide=get('board=guide'), target=get('board=target'), ref=get('reference');
  const input=guide.querySelector('[data-points]'), contour=get('contour');
  const state={seeds:[],pen:'',templates:item.templates||[]};
  states.set(card,state);
  function tool(next){
    state.pen=next;
    for(const b of card.querySelectorAll('[data-pen]')) b.setAttribute('aria-pressed',String(b.dataset.pen===next));
    get('outline-pen').setAttribute('aria-pressed',String(next==='outline'));
    get('seed-note').textContent=next==='hands'||next==='sleeves'?'在待修图上点一下，再检查分层预览。':'';
  }
  function redraw(){
    const svg=target.querySelector('svg');
    svg.querySelectorAll('[data-layer-seed]').forEach(n=>n.remove());
    for(const {kind,pt:[x,y]} of state.seeds){
      const dot=document.createElementNS(svg.namespaceURI,'rect');
      const r=Math.max(3,target.querySelector('img').naturalWidth/110);
      dot.dataset.layerSeed=kind;
      for(const [k,v] of Object.entries({x:x-r,y:y-r,width:r*2,height:r*2,rx:r}))dot.setAttribute(k,v);
      svg.append(dot);
    }
    const n=state.seeds.filter(s=>s.kind==='hands').length;
    get('layer-count').textContent=state.seeds.length?`手指 ${n} · 衣袖 ${state.seeds.length-n}`:'手指与衣袖';
    tool('');
    reset();
  }
  for(const b of card.querySelectorAll('[data-pen]')) b.onclick=()=>{
    if(get('shield').getAttribute('aria-pressed')==='true') get('shield').click();
    tool(state.pen===b.dataset.pen?'':b.dataset.pen);
  };
  get('shield').addEventListener('click',()=>tool(''));
  get('point-back').onclick=()=>{state.seeds.pop();redraw();};
  get('point-clear').onclick=()=>{state.seeds=[];redraw();};
  target.querySelector('svg').addEventListener('pointerdown',e=>{
    const kind=state.pen;
    if(!['hands','sleeves'].includes(kind))return;
    e.stopImmediatePropagation();
    const pt=originalPoint(target.querySelector('img'),e);
    if(!pt)return;
    if(state.seeds.filter(s=>s.kind===kind).length>=6||state.seeds.some(s=>String(s.pt)===String(pt))){
      get('seed-note').textContent='请勿重复标记，每类最多六点。';
      return;
    }
    state.seeds.push({kind,pt});
    redraw();
  },true);
  contour.oninput=()=>{
    const pts=parse(contour.value);
    overlay(guide,'contour',pts.length>=3&&pts.every(p=>p.length===2&&p.every(Number.isInteger))?pts:null);
  };
  get('outline-pen').onclick=()=>tool(state.pen==='outline'?'':'outline');
  get('outline-clear').onclick=()=>{tool('');field(contour,'');};
  get('outline-back').onclick=()=>field(contour,coordinates(parse(contour.value).slice(0,-1)));
  guide.querySelector('svg').addEventListener('pointerdown',e=>{
    if(mode.value!=='part'||state.pen!=='outline')return;
    e.stopImmediatePropagation();
    const pts=parse(contour.value),pt=originalPoint(guide.querySelector('img'),e);
    if(pt&&pts.length<64)field(contour,coordinates([...pts,pt]));
  },true);
  const angle=get('part-view');
  function sync(keep=false){
    tool('');
    const active=mode.value==='part';
    get('parts').hidden=!active;
    get('lock').disabled=get('target').disabled=active;
    if(!active){
      overlay(guide,'contour');
      return;
    }
    const t=state.templates.find(t=>String(t.id)===list.value);
    const k=component.value,views=t?.parts[k]?partViews[k]:null;
    if(!keep){
      angle.replaceChildren(new Option('主视角','main'));
      for(const [v,title] of Object.entries(views||{})){
        const tag=t.views?.[k]?.[v]?'已登记':t.views?.[k]?.[v]===null?'本批不可用':'待补充';
        angle.add(new Option(title+' · '+tag,v));
      }
    }
    get('aspect-picker').hidden=!views;
    const extra=angle.value!=='main';
    const source=extra?t?.views?.[k]?.[angle.value]:t?.parts[k];
    get('op=fill-repair-template').textContent=extra?'保存视角':'保存部件';
    get('op=fill-repair-remove').textContent=extra?'移除此视角':'移除部件';
    get('span-start').value='0';
    get('span-end').value='100';
    get('target').value=k==='pendant'?'pendant':'sword';
    get('lock').checked=true;
    get('part-new').hidden=!!t;
    get('op=fill-repair-remove').hidden=source===undefined;
    get('part-editor').open=!source;
    get('part-info').textContent=source?'参考已载入，请依相同顺序在待修图上标四角。':
      source===null?'原图未入选本批，请重新登记可用的参考。':'尚未登记，先选道具参考并保存部件。';
    if(extra)get('part-info').textContent=(source?'已登记视角。':'先选择对应原图并标四角。')+
      '自动跟踪会按角度取用，静帧定位请切回主视角。'+(angle.value==='reverse'?'只框鞘口后方的暗色套管。':'');
    if(source){
      ref.value=source.ref;
      ref.dispatchEvent(new Event('change'));
    }
    field(input,coordinates(source?.corners||[]));
    field(contour,coordinates(source?.outline||[]));
    reset();
  }
  angle.onchange=list.onchange=component.onchange=e=>{
    field(target.querySelector('[data-points]'),'');
    get('point-clear').click();
    get('unshield').click();
    sync(e?.target===angle);
  };
  ref.addEventListener('change',()=>{tool('');field(contour,'');});
  mode.addEventListener('change',()=>{get('point-clear').click();sync();});
}

export function foreground(card){
  const seeds=states.get(card)?.seeds;
  if(!seeds?.length)return null;
  const points=k=>seeds.filter(s=>s.kind===k).map(s=>s.pt);
  return {hands:points('hands'),sleeves:points('sleeves'),tolerance:card.querySelector('[data-tolerance]').valueAsNumber};
}

export function templateSpec(card,proof,parse,action){
  const read=k=>card.querySelector('[data-'+k+']').value;
  const t=states.get(card).templates.find(t=>String(t.id)===read('preset'));
  const component=read('component');
  const binding={component,template:t?.id,version:t?.version};
  const view=read('part-view');
  if(view&&view!=='main'){
    if(action==='locate')throw Error('附加视角用于自动跟踪，静帧定位请切回主视角');
    binding.view=view;
  }
  if(action==='remove')return {...binding,proof,action};
  const corners=parse(card.querySelector('[data-board=guide] input').value),outline=parse(read('contour'));
  const source={ref:read('reference'),corners,outline:outline.length?outline:null};
  if(action==='locate'){
    const saved=t?.parts[component];
    if(!saved||saved.ref!==source.ref||coordinates(saved.corners)!==coordinates(corners)||
      coordinates(saved.outline||[])!==coordinates(outline))throw Error('请先保存当前参考部件，再进行定位');
    return {...binding,span:[Number(read('span-start')),Number(read('span-end'))]};
  }
  if(!source.ref||source.ref==='@current'||corners.length!==4)throw Error('请在独立的道具参考图上标四角');
  if(!t&&!read('part-name').trim())throw Error('请填写模板名');
  return {...binding,proof,name:read('part-name').trim(),source};
}
