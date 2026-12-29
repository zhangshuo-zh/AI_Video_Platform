import { mountAudioReturn } from '../workspace/audio-links.js';
import { mountAgentReturn } from '../workspace/agent-links.js';
import { openModelTarget } from '../workspace/model-links.js';
import { mountPipelineJob } from '../workspace/pipeline-links.js';
import { cutBreakdown, cutIcon, cutSwitches, bindCutSwitches } from './generate-cut.js';
import { bindQueueLive } from './generate-live.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { jobDraft, shotPromptDraft } from './generate-draft.js';
import { bindGenerationPlan } from '../workspace/generation-plan.js';
import { bindGenerationDesk, queueTabs, jobLocation, inFlight } from '../workspace/generation-desk.js';
import { kv, jobCostsHtml, jobErrorHtml, confirmJobRetry } from '../job-detail.js';
import { amountText, jobCostCell, pageCounts, countText } from '../job-money.js';
import { canRetry, canBatchRetry, recoveryHelp, recoveryOptions, recoveryTrail } from '../job-recovery.js';
import { readJobArtifacts, artifactSection, bindArtifactRetry } from '../job-artifacts.js';
import { taskBanner, taskNav, bindTaskSections, rowReadout } from './generate-task.js';
import { machineTime, timeText, statusChip } from './generate-job-display.js';
import { bindJobScenes } from './generate-scenes.js';
import { bindAffixes } from './generate-affixes.js';
import { bindJobProfiles } from './generate-profiles.js';
import { batchSelectMode, selectedJobIds, bindJobBatch, syncBatchBar, resetJobBatch } from './generate-batch.js';
import { createJobSubmit } from './generate-submit.js';
import { bindImageEditPresets, imageEditMarkup } from './image-edit-presets.js';
import { bindGenerationJumps, parameterLabel } from '../ui/generation-jumps.js';
import { canTrackIssues, openIssueWork } from '../issue-work.js';
import { episodeDrafts, workflowDraftPrefill, issueReworkPrefill, readReworkDraft, reworkDraftKey, reworkPrefill,
  writeReworkDraft } from '../episode-work.js';
import { gotoEntry } from '../goto.js';
import { canVisit, closeDetail, renderView } from '../router.js';
import { newSubmissionKey } from '../submission.js';

/**
 * 生成中心：唯一队列 + 成本账的唯一出口。
 *
 * 三条边界写在这一页里：
 *   * 队列只读服务端，页面不自己算状态、不自己推进度；
 *   * 成本只汇总 Job 的成本列，界面不做第二本账；
 *   * 参数模板只预填下一次提交，不改已经落库的 Job 快照。
 */
import { store, watchWorker } from '../store.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import { bindVideoBudget } from '../video-budget.js';
import { loadForecast, jobHint } from '../video-forecast.js';
import { openComfyGraphModal } from '../comfyui-graph.js';
import {
  checkpointOptionsMarkup, instanceOptionsMarkup, loadComfyCheckpoints,
  loadComfyInstances, loraOptionsMarkup, rememberInstanceId, rememberedInstanceId,
} from '../comfyui.js';
import { duration, elapsed, escapeHtml, run, errorBox, emptyBox, confirmDanger, bindModalDismiss,
         animateRows, openModal, setDrawerOpen, skeleton } from '../util.js';
import { modelSpec, paramHint, paramValue } from '../model-submission.js';
import { renderJobQuote } from '../job-quote.js';
import { uniqueEnginesFromOptions } from '../engine-model-picker.js';
import { workerAlerts, markMonitorTarget, RUNNING_STATUS } from '../job-alerts.js';
import { ACTIVE_PROJECTS, ORPHAN, rememberQueue, reflectQueue, queueQuery } from '../job-queue-scope.js';
import { HEALTH_LABEL, JOB_ACTIVE }
  from '../validation.js';
import { CAPS, MODES } from '../enums.js';
import { getParam, takeJobListStatus, takeJobPrefill } from '../navstate.js';
import { diagnosisHtml } from './diagnosis.js';

// 作业状态的说法与配色在 js/validation.js，能力／运行位置／计费单位在 js/enums.js。
// 原来这两套字典在本文件里各有一份（其中 STATUS 与 writing.js 那份逐字相同），
// 后端加一个终态时这里会安静地把它染成"还在跑"。
// 健康状态的英文枚举不往界面上端：人要看的是"现在缺什么"，不是 missing 这个词。
// 译名从 js/validation.js 取——模型中心与这一页共用一份，
// 别让同一个 ok 在两屏一个叫"就绪"一个叫"可用"。
// 一页取多少条。100 与从前的硬上限一致，所以「第一页」的观感没变；
// 区别在于超出的部分现在**有路可走**（往下点「更早」），而不是消失。
const PAGE_SIZE_OPTIONS = [20, 50, 100, 200];
const DEFAULT_PAGE_SIZE = 100;

function loadSavedPageSize() {
  try {
    const n = Number(localStorage.getItem('gen_page_size'));
    if (PAGE_SIZE_OPTIONS.includes(n)) return n;
  } catch { /* ignore */ }
  return DEFAULT_PAGE_SIZE;
}

// 筛选条件和模块级状态放在外面：轮询重画、切走再回来都还在
const state = {
  projectId: '', status: '', capability: '', mode: '', q: '',
  jobs: [], costs: null, error: null,
  // 分页：total 是**与当前筛选同口径**的总数（响应头 X-Total-Count），
  // page 与 pageSize 放在 state 里，保证 3 秒轮询不会把用户打回第一页。
  total: 0, page: 1, pageSize: loadSavedPageSize(), anchorId: null, paging: false,
  options: [], current: [], profiles: [],
  // 九个任务场景的只读骨架（`/model-policies/scenes`，登录即可）。
  // 读不到时留空数组——提交框照旧可用，只是少一格"按场景看候选"。
  scenes: [],
  optionsError: '',
};
/* 无主作业（所属项目已删除）默认折叠。
 * 为什么默认可折叠：管理员在「全部项目」视图里，这类行可能占绝大多数——实测
 * 本地库 16 条作业里 13 条是孤儿（81%），而且它们都是旧作业（入队时间早），
 * 按"最近入队"倒序排在真正的活上面，把有价值的三条挤到下面去了。
 *
 * 但它们**不能删也不能藏死**：迁移 0039 专门把 job.project_id 从
 * ON DELETE CASCADE 改成 SET NULL，就是为了"删项目别把花过的钱一起抹掉"
 * （作业是花钱的记录）。所以这里只是**收起来**，一行入口随时展开审计。 */
let showOrphanJobs = false;
let scopeOwner = null;
let batchProject;
let alertOrigin = null;
let showSupersededJobs = false;

const money = (value, cur) => escapeHtml(amountText(value, cur));

function projectName(id) {
  const p = store.projects.find((x) => x.id === id);
  if (id === null || id === undefined) return '已删除项目';
  return p ? projectLabel(p, store.projects) : `项目 #${id}`;
}

function projectOptions(selected) {
  return store.projects.map(p => {
    const label = projectLabel(p, store.projects) + (p.status === 'archived' ? '（已归档）' : '');
    return `<option value="${p.id}" ${p.id === Number(selected) ? 'selected' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
}

function costScopeLabel() {
  if (state.projectId === ACTIVE_PROJECTS) return '在产项目累计';
  return state.projectId ? '所选项目累计' : '全部可见作业累计';
}

function rowHtml(job, live) {
  const cap = CAPS[job.capability] || job.capability;
  const link = jobLocation(job);
  // 行内三个动作按接口要的权限点显隐（与抽屉里同一套口径）：列表只要 job:read
  // 就能出这一行，不隐的话只读的人每行都挂着三个点了必 403 的钮。
  const canCancel = store.can('job:cancel');
  const canAct = store.can('job:submit');
  // 「能不能取消/重试」由服务端下发（`JobOut.cancelable/retryable`）。
  // 老服务端没有这两个字段时才退回本地集合——本地集合只是兜底，不再是判据。
  const cancelable = typeof job.cancelable === 'boolean'
    ? job.cancelable : JOB_ACTIVE.includes(job.status);
  const retryable = canRetry(job);
  const retryHint = job.retry_hint ? ` title="${escapeHtml(job.retry_hint)}"` : '';
  const actionCancel = cancelable && canCancel
    ? `<button class="btn xs" id="gen-row-cancel-${job.id}" data-cancel="${job.id}">取消</button>` : '';
  const actionRetry = retryable && canAct
    ? `<button class="btn xs" id="gen-row-retry-${job.id}" data-retry="${job.id}"${retryHint}>重试</button>` : '';
  // 待核对的云端作业先核对再谈重试：那笔钱可能已经花了，默认重试是最坏的建议
  const actionReconcile = job.status === 'needs_attention' && job.execution_mode === 'cloud' && canAct
    ? `<button class="btn xs" id="gen-row-reconcile-${job.id}" data-reconcile="${job.id}">核对</button>` : '';
  // 所属项目已被删除的作业：这类行只增不减，一屏能排七八条一模一样的。
  // 打一个标记交给 CSS 做视觉降级——不是藏起来（它们是孤儿数据，
  // 人正要看"哪些作业没了归属"），而是让它退到背景，别和正常作业抢注意力。
  const orphan = job.project_id == null;
  const selectable = canBatchRetry(job);
  const checked = selectedJobIds.has(job.id);
  const selCell = batchSelectMode
    ? `<td class="gen-sel-col"><input type="checkbox" data-select-job="${job.id}"${checked ? ' checked' : ''}${selectable ? '' : ' disabled title="仅可勾选未重投过的本地失败作业"'} aria-label="选择作业 #${job.id}"></td>`
    : '';
  return `
    <tr data-job="${job.id}"${orphan ? ' data-orphan="1"' : ''}${batchSelectMode && checked ? ' class="is-selected"' : ''}>
      ${selCell}
      <td class="take-job">
        ${preparation() ? '' : `<span class="cq-icon">${cutIcon(job.capability)}</span>`}
        ${preparation() ? `<button class="job-id" data-inspect-job="${job.id}" aria-label="预览作业 #${job.id}">#${job.id}</button>` : `<b class="job-id">#${job.id}</b>`}
        <span class="t-desc" aria-label="提示词摘要" title="提示词摘要 · ${escapeHtml(job.prompt_preview || '')}">${escapeHtml(job.prompt_preview || '（无提示词）')}</span>
      </td>
      <td>${escapeHtml(projectName(job.project_id))}
        ${link ? `<span class="t-desc">${escapeHtml(link)}</span>` : ''}</td>
      <td><span class="chip plain" title="${escapeHtml(job.kind)}">${escapeHtml(cap)}</span></td>
      <td>${escapeHtml(job.execution_mode_label || MODES[job.execution_mode] || job.execution_mode)}
        <span class="t-desc" title="${escapeHtml(job.provider_code + '/' + job.model_code)}">${escapeHtml(job.provider_code)} / ${escapeHtml(job.model_code)}</span></td>
      <td>${statusChip(job.status, job.status_label)}
        ${rowReadout(job, live)}
        ${job.retry_of_job_id ? `<span class="t-desc">重试 #${job.retry_of_job_id}</span>` : ''}
        ${job.retry_count ? `<span class="t-desc">已被重试 ${job.retry_count} 次</span>` : ''}</td>
      <td class="r">${jobCostCell(job)}</td>
      <td class="r">${live?.started_seconds != null ? elapsed(live.started_seconds) : duration(job.elapsed_ms)}</td>
      <td class="t-dim">${timeText(job.queued_at)}</td>
      <td class="r job-actions">
        <button class="btn xs" data-open="${job.id}" aria-label="详情 · 作业 #${job.id}">详情</button>
        ${actionReconcile}${actionCancel}${actionRetry}
      </td>
    </tr>`;
}

function emptyHtml() {
  if (state.q || state.status || state.capability || state.mode || state.projectId) {
    return emptyBox('没有符合条件的作业',
      '<p>试试其他关键词，或查看全部项目的作业。</p><button class="btn sm" data-clear-filters>清除筛选</button>');
  }
  return emptyBox('队列是空的', `
    <p>提交后的作业会在这里显示进度和结果。</p>
    ${store.can('job:submit') ? '<button class="btn primary" data-new-job>提交第一条作业</button>' : ''}`);
}

/**
 * 翻页条。三种状态：
 *   * 第一页且没有更多 → 整条不渲染（不摆一个点不动的按钮）；
 *   * 还有更早的     → 「更早的 N 条」按钮 + 已显示几／共几；
 *   * 已经翻到底     → 一行只读说明，明确「到底了」，别让人反复点。
 * 分母用 state.total（响应头里的同口径总数），不是数组长度——
 * 数组长度只是「这一屏装了几条」，拿它当分母就是这个缺口最初的样子。
 */
function pageButtons(current, totalPages) {
  if (totalPages <= 1) return [1];
  const pages = new Set([1, totalPages]);
  for (let p = current - 2; p <= current + 2; p++) {
    if (p >= 1 && p <= totalPages) pages.add(p);
  }
  const sorted = [...pages].sort((a, b) => a - b);
  const out = [];
  let prev = 0;
  for (const p of sorted) {
    if (p - prev > 1) out.push('…');
    out.push(p);
    prev = p;
  }
  return out;
}

function pagerData() {
  const loaded = state.jobs.length;
  const total = state.total || loaded;
  if (!total && !loaded) return null;
  const totalPages = Math.max(1, Math.ceil(total / state.pageSize));
  const current = Math.min(Math.max(1, state.page), totalPages);
  const auditOnly = state.projectId === ORPHAN;
  const visible = auditOnly || showOrphanJobs ? loaded : state.jobs.filter(j => j.project_id != null).length;
  const hiddenOrphans = auditOnly ? 0 : loaded - visible;
  const infoText = (auditOnly
    ? `第 ${current} / ${totalPages} 页 · 本页 ${visible} 条无主作业 · 共 ${total} 条`
    : `第 ${current} / ${totalPages} 页 · 本页 ${visible} / 共 ${total} 条`)
    + (hiddenOrphans > 0 ? `（另有 ${hiddenOrphans} 条无主折叠）` : '');
  const navBtns = pageButtons(current, totalPages).map((item) => {
    if (item === '…') return '<span class="gen-page-ellipsis">…</span>';
    return `<button type="button" class="btn xs ${item === current ? 'primary' : ''}" data-page="${item}" ${item === current ? 'aria-current="page"' : ''}>${item}</button>`;
  }).join('');
  const navHtml = `
        <button type="button" class="btn xs" data-page="1" ${current <= 1 || state.paging ? 'disabled' : ''}>首页</button>
        <button type="button" class="btn xs" data-page="${current - 1}" ${current <= 1 || state.paging ? 'disabled' : ''}>上一页</button>
        ${navBtns}
        <button type="button" class="btn xs" data-page="${current + 1}" ${current >= totalPages || state.paging ? 'disabled' : ''}>下一页</button>
        <button type="button" class="btn xs" data-page="${totalPages}" ${current >= totalPages || state.paging ? 'disabled' : ''}>末页</button>`;
  return { totalPages, current, infoText, navHtml };
}

function pagerHtml() {
  const d = pagerData();
  if (!d) return '';
  const sizeOpts = PAGE_SIZE_OPTIONS.map((n) =>
    `<option value="${n}" ${n === state.pageSize ? 'selected' : ''}>${n} 条/页</option>`).join('');
  return `<div class="gen-more-row gen-pager">
    <span class="t-desc gen-pager-info">${d.infoText}</span>
    <div class="gen-pager-controls">
      <span class="gen-more-spin"${state.paging ? '' : ' hidden'}>翻页中</span>
      <select id="gen-page-size" class="ctl xs" aria-label="每页展示条数">${sizeOpts}</select>
      <div class="gen-pager-nav">${d.navHtml}</div>
      <label class="gen-page-jump">跳至 <input id="gen-page-input" class="ctl xs" type="number" min="1" max="${d.totalPages}" value="${d.current}" aria-label="页码"> 页</label>
    </div>
  </div>`;
}

function statsHtml() {
  const q = store.confirmedWorker?.queue;
  const costs = state.costs;
  // 机时只跟随成本账的项目范围。活跃数取本页原始作业，包含折叠项，不使用推送快照的抽样数。
  const scope = state.projectId ? costScopeLabel() : '全部可见累计';
  const extra = state.projectId === ORPHAN || !costs ? '' : `
    <span class="gen-stat" data-machine-time title="本地机时按成本账范围累计，不随列表筛选或翻页变化">
      <b>${machineTime(costs.local?.elapsed_ms)}</b> ${scope}机时</span>`;
  const active = state.jobs.filter(job => JOB_ACTIVE.includes(job.status)).length;
  const folded = !showOrphanJobs && state.projectId !== ORPHAN && state.jobs.some(j => j.project_id == null);
  const summary = state.jobs.length ? countText(pageCounts(state.jobs)) : '暂无作业';
  const current = state.error ? '' : `
    <span data-page-activity title="活跃包括等待、启动、运行和请求取消的作业">本页 ${state.jobs.length} 条 · 活跃 ${active}${folded ? '（含折叠项）' : ''}</span>
    <span class="note" data-page-costs>当前页 · ${escapeHtml(summary)}</span>`;
  return `
    <button type="button" class="gen-stat" data-queue-filter="queued" title="全机等待数量可能包含不可见作业。点击查看有权访问的等待作业">
      <b>${q?.queued ?? '—'}</b> 全机等待</button>
    <button type="button" class="gen-stat" data-queue-filter="${RUNNING_STATUS}" title="全机运行包括启动、运行和请求取消。点击只列出有权访问的作业">
      <b>${q?.running ?? '—'}</b> 全机运行</button>
    <span class="gen-stat" title="符合当前筛选条件的跨页作业总数"><b>${state.error ? '—' : state.total}</b> 当前匹配<span class="gen-cross-page"> · 跨页</span></span>${extra}
    ${state.error || preparation() ? '' : cutBreakdown(state.jobs)}${current}`;
}

function alertsHtml() {
  const feed = [...(store.confirmedWorker?.alerts || [])].sort((a,b) => Number(b.level === 'bad') - Number(a.level === 'bad'));
  const alerts = workerAlerts(feed, {
    readJobs: store.can('job:read'), monitor: canVisit('models'), monitorTarget: true,
    waiting: store.confirmedWorker?.queue?.queued,
  });
  return alerts.length ? `<div class="gen-alerts">${alerts.join('')}</div>` : '';
}

function costHtml() {
  if (state.projectId === ORPHAN) return '<p class="note cost-caliber">无主作业不汇总项目费用。打开单条作业可查看原始成本记录。</p>';
  const costs = state.costs;
  if (!costs) return skeleton(2, 'card');
  const local = costs.local || { jobs: 0 };
  if (!costs.total_jobs && !costs.currencies.length && !local.jobs && !costs.unpriced_jobs) {
    return `<div class="empty">
      <div class="empty-t">还没有花费</div>
      <p>第一条作业跑完，这里就会按币种和能力自动汇总。项目中心只显示累计数，明细只在这一页。</p>
    </div>`;
  }
  const tiles = costs.currencies.map((c) => `
    <div class="cost-tile">
      <div class="cost-top"><span>${escapeHtml(c.currency)}</span>
        <b>${money(c.total_micros, c.currency)}</b></div>
      <div class="cost-meta">${c.jobs} 笔 · 其中费用待对账 ${c.pending} 笔</div>
      <div class="cost-caps">
        ${c.by_capability.map((x) => `<span class="cost-cap">
          <span>${escapeHtml(x.capability_label)}</span>
          <b>${money(x.total_micros, c.currency)}</b>
          <i>${x.jobs} 笔</i></span>`).join('')}
      </div>
    </div>`).join('');
  const localTile = local.jobs ? `
    <div class="cost-tile local">
      <div class="cost-top"><span>本地</span><b>${machineTime(local.elapsed_ms)}</b></div>
      <div class="cost-meta">${local.jobs} 笔 · 不按量计费</div>
      <div class="cost-caps">
        <span class="cost-cap"><span>CPU</span><b>${duration(local.cpu_ms)}</b></span>
        <span class="cost-cap"><span>峰值内存</span><b>${Math.round(Number(local.max_rss_kb || 0) / 1024)} MB</b></span>
      </div>
      <p class="cost-note">机时按本地作业耗时累加。峰值内存取执行器进程的历史峰值。</p>
    </div>` : '';
  return `<p class="note cost-caliber" data-ledger-counts><strong>${costScopeLabel()} ${costs.total_jobs ?? '—'} 条</strong>
      <span>${escapeHtml(countText(costs))}</span></p>
    ${tiles || localTile ? `<div class="cost-grid">${tiles}${localTile}</div>` : '<p class="note cost-caliber">没有可汇总金额，请查看原单。</p>'}
    <p class="note cost-caliber">同币种优先计入实付，其余采用已登记的报价。不计费和未定价的作业不计入合计。
      结果、费用和缺价分别统计，同一笔可以同时出现。本地作业只统计机时。</p>`;
}

function filtersHtml() {
  const orphanOpt = store.isManager
    ? `<option value="${ORPHAN}" ${state.projectId === ORPHAN ? 'selected' : ''}>无主（项目已删除）</option>` : '';
  const projectOpts = `<option value="">全部项目</option>
    <option value="${ACTIVE_PROJECTS}" ${state.projectId === ACTIVE_PROJECTS ? 'selected' : ''}>在产项目</option>
    ${orphanOpt}${projectOptions(state.projectId)}`;
  const statusOpts = [
    ['', '全部状态'],
    ['queued', '等待中'],
    [inFlight, '排队与执行'],
    [RUNNING_STATUS, '进行中'],
    ['succeeded', '已成功'],
    ['failed', '已失败'],
    ['cancelled', '已取消'],
    ['needs_attention', '结果待核对'],
    ...recoveryOptions(),
  ].map(([v, l]) => `<option value="${v}" ${v === state.status ? 'selected' : ''}>${l}</option>`);
  const capOpts = [['', '全部能力']].concat(Object.entries(CAPS))
    .map(([v, l]) => `<option value="${v}" ${v === state.capability ? 'selected' : ''}>${l}</option>`);
  const modeOpts = [['', '全部执行方式'], ['local', '本地'], ['cloud', '云端']]
    .map(([v, l]) => `<option value="${v}" ${v === state.mode ? 'selected' : ''}>${l}</option>`);
  return `
    <select id="gen-project" aria-label="按项目筛选" class="ctl">${projectOpts}</select>
    <select id="gen-status" aria-label="按状态筛选" class="ctl">${statusOpts.join('')}</select>
    <select id="gen-capability" aria-label="按能力筛选" class="ctl">${capOpts.join('')}</select>
    <select id="gen-mode" aria-label="按执行方式筛选" class="ctl">${modeOpts.join('')}</select>
    <input id="gen-q" aria-label="搜索作业号或提示词" class="ctl" placeholder="搜作业号或提示词" value="${escapeHtml(state.q)}">
    <label class="gen-filter-check" title="默认隐藏已被重投取代的历史旧失败作业，勾选可查看全量"><input type="checkbox" id="gen-show-superseded" ${showSupersededJobs ? 'checked' : ''}> 显示已重投旧记录</label>
    <button class="btn xs" id="gen-refresh">刷新</button>`;
}

export default {
  async render() {
    const entry = takeJobListStatus();
    const listStatus = entry?.monitor || entry?.logId ? entry.status : entry;
    this.logTarget = entry?.logId;
    // 换账号或收回管理权限时，不能沿用旧列表、费用、告警和返回位置。
    const canSubmit = store.can('job:submit');
    const owner = [store.user?.id, store.isManager, canSubmit].join('/');
    if (scopeOwner !== owner || batchProject !== store.currentId || !canSubmit) resetJobBatch();
    batchProject = store.currentId;
    if (scopeOwner !== owner || listStatus) {
      const fromQueue = entry?.monitor && scopeOwner === owner;
      alertOrigin = fromQueue ? alertOrigin || rememberQueue(state, showSupersededJobs, showOrphanJobs) : null;
      scopeOwner = owner;
      Object.assign(state, { projectId: '', status: '', mode: '', capability: '', q: '', page: 1,
        costs: null });
      if (listStatus) resetJobBatch(false);
      showSupersededJobs = false;
      showOrphanJobs = false;
      Object.assign(state, { anchorId: null, jobs: [], total: 0, paging: false, error: null });
    }
    if (listStatus?.activeHistory) {
      state.projectId = ACTIVE_PROJECTS;
      state.status = listStatus.status;
      showSupersededJobs = state.status === 'failed';
    } else if (listStatus?.projectId) {
      Object.assign(state, { status: listStatus.recovery ? `recovery-${listStatus.recovery}` : '', projectId: String(listStatus.projectId),
        capability: '', mode: '', q: '', page: 1 });
    } else if (listStatus) {
      const normalized = listStatus === 'queued,starting,running,cancel_requested'
        ? RUNNING_STATUS : listStatus;
      Object.assign(state, { status: normalized, projectId: '', capability: '', mode: '', q: '', page: 1 });
    }
    return `
    <section class="view on gen-view${preparation() ? ' gen-desk' : ''}">
      <div class="page-head">
        <h1>生成中心</h1>
        <p>${preparation() ? '任务队列 · 结果对比' : '本地优先 · 云端逐条确认费用'}</p>
        <div class="right">
          <button type="button" class="gen-worker" data-task-monitor>
            <span id="gen-worker" role="status">正在读取执行器状态</span>
            <span><span class="gen-monitor-label">平台</span>监控 ↗</span></button>
          <span class="sse-live-badge" id="gen-sse-badge" title="列表推送与执行器分别连接，推送只用于提醒刷新">列表连接中</span>
          <button class="btn" id="gen-profiles">参数模板</button>
          ${canSubmit ? `<button class="btn${batchSelectMode ? ' primary' : ''}" id="gen-batch-toggle" aria-pressed="${batchSelectMode}">${batchSelectMode ? '退出批量' : '批量重试'}</button>` : ''}
          ${canSubmit ? `<button class="btn primary" id="gen-new" aria-describedby="gen-target-label">${preparation() ? '编排任务' : '提交作业'}</button>` : ''}
        </div>
      </div>

      <div class="gen-target" hidden>
        <span id="gen-target-label" role="status"><span></span><strong></strong></span>
        ${canSubmit ? '<button type="button" class="btn sm" id="gen-new-filtered" aria-describedby="gen-target-label" hidden>为筛选项目新建</button>' : ''}
        <button type="button" class="btn sm" id="gen-failure-scope" hidden></button>
      </div>
      ${preparation() ? '<div class="asset-stats gen-stats" id="gen-stats"></div>' : ''}

      <div id="gen-alerts"></div>
      <div class="queue-origin" id="gen-alert-return" ${alertOrigin ? '' : 'hidden'}>
        <span>临时筛选 · 只列出有权查看的作业，全机数量可能更高。</span>
        <button type="button" class="btn xs" data-return-queue>返回原筛选</button>
      </div>
      <div id="gen-rework-drafts"></div>

      ${preparation() ? '<div class="gd-layout">' : `<div class="cq-layout">
        <aside class="cq-rail" aria-label="作业分布与筛选">
          <div class="asset-stats gen-stats" id="gen-stats"></div>
          ${cutSwitches(inFlight)}
        </aside>`}
      <div class="card">
        ${preparation() ? queueTabs() : ''}
        <div class="gen-filters"${preparation() ? '' : ' data-fluid-picks'}>
          ${preparation() ? '' : '<button class="btn sm take-filter" aria-expanded="false" type="button">筛选</button>'}
          ${filtersHtml()}
        </div>
        <div class="gen-recovery" hidden><span></span><button class="btn xs" data-back-production>项目工作台 ↗</button></div>
        ${canSubmit ? `<div class="card-body" id="gen-batch-bar"${batchSelectMode ? '' : ' hidden'}>
          <b id="gen-batch-selected-count" role="status">已选 ${selectedJobIds.size} 项</b>
          <button type="button" class="btn xs" id="gen-batch-select-shown" aria-label="全选本页可重试作业">全选<span class="gen-wide">当前页可重试</span><span class="gen-touch">本页</span></button>
          <button type="button" class="btn xs" id="gen-batch-clear-sel" aria-label="清空选择">清空<span class="gen-wide">选择</span></button>
          <button type="button" class="btn xs primary" id="gen-batch-retry-btn" aria-describedby="gen-batch-selected-count gen-batch-rules"${selectedJobIds.size ? '' : ' disabled'}><svg class="action-icon gen-wide" width="16" height="16" aria-hidden="true"><use href="#ic-retry"/></svg><span class="gen-wide">${selectedJobIds.size ? `批量重试所选 (${selectedJobIds.size})` : '批量重试所选'}</span><span class="gen-touch">重试</span></button>
          <button type="button" class="btn xs gen-touch" id="gen-batch-exit" aria-label="退出批量并清空选择">退出</button>
          <span class="t-dim" id="gen-batch-rules" style="font-size:var(--ui-size-aux)"><span class="gen-wide">仅可勾选尚未重投过的本地失败作业（云端计费作业请逐条确认）。</span><span class="gen-touch">仅限未重投的本地失败作业，云端逐条确认。</span></span>
        </div>` : ''}
        <div id="gen-batch-receipt" role="alert" hidden></div>
        <div id="gen-error"></div>
        <div class="table-wrap">
          <table class="gen-table" data-records="queue">
            <thead><tr>
              <th class="gen-sel-col" style="width:36px"${batchSelectMode ? '' : ' hidden'}></th>
              <th>${preparation() ? '作业' : '作业 / 提示词摘要'}</th><th>项目</th><th>能力</th><th>执行</th>
              <th>状态</th><th class="r">成本</th><th class="r">耗时</th>
              <th>入队</th><th class="r">操作</th>
            </tr></thead>
            <tbody id="gen-rows"></tbody>
          </table>
        </div>
        <div id="gen-empty"></div>
        <!-- 翻页条：只在「还有更早的」或「已经翻过页」时出现，
             第一页且没有更多时整条不渲染——不给一个永远点不动的按钮占位置。 -->
        <div id="gen-more" class="gen-more"></div>
        <!-- 无主作业（所属项目已删除）的折叠入口：默认收着，一行按钮展开审计 -->
        <div id="gen-orphan-bar" class="gen-orphan-bar"></div>
      </div>
      ${preparation() ? '<aside class="card gd-inspector" aria-label="作业预览" data-job-inspector></aside>' : ''}

      </div>
      <div class="card mt-card gen-ledger">
        <div class="card-head"><h2>成本账</h2>
          <span id="gen-cost-scope"></span>
          <span class="sub" data-cost-basis>只按项目范围汇总，其他筛选和翻页不影响累计</span></div>
        <div id="gen-cost">${skeleton(2, 'card')}</div>
      </div>

      <div class="drawer ui-panel" id="gen-drawer" hidden tabindex="-1">
        <div class="drawer-panel" role="dialog" aria-modal="true" aria-labelledby="gen-drawer-title">
          <div class="drawer-head">
            <div><h2 id="gen-drawer-title">作业</h2><div id="gen-drawer-sub"></div></div>
            <button class="btn ghost" id="gen-drawer-close" aria-label="关闭">关闭</button>
          </div>
          ${taskNav}
          <div class="drawer-body" id="gen-drawer-body"></div>
        </div>
      </div>

      <div class="modal ui-panel" id="job-modal" hidden>
        <div class="modal-box wide">
          <div class="modal-head neutral"><span id="jm-heading">提交作业</span></div>
          <div class="modal-body">
            <div class="form-grid gen-form">
              <label for="jm-project" class="field-required">项目</label>
              <select id="jm-project" aria-required="true" class="ctl"></select>
              <label for="jm-scene">任务场景</label>
              <select id="jm-scene" class="ctl"></select>
              <div class="gen-scene-panel" id="jm-scene-panel" hidden></div>
              <label for="jm-capability">能力</label>
              <select id="jm-capability" class="ctl"></select>
              <label for="jm-mode">执行路线</label>
              <select id="jm-mode" class="ctl"></select>
              <label for="jm-route">引擎 / 模型</label>
              <div class="emp-pair emp-pair-grow">
                <select id="jm-engine" class="ctl emp-engine" aria-label="引擎"></select>
                <select id="jm-route" class="ctl"></select>
              </div>
              <!-- 预填留痕：路线与槽位刚被"按场景预填"改过时，这一行横跨两列
                   说清是谁改的、从哪条改成哪条、怎么撤销。没有这一行，
                   预填就是"控件自己动了"，人只会以为下拉坏了。 -->
              <div class="gen-scene-prefill" id="jm-scene-prefill" hidden></div>
              <label for="jm-template">参数模板</label>
              <div class="jm-template-field">
                <select id="jm-template" class="ctl" aria-describedby="jm-template-hint"><option value="">不使用模板</option></select>
                <span class="jm-template-hint" id="jm-template-hint" role="status"></span>
                <button type="button" class="btn xs" id="jm-template-retry" hidden>重新加载</button>
              </div>
              <span class="pf-label top">参数</span>
              <div>
                <div id="jm-params" class="gen-params"></div>
                <div id="jm-reference-preview" hidden></div>
                <p class="bar warn u-mt-8" id="jm-rework-context" style="white-space:pre-wrap;overflow-wrap:anywhere" hidden></p>
                <button type="button" class="btn xs" id="jm-append-issue" hidden>把这条意见追加到提示词</button>
                <p class="hint" id="jm-draft-status" role="status" hidden></p>
              </div>
              <div class="gen-input-review" id="jm-effective">
                <details><summary>本次生成输入</summary><p class="hint"></p><dl></dl></details>
              </div>
              <label class="field-required top" for="jm-prompt">提示词</label>
              <div class="stack">
                <div id="jm-affix-bar" class="gen-affix-bar" hidden></div>
                <textarea id="jm-prompt" aria-required="true" rows="4" maxlength="8000"
                          placeholder="描述这次要生成的画面和动作，参数请在对应字段填写"></textarea>
              </div>
              <div id="jm-forecast" role="status" class="hint" hidden></div>
              <span class="pf-label top" id="jm-cost-label" hidden>预计成本</span>
              <div id="jm-cost" class="gen-cost" hidden></div>
            </div>
            <p class="modal-meta" id="jm-link"></p>
            <p class="modal-meta" id="jm-hint"></p>
            <p class="modal-err" id="jm-error"></p>
          </div>
          <div class="modal-actions">
            <button class="btn" type="button" id="jm-back-shot" hidden></button>
            <button class="btn" id="jm-cancel">取消</button>
            <button class="btn primary" id="jm-submit">提交</button>
          </div>
        </div>
      </div>

      <div class="modal ui-panel" id="profile-modal" hidden>
        <div class="modal-box wide">
          <div class="modal-head neutral">参数模板</div>
          <div class="modal-body">
            <p class="modal-meta u-mt-0">模板只预填下次提交的参数，已提交的作业不受影响。</p>
            <div id="pf-list" class="pf-list"></div>
            <div class="pf-edit">
              <h3 id="pf-form-title">新建模板</h3>
              <div class="form-grid">
                <label for="pf-name" class="field-required">模板名</label>
                <input id="pf-name" aria-required="true" maxlength="60" placeholder="例如 竖屏 704×1280 · 4 步">
                <label for="pf-capability">能力</label>
                <select id="pf-capability" class="ctl"></select>
                <label for="pf-scope">范围</label>
                <select id="pf-scope" class="ctl"></select>
                <label for="pf-route">绑定槽位</label>
                <select id="pf-route" class="ctl"></select>
                <label class="top" for="pf-params">参数</label>
                <div>
                  <div id="pf-comfy-tools" class="pf-comfy-tools" hidden>
                    <select id="pf-comfy-ckpt" class="ctl sm" aria-label="ComfyUI Checkpoint 预设">
                      <option value="">自动匹配（加载中…）</option>
                    </select>
                    <button type="button" class="btn xs" id="pf-comfy-import">导入 ComfyUI API JSON…</button>
                    <input type="file" id="pf-comfy-file" accept=".json,application/json" hidden>
                  </div>
                  <textarea id="pf-params" rows="3" spellcheck="false">{}</textarea>
                </div>
                <span class="pf-label">默认</span>
                <label class="pf-check"><input type="checkbox" id="pf-default"> 同类能力默认用这一套</label>
              </div>
              <p class="modal-err" id="pf-error" role="alert"></p>
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" id="pf-reset" hidden>取消编辑</button>
            <button class="btn" id="pf-close">关闭</button>
            <button class="btn primary" id="pf-save">保存模板</button>
          </div>
        </div>
      </div>

      <div class="modal ui-dialog ui-form" id="reconcile-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral" id="rc-title">核对云端作业</div>
          <div class="modal-body">
            <p class="modal-meta u-mt-0" id="rc-meta"></p>
            <div class="form-grid">
              <label for="rc-decision">核对结果</label>
              <select id="rc-decision" class="ctl">
                <option value="pending">继续待核对（只留备注）</option>
                <option value="succeeded">确认可用</option>
                <option value="failed">确认不可用</option>
              </select>
              <label for="rc-amount">实际金额</label>
              <input id="rc-amount" class="ctl" type="number" min="0" step="0.000001"
                     placeholder="确认结果时必填；不确定就选继续待核对">
              <label for="rc-note">备注</label>
              <input id="rc-note" class="ctl" maxlength="500"
                     placeholder="供应商后台核对到的用量、请求 ID、为什么是这个金额">
            </div>
            <p class="modal-meta">核对只改账单与状态，<b>不重新提交</b>、不改提示词与参数快照。
              确认「可用／不可用」必须填实际金额——不给金额就等于替人断定这次没花钱。
              重投是另一个决定，请用重试。</p>
            <p class="modal-err" id="rc-error"></p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="rc-cancel">取消</button>
            <button class="btn primary" id="rc-submit">保存核对</button>
          </div>
        </div>
      </div>
    </section>`;
  },

  mount(root, signal) {
    const userId = store.user?.id;
    const rows = root.querySelector('#gen-rows');
    const moreHost = root.querySelector('#gen-more');
    const empty = root.querySelector('#gen-empty');
    const orphanBar = root.querySelector('#gen-orphan-bar');
    const stats = root.querySelector('#gen-stats');
    const syncScope = bindCutSwitches(root);
    let syncFilter = () => {};
    const fold = root.querySelector('.take-filter');
    if (fold) {
      const box=fold.parentElement;
      syncFilter = () => {
        syncScope();
        const n=[...box.querySelectorAll('select')].filter(s=>s.value).length +
          Number(box.querySelector('#gen-show-superseded').checked);
        fold.textContent = (fold.getAttribute('aria-expanded')==='true'?'收起':'筛选')+(n?' · '+n:'');
      };
      fold.addEventListener('click',()=>{
        fold.setAttribute('aria-expanded',String(fold.getAttribute('aria-expanded')!=='true'));
        syncFilter();
      });
      box.addEventListener('change',syncFilter);
      syncFilter();
    }
    const alerts = root.querySelector('#gen-alerts');
    const cost = root.querySelector('#gen-cost');
    const costScope = root.querySelector('#gen-cost-scope');
    const returnBar = root.querySelector('#gen-alert-return');
    const returnButton = returnBar.querySelector('button');
    root.querySelector('[data-task-monitor]').addEventListener('click', () => gotoEntry({ module:'monitor' }));
    let alertSource = null;

    function focusAlert(key) {
      const item = [...alerts.querySelectorAll('[data-alert-key]')].find(el => el.dataset.alertKey === key);
      (item?.querySelector('button') || root.querySelector('#gen-refresh'))?.focus({ preventScroll: true });
    }

    function showCostScope() {
      const orphan = state.projectId === ORPHAN;
      const specific = state.projectId && !orphan && state.projectId !== ACTIVE_PROJECTS;
      const label = orphan ? '无主作业 · 仅查原单'
        : costScopeLabel() + (specific ? ' · ' + projectName(Number(state.projectId)) : '');
      if (costScope.textContent !== label) costScope.textContent = label;
      root.querySelector('[data-cost-basis]').hidden = orphan;
    }
    showCostScope();
    const errorHost = root.querySelector('#gen-error');
    const drawer = root.querySelector('#gen-drawer');
    const drawerBody = root.querySelector('#gen-drawer-body');
    const library = localPosition('library');
    const origin = library.origin;
    delete library.origin;
    function assetLink(job) {
      if (!store.can('asset:read') || job.project_id !== store.currentId) return '';
      if (origin?.studio && origin.id === job.id) return '<button type="button" class="btn" data-back-studio>返回资产创作</button>';
      if (origin?.id === job.id) return '<button type="button" class="btn" data-back-library>返回资产库</button>';
      const asset = job.target_asset_id;
      return Number.isSafeInteger(asset) && asset > 0 ? `<button type="button" class="btn" data-target-asset="${asset}">查看目标资产 #${asset}</button>` : '';
    }
    const jobModal = root.querySelector('#job-modal');
    const profileModal = root.querySelector('#profile-modal');
    const reconcileModal = root.querySelector('#reconcile-modal');
    let openJobId = null;
    let drawerJob = null;
    const recoveryBox = root.querySelector('.gen-recovery');
    const back = recoveryBox.querySelector('[data-back-production]');
    back.addEventListener('click', () => gotoEntry({ module: 'production' }));
    const target = root.querySelector('.gen-target');
    const targetLabel = root.querySelector('#gen-target-label');
    const newFiltered = root.querySelector('#gen-new-filtered');
    const failureScope = root.querySelector('#gen-failure-scope');
    function filteredProject() {
      return store.projects.find(p => p.id === Number(state.projectId) && p.id !== store.currentId);
    }
    function showQueueTarget() {
      // 手机收起筛选时仍需看得出队列和普通新建的两个项目。
      const show = state.projectId && state.projectId !== String(store.currentId);
      target.hidden = !show;
      if (!show) {
        root.querySelector('#gen-new')?.removeAttribute('aria-describedby');
        return;
      }
      root.querySelector('#gen-new')?.setAttribute('aria-describedby', targetLabel.id);
      const active = state.projectId === ACTIVE_PROJECTS;
      const filtered = filteredProject();
      const cumulative = state.status === 'failed' && (showSupersededJobs || state.q);
      const current = state.status === 'recovery-failed';
      const scope = active ? '在产项目' : state.projectId === ORPHAN ? '无主作业'
        : projectName(Number(state.projectId)) + (filtered?.status === 'archived' ? '（已归档）' : '');
      const detail = active && cumulative ? ' · 累计失败（含已重投旧记录）' : active && current ? ' · 当前失败' : '';
      const source = `队列 · ${scope}${detail}`;
      const destination = !newFiltered ? '' : store.currentId ? `默认新建 · ${projectName(store.currentId)}` : '新建时请选择项目';
      const [view, create] = targetLabel.children;
      if (view.textContent !== source) view.textContent = source;
      if (create.textContent !== destination) create.textContent = destination;
      if (newFiltered) newFiltered.hidden = !filtered || filtered.status === 'archived';
      failureScope.hidden = !active || !(cumulative || current);
      const action = current ? '查看累计失败' : '只看当前失败';
      if (failureScope.textContent !== action) failureScope.textContent = action;
    }
    failureScope.addEventListener('click', () => {
      const status = root.querySelector('#gen-status');
      showSupersededJobs = state.status === 'recovery-failed';
      root.querySelector('#gen-show-superseded').checked = showSupersededJobs;
      status.value = showSupersededJobs ? 'failed' : 'recovery-failed';
      status.dispatchEvent(new Event('change', { bubbles:true }));
    });
    function showRecoveryScope() {
      const hint = recoveryHelp(state.status);
      recoveryBox.hidden = !hint;
      recoveryBox.querySelector('span').textContent = hint;
      back.hidden = state.projectId !== String(store.currentId);
      root.querySelector('#gen-show-superseded').closest('label').hidden = !!hint;
    }
    showRecoveryScope();
    bindArtifactRetry(drawerBody, () => openJobId);
    let drawerRequest = null;
    const sections = bindTaskSections(drawer, () => {
      if (openJobId && !drawerRequest) void loadDrawer(openJobId, true);
    }, paintDrawerPart);
    let searchTimer;
    let filterRevision = 0;
    let refreshController;
    let costError = '';
    let pagingError = '';
    state.paging = false;
    let refreshing = false;
    let pendingRefresh = false;   // "在飞期间又有人要过一次数据"，一轮结束补发
    // 分镜带过来的关联；只对这一次提交生效，关掉弹窗就清
    let linked = null;
    let forecastRequest, forecastGroups;
    const forecastNote = root.querySelector('#jm-forecast');
    const videoBudget = bindVideoBudget(root, forecastNote);
    function showForecast() {
      const video = !jobModal.hidden && root.querySelector('#jm-capability').value === 'video';
      const option = video && selectedOption();
      const pid = Number(root.querySelector('#jm-project').value);
      if (pid && option?.provider === 'comfyui' && option.model === 'comfyui-video' && !isCloud()) {
        videoBudget.update(pid, readParams(), linked?.segment);
        return;
      }
      videoBudget.reset();
      forecastNote.hidden = !option || !forecastGroups;
      if (forecastNote.hidden) return;
      const instance = option.provider === 'comfyui' ? Number(root.querySelector('#jm-comfy-instance')?.value) : null;
      forecastNote.innerHTML = jobHint(forecastGroups, { mode: isCloud() ? 'cloud' : 'local',
        provider: option.provider, model: option.model, instance_id: instance }, readParams(), linked?.segment);
    }
    function clearForecast() {
      videoBudget.reset();
      forecastRequest?.abort();
      forecastGroups = null;
      forecastNote.hidden = true;
    }
    signal.addEventListener('abort', clearForecast, { once: true });
    async function refreshForecast(pid) {
      clearForecast();
      showForecast();
      if (!pid || !linked || signal.aborted) return;
      forecastRequest = new AbortController();
      const own = forecastRequest.signal;
      try {
        const data = await loadForecast(pid, own);
        if (own.aborted) return;
        forecastGroups = data.groups;
        showForecast();
      } catch { /* 可选参照读取失败仍可填写本次报价 */ }
    }

    /** 这一轮挂载还挂在页面上吗？
     *
     * `root` 是 `#view-root`，换页时它**仍然在 document.body 里**，只是里面的内容
     * 被整体换掉了——所以原来那句 `document.body.contains(root)` 永远为真，
     * 轮询根本停不下来。人从生成中心切到别的页之后，每 3 秒就会往一个已经不存在的
     * `#gen-worker` 上写 innerHTML，控制台每轮一条未捕获 TypeError。
     * 判活要看自己抓到的那个节点，`isConnected` 才说真话。
     */
    const alive = () => !signal.aborted && stats.isConnected && store.user?.id === userId;
    const syncStream = bindQueueLive(root.querySelector('#gen-sse-badge'), signal,
      () => alive() && jobModal.hidden && profileModal.hidden && reconcileModal.hidden, refresh);
    const desk = bindGenerationDesk(root, signal, { openDrawer, openJobModal, projectName });

    const lastHtmlMap = new WeakMap();
    let previousRows = [];
    function setHtmlIfChanged(el, html) {
      if (!el) return false;
      if (lastHtmlMap.get(el) === html) return false;
      lastHtmlMap.set(el, html);
      el.innerHTML = html;
      return true;
    }

    function paintWorker() {
      const el = root.querySelector('#gen-worker');
      if (!el) return;
      const worker = store.confirmedWorker;
      let status = store.workerError ? 'unknown' : 'loading';
      if (worker) {
        status = worker.online ? 'online' : 'offline';
        if (worker.online && worker.concurrency?.effective?.global === 0) status = 'paused';
      }
      if (el.dataset.state === status) return;
      el.dataset.state = status;
      el.textContent = {
        loading: '正在读取执行器状态', unknown: '执行器状态读取失败',
        online: '执行器在线', paused: '执行器在线 · 暂停领取', offline: '执行器离线 · 新作业将排队',
      }[status];
    }

    function paintError() {
      syncStream(state.projectId, !!state.error);
      if (!state.error) { setHtmlIfChanged(errorHost, ''); return; }
      setHtmlIfChanged(errorHost, `<div class="gen-inline-err" role="status">暂时读不到作业队列：${escapeHtml(state.error)}
        <button class="btn xs" data-retry-load>重试</button></div>`);
    }

    function paintSignals(event) {
      if (!alive()) return;
      paintWorker();
      const active = document.activeElement?.closest?.('#gen-alerts [data-alert-key]');
      setHtmlIfChanged(alerts, alertsHtml());
      if (active && !active.isConnected) focusAlert(active.dataset.alertKey);
      // 首次读取或刚切换筛选时，Worker 可能先返回，需等队列给出当前匹配总数。
      if (event && !stats.childElementCount) return;
      const focusedFilter = stats.contains(document.activeElement) && document.activeElement.dataset.queueFilter;
      if (setHtmlIfChanged(stats, statsHtml()) && focusedFilter) {
        stats.querySelector(`[data-queue-filter="${focusedFilter}"]`)?.focus({ preventScroll:true });
      }
    }
    watchWorker(signal, paintSignals);

    // 参数目录可能先于队列返回。首轮或切换筛选时，不能把空缓存当成匹配 0 条。
    let queueReady = false;
    function paint() {
      syncFilter();
      if (!alive() || !queueReady) return;
      paintSignals();
      stats.style.removeProperty('min-height');
      stats.removeAttribute('aria-busy');
      paintError();
      // 按「有没有所属项目」拆两批：
      //   有项目的 —— 日常要看的那批，默认全显示；
      //   无主的   —— 所属项目已删除（迁移 0039 刻意保留的记账记录），
      //               默认收在列表下方一行入口里，点开才列。
      // 只有管理员在不筛项目时才拿得到无主作业（后端 access.ensure 对
      // project_id IS NULL 只放行管理员），所以这里不用再判权限。
      const live = state.jobs.filter((j) => j.project_id != null);
      const orphans = state.jobs.filter((j) => j.project_id == null);
      // 选了「无主（项目已删除）」就只看这一批：这时的列表本来就是审计视图，
      // 不再折叠，也不用再给一行「点开看」。
      const auditOnly = state.projectId === ORPHAN;
      if (auditOnly) showOrphanJobs = true;
      const shown = auditOnly || showOrphanJobs ? state.jobs : live;
      if (orphanBar) {
        const parts = [];
        if (!state.error && orphans.length && !auditOnly) {
          parts.push(`<button class="btn xs" id="gen-orphan-toggle">
            ${showOrphanJobs ? '收起无主作业'
              : `另有 ${orphans.length} 条无主作业 · 所属项目已删除（点开看）`}</button>
          <span class="t-desc">作业与成本账不会随项目删除而消失（迁移 0039 改 SET NULL 就是为了保住这笔账）。
            它们不进任何项目的成本汇总，也不占日常列表——项目已经不在了，硬算进谁的账都是假账。</span>`);
        }
        setHtmlIfChanged(orphanBar, parts.join(' '));
      }
      syncBatchBar(root);
      if (state.error) {
        setHtmlIfChanged(rows, '');
        setHtmlIfChanged(empty, '');
      } else if (!shown.length) {
        setHtmlIfChanged(rows, '');
        // 只有孤儿作业、又收着的时候，别说「队列是空的」——那是在骗人
        setHtmlIfChanged(empty, (orphans.length && !showOrphanJobs)
          ? emptyBox('本页只有无主作业',
              `<p>${orphans.length} 条所属项目已删除的作业收在下面，点开看。</p>`)
          : auditOnly ? emptyBox('没有匹配的无主作业',
              '<p>可调整状态和搜索条件。</p><button class="btn sm" data-clear-filters>清除筛选</button>') : emptyHtml());
      } else {
        setHtmlIfChanged(empty, '');
        // 走 animateRows：仅当列表 HTML 真实发生变化时才重画与播淡入动画，
        // 避免每 3 秒轮询在内容未变化时无谓闪烁跳动。
        const signals = new Map((store.confirmedWorker?.running_jobs || []).map(j => [j.id, j]));
        const rendered = shown.map(job => rowHtml(job, signals.get(job.id)));
        const nextRowsHtml = rendered.join('');
        if (lastHtmlMap.get(rows) !== nextRowsHtml) {
          lastHtmlMap.set(rows, nextRowsHtml);
          const focused = rows.contains(document.activeElement) ? document.activeElement : null;
          const key = focused && ['open','reason','cancel','retry','reconcile','openLog','selectJob','inspectJob'].find(k => focused.dataset[k]);
          // 只有阶段或耗时改变时，避免重建其余作业和批选控件。
          const existing = [...rows.rows];
          const sameOrder = existing.length === shown.length && existing.every((tr,i) =>
            !tr.classList.contains('row-leave') && Number(tr.dataset.job) === shown[i].id);
          if (sameOrder) {
            rendered.forEach((html,i) => {
              if (html !== previousRows[i]) existing[i].outerHTML = html;
            });
          } else {
            animateRows(rows, () => { rows.innerHTML = nextRowsHtml; }, 'data-job');
          }
          previousRows = rendered;
          rows.querySelectorAll('.row-leave').forEach(tr => { tr.inert = true; });
          if (key) {
            const current = rows.querySelector(`tr:not(.row-leave)[data-job="${Number(focused.dataset[key])}"]`);
            const peer = current && [...current.querySelectorAll('button,input')].find(b => b.dataset[key] === focused.dataset[key]);
            (peer || current?.querySelector('[data-open]') || root.querySelector('#gen-refresh')).focus({ preventScroll:true });
          }
        }
      }
      syncAttempts();
      desk?.sync(state.error ? [] : shown, state);
      // 翻页条就地更新文字与页码按钮，避免销毁重建 <select id="gen-page-size"> 引起闪烁抽搐。
      if (moreHost) {
        if (state.error) {
          setHtmlIfChanged(moreHost, '');
        } else if (pagingError) {
          setHtmlIfChanged(moreHost, `<div class="gen-inline-err"><span>更早的作业读取失败 · ${escapeHtml(pagingError)}</span>
              <button class="btn xs" data-more>重试</button></div>`);
        } else {
          const d = pagerData();
          const pagerEl = moreHost.querySelector('.gen-pager');
          if (!d) {
            setHtmlIfChanged(moreHost, '');
          } else if (!pagerEl) {
            lastHtmlMap.set(moreHost, '__pager__');
            moreHost.innerHTML = pagerHtml();
          } else {
            const infoEl = pagerEl.querySelector('.gen-pager-info');
            if (infoEl && infoEl.textContent !== d.infoText) infoEl.textContent = d.infoText;
            const spinEl = pagerEl.querySelector('.gen-more-spin');
            if (spinEl) spinEl.hidden = !state.paging;
            const sizeEl = pagerEl.querySelector('#gen-page-size');
            if (sizeEl && Number(sizeEl.value) !== state.pageSize) sizeEl.value = String(state.pageSize);
            const navEl = pagerEl.querySelector('.gen-pager-nav');
            if (navEl) setHtmlIfChanged(navEl, d.navHtml);
            const inputEl = pagerEl.querySelector('#gen-page-input');
            if (inputEl) {
              if (Number(inputEl.max) !== d.totalPages) inputEl.max = String(d.totalPages);
              if (document.activeElement !== inputEl && Number(inputEl.value) !== d.current) {
                inputEl.value = String(d.current);
              }
            }
          }
        }
      }
      setHtmlIfChanged(cost, costError
        ? `<div class="gen-inline-err"><span>成本账读取失败 · ${escapeHtml(costError)}</span>
            <button class="btn xs" data-retry-cost>重试</button></div>` : costHtml());
    }

    /** 筛选变了就回到第一页：留着上一次翻出来的行，会让人以为新筛选有那些数据。
     *  轮询**不能**走这一条（它每 3 秒跑一次，走一次就把翻页打回原点）。
     */
    function resetPaging() {
      // 窄屏统计栏在筛选按钮上方。清除旧数据时保留原高度，避免触点在响应前后错位。
      if (fold && stats.childElementCount && matchMedia('(max-width: 1209px)').matches) {
        stats.style.minHeight = `${stats.getBoundingClientRect().height}px`;
        stats.setAttribute('aria-busy', 'true');
      }
      resetJobBatch(false);
      filterRevision++;
      refreshController?.abort();
      pagingError = '';
      state.page = 1;
      state.anchorId = null;
      state.paging = false;
      queueReady = false;
      state.total = 0;
      state.jobs = [];
      state.costs = null;
      state.error = null;
      costError = '';
      setHtmlIfChanged(orphanBar, '');
      setHtmlIfChanged(errorHost, '');
      clearTimeout(searchTimer);
      syncBatchBar(root);
      // 不能在新条件下短暂显示上一范围的数据，尤其是切换无主作业时。
      setHtmlIfChanged(rows, '');
      setHtmlIfChanged(empty, '');
      setHtmlIfChanged(moreHost, '');
      setHtmlIfChanged(stats, '');
      setHtmlIfChanged(cost, '');
      costScope.textContent = '';
    }

    async function refresh({ poll = false } = {}) {
      if (!alive()) return;
      showQueueTarget();
      syncStream(state.projectId, !!state.error);
      // 例行轮询与现有读取重叠时等下一拍；手动操作、筛选和新推送仍要补读。
      if (refreshing) {
        if (!poll) pendingRefresh = true;
        return;
      }
      refreshing = true;
      const revision = filterRevision;
      const controller = new AbortController();
      refreshController = controller;
      const options = { signal: controller.signal };
      showRecoveryScope();
      showCostScope();
      const query = queueQuery(state, showSupersededJobs);
      try {
        const [jobsResult, costsResult] = await Promise.allSettled([
          api.jobs(query, options),
          query.orphan_only ? null : api.jobCosts(query.project_id || undefined, { ...options, activeOnly: query.active_only }),
          store.loadWorker(options),
        ]);
        if (!alive() || revision !== filterRevision) return;
        state.costs = costsResult.status === 'fulfilled' ? costsResult.value : null;
        costError = costsResult.status === 'rejected' ? (costsResult.reason?.message || '连接失败') : '';
        if (jobsResult.status === 'rejected') throw jobsResult.reason;
        const page = jobsResult.value;
        if (query.orphan_only && page.items.some(j => j.project_id != null)) {
          throw new Error('当前服务尚未支持无主作业筛选，请更新服务后再试。');
        }
        const total = Number(page.total || 0);
        const totalPages = Math.max(1, Math.ceil(total / state.pageSize));
        if (state.page > totalPages) {
          state.page = totalPages;
          pendingRefresh = true;
          return;
        }
        if (state.page === 1) {
          state.anchorId = page.items.length ? (Number(page.items[0].id) + 1) : null;
        }
        state.jobs = page.items;
        for (const job of page.items) {
          if (!canBatchRetry(job)) selectedJobIds.delete(job.id);
        }
        state.total = total || state.jobs.length;
        state.paging = false;
        pagingError = '';
        state.error = null;
        queueReady = true;
        paint();
        if (openJobId && !drawer.hidden && jobModal.hidden && profileModal.hidden
            && reconcileModal.hidden) {
          // 抽屉开着时跟着队列一起刷新：作业从排队→失败/成功，正文里的
          // 错误、日志、产物必须自己长出来，不能等人关掉再开一次。
          loadDrawer(openJobId, true);
        }
      } catch (err) {
        // 读失败画在页内，不弹 alert：轮询每 3 秒一次，弹窗会把人挡在页面外，
        // 而且 alert 会阻塞主线程，连"重试"按钮都点不到。
        if (!alive() || revision !== filterRevision) return;
        state.error = err?.message || '队列读取失败';
        queueReady = true;
        paint();
        if (openJobId && !drawer.hidden && jobModal.hidden && profileModal.hidden && reconcileModal.hidden) {
          void loadDrawer(openJobId, true);
        }
      } finally {
        if (refreshController === controller) refreshController = undefined;
        refreshing = false;
        if (pendingRefresh) {
          pendingRefresh = false;
          if (alive()) refresh();     // 切走了就别再补这一轮
        }
      }
    }

    /* ---------- 抽屉 ---------- */
    function trainingJob(job){
      return store.can('system:config') && !!job?.project_id && job.project_id===store.currentId &&
        ['sd-scripts','lora-compare'].includes(job.provider_code);
    }
    function modelActions(job) {
      if(trainingJob(job)) return [[4,job.provider_code==='sd-scripts'?'查看训练轮次':'定位对照版本']];
      if (!store.can('system:config') || !job.project_id || job.project_id!==store.currentId
        || !['local','cloud'].includes(job.execution_mode) || ['ffmpeg','mock'].includes(job.provider_code)
        || !job.model_code || !job.provider_code) return [];
      return [[0,'查看模型'],[3,'验证记录'],...(job.engine_instance_id ? [[1,'查看实例']] : [])];
    }
    drawerBody.addEventListener('click', e=>{
      const btn=e.target.closest('[data-mh-job]');
      if (!btn || !alive() || !drawerJob || drawerJob.id!==openJobId || Number(btn.dataset.mhJob)!==openJobId) return;
      const sub=Number(btn.dataset.subpage);
      if (!modelActions(drawerJob).some(([id])=>id===sub)) return;
      if(sub===4)return gotoEntry({module:'models',sub:4,param:'j'+drawerJob.id});
      const {capability,execution_mode:backend,provider_code:provider,model_code,engine_instance_id}=drawerJob;
      openModelTarget({sub,capability,backend,provider,model_code,instance_id:engine_instance_id},
        {module:'generate',job_id:openJobId});
    },{signal});

    function drawerLoading(id) {
      if (!alive()) return;
      root.querySelector('#gen-drawer-title').textContent = `作业 #${id}`;
      sections.reset();
      root.querySelector('#gen-drawer [data-return-audio]')?.remove();
      mountAudioReturn(root, 'generate', id);
      mountAgentReturn(root, 'generate', id);
      mountPipelineJob(root, id);
      root.querySelector('#gen-drawer-sub').innerHTML = '';
      drawerBody.innerHTML = skeleton(3, 'text');
    }

    function canOpenIssue(job) {
      return job.rework_issue_id && userId === store.user?.id && job.project_id === store.currentId
        && canTrackIssues(job.episode_id);
    }

    function providerHtml(job, res) {
      const p = res.provider || null;
      if (!p && !job.provider_request_id) return '';
      const usage = p?.usage || {};
      const parts = [];
      if (usage.prompt_tokens != null || usage.completion_tokens != null) {
        parts.push(`输入 ${usage.prompt_tokens ?? '—'} / 输出 ${usage.completion_tokens ?? '—'} / 合计 ${usage.total_tokens ?? '—'} token`);
      }
      if (usage.cached_tokens != null) parts.push(`缓存命中 ${usage.cached_tokens} token`);
      if (usage.duration != null) {
        parts.push(`${usage.duration} 秒${usage.resolution ? ` · ${usage.resolution}` : ''}`);
      }
      const err = p?.error
        ? `<span class="chip red">${escapeHtml(p.error.code || 'error')}</span> ${escapeHtml(p.error.message || '')}`
        : '';
      return `<h3 class="drawer-h">供应商回执</h3>
        <div class="kv-grid">
          ${kv('请求 / 任务 ID', escapeHtml(job.provider_request_id || p?.request_id || '—'))}
          ${kv('HTTP 状态', p?.http_status ?? '—')}
          ${kv('任务状态', escapeHtml(p?.task_status || '—'))}
          ${kv('实际用量', parts.length ? escapeHtml(parts.join('；')) : '—')}
          ${kv('供应商延迟', p?.latency_ms == null ? '—' : duration(p.latency_ms))}
        </div>
        ${err ? `<p class="modal-meta">${err}</p>` : ''}`;
    }


    // 异常诊断那一块抽到 `./diagnosis.js` 与产线节点共用：
    // 七字段目录的意义就是「界面各处说同一句话」，画两遍迟早对不上。

    function metricsHtml(res) {
      const m = res.adapter_metrics || {};
      const rows = [];
      const labels = {
        prompt_encode_s: '提示词编码', mlx_dit_load_s: '模型加载',
        mlx_denoise_s: '去噪', vae_decode_export_s: '解码出片',
        total_s: '模型总耗时', denoise_peak_gb: '去噪峰值显存',
        load_peak_gb: '加载峰值显存',
      };
      Object.entries(labels).forEach(([key, label]) => {
        const value = m[key];
        if (value == null) return;
        rows.push(kv(label, key.endsWith('_gb') ? `${value} GB` : `${Number(value).toFixed(2)} s`));
      });
      if (!rows.length) return '';
      return `<h3 class="drawer-h">模型内部耗时</h3><div class="kv-grid">${rows.join('')}</div>`;
    }

    function commandHtml(res) {
      const argv = Array.isArray(res.command) ? res.command : null;
      if (!argv) return '';
      const text = argv.map((part) => /\s/.test(part) ? JSON.stringify(part) : part).join(' ');
      return `<details class="cmd-details">
        <summary>实际命令（argv 数组，未经过 shell）</summary>
        <pre class="code-block">${escapeHtml(text)}</pre>
      </details>`;
    }

    // 日志与产物使用各自的固定容器。重画一个分区时只恢复其中仍存在的展开项。
    function paintDrawerPart(drawerBody, drawerHtml) {
      const key = d => d.querySelector('summary')?.textContent;
      const opened = [...drawerBody.querySelectorAll('details')].filter(d => d.open).map(key);
      const focused = drawerBody.contains(document.activeElement) && document.activeElement.closest('summary');
      const title = focused?.textContent;
      drawerBody.innerHTML = drawerHtml();
      for (const d of drawerBody.querySelectorAll('details')) {
        if (opened.includes(key(d))) d.open = true;
        if (title && key(d) === title) d.querySelector('summary').focus({ preventScroll:true });
      }
    }

    function drawerParts(job, arts, diag) {
      const res = job.resources || {};
      const canMarkAttention = job.execution_mode === 'cloud'
        && ['succeeded', 'failed'].includes(job.status);
      // 四个动作按"这条接口到底要哪个权限点"显隐。打开抽屉只要 job:read，
      // 而取消要 job:cancel、重试／核对／标记要 job:submit（各自的服务端声明就是
      // 这一行的依据）。不看权限点渲染，等于给只读的人摆四个点了必吃 403 的钮，
      // 也等于让人误以为"我能取消别人的作业"。
      const canCancel = store.can('job:cancel');
      const canAct = store.can('job:submit');
      // 与列表同一口径：服务端说能不能，前端只说「你有没有这个权限」。
      const cancelable = typeof job.cancelable === 'boolean'
        ? job.cancelable : JOB_ACTIVE.includes(job.status);
      const retryable = canRetry(job);
      const retryTitle = job.retry_hint ? ` title="${escapeHtml(job.retry_hint)}"` : '';
      const actions = [
        assetLink(job),
        ...modelActions(job).map(([sub,label])=>`<button class="btn" type="button" data-mh-job="${job.id}" data-subpage="${sub}">${label}</button>`),
        job.status === 'succeeded' && ['image','video'].includes(job.capability) && job.project_id === store.currentId && store.can('review:read')
          ? `<button class="btn" type="button" data-gen-review>${localPosition('reviewSource').context?.jobId === job.id ? '返回审核' : '审核产物'}</button>` : '',
        job.segment_source && canAct && job.project_id && job.episode_id
          ? `<button type="button" class="btn" data-segment-return>返回局部返工 · 第 ${job.segment_source.start_frame + 1}–${job.segment_source.end_frame} 帧</button>` : '',
        canOpenIssue(job)
          ? `<button type="button" class="btn" data-rework-issue="${job.rework_issue_id}">查看原问题 #${job.rework_issue_id}</button>` : '',
        cancelable && canCancel
          ? `<button class="btn" id="gen-drawer-cancel-${job.id}" data-cancel="${job.id}">取消作业</button>` : '',
        job.status === 'needs_attention' && job.execution_mode === 'cloud' && canAct
          ? `<button class="btn primary" id="gen-drawer-reconcile-${job.id}" data-reconcile="${job.id}">核对账单</button>` : '',
        retryable && canAct
          ? `<button class="btn" id="gen-drawer-retry-${job.id}" data-retry="${job.id}"${retryTitle}>查看重试预览</button>` : '',
        canMarkAttention && canAct
          ? `<button class="btn" id="gen-drawer-attention-${job.id}" data-attention="${job.id}">标记待核对</button>` : '',
      ].filter(Boolean).join('');
      // 动作区空着有两种原因，不能拿同一句话糊过去：一种是"这条已经跑完了"，
      // 另一种是"你能看，但这个档位不让你动"。后者不写出来，人只会对着空白反复点。
      const blocked = !actions && (
        (cancelable && !canCancel)
        || ((retryable || job.status === 'needs_attention') && !canAct));
      const actionsHint = blocked
        ? '当前账号只能查看此作业，无法执行对应操作。'
        : JOB_ACTIVE.includes(job.status) ? '等待执行器确认状态。' : '作业已结束。';


      const guidance = diag?.failed
        ? '<p class="bar warn">处理建议暂时无法读取。<button class="btn xs" data-reload-diagnosis>重读建议</button></p>'
        : diagnosisHtml(diag);
      const live = JOB_ACTIVE.includes(job.status);
      return {
        summary: () => `${jobErrorHtml(job)}
        ${taskBanner(job,store.confirmedWorker,diag)}
        <div class="drawer-actions">${actions || `<span class="hint">${actionsHint}</span>`}
          ${job.provider_code === 'comfyui'
            ? `<button type="button" class="btn" data-open-comfy-graph="${job.id}"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-network"/></svg>工作流节点图</button>` : ''}
          ${job.rework_of_job_id && job.capability === 'video' && job.shot_id
            && job.project_id === store.currentId && job.status === 'succeeded'
            ? `<button type="button" class="btn" data-compare-rework="${job.id}"
                data-shot="${job.shot_id}" data-episode="${job.episode_id ?? ''}">对比返工前后</button>` : ''}
        </div>
        ${recoveryTrail(job)}
        ${live ? '' : guidance}`,
        facts: `${live ? guidance : ''}<h3 class="drawer-h">作业信息</h3><div class="kv-grid">
          ${kv('状态', statusChip(job.status, job.status_label, true))}
          ${kv('项目', escapeHtml(projectName(job.project_id)))}
          ${kv('关联', jobLocation(job) || '—')}
          ${kv('能力', escapeHtml(job.capability_label))}
          ${kv('作业类型', escapeHtml(job.kind || '—'))}
          ${kv('执行', `${escapeHtml(job.execution_mode_label)} · ${escapeHtml(job.provider_code)} / ${escapeHtml(job.model_code)}${job.engine_instance_id ? ` · 实例 #${job.engine_instance_id}` : ''}`)}
          ${kv('入队', timeText(job.queued_at))}
          ${kv('开始', timeText(job.started_at))}
          ${kv('结束', timeText(job.finished_at))}
          ${kv('耗时 / 返回码', `${duration(job.elapsed_ms)} · ${job.return_code ?? '—'}`)}
          ${kv('第几次尝试', `第 ${job.attempt || 1} 次`)}
          ${kv('重试自', job.retry_of_job_id ? `#${job.retry_of_job_id}` : '—')}
          ${kv('adapter 版本', escapeHtml(job.adapter_version || '—'))}
        </div>`,
        cost: `<h3 class="drawer-h">成本</h3>
        <div class="kv-grid">${jobCostsHtml(job)}</div>
        ${providerHtml(job, res)}`,
        params: `<h3 class="drawer-h">提示词</h3>
        <pre class="code-block">${escapeHtml(job.prompt_snapshot || '（无）')}</pre>
        <h3 class="drawer-h">参数快照</h3>
        <pre class="code-block">${escapeHtml(JSON.stringify(job.params || {}, null, 2))}</pre>
        ${metricsHtml(res)}
        ${commandHtml(res)}`,
        outputs: artifactSection(job.id, arts),
      };
    }

    async function loadDrawer(id, keepScroll = false) {
      // 轮询让位于在途请求。显式打开始终接管，包含关闭后重开同一个作业。
      if (keepScroll && drawerRequest) return;
      drawerRequest?.abort();
      const request = new AbortController();
      drawerRequest = request;
      const opts = { signal:request.signal };
      try {
        const [job, logs, arts, diag] = await Promise.all([
          api.job(id, opts), api.jobLogs(id, opts).catch(() => null),
          readJobArtifacts(id, opts),
          api.jobDiagnosis(id, opts).catch(() => ({ failed:true })),
        ]);
        if (drawerRequest !== request || openJobId !== id) return;
        if (!alive()) return;
        drawerJob = job;
        root.querySelector('#gen-drawer-title').textContent = `作业 #${job.id}`;
        mountPipelineJob(root, id, job, signal);
        root.querySelector('#gen-drawer-sub').innerHTML =
          `${statusChip(job.status, job.status_label, true)}
           <span class="t-dim">${escapeHtml(job.capability_label)} · ${escapeHtml(job.provider_code)}/${escapeHtml(job.model_code)}</span>`;
        sections.paint(job, drawerParts(job, arts, diag), logs);
        syncAttempts();
        drawerBody.querySelector('[data-gen-review]')?.addEventListener('click', () => {
          if (!alive() || openJobId !== job.id || job.project_id !== store.currentId || !store.can('review:read')) return;
          const source = localPosition('reviewSource');
          const resume = source.context?.jobId === job.id ? source.context : null;
          gotoEntry({module:'review',sub:1,job_id:job.id,project_id:job.project_id,reviewReturn:resume,
            onEnter:()=>{ delete source.context; }});
        });
        drawerBody.querySelector('[data-segment-return]')?.addEventListener('click', () => {
          if (openJobId !== job.id) return;
          const src = job.segment_source;
          gotoEntry({ module: 'shot', project_id: job.project_id, switchProject: true,
            episode_id: job.episode_id, shot_id: src.shot_id, job_id: src.job_id, focus: 'review',
            segmentReturn: { ...src, candidate: job.status === 'succeeded' ? job.id : null } });
        });
        drawerBody.querySelector('[data-rework-issue]')?.addEventListener('click', () => {
          if (openJobId === job.id && canOpenIssue(job)) {
            openIssueWork(drawerBody, { episodeId: job.episode_id, issueId: job.rework_issue_id, signal });
          }
        });
        drawerBody.querySelector('[data-open-comfy-graph]')?.addEventListener('click', () => {
          void openComfyGraphModal(job, {
            onRerunCreated: async (created) => {
              await refresh();
              if (created?.id) void openDrawer(created.id);
            },
          });
        });

      } catch (err) {
        if (drawerRequest === request && openJobId === id && alive()) {
          drawerJob = null;
          sections.reset();
          root.querySelector('#gen-drawer-sub').textContent = '';
          drawerBody.innerHTML = errorBox('作业详情', err);
          drawerBody.querySelector('[data-retry]').addEventListener('click', e => {
            // 抽屉还委托了「重试作业」。这里只重读详情，绝不提交作业。
            e.stopPropagation();
            if (openJobId === id && alive()) void openDrawer(id);
          });
        }
      } finally {
        if (drawerRequest === request) drawerRequest = null;
      }
    }

    let sourceJob, sourceLog;
    async function openDrawer(id, showLog = false) {
      if (drawer.hidden) {
        sourceJob = Number(id);
        sourceLog = showLog;
      }
      openJobId = id;
      drawerJob = null;
      drawerBody.scrollTop = 0;
      setDrawerOpen(drawer, true);
      drawerLoading(id);
      await loadDrawer(id);
      if (showLog && alive() && openJobId === id) {
        sections.jump('log');
      }
    }

    function closeDrawer() {
      drawerRequest?.abort();
      drawerRequest = null;
      drawerJob = null;
      sections.reset();
      setDrawerOpen(drawer, false);
      drawerBody.replaceChildren();
      openJobId = null;
      if (alertSource) {
        focusAlert(alertSource);
        alertSource = null;
      }
      if (getParam('generate')) closeDetail('generate');
      else if(sourceJob && (document.activeElement===document.body || drawer.contains(document.activeElement))) {
        const button = sourceLog && rows.querySelector(`[data-open-log="${sourceJob}"]`);
        (button || rows.querySelector(`.job-actions [data-open="${sourceJob}"]`))?.focus({preventScroll:true});
      }
      sourceJob=null;
    }

    /* ---------- 取消失败重试 ---------- */
    async function askCancel(id) {
      const ok = await confirmDanger({
        scope: rows, title: '取消这条作业？',
        body: '排队中的现场取消；正在跑的会请求取消，worker 下一次轮询时停下。'
          + '云端作业如果已经发出请求，供应商仍可能计费——成本会留在账上，不会因为取消归零。',
        okText: '取消作业', danger: true,
      });
      if (!ok || !alive() || signal.aborted) return;
      if (await run('取消作业', () => api.cancelJob(id))) {
        await refresh();
        if (openJobId === id) openDrawer(id);
      }
    }

    // 单条锁覆盖预览、费用确认和提交。轮询替换按钮后仍按原作业号保护。
    const attempts = new Map();
    function syncAttempts() {
      for (const [id, label] of attempts) {
        for (const button of root.querySelectorAll(`button[data-retry="${id}"]`)) {
          if (label) {
            button.setAttribute('aria-busy','true');
            button.textContent = label;
          } else {
            button.removeAttribute('aria-busy');
            button.textContent = drawer.contains(button) ? '查看重试预览' : '重试';
          }
        }
      }
    }
    async function askRetry(id, origin) {
      if (attempts.has(id) || !store.can('job:submit')) return;
      const inDrawer = drawer.contains(origin);
      const revision = filterRevision;
      const current = () => inDrawer ? (openJobId === id && !drawer.hidden ? drawerJob : null)
        : state.jobs.find(job => job.id === id);
      const valid = () => alive() && revision === filterRevision && store.can('job:submit')
        && current()?.id === id && canRetry(current());
      if (!valid()) return;
      attempts.set(id,'读取中…');
      syncAttempts();
      try {
        let preview;
        const ready = await run('读取重试预览', async () => { preview = await api.retryPreview(id, { signal }); });
        if (!ready || !valid()) return;
        attempts.set(id,'');
        syncAttempts();
        const ok = await confirmJobRetry(preview, inDrawer ? drawer : rows, origin);
        if (!ok || !valid()) return;
        attempts.set(id,'提交中…');
        syncAttempts();
        let submitted;
        const sent = await run('重试', async () => {
          submitted = await api.retryJob(id, { confirmUncertain: !!preview.submission_uncertain });
        });
        if (!alive()) return;
        await refresh();
        // 失败筛选会排除新作业。若期间已换行或关掉详情，不抢回抽屉。
        if (sent && alive() && submitted?.id && revision === filterRevision
          && (inDrawer ? openJobId === id : !openJobId)) void openDrawer(submitted.id);
      } finally {
        if (alive()) {
          attempts.set(id,'');
          syncAttempts();
        }
        attempts.delete(id);
      }
    }

    /* ---------- 云端账单核对 ---------- */
    let reconcileId = null;

    function openReconcile(job) {
      reconcileId = job.id;
      reconcileModal.hidden = false;
      root.querySelector('#rc-title').textContent = `核对云端作业 #${job.id}`;
      root.querySelector('#rc-meta').innerHTML =
        `${escapeHtml(job.provider_code)} / ${escapeHtml(job.model_code)}
         · 预计 ${money(job.cost_micros, job.currency)}
         · 请求 ID ${escapeHtml(job.provider_request_id || '—')}`;
      root.querySelector('#rc-decision').value = 'pending';
      root.querySelector('label[for="rc-amount"]').textContent =
        `实际金额（${job.currency?.trim() || '币种未登记'}）`;
      // 报价留在上方供对照。只有此前填过的实际金额能预填，避免把预计当成实付。
      root.querySelector('#rc-amount').value =
        job.actual_cost_micros == null ? '' : String(job.actual_cost_micros / 1_000_000);
      root.querySelector('#rc-note').value = '';
      root.querySelector('#rc-error').textContent = '';
      root.querySelector('#rc-decision').focus();
    }

    function closeReconcile() { reconcileModal.hidden = true; reconcileId = null; }

    async function submitReconcile() {
      const errEl = root.querySelector('#rc-error');
      errEl.textContent = '';
      if (reconcileId == null) return;
      const decision = root.querySelector('#rc-decision').value;
      const rawAmount = root.querySelector('#rc-amount').value.trim();
      const body = { decision, note: root.querySelector('#rc-note').value.trim() };
      if (decision !== 'pending') {
        if (rawAmount === '' || !(Number(rawAmount) >= 0)) {
          errEl.textContent = '确认结果前必须填实际金额；不确定就选「继续待核对」。';
          return;
        }
        body.actual_cost_micros = Math.round(Number(rawAmount) * 1_000_000);
      }
      const btn = root.querySelector('#rc-submit');
      btn.disabled = true;
      try {
        await api.reconcileJob(reconcileId, body);
        const id = reconcileId;
        closeReconcile();
        await refresh();
        if (openJobId === id) openDrawer(id);
      } catch (err) {
        errEl.textContent = err.message || '核对失败';
      } finally {
        btn.disabled = false;
      }
    }

    async function askAttention(id) {
      // 用一个轻量输入收原因：原生 prompt 与两套主题脱节，这里复用确认弹窗，
      // 原因走一个内联输入框（confirmDanger 的 body 支持 HTML）。
      const ok = await confirmDanger({
        title: '把这条云端作业标记为待核对？',
        body: `<p>供应商说成功、产物却打不开，或用量与预计差很多时用。
          标记后账单挂起，<b>核对前不要重试</b>，可能重复计费。</p>
          <p><input id="att-reason" class="ctl u-w-full" maxlength="500"
            placeholder="为什么待核对，例如 产物打不开 / 用量与预计不符"></p>`,
        okText: '标记待核对', danger: false,
      });
      if (!ok) return;
      const reason = (document.querySelector('#att-reason')?.value || '').trim();
      // 原因为空时抛一句中文给 run()：统一错误出口只在 util.js，视图里不直接 alert
      if (await run('标记待核对', () => {
        if (!reason) throw new Error('请填一句待核对的原因。');
        return api.markAttention(id, reason);
      })) {
        await refresh();
        if (openJobId === id) openDrawer(id);
      }
    }

    /* ---------- 提交表单 ---------- */
    function optionsFor(cap, backend) {
      return state.options.filter((o) => o.capability === cap
        && (!backend || o.backend === backend));
    }

    function currentOf(cap) {
      return state.current.find((c) => c.capability === cap) || null;
    }

    function modeChoices(cap) {
      const out = [{ value: 'default', label: '默认轨（当前配置）' }];
      for (const mode of ['local', 'cloud']) {
        if (optionsFor(cap, mode).length) out.push({ value: mode, label: MODES[mode] });
      }
      return out;
    }

    function refreshModeSelect() {
      const cap = root.querySelector('#jm-capability').value;
      const sel = root.querySelector('#jm-mode');
      const keep = sel.value;
      const choices = modeChoices(cap);
      sel.innerHTML = choices.map((c) => `<option value="${c.value}">${c.label}</option>`).join('');
      sel.value = choices.some((c) => c.value === keep) ? keep : choices[0].value;
      refreshRouteSelect();
    }

    function refreshRouteSelect(preferredProvider = '') {
      const cap = root.querySelector('#jm-capability').value;
      const mode = root.querySelector('#jm-mode').value;
      const engineSel = root.querySelector('#jm-engine');
      const route = root.querySelector('#jm-route');
      if (mode === 'default') {
        if (engineSel) {
          engineSel.hidden = true;
          engineSel.innerHTML = '';
        }
        const cur = currentOf(cap);
        if (!cur) {
          route.innerHTML = '<option value="">没有配置默认轨</option>';
        } else {
          route.innerHTML = `<option value="">${escapeHtml(cur.backend_label)} · ${escapeHtml(cur.provider || '未填')} / ${escapeHtml(cur.model || '未填')}</option>`;
        }
      } else {
        const opts = optionsFor(cap, mode);
        const engines = uniqueEnginesFromOptions(opts);
        if (engineSel) {
          engineSel.hidden = engines.length === 0;
          const prevProvider = preferredProvider || engineSel.value;
          const activeProvider = engines.some((e) => e.provider === prevProvider)
            ? prevProvider
            : (engines.find((e) => e.hasHealthy)?.provider || engines[0]?.provider || '');
          engineSel.innerHTML = engines.map((e) => {
            const mark = e.hasHealthy ? `（${e.count}）` : `（${e.count} · 不可用）`;
            return `<option value="${escapeHtml(e.provider)}"${e.provider === activeProvider ? ' selected' : ''}>${escapeHtml(e.label)}${escapeHtml(mark)}</option>`;
          }).join('');
          const filtered = activeProvider
            ? opts.map((o, i) => ({ o, i })).filter(({ o }) => o.provider === activeProvider)
            : opts.map((o, i) => ({ o, i }));
          route.innerHTML = filtered.length
            ? filtered.map(({ o, i }) => `<option value="${i}">${escapeHtml(o.model)}（${HEALTH_LABEL[o.health_state] || o.health_state}）</option>`).join('')
            : '<option value="">这一轨没有已启用的槽位</option>';
        } else {
          route.innerHTML = opts.length
            ? opts.map((o, i) => `<option value="${i}">${escapeHtml(o.provider)} / ${escapeHtml(o.model)}（${HEALTH_LABEL[o.health_state] || o.health_state}）</option>`).join('')
            : '<option value="">这一轨没有已启用的槽位</option>';
        }
      }
      renderParams();
      renderCostSection();
      refreshTemplateSelect();
    }

    function selectedOption() {
      const cap = root.querySelector('#jm-capability').value;
      const mode = root.querySelector('#jm-mode').value;
      if (mode === 'default') {
        const cur = currentOf(cap);
        if (!cur) return null;
        return optionsFor(cap, cur.backend).find((o) => o.provider === cur.provider
          && o.model === cur.model) || null;
      }
      const opts = optionsFor(cap, mode);
      const r = root.querySelector('#jm-route');
      if (r.value === '') return null;
      const idx = Number(r.value);
      return Number.isInteger(idx) ? opts[idx] || null : null;
    }

    function isCloud() {
      const mode = root.querySelector('#jm-mode').value;
      if (mode === 'cloud') return true;
      if (mode === 'local') return false;
      return currentOf(root.querySelector('#jm-capability').value)?.backend === 'cloud';
    }

    function paramFields(spec, values = {}, option = null) {
      const params = spec?.params || [];
      if (!params.length) {
        return `<p class="hint">${option
          ? '该 provider 的参数尚未核验，不接受额外参数。'
          : '还没有选中可用的槽位，参数暂不可填。'}</p>`;
      }
      return `<div class="param-grid">${params.map((p, index) => {
        const label = escapeHtml(parameterLabel(p.name));
        const required = p.type === 'image' && p.required !== false;
        const hint = [paramHint(p), p.note].filter(Boolean).join('。');
        const info = hint ? `<i id="jm-info-${index}">${escapeHtml(hint)}</i>` : '';
        const attrs = `aria-label="${label}"${required ? ' aria-required="true"' : ''}`
          + (hint ? ` aria-describedby="jm-info-${index}"` : '');
        const value = Object.prototype.hasOwnProperty.call(values, p.name)
          ? values[p.name] : (p.default ?? '');
        if (p.type === 'bool') {
          return `<label class="param"><span>${label}</span>
            <input type="checkbox" ${attrs} data-param="${escapeHtml(p.name)}" data-type="bool"
                   ${value ? 'checked' : ''}>${info}</label>`;
        }
        if (p.name === 'workflow_json' && option?.provider === 'comfyui') {
          return `<div class="param u-full">
            <label for="jm-workflow">ComfyUI 工作流 · API JSON</label>
            <textarea class="ctl" id="jm-workflow" rows="4" data-param="workflow_json" data-type="str">${escapeHtml(value || '')}</textarea>
            <i>${escapeHtml(p.note || '')}</i>
            ${option.model === 'comfyui-video' ? `<div>
              <button type="button" class="btn xs" data-ltx>加载 LTX-2.5 有声模板</button>
              <button type="button" class="btn xs" data-wan>恢复内置 Wan</button>
              <p class="hint" data-workflow-hint>模板会替换当前节点图和规格，保留提示词、种子和参考图。</p>
            </div>` : option.model === 'comfyui-workflow' && !modelTrial?.release ? imageEditMarkup() : ''}
          </div>`;
        }
        if (p.choices?.length) {
          // 枚举参数不给自由文本框：清单里写死的那几个值就是供应商接受的集合
          return `<label class="param"><span>${label}</span>
            <select class="ctl" ${attrs} data-param="${escapeHtml(p.name)}" data-type="${escapeHtml(p.type)}">
              ${p.choices.map((c) => `<option value="${escapeHtml(c)}"
                ${String(c) === String(value) ? 'selected' : ''}>${escapeHtml(c)}</option>`).join('')}
            </select>
            ${info}</label>`;
        }
        const keypad = p.min >= 0 && p.min != null && ['int', 'float'].includes(p.type)
          ? `inputmode="${p.type === 'int' ? 'numeric' : 'decimal'}"` : '';
        return `<label class="param"><span${required ? ' class="field-required"' : ''}>${label}</span>
          <input class="ctl" ${attrs} ${keypad} data-param="${escapeHtml(p.name)}"
                 data-type="${escapeHtml(p.type)}"
                 ${p.type === 'image' ? 'placeholder="输入引用路径"' : ''}
                 value="${escapeHtml(String(value ?? ''))}">
          ${info}</label>`;
      }).join('')}</div>`;
    }

    let pendingPrefillParams = null;

    let requireReferenceImage = false;
    let requireLastFrame = false;
    let modelTrial = null;
    let rework = null;
    let draftState = null;
    let referenceMarkup = null;
    let imageEditor = null;

    function renderReferencePreview(event) {
      const host = root.querySelector('#jm-reference-preview');
      const params = readParams();
      const frames = root.querySelector('#jm-capability').value === 'video' ? [
        ['首帧', 'image', requireReferenceImage || Boolean(pendingPrefillParams?.image)],
        ['尾帧', 'last_frame_image', requireLastFrame || Boolean(pendingPrefillParams?.last_frame_image)],
      ] : [['参考图', 'image', false]];
      frames.push(['参考图 2', 'image2', false], ['参考图 3', 'image3', false]);
      host.hidden = !frames.some(([, key, expected]) => expected || params[key]);
      const markup = frames.filter(([, key, expected]) => expected || params[key])
        .map(([label, key]) => {
          const path = params[key];
          const supported = Boolean(root.querySelector(`#jm-params [data-param="${key}"][data-type="image"]`));
          const relative = String(path || '').replace(/^\/files\//, '');
          const thumbnail = /^(?:[0-9]+|shots\/[0-9]+)\/[a-zA-Z0-9._-]+$/.test(relative)
            && relative.split('/').every((part) => part !== '.' && part !== '..');
          const msg = !supported ? '当前模型未开放此输入' : path ? '随作业提交' : '尚未填写';
          return `<div class="gen-frame"><span>${label} · ${msg}</span>
            ${supported && thumbnail ? `<img data-reference="${key}" alt="${label}" src="/files/${escapeHtml(relative)}">` : ''}
            ${path || (!supported && pendingPrefillParams?.[key]) ? `<span class="hint">${escapeHtml(path || pendingPrefillParams[key])}</span>` : ''}</div>`;
        }).join('');
      if (markup !== referenceMarkup) {
        host.innerHTML = markup;
        referenceMarkup = markup;
      }
      if (event?.target?.id !== 'jm-prompt') imageEditor?.sync();

      const option = selectedOption();
      const prompt = root.querySelector('#jm-prompt').value.trim();
      const mode = root.querySelector('#jm-mode').value;
      const route = option ? `${option.provider} / ${option.model}` : '尚未选定';
      const dimensions = Object.entries(params)
        .filter(([name]) => /^(duration(_seconds|_sec|_s|_ms)?|seconds|length|frames|num_frames|fps|ratio|aspect_ratio|aspect|resolution|width|height)$/.test(name));
      const summary = root.querySelector('#jm-effective');
      summary.querySelector('summary').textContent = `本次生成输入 · ${route}`;
      summary.querySelector('p').textContent = mode === 'default'
        ? '默认轨以服务端接单时的配置为准。' : '使用所选模型与下列表单输入。';
      summary.querySelector('dl').innerHTML = `<dt>提交提示词</dt><dd>${escapeHtml(prompt || '尚未填写')}</dd>
        ${params.negative_prompt ? `<dt>负面提示词</dt><dd>${escapeHtml(params.negative_prompt)}</dd>` : ''}
        ${dimensions.map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`).join('')}
        ${rework?.inputRefs?.length ? `<dt>沿用原作业引用</dt><dd>${escapeHtml(rework.inputRefs.join('、'))}</dd>` : ''}
        ${linked?.shotId ? '<dt>分镜备注</dt><dd>景别、运镜与分镜风格存于镜头设定。模型参数以此表单为准。</dd>' : ''}
        `;
    }

    function renderParams(values) {
      // 默认轨与显式轨都按"当前选中的 provider/model"去找模型档
      const option = selectedOption();
      const model = modelSpec(option);
      const merged = values !== undefined ? values : (pendingPrefillParams || {});
      root.querySelector('#jm-params').innerHTML = paramFields(model, merged || {}, option);
      imageEditor = bindImageEditPresets(jobModal);
      affixes.sync();
      syncJumps();
      if (option?.provider === 'comfyui') {
        void upgradeComfyCheckpointField();
      }
      showForecast();
      renderReferencePreview();
    }

    async function upgradeComfyCheckpointField() {
      const editor = imageEditor;
      const paramsHost = root.querySelector('#jm-params');
      const input = paramsHost?.querySelector('[data-param="checkpoint"]');
      const wf = paramsHost?.querySelector('#jm-workflow');
      const anchor = wf || input;
      if (!anchor) return;
      const hint = paramsHost.querySelector('[data-workflow-hint]');
      let presetRequest = 0;
      const preset = async (ltx) => {
        const pending = ++presetRequest;
        const initial = wf.value;
        try {
          const json = ltx ? JSON.stringify(await api.comfyuiLtxWorkflow()) : '';
          if (!wf.isConnected || wf.value !== initial || pending !== presetRequest) return;
          const specs = ltx ? [1536, 896, 89, 24] : [1280, 704, 49, 16];
          ['width','height','frames','fps'].forEach((k, i) => {
            paramsHost.querySelector(`[data-param="${k}"]`).value = specs[i];
          });
          paramsHost.querySelector('[data-param="output_node"]').value = ltx ? '42' : '';
          wf.value = json;
          hint.textContent = ltx ? '单首帧，固定双阶段 1536×896。帧数用 8n+1。采样和尺寸由节点图控制。'
            : '内置 Wan 支持首帧和可选尾帧。';
          wf.dispatchEvent(new Event('input', { bubbles: true }));
          wf.dispatchEvent(new Event('change', { bubbles: true }));
        } catch {
          if (pending !== presetRequest) return;
          hint.textContent = '模板未能加载，请检查工作流文件后重试。';
        }
      };
      paramsHost.querySelector('[data-ltx]')?.addEventListener('click', () => preset(true));
      paramsHost.querySelector('[data-wan]')?.addEventListener('click', () => preset(false));
      const instances = await loadComfyInstances({force:!!modelTrial});
      if (!anchor.isConnected) return;
      let instSel = paramsHost.querySelector('#jm-comfy-instance');
      if ((instances.length > 1 || modelTrial?.nodeId) && !instSel && (!wf || root.querySelector('#jm-mode').value !== 'default')) {
        const wrap = document.createElement('label');
        wrap.className = 'param';
        wrap.innerHTML = `<span>节点实例</span><select class="ctl" id="jm-comfy-instance">${instanceOptionsMarkup(instances, modelTrial?.nodeId || rememberedInstanceId())}</select>`;
        paramsHost.querySelector('.param-grid')?.prepend(wrap);
        instSel = wrap.querySelector('#jm-comfy-instance');
        showForecast();
      }
      if (modelTrial?.nodeId) {
        if (instSel) { instSel.value=String(modelTrial.nodeId); instSel.disabled=true; }
        if (!instSel?.value) {
          root.querySelector('#jm-error').textContent='原实例不可用，请返回模型中心重新选择。';
          return;
        }
      }
      const currentInstance = () => Number(instSel?.value) || instances[0]?.id || null;
      const select = document.createElement('select');
      select.className = 'ctl';
      select.dataset.param = 'checkpoint';
      select.dataset.type = 'str';
      if (input) {
        select.innerHTML = checkpointOptionsMarkup(null, input.value);
        input.replaceWith(select);
      }

      const loraInput = paramsHost?.querySelector('[data-param="lora"]');
      let loraSelect = null;
      if (loraInput) {
        loraSelect = document.createElement('select');
        loraSelect.className = 'ctl';
        loraSelect.dataset.param = 'lora';
        loraSelect.dataset.type = 'str';
        loraSelect.innerHTML = loraOptionsMarkup(null, loraInput.value || '', { allowAuto: false });
        loraInput.replaceWith(loraSelect);
      }

      let checkpointRequest = 0;
      const syncCheckpoints = async () => {
        if (!input) return;
        const request = ++checkpointRequest;
        editor?.setCatalog(null);
        const data = await loadComfyCheckpoints({ instanceId: currentInstance() });
        if (!select.isConnected || request !== checkpointRequest) return;
        select.innerHTML = checkpointOptionsMarkup(data, select.value);
        select.title = data.ok ? `节点：${data.display_name || data.endpoint}`
          : (data.error || '未能拉取 ComfyUI 模型列表');
        if (loraSelect?.isConnected) {
          loraSelect.innerHTML = loraOptionsMarkup(data, loraSelect.value || '', { allowAuto: false });
        }
        editor?.setCatalog(data);
      };

      let preflightRequest = 0;
      const runComfyPreflight = async () => {
        const request = ++preflightRequest;
        const wfInput = paramsHost.querySelector('[data-param="workflow_json"]');
        const rawWf = wfInput?.value?.trim() || '';
        let badge = paramsHost.querySelector('#jm-comfy-preflight');
        if (!rawWf) {
          if (badge) badge.remove();
          return;
        }
        if (!badge) {
          badge = document.createElement('p');
          badge.id = 'jm-comfy-preflight';
          badge.className = 'hint';
          badge.setAttribute('role', 'status');
          paramsHost.appendChild(badge);
        }
        badge.className = 'hint';
        badge.textContent = '正在预检 ComfyUI 工作流节点与模型依赖…';
        try {
          const pf = await api.comfyuiPreflight({
            workflow_json: rawWf,
            instance_id: currentInstance(),
            checkpoint: select.value,
          });
          if (!badge.isConnected || request !== preflightRequest || wfInput.value.trim() !== rawWf) return;
          if (pf.ok) {
            const ph = (pf.placeholders || []).length ? ` · 可配占位符：${pf.placeholders.join(', ')}` : '';
            badge.className = 'bar ok';
            badge.textContent = `✅ ComfyUI 预检通过（${pf.node_count} 个节点${ph}）`;
          } else {
            const parts = [];
            if (pf.error) parts.push(pf.error);
            if (pf.missing_nodes?.length) parts.push(`缺节点：${pf.missing_nodes.join(', ')}`);
            if (pf.missing_models?.length) parts.push(`缺模型：${pf.missing_models.join(', ')}`);
            badge.className = 'bar warn';
            badge.textContent = `⚠️ ComfyUI 依赖预检提示：${parts.join('；') || '请检查工作流配置'}`;
          }
        } catch (err) {
          if (!badge.isConnected || request !== preflightRequest || wfInput.value.trim() !== rawWf) return;
          badge.className = 'bar warn';
          badge.textContent = `⚠️ 预检请求失败：${err.message || err}`;
        }
      };
      paramsHost.querySelector('[data-param="workflow_json"]')?.addEventListener('change', () => { void runComfyPreflight(); });
      instSel?.addEventListener('change', () => {
        rememberInstanceId(instSel.value);
        void syncCheckpoints();
        void runComfyPreflight();
      });
      select.addEventListener('change', () => { void runComfyPreflight(); });
      void syncCheckpoints();
      void runComfyPreflight();
    }

    function renderCostSection(keepManual = false) {
      showForecast();
      renderJobQuote(root, isCloud(), selectedOption(), readParams(), keepManual === true);
      plan?.sync();
    }

    // 参数管理弹窗有自己的项目范围，提交弹窗单独持有模板和请求序号。
    let modalProfiles = [];
    let profileRevision = 0;
    const templateHint = root.querySelector('#jm-template-hint');
    const templateRetry = root.querySelector('#jm-template-retry');
    async function loadJobTemplates() {
      const revision = ++profileRevision;
      const project = root.querySelector('#jm-project');
      const pid = project.value;
      const select = root.querySelector('#jm-template');
      const current = () => alive() && !jobModal.hidden && revision === profileRevision && pid === project.value;
      modalProfiles = [];
      refreshTemplateSelect();
      templateRetry.hidden = true;
      select.disabled = true;
      templateHint.textContent = '正在读取项目模板…';
      try {
        const rows = await api.generationProfiles(pid || undefined);
        if (!current()) return;
        modalProfiles = rows.filter((p) => p.project_id == null || String(p.project_id) === pid);
        select.disabled = Boolean(rework);
        refreshTemplateSelect();
        templateHint.textContent = `${project.selectedOptions[0]?.textContent || '当前项目'} · 项目与全局模板`;
      } catch {
        if (!current()) return;
        templateHint.textContent = '模板暂不可用，仍可手动填写参数';
        templateRetry.hidden = false;
      }
    }
    templateRetry.addEventListener('click', loadJobTemplates);

    function refreshTemplateSelect() {
      const cap = root.querySelector('#jm-capability').value;
      const sel = root.querySelector('#jm-template');
      const keep = sel.value;
      const list = modalProfiles.filter((p) => p.capability === cap);
      sel.innerHTML = '<option value="">不使用模板</option>' + list.map((p) =>
        `<option value="${p.id}">${escapeHtml(p.name)}${p.project_id === null ? '（全局）' : ''}</option>`).join('');
      if (list.some((p) => String(p.id) === keep)) sel.value = keep;
      else sel.value = '';
      plan?.sync();
    }

    let unavailableProfile = false;
    function applyProfile(p) {
      if (!p) return;
      clearScenePrefillTrace();
      unavailableProfile = false;
      const capSel = root.querySelector('#jm-capability');
      capSel.value = p.capability;
      refreshModeSelect();
      if (p.provider_code && p.model_code) {
        const option = state.options.find((o) => o.capability === p.capability
          && (!p.execution_mode || o.backend === p.execution_mode)
          && o.provider === p.provider_code && o.model === p.model_code);
        if (option) {
          root.querySelector('#jm-mode').value = option.backend;
          refreshRouteSelect(p.provider_code);
          const opts = optionsFor(p.capability, option.backend);
          const idx = opts.findIndex((o) => o.provider === p.provider_code
            && o.model === p.model_code);
          if (idx >= 0) root.querySelector('#jm-route').value = String(idx);
        } else if ((plan || modelTrial) && !rework) {
          unavailableProfile = true;
          root.querySelector('#jm-error').textContent = '原模型已不可用，请重新选择模型。';
          root.querySelector('#jm-route').selectedIndex = -1;
        }
      }
      renderParams(p.params || {});
      renderCostSection();
    }

    const affixes = bindAffixes(root, () => {
      const confirm = root.querySelector('#jm-confirm');
      if (confirm) confirm.checked = false;
      renderReferencePreview();
      saveDraft();
    });
    let affixSeq = 0;

    async function loadModalAffixes(pid) {
      const seq = ++affixSeq;
      affixes.render([]);
      if (!pid) return;
      try {
        const list = await api.knowledgeAffixes(pid);
        if (!alive() || seq !== affixSeq) return;
        affixes.render(Array.isArray(list) ? list : []);
      } catch {
        if (!alive() || seq !== affixSeq) return;
        const bar = root.querySelector('#jm-affix-bar');
        bar.hidden = false;
        bar.innerHTML = '<span class="hint">未能读取画风词缀</span><button type="button" class="btn xs">重试</button>';
        bar.querySelector('button').onclick = () => loadModalAffixes(pid);
      }
    }

    const draftsHost = root.querySelector('#gen-rework-drafts');
    function paintDrafts() {
      if (!draftsHost.isConnected || !store.can('job:submit')) return;
      const projectId = store.currentId;
      const episodeId = store.currentEpisodeId;
      const drafts = episodeDrafts(projectId, episodeId);
      draftsHost.innerHTML = drafts.length ? `<div class="card mb-card">
        <div class="card-head"><h2>本集返工草稿</h2></div>
        <div class="card-body"><ul class="pb-tasks flush">
          ${drafts.map(({ draft }, i) => `<li>
            <div class="pb-task-copy"><b>作业 #${Number(draft.jobId)}${draft.issue ? ` · 审核问题 #${Number(draft.issue.id)}` : ''}</b>
              <span>${escapeHtml((draft.prompt || '').slice(0, 80))}</span></div>
            <div class="actions">
              <button type="button" class="btn xs" data-resume-draft="${i}">继续编辑</button>
              <button type="button" class="btn xs ghost" data-remove-draft="${i}">删除草稿</button>
            </div></li>`).join('')}
        </ul></div></div>` : '';
      draftsHost.onclick = async (event) => {
        if (store.currentId !== projectId || store.currentEpisodeId !== episodeId) return;
        const resume = event.target.closest('[data-resume-draft]');
        const remove = event.target.closest('[data-remove-draft]');
        if (resume) {
          const { draft } = drafts[Number(resume.dataset.resumeDraft)];
          let prefill;
          const ok = await run('读取返工来源', async () => {
            prefill = draft.issue
              ? await issueReworkPrefill(projectId, episodeId, draft.shotId, draft.jobId,
                draft.issue.id, draft.issue.revision, draft.issue.originJobId)
              : draft.workflow ? await workflowDraftPrefill(projectId, episodeId, draft)
              : await reworkPrefill(projectId, episodeId, draft.shotId, draft.jobId);
          }, { btn: resume });
          if (ok && resume.isConnected && jobModal.hidden
              && store.currentId === projectId && store.currentEpisodeId === episodeId) {
            await openJobModal(prefill);
          }
        }
        if (remove) {
          const { key } = drafts[Number(remove.dataset.removeDraft)];
          if (await confirmDanger({ title: '删除返工草稿？',
            body: '会清除本机保存的编辑内容。', okText: '删除草稿', danger: true })) {
            writeReworkDraft(key, null);
            paintDrafts();
          }
        }
      };
    }

    let independent, shotPrompt;
    const sourceButton = jobModal.querySelector('#jm-back-shot');
    sourceButton.onclick = () => {
      if (!alive() || isSubmitting() || jobModal.hidden || !linked?.shotSource) return;
      const { projectId, episodeId, shotId, shotSource } = linked;
      if (projectId !== store.currentId || episodeId !== store.currentEpisodeId
          || store.switchingProject || store.pendingEpisodeWrite) return;
      if (shotSource.from === 'writing') {
        gotoEntry({ module: 'writing', sub: 2, project_id: projectId, episode_id: episodeId,
          onEnter() {
            localPosition('editShots').workbenchReturn = shotId;
            closeJobModal();
          } });
      } else {
        // 还原原有审核版本、来源和待办记录。普通直达工作台也要固定到发起镜。
        const entry = shotSource.entry?.shotId === shotId ? shotSource.entry : { shotId };
        void renderView('shot', { project: projectId, episode: episodeId, param: shotId,
          shotEntry: { ...entry, pendingFocus: true }, onEnter: closeJobModal });
      }
    };
    function startDraft() {
      independent?.close();
      independent = jobDraft(jobModal, { selectedOption, applyProfile, refreshRouteSelect,
        renderParams, renderCostSection, linked: () => linked?.shotId, signal });
    }
    function saveDraft() {
      independent?.save();
      if (!draftState || jobModal.hidden) return;
      const params = { ...pendingPrefillParams, ...readParams({ rawValues: true }) };
      pendingPrefillParams = params;
      const option = selectedOption();
      const mode = root.querySelector('#jm-mode').value;
      const data = draftState.data;
      Object.assign(data, {
        updatedAt: Date.now(),
        prompt: root.querySelector('#jm-prompt').value,
        params,
      });
      if (!rework.needsRoute) {
        data.route = { execution_mode: mode, provider_code: option?.provider || '',
          model_code: option?.model || '' };
      }
      const stored = writeReworkDraft(draftState.key, data);
      draftState.status.textContent = stored ? '返工草稿已保存在本机浏览器' : '存储不可用，本次页面内可继续编辑';
    }

    async function openJobModal(prefill, defaultProjectId = store.currentId) {
      // 列表先于引擎选项绘制。首屏立即点击也要等当前视图的路线就绪。
      await providerReady;
      if (!alive() || !jobModal.hidden) return;
      unavailableProfile = false;
      const sample = root.querySelector('.take.gen-view');
      if (sample) {
        const heading=jobModal.querySelector('.modal-head');
        heading.tabIndex=-1;
        openModal(jobModal,heading);
      }
      else jobModal.hidden = false;
      root.querySelectorAll('[data-trial-only]').forEach(el=>el.remove());
      root.querySelector('#jm-error').textContent = state.optionsError
        ? '加载模型路线失败，请刷新页面后重试。' : '';
      modelTrial = prefill?.modelTrial || null;
      if (modelTrial) {
        const back=document.createElement('button');
        back.type='button'; back.className='btn sm'; back.dataset.trialOnly='';
        const release=modelTrial.release;
        back.textContent=release?'返回训练中心':'返回试用对比';
        back.onclick=()=>{
          if (isSubmitting()) return;
          if (!jobModal.hidden) closeJobModal();
          gotoEntry(release?{module:'models',sub:4,param:'v'+release.key}:{module:'models',sub:0});
        };
        root.querySelector('#jm-cancel').before(back);
        const again=back.cloneNode(true);
        again.onclick=back.onclick;
        root.querySelector('.page-head .right, .page-head')?.prepend(again);
      }
      rework = prefill?.rework ? { ...prefill.rework } : null;
      const draftStatus = root.querySelector('#jm-draft-status');
      draftStatus.hidden = !rework;
      draftState = null;
      if (rework) {
        const { projectId, episodeId, shotId } = prefill;
        const key = reworkDraftKey(projectId, episodeId, shotId, rework.id, rework.issue, rework.workflow);
        const saved = readReworkDraft(projectId, episodeId, shotId, rework.id, rework.issue, rework.workflow);
        const data = saved || { shotId, jobId: rework.id, issue: rework.issue, attemptKey: newSubmissionKey() };
        if (rework.workflow) Object.assign(data, { workflow: true, requireLastFrame: prefill.requireLastFrame });
        draftState = { key, data, status: draftStatus };
        if (saved) {
          prefill = { ...prefill, prompt: saved.prompt, params: saved.params,
            template: { ...prefill.template, ...saved.route, params: saved.params } };
        }
      }
      requireReferenceImage = Boolean(prefill?.requireReferenceImage);
      requireLastFrame = Boolean(prefill?.requireLastFrame);
      pendingPrefillParams = prefill?.params ? { ...prefill.params } : null;
      const segment = prefill?.segmentSource;
      const fixed = Boolean(rework || segment || modelTrial);
      if (prefill?.projectId && !store.projects.some(p => p.id === Number(prefill.projectId))) {
        jobModal.hidden = true;
        return;
      }
      const shotSource = prefill?.shotSource;
      jobModal.querySelector('#jm-heading').textContent = (plan ? '编排生成任务' : '提交作业')
        + (shotSource ? ` · 第 ${shotSource.seq} 镜` : '');
      linked = (prefill?.episodeId || prefill?.shotId)
        ? { projectId: prefill.projectId, episodeId: prefill.episodeId || null, shotId: prefill.shotId || null,
          shotSource, segment } : null;
      sourceButton.hidden = !shotSource;
      if (shotSource) sourceButton.textContent = shotSource.from === 'writing' ? '返回分镜' : '返回工作台';
      const linkEl = root.querySelector('#jm-link');
      linkEl.textContent = rework?.issue ? '提交会创建新作业，原签字保留。完成后需审核新版并复核原问题。' : linked
        ? `关联：${linked.episodeId ? `集 ID ${linked.episodeId}` : ''}${linked.episodeId && linked.shotId ? ' · ' : ''}${linked.shotId ? `镜 ID ${linked.shotId}` : ''}（提交后不改镜头内容）`
        : '';
      const context = root.querySelector('#jm-rework-context');
      if (shotSource) linkEl.textContent = `第 ${shotSource.seq} 镜 · ${linkEl.textContent}`;
      context.hidden = !rework;
      context.textContent = rework?.issue ? `${rework.title}\n${rework.note}\n意见仅供核对。需要参考图时请重新选择。`
        : rework ? `返工作业 #${rework.id}${rework.note ? ` · ${rework.note}` : ''}` : '';
      root.querySelector('#jm-append-issue').hidden = !rework?.issue;
      if (segment) {
        context.hidden = false;
        context.textContent = `局部返工 · 原片 #${segment.job_id} · 第 ${segment.start_frame + 1}–${segment.end_frame} 帧（${segment.end_frame - segment.start_frame} 帧）\n请使用支持首尾帧的模型。保持 ${prefill.params.width} × ${prefill.params.height} 和 ${prefill.params.fps} fps，最多可多生成 4 帧。`;
        linkEl.textContent = '只生成片段。完成后从作业详情返回局部返工，确认拼接后再审核整镜。';
      }
      const projectSel = root.querySelector('#jm-project');
      projectSel.disabled = fixed || !!shotSource;
      // 只有显式点击“为筛选项目新建”才传入筛选项目，分镜与返工始终以来源为准。
      const preferred = prefill?.projectId || defaultProjectId;
      const chosen = store.projects.some(p => p.id === Number(preferred));
      const placeholder = store.projects.length ? '请选择项目' : '还没有项目';
      projectSel.innerHTML = (chosen ? '' : `<option value="">${placeholder}</option>`) + projectOptions(preferred);
      root.querySelector('#jm-capability').innerHTML = Object.entries(CAPS)
        .map(([v, l]) => `<option value="${v}" ${v === (prefill?.capability || 'video') ? 'selected' : ''}>${l}</option>`).join('');
      root.querySelector('#jm-capability').disabled = fixed;
      root.querySelector('#jm-template').disabled = fixed;
      root.querySelector('#jm-scene').disabled = fixed;
      root.querySelector('#jm-cancel').textContent = rework ? '关闭并保留草稿' : '取消';
      root.querySelector('#jm-prompt').value = '';
      root.querySelector('#jm-hint').textContent = '';
      refreshModeSelect();
      // 顺序有讲究：先让调用方的模板落进两个下拉，再挂场景面板。
      // 场景预填与模板预填撞车时**模板赢**（调用方给得更具体），
      // 所以带模板时直接关掉自动预填；不带模板时 allowAuto 生效，
      // 撤销的 before 也会落在模板之后的那一格上。
      if (segment) {
        const route = optionsFor('video', 'local').find(opt =>
          modelSpec(opt)?.params?.some(p => p.name === 'last_frame_image'));
        if (route) applyProfile({ capability: 'video', execution_mode: route.backend,
          provider_code: route.provider, model_code: route.model, params: pendingPrefillParams });
        else context.textContent += '\n本机没有可用的首尾帧模型时，可下载两帧，在外部补拍后上传。';
      } else if (prefill?.template?.execution_mode === 'default') {
        root.querySelector('#jm-mode').value = 'default';
        refreshRouteSelect();
      } else if (prefill?.template) applyProfile(prefill.template);
      if (prefill?.prompt) root.querySelector('#jm-prompt').value = prefill.prompt;
      if (rework && prefill.template.execution_mode !== 'default'
          && (selectedOption()?.provider !== prefill.template.provider_code
          || selectedOption()?.model !== prefill.template.model_code
          || root.querySelector('#jm-mode').value !== prefill.template.execution_mode)) {
        root.querySelector('#jm-mode').value = optionsFor(prefill.capability, prefill.template.execution_mode).length
          ? prefill.template.execution_mode : 'default';
        refreshRouteSelect();
        const route = root.querySelector('#jm-route');
        route.selectedIndex = -1;
        renderParams();
        context.textContent += prefill.template.provider_code === 'local-import'
          ? ' 本地导入的素材没有模型参数，请手动选择执行路线和模型。'
          : ' 原模型已不可用，请手动选择执行路线和模型。';
        draftState.data.route ??= {
          execution_mode: prefill.template.execution_mode, provider_code: prefill.template.provider_code,
          model_code: prefill.template.model_code,
        };
        rework.needsRoute = true;
      }
      renderReferencePreview();
      // 场景由调用方带过来（分镜点「生成」＝分镜生成），没有就停在"不按场景"。
      clearScenePrefillTrace();
      refreshSceneSelect(prefill?.sceneKey || '', !prefill?.template && !segment);
      saveDraft();
      paintDrafts();
      void loadJobTemplates();
      void loadModalAffixes(projectSel.value);
      void refreshForecast(projectSel.value);
      plan?.start(prefill);
      if (!prefill) startDraft();
      if (shotSource) shotPrompt = shotPromptDraft(jobModal, linked, signal);
      if (modelTrial) {
        projectSel.disabled=true;
        context.hidden=false;
        context.textContent=`试用 ${modelTrial.letter} · ${modelTrial.name}${modelTrial.location?' · '+modelTrial.location:''}。仅创建独立作业，请核对参数与费用。`;
        root.querySelectorAll('#jm-mode,#jm-engine,#jm-route').forEach(el=>el.disabled=true);
      }
      // 触屏先呈现任务归属与模型，让用户点选输入项时再弹键盘。
      if (!sample || !matchMedia('(pointer:coarse), (max-width:760px)').matches) {
        root.querySelector(fixed || shotSource ? '#jm-prompt' : '#jm-project').focus();
      }
    }

    const { refreshSceneSelect, clearScenePrefillTrace } = bindJobScenes({
      root, state, modeChoices, refreshRouteSelect, optionsFor, renderParams, renderCostSection, readParams,
    });

    function closeJobModal() {
      clearScenePrefillTrace();
      independent?.close();
      independent = null;
      shotPrompt?.close();
      shotPrompt = null;
      sourceButton.hidden = true;
      if (modelTrial) {
        root.querySelectorAll('#jm-project,#jm-mode,#jm-engine,#jm-route').forEach(el=>el.disabled=false);
        modelTrial=null;
      }
      plan?.close();
      profileRevision += 1;
      affixSeq += 1;
      jobModal.hidden = true;
      clearForecast();
      linked = null;
      root.querySelector('#jm-link').textContent = '';
    }

    function readParams({ rawValues = false } = {}) {
      const out = {};
      root.querySelectorAll('#jm-params [data-param]').forEach((el) => {
        const name = el.dataset.param;
        const type = el.dataset.type;
        if (type === 'bool') { out[name] = el.checked; return; }
        if (rawValues) { out[name] = el.value; return; }
        const raw = el.value.trim();
        if (raw === '' && type !== 'str' && type !== 'image') return;
        out[name] = paramValue(el, type);
      });
      return out;
    }

    jobModal.addEventListener('change', event => {
      if (event.target.matches('#jm-mode,#jm-engine,#jm-route,#jm-capability') && unavailableProfile) {
        unavailableProfile = false;
        root.querySelector('#jm-error').textContent = '';
        renderParams();
        renderCostSection();
      }
    }, true);
    const plan = bindGenerationPlan(jobModal, signal, {
      optionsFor, selectedOption, isCloud, readParams, refreshRouteSelect, loadJobTemplates, refresh,
      link(value) { linked = value; },
      invalidRoute: () => unavailableProfile,
      clearInputs() {
        pendingPrefillParams = null;
        renderParams({});
        renderCostSection();
      },
    });

    const syncJumps = bindGenerationJumps(jobModal, signal);
    const { submitJob: submitCurrentJob, busy: isSubmitting } = createJobSubmit({
      plan,
      root, readParams, selectedOption, isCloud, alive, closeJobModal, paintDrafts, refresh, openDrawer,
      budgetReady: videoBudget.ready,
      context: () => ({ linked, rework, draftState, requireReferenceImage, requireLastFrame, modelTrial }),
      clearDraft: () => {
        independent?.submitted();
        shotPrompt?.submitted();
        shotPrompt = null;
        draftState = null;
      },
    });
    function submitJob() {
      if (imageEditor?.blocksSubmit()) return;
      return submitCurrentJob();
    }

    /* ---------- 翻页 ---------- */
    async function goToPage(targetPage) {
      const totalPages = Math.max(1, Math.ceil((state.total || 0) / state.pageSize));
      const next = Math.min(Math.max(1, Number(targetPage) || 1), totalPages);
      if (next === state.page && state.jobs.length) return;
      filterRevision++;
      refreshController?.abort();
      state.page = next;
      state.paging = true;
      if (moreHost) moreHost.innerHTML = pagerHtml();
      await refresh();
    }

    /* ---------- 事件绑定 ---------- */
    function locateQueue(jobStatus, source) {
      alertOrigin ??= { ...rememberQueue(state, showSupersededJobs, showOrphanJobs), source };
      resetPaging();
      Object.assign(state, { projectId: '', status: jobStatus, capability: '', mode: '', q: '' });
      showOrphanJobs = showSupersededJobs = false;
      reflectQueue(root, state, showSupersededJobs);
      syncFilter();
      returnBar.hidden = false;
      returnButton.focus();
      refresh();
    }
    stats.addEventListener('click', e => {
      const filter = e.target.closest('[data-queue-filter]')?.dataset.queueFilter;
      if (filter && store.can('job:read')) locateQueue(filter);
    });
    alerts.addEventListener('click', e => {
      const button = e.target.closest('button');
      if (!button) return;
      const { monitorTarget, gotoJob, jobStatus } = button.dataset;
      const source = button.closest('[data-alert-key]').dataset.alertKey;
      if (monitorTarget && canVisit('models')) {
        gotoEntry({ module: 'models', sub: 3, onEnter: () => markMonitorTarget(monitorTarget, userId) });
        return;
      }
      if (!store.can('job:read')) return;
      if (gotoJob) {
        alertSource = source;
        void openDrawer(Number(gotoJob), button.hasAttribute('data-show-log'));
      } else if (jobStatus) {
        locateQueue(jobStatus, source);
      }
    });
    returnButton.addEventListener('click', () => {
      if (!alertOrigin) return;
      const { filters, showHistory, showOrphans, source } = alertOrigin;
      alertOrigin = null;
      resetPaging();
      Object.assign(state, filters);
      showOrphanJobs = showOrphans;
      showSupersededJobs = showHistory;
      reflectQueue(root, state, showHistory);
      syncFilter();
      returnBar.hidden = true;
      if (source) focusAlert(source);
      else root.querySelector('#gen-q').focus({ preventScroll:true });
      refresh();
    });
    root.querySelector('#gen-refresh')?.addEventListener('click', () => refresh());
    root.querySelector('#gen-project')?.addEventListener('change', (e) => {
      resetPaging();
      state.projectId = e.target.value;
      // 切到「无主」时自动展开那批；从「无主」切回别的就收起。
      // 否则人点了筛选却还看到折叠栏，会以为筛错了。
      showOrphanJobs = state.projectId === ORPHAN;
      refresh();
    });
    // 无主作业的展开/收起。按钮内容是重画出来的，委托绑在容器上，
    // 免得每轮轮询重绘都要重新绑一次。
    orphanBar?.addEventListener('click', (e) => {
      if (e.target.closest('#gen-superseded-toggle')) {
        showSupersededJobs = !showSupersededJobs;
        paint();
        return;
      }
      if (!e.target.closest('#gen-orphan-toggle')) return;
      showOrphanJobs = !showOrphanJobs;
      paint();
    });
    root.querySelector('#gen-show-superseded')?.addEventListener('change', (e) => {
      showSupersededJobs = Boolean(e.target.checked);
      resetPaging();
      refresh();
    });
    root.querySelector('#gen-status')?.addEventListener('change', (e) => {
      resetPaging();
      state.status = e.target.value;
      refresh();
    });
    root.querySelector('#gen-capability')?.addEventListener('change', (e) => {
      resetPaging();
      state.capability = e.target.value;
      refresh();
    });
    root.querySelector('#gen-mode')?.addEventListener('change', (e) => {
      resetPaging();
      state.mode = e.target.value;
      refresh();
    });
    root.querySelector('#gen-q')?.addEventListener('input', (e) => {
      resetPaging();
      state.q = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => refresh(), 280);
    });
    errorHost.addEventListener('click', (e) => {
      if (e.target.closest('[data-retry-load]')) refresh();
    });

    // 委托绑在容器上：翻页条每次都是重画出来的，直接绑按钮点一次就失效。
    moreHost?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-page]');
      if (btn && !btn.disabled) {
        goToPage(Number(btn.dataset.page));
        return;
      }
      if (e.target.closest('[data-more]')) refresh();
    });
    moreHost?.addEventListener('change', (e) => {
      if (e.target.id === 'gen-page-size') {
        const size = Number(e.target.value);
        if (!PAGE_SIZE_OPTIONS.includes(size) || size === state.pageSize) return;
        state.pageSize = size;
        try { localStorage.setItem('gen_page_size', String(size)); } catch { /* ignore */ }
        resetPaging();
        refresh();
        return;
      }
      if (e.target.id === 'gen-page-input') {
        goToPage(Number(e.target.value));
      }
    });
    moreHost?.addEventListener('keydown', (e) => {
      if (e.target.id === 'gen-page-input' && e.key === 'Enter') {
        e.preventDefault();
        goToPage(Number(e.target.value));
      }
    });

    rows.addEventListener('click', (e) => {
      if (e.target.closest('[data-select-job],.row-leave')) return;
      const log = e.target.closest('[data-open-log]');
      if (log) { openDrawer(Number(log.dataset.openLog),true); return; }
      const cancel = e.target.closest('[data-cancel]');
      if (cancel) { e.stopPropagation(); askCancel(Number(cancel.dataset.cancel)); return; }
      const reconcile = e.target.closest('[data-reconcile]');
      if (reconcile) {
        e.stopPropagation();
        const j = state.jobs.find((x) => x.id === Number(reconcile.dataset.reconcile));
        if (j) openReconcile(j);
        return;
      }
      const retry = e.target.closest('[data-retry]');
      if (retry) { e.stopPropagation(); askRetry(Number(retry.dataset.retry), retry); return; }
      const open = e.target.closest('[data-open],[data-reason]');
      if (open) { openDrawer(Number(open.dataset.open || open.dataset.reason)); return; }
      const tr = e.target.closest('tr[data-job]');
      if (tr) (desk?.inspect || openDrawer)(Number(tr.dataset.job));
    });

    empty.addEventListener('click', async (e) => {
      if (e.target.closest('[data-clear-filters]')) {
        clearTimeout(searchTimer);
        resetPaging();
        state.q = state.projectId = state.status = state.mode = state.capability = '';
        showOrphanJobs = false;
        showSupersededJobs = false;
        reflectQueue(root, state, showSupersededJobs);
        syncFilter();
        root.querySelector('#gen-q').focus();
        refresh();
      }
      if (e.target.closest('[data-new-job]')) openJobModal();
      if (e.target.closest('[data-retry]')) refresh();
    });
    cost.addEventListener('click', (e) => {
      if (e.target.closest('[data-retry-cost]')) refresh();
      if (e.target.closest('[data-new-job]')) openJobModal();
    });

    root.querySelector('#gen-drawer-close').addEventListener('click', closeDrawer);
    drawer.addEventListener('click', (e) => {
      if (e.target === drawer) closeDrawer();
    });
    drawerBody.addEventListener('click', (e) => {
      if (origin?.studio && e.target.closest('[data-back-studio]') && library === localPosition('library')) {
        gotoEntry({module:'assets', studioTarget:{assetId:origin.asset,tab:origin.tab}});
        return;
      }
      if (origin && e.target.closest('[data-back-library]') && library === localPosition('library')) {
        gotoEntry({ module:'assets', sub:0, onEnter:() => { library.restore = origin.asset; } });
        return;
      }
      const target = e.target.closest('[data-target-asset]');
      if (target && store.can('asset:read')) {
        gotoEntry({ module:'assets', sub:0, asset_id:Number(target.dataset.targetAsset) });
        return;
      }
      if (e.target.closest('[data-reload-diagnosis]') && openJobId) {
        void loadDrawer(openJobId,true);
        return;
      }
      const attempt = e.target.closest('[data-attempt]');
      if (attempt) { openDrawer(Number(attempt.dataset.attempt)); return; }
      const compare = e.target.closest('[data-compare-rework]');
      if (compare) {
        gotoEntry({ module: 'shot', shot_id: Number(compare.dataset.shot),
          episode_id: Number(compare.dataset.episode), job_id: Number(compare.dataset.compareRework),
          focus: 'compare' });
        return;
      }
      const cancel = e.target.closest('[data-cancel]');
      if (cancel) { askCancel(Number(cancel.dataset.cancel)); return; }
      const reconcile = e.target.closest('[data-reconcile]');
      if (reconcile) {
        if (drawerJob?.id === Number(reconcile.dataset.reconcile)) openReconcile(drawerJob);
        return;
      }
      const attention = e.target.closest('[data-attention]');
      if (attention) { askAttention(Number(attention.dataset.attention)); return; }
      const retry = e.target.closest('[data-retry]');
      if (retry?.dataset.retry) askRetry(Number(retry.dataset.retry), retry);
    });
    drawer.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && jobModal.hidden && profileModal.hidden
          && reconcileModal.hidden) closeDrawer();
    });

    root.querySelector('#gen-new')?.addEventListener('click', () => { if (!isSubmitting()) openJobModal(); });
    newFiltered?.addEventListener('click', () => {
      const project = filteredProject();
      if (project && project.status !== 'archived' && !isSubmitting()) openJobModal(undefined, project.id);
    });
    bindJobBatch({ root, rows, state, paint, refresh, openDrawer, signal });
    root.querySelector('#jm-cancel').addEventListener('click', () => { if (!isSubmitting()) closeJobModal(); });
    root.querySelector('#jm-submit').addEventListener('click', submitJob);
    root.querySelector('#jm-append-issue').addEventListener('click', () => {
      if (!rework?.issue || isSubmitting()) return;
      const prompt = root.querySelector('#jm-prompt');
      const err = root.querySelector('#jm-error');
      if (prompt.value.includes(rework.note)) { prompt.focus(); return; }
      const text = [prompt.value.trimEnd(), rework.note].filter(Boolean).join('\n');
      if (text.length > prompt.maxLength) {
        err.textContent = '追加后提示词过长，请先精简内容或手动摘录意见。';
        return;
      }
      err.textContent = '';
      prompt.value = text;
      prompt.dispatchEvent(new Event('input', { bubbles: true }));
      prompt.focus();
      prompt.setSelectionRange(prompt.value.length, prompt.value.length);
    });
    root.querySelector('#jm-capability').addEventListener('change', () => {
      refreshModeSelect();
      // 能力一换，场景池跟着换：场景有能力的归属，留着上一个能力的场景
      // 只会得到 0 候选，人还以为是模型没配好。
      // 能力换格＝人接管了路线，上一笔预填留痕作废。
      clearScenePrefillTrace();
      refreshSceneSelect('');
    });
    root.querySelector('#jm-mode').addEventListener('change', () => {
      // 人自己动了这两个下拉＝他接管了，撤销信息作废（下一笔预填重新记 before）。
      clearScenePrefillTrace();
      if (rework) rework.needsRoute = false;
      refreshRouteSelect();
    });
    root.querySelector('#jm-engine')?.addEventListener('change', () => {
      clearScenePrefillTrace();
      if (rework) rework.needsRoute = false;
      refreshRouteSelect(root.querySelector('#jm-engine').value);
    });
    root.querySelector('#jm-route').addEventListener('change', () => {
      clearScenePrefillTrace();
      if (rework) rework.needsRoute = false;
      renderParams();
      renderCostSection();
    });
    // 改分辨率/时长时，官方价档跟着变（720P 与 1080P 是两条价）
    root.querySelector('#jm-params').addEventListener('input', event => {
      if (event.target.dataset.param === 'negative_prompt') affixes.sync();
      renderReferencePreview(event);
    });
    for (const event of ['load', 'error']) {
      root.querySelector('#jm-reference-preview').addEventListener(event, () => imageEditor?.sync(), true);
    }
    root.querySelector('#jm-params').addEventListener('change', event => {
      if (imageEditor && event.target.matches('[data-type="image"]')) renderReferencePreview();
    });
    root.querySelector('#jm-params').addEventListener('input', () => {
      showForecast();
      const confirm = root.querySelector('#jm-confirm');
      if (confirm) confirm.checked = false;
    });
    root.querySelector('#jm-params').addEventListener('change', showForecast);
    root.querySelector('#jm-params').addEventListener('change', () => {
      if (!jobModal.hidden && isCloud()) renderCostSection(true);
    });
    root.querySelector('#jm-template').addEventListener('change', (e) => {
      const p = modalProfiles.find((x) => String(x.id) === e.target.value);
      if (p) applyProfile(p);
    });
    root.querySelector('#jm-project').addEventListener('change', (e) => {
      plan?.changeProject();
      if (independent) {
        if (!plan) {
          root.querySelector('#jm-prompt').value = '';
          refreshModeSelect();
        }
        startDraft();
      }
      void loadJobTemplates();
      void loadModalAffixes(e.target.value);
      void refreshForecast(e.target.value);
    });
    root.querySelector('#jm-prompt').addEventListener('input', event => {
      affixes.sync();
      renderReferencePreview(event);
    });

    bindJobProfiles({
      root, state, profileModal, jobModal, optionsFor, refreshTemplateSelect, openJobModal, applyProfile,
    });

    jobModal.addEventListener('input', (event) => {
      if (event.target.matches('#jm-prompt, [data-param]')) saveDraft();
    });
    jobModal.addEventListener('change', (event) => {
      if (event.target.matches('#jm-mode, #jm-engine, #jm-route, [data-param]')) saveDraft();
      else if (event.target.matches('#jm-capability, #jm-template, #jm-scene')) independent?.save();
    });
    paintDrafts();
    bindModalDismiss(jobModal, () => { if (!isSubmitting()) closeJobModal(); });
    root.querySelector('#rc-cancel').addEventListener('click', closeReconcile);
    root.querySelector('#rc-submit').addEventListener('click', submitReconcile);
    reconcileModal.addEventListener('click', (e) => { if (e.target === reconcileModal) closeReconcile(); });
    bindModalDismiss(reconcileModal, closeReconcile);

    /* ---------- 首次加载与轮询 ---------- */
    const prefill = takeJobPrefill();
    const linkedJobId = Number(getParam('generate'));
    if (linkedJobId > 0) openDrawer(linkedJobId, this.logTarget === linkedJobId);
    const providerReady = (async () => {
      await refresh();
      if (!alive()) return;
      try {
        const [options, current, scenes] = await Promise.all([
          api.providerOptions({ signal }), api.currentProviders({ signal }),
          // 场景骨架读不到不该让整页读失败：它只是提交框里多一格提示。
          api.modelScenes({ signal }).catch(() => ({ items: [] })),
        ]);
        if (!alive()) return;
        state.optionsError = '';
        state.options = options;
        state.current = current;
        state.scenes = scenes.items || [];
      } catch (err) {
        if (!alive()) return;
        state.options = [];
        state.current = [];
        state.scenes = [];
        state.optionsError = err.message;
      }
      paint();
    })();
    // 分镜预填先于手动点击登记，同一轮只消费一次。
    if (prefill) void openJobModal(prefill);

    return () => {
      sections.reset();
      drawerRequest?.abort();
      refreshController?.abort();
      clearTimeout(searchTimer);
    };
  },
};
