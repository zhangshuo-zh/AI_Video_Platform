import { escapeHtml as esc } from '../util.js';
import { flowMap, templateNodes } from './pipeline-map.js';
import { budgetSummary, pipelineBudget } from './pipeline-budget.js';

export const isClosed = run => !!(run.finished_at || run.cancelled);
const needsWork = run => ['failed', 'attention', 'waiting_review'].includes(run.status);
export const primaryRun = rows => rows.find(r => !isClosed(r) && needsWork(r)) ||
  rows.find(r => !isClosed(r)) || rows[0];

export function runRail(list, selected, bar, tones) {
  const groups = [
    ['all', '全部', () => true],
    ['live', '未结束', r => !isClosed(r)],
    ['action', '待处理', r => needsWork(r) && !isClosed(r)],
    ['failure', '失败记录', r => isClosed(r) && r.status === 'failed'],
  ];
  const filters = groups.map(([id,title,test]) =>
    `<button class="btn sm" data-run-filter="${id}" aria-pressed="${id==='all'}">${title} ${list.filter(test).length}</button>`);
  return `<aside class="card flow-runs">
    <header><h2>生产运行</h2><button class="btn sm" data-flow-refresh>刷新</button></header>
    <div class="flow-filters">${filters.join('')}</div>
    <div class="flow-list">${list.map(r => `<button type="button" data-open-run="${r.id}"
      data-groups="${groups.filter(([, ,test]) => test(r)).map(([id]) => id).join(' ')}" aria-pressed="${r.id===selected}">
      <span><b>第 ${r.episode_seq} 集 · #${r.id}</b><span class="chip ${tones[r.status] || 'gray'}">${esc(r.status_label)}</span></span>
      <strong>${esc(r.episode_title || '未命名分集')}</strong>
      <small>${esc(r.template_name)} v${r.template_version}</small>
      ${bar(r.progress)}
    </button>`).join('')}<p class="hint" data-flow-empty hidden>没有符合条件的运行</p></div>
  </aside>`;
}

export function templateDesk(templates, position, submit, empty) {
  const chosen = templates.find(t => t.id === position.templateId)
    || templates.find(t => t.nodes.some(n => n.type === 'export_compose')) || templates[0];
  if (!chosen) return '<div class="card empty">暂无可用模板</div>';
  position.sample = templateNodes(chosen);
  return `<div class="flow-layout">
    <aside class="card flow-runs"><header><h2>选择流程</h2><span>${templates.length} 个模板</span></header>
      <div class="flow-list">${templates.map(t =>
        `<button type="button" data-flow-template="${t.id}" aria-pressed="${t===chosen}">
          <span><strong>${esc(t.name)}</strong><small>v${t.version}</small></span>
          <small>${t.nodes.length} 个步骤 · ${t.nodes.filter(n=>n.fan_out==='shot').length} 步按镜头展开</small></button>`).join('')}</div>
    </aside>
    <div class="card flow-sample">
      <div class="card-head"><h2>${esc(chosen.name)}</h2><span class="sub">v${chosen.version}</span>
        ${submit ? `<div class="right"><button class="btn sm primary" data-new-run="${chosen.id}">按此模板编排</button></div>` : ''}</div>
      <div class="card-body">
        ${empty ? '<p class="flow-welcome">本项目还没有运行。先选模板，再安排镜头和预算。</p>' : ''}
        <p>${esc(chosen.description)}</p>
        <div data-flow="template">${flowMap(position.sample)}</div>
      </div>
    </div>
  </div>`;
}

export function liveMap(detail, position) {
  const map = flowMap(detail.nodes, position.nodes?.[detail.id], true);
  return `<div data-flow="live">${map}</div>
    <ol class="pl-nodes" data-current-detail></ol>
    ${detail.budget ? `<details data-live-fold="budget" ${position.budget ? 'open' : ''}><summary>启动时预估 · ${esc(budgetSummary(detail.budget))}</summary>
      ${pipelineBudget(detail.budget)}</details>` : '<p class="hint">这条历史运行没有保存启动时预估。</p>'}`;
}

export function mountRail(root, position) {
  const rail = root.querySelector('.flow-runs');
  if (!rail) return;
  const list = rail.querySelector('.flow-list');
  const filters = [...rail.querySelectorAll('[data-run-filter]')];
  const apply = id => {
    const rows = [...list.querySelectorAll('[data-open-run]')];
    filters.forEach(b => b.setAttribute('aria-pressed', b.dataset.runFilter === id));
    rows.forEach(b => { b.hidden = !b.dataset.groups.split(' ').includes(id); });
    rail.querySelector('[data-flow-empty]').hidden = rows.some(b => !b.hidden);
    position.filter = id;
  };
  if (filters.length) {
    filters.forEach(b => b.addEventListener('click', () => apply(b.dataset.runFilter)));
    apply(position.filter || 'all');
    list.scrollTop = position.scroll || 0;
    list.addEventListener('scroll', () => { position.scroll = list.scrollTop; });
  }
}
