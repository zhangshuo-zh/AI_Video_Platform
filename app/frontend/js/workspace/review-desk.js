/** 桌面审核队列。筛选只改变可见性，不主动换片。签字始终属于 A。 */
import { escapeHtml as esc, skeleton } from '../util.js';
import { store } from '../store.js';
import { isCompositionReview, wholeSignature } from '../composition-review.js';
import { issueWorkButton } from '../issue-work.js';
import { localPosition } from './preparation.js';

export const needsSign = q => q.reviewable && Boolean((q.counts.approved && q.block_reason)
  || (isCompositionReview(q) ? !wholeSignature(q)
    : !q.counts.approved && !q.counts.rejected && !q.counts.returned));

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
export function flags(q) {
  return [q.pending_issues ? q.pending_issues + ' 待解决' : '',
    q.dispatched_issues ? q.dispatched_issues + ' 已派发' : '',
    q.rework_of_job_id ? '返工自 #' + q.rework_of_job_id : ''].filter(Boolean).join(' · ');
}

const PAGE = 40;
// 与服务端 ReviewBatchIn 同一上限。只在本页明确勾选，不自动拆批或签字。
export const REVIEW_BATCH_LIMIT = 50;
export const batchCandidate = q => q.base_version && needsSign(q) && !q.stale && !q.block_reason
  && !q.signatures.length && !q.pending_issues;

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

export function queueFilters() {
  return `<div class="rq-filters">
    <div class="rv-filters">${['全部','待签','有问题','返工版','退回 / 驳回','需核对'].map((s,i)=>
      `<button type="button" class="btn xs" data-rv-filter="${i}">${s} <b></b></button>`).join('')}</div>
    <div class="rq-find">
      <input class="ctl" type="search" data-rv-search placeholder="#作业号、第几镜、集名或模型" aria-label="搜索项目审核队列">
      <select class="ctl" data-rq-type aria-label="产物类别">
        <option value="">全部类型</option><option value="image">图片</option><option value="video">视频</option><option value="cut">成片</option>
      </select>
      <button class="btn sm" data-rq-episode aria-pressed="false" ${store.currentEpisodeId?'':'disabled'}>仅本集</button>
      <button class="btn sm ghost" data-rq-reset>重置</button>
    </div>
    ${store.can('review:sign') ? `<div class="rq-mark">
      <button class="btn sm" type="button" data-rq-mark disabled>勾选待签</button>
      <span class="hint" data-rq-room role="status"></span>
      <span data-rq-feedback role="alert" hidden></span>
    </div>` : ''}
    <button class="btn sm ghost" type="button" data-rv-pinned hidden></button>
  </div>`;
}

export function reviewNavigator() {
  return `<nav class="rq-steps" aria-label="按当前筛选切换审核作业">
    <button class="btn sm" data-rq-back>回队列</button>
    <button class="btn sm" data-rq-move="-1">上一条</button>
    <span data-rq-place aria-live="polite"></span>
    <button class="btn sm" data-rq-move="1">下一条</button>
  </nav>`;
}

export function reviewDesk(queue, selected, bulk, mapOnly = false) {
  const current = queue.find(q => q.job_id === selected);
  const episode = current?.episode_id || store.currentEpisodeId;

  return `${bulk}<div class="rv-desk">
    <aside class="card rv-rail" aria-label="产物审核队列">
      <header><h2>审核队列</h2><span class="hint" data-rv-count></span></header>
      ${queueFilters()}
      <nav class="rv-pages" aria-label="审核队列翻页" hidden>
        <button class="btn xs" data-rv-prev>上一页</button>
        <span class="hint" data-rv-page aria-live="polite"></span>
        <button class="btn xs" data-rv-next>下一页</button>
      </nav>
      <div class="rv-jobs"></div>
      <p class="hint" data-rv-empty hidden>没有匹配的产物</p>
    </aside>
    <div class="rv-work">
      <div class="rv-context"><span>${current ? esc(reviewWhere(current)) + ' · ' : ''}${mapOnly ? '地图待审' : '项目共'} ${queue.length} 条
        · ${queue.filter(needsSign).length} 待签 · <span data-rv-todo></span> 个问题未解决</span>
        ${issueWorkButton(episode, 'review-issue-work')}</div>
      ${selected ? `<div id="job-review-detail">${skeleton(3, 'text')}</div>` :
        '<div class="card card-body">还没有可审的产物。生成关键帧或视频后，在这里核对和签字。</div>'}
    </div></div>`;
}

// 入口重置先于空态与错误分支。「查看全部」不能恢复上一轮的搜索或仅本集限制。
export function prepareReviewRail(mapOnly, opening) {
  const position = localPosition('review');
  if (mapOnly !== !!position.mapOnly || (mapOnly && opening)) {
    Object.assign(position, {mapOnly, type:'', here:false, search:'', filter:0, job:null, top:null, page:0});
  }
}

export function bindReviewRail(root, queue, picked, selected, badge) {
  const rail = root.querySelector('.rv-rail,.rq-queue');
  if (!rail?.querySelector('[data-rv-search]')) return;
  const position = localPosition('review');
  const list = rail.querySelector('.rv-jobs');
  const table = rail.querySelector('[data-records=jobs]');
  const tableRows = new Map([...rail.querySelectorAll('tr[data-rq-id]')].map(el=>[Number(el.dataset.rqId),el]));
  const type = rail.querySelector('[data-rq-type]');
  const episode = rail.querySelector('[data-rq-episode]');
  const reset = rail.querySelector('[data-rq-reset]');
  const search = rail.querySelector('[data-rv-search]');
  const filters = [...rail.querySelectorAll('[data-rv-filter]')];
  const prev = rail.querySelector('[data-rv-prev]');
  const next = rail.querySelector('[data-rv-next]');
  const pinned = rail.querySelector('[data-rv-pinned]');
  const mark = rail.querySelector('[data-rq-mark]');
  let candidates = [];
  let selection;
  const canSign = store.can('review:sign');
  const order = new Map(queue.map((q,i)=>[q,i]));
  const match = queue.map(q => [reviewWhere(q), q.episode_title, '#' + q.job_id, q.shot_seq + '镜',
    q.capability_label, q.model_code, q.provider_code].join(' ').toLowerCase().replace(/\s/g,''));
  const predicates = [()=>true, needsSign, q=>q.pending_issues > 0, q=>q.rework_of_job_id,
    q=>q.counts.returned || q.counts.rejected, q=>!q.reviewable || q.stale || q.block_reason];
  type.value = position.type || '';
  let here = !!store.currentEpisodeId && !!position.here;
  function inScope() {
    const term = search.value.trim().toLowerCase().replace(/\s/g,'');
    const id = /^#(\d+)$/.exec(term);
    const shot = /^第?(\d+)镜$/.exec(term);
    return queue.map((q,i)=>(!here || q.episode_id===store.currentEpisodeId) &&
      (!type.value || (isCompositionReview(q)?'cut':q.capability)===type.value) &&
      (id ? q.job_id===Number(id[1]) : shot ? q.shot_seq===Number(shot[1]) : match[i].includes(term)));
  }
  search.value = position.search || '';
  let filter = position.filter || 0;
  const current = queue.find(q=>q.job_id===selected);
  const opening = current && position.job !== selected;
  if (opening) {
    const i = queue.indexOf(current);
    if (!inScope()[i]) { search.value=''; type.value=''; here=false; }
    if (!predicates[filter](current)) filter=0;
    position.job = selected;
    position.top = null;
  }
  function apply(page) {
    const scope = inScope();
    episode.setAttribute('aria-pressed',String(here));
    const counts = predicates.map(fn=>queue.filter((q,i)=>scope[i] && fn(q)).length);
    filters.forEach((btn,i)=>{
      btn.querySelector('b').textContent = counts[i];
      btn.setAttribute('aria-pressed',String(i===filter));
    });
    const rows = queue.filter((q,i)=>scope[i] && predicates[filter](q));
    const pages = Math.ceil(rows.length / PAGE);
    page = Math.max(0,Math.min(page ?? Math.floor(rows.indexOf(current) / PAGE),pages-1));
    const visible = list ? rows.slice(page*PAGE,(page+1)*PAGE) : rows;
    if (mark) {
      rail.querySelector('[data-rq-feedback]').hidden = true;
      const eligible = visible.filter(q=>!picked.has(q.job_id) && batchCandidate(q));
      const room = REVIEW_BATCH_LIMIT - picked.size;
      candidates = eligible.slice(0, room);
      mark.disabled = !candidates.length;
      const scope = list ? '本页' : '筛选中';
      mark.textContent = !room ? '本批已满' : !eligible.length ? '无可增选项'
        : `勾选${scope}${eligible.length>room?'前':''}${candidates.length} 条待签`;
      mark.title = '按队列顺序，只勾选当前范围中未签、无待解决问题且无需复核的作业。签字另行确认。';
      rail.querySelector('[data-rq-room]').textContent = `待选 ${eligible.length} 条 · 本批剩余 ${room} / ${REVIEW_BATCH_LIMIT}`;
    }
    const back = root.querySelector('[data-rq-back]');
    if (back) back.onclick=()=>{
      search.focus({preventScroll:true});
      rail.scrollIntoView({block:'start'});
    };
    const place = root.querySelector('[data-rq-place]');
    const index = rows.indexOf(current);
    if (place) place.textContent = index<0 ? '筛选外' : `${index+1} / ${rows.length}`;
    for (const button of root.querySelectorAll('[data-rq-move]')) {
      const delta = Number(button.dataset.rqMove);
      const target = index<0 && current ? (delta>0 ? rows.find(q=>order.get(q)>order.get(current))
          : rows.findLast(q=>order.get(q)<order.get(current))) : rows[index+delta];
      button.disabled = !target;
      if (target) button.dataset.rqHop = target.job_id;
      else delete button.dataset.rqHop;
    }
    const first = rail.querySelector('[data-rq-start]');
    if (first) {
      const job = rows.find(needsSign);
      first.disabled = !job;
      if (job) first.dataset.rqHop = job.job_id;
      else delete first.dataset.rqHop;
    }
    // 跨页勾选的签字对象必须一直可见，搜索和换页都不能产生隐藏的批量操作。
    const visibleJobs = new Set(visible);
    const keep = picked.size ? queue.filter(q=>picked.has(q.job_id) && !visibleJobs.has(q)) : [];
    pinned.hidden = !keep.length;
    pinned.textContent = keep.length ? `定位保留项 · ${keep.length} 条 ↓` : '';
    pinned.onclick = () => {
      const box = rail.querySelector(`[data-pick="${keep[0]?.job_id}"]`);
      box?.focus({ preventScroll:true });
      box?.scrollIntoView({ block:'center', inline:'nearest' });
    };
    // 先按筛选划分，翻页不改变签字范围。显示出来的保留行仍可能在筛选外。
    const matched = picked.size ? rows.filter(q => picked.has(q.job_id)) : [];
    const matches = new Set(matched);
    const outside = keep.filter(q => !matches.has(q));
    selection = { matched, outside };
    const summary = root.querySelector('[data-rq-scope]');
    if (summary) {
      const offPage = keep.length - outside.length;
      const counts = [outside.length && `筛选外 ${outside.length} 条`, offPage && `其他页 ${offPage} 条`].filter(Boolean);
      const ids = keep.slice(0, 4).map(q => '#' + q.job_id).join('、');
      summary.hidden = !keep.length;
      summary.textContent = keep.length
        ? `已选中匹配项 ${matched.length} 条 · ${counts.join('、')}（${ids}${keep.length > 4 ? ' 等' : ''}）` : '';
      for (const btn of root.querySelectorAll('[data-batch=approved],[data-batch=rejected]')) {
        const decision = btn.dataset.batch === 'approved' ? '通过' : '驳回';
        btn.textContent = outside.length ? `核对后${decision} ${picked.size} 条` : `批量${decision}`;
        if (outside.length) btn.setAttribute('aria-haspopup', 'dialog');
        else btn.removeAttribute('aria-haspopup');
      }
    }
    if (table) {
      const shown = new Set([...keep,...visible].map(q=>q.job_id));
      for (const [id,tr] of tableRows) {
        tr.hidden=!shown.has(id);
        const box = tr.querySelector('[data-pick]');
        if (box) box.checked=picked.has(id);
      }
      table.parentElement.hidden = !shown.size;
    } else {
      list.innerHTML = [...keep,...visible].map(q=>jobCard(q,selected,picked,badge,canSign)).join('');
      prev.disabled = page===0;
      next.disabled = page+1>=pages;
      rail.querySelector('.rv-pages').hidden = pages<=1;
      rail.querySelector('[data-rv-page]').textContent = `${page+1} / ${pages}`;
    }
    rail.querySelector('[data-rv-count]').textContent = rows.length + ' / ' + queue.length;
    rail.querySelector('[data-rv-empty]').hidden = rows.length > 0;
    const todo = root.querySelector('[data-rv-todo]');
    if (todo) todo.textContent = queue.reduce((a,q)=>a+(q.pending_issues||0),0);
    Object.assign(position, {filter,search:search.value,page,here,type:type.value});
  }
  function show(page) {
    apply(page);
    if (list) position.top = list.scrollTop = list.scrollLeft = 0;
  }
  if (prev) prev.onclick = ()=>show(position.page-1);
  if (next) next.onclick = ()=>show(position.page+1);
  filters.forEach((btn,i)=>{ btn.onclick=()=>{ filter=i; show(0); }; });
  type.onchange=()=>show(0);
  episode.onclick=()=>{ here=!here; show(0); };
  reset.onclick=()=>{ here=false; type.value=search.value=''; filter=0; show(0); search.focus(); };
  search.oninput=()=>show(0);
  apply(opening ? undefined : position.page);
  if (list) {
    const active = list.querySelector('[data-current]');
    if (position.top != null) list.scrollTop = position.top;
    else if (active) {
      list.scrollTop = active.offsetTop - 6;
      list.scrollLeft = active.offsetLeft - 6;
    }
    list.onscroll = ()=>{ position.top=list.scrollTop; };
  }
  function update(job, items) {
    const i = queue.findIndex(q=>q.job_id===job.job_id && q.base_version===job.base_version);
    if (i<0) return;
    const todo = items.filter(item=>item.current && !item.resolved_at);
    const dispatched = todo.filter(item=>item.dispatched).length;
    if (queue[i].pending_issues === todo.length && queue[i].dispatched_issues === dispatched) return;
    Object.assign(queue[i], {pending_issues:todo.length, dispatched_issues:dispatched});
    const flag = tableRows.get(job.job_id)?.querySelector('[data-rq-flags]');
    if (flag) flag.textContent=flags(queue[i]);
    apply(position.page);
  }
  update.sync = () => apply(position.page);
  update.candidates = () => candidates;
  update.selection = () => selection;
  return update;
}
