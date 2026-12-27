/** 从项目库和模块地图直达制作页。只记一个已落地的入口，不保存 DOM、批选和编辑内容。 */
import { localPosition, preparation, preparationScope } from './preparation.js';
import { store } from '../store.js';

export function directoryOrigin(button) {
  const user = store.user?.id;
  if (button.dataset.pcLink) {
    return { id: 'projects', user, section: button.closest('tr') ? 'row' : 'current', link: button.dataset.pcLink };
  }
  const { mapJob, mapTask, mapStage, mapQueue, mapLink, mapAmount, jobStatus } = button.dataset;
  const pending = ['documents', 'artifacts'].includes(mapTask) ? Number(mapAmount) : undefined;
  if (jobStatus || !preparation()) {
    return { id: 'overview', user, section: 'summary', task: mapTask, jobStatus, pending };
  }
  const section = mapJob ? 'history' : mapTask ? 'tasks' : button.closest('[data-map-row]') ? 'portfolio'
    : mapQueue ? 'pulse' : 'project';
  const { urgent, today, scope } = localPosition('module-map');
  return { id: 'overview', user, section, job: mapJob, task: mapTask, pending, stage: mapStage, queue: mapQueue,
    link: mapLink, filters: { urgent, today, scope } };
}

function findPoint(root, point) {
  const project = point.project;
  const find = (attr, value) => value && root.querySelector(`[data-${attr}="${CSS.escape(value)}"]`);
  switch (point.section) {
    case 'current': return [root.querySelector('.pc-current [data-pc-locate]')];
    case 'row': {
      const row = root.querySelector(`#proj-rows tr[data-id="${project}"]:not([hidden])`);
      return [row?.querySelector(`[data-pc-link="${CSS.escape(point.link)}"]`), row, root.querySelector('#proj-count')];
    }
    case 'summary': {
      const status = point.jobStatus && root.querySelector(`[data-go="generate"][data-job-status="${CSS.escape(point.jobStatus)}"]`);
      if (status?.closest('.map-more')) status.closest('.map-more').open = true;
      const target = point.task && root.querySelector(`[data-map-owner="${project}"][data-map-task="${CSS.escape(point.task)}"]`);
      const panel = target?.closest('[data-summary-group]');
      if (panel) {
        panel.hidden = false;
        root.querySelector(`[aria-controls="${panel.id}"]`)?.setAttribute('aria-expanded', 'true');
      }
      return [status, target, find('summary-card', point.destination), root.querySelector('.mod-board')];
    }
    case 'tasks': return [root.querySelector(`[data-map-owner="${project}"][data-map-task="${CSS.escape(point.task)}"]`),
      root.querySelector('.map-tasks')];
    case 'history': return [find('map-job', point.job), root.querySelector('.map-history')];
    case 'portfolio': return [find('map-link', point.link), root.querySelector(`[data-map-row="${project}"] .map-name`),
      root.querySelector('.map-portfolio')];
    case 'pulse': return [find('map-queue', point.queue)];
    default: return [find('map-stage', point.stage), find('map-link', point.link), root.querySelector('.map-project-head button')];
  }
}

// 在来源页重新读取后定位。用户已动手滚动、打字或继续导航时，让出焦点。
export function directoryFocus(root, signal) {
  const saved = localPosition('directory-return');
  const point = saved.focus;
  saved.focus = null;
  if (!point || point.scope !== preparationScope()) return;
  if (point.filters) Object.assign(localPosition('module-map'), point.filters);
  const watch = new AbortController();
  const stop = () => watch.abort();
  signal.addEventListener('abort', stop, { once: true });
  for (const event of ['pointerdown', 'wheel', 'keydown', 'touchstart']) {
    window.addEventListener(event, stop, { capture: true, passive: true, signal: watch.signal });
  }
  return async (cards, history) => {
    await (point.section === 'history' ? history : cards);
    if (watch.signal.aborted || point.scope !== preparationScope()) return;
    stop();
    const node = findPoint(root, point).find(el => el?.getClientRects().length);
    if (!node) return;
    if (node.id === 'proj-count') {
      const note = root.querySelector('#proj-msg');
      if (note && note.hidden) {
        note.textContent = '原项目不在当前结果中，已保留筛选条件。';
        note.hidden = false;
      }
    }
    if (!node.hasAttribute('tabindex') && node.tagName !== 'BUTTON') node.tabIndex = -1;
    node.focus({ preventScroll: true });
    node.scrollIntoView({ block: 'center', inline: 'nearest' });
  };
}

export function mountDirectoryReturn(root, id, options, back) {
  const saved = localPosition('directory-return');
  const returning = options.backToDirectory || (options.fromHash && saved.point?.id === 'overview' ? saved.point : null);
  saved.focus = returning?.id === id ? returning : null;
  if (options.fromHash || options.taskOrigin || id !== saved.point?.destination) saved.point = null;
  const from = options.directoryOrigin;
  if (from && from.user === store.user?.id && (preparation() || from.section === 'summary')) {
    saved.point = { ...from, destination: id, project: store.currentId, scope: preparationScope() };
  }
  const point = saved.point;
  const page = root.querySelector('.view');
  if (!page || !point) return;
  // 工作台已有同一目的地的按钮，原位增强，避免同时出现两个“模块地图”。
  const existing = page.querySelector(`.page-head [data-desk-to="${point.id}"]`);
  const button = existing || document.createElement('button');
  button.type = 'button';
  button.dataset.directoryBack = '';
  button.className = 'btn sm';
  button.textContent = point.id === 'projects' ? '‹ 返回项目库' : '‹ 返回模块地图';
  button.onclick = event => {
    event.stopPropagation();
    if (button.isConnected && point.scope === preparationScope() && !store.switchingProject && !store.pendingEpisodeWrite) {
      back(point.id, { backToDirectory: point });
    }
  };
  if (existing) {
    page.querySelector('.page-head p')?.prepend(`#${point.project} `);
    return;
  }
  const nav = document.createElement('nav');
  nav.className = 'directory-return';
  nav.setAttribute('aria-label', '返回来源');
  nav.append(button);
  if (store.current && point.section !== 'pulse' && !point.jobStatus) {
    const label = document.createElement('span');
    label.textContent = `当前项目 · #${store.currentId} ${store.current.name}`;
    label.title = label.textContent;
    nav.append(label);
  }
  page.prepend(nav);
}
