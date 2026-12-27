/** 整季与单集共享运行。列表本身就是完整的 SeasonOut，无须再逐个拉取详情。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { confirmDanger, escapeHtml as esc, run } from '../util.js';
import { pollWhileVisible } from '../ui/visible-poll.js';
import { openPipelineRun } from './pipeline-links.js';

const tones = {
  running: 'blue', paused: 'amber', cancelled: 'gray', completed: 'green',
  completed_with_errors: 'amber', pending: 'gray', failed: 'red',
  waiting_review: 'amber', attention: 'amber',
};
const failed = i => i.status !== 'cancelled' && (i.status === 'failed' || i.counts?.failed > 0);
const review = i => ['waiting_review', 'attention'].includes(i.status);
const requiresAction = i => failed(i) || review(i) || i.status === 'paused';
const pending = i => i.status === 'pending';
const chip = (i, label = i.status_label) =>
  `<span class="chip ${tones[i.status] || 'gray'}">${esc(label)}</span>`;

function episodeRow(i, d, money) {
  const issue = failed(i);
  const label = !i.run_id && issue ? '启动被拒' : d.cancelled && pending(i) ? '不再排产' : i.status_label;
  const title = i.episode_title && i.episode_title !== `第 ${i.episode_seq} 集` ? i.episode_title : '';
  const hint = issue ? (i.error_message || '打开运行查看失败节点') :
    i.status === 'waiting_review' ? '打开运行定位待审节点' : i.status === 'attention' ? '打开运行核对作业结果' :
    i.status === 'paused' ? '到「产线运行」恢复本集' : '';
  const progress = i.progress;
  return `<li data-season-episode="${i.episode_id}">
    <div><b>第 ${i.episode_seq} 集</b><small>${esc(title)}</small></div>
    ${chip(i, label)}
    <div>${i.run_id ? `<progress max="100" value="${progress.percent}" aria-label="第 ${i.episode_seq} 集节点进度"></progress>
      <small>${progress.done} / ${progress.total} 节点</small>` : '<small>未建运行</small>'}</div>
    <div>${esc(money(i.cost))}<small>${i.cost?.jobs ?? 0} 条作业</small></div>
    <div>${i.run_id ? `<button type="button" class="btn sm" data-open-run="${i.run_id}">运行 #${i.run_id}</button>` :
      issue && store.can('project:read') ? `<button type="button" class="btn sm" data-batch-tasks="${i.episode_id}">本集待办</button>` : ''}</div>
    ${hint ? `<div class="pl-batch-reason ${issue ? 't-bad' : ''}">${esc(hint)}</div>` : ''}
  </li>`;
}

function seasonDetail(d, position, money) {
  const failedCount = d.items.filter(failed).length;
  const controls = store.can('job:submit') && !d.cancelled;
  const canRun = controls && !d.finished;
  const choices = [
    ['all', '全部', () => true], ['failed', '失败', failed], ['review', '待审或核对', review],
    ['paused', '已暂停', i => i.status === 'paused'], ['pending', d.cancelled ? '未排产' : '待开始', pending],
  ];
  const selected = choices.find(([key]) => key === position.seasonFilter) || choices[0];
  const rows = d.items.filter(selected[2]);
  const filters = choices.map(([key, text, match]) => {
    const n = d.items.filter(match).length;
    if (key === 'paused' && !n && key !== selected[0]) return '';
    return `<button class="btn sm" data-season-filter="${key}" aria-pressed="${selected[0] === key}">${text} ${n}</button>`;
  });
  const summary = d.cancelled ? `已取消 · ${d.cancel_reason || '不再启动后续分集'}` :
    d.finished ? (failedCount ? '已收尾，处理失败原因后可继续失败集。' : '批次已收尾，可到「产线运行」查看各集记录。') :
    d.paused ? '暂停期间不启动新集。已启动的单集仍按各自状态推进。' :
    `最多同时推进 ${d.max_active_runs} 集。单集待审或暂停时仍可能占用名额。`;
  return `<section class="card season-detail" data-season-id="${d.id}">
    <div class="pl-batch-head">
      <div><small>批次 #${d.id} · ${esc(d.template_name)} v${d.template_version} · ${esc(d.created_at)}</small>
        <h2>${esc(d.name)} ${chip(d)}</h2></div>
      <div class="pl-batch-total"><strong>${d.progress.done} / ${d.progress.total}</strong> 集完成
        <small>${d.cost.jobs} 条作业 · 累计成本 ${esc(money(d.cost))}</small></div>
    </div>
    <div class="pl-batch-strip" aria-hidden="true">${d.items.map(i => `<i data-step="${failed(i) ? 'failed' : i.status}"></i>`).join('')}</div>
    <div class="pl-batch-actions">
      <span>${esc(summary)}</span>
      ${canRun ? (d.paused
        ? '<button class="btn sm primary" data-season-resume>恢复排产</button>'
        : '<button class="btn sm" data-season-pause>暂停排产</button>') : ''}
      ${controls && failedCount ? `<button class="btn sm" data-season-retry>继续失败集（${failedCount}）</button>` : ''}
      ${canRun ? '<button class="btn sm danger" data-season-cancel>取消整季</button>' : ''}
    </div>
    <div class="pl-batch-filters" role="group" aria-label="分集筛选">${filters.join('')}</div>
    <ol class="pl-batch-rows">${rows.map(i => episodeRow(i, d, money)).join('')}</ol>
    ${rows.length ? '' : '<p class="hint">没有符合条件的集，可切回全部。</p>'}
  </section>`;
}

export function seasonBoard(list, position, money) {
  if (!list.length) return `<div class="card empty">
    <div class="empty-t">还没有整季批次</div><p>选择模板和分集，按集序排队。失败后可以只补失败项。</p>
  </div>`;
  const chosen = list.find(s => s.id === position.seasonId) || list.find(s => !s.finished) || list[0];
  if (chosen.id !== position.seasonId) position.seasonFilter = 'all';
  position.seasonId = chosen.id;
  return `<div class="pl-batch-grid">
    <aside class="card pl-batch-rail" aria-label="选择整季批次">${list.map(s => {
      const n = s.items.filter(requiresAction).length;
      return `<button type="button" data-open-season="${s.id}" aria-pressed="${s === chosen}">
        <span>#${s.id} ${chip(s)}</span><b>${esc(s.name)}</b>
        <small>${s.progress.done} / ${s.progress.total} 集完成 · 并发上限 ${s.max_active_runs} 集</small>
        ${!s.cancelled && n ? `<strong>${n} 集待处理</strong>` : ''}
      </button>`;
    }).join('')}</aside>
    ${seasonDetail(chosen, position, money)}
  </div>`;
}

// 整季表头的 failed 也包含取消，completed_with_errors 也可能仅有历史重试。
// 只让还有失败节点、或尚未建运行的启动失败项出现重试入口，结果由实际回执说明。
function retryReceipt(d) {
  const r = d.retry;
  if (!r) return '未收到重试明细，请核对分集状态。';
  const summary = [`重试 ${r.nodes} 个节点`, `清除 ${r.cleared_items} 集启动错误`, `新建 ${r.started_runs} 条运行`];
  if (r.skipped_rejected) summary.push(`跳过 ${r.skipped_rejected} 个审核驳回节点，需人工处理`);
  if (r.problems?.length) summary.push(...r.problems);
  if (d.items.some(failed)) summary.push('仍有失败项，请核对原因');
  if (d.paused) summary.push('批次仍暂停');
  return summary.join(' · ');
}

export function bindSeasonBoard(board, position, signal, money) {
  const pid = store.currentId;
  const uid = store.user?.id;
  const current = () => !signal?.aborted && board.isConnected && uid === store.user?.id && pid === store.currentId;
  const content = board.querySelector('[data-season-content]');
  const message = board.querySelector('[data-season-message]');
  const stale = board.querySelector('[data-season-stale]');
  let list = position.seasonList || [];
  delete position.seasonList;
  let reading = false, writing = false, revision = 0;
  const chosen = () => list.find(s => s.id === position.seasonId);
  const busy = () => writing || document.hidden || document.querySelector('.modal:not([hidden]),dialog[open]');
  const paint = () => {
    const rail = content.querySelector('.pl-batch-rail');
    const previous = rail && [rail.scrollLeft, rail.scrollTop];
    const active = document.activeElement;
    const selector = content.contains(active) && [...active.attributes].find(a => a.name.startsWith('data-'));
    content.innerHTML = seasonBoard(list, position, money);
    const fresh = content.querySelector('.pl-batch-rail');
    if (fresh && previous) fresh.scrollTo(...previous);
    if (selector) content.querySelector(`[${selector.name}="${CSS.escape(selector.value)}"]`)?.focus({ preventScroll: true });
  };
  const sync = async () => {
    if (!current() || busy() || reading) return;
    reading = true;
    const expected = revision;
    try {
      const next = await api.seasons(pid, { signal });
      if (!current() || busy() || revision !== expected) return;
      stale.hidden = true;
      if (JSON.stringify(list) === JSON.stringify(next)) return;
      list = next;
      paint();
    } catch {
      if (current() && revision === expected) stale.hidden = false;
    } finally { reading = false; }
  };
  board.addEventListener('season-sync', sync);
  pollWhileVisible(sync, 20000, signal);

  const action = async (d, btn, kind) => {
    if (writing || !current() || !store.can('job:submit')) return;
    const label = btn.textContent;
    const cancelling = kind === 'cancel';
    const retry = kind === 'retry';
    const target = `批次 #${d.id} · ${d.name}`;
    if ((retry || cancelling) && !(await confirmDanger({
      title: label, scope: board, returnFocus: btn, danger: cancelling,
      body: `<b>${esc(target)}</b><br>` + (retry
        ? '仅重试失败节点、重排启动被拒的集，可能增加执行机时。保留成功镜头，审核驳回项交由人工处理。'
        : '不再启动新集，所有未结束的关联运行（含复用的运行）都会收到取消请求。已完成的节点和产物保留。'),
      okText: label,
    }))) return;
    if (!current() || writing || !btn.isConnected || d !== chosen()) return;
    writing = true;
    revision++;
    const method = { pause: api.pauseSeason, resume: api.resumeSeason, cancel: api.cancelSeason, retry: api.retrySeasonFailed }[kind];
    const buttons = [...board.querySelectorAll('button')].filter(b => b !== btn && !b.disabled);
    buttons.forEach(b => { b.disabled = true; });
    try {
      let view;
      if (!(await run(label, async () => {
        view = await method(d.id, cancelling ? '在产线中心取消整季' : undefined);
        if (view?.id !== d.id || view.project_id !== pid) throw new Error('未收到目标批次回执，请刷新核对。');
      }, { btn }))) return;
      if (!current() || d !== chosen()) return;
      list = list.map(s => s === d ? view : s);
      message.textContent = `#${d.id} · ${retry ? retryReceipt(view) : view.status_label}`;
      message.hidden = false;
      paint();
    } finally {
      writing = false;
      buttons.forEach(b => { b.disabled = false; });
    }
  };

  board.addEventListener('click', e => {
    const btn = e.target.closest('button');
    if (!btn || btn.disabled || !current() || writing) return;
    const d = chosen();
    if (!d) return;
    if (btn.hasAttribute('data-open-season')) {
      message.hidden = true;
      position.seasonFilter = 'all';
      position.seasonId = Number(btn.dataset.openSeason);
      paint();
    } else if (btn.hasAttribute('data-season-filter')) {
      position.seasonFilter = btn.dataset.seasonFilter;
      paint();
    } else if (btn.hasAttribute('data-open-run')) {
      const item = d.items.find(i => i.run_id === Number(btn.dataset.openRun));
      if (item) openPipelineRun({ project_id: pid, episode_id: item.episode_id, id: item.run_id, season_id: d.id });
    } else if (btn.hasAttribute('data-batch-tasks')) {
      const item = d.items.find(i => i.episode_id === Number(btn.dataset.batchTasks));
      if (item) gotoEntry({ module: 'production', param: 'tasks', project_id: pid, episode_id: item.episode_id });
    } else {
      const kind = ['pause', 'resume', 'retry', 'cancel'].find(k => btn.hasAttribute('data-season-' + k));
      if (kind) void action(d, btn, kind);
    }
  });
}

export function setupSeasonPicker(modal) {
  const group = modal.querySelector('#season-eps');
  const boxes = [...group.querySelectorAll('input[type="checkbox"]')];
  const search = modal.querySelector('#season-search');
  const all = modal.querySelector('[data-season-all]');
  const empty = modal.querySelector('[data-season-none]');
  const counter = modal.querySelector('[data-season-count]');
  const max = modal.querySelector('#season-max');
  const shown = () => boxes.filter(b => !b.closest('.season-ep').hidden);
  const update = () => {
    const query = search.value.trim().toLowerCase();
    for (const b of boxes) {
      const row = b.closest('.season-ep');
      row.hidden = !row.querySelector('span').textContent.toLowerCase().includes(query);
    }
    const visible = shown();
    const selected = boxes.filter(b => b.checked);
    const shots = selected.reduce((s,b) => s + Number(b.dataset.shots || 0), 0);
    const noShots = selected.filter(b => b.dataset.shots === '0').length;
    const outside = selected.length - visible.filter(b => b.checked).length;
    counter.textContent = `已选 ${selected.length} 集 · ${shots} 镜 · 并发上限 ${max.value} 集` +
      (noShots ? ` · ${noShots} 集无分镜` : '') + (outside ? ` · 含搜索外 ${outside} 集` : '');
    all.disabled = !visible.length;
    all.textContent = (visible.length && visible.every(b => b.checked) ? '取消全选' : '全选') +
      (query ? `匹配的 ${visible.length} 集` : '');
    empty.hidden = !boxes.length || !!visible.length;
  };
  search.addEventListener('input', update);
  max.addEventListener('change', update);
  group.addEventListener('change', update);
  all.addEventListener('click', () => {
    const boxes = shown();
    const checked = !boxes.every(b => b.checked);
    boxes.forEach(b => { b.checked = checked; });
    group.dispatchEvent(new Event('change'));
  });
  update();
  return () => { search.value = ''; update(); };
}
