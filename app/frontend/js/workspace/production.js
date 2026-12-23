/** 项目进度只读，切换标签不写分集上下文。进入制作才由路由确认项目和集。 */
import { productionAmounts, countText } from '../job-money.js';
import { escapeHtml as esc } from '../util.js';
import { getParam, setParam, syncAddress } from '../navstate.js';
import { canOpenProductionEntry } from '../production-plan.js';
import { gotoEntry } from '../goto.js';
import { canVisit } from '../router.js';
import { store } from '../store.js';
import { labels, fraction, projectStages } from './stage-progress.js';

export function productionTab(tab) {
  return tab === 'tasks' || Object.hasOwn(labels, tab) ? tab : undefined;
}

function metric(title, value, warn = false) {
  return `<div><span>${title}</span><b${warn ? ' class="project-attention"' : ''}>${value}</b></div>`;
}

function summary(stage, ov, stages) {
  if (!stage) return metric('最终交付', ov.episodes ? ov.progress + '%' : '暂无分集')
    + metric('分镜总数', (stages.video?.total || 0) + ' 镜')
    + metric('可用视频', (stages.video?.done || 0) + ' 镜')
    + metric('待补资产', (stages.assets?.pending || 0) + ' 项', stages.assets?.pending);
  const { key, pending, failed, blocked } = stage;
  const [unit, text] = labels[key];
  return metric(text, fraction(stage, key))
    + metric('已完成分集', stage.completed_episodes + ' / ' + ov.episodes + ' 集')
    + metric('需处理分集', stage.attention_episodes + ' 集', stage.attention_episodes)
    + (pending ? metric('待处理', pending + ' ' + unit, true) : '')
    + (failed ? metric('失败', failed + ' ' + unit, true) : '')
    + (blocked ? metric(key === 'review' ? '结果或费用待核对' : '受阻镜头',
      blocked + (key === 'review' ? ' 项' : ' 镜'), true) : '');
}

function entryButton(row, { key, entry }) {
  // 有候选时直接到提取结果。没有解析记录时从原文发起。
  const target = key === 'deliver' ? {module:'delivery'} :
    key === 'parse' && row.total ? { module: 'assets', sub: 2 } : entry;
  if (!target || !canVisit(target.module) || (key === 'review' && !row.total)
      || !canOpenProductionEntry(target, code => store.can(code))) return '';
  const action = key === 'parse' && !row.total ? '查看原文' : labels[key][3];
  return `<button class="btn sm" type="button" data-stage-action="${key}"
    data-entry="${esc(JSON.stringify(target))}">${action} →</button>`;
}

function panel(tab, active, ov, stages, videoByEpisode, chip) {
  const { key, label } = tab;
  const stage = stages[key];
  const byId = new Map(stage?.per_episode.map(s => [s.episode_id, s]));
  const empty = '<li class="project-empty"><span>还没有分集</span>' +
    (canVisit('writing') && store.can('doc:read') ? '<button type="button" class="btn sm" data-add-episode>打开分镜表</button>' : '') + '</li>';
  const episodes = ov.per_episode.map(e => {
    const row = byId.get(e.episode_id);
    const video = videoByEpisode.get(e.episode_id);
    const status = e.delivered ? '已交付' : e.preview_confirmed ? '预演已确认' : '未交付';
    const name = `第 ${e.seq} 集${e.title ? ' · ' + esc(e.title) : ''}`;
    return `<li data-project-episode="${e.episode_id}">
      <div class="project-episode"><strong>${name}</strong>
        ${row ? chip(row.status) : `<span class="chip ${e.delivered ? 'green' : 'gray'}">${status}</span>`}</div>
      <div class="project-detail">${row
        ? `<b>${fraction(row, key)}</b><span>${esc(row.note)}</span>`
        : `<b>${video?.total ? '可用视频 ' + fraction(video, 'video') : '暂无分镜'}</b>
          <span>${e.composition_versions ? '合成记录 ' + e.composition_versions + ' 版' : '尚未合成'}</span>`}</div>
      <div class="project-actions">
        <button type="button" class="btn sm${row ? '' : ' bridge'}" data-open-tasks="${e.episode_id}"
          aria-label="查看第 ${e.seq} 集待办">查看待办</button>
        ${row ? entryButton(row, tab) : ''}
      </div></li>`;
  }).join('');
  const note = key === 'deliver' ? '此处按项目目标的最新整片签字统计。进入交付中心核对质检、打包与历史清单。'
    : key === 'assets' ? '同一资产跨集只计一次，任一集缺少所需参考图即列为待补。'
    : key === 'review' ? '按当版可用视频统计。核对项仅含关联分集的作业，可在各集待办处理。'
    : key === 'video' ? '各镜只看当前版本，旧版成功记录不计入可用视频。' : '';
  return `<section class="card project-panel" role="tabpanel" data-project-panel="${key}"
      id="panel-${key}" aria-labelledby="tab-${key}" tabindex="0" ${active === key ? '' : 'hidden'}>
    ${ov.episodes ? '<div class="project-metrics">' + summary(stage, ov, stages) + '</div>' : ''}
    <div class="project-line"><h2>${key !== 'all' ? esc(label) + ' · 各集明细' : '各集进度'}</h2>
      <span>共 ${ov.episodes} 集 · ${ov.delivered_episodes} 集已交付</span></div>
    ${note ? `<p class="project-note">${note}</p>` : ''}
    <ul>${episodes || empty}</ul>
  </section>`;
}

function costAside(stats) {
  const money = stats?.money;
  return `<aside class="card prep-cost">
    <h2>项目计费</h2>
    ${!money ? '<p>暂无费用信息。</p>' : `
      <span>全项目作业 · 实付优先，其余按报价</span>
      ${productionAmounts(money).map(x => '<b>' + esc(x) + '</b>').join('') || '<b>暂无可汇总金额</b>'}
      ${[['已确认', money.known_micros], ['待对账', money.pending_micros]].map(([label, amounts]) =>
        amounts ? '<p>' + label + '　' + esc(productionAmounts({ by_currency_micros: amounts }).join(' · ') || '暂无已计价记录') + '</p>' : '').join('')}
      <p class="project-counts">${esc(countText(money))}</p>
      <button type="button" class="btn sm" data-cost-open aria-controls="project-stats">查看项目费用明细</button>`}
  </aside>`;
}

export function projectDesk(project, data, { chip, recovery, statistics }) {
  const ov = data.overview;
  const stages = projectStages(data);
  const videoByEpisode = new Map(stages.video?.per_episode.map(s => [s.episode_id, s]));
  const tabs = [{ key: 'all', label: '项目总览' }, ...data.stages.filter(s => labels[s.key])];
  const active = tabs.find(t => t.key === getParam('production'))?.key || 'all';
  const read = store.can('job:read');
  return `<section class="view on" data-project-desk="${project.id}">
    <div class="page-head"><h1>项目工作台</h1><p>${esc(project.name)} · 全项目</p>
      <div class="right"><button type="button" class="btn" id="pb-reload">刷新进度</button></div></div>
    <div class="project-tabs" role="tablist" aria-label="全项目生产阶段">
      ${tabs.map(({key, label}) => `<a id="tab-${key}" role="tab"
        href="#production${key === 'all' ? '' : '/' + key}" data-project-tab="${key}"
        ${key === 'all' ? '' : `data-stage-link="${key}"`}
        aria-controls="panel-${key}" aria-selected="${active === key}" tabindex="${active === key ? 0 : -1}">
        <strong>${esc(label)}</strong>
        <span>${key === 'all' ? ov.episodes + ' 集' : fraction(stages[key], key)}</span></a>`).join('')}
    </div>
    <div class="prep-dashboard"${read ? '' : ' data-no-cost'}>
      <div>${tabs.map(tab => panel(tab, active, ov, stages, videoByEpisode, chip)).join('')}${recovery}</div>
      ${read ? costAside(data.stats) : ''}
    </div>
    ${read ? `<details class="prep-summary card" id="project-stats"><summary>项目统计与费用明细</summary>${statistics}</details>` : ''}
  </section>`;
}

export function bindProjectDesk(root) {
  const desk = root.querySelector('[data-project-desk]');
  if (!desk) return;
  const tabs = [...desk.querySelectorAll('[data-project-tab]')];
  // 窄屏深链也应看得见当前标签，只移动标签栏自身。
  function reveal(tab) {
    const rail = tab.parentElement;
    if (rail.scrollWidth <= rail.clientWidth) return;
    const box = tab.getBoundingClientRect();
    const bar = rail.getBoundingClientRect();
    if (box.left < bar.left || box.right > bar.right) {
      rail.scrollLeft += box.left - bar.left + (box.width - bar.width) / 2;
    }
  }
  reveal(tabs.find(t => t.tabIndex === 0));
  const valid = () => desk.isConnected && Number(desk.dataset.projectDesk) === store.currentId
    && !store.switchingProject && !store.pendingEpisodeWrite;
  function select(tab) {
    if (!valid()) return;
    for (const item of tabs) {
      const selected = item === tab;
      item.setAttribute('aria-selected', String(selected));
      item.tabIndex = selected ? 0 : -1;
      desk.querySelector('#' + item.getAttribute('aria-controls')).hidden = !selected;
    }
    reveal(tab);
    const key = tab.dataset.projectTab;
    setParam('production', key === 'all' ? undefined : key);
    syncAddress('production', null, true);
  }
  tabs.forEach((tab, i) => {
    tab.onclick = event => {
      if (event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) return;
      event.preventDefault();
      select(tab);
    };
    tab.onkeydown = event => {
      const next = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: tabs.length - 1, ' ': i }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[(next + tabs.length) % tabs.length];
      select(target);
      target.focus();
    };
  });
  desk.addEventListener('click', event => {
    if (!valid()) return;
    const btn = event.target.closest('button');
    if (!btn) return;
    if (btn.hasAttribute('data-add-episode')) return gotoEntry({ module: 'writing', sub: 2 });
    if (btn.hasAttribute('data-cost-open')) {
      const stats = desk.querySelector('#project-stats');
      stats.open = true;
      stats.querySelector('summary').focus({ preventScroll: true });
      stats.scrollIntoView({ block: 'start' });
    }
    const li = btn.closest('[data-project-episode]');
    if (!li || li.closest('[hidden]')) return;
    const scope = { project_id: store.currentId, episode_id: Number(li.dataset.projectEpisode) };
    if (btn.dataset.openTasks) gotoEntry({ module: 'production', param: 'tasks', ...scope });
    if (btn.dataset.stageAction) gotoEntry({ ...JSON.parse(btn.dataset.entry), ...scope,
      taskOrigin: desk.querySelector('[aria-selected="true"] strong').textContent });
  });
}
