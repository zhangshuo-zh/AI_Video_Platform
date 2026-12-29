import { reviewWallButton, bindReviewWall } from '../review-wall.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { batchCandidate, bindReviewRail, flags, needsSign, preferredJob, prepareReviewRail, queueFilters, reviewDesk, reviewNavigator, reviewWhere, REVIEW_BATCH_LIMIT } from '../workspace/review-desk.js';
import { confirmBatchScope } from '../workspace/review-batch-scope.js';
import { bindReviewStage, reviewStage } from '../workspace/review-stage.js';
import { sectionTabs } from '../ui/section-tabs.js';
import { bindSelectionTools, selectionTools } from '../ui/selection-tools.js';
import { seekMedia } from '../media-playback.js';
import { artifactPreview, matchesMediaChoice, matchesVideoChoice, mediaLabel, mediaNotice, mediaPicker, reviewMediaIndex, reviewChecklist, reviewSelection } from '../review-media.js';
import { bindCompositionActions, compositionActions, compositionOf, isCompositionReview, signatureBadge } from '../composition-review.js';
import { compositionPurpose } from '../timeline-media.js';
import { issuePanelHtml, bindReviewIssues } from '../review-issues.js';
import { issueWorkButton, openIssueWork } from '../issue-work.js';
/**
 * 审核中心（W14；0025 起也审产物）：校验器 gate、按锚点签字、产物验收。
 *
 * 这一页是 Review 的唯一写入口：跑规则、看报告、签字都在这里。
 * 创作中心与生成中心只显示状态，不放签字按钮——同一个动作两个入口迟早分叉。
 * 产线的「关键帧验收」「镜头审核」也调这一页背后那三个接口，不自己记结论。
 *
 * 两档的区别只在"版本令牌"：文档绑正文 sha256，产物绑清单摘要
 * 与内容。批量签字同样提交勾选时看到的版本。
 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';


import { store } from '../store.js';
import { currentSubTab, getParam, takeReviewReturn } from '../navstate.js';
import { bindRetryButtons, bindSubChips, emptyBox, escapeHtml, errorBox, run, skeleton, subChipRow } from '../util.js';
import { bindChecklistNotes, checklistHtml } from './review-checklist.js';
import { bindActions, renderActions } from './review-actions.js';
import { DECISION_TONE } from '../validation.js';
import { frameUrl } from '../ui/media-url.js';
import { takeFrame } from '../take.js';

let openDocId = null;
// 筛选或翻页保留已见的作业与版本。快捷增选还须在签字时满足「待签」条件。
// 地图待审与完整队列分别保存勾选和备注，任何一批都不含另一个范围的隐藏项。
const batches = new Map();
function batchFor(key) {
  if (!batches.has(key)) batches.set(key, {picked:new Map(), note:''});
  return batches.get(key);
}
let pickedProject;
let openJobId = null;
let reviewQueue = [];
let signNote = '';
let selectedFile = null;
const fileNotes = new Map();
let reviewOwner;

// 保留同一张 Map 给筛选、分页和工具栏，确保写入只使用勾选时见到的版本。
function checkSelection(queue, requested, draft) {
  const {picked} = draft;
  const pickedBefore = requested.size;
  picked.clear();
  for (const q of queue) {
    const item = requested.get(q.job_id);
    if (!item || !q.base_version || item.version !== q.base_version
        || item.shot !== q.shot_id || item.episode !== q.episode_id) continue;
    if (item.pendingOnly && !batchCandidate(q)) continue;
    picked.set(q.job_id, item);
  }
  if (!picked.size || picked.size < pickedBefore) draft.note = '';
  return picked.size < pickedBefore;
}

function mapScope(expected, size, jobs = false) {
  const other = jobs && batches.get(!expected)?.picked.size;
  const saved = other ? `<span>${expected ? '全部队列' : '地图待审'}另存了 ${other} 条勾选，不计入本批。</span>` : '';
  if (!expected) return saved ? `<p class="hint">${saved}</p>` : '';
  const change = size != null && size !== expected ? `（地图上为 ${expected} 条，队列已更新）` : '';
  return `<div class="bar review-map-scope" data-review-pending="${expected}">
    <strong role="status">地图待审${size == null ? ' · 读取失败' : ` ${size} 条`}${change}</strong>
    ${jobs ? '<span>按整条作业统计，含仅签单件的作业。</span>' : '<span>仅列出整篇未签的文档。</span>'}
    ${saved}<button class="btn sm" type="button" data-review-all>查看全部</button>
  </div>`;
}

// 空响应、缺项、重复项都不能当作成功回执，否则会误清待核对的草稿。
function completeBatchReceipt(out, items, action) {
  if (out?.decision !== action || out.total !== items.length ||
      !Array.isArray(out.results) || out.results.length !== items.length) return false;
  const remaining = new Set(items.map(item => item.job_id));
  let signed = 0;
  for (const row of out.results) {
    if (typeof row?.ok !== 'boolean' || !remaining.delete(row.job_id)) return false;
    if (row.ok) {
      if (row.decision !== action) return false;
      signed++;
    } else if (typeof row.reason !== 'string' || !row.reason) return false;
  }
  return out.signed === signed && out.refused === items.length - signed;
}

// 签字后要重新拉队列。回执跟随这次刷新展示，不能写到即将卸载的列表里。
function batchReceipt(out) {
  if (!out) return '';
  const refused = (out.results || []).filter(r => !r.ok);
  const summary = `批量${out.decision === 'approved' ? '通过' : '驳回'} · ${out.signed} 条已签、${out.refused} 条未签`;
  return `<div class="bar selection-receipt ${refused.length ? 'bad' : 'ok'}" role="status">
    ${refused.length ? `<details><summary>${escapeHtml(summary)}</summary>
      <ul>${refused.map(r => `<li>#${escapeHtml(r.job_id)}：${escapeHtml(r.reason)}</li>`).join('')}</ul>
    </details>` : `<span>${escapeHtml(summary)}</span>`}
    <button class="btn sm ghost" type="button" data-close-receipt>关闭</button>
  </div>`;
}

function jobBadge(job) {
  if (isCompositionReview(job)) return signatureBadge(job);
  const { approved, rejected, returned } = job.counts;
  if (approved && !job.block_reason) return `<span class="chip green">已通过${mediaLabel(job)}</span>`;
  if (job.stale && !job.signatures.length) return '<span class="chip amber">旧签字已失效</span>';
  if (!approved && rejected) return '<span class="chip red">已驳回</span>';
  if (!approved && returned) return '<span class="chip amber">已退回</span>';
  if (job.block_reason) return `<span class="chip amber" title="${escapeHtml(job.block_reason)}">需复核</span>`;
  return '<span class="chip gray">未签</span>';
}
const GATE_LABEL = {
  none: ['未校验', 'gray'], passed: ['通过', 'green'], failed: ['未通过', 'red'],
  stale: ['已失配', 'amber'],
};
// 三个页签的顺序必须与 js/modules.js 里 review 的 subs **一字不差**：
// 侧栏高亮读的是同一个下标（router 按它钳位），两份列表对不上就会出现
// "侧栏指着产物审核、页面显示别的"。
const HEAD_SUB = {
  0: '文档校验与签字',
  1: '关键帧、镜头视频与成片验收',
  // 第三栏的标题把"签字只在这里落"这件事写在了名字里：
  // 智能体中心只显示状态，要签就得来这里
  2: '智能体动作审批',
};
const TABS = ['文档审核', '产物审核', '动作审批'];

export default {
  subIndex: 0,

  async render({ signal, clearDetail, reviewPending } = {}) {
    // 重新识别账号时清空上一会话的批选和草稿，即使新账号看到同一项目。
    if (reviewOwner !== store.user) {
      reviewOwner = store.user;
      openDocId = openJobId = selectedFile = null;
      signNote = '';
      batches.clear();
      fileNotes.clear();
    }
    const project = store.current;
    if (project?.id !== pickedProject) selectedFile = null;
    if (project?.id !== pickedProject || !store.can('review:sign')) {
      fileNotes.clear();
      batches.clear();
    }
    pickedProject = project?.id;
    if (!project) {
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>审核按项目汇总；去项目中心选一个再回来。</p>
        <p><button class="btn primary" id="review-topick">去项目中心选</button></p>
      </div></div></section>`;
    }
    const tab = currentSubTab('review', TABS);
    const head = preparation() ? `<div class="page-head rv-head"><h1>审核中心</h1>
      <p>${escapeHtml(project.name)} · ${['文档校验与签字','审片与返工','执行前确认'][tab]}</p>
      <div class="right">${sectionTabs('审核中心', TABS, tab)}</div></div>` : `<div class="page-head">
        <h1>审核中心</h1>
        <p>${HEAD_SUB[tab] || '审核'} · ${escapeHtml(project.name)}</p>
        <div class="row u-gap-6">${subChipRow(TABS, tab)}</div>
      </div>`;
    const expected = Number.isSafeInteger(reviewPending) && reviewPending > 0 ? reviewPending : 0;
    if (tab === 1) return `<section class="view on">${head}${await this.renderJobs(project, signal, expected, clearDetail)}</section>`;
    for (const draft of batches.values()) draft.refresh = null;
    if (tab === 2) {
      return `<section class="view on">${head}${await renderActions(project)}</section>`;
    }
    let queue = [];
    let err = null;
    try { queue = await api.reviewQueue(project.id, { signal }); } catch (e) { err = e; }
    if (signal?.aborted) return;
    if (expected) queue = queue.filter(q => q.map_pending);
    const linkedDoc = /^doc-(\d+)$/.exec(getParam('review') || '');
    const wanted = linkedDoc ? Number(linkedDoc[1]) : null;
    const opening = wanted && wanted !== openDocId;
    if (wanted !== openDocId) signNote = '';
    openDocId = wanted && (err || queue.some(q => q.doc_id === wanted)) ? wanted : null;
    // 队列读取失败时保留地址以便重试，已确认不存在的文档不能带出旧详情。
    if (wanted && !openDocId) clearDetail?.();
    const canSign = store.can('review:sign');

    const rows = queue.map((q) => {
      const [, tone] = GATE_LABEL[q.gate_status] || [q.gate_status, 'gray'];
      const valid = !q.stale && ['passed', 'failed'].includes(q.gate_status);
      return `<tr data-review-doc="${q.doc_id}" class="${q.doc_id === openDocId ? 'sel' : ''}">
        <td><b>${escapeHtml(q.doc_title)}</b>
          <span class="t-desc">${escapeHtml(q.kind_label)}${q.episode_title ? ' · ' + escapeHtml(q.episode_title) : ' · 全项目共用'}</span></td>
        <td><span class="chip ${tone}">${escapeHtml(q.gate_status_label)}</span>
          ${q.stale ? '<span class="t-desc">正文改过，报告作废</span>' : ''}</td>
        <td class="num">${valid ? `${q.findings} 条` : '—'}</td>
        <td>${valid ? `<span class="${q.errors > 0 ? 't-bad' : 't-dim'}">${q.errors}</span> /
          <span class="${q.warnings > 0 ? 't-warn' : 't-dim'}">${q.warnings}</span>`
          : `<span class="t-dim">${q.stale ? '需重新校验' : '暂无报告'}</span>`}</td>
        <td class="num r">${q.signed}</td>
        <td class="r">${canSign && q.gate_status !== 'none'
          ? `<button class="btn sm" data-rerun="${q.doc_id}">重跑</button>` : ''}
          <button class="btn sm primary" data-open-review="${q.doc_id}" aria-label="查看文档 · ${escapeHtml(q.doc_title)}">查看</button></td>
      </tr>`;
    }).join('');

    return `<section class="view on">
      ${head}
      ${mapScope(expected, err ? null : queue.length)}
      <div class="card"${err ? ' data-queue-error' : ''}>
        <div class="card-head"><h2>审核队列</h2>
          <span class="sub">报告绑定正文版本；正文一改，旧报告与旧签字都不算新版本</span></div>
        ${err ? errorBox('审核队列', err) : queue.length ? `<div class="table-wrap"><table data-records="docs">
          <thead><tr><th>文档</th><th>最新校验</th><th>问题</th><th>错误 / 警告</th>
            <th class="r">已签</th><th class="r"></th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>` : expected ? emptyBox('地图待审文档已处理完', '') : emptyBox('还没有可审的文档',
          '<p>在创作中心写好小说或剧本正文后，就可以在这里校验和签字。</p>')}
      </div>
      ${openDocId && !err ? '<div id="review-detail" class="card mt-card" tabindex="-1" aria-label="文档审核详情"' +
          (opening ? ' data-opening' : '') + '><div class="card-body">' + skeleton(3, 'text') + '</div></div>' : ''}
      ${canSign ? '' : '<p class="hint">你只有查看权限；签字需要 review:sign。</p>'}
    </section>`;
  },

  /**
   * 产物审核：项目里已成功的图像／视频作业，一条一行。
   * 指标全部来自服务端（产物清单、签字计数、是否失配），前端不自己算。
   */
  async renderJobs(project, signal, expected, clearDetail) {
    let queue = [];
    let err = null;
    try { queue = await api.jobReviews(project.id, { signal }); } catch (e) { err = e; }
    if (signal?.aborted) return;
    prepareReviewRail(!!expected, !getParam('review'));
    const draft = batchFor(!!expected);
    const {picked, refresh:batchRefresh} = draft;
    // 读取失败无法判断签字版本是否变化。保留本项目草稿，恢复后仍按最新版本逐条核对。
    if (err) {
      return `${mapScope(expected, null, true)}<div class="card" data-queue-error>${batchReceipt(batchRefresh?.response)}${errorBox('产物审核队列', err)}</div>`;
    }
    if (expected) queue = queue.filter(q => q.map_pending);
    const desktop = preparation();
    reviewQueue = queue;
    let requested = Number(getParam('review'));
    if (expected && requested && !queue.some(q=>q.job_id === requested)) {
      clearDetail?.();
      requested = null;
    }
    const linkedJobId = requested || (desktop && preferredJob(queue)) || null;
    if (openJobId !== linkedJobId) selectedFile = null;
    openJobId = linkedJobId;
    // 跨筛选保留的勾选在列表中置顶。切项目、撤权、版本变化均不可沿用。
    const canSign = store.can('review:sign');
    const changed = checkSelection(queue, new Map(picked), draft);
    const scope = mapScope(expected, queue.length, true);
    const bulk = `${batchReceipt(batchRefresh?.response)}${canSign ? `<template data-rq-tools><div class="row u-gap-8 u-my-8 review-batch-actions selection-tools">
          <span class="chip plain" role="status">已选 ${picked.size} 条</span>
          ${desktop ? '' : selectionTools('review-batch-fields', '批量签字')}
          <div class="selection-fields" id="review-batch-fields">
            <span data-rq-scope role="status" hidden></span>
            <input id="batch-review-note" class="ctl u-maxw-360" maxlength="500" placeholder="本批签字备注（可空）" aria-label="本批签字备注" value="${escapeHtml(draft.note)}">
            <button class="btn sm primary" data-batch="approved">批量通过</button>
            <button class="btn sm danger" data-batch="rejected">批量驳回</button>
            <span class="t-desc">批量签整条作业。通过前逐条核对人工质量清单。未完成的作业不会通过，回执会列出原因。</span>
          </div>
          <button class="btn sm ghost" data-batch="clear" aria-label="清空批量选择">清空<span>选择</span></button>
        </div></template>` : ''}
        ${changed || batchRefresh?.changed ? '<p class="bar warn">清单、签字或文件发生变化，已取消勾选受影响的作业，请重新核对。</p>' : ''}`;
    if (expected && !queue.length) return `${scope}${bulk}<div class="card">${emptyBox('地图待审产物已处理完', '')}</div>`;
    if (desktop) return scope + reviewDesk(queue,openJobId,bulk,!!expected);
    const pending = queue.filter(needsSign).length;

    const rows = queue.map((q) => {
      const where = [q.episode_title, isCompositionReview(q) ? '成片' : '', q.shot_seq ? `第 ${q.shot_seq} 镜` : '']
        .filter(Boolean).join(' · ') || '未挂镜头';
      return `<tr data-rq-id="${q.job_id}" class="${q.job_id === openJobId ? 'sel' : ''}">
        <td><div class="finish-identity" data-shot-key="${q.shot_id || ''}" data-episode-key="${q.episode_id || ''}" data-seq="${q.shot_seq || ''}">
          <div><b>作业 #${q.job_id}</b>
            <span class="t-desc">${escapeHtml(where)}</span><span data-rq-flags>${flags(q)}</span></div>
        </div></td>
        <td><span class="chip plain">${escapeHtml(q.capability_label)}</span>
          <span class="t-desc">${escapeHtml(q.provider_code)} / ${escapeHtml(q.model_code)}</span></td>
        <td class="num r">${q.artifacts.length}</td>
        <td>${jobBadge(q)}</td>
        <td class="num t-dim r">${escapeHtml(q.finished_at || '—')}</td>
        <td class="r">${canSign ? `<label class="finish-pick"><input type="checkbox" data-pick="${q.job_id}" data-version="${escapeHtml(q.base_version)}"
               ${picked.has(q.job_id) ? 'checked' : ''}
               aria-label="选中作业 #${q.job_id} 准备批量签字"></label>` : ''}</td>
        <td class="r">${q.shot_id ? `<button class="btn xs" data-goto-shot="${q.shot_id}" data-review-version="${q.job_id}"
               ${q.episode_id ? `data-ep="${q.episode_id}"` : ''}
               title="直接打开这一镜的生产工作台，看它的产物、参数与签字">去这一镜</button>` : ''}
          <button class="btn sm primary" data-open-job="${q.job_id}" aria-label="查看作业 #${q.job_id}">查看</button></td>
      </tr>`;
    }).join('');

    return `${scope}
      <div class="card rq-queue">
        <div class="card-head"><h2>产物审核队列</h2><span class="hint" data-rv-count></span>
          <div class="right">${issueWorkButton(store.currentEpisodeId, 'review-issue-work')}
            <span class="chip ${pending ? 'amber' : 'green'}">${pending} 条待签</span>
            <button class="btn sm primary" data-rq-start disabled>开始待审</button></div></div>
        ${queue.length ? queueFilters() : ''}
        ${bulk}
        <p class="modal-meta finish-scope">签字绑定当前文件。批量操作签整条作业，单独通过一件产物请打开详情。</p>
        ${queue.length ? `<p class="hint" data-rv-empty hidden>没有匹配的产物，请调整筛选或重置。</p><div class="table-wrap"><table data-records="jobs">
          <thead><tr><th>作业</th><th>能力 / 模型档</th><th class="r">产物</th>
            <th>结论</th><th class="r">完成时间</th><th class="r">批量</th><th class="r">操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>` : emptyBox('还没有可审的产物',
          '<p>关键帧、镜头视频或成片生成成功后，会按作业列在这里。</p>')}
      </div>
      ${openJobId ? '<div id="job-review-detail" class="card mt-card" ><div class="card-body">' + skeleton(3, 'text') + '</div></div>' : ''}
      ${canSign ? '' : '<p class="hint">你只有查看权限；签字需要 review:sign。</p>'}
    `;
  },

  async mount(root, signal) {
    // 空状态里的「去项目中心选」：一条直达，别让人自己去找侧栏
    root.querySelector('#review-topick')?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    const reviewPending = Number(root.querySelector('[data-review-pending]')?.dataset.reviewPending) || 0;
    root.querySelector('[data-review-all]')?.addEventListener('click', () => {
      gotoEntry({module:'review', sub:currentSubTab('review', TABS), reviewPending:0});
    }, {signal});
    bindSubChips(root, sub => gotoEntry({ module: 'review', sub,
      job_id: sub === 1 && Number.isSafeInteger(getParam('review')) ? getParam('review') : undefined }));
    if (root.querySelector('[data-queue-error]')) {
      bindRetryButtons(root, refresh);
      root.querySelector('[data-close-receipt]')?.addEventListener('click', e => {
        batchFor(!!reviewPending).refresh = null;
        e.currentTarget.closest('.selection-receipt').remove();
      });
      return;
    }
    if (currentSubTab('review', TABS) === 1) return this.mountJobs(root, refresh, signal, reviewPending);
    if (currentSubTab('review', TABS) === 2) return bindActions(root, refresh);
    const owner = store.user;
    const project = store.currentId;
    const canRun = () => !signal.aborted && store.user === owner && store.currentId === project
      && !store.switchingProject && store.can('review:sign');
    root.querySelectorAll('[data-open-review]').forEach((btn) => {
      btn.addEventListener('click', () => {
        signNote = '';
        gotoEntry({ module:'review', sub:0, param:'doc-' + Number(btn.dataset.openReview), reviewPending });
      });
    });
    root.querySelectorAll('[data-rerun]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (!canRun() || btn.disabled) return;
        const id = Number(btn.dataset.rerun);
        const ok = await run('跑校验', () => api.runReviewGate(id), { btn });
        if (!ok || !canRun() || !btn.isConnected) return;
        gotoEntry({ module:'review', sub:0, param:'doc-' + id, reviewPending });
      });
    });
    const detail = root.querySelector('#review-detail');
    if (!detail || !openDocId) return;

    // 这份报告是异步来的：连点两份文档、或者中间切了页，旧响应回来时
    // 既不能盖掉新打开那份的内容，也不能往已经离开文档的节点上写。
    const wantedDoc = openDocId;
    const stale = () => signal.aborted || !detail.isConnected || openDocId !== wantedDoc
      || owner !== store.user || project !== store.currentId;
    const startY = window.scrollY;
    const focus = document.activeElement;
    // 只在打开新报告且等待中没有移到别处时定位。迟到的刷新不能抢焦点。
    const reveal = () => {
      if (!detail.hasAttribute('data-opening') || window.scrollY !== startY || document.activeElement !== focus) return;
      if (detail.getBoundingClientRect().top > innerHeight - 140) {
        detail.focus({ preventScroll: true });
        detail.scrollIntoView({ block: 'start' });
      }
    };

    let gate = null;
    let err = null;
    try { gate = await api.reviewGate(wantedDoc); } catch (e) { err = e; }
    if (stale()) return;
    if (err) {
      detail.innerHTML = `<div class="card-body"><div class="bar bad">
        读不到报告：${escapeHtml(err.message)} <button class="btn sm" data-read-again>重新读取</button></div></div>`;
      detail.querySelector('[data-read-again]').addEventListener('click', refresh, {signal});
      reveal();
      return;
    }
    // 首次校验和重跑都需要 review:sign。报告过期时 gate.can_sign 为 false，仍可重跑。
    const readOnly = '<p class="hint" data-review-readonly>当前账号仅可查看。运行校验和签字需要审核签字权限。</p>';
    const rerun = async event => {
      const btn = event.currentTarget;
      if (btn.disabled || stale() || !canRun()) return;
      const ok = await run('跑校验', () => api.runReviewGate(wantedDoc), { btn });
      if (ok && !stale() && canRun()) refresh();
    };
    if (!gate.id) {
      detail.innerHTML = `<div class="card-head"><h2>${escapeHtml(gate.doc_title)}</h2>
        <span class="sub">还没有校验报告</span></div>
        <div class="card-body">
          <p class="modal-meta">校验只跑三条确定性规则：占位词、超长句、没有收尾标点。
            不调模型、不花钱。</p>
          ${canRun() ? '<p><button class="btn primary" id="review-first">跑第一遍校验</button></p>' : readOnly}
        </div>`;
      reveal();
      detail.querySelector('#review-first')?.addEventListener('click', rerun, { signal });
      return;
    }

    const canSign = canRun() && gate.can_sign;
    const signs = new Map(gate.signatures.map((s) => [s.anchor, s]));
    const findings = gate.findings.length ? gate.findings.map((f) => {
      const signed = signs.get(f.anchor);
      const tone = f.severity === 'error' ? 'red' : 'amber';
      return `<div class="rev-finding">
        <div class="row u-between u-gap-8">
          <div><span class="chip ${tone}">${f.severity === 'error' ? '错误' : '警告'}</span>
            <span class="mono t-dim">${escapeHtml(f.anchor)}</span>
            ${escapeHtml(f.message)}</div>
          ${signed ? `<span class="chip ${signed.decision === 'approved' ? 'green' : signed.decision === 'rejected' ? 'red' : 'amber'}">
            ${escapeHtml(signed.decision_label)} · ${escapeHtml(signed.signed_by_name)}</span>`
          : '<span class="chip gray">未签</span>'}
        </div>
        <blockquote class="ex-quote">${escapeHtml(f.quote || '')}</blockquote>
        ${canSign ? `<div class="row u-gap-6 u-mt-6">
          <button class="btn sm" data-sign="approved" data-anchor="${escapeHtml(f.anchor)}">通过</button>
          <button class="btn sm" data-sign="returned" data-anchor="${escapeHtml(f.anchor)}">退回</button>
          <button class="btn sm danger" data-sign="rejected" data-anchor="${escapeHtml(f.anchor)}">驳回</button>
        </div>` : ''}
        ${signed?.note ? `<p class="t-desc">备注：${escapeHtml(signed.note)}</p>` : ''}
      </div>`;
    }).join('') : '<p class="hint u-text-left">这次校验没有发现问题。</p>';

    const docSign = signs.get('document');
    detail.innerHTML = `
      <div class="card-head">
        <h2>${escapeHtml(gate.doc_title)}</h2>
        <span class="sub">报告 #${gate.id} · ${escapeHtml(gate.created_at)} ·
          版本 ${escapeHtml((gate.base_version || '').slice(0, 10))}…</span>
        <div class="right">
          <span class="chip ${(GATE_LABEL[gate.stale ? 'stale' : gate.status] || ['?', 'gray'])[1]}">
            ${gate.stale ? '已失配' : escapeHtml(gate.status_label)}</span>
          ${canRun() ? '<button class="btn sm" id="review-rerun">重跑校验</button>' : ''}
        </div>
      </div>
      <div class="card-body">
        ${canRun() ? '' : readOnly}
        ${gate.stale ? `<div class="bar bad">正文在当前报告之后改过。旧报告与旧签字只属于旧版本；
          要签新版本，先重跑一遍。</div>` : ''}
        <p class="modal-meta">句子 ${gate.summary.sentences || 0} ·
          错误 ${gate.summary.errors || 0} · 警告 ${gate.summary.warnings || 0} ·
          已签 ${gate.counts.approved || 0} 通过 / ${gate.counts.returned || 0} 退回 / ${gate.counts.rejected || 0} 驳回</p>
        <div class="rev-list">${findings}</div>
        <div class="rev-doc-sign">
          <span class="modal-label">整份签字</span>
          ${docSign ? `<span class="chip ${docSign.decision === 'approved' ? 'green' : 'amber'}">
            ${escapeHtml(docSign.decision_label)} · ${escapeHtml(docSign.signed_by_name)}</span>` : ''}
          ${canSign ? `<div class="row u-gap-6 u-mt-8">
            <input id="review-note" class="ctl u-maxw-360" maxlength="500"
                   placeholder="签字备注（可空）" value="${escapeHtml(signNote)}">
            <button class="btn sm" data-sign="approved" data-anchor="document">整份通过</button>
            <button class="btn sm" data-sign="returned" data-anchor="document">退回</button>
          </div>` : ''}
        </div>
      </div>`;
    reveal();
    detail.querySelector('#review-rerun')?.addEventListener('click', rerun, { signal });
    detail.querySelector('#review-note')?.addEventListener('input', (e) => {
      signNote = e.target.value;
    });
    detail.querySelectorAll('[data-sign]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (btn.disabled || stale() || !canRun() || !canSign) return;
        const ok = await run('签字', () => api.reviewSign(wantedDoc, {
          base_version: gate.base_version,
          anchor: btn.dataset.anchor, decision: btn.dataset.sign,
          note: signNote,
        }), { btn: btn });
        if (ok && !stale() && canRun()) refresh();
      });
    });
  },

  /** 产物分页：打开某条作业、签字。 */
  async mountJobs(root, refresh, signal, reviewPending) {
    const draft = batchFor(!!reviewPending);
    const {picked} = draft;
    let issues;
    let pending = 0;
    let signing = false;
    let batchSigning = false;
    const saving = () => pending || signing || batchSigning;
    const owner = store.user;
    const project = store.currentId;
    // 旧页面仍在展示时，允许用户改选本项目的导航目标，写操作仍须等切项目结束。
    const samePage = () => !signal.aborted && store.user === owner && project === store.currentId;
    const current = () => samePage() && !store.switchingProject;
    const desktop = !!root.querySelector('.rv-desk');
    // 只补充当前集的分镜信息。审核和签字始终使用原作业与版本，不等待读取摘要。
    const episode = store.currentEpisodeId;
    const generation = store.contextGeneration;
    // 切集写回前旧队列仍然可见。打开核对框和真正提交时都要核对挂载上下文。
    const maySign = () => current() && !store.pendingEpisodeWrite && episode === store.currentEpisodeId &&
      generation === store.contextGeneration && store.can('review:sign');
    const identities = root.querySelectorAll(`.finish-identity[data-episode-key="${episode}"]:not([data-shot-key=""])`);
    if (episode && identities.length && store.can('doc:read')) {
      api.shots(episode, { signal }).then(shots => {
        if (!current() || generation !== store.contextGeneration || episode !== store.currentEpisodeId || !store.can('doc:read')) return;
        const byId = new Map(shots.filter(s => s.episode_id === episode).map(s => [s.id, s]));
        // 所有可见的同集镜头都可查摘要。长清单只在参考图接近视口时才创建图片。
        const images = identities.length > 96 && window.IntersectionObserver ? new IntersectionObserver(entries=>{
          for (const {target,isIntersecting} of entries) {
            if (!isIntersecting) continue;
            images.unobserve(target);
            if (current() && target.isConnected && generation===store.contextGeneration
                && episode===store.currentEpisodeId && store.can('doc:read'))
              takeFrame(target, {url:target.dataset.src}, '分镜首帧参考');
          }
        }, {rootMargin:'350px'}) : null;
        if (images) signal.addEventListener('abort',()=>images.disconnect(),{once:true});
        for (const node of identities) {
          const shot = byId.get(Number(node.dataset.shotKey));
          if (!shot || shot.seq !== Number(node.dataset.seq) || !node.isConnected) continue;
          const subject = document.createElement('strong');
          subject.textContent = shot.summary;
          subject.title = shot.summary;
          node.querySelector('div').prepend(subject);
          const url = frameUrl(shot.first_frame_image, true);
          if (!url) continue;
          const ref = document.createElement('span');
          ref.className = 'finish-reference';
          ref.textContent = '首帧参考';
          node.prepend(ref);
          if (images) {
            ref.dataset.src = url;
            images.observe(ref);
          } else takeFrame(ref, {url}, '分镜首帧参考');
        }
      }, () => {}); // 无分镜权限或读取失败时保留服务端队列原始标识。
    }
    const slot = root.querySelector('[data-rq-tools]');
    const batchBar = slot?.content.firstElementChild;
    if (picked.size && batchBar) slot.after(batchBar);
    const collapse = !desktop && bindSelectionTools(batchBar, root.querySelector('[data-records=jobs]'), '[data-pick]', signal);
    const batchRerender = draft.refresh;
    draft.refresh = null;
    const receipt = root.querySelector('.selection-receipt');
    receipt?.querySelector('[data-close-receipt]').addEventListener('click', () => receipt.remove());
    batchBar?.querySelector('#batch-review-note').addEventListener('input', event => {
      if (maySign()) draft.note = event.target.value;
    });
    const queue = reviewQueue;
    const updateQueue = bindReviewRail(root,queue,picked,openJobId,jobBadge);
    // 连续警告堆在屏顶会遮住批签按钮。就地说明原因，保留当前预览与选择。
    function warnSelection(text) {
      const feedback = root.querySelector('[data-rq-feedback]');
      if (!feedback) return;
      feedback.textContent = text;
      feedback.hidden = false;
    }
    const work = root.querySelector('#review-issue-work');
    const openWork = (issueId) => openIssueWork(root, { episodeId: Number(work?.dataset.episode), issueId, signal,
      onChange: (id,next) => {
        if (id === openJobId) issues?.reload?.();
        const other = queue.find(q=>q.job_id===id);
        if (other && next?.base_version===other.base_version) updateQueue?.(other,next.items);
      } });
    work?.addEventListener('click', () => {
      root.querySelector('[data-issue-screen] video')?.pause();
      openWork();
    });
    root.addEventListener('click', event => {
      if ((saving() || issues?.hasDraft()) &&
          event.target.closest('[data-review-all],[data-pick],[data-rq-mark],[data-batch],[data-open-job],[data-goto-shot],[data-rq-hop],[data-rq-job],[data-rq-shot],[data-rq-retry],[data-return-composition],[data-go-delivery],[data-jsign],#review-issue-work')) {
        if (slot?.hasAttribute('data-rq-verifying')) warnSelection('正在核对待签范围，请稍候。');
        else window.dispatchEvent(new CustomEvent('app:toast', {detail:{kind:'warn',text:saving()?'正在保存，请稍候。':'请先保存或取消当前批注。'}}));
        event.preventDefault();
        event.stopPropagation();
      }
    }, {capture:true,signal});
    function syncSelection() {
      receipt?.remove();
      batchBar.querySelector('[data-selection-error]')?.remove();
      if (collapse) collapse();
      if (!picked.size) draft.note = '';
      batchBar.querySelector('#batch-review-note').value = draft.note;
      batchBar.querySelector('.chip').textContent = `已选 ${picked.size} 条`;
      if (picked.size && !batchBar.isConnected) slot.after(batchBar);
      if (!picked.size) batchBar.remove();
      updateQueue?.sync();
    }
    async function addSelection(rows, group) {
      if (!batchBar || !rows.length || saving() || issues?.hasDraft() || !maySign()) return;
      const next = new Map(picked);
      for (const row of rows) next.set(row.job_id, {
        version: row.base_version, shot: row.shot_id, episode: row.episode_id, pendingOnly: group,
      });
      if (next.size>REVIEW_BATCH_LIMIT) return warnSelection('每批最多 50 条，请先处理或取消部分勾选。');
      // 一次增选只回读一次，沿用原来的版本检验，不重挂播放器或重置批注时间。
      batchSigning = true;
      slot.dataset.rqVerifying = '';
      try {
        const fresh = await api.jobReviews(project,{signal});
        if (!maySign() || !slot.isConnected || issues?.hasDraft()) return;
        if (group) {
          const visible = updateQueue.candidates();
          if (visible.length!==rows.length || rows.some((row,i)=>row!==visible[i]))
            return warnSelection('当前待签范围已变化，请核对后重新勾选。');
        }
        if (checkSelection(reviewPending ? fresh.filter(q=>q.map_pending) : fresh, next, draft)) {
          draft.refresh = {detail:openJobId,changed:true};
          return refresh();
        }
        syncSelection();
      } catch (error) {
        if (maySign()) warnSelection('未能核对作业版本，本次未增选。请刷新后重试。');
      } finally {
        delete slot.dataset.rqVerifying;
        batchSigning = false;
      }
    }
    root.querySelector('[data-rq-mark]')?.addEventListener('click',()=>addSelection(updateQueue.candidates(), true),{signal});
    root.addEventListener('change', event => {
      const box = event.target.closest('[data-pick]');
      if (!box) return;
      const id = Number(box.dataset.pick);
      const checked = box.checked;
      box.checked = picked.has(id);
      if (!batchBar || saving() || !maySign() || issues?.hasDraft()) return;
      if (!checked) {
        picked.delete(id);
        return syncSelection();
      }
      const row = queue.find(q=>q.job_id===id && q.base_version && q.base_version===box.dataset.version);
      if (row) addSelection([row], false);
    }, {signal});
    batchBar?.querySelectorAll('[data-batch]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (saving() || !maySign()) return;
        const action = btn.dataset.batch;
        if (action === 'clear') {
          picked.clear();
          return syncSelection();
        }
        const items = [...picked].map(([job_id, item]) => ({
          job_id, base_version: item.version, ...(item.pendingOnly ? { pending_only: true } : {}),
        }));
        if (!items.length || items.length>REVIEW_BATCH_LIMIT || !btn.isConnected) return;
        const scope = updateQueue?.selection();
        if (!scope || scope.matched.length + scope.outside.length !== items.length) {
          return warnSelection('待签范围已变化，请刷新后重新核对。');
        }
        const note = batchBar.querySelector('#batch-review-note').value;
        if (scope.outside.length) {
          batchSigning = true;
          let choice;
          try {
            choice = await confirmBatchScope(scope, action, note, signal);
          } finally {
            batchSigning = false;
          }
          if (!maySign() || !btn.isConnected || choice === 'cancel') return;
          if (scope !== updateQueue.selection() ||
              issues?.hasDraft() || saving() || note !== batchBar.querySelector('#batch-review-note').value) {
            return warnSelection('待签范围或备注已变化，请重新核对。');
          }
          if (choice === 'only' && scope.matched.length) {
            for (const row of scope.outside) picked.delete(row.job_id);
            draft.note = '';
            syncSelection();
            const toggle = batchBar.querySelector('.selection-toggle');
            (toggle?.offsetWidth ? toggle : batchBar.querySelector('#batch-review-note')).focus({preventScroll:true});
            return;
          }
          if (choice !== 'all') return;
        }
        batchSigning = true;
        const batchControls = root.querySelectorAll('[data-batch], [data-pick], #batch-review-note, .selection-toggle, .selection-jump');
        const enabled = [...batchControls].filter(el => !el.disabled);
        enabled.forEach(el => { el.disabled = true; });
        let out = null, err = null;
        try {
          out = await api.jobReviewBatch({ items, decision: action, note });
          if (!completeBatchReceipt(out, items, action)) {
            err = new Error('签字回执不完整，请先核对作业结果，避免重复提交。');
            err.outcomeUnknown = true;
          }
        } catch (e) { err = e; }
        finally {
          batchSigning = false;
          enabled.forEach(el => { el.disabled = false; });
        }
        if (!maySign() || !btn.isConnected) return;
        if (err) {
          const fields = batchBar.querySelector('.selection-fields');
          fields.querySelector('[data-selection-error]')?.remove();
          fields.insertAdjacentHTML('afterbegin',
            `<div role="alert" data-selection-error>${errorBox(err.outcomeUnknown || err.verifyResult ? '批量签字结果待确认' : '批量签字未完成', err, false)}</div>`);
          fields.scrollTop = 0;
          return;
        }
        draft.refresh = { detail: openJobId, response: out };
        picked.clear();
        draft.note = '';
        refresh();
      });
    });
    const returnContext = takeReviewReturn();
    const resumeWork = returnContext?.origin === 'issue' && returnContext.projectId === store.currentId
      && returnContext.episodeId === store.currentEpisodeId;
    if (resumeWork && work && Number(work.dataset.episode) === returnContext.episodeId) openWork(returnContext.issueId);
    if (!resumeWork && !returnContext?.origin && !returnContext?.compositionJobId && returnContext?.projectId === store.currentId) {
      requestAnimationFrame(() => {
        const button = root.querySelector(`[data-review-version="${returnContext.jobId}"]`);
        if (button) {
          button.focus({ preventScroll: true });
          root.scrollTop = returnContext.innerTop;
          window.scrollTo(0, returnContext.scrollY);
        }
      });
    }
    const detail = root.querySelector('#job-review-detail');
    const jobId = openJobId;
    let rev = null;
    let target;
    root.addEventListener('click', event => {
      const btn = event.target.closest('[data-goto-shot],[data-open-job],[data-rq-hop],[data-rq-job],[data-rq-shot]');
      if (!btn || !samePage()) return;
      if (btn.matches('[data-rq-shot],[data-rq-job]')) {
        if (!target || !detail?.contains(btn)) return;
        const index = reviewMediaIndex(target);
        const player = detail.querySelector('[data-issue-screen] video');
        const context = {origin:'review-detail',jobId,projectId:project,episode:rev.episode_id,shot:rev.shot_id,
          version:rev.base_version,artifactChoice:index<0 ? null :
            {jobId,version:rev.base_version,index,time:player?.currentTime || 0}};
        player?.pause();
        if (btn.hasAttribute('data-rq-job')) {
          gotoEntry({module:'generate',project_id:project,job_id:jobId,
            onEnter:()=>{ localPosition('reviewSource').context=context; }});
        } else {
          gotoEntry({module:'shot',project_id:project,shot_id:rev.shot_id,episode_id:rev.episode_id,
            job_id:jobId,focus:'review',reviewReturn:context,strictChoice:true});
        }
      } else if (btn.hasAttribute('data-goto-shot')) {
        gotoEntry({ module: 'shot', sub: 0, shot_id: Number(btn.dataset.gotoShot),
                    episode_id: btn.dataset.ep ? Number(btn.dataset.ep) : null,
                    job_id: Number(btn.dataset.reviewVersion),
                    reviewReturn: { jobId: Number(btn.dataset.reviewVersion),
                      projectId: store.currentId, scrollY: window.scrollY, innerTop: root.scrollTop } });
      } else {
        gotoEntry({ module: 'review', sub: 1, job_id: Number(btn.dataset.openJob || btn.dataset.rqHop), reviewPending });
      }
    }, {signal});
    if (!detail || !jobId) return;

    let cl = null;
    let comp = null;
    let compError = false;
    const resumeDetail = returnContext?.origin === 'review-detail';
    let err = null;
    try {
      rev = await api.jobReview(jobId, { signal });
      if (rev.job_id !== jobId || rev.project_id !== store.currentId) throw new Error('作业与当前项目不符，请从本项目选择。');
      target = reviewSelection(rev, returnContext?.artifactChoice || selectedFile);
      const file = returnContext?.artifactChoice;
      if (resumeDetail && (returnContext.jobId !== jobId || returnContext.projectId !== project
          || returnContext.version !== rev.base_version || returnContext.episode !== rev.episode_id
          || returnContext.shot !== rev.shot_id || (file && !matchesMediaChoice(target,file)))) {
        throw new Error('返回时原审核文件已变化，请重新打开作业核对。');
      }
      if (returnContext?.fromDesktop && (returnContext.projectId !== project || returnContext.episode !== rev.episode_id || returnContext.shot !== rev.shot_id
          || !matchesVideoChoice(target, file))) throw new Error('原审核文件已变化，请回到分镜重新核对。');
      [cl, comp] = await Promise.all([
        target.anchor ? reviewChecklist(target, signal).catch(() => null) : null,
        compositionOf(rev, signal).catch(() => { compError=true; return null; }),
      ]);
    } catch (e) { err = e; }
    // 详情是异步读的：读回来时人可能已经切走或换了项目，节点不在页面上就别写了
    if (!detail.isConnected || !current()) return;
    if (err) {
      detail.innerHTML = `<div class="card-body">${errorBox('产物审核', err)}</div>`;
      // 这颗「重试」得接上（2026-11-10 自查修的真 bug）。`errorBox` 默认画
      // **可点**的 `[data-retry]`，全站没有容器级委托（逐文件普查确认），
      // 而这里写在 `detail` 里面，mount 顶层绑不到它——节点是刚换上的。
      // 用传进来的 `refresh`，与这一屏其它交互同一个出口（它派 `app:refresh`，
      // 重画的是整页：这一条的详情连同列表一起重读）。
      detail.querySelectorAll('[data-retry]').forEach((btn) =>
        btn.addEventListener('click', refresh));
      return;
    }
    if (!rev.reviewable) {
      detail.innerHTML = `<div class="card-head"><h2>作业 #${rev.job_id}</h2>
        <span class="sub">${escapeHtml(rev.status_label)}</span></div>
        <div class="card-body"><div class="bar bad">${escapeHtml(rev.reason)}</div></div>`;
      return;
    }

    const canSign = store.can('review:sign') && rev.can_sign;
    const finalCut = isCompositionReview(rev);
    const showStage = desktop || ['image','video'].includes(target.capability);
    const split = showStage || finalCut || target.multi;
    const noteKey = anchor => `${rev.project_id}.${rev.job_id}.${rev.base_version}.${anchor}`;
    const noteValue = anchor => escapeHtml(fileNotes.get(noteKey(anchor)) || '');
    const index = reviewMediaIndex(target);
    if (index >= 0) selectedFile = {jobId, version:rev.base_version, index};
    const checklist = value => value
      ? checklistHtml(value, { compact: split, review: showStage })
      : '<p class="hint">暂时无法核对清单。<button type="button" class="btn xs" data-check-retry>重试</button></p>';
    const signs = new Map(rev.signatures.map((s) => [s.anchor, s]));
    const arts = rev.artifacts.map((a, i) => {
      const anchor = `artifact:${i}`;
      const signed = signs.get(anchor);
      const media = target.multi && target.files.find(f => f.index === i && f.available);
      return `<div class="rev-finding">
        <div class="row u-between u-gap-8">
          <div>第 ${i + 1} 件 <span class="chip ${a.exists ? 'plain' : 'red'}">${a.exists ? '在' : '已不在'}</span>
            <span class="mono t-dim">${escapeHtml(a.path)}</span>
            <span class="t-desc">${a.size} 字节</span></div>
          ${signed ? `<span class="chip ${DECISION_TONE[signed.decision] || 'gray'}">
            ${escapeHtml(signed.decision_label)} · ${escapeHtml(signed.signed_by_name)}</span>`
            : '<span class="chip gray">未签</span>'}
        </div>
        ${media ? (target.itemIndex === i ? '<span class="chip blue">正在核对</span>'
          : `<button class="btn xs" data-switch-review="${i}">查看第 ${i + 1} 件</button>`) : canSign ? `<div class="row u-gap-6 u-mt-6">
          <input class="ctl rq-item-note" maxlength="500" data-item-note="${anchor}" aria-label="第 ${i+1} 件签字备注" placeholder="此件备注（可空）" value="${noteValue(anchor)}">
          <button class="btn sm" data-jsign="approved" data-anchor="${anchor}">通过</button>
          <button class="btn sm" data-jsign="returned" data-anchor="${anchor}">退回</button>
          <button class="btn sm danger" data-jsign="rejected" data-anchor="${anchor}">驳回</button>
        </div>` : ''}
        ${signed?.note ? `<p class="t-desc">备注：${escapeHtml(signed.note)}</p>` : ''}
      </div>`;
    }).join('');
    const whole = signs.get('artifact');

    const summary = comp
      ? `第 ${comp.episode_seq} 集 · ${compositionPurpose(comp)} v${comp.version}`
      : `作业 #${rev.job_id} · ${escapeHtml(rev.capability_label)}`;
    const findings = `<div class="rev-list">${arts}</div>`;
    const selectedActions = target.multi && target.anchor ? `
        <strong>第 ${target.itemIndex + 1} 件 · 单件签字</strong>
        <p class="hint">人工清单由同一作业共用。请核对当前画面，只保留一件通过。</p>
        ${target.sign?.note ? `<p class="hint">${escapeHtml(target.sign.note)}</p>` : ''}
        ${canSign ? `<div class="cr-sign u-gap-6 u-mt-8">
          <input id="job-review-note" class="ctl" maxlength="500" aria-label="单件签字备注" placeholder="单件签字备注（可空）" value="${noteValue(target.anchor)}">
          <button class="btn sm primary" data-jsign="approved" data-anchor="${target.anchor}">此件通过</button>
          <button class="btn sm" data-jsign="returned" data-anchor="${target.anchor}">退回</button>
          <button class="btn sm danger" data-jsign="rejected" data-anchor="${target.anchor}">驳回</button>
        </div>` : ''}` : '';
    const signPanel = `<div class="rev-doc-sign">
        ${selectedActions}
        ${target.multi ? '<div data-review-checks>' + (target.anchor ? checklist(cl) : '<p class="hint">选好文件后，可核对画面和签字。</p>') + '</div>' : ''}
        <span class="modal-label">整条作业签字</span>
        ${target.multi ? '<p class="hint">整条通过后仍需单独通过一件媒体，才能取片。</p>' : ''}
        ${whole ? `<span class="chip ${DECISION_TONE[whole.decision] || 'gray'}">
          ${escapeHtml(whole.decision_label)} · ${escapeHtml(whole.signed_by_name)}</span>` : ''}
        ${whole?.note ? `<p class="hint">${escapeHtml(whole.note)}</p>` : ''}
        ${target.multi ? '' : `<div data-review-checks>${checklist(cl)}</div>`}
        ${canSign ? `<div class="cr-sign row u-gap-6 u-mt-8">
          <input id="${target.multi ? 'job-whole-note' : 'job-review-note'}" class="ctl u-maxw-360" maxlength="500"
                  aria-label="整条签字备注" placeholder="整条签字备注（可空）" value="${noteValue('artifact')}">
          <button class="btn sm primary" data-jsign="approved" data-anchor="artifact">整条通过</button>
          <button class="btn sm" data-jsign="returned" data-anchor="artifact">退回</button>
          <button class="btn sm danger" data-jsign="rejected" data-anchor="artifact">驳回</button>
        </div>` : ''}
      </div>`;
    detail.innerHTML = `
      <div class="card-head cr-head">
        <div class="rq-title"><span>${escapeHtml(reviewWhere(rev))}</span><h2>${summary}</h2></div>
        <span class="sub">${comp ? `作业 #${rev.job_id} · ` : ''}${escapeHtml(rev.provider_code)} / ${escapeHtml(rev.model_code)} ·
          ${escapeHtml(rev.finished_at || '')} · 版本 ${escapeHtml(rev.base_version.slice(0, 10))}…</span>
        ${jobBadge(rev)}
        <div class="right rq-links">
          ${reviewWallButton(target)}
          ${rev.shot_id && store.can('project:read') ? '<button type="button" class="btn sm" data-rq-shot>镜头工作台</button>' : ''}
          ${store.can('job:read') ? '<button type="button" class="btn sm" data-rq-job>生成任务</button>' : ''}
          ${reviewNavigator()}
        </div>
      </div>
      <div class="card-body">
        ${compError ? '<div class="bar warn" role="alert">成片来源读取失败。<button class="btn sm" data-rq-retry>重新读取</button></div>' : ''}
        ${mediaNotice(target)}
        ${comp ? compositionActions(comp, rev, { reviewing: true }) : ''}
        ${showStage ? reviewStage(target,queue,{signPanel,findings,canSign}) : split ? `<div class="cr-layout"><div class="cr-preview">
            ${mediaPicker(target)}
            ${target.anchor ? `<div data-issue-screen>${artifactPreview(target, true)}</div>
            ${issuePanelHtml(target)}` : ''}
            <details><summary>产物明细与单件签字 · ${rev.artifacts.length} 件</summary>${findings}</details>
          </div>${signPanel}</div>`
          : `<p class="modal-meta">已签 ${rev.counts.approved || 0} 通过 /
              ${rev.counts.returned || 0} 退回 / ${rev.counts.rejected || 0} 驳回 ·
              产物 ${rev.artifacts.length} 件</p>
            ${issuePanelHtml(rev, { preview: true })}${findings}${signPanel}`}
      </div>`;
    updateQueue?.sync();
    detail.querySelector('[data-rq-retry]')?.addEventListener('click',()=>{
      if (saving() || issues?.hasDraft() || !current()) return;
      if (['cut-handoff','delivery-time'].includes(returnContext?.origin)) {
        gotoEntry({module:'review',sub:1,job_id:jobId,reviewReturn:returnContext,reviewPending});
      } else refresh();
    });
    const initialId = returnContext?.origin === 'issue-location' && returnContext.jobId === rev.job_id
        && returnContext.projectId === store.currentId ? returnContext.issueId : null;
    issues = showStage ? bindReviewStage(detail,target,queue,{signal,initialId,updateQueue,canSign})
      : bindReviewIssues(detail, target, {signal,initialId});
    if (comp) bindCompositionActions(detail, comp, { signal, review: rev, issues,
      player: detail.querySelector('[data-issue-screen] video'),
      resume: returnContext?.projectId === store.currentId ? returnContext : null });
    if (['cut-handoff','delivery-time'].includes(returnContext?.origin)) {
      detail.scrollIntoView({block:'start'});
    } else if (returnContext?.fromDesktop || resumeDetail) {
      const player = detail.querySelector('[data-issue-screen] video');
      if (player && returnContext.artifactChoice) seekMedia(player, returnContext.artifactChoice.time, signal);
      (player || detail).scrollIntoView({ block: 'center' });
    } else if (!desktop && split && !returnContext && batchRerender?.detail !== jobId) detail.scrollIntoView({ block: 'start' });

    // 勾清单只更新这一小块。短时间内点多项时按点击顺序写入，最后一次回执再恢复签字。
    const checks = detail.querySelector('[data-review-checks]');
    const active = () => current() && detail.isConnected && store.currentId === rev.project_id;
    let saves = Promise.resolve();
    bindReviewWall(detail,target,{signal,current:active,busy:()=>signing||pending||batchSigning||issues?.hasDraft()});
    const filePicker = detail.querySelector('[data-review-file]');
    const changeFile = index => {
      if (!active()) return;
      if (saving() || issues?.hasDraft()) {
        filePicker.value = target.itemIndex ?? '';
        filePicker.dispatchEvent(new Event('input'));
        const text = saving() ? '正在保存，请稍候。' : '请先保存或取消当前批注。';
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text, kind: 'warn' } }));
        return;
      }
      selectedFile = { jobId, version: rev.base_version, index };
      detail.inert = true;
      refresh();
    };
    filePicker?.addEventListener('change', () => changeFile(Number(filePicker.value)));
    detail.querySelectorAll('[data-switch-review]').forEach(btn =>
      btn.addEventListener('click', () => changeFile(Number(btn.dataset.switchReview))));
    const syncExplanations = bindChecklistNotes(checks, signal);
    const jump = detail.querySelector('[data-rv-to-check]');
    const updateApproval = () => {
      if (jump) {
        const action = cl?.missing?.length ? '定位未看' : '核对';
        jump.textContent = cl?.missing ? `${action} ↓ · 还剩 ${cl.missing.length} 项` : '核对 ↓';
      }
      if (!canSign || !store.can('review:sign')) for (const btn of checks.querySelectorAll('[data-check]')) btn.disabled=true;
      for (const button of detail.querySelectorAll('[data-jsign=approved]')) {
        button.disabled = Boolean(!store.can('review:sign') || pending || signing || !cl?.can_approve);
        button.title = cl?.hint || '请先读取清单';
      }
    };
    updateApproval();
    checks.addEventListener('click', event => {
      const btn = event.target.closest('[data-check], [data-check-retry]');
      if (!btn || batchSigning || signing || !active() || (btn.hasAttribute('data-check') && (!canSign || !maySign()))) return;
      const { check, state } = btn.dataset;
      pending++;
      updateApproval();
      checks.setAttribute('aria-busy', 'true');
      saves = saves.then(async () => {
        try {
          if (!active() || (check && !maySign())) return;
          const ok = await run('记录清单', async () => {
            cl = await reviewChecklist(target, signal, check, state);
          }, { btn });
          if (!ok) cl = null;
        } finally {
          if (!--pending) {
            checks.removeAttribute('aria-busy');
            updateApproval();
          }
        }
        if (pending || !active()) return;
        const focus = checks.contains(document.activeElement) || document.activeElement === document.body;
        const expanded = checks.querySelector('details')?.open;
        checks.innerHTML = checklist(cl);
        syncExplanations();
        if (expanded && checks.querySelector('details')) checks.querySelector('details').open = true;
        updateApproval();
        if (focus) [...checks.querySelectorAll('[data-check]')]
          .find(b => b.dataset.check === check && b.dataset.state === state)?.focus({ preventScroll: true });
      });
    });
    const noteFields = new Map();
    for (const field of detail.querySelectorAll('#job-review-note,#job-whole-note,[data-item-note]')) {
      const anchor = field.dataset.itemNote || (target.multi && field.id==='job-review-note' ? target.anchor : 'artifact');
      noteFields.set(anchor,field);
      field.addEventListener('input', () => {
        if (!active() || !maySign()) return;
        if (field.value) fileNotes.set(noteKey(anchor),field.value);
        else fileNotes.delete(noteKey(anchor));
      });
    }
    detail.querySelectorAll('[data-jsign]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (saving() || !active() || !canSign || !maySign() || btn.disabled
            || (btn.dataset.jsign === 'approved' && !cl?.can_approve)) return;
        signing = true;
        const wholeJob = target.multi && btn.dataset.anchor === 'artifact';
        const body = {
          anchor: btn.dataset.anchor, decision: btn.dataset.jsign,
          note: noteFields.get(btn.dataset.anchor)?.value || '',
          base_version: rev.base_version,
        };
        const ok = await run('签字', async () => {
          if (wholeJob && body.decision === 'approved') {
            const all = await reviewChecklist(rev, signal);
            if (!all.can_approve) throw new Error(all.hint || '整条清单尚未核对完毕');
            if (!active() || !maySign()) throw new Error('审核权限或页面已变化，请重新核对。');
          }
          await api.jobReviewSign(jobId, body);
        }, { btn });
        signing = false;
        const key = noteKey(body.anchor);
        if (ok && store.user === owner && fileNotes.get(key) === body.note) fileNotes.delete(key);
        if (ok && active()) {
          // 操作可能解除了冲突或改变唯一通过件，交回服务端重新判定媒体。
          selectedFile = null;
          refresh();
        }
      });
    });
  },
};
