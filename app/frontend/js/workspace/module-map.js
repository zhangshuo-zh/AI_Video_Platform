/** 首页复用工作台的同一次项目快照和跨项目汇总，不逐项目拉取分集。 */
import { store } from '../store.js';
import { canVisit, refreshView } from '../router.js';
import { gotoEntry } from '../goto.js';
import { escapeHtml as esc } from '../util.js';
import { episodeDrafts } from '../episode-work.js';
import { openPlanStep, productionPlan, recommendedStep } from '../production-plan.js';
import { projectStages, fraction, labels, progressPercent } from './stage-progress.js';
import { localPosition } from './preparation.js';
import { recoveryActions } from './recovery-actions.js';
import { projectMark, recentProjects, bindProjectArt } from './project-strip.js';

const can = code => store.can(code);
const encode = value => esc(JSON.stringify(value));
const link = (entry, label, style = 'sm') => `<button type="button" class="btn ${style}" data-map-link="${encode(entry)}">${esc(label)}</button>`;

function progress(data, pid) {
  const stages = projectStages(data);
  const keys = ['storyboard', 'video', 'review', 'deliver'];
  if (!data.overview.episodes) return '';
  if (!keys.every(key => stages[key])) return '<p class="note">全项目进度暂不可用，请刷新。</p>';
  return `<div class="map-progress" role="group" aria-label="全项目制作进度，点击查看阶段明细">
    ${keys.map(key => {
      const stage = stages[key];
      const width = progressPercent(stage);
      return `<button type="button" data-map-stage="${key}" data-map-link="${encode({ module: 'production', project_id: pid, param: key })}">
        <span>${labels[key][1]}</span><strong>${fraction(stage, key)}</strong>
        <i aria-hidden="true"><i style="width:${width}%"></i></i></button>`;
    }).join('')}</div>`;
}

function suggestion(board, pid) {
  const eid = board?.episode_id;
  if (!eid) return `<div class="map-next"><div><strong>${board?.error ? esc(board.error) : '从第一集开始'}</strong>
    <p>进入创作中心，查看文稿和分集。</p></div>
    ${can('doc:read') ? link({ module: 'writing', sub: 0, project_id: pid }, '打开创作中心', 'primary') : ''}</div>`;
  const rows = productionPlan(board, {
    can, issues: [], changes: [], userId: store.user?.id,
    drafts: can('job:submit') ? episodeDrafts(pid, eid).length : 0,
  });
  const lead = recommendedStep(rows.filter(r => r.lane !== 'done'), rows.find(r => r.lane === 'done'));
  const status = { wait: '进行中', optional: '可选', done: '已交付' }[lead?.lane] || '建议先做';
  const episode = `第 ${board.episode_seq} 集${board.episode_title ? ' · ' + board.episode_title : ''}`;
  return `<div class="map-next"><div>
    <span>${esc(episode)}${lead ? '　/　' + esc(lead.category) : ''}</span>
    <strong>${lead ? `${status} · ${esc(lead.title)}` : '查看本集制作待办'}</strong>
    ${lead?.note ? `<p title="${esc(lead.note)}">${esc(lead.note)}</p>` : ''}
    </div><div class="map-actions">
    ${lead ? `<button type="button" class="btn primary" data-map-step="${encode(lead)}" data-episode="${eid}">${esc(lead.action)} →</button>` : ''}
    ${link({ module: 'production', param: 'tasks', project_id: pid, episode_id: eid }, '本集待办', lead ? 'sm' : 'primary')}
    </div></div>`;
}

function currentProject(project, data) {
  if (!project || !canVisit('production')) return `<section class="card map-project"><div class="map-empty">
    <h2>${project ? '项目中心' : '从第一个项目开始'}</h2>
    <button class="btn primary" data-go="projects">${!project && can('project:write') ? '去项目中心新建' : '打开项目中心'}</button></div></section>`;
  return `<section class="card map-project" data-map-project="${project.id}">
    <div class="map-project-head">${projectMark(project)}
      <div><small>当前项目${data ? '　共 ' + data.overview.episodes + ' 集' : ''}</small><h2 title="${esc(project.name)}">${esc(project.name)}</h2></div>
      <button class="btn sm" data-recent="${project.id}">项目工作台 →</button>
    </div>
    ${data ? suggestion(data.board, project.id) + progress(data, project.id)
      : '<p class="map-empty">项目进度暂时无法读取，请刷新重试。</p>'}
    </section>`;
}

// 跨项目只使用已知的在产记录。仅当前项目提供去重后的失败组，不把累计失败次数算进来。
function taskRows(projects, currentId, recovery) {
  const rows = [];
  for (const p of projects) {
    const current = p.id === currentId;
    const add = (priority, key, label, count, entry) => {
      if (!(count > 0) || !canVisit(entry.module)) return;
      rows.push({ priority, key, label, count, current, name: p.name,
        entry: { ...entry, project_id: p.id, switchProject: true } });
    };
    if (can('job:read')) {
      const counts = { ...(current ? recovery : {}), attention: p.needs_attention };
      for (const row of recoveryActions(counts)) add(row.priority, row.key, row.label, row.count, row.entry);
      add(6, 'runs', '产线运行中', p.runs_active, { module: 'pipeline', sub: 0 });
    }
    if (can('review:read')) {
      if (can('doc:read')) add(3, 'documents', '待审文稿', p.review_documents, { module: 'review', sub: 0 });
      if (can('job:read')) add(4, 'artifacts', '待审产物', p.review_artifacts, { module: 'review', sub: 1 });
    }
    if (can('job:read')) add(5, 'compose', '已签待合成镜头', p.signed_ready, { module: 'production', param: 'compose' });
  }
  return rows.sort((a, b) => a.priority - b.priority || Number(b.current) - Number(a.current));
}

function tasks(todo, projects, recovery) {
  if (!can('project:read')) return '<section class="card map-tasks"><p class="map-empty">当前账号无项目读取权限。</p></section>';
  const rows = taskRows(projects, store.currentId, recovery);
  const filter = projects.length > 1 && store.current ? `<div role="group" aria-label="待处理范围">
    <button type="button" aria-pressed="true" data-map-filter="all">全部项目</button>
    <button type="button" aria-pressed="false" data-map-filter="current">当前项目</button></div>` : '';
  return `<section class="card map-tasks"><div class="prep-line"><h2>待处理事项</h2>${filter}</div>
    ${!todo ? '<p class="map-empty">跨项目待办未能读取，请刷新重试。</p>' : `
    <div class="map-list" aria-live="polite">
      ${rows.map(r => `<button type="button" data-map-task="${r.key}" data-current="${r.current}"
        data-map-link="${encode(r.entry)}" title="${esc(r.name)} · ${r.label}">
        <span>${r.label}</span><span>${esc(r.name)}</span><b>${r.count}</b><span aria-hidden="true">→</span></button>`).join('')}
      <p class="map-empty" ${rows.length ? 'hidden' : ''}>当前范围暂无待审、作业或产线事项</p>
    </div>
    <small><span data-map-count role="status"></span>${todo.artifact_window && can('review:read') && can('job:read') ? `<span>每个项目统计最近 ${todo.artifact_window} 条可审作业</span>` : ''}</small>`}
    </section>`;
}

export function moduleMap(todo, data) {
  const active = new Map(store.activeProjects.map(p => [p.id, p]));
  const projects = todo?.projects?.filter(p => active.has(p.id));
  const recent = projects?.map(p => active.get(p.id)) || store.activeProjects;
  return `<div class="map-lead">${currentProject(store.current, data)}
    ${tasks(projects ? todo : null, projects || [], data?.stats?.recovery?.counts)}</div>
    ${canVisit('production') ? recentProjects(recent, store.currentId) : ''}`;
}

export function bindModuleMap(root, signal) {
  bindProjectArt(root, signal);
  const pid = store.currentId;
  const episode = store.currentEpisodeId;
  const active = () => !signal.aborted && store.currentId === pid && store.currentEpisodeId === episode
    && !store.switchingProject && !store.pendingEpisodeWrite;
  const refresh = root.querySelector('[data-map-refresh]');
  refresh.onclick = async () => {
    if (!active()) return;
    refresh.disabled = true;
    try {
      await store.load();
      if (!signal.aborted) window.dispatchEvent(new CustomEvent('app:refresh'));
    } catch {
      if (active()) await refreshView();
    } finally {
      refresh.disabled = false;
    }
  };
  const filters = root.querySelectorAll('[data-map-filter]');
  const list = root.querySelector('.map-list');
  if (list) {
    const saved = localPosition('module-map');
    const count = root.querySelector('[data-map-count]');
    const updateHint = () => {
      const n = list.querySelectorAll('[data-map-task]:not([hidden])').length;
      count.textContent = n ? `${n} 组${list.scrollHeight > list.clientHeight + 1 ? ' · 列表可滚动' : ''}` : '';
    };
    const apply = scope => {
      filters.forEach(el => el.setAttribute('aria-pressed', String(el.dataset.mapFilter === scope)));
      list.querySelectorAll('[data-map-task]').forEach(el => {
        el.hidden = scope === 'current' && el.dataset.current !== 'true';
      });
      list.querySelector('.map-empty').hidden = !!list.querySelector('[data-map-task]:not([hidden])');
      list.scrollTop = 0;
      updateHint();
    };
    filters.forEach(button => button.onclick = () => {
      saved.scope = button.dataset.mapFilter;
      apply(saved.scope);
    });
    apply(filters.length && saved.scope || 'all');
    const observer = new ResizeObserver(updateHint);
    observer.observe(list);
    signal.addEventListener('abort', () => observer.disconnect(), { once: true });
  }
  root.querySelectorAll('[data-map-link]').forEach(button => button.onclick = () => {
    if (active()) gotoEntry(JSON.parse(button.dataset.mapLink));
  });
  const step = root.querySelector('[data-map-step]');
  if (step) step.onclick = () => {
    if (active()) openPlanStep(JSON.parse(step.dataset.mapStep), pid, Number(step.dataset.episode));
  };
}
