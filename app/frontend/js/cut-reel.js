import { store } from './store.js';
import { takeFrame } from './take.js';

/** 只在同一待办组内换镜。操作沿用原始 data-plan 索引，图片从不决定审核对象。 */
export function showReel(box, lead, rows, candidates, frames, remembered, remember) {
  if (!box || !lead?.task || !box.closest('.studio-production')) return;
  if (!store.can('doc:read')) return;
  if (!frames?.size) return;
  const get = item => {
    const frame = frames.get(item.task.shot_id);
    return frame?.seq === item.task.seq ? frame : null;
  };
  const options = candidates.filter(item=>item.group===lead.group && item.task && get(item))
    .sort((a,b)=>a.task.seq-b.task.seq);
  if (!options.includes(lead)) return;
  box.classList.add('take-hero');
  const copy = box.querySelector('.pb-task-copy'), action = box.querySelector('[data-plan-start]');
  const original = copy.firstElementChild.textContent;
  const reel = document.createElement('div');
  reel.className = 'cut-reel';
  reel.setAttribute('role','group');
  reel.setAttribute('aria-label','切换'+lead.category+'镜头');
  const items = new Map();
  const label = item => String(item.task.seq).padStart(2,'0');
  function choose(item, explicit=false) {
    const ref=get(item);
    if (!ref || !box.isConnected) return;
    box.querySelector('.take-photo')?.remove();
    const photo = document.createElement('div');
    photo.className='take-photo';
    takeFrame(photo, ref, '第 '+item.task.seq+' 镜首帧参考');
    const badge = document.createElement('span');
    badge.textContent='分镜首帧 · 参考';
    photo.append(badge);
    box.prepend(photo);
    const title = copy.querySelector('b');
    title.textContent=ref.summary || '第 '+item.task.seq+' 镜';
    title.title=title.textContent;
    copy.firstElementChild.textContent=item===lead ? original : '已选镜头 · '+item.category;
    copy.lastElementChild.textContent=[item.title,item.note].filter(Boolean).join('　/　');
    action.dataset.plan=String(rows.indexOf(item));
    action.textContent=item.action;
    action.setAttribute('aria-label',item.action+' · '+item.title);
    for(const [row,b] of items) b.setAttribute('aria-pressed',String(row===item));
    if(explicit) remember({group:item.group,id:item.task.shot_id,job:item.task.job_id});
  }
  copy.setAttribute('aria-live','polite');
  if(options.length>1){
    for(const item of options){
      const button=document.createElement('button');
      button.type='button';
      button.dataset.cutFrame=String(item.task.shot_id);
      button.title=item.title+' '+(get(item).summary||'');
      button.setAttribute('aria-label','预览 '+button.title);
      takeFrame(button,get(item),'');
      const number=document.createElement('span');
      number.textContent=label(item);
      button.append(number);
      button.addEventListener('click',()=>{
        choose(item,true);
        button.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
      });
      items.set(item,button);
      reel.append(button);
    }
    box.after(reel);
  }
  const current=options.find(t=>remembered?.group===t.group && t.task.shot_id===remembered.id && t.task.job_id===remembered.job) || lead;
  choose(current);
  const b=items.get(current);
  if (b) reel.scrollLeft=Math.max(0,b.offsetLeft-reel.clientWidth+b.offsetWidth+3);
}
