/** 桌面审核队列。筛选只改变可见性，不主动换片。签字始终属于 A。 */
import { escapeHtml as esc, skeleton } from '../util.js';
import { store } from '../store.js';
import { isCompositionReview, wholeSignature } from '../composition-review.js';
import { issueWorkButton } from '../issue-work.js';
import { localPosition } from './preparation.js';

export const needsSign = q => (q.counts.approved && q.block_reason)
  || (isCompositionReview(q) ? !wholeSignature(q)
    : !q.counts.approved && !q.counts.rejected && !q.counts.returned);

export function preferredJob(queue) {
  const here = queue.filter(q => q.episode_id === store.currentEpisodeId);
  for (const rows of [here, queue]) {
    const choice = rows.find(q => q.reviewable && q.pending_issues)
      || rows.find(q => q.reviewable && needsSign(q)) || rows.find(q => q.reviewable);
    if (choice) return choice.job_id;
  }
  return queue[0]?.job_id;
}

export function reviewWhere(q) {
  return [q.episode_seq ? '第 ' + q.episode_seq + ' 集' : q.episode_title,
    q.shot_seq ? '第 ' + q.shot_seq + ' 镜' : isCompositionReview(q) ? '成片' : '未挂镜头'].filter(Boolean).join(' · ');
}
function flags(q) {
  return [q.pending_issues ? q.pending_issues + ' 待解决' : '',
    q.dispatched_issues ? q.dispatched_issues + ' 已派发' : '',
    q.rework_of_job_id ? '返工自 #' + q.rework_of_job_id : ''].filter(Boolean).join(' · ');
}

const PAGE = 40;

function jobCard(q, selected, picked, badge, canSign) {
  return `<article class="rv-job" data-id="${q.job_id}" ${q.job_id === selected ? 'data-current' : ''}>
    <button type="button" data-open-job="${q.job_id}" ${q.job_id === selected ? 'aria-current="true"' : ''}>
      <strong>${esc(reviewWhere(q))}</strong><span>#${q.job_id} · ${esc(q.capability_label)} · ${esc(q.model_code)}</span>
      <span class="rv-flags">${flags(q)}</span>
    </button><footer>${badge(q)}
      ${q.shot_id ? `<button class="btn xs ghost" data-goto-shot="${q.shot_id}" data-review-version="${q.job_id}"
        data-ep="${q.episode_id || ''}">去这一镜</button>` : ''}
      ${canSign && q.base_version ? `<label title="加入批量签字"><input type="checkbox" data-pick="${q.job_id}"
        data-version="${esc(q.base_version)}" ${picked.has(q.job_id) ? 'checked' : ''} aria-label="选中作业 #${q.job_id} 准备批量签字">批量</label>` : ''}
    </footer></article>`;
}

export function reviewDesk(queue, selected, bulk) {
  const current = queue.find(q => q.job_id === selected);
  const episode = current?.episode_id || store.currentEpisodeId;

  return `${bulk}<div class="rv-desk">
    <aside class="card rv-rail" aria-label="产物审核队列">
      <header><h2>审核队列</h2><span class="hint" data-rv-count></span></header>
      <input class="ctl" type="search" data-rv-search placeholder="搜索镜头、作业号、模型" aria-label="搜索项目审核队列">
      <div class="rv-filters">${['全部','待签','有问题','返工版'].map((s,i)=>
        `<button class="btn xs" data-rv-filter="${i}">${s} <b></b></button>`).join('')}</div>
      <nav class="rv-pages" aria-label="审核队列翻页" hidden>
        <button class="btn xs" data-rv-prev>上一页</button>
        <span class="hint" data-rv-page aria-live="polite"></span>
        <button class="btn xs" data-rv-next>下一页</button>
      </nav>
      <p class="hint" data-rv-pinned hidden></p>
      <div class="rv-jobs"></div>
      <p class="hint" data-rv-empty hidden>没有匹配的产物</p>
    </aside>
    <div class="rv-work">
      <div class="rv-context"><span>${current ? esc(reviewWhere(current)) + ' · ' : ''}项目共 ${queue.length} 条
        · ${queue.filter(needsSign).length} 待签 · <span data-rv-todo></span> 个问题未解决</span>
        ${issueWorkButton(episode, 'review-issue-work')}</div>
      ${selected ? `<div id="job-review-detail">${skeleton(3, 'text')}</div>` :
        '<div class="card card-body">还没有可审的产物。生成关键帧或视频后，在这里核对和签字。</div>'}
    </div></div>`;
}

export function bindReviewRail(root, queue, picked, selected, badge) {
  const rail = root.querySelector('.rv-rail');
  if (!rail) return;
  const position = localPosition('review');
  const list = rail.querySelector('.rv-jobs');
  const search = rail.querySelector('[data-rv-search]');
  const filters = [...rail.querySelectorAll('[data-rv-filter]')];
  const prev = rail.querySelector('[data-rv-prev]');
  const next = rail.querySelector('[data-rv-next]');
  const pinned = rail.querySelector('[data-rv-pinned]');
  const canSign = store.can('review:sign');
  const match = queue.map(q => [reviewWhere(q), q.episode_title, '#' + q.job_id, q.shot_seq + '镜',
    q.capability_label, q.model_code, q.provider_code].join(' ').toLowerCase().replace(/\s/g,''));
  const predicates = [()=>true, needsSign, q=>q.pending_issues > 0, q=>q.rework_of_job_id];
  search.value = position.search || '';
  let filter = position.filter || 0;
  const current = queue.find(q=>q.job_id===selected);
  const opening = current && position.job !== selected;
  if (opening) {
    const i = queue.indexOf(current);
    if (!match[i].includes(search.value.trim().toLowerCase().replace(/\s/g,''))) search.value='';
    if (!predicates[filter](current)) filter=0;
    position.job = selected;
    position.top = null;
  }
  function apply(page) {
    const term = search.value.trim().toLowerCase().replace(/\s/g,'');
    const scope = queue.map((_,i)=>match[i].includes(term));
    const counts = predicates.map(fn=>queue.filter((q,i)=>scope[i] && fn(q)).length);
    filters.forEach((btn,i)=>{
      btn.querySelector('b').textContent = counts[i];
      btn.setAttribute('aria-pressed',String(i===filter));
    });
    const rows = queue.filter((q,i)=>scope[i] && predicates[filter](q));
    const pages = Math.ceil(rows.length / PAGE);
    page = Math.max(0,Math.min(page ?? Math.floor(rows.indexOf(current) / PAGE),pages-1));
    const visible = rows.slice(page*PAGE,(page+1)*PAGE);
    // 跨页勾选的签字对象必须一直可见，搜索和换页都不能产生隐藏的批量操作。
    const keep = picked.size ? queue.filter(q=>picked.has(q.job_id) && !visible.includes(q)) : [];
    pinned.hidden = !keep.length;
    pinned.textContent = keep.length ? `另置顶 ${keep.length} 条已选产物` : '';
    list.innerHTML = [...keep,...visible].map(q=>jobCard(q,selected,picked,badge,canSign)).join('');
    prev.disabled = page===0;
    next.disabled = page+1>=pages;
    rail.querySelector('.rv-pages').hidden = pages<=1;
    rail.querySelector('[data-rv-page]').textContent = `${page+1} / ${pages}`;
    rail.querySelector('[data-rv-count]').textContent = rows.length + ' / ' + queue.length;
    rail.querySelector('[data-rv-empty]').hidden = rows.length > 0;
    root.querySelector('[data-rv-todo]').textContent = queue.reduce((a,q)=>a+(q.pending_issues||0),0);
    Object.assign(position, {filter,search:search.value,page});
  }
  function show(page) {
    apply(page);
    position.top = list.scrollTop = list.scrollLeft = 0;
  }
  prev.onclick = ()=>show(position.page-1);
  next.onclick = ()=>show(position.page+1);
  filters.forEach((btn,i)=>{ btn.onclick=()=>{ filter=i; show(0); }; });
  search.oninput=()=>show(0);
  apply(opening ? undefined : position.page);
  const active = list.querySelector('[data-current]');
  if (position.top != null) list.scrollTop = position.top;
  else if (active) {
    list.scrollTop = active.offsetTop - 6;
    list.scrollLeft = active.offsetLeft - 6;
  }
  list.onscroll = ()=>{ position.top=list.scrollTop; };
  return (job, items) => {
    const i = queue.findIndex(q=>q.job_id===job.job_id && q.base_version===job.base_version);
    if (i<0) return;
    const todo = items.filter(item=>item.current && !item.resolved_at);
    const dispatched = todo.filter(item=>item.dispatched).length;
    if (queue[i].pending_issues === todo.length && queue[i].dispatched_issues === dispatched) return;
    Object.assign(queue[i], {pending_issues:todo.length, dispatched_issues:dispatched});
    apply(position.page);
  };
}
