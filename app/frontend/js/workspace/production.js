/** 项目进度只读，切换标签不写分集上下文。进入制作才由路由确认项目和集。 */
import { productionAmounts, countText } from '../job-money.js';
import { escapeHtml as esc } from '../util.js';
import { getParam, setParam, syncAddress } from '../navstate.js';
import { boardLead, openPlanStep } from '../production-plan.js';
import { bindEpisodeList } from './production-episodes.js';
import { gotoEntry } from '../goto.js';
import { canVisit } from '../router.js';
import { store } from '../store.js';
import { labels, fraction, projectStages, progressTrack } from './stage-progress.js';

export function productionTab(tab) {
  return tab === 'tasks' || Object.hasOwn(labels, tab) ? tab : undefined;
}

function metric(title, value, warn = false) {
  return `<div><span>${title}</span><b${warn ? ' class="project-attention"' : ''}>${value}</b></div>`;
}

function summary(stage, ov, stages) {
  if (!stage) return metric('目标版已签', ov.episodes ? ov.progress + '%' : '暂无分集')
    + metric('分镜总数', (stages.video?.total || 0) + ' 镜')
    + metric('可用视频', (stages.video?.done || 0) + ' 镜')
    + metric('待补资产', (stages.assets?.pending || 0) + ' 项', stages.assets?.pending);
  const { key, pending, failed, blocked } = stage;
  const [unit, text] = labels[key];
  return metric(text, fraction(stage, key))
    + metric('已完成分集', stage.completed_episodes + ' / ' + ov.episodes + ' 集')
    + metric('需处理分集', stage.attention_episodes + ' 集', stage.attention_episodes)
    + (pending ? metric('待处理', pending + ' ' + unit, true) : '')
    + (failed ? metric(key === 'video' ? '视频异常' : '失败', failed + ' ' + unit, true) : '')
    + (blocked ? metric(key === 'review' ? '结果或费用待核对' : '受阻镜头',
      blocked + (key === 'review' ? ' 项' : ' 镜'), true) : '');
}

function spotlight(board, lead) {
  if (!board?.episode_id || board.error) return '';
  const status = { wait: '进行中', optional: '可选', done: '目标版已签' }[lead?.lane] || '建议先做';
  const episode = `第 ${board.episode_seq} 集${board.episode_title ? ' · ' + esc(board.episode_title) : ''}`;
  return `<section class="desk-lead" aria-label="分集制作建议">
    <div class="desk-focus">
      <span>${episode}</span>
      <h2>${lead ? `${status} · ${esc(lead.category)}　${esc(lead.title)}` : '查看分集待办'}</h2>
      <p>${lead?.note ? esc(lead.note) : '打开待办，核对本集变更与指派。'}</p>
    </div>
    <div class="desk-steps">
      ${lead ? `<button class="btn primary" type="button" data-desk-lead="${esc(lead.group)}">${esc(lead.action)} →</button>` : ''}
      <button class="btn sm" type="button" data-current-tasks="${board.episode_id}">本集待办</button>
      <button class="btn sm" type="button" data-desk-list>分集清单 ↓</button>
    </div></section>`;
}

function panel(tab, active, ov, stages) {
  const { key, label } = tab;
  const stage = stages[key];
  const empty = '<ul><li class="project-empty"><span>还没有分集</span>' +
    (canVisit('writing') && store.can('doc:read') ? '<button type="button" class="btn sm" data-add-episode>打开分镜表</button>' : '') + '</li></ul>';
  const note = key === 'deliver' ? '按项目目标对应最新版的整片签字统计。出包记录只列本版最近批次，打包和下载条件以交付中心核验为准。'
    : key === 'script' ? '按已建立原稿的集数统计。小说可直接提取，也可先改编为剧本。'
    : key === 'assets' ? '同一资产跨集只计一次，任一集缺少所需参考图即列为待补。'
    : key === 'review' ? '按当版可用视频统计。核对项仅含关联分集的作业，可在各集待办处理。'
    : key === 'video' ? '按每镜当前版本统计。视频异常含失败、取消、待核对或产物不可读，与项目作业的当前失败数可能不同。' : '';
  return `<section class="card project-panel" role="tabpanel" data-project-panel="${key}"
      id="panel-${key}" aria-labelledby="tab-${key}" tabindex="0" ${active === key ? '' : 'hidden'}>
    ${ov.episodes ? '<div class="project-metrics">' + summary(stage, ov, stages) + '</div>' : ''}
    <div class="project-line"><h2>${key !== 'all' ? esc(label) + ' · 各集明细' : '各集进度'}</h2>
      <span>共 ${ov.episodes} 集 · 目标版已签 ${ov.delivered_episodes} 集</span></div>
    ${note ? `<p class="project-note">${note}</p>` : ''}
    ${ov.episodes ? '' : empty}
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

export function deskModel(data) {
  const tabs = [{ key: 'all', label: '项目总览' }, ...data.stages.filter(s => Object.hasOwn(labels, s.key))];
  const lead = boardLead(data.board, data.overview.project_id, code => store.can(code));
  return { tabs, stages: projectStages(data), ov: data.overview, board: data.board, lead };
}

export function projectDesk(project, data, { recovery, statistics, model = deskModel(data) }) {
  const { tabs, stages, ov, board, lead } = model;
  const active = tabs.find(t => t.key === getParam('production'))?.key || 'all';
  const read = store.can('job:read');
  return `<section class="view on" data-project-desk="${project.id}">
    <div class="page-head"><h1>项目工作台</h1><p>${esc(project.name)} · 全项目</p>
      <div class="right">
        ${canVisit('projects') ? '<button type="button" class="btn sm" data-desk-to="projects">项目中心</button>' : ''}
        <button type="button" class="btn sm" data-desk-to="overview">模块地图</button>
        <button type="button" class="btn" id="pb-reload">刷新进度</button>
      </div></div>
    ${ov.episodes ? `<div class="desk-top">${spotlight(board, lead)}
      ${recovery || (read ? `<section class="card job-recovery"><div class="recovery-line"><b>项目作业</b>
        <span>${data.stats?.recovery ? '当前无失败或结果待核对' : '暂无作业异常统计'}</span></div></section>` : '')}
    </div>` : recovery}
    <div class="project-tabs" role="tablist" aria-label="全项目生产阶段">
      ${tabs.map(({key, label}) => `<a id="tab-${key}" role="tab"
        href="#production${key === 'all' ? '' : '/' + key}" data-project-tab="${key}"
        ${key === 'all' ? '' : `data-stage-link="${key}"`}
        aria-controls="panel-${key}" aria-selected="${active === key}" tabindex="${active === key ? 0 : -1}">
        <strong>${esc(label)}</strong>
        <span>${key === 'all' ? ov.episodes + ' 集' : fraction(stages[key], key)}</span>
        ${progressTrack(key === 'all' ? { done:ov.delivered_episodes, total:ov.episodes } : stages[key] || {})}</a>`).join('')}
    </div>
    <div class="prep-dashboard"${read ? '' : ' data-no-cost'}>
      <div>${tabs.map(tab => panel(tab, active, ov, stages)).join('')}</div>
      ${read ? costAside(data.stats) : ''}
    </div>
    ${read ? `<details class="prep-summary card" id="project-stats"><summary>项目统计与费用明细</summary>${statistics}</details>` : ''}
  </section>`;
}

export function bindProjectDesk(root, model, chip) {
  const desk = root.querySelector('[data-project-desk]');
  if (!desk || !model) return;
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
  const user = store.user?.id;
  const current = store.currentEpisodeId;
  const valid = () => desk.isConnected && Number(desk.dataset.projectDesk) === store.currentId
    && user === store.user?.id && current === store.currentEpisodeId && !store.switchingProject && !store.pendingEpisodeWrite;
  const jobs = desk.querySelector('.desk-top .recovery-line > b');
  if (jobs && store.can('job:read')) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn xs';
    button.textContent = '生成中心 →';
    button.dataset.deskTo = 'generate';
    jobs.after(button);
  }
  const showList = bindEpisodeList(desk, model.ov, model.stages, model.tabs, chip, valid);
  showList(tabs.find(t => t.tabIndex === 0).dataset.projectTab);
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
    showList(key);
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
    if (btn.hasAttribute('data-desk-list')) {
      const list = desk.querySelector('.desk-list');
      list.querySelector('[aria-pressed=true]').focus({ preventScroll:true });
      list.scrollIntoView({block:'start'});
    }
    if (btn.dataset.deskTo) gotoEntry({ module: btn.dataset.deskTo, project_id: store.currentId, projectJobs:true,
      ...(btn.dataset.deskTo === 'generate' && current ? {
        episode_id:current, taskOrigin:'项目作业', productionTab:getParam('production') || 'all',
      } : {}) });

    if (btn.dataset.deskLead && model.lead) openPlanStep(model.lead, store.currentId, model.board.episode_id);
  });
}
