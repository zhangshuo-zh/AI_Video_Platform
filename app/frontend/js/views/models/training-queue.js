/** 仅按服务器回执显示进度。按轮次更新，轮询不能重置筛选或收起证据。 */
import { escapeHtml as esc } from '../../util.js';
import { JOB_ACTIVE } from '../../validation.js';
import { store } from '../../store.js';

const active=t=>JOB_ACTIVE.includes(t?.status);
const failed=t=>['failed','needs_attention'].includes(t?.status);
const scopes=[['','全部'],['live','进行中'],['attention','需处理'],['candidate','候选'],['trial','试验版'],['release','正式版']];
const pointsOf=t=>t.points.map(p=>p.comparison).filter(Boolean);
const ongoing=t=>active(t)||pointsOf(t).some(active);
const problem=t=>failed(t)||pointsOf(t).some(failed);
const hasRisk=p=>p.tier!=='release'&&p.comparison?.status==='succeeded'&&p.comparison.audit&&!p.comparison.eligible;
const needs=t=>problem(t)||t.points.some(hasRisk);

export function progressBar(task) {
  if(!active(task)) return '';
  const queued=task.status==='queued';
  const ratio=Number(task.progress);
  const known=!queued&&ratio>0&&ratio<=1;
  const label=known?Math.min(99,Math.round(ratio*100))+'%':queued?'等待领取':task.status==='cancel_requested'?'等待停止':'等待进度回报';
  return `<div class="ts-progress"><progress aria-label="作业 #${task.id} 进度" max="1" ${known?'value="'+ratio+'"':queued?'value="0"':''}></progress><strong>${label}</strong></div>`;
}

export function queueBoard(host, current, summary) {
  const root=host.querySelector('#wb-jobs');
  root.innerHTML=`<div class="ts-console card">
      <header class="ls-head"><h2>训练与复核</h2><span data-task-info></span>
      <button class="btn sm" type="button" data-op="node">管理实例 →</button></header>
      <div class="ts-tabbar"><div role="group" aria-label="按状态或版本筛选">${scopes.map(([key,title])=>`<button type="button" data-task-scope="${key}">${title} <b></b></button>`).join('')}</div>
        <input type="search" data-task-query placeholder="搜索名称、编号或权重文件" aria-label="搜索训练任务"></div>
      <div class="ts-inline"><small data-task-count></small><button class="btn sm" type="button" data-task-reset hidden>清除筛选</button>
        <label data-local-instance>试用实例 <select aria-label="正式版试用实例" data-trial-node></select></label></div>
      <p class="wb-warning" data-task-warning hidden>未启用本机 ComfyUI，仍可查看历史结果。本机重做对照需要实例，云端自动出图不受影响。</p>
    </div>
    <section class="card ts-log" hidden><div class="ts-inline"><b></b>
      <button class="btn sm" type="button" data-op="logs">重读日志</button><button class="btn sm" type="button" data-log-close>收起</button></div>
      <pre id="wb-log" tabindex="0" role="status"></pre></section>
    <div data-tasks></div><p class="ls-empty" data-task-empty hidden></p>`;
  const q=s=>root.querySelector(s);
  const list=q('[data-tasks]'), search=q('[data-task-query]'), buttons=[...root.querySelectorAll('[data-task-scope]')];
  const nodes=q('[data-trial-node]');
  let scope='', instanceKey='', rows=new Map();
  const taskMatch=t=>scope==='live'?active(t):scope==='attention'?failed(t):!scope;
  const pointMatch=p=>scope==='live'?active(p.comparison):scope==='attention'?failed(p.comparison)||hasRisk(p):
    !scope || (p.tier||'candidate')===scope;
  function apply(){
    const needle=search.value.trim().toLowerCase();
    let count=0, visible=0;
    for(const t of current().tasks){
      const el=rows.get(t.id)?.el;
      if(!el)continue;
      const title=('#'+t.id+' '+t.name+' '+(t.plan?.base||'')).toLowerCase().includes(needle);
      let show=title&&taskMatch(t);
      for (const p of t.points) {
        const ok=pointMatch(p)&&(title||[p.approved,p.steps&&p.steps+' 步',p.comparison&&'#'+p.comparison.id].some(x=>x&&String(x).toLowerCase().includes(needle)));
        el.querySelector('[data-point="'+t.id+'-'+p.step+'"]').hidden=!ok;
        if(ok){show=true; visible++;}
      }
      el.hidden=!show;
      if(show)count++;
    }
    const filtered=scope||needle;
    q('[data-task-reset]').hidden=!filtered;
    q('[data-task-count]').textContent=`显示 ${count} 轮 · ${visible} 个检查点`+(scope==='attention'?' · 失败、待确认或审核未通过':'');
    q('[data-task-empty]').hidden=count>0;
    q('[data-task-empty]').textContent=filtered?'没有匹配的轮次或检查点。':'还没有训练作业。请先选择训练图并完成预检。';
    for(const el of buttons) el.setAttribute('aria-pressed',String(scope===el.dataset.taskScope));
  }
  function select(key){
    scope=key;
    apply();
  }
  for(const el of buttons)el.onclick=()=>select(el.dataset.taskScope);
  search.oninput=apply;
  function reset(){search.value='';select('');}
  q('[data-task-reset]').onclick=reset;
  q('[data-log-close]').onclick=()=>{q('.ts-log').hidden=true;search.focus();};
  function logs(id, text){
    const box=q('.ts-log');
    box.hidden=false;
    box.querySelector('b').textContent='作业 #'+id+' · 执行日志';
    box.querySelector('[data-op=logs]').dataset.id=id;
    q('#wb-log').textContent=text;
    q('#wb-log').scrollTop=0;
    box.scrollIntoView({block:'nearest'});
  }
  function render(items,points) {
    const versions=tier=>points.filter(p=>(p.tier||'candidate')===tier).length;
    const counts=[items.length,items.filter(ongoing).length,items.filter(needs).length,...scopes.slice(3).map(([k])=>versions(k))];
    buttons.forEach((btn,i)=>btn.querySelector('b').textContent=counts[i]);
    q('[data-task-info]').textContent=`${items.length} 轮 · ${versions('trial')} 试验版 · ${versions('release')} 正式版`;
    const live=items.flatMap(t=>[t,...pointsOf(t)]).filter(active);
    const busy=live.filter(t=>t.status!=='queued').length;
    const chip=host.querySelector('[data-tracking]');
    chip.textContent=live.length?`执行 ${busy} · 排队 ${live.length-busy}`:counts[2]?'需处理 '+counts[2]+' 轮':'正式版 '+versions('release');
    chip.dataset.state=live.length?'live':counts[2]?'attention':'rest';
    const local=current().local_nodes;
    q('[data-task-warning]').hidden=local.length>0;
    q('[data-local-instance]').hidden=local.length<2;
    const key=JSON.stringify(local);
    if(key!==instanceKey){
      // 只有多实例时用户亲自选过的值才可沿用，单实例的隐式选择不能带入。
      const last=nodes.options.length>1?nodes.value:'';
      nodes.replaceChildren(...local.map(n=>new Option('#'+n.id+' · '+(n.display_name||'本机 ComfyUI'),n.id)));
      if(local.length>1){
        nodes.prepend(new Option('请选择本机实例',''));
        nodes.value=local.some(n=>String(n.id)===last)?last:'';
      }
      instanceKey=key;
    }
    const next=new Map();
    let cursor=list.firstElementChild;
    for(const t of items){
      const previous=rows.get(t.id), hash=JSON.stringify(t);
      let el=previous?.el;
      if(!el||hash!==previous.hash){
        const template=document.createElement('template');
        template.innerHTML=summary(t);
        const fresh=template.content.firstElementChild;
        if(el){
          const focus=el.contains(document.activeElement)&&document.activeElement;
          for(const open of el.querySelectorAll('details[open]')){
            const replacement=fresh.querySelector('[data-point="'+open.closest('[data-point]').dataset.point+'"] details');
            if(replacement)replacement.open=true;
          }
          if(el===cursor)cursor=fresh;
          el.replaceWith(fresh);
          if(focus){
            const target=[...fresh.querySelectorAll('button,summary')].find(b=>b.outerHTML===focus.outerHTML &&
              b.closest('[data-point]')?.dataset.point===focus.closest('[data-point]')?.dataset.point);
            (target||fresh).focus({preventScroll:true});
          }
        }
        el=fresh;
      }
      if(el!==cursor)list.insertBefore(el,cursor);
      cursor=el.nextElementSibling;
      next.set(t.id,{el,hash});
    }
    for(const [id,row] of rows)if(!next.has(id))row.el.remove();
    rows=next;
    apply();
  }
  function locate(key, job){
    reset();
    const entry=job&&current().tasks.find(t=>t.id===job||t.points.some(p=>p.comparison?.id===job));
    const match=entry?.points.find(p=>p.comparison?.id===job);
    const which=match?entry.id+'-'+match.step:key;
    const el=which?q('[data-point="'+which+'"]'):entry&&rows.get(entry.id)?.el;
    if(!el)return false;
    const proof=which&&el.querySelector('details');
    if(proof)proof.open=true;
    q('[data-located]')?.removeAttribute('data-located');
    el.dataset.located='';
    el.focus({preventScroll:true});
    el.scrollIntoView({block:'start'});
    return true;
  }
  return {render,logs,locate,select,reset};
}

export function jobLink(id) {
  return store.can('job:read')?`<button type="button" class="btn sm" data-id="${id}" data-op="job">作业 #${id} ↗</button>`:'';
}

export function diffLabels(a,b){
  if(!a||!b||!a.task.plan||!b.task.plan)return '';
  const order=[['base','底模'],['steps','权重步数'],['resolution','尺寸'],['rank','秩'],['lr','学习率'],['seed','训练种子']];
  return `<div class="ts-delta" aria-label="两档训练参数差异">${order.map(([key,name])=>{
    const value=p=>esc((key==='steps'?p.steps:p.task.plan[key])??'—');
    const x=value(a),y=value(b);
    return x===y?'':`<span>${name} <b>${x} → ${y}</b></span>`;
  }).join('')}</div>`;
}
