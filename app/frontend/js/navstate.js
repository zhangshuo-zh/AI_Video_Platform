/**
 * 二级导航选中项 ＋ 详情页深链参数。放在独立模块里，是因为它要同时被
 * 侧栏（点击）和视图（读当前项）用到，放在任一侧都会变成循环依赖。
 */
import { resetDesktop } from './workspace/session.js';

const state = new Map();
// 详情参数单独一张表：它和"当前在第几个二级标签"是两件事，
// 混在一个 Map 里会让 #assets/1（分类）和 #assets/1/a57（详情）看起来像同一种东西
const params = new Map();
let audioScope = null;

export function setSub(viewId, index) {
  state.set(viewId, index);
}

/** 没点过时返回 undefined，让调用方自己决定默认值 */
export function getSub(viewId) {
  return state.get(viewId);
}

/**
 * 当前二级标签下标，越界/非数字时回 0。
 *
 * 页签顺序的真相在 `modules.js`，`tabs` 由视图传入；这里只做一次越界兜底，
 * 免得渲染用 3、提示条却算成 0（四个视图过去各写一份，其中一份已经这么漂了）。
 */
export function currentSubTab(viewId, tabs) {
  const raw = Number(getSub(viewId) ?? 0);
  return Number.isInteger(raw) && raw >= 0 && raw < tabs.length ? raw : 0;
}

/** 详情深链：#assets/1/a57 里那个 57。undefined 表示停在列表。 */
export function setParam(viewId, value) {
  if (viewId === 'audio') audioScope = null;
  if (value === undefined || value === null || value === '') params.delete(viewId);
  else params.set(viewId, value);
}

export function getParam(viewId) {
  return params.get(viewId);
}

// URL 只保存镜号。页内换项目/集时丢弃上次的镜号，刷新粘贴的深链则交给镜头列表核验。
export function setAudioShot(shot, project, episode) {
  setParam('audio', shot);
  if (shot != null) audioScope = { project, episode };
}

// 音频页内选镜不重建表单，与整页导航共用同一地址格式。
export function syncAddress(id, desktop = null, push = false) {
  const sub = getSub(id);
  const param = getParam(id);
  let target = '#' + id;
  if (id === 'production') target += param ? '/' + param : '';
  else if (param !== undefined) target += '/' + (sub ?? 0) + '/a' + param;
  else if (sub !== undefined) target += '/' + sub;
  if (push && location.hash !== target) history.pushState(desktop, '', target);
  else if (location.hash !== target || desktop?.desktop !== history.state?.desktop) {
    history.replaceState(desktop, '', target);
  }
}

/** 同页展开、收起编排任务，保留当前筛选与草稿。跨页定位仍走 gotoEntry。 */
export function syncAgentRun(runId) {
  setParam('agents', runId || undefined);
  syncAddress('agents', null, true);
}

export function audioShotFor(project, episode) {
  if (audioScope && (audioScope.project !== project || audioScope.episode !== episode)) return undefined;
  return getParam('audio');
}

// 跨模块的"一次性草稿"：分镜点「生成」时把项目/集/镜/提示词交给生成中心。
// 不走 params：params 会进地址栏（#generate/0/a[object Object]），
// 而且刷新后不应该再弹一次提交框——它只是一次交棒。
let jobPrefill = null;

export function setJobPrefill(value) {
  jobPrefill = value || null;
}

export function takeJobPrefill() {
  const value = jobPrefill;
  jobPrefill = null;
  return value;
}

// 从监控打开指定状态的作业列表，进入生成中心后消费一次。
let jobListStatus = '';
export function setJobListStatus(value) { jobListStatus = value; }
export function takeJobListStatus() {
  const value = jobListStatus;
  jobListStatus = '';
  return value;
}

// 镜头工作台的来源与当前审核版本。离开工作台时清理。
let shotEntry = null;
let reviewReturn = null;
export function setShotEntry(value) { shotEntry = value; }
export function getShotEntry() { return shotEntry; }
export function setReviewReturn(value) { reviewReturn = value; }
export function takeReviewReturn() {
  const value = reviewReturn;
  reviewReturn = null;
  return value;
}

// 业务页（项目工作台／音频中心／设定中心）点「智能体巡检」时的一次性交棒。
// 同 jobPrefill：不进地址栏 hash，进入智能体中心后只消费一次。
let agentPrefill = null;
export function setAgentPrefill(value) { agentPrefill = value || null; }
export function takeAgentPrefill() {
  const value = agentPrefill;
  agentPrefill = null;
  return value;
}

// 资产创作按项目交接目标，详情页的深链参数独立保留。
let studioTarget = null;
export function setStudioTarget(value) { studioTarget = value || null; }
export function takeStudioTarget(projectId) {
  const target = studioTarget;
  studioTarget = null;
  return target?.projectId === projectId ? target : null;
}

// 仅在选集写回成功后清除旧镜头，写回失败仍可留在原镜继续操作。
export function clearEpisodeTargets() {
  resetDesktop();
  setParam('shot', undefined);
  setParam('audio', undefined);
  shotEntry = null;
}

// 记住各模块的二级页偏好，详情、审核返回位置和一次性交接只在原项目内有效。
export function clearProjectTargets() {
  resetDesktop();
  params.clear();
  audioScope = null;
  shotEntry = reviewReturn = jobPrefill = agentPrefill = studioTarget = null;
  jobListStatus = '';
}

// render 读取的参数需要暂存到页面真正挂载。慢请求被取代时只退回本模块的参数，
// 不撤销已写回的项目和集，也不把原项目或原集的详情带回来。
export function stageRoute(id, options, signal, sameContext) {
  const previous = { sub: getSub(id), param: getParam(id), shotEntry, audioScope };
  signal.addEventListener('abort', () => {
    setSub(id, previous.sub);
    if (!sameContext()) return;
    setParam(id, previous.param);
    if (id === 'shot') shotEntry = previous.shotEntry;
    if (id === 'audio') audioScope = previous.audioScope;
    if (id === 'assets') studioTarget = null;
    if (id === 'generate') jobListStatus = '';
  }, { once: true });
  if (options.sub != null) setSub(id, options.sub);
  if ('param' in options) {
    setParam(id, options.param);
    if (id === 'shot') setShotEntry(options.shotEntry || null);
    if (id === 'assets') setStudioTarget(options.studioTarget);
  }
  if (options.jobStatus) setJobListStatus(options.jobStatus);
}
