import {foreground,lockHint,originalPoint} from './training-parts.js';
import { escapeHtml as esc } from '../../util.js';

// Keep proposals with the candidate card. Replacing a card also drops its old coordinates.
const proposals=new WeakMap();
const ns='http://www.w3.org/2000/svg';

export function fitPanel(){
  return `<div class="wb-fit">
    <label>贴合方式 <select data-fit-mode>
      <option value="">手动框选或描边</option>
      <option value="part">道具身份模板 · 分部件</option>
      <option value="sword">佩剑 · 轴线辅助定位</option>
      <option value="corners">通用道具 · 四角透视</option>
    </select></label>
    <div data-fit-options hidden>
      <p data-fit-help></p>
      <div data-sword-options>
        <div class="wb-fields">
          <label>剑格宽度倍率<input type="number" data-fit-width value="1" min="0.75" max="1.35" step="0.01"></label>
          <label>柄顶相对宽度<input type="number" data-fit-near value="0.90" min="0.70" max="1.20" step="0.01"></label>
          <label>袖边保护<select data-fit-sleeve>
            <option value="none">不自动推测</option><option value="left">画面左侧</option><option value="right">画面右侧</option>
          </select></label>
        </div>
        <label><input type="checkbox" data-fit-seam checked> 修补露出的旧金属边缘</label>
      </div>
      <p>橙色为输入，绿色为实际轮廓，蓝色为保留区域。修改参数后请重新定位。</p>
    </div>
  </div>`;
}

export const fitButton=`<div data-fit-run hidden>
  <button type="button" class="btn" data-op="fill-repair-locate">定位并预览贴合</button>
  <p role="status" data-fit-info></p></div>`;

export const protectionPanel=`<div class="wb-line">
  <button type="button" class="btn" data-shield aria-pressed="false">拖框保留袖口或手</button>
  <button type="button" class="btn" data-unshield hidden>清除手动保护</button>
</div>`;

export function overlay(board,role,points){
  const svg=board.querySelector('svg');
  svg.querySelector('[data-overlay="'+role+'"]')?.remove();
  if(!points?.length) return;
  const [a,b]=points;
  const outline=points.length===2?[a,[b[0],a[1]],b,[a[0],b[1]]]:points;
  const p=document.createElementNS(ns,'polygon');
  p.dataset.overlay=role;
  p.setAttribute('points',outline.map(pt=>pt.join(',')).join(' '));
  svg.append(p);
}

export function setupFit(card){
  const editor=card.querySelector('.wb-repair');
  const get=k=>editor.querySelector('[data-'+k+']');
  const mode=get('fit-mode'), target=get('board=target'), guide=get('board=guide');
  const draw=get('shield'), remove=get('unshield');
  const state={proposal:null,manual:null,version:0};
  proposals.set(card,state);
  function reset(){
    state.version++;
    state.proposal=null;
    overlay(target,'auto');
    for(const board of [target,guide]) overlay(board,'shape');
    get('preview').replaceChildren();
    get('fit-info').textContent='';
    for(const el of editor.querySelectorAll('[data-op=fill-repair-queue],[data-op=fill-repair-import]'))
      el.disabled=!!mode.value||!!foreground(card);
  }
  function shield(value){
    state.manual=value;
    overlay(target,'manual',value);
    remove.hidden=!value;
    get('preview').replaceChildren();
    if(mode.value||foreground(card)){
      for(const el of editor.querySelectorAll('[data-op=fill-repair-queue],[data-op=fill-repair-import]'))el.disabled=true;
    }
    state.version++;
  }
  let start=null;
  const switchShield=active=>{
    start=null;
    draw.setAttribute('aria-pressed',String(active));
    draw.textContent=active?'在待修图上拖框 · 取消':'拖框保留袖口或手';
  };
  draw.onclick=()=>switchShield(draw.getAttribute('aria-pressed')!=='true');
  remove.onclick=()=>{shield(null);switchShield(false);};
  const svg=target.querySelector('svg');
  function guardPointer(e){
    if(draw.getAttribute('aria-pressed')!=='true') return;
    e.stopImmediatePropagation();
    const pt=originalPoint(target.querySelector('img'),e);
    if(!pt)return;
    if(e.type==='pointerdown'){
      if(e.isTrusted) svg.setPointerCapture(e.pointerId);
      start=pt;
    } else if(e.type==='pointercancel'){
      switchShield(false);
      overlay(target,'manual',state.manual);
    } else if(start){
      overlay(target,'manual',[start,pt]);
      if(e.type==='pointerup'){
        shield([start,pt]);
        switchShield(false);
      }
    }
  }
  for(const type of ['pointerdown','pointermove','pointerup','pointercancel']) svg.addEventListener(type,guardPointer,true);
  function sync(){
    const active=!!mode.value, sword=mode.value==='sword';
    if(sword) get('target').value='sword';
    get('fit-options').hidden=get('fit-run').hidden=!active;
    get('sword-options').hidden=!sword;
    get('angle').disabled=active;
    get('angle').closest('label').hidden=active;
    get('manual-help').hidden=get('align-help').hidden=active;
    get('fit-help').textContent=sword?
      '选择独立参考图，两张图各从剑柄顶端拖到剑鞘末端。只修剑柄、剑格和鞘口。斜线需穿过剑格中心。':
      '选择独立参考图。两图都按左上、右上、右下、左下顺序点选四个对应角，选择较平整的部件。';
    for(const board of [target,guide]){
      const shape=board.querySelector('select');
      shape.value=active&&!sword?'polygon':'rect';
      shape.disabled=active;
      board.toggleAttribute('data-axis',sword);
      shape.dispatchEvent(new Event('change'));
    }
    shield(null);
    switchShield(false);
    reset();
  }
  mode.onchange=sync;
  get('target').onchange=()=>{
    if(mode.value==='sword'&&get('target').value!=='sword'){mode.value='';sync();}
    reset();
  };
  editor.oninput=e=>{
    if(e.target.matches('[data-prompt],[data-seed],[data-denoise],[data-result]'))return;
    reset();
  };
  return reset;
}

export function locateRequest(card,raw){
  const get=k=>card.querySelector('[data-'+k+']');
  const mode=get('fit-mode').value;
  if(!raw.guide||raw.guide.ref==='@current') throw Error('请选择独立道具参考图');
  if(['part','corners'].includes(mode)&&(raw.points.length!==4||raw.guide.points.length!==4)) throw Error('两张图各需要四个对应角点');
  const spec={...raw,mode,guide:{...raw.guide,angle:0}};
  if(mode==='sword') Object.assign(spec,{width:get('fit-width').valueAsNumber,
    near:get('fit-near').valueAsNumber,sleeve:get('fit-sleeve').value,seam:get('fit-seam').checked});
  return spec;
}

export function fitVersion(card){return proposals.get(card).version;}

export function applyProposal(card,r){
  const state=proposals.get(card);
  state.proposal=r.edit;
  const target=card.querySelector('[data-board=target]');
  overlay(target,'shape',r.edit.points);
  overlay(card.querySelector('[data-board=guide]'),'shape',r.edit.guide.points);
  overlay(target,'auto',r.edit.preserve[0]);
  if(state.manual) overlay(target,'manual',state.manual);
  const m=r.measure.target;
  const info=m?`沿竖直方向偏转 ${m.angle}° · 剑格 (${m.guard.join(', ')}) · 较弱边缘支持率 ${Math.round(m.support*100)}%`:r.edit.part?'部件模板 · 第 '+r.edit.part.version+' 版':'四角透视已对齐';
  card.querySelector('[data-fit-info]').textContent=[info,...r.notes].join('　');

}

export function resolvedEdit(card,raw){
  const state=proposals.get(card);
  const active=card.querySelector('[data-fit-mode]').value;
  if(active&&!state.proposal) throw Error('请先定位并预览贴合');
  const edit=active?{...state.proposal,seed:raw.seed,denoise:raw.denoise,prompt:raw.prompt}:raw;
  if(!state.manual) return edit;
  return {...edit,preserve:[...(edit.preserve||[]),state.manual]};
}

export function showPreview(card,r){
  const pic=(raw,name)=>`<figure><img src="data:image/jpeg;base64,${esc(raw)}" alt="${name}"><figcaption>${name}</figcaption></figure>`;
  for(const el of card.querySelectorAll('[data-op=fill-repair-queue],[data-op=fill-repair-import]'))el.disabled=false;
  card.querySelector('[data-preview]').innerHTML=pic(r.preview,'对齐预览')+pic(r.mask,'白色可重绘 · 黑色保护')+
    (r.foreground?pic(r.foreground,'红色手指 '+(r.layers.hands||0)+' px · 蓝色衣袖 '+(r.layers.sleeves||0)+' px'):'')+
    (r.covered?`<p>保留原图前景 ${r.covered} 像素</p>`:'')+lockHint(r.locked);
}
