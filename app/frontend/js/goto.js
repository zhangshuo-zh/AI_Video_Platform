/** 一处「跳到哪」的公共实现。
 *
 * 为什么要单独一个模块：任务书 §12.1 要求"点击问题直接定位到具体镜头、素材或配置"。
 * 这件事以前在每个页面各写一遍（生成中心一处、工作台一处、项目工作台又一处），
 * 于是每一页支持的定位参数都不一样——服务端明明在 `locate` 里带了 `shot_id`，
 * 到某页就被丢掉，人只能回到列表自己找。集中一份之后，服务端加一种定位，
 * 所有入口一起受益。
 *
 * 定位表的取值口径见后端 `precheck.py` 的 `_item()` 与 `_shot_locate()`：
 * `module`／`sub` 说去哪儿，`shot_id`／`asset_id`／`job_id` 说去了要打开哪一个。
 */
import { getParam } from './navstate.js';
import { store } from './store.js';
import { canVisit, renderView } from './router.js';
import { hasView } from './views/index.js';

const valid = (id) => Number.isSafeInteger(id) && id > 0;

function reject(text) {
  window.dispatchEvent(new CustomEvent('app:toast', { detail: { kind: 'err', text } }));
  return false;
}

/**
 * 业务入口只描述目标。缺省留在当前项目，显式跨项目跳转须来自可信的用户操作。
 * 同步返回能否受理，页面落地、取消和失败由路由管理。草稿与回跳位置不进入地址栏。
 */
export function gotoEntry(entry, directoryOrigin) {
  const id = entry?.module;
  if (!hasView(id)) return false;
  if (!canVisit(id)) return reject('没有访问该页面的权限。');
  const prefill = id === 'generate' ? entry.jobPrefill : null;
  const agent = id === 'agents' ? entry.agentPrefill : null;
  const projectId = entry.project_id ?? prefill?.projectId ?? entry.reviewReturn?.projectId;
  const project = projectId == null ? store.currentId : Number(projectId);
  const episodeId = entry.episode_id ?? prefill?.episodeId ?? agent?.episode_id;
  const episode = episodeId == null ? undefined : Number(episodeId);
  const shot = entry.shot_id == null ? null : Number(entry.shot_id);
  const crossProject = project !== store.currentId;
  if ((crossProject && (!entry.switchProject || !store.activeProjects.some(p => p.id === project)))
    || (episode != null && !valid(episode))
    || (prefill?.projectId != null && Number(prefill.projectId) !== project)
    || (prefill?.episodeId != null && Number(prefill.episodeId) !== episode)
    || (agent?.episode_id != null && Number(agent.episode_id) !== episode)
    || (shot != null && (!valid(shot) || (id === 'audio' && !valid(episode ?? (!crossProject && store.currentEpisodeId)))))) {
    return reject('定位目标与当前项目不符，请重新选择。');
  }
  if ((prefill || agent) && !store.can('job:submit')) return reject('没有提交生成作业的权限。');
  const target = { project, episode, param: entry.param };
  if (directoryOrigin && ['generate', 'production', 'review', 'pipeline', 'composition'].includes(id)) {
    target.directoryOrigin = directoryOrigin;
  }
  if (id === 'review') {
    const pending = entry.reviewPending ?? directoryOrigin?.pending;
    if (pending === 0 || valid(pending)) target.reviewPending = pending;
  }
  if (entry.taskOrigin) {
    target.taskOrigin = entry.taskOrigin;
    target.productionTab = entry.productionTab ?? getParam('production');
  }
  if (typeof entry.onEnter === 'function') target.onEnter = entry.onEnter;
  if (entry.sub != null) target.sub = Number(entry.sub);
  if (id === 'audio') target.param = shot;
  else if (id === 'shot' && shot) {
    target.param = shot;
    target.shotEntry = { shotId: shot, jobId: Number(entry.job_id) || null,
      focus: entry.focus || (entry.job_id ? 'review' : ''), pendingFocus: Boolean(entry.pendingFocus || entry.focus || entry.job_id),
      reviewReturn: entry.reviewReturn, work: entry.work };
    if (entry.strictChoice) target.shotEntry.strictChoice = true;
    if (entry.sourceMedia) target.shotEntry.sourceMedia = entry.sourceMedia;
    if (entry.generationOrigin) target.shotEntry.generationOrigin = entry.generationOrigin;
    if (entry.batchReview) target.shotEntry.batchReview = entry.batchReview;
    if (entry.seat?.id === shot) {
      target.shotEntry.seat = entry.seat;
      if (entry.focus === 'review' && entry.seat.choice) target.shotEntry.artifactChoice = entry.seat.choice;
    }
    if (entry.segmentReturn) target.shotEntry.segmentReturn = entry.segmentReturn;
  } else if (id === 'assets' && entry.studioTarget) {
    target.sub = 1;
    target.studioTarget = { ...entry.studioTarget, projectId: project };
  } else if (id === 'assets' && entry.asset_id) {
    target.sub ??= 0;
    target.param = Number(entry.asset_id);
  } else if (['generate', 'review'].includes(id) && entry.job_id) {
    if (id === 'review') target.sub ??= 1;
    target.param = Number(entry.job_id);
    if (id === 'generate' && entry.projectJobs && valid(project)) target.jobStatus = { projectId: project };
  } else if (id === 'generate' && entry.job_recovery) {
    target.jobStatus = { recovery: entry.job_recovery, projectId: project };
  } else if (id === 'generate' && entry.projectJobs && valid(project)) {
    target.jobStatus = { projectId: project };
  } else if (id === 'generate' && entry.job_status) {
    target.jobStatus = entry.activeHistory
      ? { status: entry.job_status, activeHistory: true } : entry.job_status;
  }
  if (id === 'generate' && (entry.fromMonitor || entry.showLog)) {
    target.jobStatus = { monitor:!!entry.fromMonitor, status:entry.job_status,
      logId:entry.showLog && valid(target.param) ? target.param : null };
  }
  if (id === 'review' || id === 'composition') target.reviewReturn = entry.reviewReturn;
  if (prefill) target.jobPrefill = prefill;
  if (agent) { target.agentPrefill = agent; target.sub = 0; }
  void renderView(id, target);
  return true;
}

/** 把服务端 locate 原样接过来用（少一处字段名对不上的可能）。 */
export function gotoLocate(locate) {
  return gotoEntry(locate);
}

/** 预检清单的跨页定位。只有有效的入口才关闭填写中的弹窗。 */
export function bindPreflightLinks(modal, closeModal) {
  modal.addEventListener('click', e => {
    const btn = e.target.closest('[data-goto]');
    if (!btn) return;
    let entry;
    try { entry = JSON.parse(btn.dataset.goto); } catch { return; }
    // 项目检查、离开提醒或读取目标镜头都可能失败。路由确认进入后才清理原表单。
    gotoEntry({ ...entry, onEnter: closeModal });
  });
}
