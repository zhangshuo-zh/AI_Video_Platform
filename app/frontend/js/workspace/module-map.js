/** 首页复用工作台的同一次项目快照和跨项目汇总，不逐项目拉取分集。 */
import { store } from '../store.js';
import { canVisit, refreshView } from '../router.js';
import { directoryOrigin } from './directory-return.js';
import { gotoEntry } from '../goto.js';
import { escapeHtml as esc } from '../util.js';
import { openPlanStep, boardLead, canOpenProductionEntry } from '../production-plan.js';
import { projectStages, fraction, labels, progressPercent } from './stage-progress.js';
import { localPosition } from './preparation.js';
import { recoveryActions } from './recovery-actions.js';
import { projectLabel } from '../project-label.js';
import { projectMark, bindProjectArt } from './project-strip.js';
import { bindPortfolio, portfolio } from './map-portfolio.js';
import { bindActivity, calendarDay, recentActivity } from './map-activity.js';
import { MODULES } from '../modules.js';
import { RUNNING_STATUS } from '../job-alerts.js';

const can = code => store.can(code);
const encode = value => esc(JSON.stringify(value));
const link = (entry, label, style = 'sm') => `<button type="button" class="btn ${style}" data-map-link="${encode(entry)}">${esc(label)}</button>`;

function progress(data, pid) {
  const stages = projectStages(data);
  const keys = ['storyboard', 'video', 'review', 'deliver'];
  if (data.overview.episodes === 0) return '';
  const valid = n => Number.isSafeInteger(n) && n >= 0;
  if (!valid(data.overview.episodes) || !keys.every(key => valid(stages[key]?.done) && valid(stages[key]?.total))) {
    return '<p class="note">全项目进度暂不可用。<button type="button" class="btn sm" data-reload-board>重试</button></p>';
  }
  return `<section class="card home-stages">
    <div><h2>全项目制作进度</h2><small>共 ${data.overview.episodes} 集 · 点击查看明细</small></div>
    <div class="map-progress" role="group" aria-label="全项目制作进度，点击查看阶段明细">
    ${keys.map(key => {
      const stage = stages[key];
      const width = progressPercent(stage);
      return `<button type="button" data-map-stage="${key}" data-map-link="${encode({ module: 'production', project_id: pid, param: key })}">
        <span>${labels[key][1]}</span><strong>${fraction(stage, key)}</strong>
        <i aria-hidden="true"><i style="width:${width}%"></i></i></button>`;
    }).join('')}</div></section>`;
}

function suggestion(board, pid) {
  const eid = board?.episode_id;
  if (!eid) return `<div class="map-next"><div><strong>${board?.error ? esc(board.error) : '从第一集开始'}</strong>
    <p>进入创作中心，查看文稿和分集。</p></div>
    ${can('doc:read') ? link({ module: 'writing', sub: 0, project_id: pid }, '打开创作中心', 'primary') : ''}</div>`;
  const lead = boardLead(board, pid, can);
  const status = { wait: '进行中', optional: '可选', done: '目标版已签' }[lead?.lane] || '建议先做';
  return `<div class="map-next"><div>
    <span>${lead ? esc(lead.category) : '本集制作'}</span>
    <strong>${lead ? `${status} · ${esc(lead.title)}` : '查看本集制作待办'}</strong>
    ${lead?.note ? `<p title="${esc(lead.note)}">${esc(lead.note)}</p>` : ''}
    </div><div class="map-actions">
    ${lead ? `<button type="button" class="btn primary" data-map-step="${encode(lead)}" data-episode="${eid}">${esc(lead.action)} →</button>` : ''}
    ${link({ module: 'production', param: 'tasks', project_id: pid, episode_id: eid }, '本集待办', lead ? 'sm' : 'primary')}
    </div></div>`;
}

// 只恢复模块和可见的二级页。取回时重新校验权限，不把入口当成业务操作。
function resumeTarget() {
  const last = localPosition('home-resume').last;
  const mod = last && MODULES.find(m => m.id === last.id && !m.hidden);
  if (!mod || !canVisit(mod)) return null;
  const sub = mod.subs[last.sub] ? last.sub : undefined;
  const entry = { module: mod.id, sub, project_id: store.currentId };
  if (!canOpenProductionEntry(entry, can)) return null;
  if (mod.id === 'review' && sub !== 2 && !can(sub === 1 ? 'job:read' : 'doc:read')) return null;
  if (mod.id === 'knowledge' && !can(sub < 2 ? 'project:read' : 'doc:read')) return null;
  return { entry, label: mod.label };
}

function currentProject(project, data) {
  if (!project || !canVisit('production')) return `<section class="card map-project"><div class="map-empty">
    <h2>${project ? '项目中心' : '从第一个项目开始'}</h2>
    <button class="btn primary" data-go="projects">${!project && can('project:write') ? '去项目中心新建' : '打开项目中心'}</button></div></section>`;
  const board = data?.board;
  const chosen = store.currentEpisodeId;
  const episode = data?.overview.current;
  const same = board?.episode_id && board.episode_id === episode?.episode_id &&
    (!chosen || chosen === board.episode_id) && board.episode_seq != null;
  const empty = data?.overview.episodes === 0 && !chosen && !board?.episode_id;
  const unit = same ? `${chosen ? '' : '推荐 · '}第 ${episode.seq} 集${episode.title ? ' · ' + episode.title : ''}`
    : empty ? '暂无分集' : '分集待确认';
  const resume = same && chosen ? resumeTarget() : null;
  const workbench = resume?.entry.module === 'production';
  const name = esc(projectLabel(project, store.projects));
  return `<section class="card map-project" data-map-project="${project.id}">
    <div class="map-project-head" data-home-context>${projectMark(project)}
      <div><small>当前项目</small><h2 title="${name}">${name}</h2>
        <span class="home-unit" title="${esc(unit)}">${esc(unit)}</span></div>
      <button type="button" class="btn sm" data-recent="${project.id}"${workbench ? ' data-home-resume' : ''}>${workbench ? '继续 · ' : ''}项目工作台 →</button>
    </div>
    ${resume && !workbench ? `<button type="button" class="home-back" data-home-resume data-map-link="${encode(resume.entry)}">上次工作 · 继续${esc(resume.label)} →</button>` : ''}
    ${same || empty ? suggestion(board, project.id)
      : '<p class="map-empty">项目进度暂时无法读取，请刷新核对当前集。<button class="btn sm" data-reload-board>重试</button></p>'}
    </section>`;
}

// 先展示工作台已有的结果。其他项目补齐重试链之前，不能将累计失败当作当前失败。
function task(p, row, current) {
  const entry = { ...row.entry, project_id: p.id, switchProject: true };
  return `<button type="button" data-map-task="${row.key}" data-map-amount="${row.count}" data-map-owner="${p.id}" data-current="${current}"
    data-map-link="${encode(entry)}" title="${esc(projectLabel(p, store.projects))} · ${row.label}">
    <span>${row.label}</span><span>${esc(projectLabel(p, store.projects))}</span><b>${row.count}</b><span aria-hidden="true">→</span></button>`;
}

function tasks(todo, projects, recovery, day) {
  if (!can('project:read')) return '';
  if (!can('job:read') && !(can('review:read') && can('doc:read'))) {
    return '<section class="card map-tasks" tabindex="-1"><h2>今日待办</h2><p class="map-empty">当前账号没有读取待办的权限。</p></section>';
  }
  const urgent = [[], [], []];
  const queue = [];
  const current = store.currentId;
  const rows = new Map(Array.isArray(todo?.projects) ? todo.projects.filter(Boolean).map(p => [p.id, p]) : []);
  const required = can('job:read') ? ['needs_attention', 'runs_active', 'signed_ready'] : [];
  if (can('review:read') && can('doc:read')) required.push('review_documents');
  if (can('review:read') && can('job:read')) required.push('review_artifacts');
  const valid = n => Number.isSafeInteger(n) && n >= 0;
  const incomplete = projects.some(p => required.some(key => !valid(rows.get(p.id)?.[key])));
  for (const p of [...projects].sort((a, b) => Number(b.id === current) - Number(a.id === current))) {
    const r = rows.get(p.id);
    const here = p.id === current;
    const add = (priority, key, label, count, entry) => {
      if (valid(count) && count > 0 && canVisit(entry.module)) queue.push({ priority, here, html: task(p, { key, label, count, entry }, here) });
    };
    if (can('job:read')) {
      for (const row of recoveryActions(here && recovery ? recovery : { attention: valid(r?.needs_attention) ? r.needs_attention : null })) {
        urgent[row.priority].push(task(p, row, here));
      }
      add(3, 'runs', '产线运行中', r?.runs_active, { module: 'pipeline', sub: 0 });
      add(2, 'compose', '已签待合成镜头', r?.signed_ready, { module: 'production', param: 'compose' });
    }
    if (can('review:read')) {
      if (can('doc:read')) add(0, 'documents', '待审文稿', r?.review_documents, { module: 'review', sub: 0 });
      if (can('job:read')) add(1, 'artifacts', '待审产物', r?.review_artifacts, { module: 'review', sub: 1 });
    }
  }
  queue.sort((a, b) => a.priority - b.priority || Number(b.here) - Number(a.here));
  const filter = projects.length > 1 && store.current ? `<div role="group" aria-label="待处理范围">
    <button type="button" aria-pressed="true" data-map-filter="all">全部项目</button>
    <button type="button" aria-pressed="false" data-map-filter="current">当前项目</button></div>` : '';
  return `<section class="card map-tasks" tabindex="-1"><div class="prep-line"><h2>今日待办</h2>${filter}</div>
    <div class="map-tools"><small>${Number(day.slice(5, 7))} 月 ${Number(day.slice(8))} 日 · 含往日未结</small>
      ${can('job:read') ? '<button type="button" data-map-urgent aria-pressed="false">只看作业异常</button>' : ''}</div>
    ${!todo || incomplete ? '<div class="map-unread" role="status">部分待办未能读取 <button class="btn sm" data-reload-board>重试</button></div>' : ''}
    <div class="map-list">
      ${urgent.map((html, i) => `<div data-map-priority="${i}">${html.join('')}</div>`).join('')}
      ${queue.map(r => r.html).join('')}
      <p class="map-empty" hidden></p>
    </div>
    <small><span data-map-count role="status"></span>${todo?.artifact_window && can('review:read') && can('job:read') ? `<span>待审产物按各项目近 ${todo.artifact_window} 单</span>` : ''}</small>
  </section>`;
}

function pulse(worker, size) {
  const read = can('job:read');
  const queue = worker?.queue;
  const queueLink = (status, label, value) => `<button type="button" data-map-queue="${status}"
    data-map-link="${encode({ module: 'generate', job_status: status })}"
    title="打开有权查看的${label}作业">${label} <span data-map-queue-count="${status === 'queued' ? 'queued' : 'running'}">${value ?? '—'}</span></button>`;
  const metric = (icon, attr, title, content) => `<button type="button" ${attr}>
    <svg aria-hidden="true"><use href="#ic-${icon}"/></svg><span><small>${title}</small>${content}</span></button>`;
  const status = !worker ? '待更新' : worker.online ? '在线' : '离线';
  return `<nav class="map-pulse" aria-label="生产概览">
    ${canVisit('projects') ? metric('projects', 'data-go="projects"', `在产项目 · ${size}`, `<b data-map-delivered>${size ? '核对签字中…' : '项目中心 ↗'}</b>`) : ''}
    ${read && size ? metric('bell', 'data-map-jump=".map-tasks" data-map-critical title="按项目和异常类别分组，查看所有待核对、重试关联待查和当前失败的作业"', '紧急异常 · 作业', '<b>正在核对…</b>') : ''}
    ${read ? `<div class="map-queue">
      <svg aria-hidden="true"><use href="#ic-generate"/></svg>
      <div><small>全机队列 · 生成中心</small><div>
        ${queueLink('queued', '等待', queue?.queued)}<span>·</span>${queueLink(RUNNING_STATUS, '运行', queue?.running)}
      </div></div></div>` : ''}
    ${metric('sub-pulse', 'data-go="monitor"', '平台监控<span data-map-alert-count></span>', `<b data-map-worker>Worker ${status}</b>`)}
  </nav>`;
}

export function homeShortcuts() {
  const size = canVisit('production') && store.activeProjects.length;
  const now = new Date();
  const time = now.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
  return `<time class="map-clock">${now.getMonth()+1} 月 ${now.getDate()} 日 · ${time} 更新</time>
  <nav class="map-jumps" aria-label="首页定位">
    ${canVisit('production') ? '<button data-map-jump=".map-tasks">待办</button>' : ''}
    ${size ? '<button data-map-jump=".map-portfolio">进度</button>' : ''}
    ${size && can('job:read') ? '<button data-map-jump=".map-history">记录</button>' : ''}
    <button data-map-jump=".mod-board">全部模块 ↓</button>
  </nav>`;
}

export function moduleMap(todo, data, worker, alerts) {
  const projects = canVisit('production') ? store.activeProjects : [];
  const day = calendarDay(new Date());
  const history = can('job:read') && projects.length;
  // 归属不一致时不展示旧项目的建议、异常和进度。
  if (!store.current || data?.overview?.project_id !== store.currentId || !canVisit('production')) data = null;
  return `${pulse(worker, projects.length)}${alerts || ''}
  <div class="map-lead">${currentProject(store.current, data)}
    ${tasks(todo, projects, data?.stats?.recovery?.counts, day)}</div>
  ${data ? progress(data, store.currentId) : ''}
  <div class="map-lower">${history ? recentActivity(day) : ''}${portfolio(projects, store.currentId)}</div>`;
}

function bindTasks(root, projects, signal) {
  const list = root.querySelector('.map-list');
  if (!list) return;
  const saved = localPosition('module-map');
  const filters = root.querySelectorAll('[data-map-filter]');
  const errors = root.querySelector('[data-map-urgent]');
  const critical = root.querySelector('[data-map-critical]');
  const count = root.querySelector('[data-map-count]');
  const empty = list.querySelector('.map-empty');
  const groups = [...list.querySelectorAll('[data-map-priority]')];
  const nodes = groups.map(group => new Map([...group.children].map(el => [Number(el.dataset.mapOwner), el])));
  const pending = new Set(projects.map(p => p.id));
  const byId = new Map(projects.map(p => [p.id, p]));
  const pid = store.currentId;
  let scope = filters.length && saved.scope || 'all';
  let urgent = !!errors && !!saved.urgent;
  let loaded = false;
  let hint = '';
  function updateHint() {
    count.textContent = hint + (list.scrollHeight > list.clientHeight + 1 ? ' · 列表可滚动' : '');
  }
  function apply(reset = true) {
    filters.forEach(el => el.setAttribute('aria-pressed', String(el.dataset.mapFilter === scope)));
    errors?.setAttribute('aria-pressed', String(urgent));
    const open = new Set();
    let n = 0;
    let issues = 0;
    for (const el of list.querySelectorAll('[data-map-task]')) {
      const priority = el.parentElement !== list;
      if (priority) {
        issues++;
        open.add(el.dataset.mapOwner);
      }
      el.hidden = (scope === 'current' && el.dataset.current !== 'true') || (urgent && !priority);
      if (!el.hidden) n++;
    }
    const partial = scope === 'current' ? pending.has(pid) : pending.size;
    const checking = !loaded ? '核对中' : '部分未读';
    if (critical) {
      critical.dataset.hot = String(issues > 0);
      critical.querySelector('b').textContent = pending.size ? `${issues ? '已知 ' + issues + ' 组 · ' : ''}${checking}`
        : issues ? `${issues} 组 · ${open.size} 个项目` : '暂无异常';
      const title = root.querySelector('.mod[data-go=generate] .mod-title');
      const dot = title?.querySelector('.mod-dot');
      if (!issues) dot?.remove();
      else if (!dot) title?.insertAdjacentHTML('beforeend', '<span class="mod-dot live" aria-label="有待办"></span>');
    }
    empty.hidden = !!n;
    empty.textContent = partial && errors ? (loaded ? '异常信息不完整，请重试未读项目' : '正在核对作业异常…')
      : urgent ? '当前范围暂无作业异常' : root.querySelector('.map-unread') ? '待办信息不完整，请重试' : '当前范围暂无待办';
    hint = [n ? `${n} 组` : '', partial && errors ? checking : ''].filter(Boolean).join(' · ');
    if (reset) list.scrollTop = 0;
    updateHint();
  }
  filters.forEach(button => button.onclick = () => {
    saved.scope = scope = button.dataset.mapFilter;
    apply();
  });
  if (errors) errors.onclick = () => { saved.urgent = urgent = !urgent; apply(); };
  if (critical) critical.onclick = () => {
    scope = saved.scope = 'all';
    saved.urgent = urgent = true;
    apply();
  };
  apply();
  const observer = new ResizeObserver(updateHint);
  observer.observe(list);
  signal.addEventListener('abort', () => observer.disconnect(), { once: true });
  // 只增补、移除或更新发生变化的行，保留已选范围、焦点和滚动位置。
  return (cards, finished) => {
    loaded = finished;
    for (const [id, card] of cards) {
      const p = byId.get(id);
      if (!p || !card.recovery || !errors) continue;
      pending.delete(id);
      const rows = recoveryActions(card.recovery);
      groups.forEach((group, i) => {
        const old = nodes[i].get(id);
        const row = rows.find(r => r.priority === i);
        if (!row) {
          old?.remove();
          nodes[i].delete(id);
        } else if (old) {
          old.dataset.mapAmount = row.count;
          old.querySelector('b').textContent = row.count;
        } else {
          const here = pid === id;
          group.insertAdjacentHTML(here ? 'afterbegin' : 'beforeend', task(p, row, here));
          nodes[i].set(id, here ? group.firstElementChild : group.lastElementChild);
        }
      });
    }
    apply(false);
  };
}

export function bindModuleMap(root, signal, restoreDirectory) {
  bindProjectArt(root, signal);
  const pid = store.currentId;
  const episode = store.currentEpisodeId;
  const active = () => !signal.aborted && root.isConnected && store.currentId === pid && store.currentEpisodeId === episode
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
  const alertCount = root.querySelectorAll('.gen-alerts .gen-alert').length;
  if (alertCount) root.querySelector('[data-map-alert-count]').textContent = ` · ${alertCount} 条告警`;
  const projects = canVisit('production') ? store.activeProjects : [];
  const update = bindTasks(root, projects, signal) || (() => {});
  const cards = bindPortfolio(root, projects, signal, active, update);
  const history = bindActivity(root, projects, signal, active);
  restoreDirectory?.(cards, history);
  root.addEventListener('click', event => {
    if (!active()) return;
    const button = event.target.closest('[data-map-link],[data-map-jump]');
    if (!button) return;
    if (button.hasAttribute('data-home-resume')) {
      const current = resumeTarget();
      if (current && JSON.stringify(current.entry) === button.dataset.mapLink) gotoEntry(current.entry);
      return;
    }
    if (button.dataset.mapLink) return gotoEntry(JSON.parse(button.dataset.mapLink), directoryOrigin(button));
    const target = root.querySelector(button.dataset.mapJump);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: 'start' });
  }, { signal });
  const step = root.querySelector('[data-map-step]');
  if (step) step.onclick = () => {
    if (active()) openPlanStep(JSON.parse(step.dataset.mapStep), pid, Number(step.dataset.episode));
  };
}
