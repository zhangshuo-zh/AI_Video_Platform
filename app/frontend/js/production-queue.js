/** 同一份操作清单驱动推荐、分组、下一镜和阶段入口。局部数据不可用时仍保留其他入口。 */
import { showReel } from './cut-reel.js';
import { references } from './take.js';
import { preparation, localPosition } from './workspace/preparation.js';
import { bindChanges } from './change-impact.js';
import { episodeDrafts, loadIssueWork, taskAtCursor, taskCursor } from './episode-work.js';
import { gotoEntry } from './goto.js';
import { canTrackIssues, openIssueWork } from './issue-work.js';
import { productionPlan, stageTarget, recommendedStep, openPlanStep } from './production-plan.js';
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';

export function queueHost(board) {
  if (!board.episode_id || !board.stages?.length) {
    return `<div class="card-body"><p class="note">${esc(board.error || '选择或新建一集，即可开始制作。')}</p>
      <button class="btn sm" data-goto="${esc(JSON.stringify({ module: 'writing', sub: 2 }))}">打开分镜表</button></div>`;
  }
  const { episode_id, episode_seq, shot_tasks, handoffs } = board;
  return `<div class="card-body" id="pb-shot-tasks" data-shots="${Number(board.shots)}" data-board="${esc(JSON.stringify({
    episode_id, episode_seq, shot_tasks, handoffs,
  }))}"></div>`;
}

const reviewGroups = new Set(['attention', 'billing', 'failed', 'diagnose', 'returned', 'quality']);
const filters = { all: '全部', action: '待处理', risk: '异常与核对', mine: '指派给我', wait: '进行中', optional: '可选' };
function matches(item, filter) {
  if (filter === 'risk') return reviewGroups.has(item.group);
  return filter === 'all' || (filter === 'mine' ? item.mine : (item.lane || 'action') === filter);
}

function view(rows, { cursor, filter, open, failures, loading, episode, showMine }) {
  const pending = rows.filter(r => r.lane !== 'done');
  const selected = pending.filter(item => matches(item, filter));
  const delivered = rows.find(item => item.lane === 'done');
  const lead = recommendedStep(selected, filter === 'all' && delivered);
  const groups = new Map();
  const index = new Map(rows.map((row, i) => [row, i]));
  const button = (row, text = row.action, attrs = '', primary = false) =>
    `<button type="button" class="btn ${primary ? 'sm primary' : 'xs'}" data-plan="${index.get(row)}" ${attrs}>${esc(text)}</button>`;
  for (const row of selected) {
    if (!groups.has(row.group)) groups.set(row.group, []);
    groups.get(row.group).push(row);
  }
  const bySeq = (a, b) => a.task.seq - b.task.seq;
  groups.get('assets')?.sort(bySeq);
  const resume = taskAtCursor(selected.filter(r => r.task).sort(bySeq).map(r => r.task), cursor);
  const next = resume && selected.find(r => r.task === resume);
  const title = lead?.lane === 'done' ? '交付版' : lead?.lane === 'wait' ? '等待完成' : lead?.lane === 'optional' ? '可稍后完善' : '建议先做';
  const message = loading ? '正在汇总本集待办…' : failures.length ? '部分进度未能读取，请刷新。'
    : filter === 'all' ? '当前没有可见的待办。可查看各阶段进度或刷新待办。' : '这个筛选下暂无任务，请切换到全部。';
  return `<div class="pt-filters" role="group" aria-label="筛选制作待办">
    ${Object.entries(filters).filter(([key]) => (key !== 'mine' || showMine) &&
      (key !== 'risk' || key === filter || pending.some(item => matches(item, key))) &&
      (key !== 'optional' || filter === key || pending.some(r => r.lane === key))).map(([key, text]) =>
      `<button class="btn sm" type="button" data-plan-filter="${key}" aria-pressed="${key === filter}">
        ${text} ${pending.filter(item => matches(item, key)).length}</button>`).join('')}
    <span role="status" class="hint">第 ${episode} 集${loading ? ' · 正在核对' : ''}</span>
    <button type="button" class="btn xs" data-plan-refresh>刷新待办</button></div>
    ${failures.length ? `<p role="alert" class="bar warn">${esc(failures.join('、'))}未能读取，当前仅显示已核实的任务。请刷新待办。</p>` : ''}
    ${lead ? `<div class="pt-lead" data-lead="${lead.group}"><div class="pb-task-copy">
        <span>${lead.lane === 'done' ? '本集交付' : title + ' · ' + esc(lead.category)}</span><b>${esc(lead.title)}</b><span>${esc(lead.note)}</span></div>
        ${button(lead, lead.action, lead.lane === 'done' ? 'data-plan-start data-plan-delivery' : 'data-plan-start', true)}</div>` : `<p class="hint">${message}</p>`}
    ${next || (delivered && lead !== delivered) ? `<div class="pt-resume">
      ${next ? button(next, `继续${next.category} · 第 ${resume.seq} 镜`, 'data-task-resume') : ''}
      ${delivered && lead !== delivered ? button(delivered, delivered.note + ' · 查看交付版', 'data-plan-delivery') : ''}</div>` : ''}
    ${[...groups].map(([group, list]) => `<details class="pb-shot-task-group" data-task-group="${group}"
      ${open.has(group) ? 'open' : ''}><summary>${list.every(r => r.lane === 'optional') ? '可选补素材' : esc(list[0].category)} · ${list.length} ${list[0].task ? '镜' : '项'}</summary>
      <ul class="pb-tasks flush">${list.map(row => `<li>
        <div class="pb-task-copy"><b>${esc(row.title)}</b><span>${esc(row.note)}</span></div>
        ${button(row, row.action, row.task ? `data-task-shot="${row.task.shot_id}"` : '')}
      </li>`).join('')}</ul></details>`).join('')}`;
}

export function bindQueue(root, signal) {
  const host = root.querySelector('#pb-shot-tasks');
  if (root.querySelector('[data-project-desk]')) return;
  const projectId = store.currentId;
  const board = host && JSON.parse(host.dataset.board);
  const episodeId = board?.episode_id;
  const selected = store.currentEpisodeId;
  const active = () => !signal.aborted && host?.isConnected && projectId === store.currentId &&
    store.currentEpisodeId === selected && !store.switchingProject && !store.pendingEpisodeWrite;
  const scope = { project_id: projectId, episode_id: episodeId };
  const cursor = taskCursor(projectId, episodeId);
  const saved = preparation() ? localPosition('queue') : {};
  const open = new Set(saved.open || (cursor ? [cursor.group] : []));
  const restore = saved.target;
  delete saved.target;
  const data = { issues: [], changes: [], drafts: store.can('job:submit') ? episodeDrafts(projectId, episodeId).length : 0,
    can: code => store.can(code), userId: store.user?.id };
  const failures = new Set();
  const loading = new Set();
  let filter = (saved.filter === 'mine' && !canTrackIssues(episodeId)) ? 'all' : saved.filter || 'all', rows = [], issueRequest = 0;
  let frames, remembered;
  function previewLead(lead) {
    if (!active()) return;
    showReel(host.querySelector('.pt-lead'), lead, rows, rows.filter(r=>matches(r,filter)),
      frames, remembered, picked=>{remembered=picked});
  }
  function paint() {
    if (!host?.isConnected || signal.aborted) return;
    const focused = host.contains(document.activeElement) ? document.activeElement : null;
    const previous = rows[Number(focused?.dataset.plan)];
    const group = focused?.closest('[data-task-group]')?.dataset.taskGroup;
    const attr = focused?.dataset.planFilter;
    const frameId = focused?.dataset.cutFrame;
    for (const d of host.querySelectorAll('[data-task-group]')) {
      if (d.open) open.add(d.dataset.taskGroup);
      else open.delete(d.dataset.taskGroup);
    }
    rows = productionPlan(board, data);
    host.innerHTML = view(rows, { cursor, filter, open, failures: [...failures], loading: loading.size,
      episode: board.episode_seq, showMine: canTrackIssues(episodeId) });
    const lead = rows[host.querySelector('[data-plan-start]')?.dataset.plan];
    const stage = lead?.stage;
    previewLead(lead);
    for (const btn of root.querySelectorAll('[data-plan-stage]')) {
      btn.closest('tr').cells[0].classList.toggle('pb-priority-stage', btn.dataset.planStage === stage);
    }
    if (restore && !loading.size && !restore.done) {
      restore.done = true;
      const idx = rows.findIndex(r => r.group === restore.group && (r.task ? r.task.shot_id === restore.shot : r.title === restore.title));
      const btn = host.querySelector(`[data-task-group] [data-plan="${idx}"]`) || host.querySelector(`[data-plan-filter="${filter}"]`);
      if (btn && (!focused || focused === host)) {
        btn.focus({ preventScroll: true });
        btn.scrollIntoView({ block: 'nearest' });
      }
    }
    if (focused) {
      const idx = previous && rows.findIndex(r => r.group === previous.group && r.title === previous.title);
      const target = frameId ? `[data-cut-frame="${Number(frameId)}"]` : attr ? `[data-plan-filter="${attr}"]` : idx >= 0 ? `[data-plan="${idx}"]`
        : group ? `[data-task-group="${group}"] summary` : '[data-plan-refresh]';
      (host.querySelector(target) || host.querySelector("[data-plan-start]"))?.focus({ preventScroll: true });
    }
  }

  async function readIssues() {
    const request = ++issueRequest;
    loading.add('画面问题');
    try {
      const next = await loadIssueWork(projectId, episodeId, undefined, signal);
      if (request !== issueRequest || signal.aborted) return;
      data.issues = next;
      failures.delete('画面问题');
    } catch {
      if (request !== issueRequest || signal.aborted) return;
      data.issues = [];
      failures.add('画面问题');
    }
    loading.delete('画面问题');
    paint();
  }
  function issues(issueId) {
    if (active()) openIssueWork(root, { episodeId, issueId, signal, onChange: readIssues, taskOrigin: '画面问题' });
  }
  function go(row) {
    if (!row || !active()) return;
    saved.filter = filter;
    saved.open = [...host.querySelectorAll('details[open][data-task-group]')].map(el => el.dataset.taskGroup);
    saved.target = { group: row.group, shot: row.task?.shot_id, title: row.title };
    if (row.issueId) return issues(row.issueId);
    if (row.change) {
      const target = root.querySelector(`[data-change-shot="${row.change.shot_id || ''}"][data-change-seq="${row.change.seq}"]`);
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: 'center' });
      return;
    }
    openPlanStep(row, projectId, episodeId, filter);
  }

  root.querySelector('#pb-issue-work')?.addEventListener('click', () => issues());
  root.querySelectorAll('[data-goto]').forEach(btn => btn.addEventListener('click', () => {
    if (signal.aborted || store.currentId !== projectId || (host && !active())) return;
    const stage = btn.dataset.planStage;
    // 只对用户显式选择的同一镜头生效。分镜阶段永远进入整表，其他阶段保留原分派。
    const selected = remembered && rows[host.querySelector('[data-plan-start]')?.dataset.plan];
    const sameTarget = selected?.stage === stage && stage !== 'storyboard' &&
      selected?.task && selected.group === remembered.group &&
      selected.task.shot_id === remembered.id && selected.task.job_id === remembered.job;
    const row = sameTarget ? selected : stageTarget(rows, stage);
    if (row) go(row);
    else gotoEntry({ ...JSON.parse(btn.dataset.goto), ...scope, taskOrigin: '生产阶段' });
  }));
  if (!host) return;
  host.addEventListener('click', event => {
    const btn = event.target.closest('button');
    if (!btn || !active()) return;
    if (btn.hasAttribute('data-cut-frame')) return;
    if (btn.hasAttribute('data-plan-refresh')) window.dispatchEvent(new CustomEvent('app:refresh'));
    else if (btn.dataset.planFilter) {
      remembered=undefined;
      filter = btn.dataset.planFilter;
      saved.filter = filter;
      paint();
      host.querySelector(`[data-plan-filter="${filter}"]`).focus({ preventScroll: true });
    } else go(rows[Number(btn.dataset.plan)]);
  });
  if (canTrackIssues(episodeId)) void readIssues();
  if (root.querySelector('[data-changes]')) loading.add('本集变更');
  bindChanges(root, signal, (items, error) => {
    data.changes = items;
    loading.delete('本集变更');
    if (error) failures.add('本集变更');
    else failures.delete('本集变更');
    paint();
  });
  paint();
  if (host.closest('.studio-production') && board.shot_tasks?.length) {
    references(host,signal,episodeId,Number(host.dataset.shots), map=>{
      frames=map;
      previewLead(rows[host.querySelector('[data-plan-start]')?.dataset.plan]);
    });
  }
}
