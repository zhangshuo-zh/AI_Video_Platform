/** 项目列表只保存筛选和集编号，任何一次往返均重新读取服务器的分集和阶段。 */
import { escapeHtml as esc } from '../util.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { canVisit } from '../router.js';
import { observeSearch } from '../ui/collection.js';
import { canOpenProductionEntry } from '../production-plan.js';
import { localPosition } from './preparation.js';
import { openPipelineRun } from './pipeline-links.js';
import { labels, fraction, progressTrack } from './stage-progress.js';

const position = () => localPosition('productionList');
const limit = 40;
const scope = id => ({ project_id: store.currentId, episode_id: id });
const selectable = () => !store.switchingProject && !store.pendingEpisodeWrite;
const selectedIds = (ov, saved) => ov.per_episode.filter(e => saved.ids?.has(e.episode_id)).map(e => e.episode_id);

// 切集会清空 localPosition。仅在路由已确认集归属后交接这次显式选择。
function remember(state, id, key, group = false) {
  const next = { ...state, key, from: id, group, restore: true };
  return () => Object.assign(position(), next);
}

function visit(state, id, key, group) {
  gotoEntry({ module: 'production', param: 'tasks', ...scope(id), onEnter: remember(state, id, key, group) });
}

export function taskNavigation(ov, board) {
  const state = position();
  const origin = state.from === board.episode_id && state.key;
  const tab = origin && labels[origin] && board.stages?.find(row => row.key === origin);
  const back = `<a class="btn" data-desk-back href="#production${tab ? '/' + tab.key : ''}">← ${tab ? esc(tab.label) : '项目总览'}</a>`;
  const ids = origin && state.group ? selectedIds(ov, state) : [];
  const index = ids.indexOf(board.episode_id);
  if (index < 0) return back;
  return `${back}<nav class="desk-sequence" aria-label="逐集查看所选分集">
    <button type="button" class="btn sm" data-desk-move="${ids[index-1] || ''}" ${index ? '' : 'disabled'}>上一集</button>
    <span>已选 ${index + 1} / ${ids.length}</span>
    <button type="button" class="btn sm" data-desk-move="${ids[index+1] || ''}" ${index+1 < ids.length ? '' : 'disabled'}>下一集</button>
  </nav>`;
}

export function taskProgress(board) {
  const stages = new Map(board.stages.map(row => [row.key, row]));
  return `<nav class="desk-checkpoints" aria-label="本集进度，查看全项目对应阶段">
    ${['video','review','compose','deliver'].map(key => {
      const row = stages.get(key);
      if (!row) return '';
      const status = key === 'review' && row.blocked ? `待核对 ${row.blocked} 项`
        : row.failed ? `异常 ${row.failed} 镜` : row.status;
      const note = key === 'deliver' && row.note === stages.get('compose')?.note && !row.done
        ? '待合成后签字' : row.note;
      return `<button type="button" data-task-stage="${key}" title="查看全项目的${esc(row.label)}">
        <span>${esc(row.label)} ↗</span>
        <b>${key === 'compose' || key === 'deliver' ? esc(note) : fraction(row, key)}</b>
        ${key === 'video' || key === 'review' ? `<small>${esc(status)}</small>` : ''}
      </button>`;
    }).join('')}</nav>`;
}

export function bindTaskNavigation(root) {
  const back = root.querySelector('[data-desk-back]');
  if (!back) return;
  const state = position();
  for (const button of root.querySelectorAll('[data-task-stage]')) {
    button.onclick = () => {
      if (!button.isConnected || !selectable() || state !== position()) return;
      const id = store.currentEpisodeId;
      const key = button.dataset.taskStage;
      gotoEntry({ module:'production', param:key, ...scope(id),
        onEnter:remember({ ...state, mode:'all', query:'' }, id, key) });
    };
  }
  root.querySelectorAll('[data-desk-move]').forEach(button => {
    button.onclick = () => {
      const id = Number(button.dataset.deskMove);
      if (button.isConnected && selectable() && state === position() && state.ids?.has(id)) visit(state, id, state.key, true);
    };
  });
  // 同一视图内切页时路由默认保持旧滚动位置。只有明确从分集行进入才移动到本集待办。
  if (state.from === store.currentEpisodeId && state.restore) {
    state.restore = false;
    requestAnimationFrame(() => {
      if (back.isConnected) {
        window.scrollTo(0, 0);
        back.focus({ preventScroll: true });
      }
    });
  }
}

function entryButton(row, { key, entry }, episode) {
  const target = key === 'deliver' ? { module: 'delivery', param: episode.target_composition_id || null } :
    key === 'parse' && row.total ? { module: 'assets', sub: 2 } : row.entry || entry;
  if (!target || !canVisit(target.module) || (key === 'review' && !row.total)
      || !canOpenProductionEntry(target, code => store.can(code))) return '';
  const action = key === 'parse' && !row.total ? '查看原文' : labels[key][3];
  return `<button class="btn sm" type="button" data-stage-action="${key}"
    data-entry="${esc(JSON.stringify(target))}">${action} →</button>`;
}

// 与服务端 _rollup 的 attention_episodes 同口径。失败/受阻是其子集，不能和待补数相加。
const risk = row => row.status === '失败' || row.failed > 0 || row.blocked > 0;
const attention = row => risk(row) || row.status === '需要处理';

function episodeIndex(ov, stages) {
  const items = new Map(ov.per_episode.map(e => [e.episode_id, { e, rows: {}, flags: [] }]));
  for (const [key, stage] of Object.entries(stages)) {
    if (!Object.hasOwn(labels, key)) continue;
    for (const row of stage.per_episode) {
      const item = items.get(row.episode_id);
      if (!item) continue;
      item.rows[key] = row;
      if (attention(row)) item.flags.push({ key, row });
    }
  }
  return [...items.values()];
}

function signal({ key, row }, title) {
  if (key === 'review' && row.blocked) return `结果或费用待核对 ${row.blocked} 项`;
  if (key === 'video' && row.failed) return `视频异常 ${row.failed} 镜`;
  if (row.blocked) return `${title}受阻 ${row.blocked} 镜`;
  if (risk(row)) return title + '失败';
  return title + '待处理';
}

// 只有原件可用的目标版才有这些质检状态。无片和未知状态不提示待签。
const targetQuality = { unchecked: '尚未质检', stale: '质检已失效', failed: '质检异常或未完成',
  pending: '质检待复核', passed: '质检通过' };
export const targetQualityLabel = status => Object.hasOwn(targetQuality, status) ? targetQuality[status] : '';

export function targetSignTone(e) {
  if (e.delivered === true) return 'green';
  if (!e.target_version && e.preview_confirmed === true) return 'amber';
  return e.delivered === false && e.target_version && targetQualityLabel(e.quality_status) ? 'amber' : 'gray';
}

function episodeRow(item, tab, chip, names, marked) {
  const { e, rows, flags } = item;
  const id = e.episode_id;
  const row = rows[tab.key];
  const video = rows.video;
  const status = e.delivered ? '目标版已签' : !e.target_version && e.preview_confirmed ? '预演已确认' : '目标版未签';
  const amount = row || video;
  const concerns = row ? (risk(row) ? [{ key: tab.key, row }] : []) : flags.filter(f => risk(f.row));
  const ready = video?.total && video.done === video.total;
  let note;
  if (row) {
    note = row.note;
    if (tab.key === 'video' && ready) note = '本集各镜当前视频均可用';
    if (tab.key === 'video' && row.failed) note = `异常 ${row.failed} 镜 · ${note}`;
  } else if (concerns.length) note = concerns.map(f => signal(f, names[f.key])).join(' · ');
  else if (e.composition_versions) note = rows.deliver?.note || `合成记录 ${e.composition_versions} 版`;
  else if (flags.length) note = flags.map(f => names[f.key]).join('、') + '待处理';
  else if (video?.total) note = ready ? '本集各镜当前视频均可用' : video.note;
  else note = rows.script?.done ? '准备分镜' : '尚未建立文稿';
  return `<li data-project-episode="${id}" ${id === store.currentEpisodeId ? 'aria-current="true"' : ''}>
    <div class="project-episode">
      <label class="desk-pick"><input type="checkbox" aria-label="选择第 ${e.seq} 集" data-pick-episode="${id}" ${marked ? 'checked' : ''}>
        <strong>第 ${e.seq} 集${e.title ? ' · ' + esc(e.title) : ''}</strong></label>
      ${row ? chip(row.status) : `<span class="chip ${targetSignTone(e)}">${status}</span>`}
    </div>
    <div class="project-detail">
      <b>${row ? fraction(row, tab.key) : video?.total ? '可用视频 ' + fraction(video, 'video') : '暂无分镜'}
        ${amount?.total ? progressTrack(amount) : ''}</b>
      <span${concerns.length ? ' class="desk-risk"' : ''}>${esc(note || '')}</span>
    </div>
    <div class="project-actions">
      <button type="button" class="btn sm bridge" data-open-tasks="${id}" aria-label="查看第 ${e.seq} 集待办">查看待办</button>
      ${tab.key === 'all' && store.can('job:read') && canVisit('pipeline') ? `<button type="button" class="btn sm"
        data-project-pipeline="${id}" aria-label="查看第 ${e.seq} 集产线">查看产线</button>` : ''}
      ${row ? entryButton(row, tab, e) : ''}
    </div></li>`;
}

export function bindEpisodeList(desk, ov, stages, tabs, chip, valid) {
  if (!ov.episodes) return () => {};
  const state = position();
  const items = episodeIndex(ov, stages);
  const names = Object.fromEntries(tabs.map(tab => [tab.key, tab.label]));
  const picked = state.ids = new Set(selectedIds(ov, state));
  const block = document.createElement('div');
  block.className = 'desk-list';
  block.innerHTML = `<div class="desk-filters">
    <div role="group" aria-label="按阶段状态筛选分集">${['all','risk','attention','done'].map(k =>
      `<button type="button" class="btn sm" data-desk-filter="${k}"></button>`).join('')}</div>
    <input type="search" class="ctl" id="desk-search" placeholder="搜索集号或集名" aria-label="搜索集号或集名">
    </div>
    <div class="desk-select">
      <label><input type="checkbox" data-pick-all aria-label="全选筛选结果">全选结果</label>
      <span role="status" data-desk-count></span>
      <button type="button" class="btn xs" data-desk-reset>重置筛选</button>
      <button type="button" class="btn xs" data-desk-clear>清空选择</button>
      <button type="button" class="btn sm primary" data-desk-start>逐集查看</button>
    </div><ul aria-label="分集进度"></ul>
    <div class="desk-pages"><button type="button" class="btn sm" data-desk-page="-1">上一页</button>
      <span></span><button type="button" class="btn sm" data-desk-page="1">下一页</button></div>`;
  const find = s => block.querySelector(s);
  const search = find('#desk-search');
  const all = find('[data-pick-all]');
  const list = find('ul');
  const pages = find('.desk-pages');
  search.value = state.query || '';
  let tab, result;
  const current = desk.querySelector('[data-current-tasks]');
  if (current) current.onclick = () => {
    if (valid()) visit(state, Number(current.dataset.currentTasks), tab.key, false);
  };
  function selection() {
    const n = result.filter(({ e }) => picked.has(e.episode_id)).length;
    all.checked = n > 0 && n === result.length;
    all.indeterminate = n > 0 && n < result.length;
    all.disabled = result.length === 0;
    find('[data-desk-count]').textContent = `匹配 ${result.length} / ${items.length} 集`
      + (picked.size ? ` · 已选 ${picked.size} 集` : '') + (picked.size > n ? `（另有 ${picked.size - n} 集在筛选外）` : '');
    block.classList.toggle('has-picks', !!picked.size);
    find('[data-desk-start]').hidden = find('[data-desk-clear]').hidden = !picked.size;
    find('[data-desk-reset]').hidden = !state.query && state.mode === 'all';
  }
  function paint(revealId) {
    const key = tab.key;
    const term = state.query?.trim().toLowerCase();
    const filtered = items.filter(({ e }) => !term || (`第 ${e.seq} 集 ${e.title}`).toLowerCase().includes(term)
      || `第${e.seq}集`.includes(term));
    const modes = {
      all: ['全部', () => true],
      risk: ['异常 / 受阻', item => item.rows[key] ? risk(item.rows[key]) : item.flags.some(f => risk(f.row))],
      attention: ['需处理', item => item.rows[key] ? attention(item.rows[key]) : item.flags.length > 0],
      done: [key === 'all' ? '目标版已签' : '已完成', item => item.rows[key] ? item.rows[key].status === '已完成' : item.e.delivered],
    };
    state.mode ||= 'all';
    for (const [k, [title, matches]] of Object.entries(modes)) {
      const button = find(`[data-desk-filter="${k}"]`);
      const rows = filtered.filter(matches);
      button.textContent = `${title} ${rows.length}`;
      button.setAttribute('aria-pressed', String(k === state.mode));
      if (k === state.mode) result = rows;
    }
    const count = Math.ceil(result.length / limit);
    if (revealId) {
      const index = result.findIndex(({ e }) => e.episode_id === revealId);
      if (index >= 0) state.page = Math.floor(index / limit);
    }
    state.page = Math.max(0, Math.min(count - 1, state.page || 0));
    const start = state.page * limit;
    list.innerHTML = result.slice(start, start + limit).map(item => episodeRow(item, tab, chip, names, picked.has(item.e.episode_id))).join('')
      || '<li class="project-empty">没有符合条件的分集。可更换集号、集名或重置筛选。</li>';
    pages.hidden = count <= 1;
    pages.firstElementChild.disabled = !state.page;
    pages.lastElementChild.disabled = state.page + 1 >= count;
    pages.querySelector('span').textContent = `第 ${state.page + 1} / ${count} 页`;
    selection();
  }
  observeSearch(search, value => {
    if (!valid()) return;
    state.query = value;
    state.page = 0;
    paint();
  });
  block.onchange = event => {
    if (!valid()) return;
    const input = event.target;
    if (input === all) {
      for (const { e } of result) all.checked ? picked.add(e.episode_id) : picked.delete(e.episode_id);
      paint();
    } else if (input.dataset.pickEpisode) {
      input.checked ? picked.add(Number(input.dataset.pickEpisode)) : picked.delete(Number(input.dataset.pickEpisode));
      selection();
    }
  };
  block.onclick = event => {
    if (!valid()) return;
    const btn = event.target.closest('button');
    if (!btn) return;
    const id = Number(btn.closest('[data-project-episode]')?.dataset.projectEpisode);
    if (btn.dataset.openTasks) return visit(state, id, tab.key, false);
    if (btn.dataset.projectPipeline) return openPipelineRun(scope(id), remember(state, id, tab.key));
    if (btn.dataset.stageAction) return gotoEntry({ ...JSON.parse(btn.dataset.entry), ...scope(id),
      taskOrigin: tab.label, projectJobs:tab.key === 'video', onEnter: remember(state, id, tab.key) });
    if (btn.hasAttribute('data-desk-start')) return visit(state, selectedIds(ov, state)[0], tab.key, true);
    if (btn.hasAttribute('data-desk-clear')) {
      picked.clear();
      paint();
      all.focus();
      return;
    }
    if (btn.dataset.deskPage) {
      state.page += Number(btn.dataset.deskPage);
      paint();
      list.querySelector('[data-open-tasks]')?.focus();
      return;
    }
    if (btn.hasAttribute('data-desk-reset')) {
      search.value = '';
      state.mode = 'all';
      state.page = 0;
      if (state.query) search.dispatchEvent(new Event('input'));
      else paint();
      search.focus();
      return;
    }
    state.mode = btn.dataset.deskFilter || 'all';
    state.page = 0;
    paint();
  };
  return key => {
    tab = tabs.find(t => t.key === key);
    if (key !== state.key) {
      state.mode = 'all';
      state.page = 0;
    }
    state.key = key;
    desk.querySelector('#panel-' + key).append(block);
    paint(state.from);
    if (state.from) {
      const target = find(`[data-open-tasks="${state.from}"]`);
      delete state.from;
      requestAnimationFrame(() => {
        if (target?.isConnected && valid()) {
          target.focus({ preventScroll:true });
          target.scrollIntoView({ block:'center' });
        }
      });
    }
  };
}
