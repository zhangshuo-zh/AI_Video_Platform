import { preparation } from '../workspace/preparation.js';
import { bindReviewRail, needsSign, preferredJob, reviewDesk } from '../workspace/review-desk.js';
import { bindReviewStage, reviewStage } from '../workspace/review-stage.js';
import { sectionTabs } from '../ui/section-tabs.js';
import { seekMedia } from '../media-playback.js';
import { artifactPreview, matchesVideoChoice, mediaLabel, mediaNotice, mediaPicker, reviewChecklist, reviewSelection } from '../review-media.js';
import { bindCompositionActions, compositionActions, compositionOf, isCompositionReview,
  signatureBadge, wholeSignature } from '../composition-review.js';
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
import { bindSubChips, emptyBox, escapeHtml, errorBox, run, skeleton, subChipRow } from '../util.js';
import { checklistHtml } from './review-checklist.js';
import { bindActions, renderActions } from './review-actions.js';
import { DECISION_TONE } from '../validation.js';

let openDocId = null;
// 批量签字的选中集：只活在这一页，换项目就清空——
// 选中的是「这一屏的这几条」，不是一次跨页的授权
let picked = new Map();
let openJobId = null;
let reviewQueue = [];
let signNote = '';
let jobNote = '';
let selectedFile = null;
const fileNotes = new Map();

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
  0: '校验器 gate + 人工签字',
  1: '关键帧、镜头视频与成片验收',
  // 第三栏的标题把"签字只在这里落"这件事写在了名字里：
  // 智能体中心只显示状态，要签就得来这里
  2: '智能体要执行的动作，批准与驳回只在这一栏落笔',
};
const TABS = ['文档审核', '产物审核', '动作审批'];

export default {
  subIndex: 0,

  async render() {
    const project = store.current;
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
    if (tab === 1) return `<section class="view on">${head}${await this.renderJobs(project)}</section>`;
    if (tab === 2) {
      return `<section class="view on">${head}${await renderActions(project)}</section>`;
    }
    let queue = [];
    let err = null;
    try { queue = await api.reviewQueue(project.id); } catch (e) { err = e; }
    const linkedDoc = /^doc-(\d+)$/.exec(getParam('review') || '');
    if (linkedDoc && openDocId !== Number(linkedDoc[1])) {
      openDocId = Number(linkedDoc[1]);
      signNote = '';
    }
    if (openDocId && !queue.some((q) => q.doc_id === openDocId)) openDocId = null;
    const canSign = store.can('review:sign');

    const rows = queue.map((q) => {
      const [label, tone] = GATE_LABEL[q.gate_status] || [q.gate_status, 'gray'];
      return `<tr data-review-doc="${q.doc_id}" class="${q.doc_id === openDocId ? 'sel' : ''}">
        <td><b>${escapeHtml(q.doc_title)}</b>
          <span class="t-desc">${escapeHtml(q.kind_label)}${q.episode_title ? ' · ' + escapeHtml(q.episode_title) : ' · 全项目共用'}</span></td>
        <td><span class="chip ${tone}">${escapeHtml(q.gate_status_label)}</span>
          ${q.stale ? '<span class="t-desc">正文改过，报告作废</span>' : ''}</td>
        <td class="num">${q.findings ? `${q.findings} 条` : '—'}</td>
        <td><span class="t-bad">${q.errors}</span> / <span class="t-warn">${q.warnings}</span></td>
        <td class="num">${q.signed}</td>
        <td class="r">${canSign && q.gate_status !== 'none'
          ? `<button class="btn sm" data-rerun="${q.doc_id}">重跑</button>` : ''}
          <button class="btn sm primary" data-open-review="${q.doc_id}">查看</button></td>
      </tr>`;
    }).join('');

    return `<section class="view on">
      ${head}
      ${err ? `<div class="card"><div class="bar bad">读不到审核队列：${escapeHtml(err.message)}</div></div>` : ''}
      <div class="card">
        <div class="card-head"><h2>审核队列</h2>
          <span class="sub">报告绑定正文版本；正文一改，旧报告与旧签字都不算新版本</span></div>
        ${queue.length ? `<div class="table-wrap"><table>
          <thead><tr><th>文档</th><th>最新校验</th><th>问题</th><th>错误 / 警告</th>
            <th class="r">已签</th><th class="r"></th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>` : emptyBox('还没有可审的文档',
          '<p>小说／剧本建好并写出正文后，就会出现在这里。</p>')}
      </div>
      ${openDocId ? '<div id="review-detail" class="card mt-card" ><div class="card-body">' + skeleton(3, 'text') + '</div></div>' : ''}
      ${canSign ? '' : '<p class="hint">你只有查看权限；签字需要 review:sign。</p>'}
    </section>`;
  },

  /**
   * 产物审核：项目里已成功的图像／视频作业，一条一行。
   * 指标全部来自服务端（产物清单、签字计数、是否失配），前端不自己算。
   */
  async renderJobs(project) {
    let queue = [];
    let err = null;
    try { queue = await api.jobReviews(project.id); } catch (e) { err = e; }
    const desktop = preparation();
    reviewQueue = desktop ? queue : [];
    const linkedJobId = Number(getParam('review')) || (desktop && preferredJob(queue)) || null;
    if (openJobId !== linkedJobId) {
      jobNote = '';
      selectedFile = null;
      fileNotes.clear();
    }
    openJobId = linkedJobId;
    // 选中的作业一不在这一屏就丢掉：批量签的是「这一批看得见的」，
    // 留着跨项目、跨筛选的幽灵条目会在下一次点「批量通过」时打到不该打的作业
    const pickedBefore = picked.size;
    picked = new Map(queue.filter(q => q.base_version && picked.get(q.job_id) === q.base_version)
      .map(q => [q.job_id, q.base_version]));
    const canSign = store.can('review:sign');
    const bulk = `${canSign && picked.size ? `<div class="row u-gap-8 u-my-8">
          <span class="chip plain">已选 ${picked.size} 条</span>
          <input id="batch-review-note" class="ctl u-maxw-360" maxlength="500" placeholder="本批签字备注（可空）" aria-label="本批签字备注">
          <button class="btn sm primary" data-batch="approved">批量通过</button>
          <button class="btn sm danger" data-batch="rejected">批量驳回</button>
          <button class="btn sm ghost" data-batch="clear">清空选择</button>
          <span class="t-desc">「批量通过」要求每一条的人工质量清单都看完；没看完的逐条退回并写明缺哪几项，
            不会把已看完的那几条偷偷签掉，也不会因为有一条不行就把整批撤回。</span>
        </div>` : ''}
        ${picked.size < pickedBefore ? '<p class="bar warn">清单或文件发生变化，已取消勾选受影响的作业，请重新核对。</p>' : ''}`;
    if (desktop && !err) return reviewDesk(queue,openJobId,bulk);
    const pending = queue.filter(needsSign).length;

    const rows = queue.map((q) => {
      const where = [q.episode_title, isCompositionReview(q) ? '成片' : '', q.shot_seq ? `镜 ${String(q.shot_seq).padStart(2, '0')}` : '']
        .filter(Boolean).join(' · ') || '未挂镜头';
      return `<tr class="${q.job_id === openJobId ? 'sel' : ''}">
        <td><b>#${q.job_id}</b>
          <span class="t-desc">${escapeHtml(where)}</span></td>
        <td><span class="chip plain">${escapeHtml(q.capability_label)}</span>
          <span class="t-desc">${escapeHtml(q.provider_code)} / ${escapeHtml(q.model_code)}</span></td>
        <td class="num">${q.artifacts.length}</td>
        <td>${jobBadge(q)}</td>
        <td class="num t-dim">${escapeHtml(q.finished_at || '—')}</td>
        <td class="r">${canSign ? `<input type="checkbox" class="ctl" data-pick="${q.job_id}" data-version="${escapeHtml(q.base_version)}"
               ${picked.has(q.job_id) ? 'checked' : ''}
               aria-label="选中作业 #${q.job_id} 准备批量签字">` : ''}</td>
        <td class="r">${q.shot_id ? `<button class="btn xs" data-goto-shot="${q.shot_id}" data-review-version="${q.job_id}"
               ${q.episode_id ? `data-ep="${q.episode_id}"` : ''}
               title="直接打开这一镜的生产工作台，看它的产物、参数与签字">去这一镜</button>` : ''}
          <button class="btn sm primary" data-open-job="${q.job_id}">查看</button></td>
      </tr>`;
    }).join('');

    return `
      ${err ? `<div class="card"><div class="bar bad">读不到产物审核队列：${escapeHtml(err.message)}</div></div>` : ''}
      <div class="card">
        <div class="card-head"><h2>产物审核队列</h2>
          <div class="right">${issueWorkButton(store.currentEpisodeId, 'review-issue-work')}<span class="chip plain">${queue.length} 条作业</span>
            <span class="chip ${pending ? 'amber' : 'green'}">${pending} 条待签</span></div></div>
        ${bulk}
        <p class="modal-meta">签字绑定当前文件内容。批量操作签整条作业，多个视频或关键帧请打开详情，单独通过其中一件。</p>
        ${queue.length ? `<div class="table-wrap"><table>
          <thead><tr><th>作业</th><th>能力 / 模型档</th><th class="r">产物</th>
            <th>结论</th><th class="r">完成时间</th><th class="r">批量</th><th class="r">操作</th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div>` : emptyBox('还没有可审的产物',
          `<p>关键帧或镜头视频跑成功之后会出现在这里。本机没有图像运行时时，
            这一栏会一直是空的——那是环境没配，不是页面坏了。</p>`)}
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
    bindSubChips(root, sub => gotoEntry({ module: 'review', sub,
      job_id: sub === 1 ? getParam('review') : undefined }));
    if (currentSubTab('review', TABS) === 1) return this.mountJobs(root, refresh, signal);
    if (currentSubTab('review', TABS) === 2) return bindActions(root, refresh);
    root.querySelectorAll('[data-open-review]').forEach((btn) => {
      btn.addEventListener('click', () => {
        signNote = '';
        gotoEntry({ module:'review', sub:0, param:'doc-' + Number(btn.dataset.openReview) });
      });
    });
    root.querySelectorAll('[data-rerun]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const id = Number(btn.dataset.rerun);
        const ok = await run('跑校验', () => api.runReviewGate(id));
        if (!ok) return;
        gotoEntry({ module:'review', sub:0, param:'doc-' + id });
      });
    });
    const detail = root.querySelector('#review-detail');
    if (!detail || !openDocId) return;

    // 这份报告是异步来的：连点两份文档、或者中间切了页，旧响应回来时
    // 既不能盖掉新打开那份的内容，也不能往已经离开文档的节点上写。
    const wantedDoc = openDocId;
    const stale = () => !detail.isConnected || openDocId !== wantedDoc;

    let gate = null;
    let err = null;
    try { gate = await api.reviewGate(wantedDoc); } catch (e) { err = e; }
    if (stale()) return;
    if (err) {
      detail.innerHTML = `<div class="card-body"><div class="bar bad">
        读不到报告：${escapeHtml(err.message)}</div></div>`;
      return;
    }
    // 第一次打开且还没有报告：给一个明确的入口，不逼人先去别处点
    if (!gate.id) {
      detail.innerHTML = `<div class="card-head"><h2>${escapeHtml(gate.doc_title)}</h2>
        <span class="sub">还没有校验报告</span></div>
        <div class="card-body">
          <p class="modal-meta">校验只跑三条确定性规则：占位词、超长句、没有收尾标点。
            不调模型、不花钱。</p>
          <p><button class="btn primary" id="review-first">跑第一遍校验</button></p>
        </div>`;
      detail.querySelector('#review-first')?.addEventListener('click', async () => {
        const ok = await run('跑校验', () => api.runReviewGate(openDocId));
        if (ok) refresh();
      });
      return;
    }

    const canSign = store.can('review:sign') && gate.can_sign;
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
          <button class="btn sm" id="review-rerun">重跑校验</button>
        </div>
      </div>
      <div class="card-body">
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
    detail.querySelector('#review-rerun')?.addEventListener('click', async () => {
      const ok = await run('跑校验', () => api.runReviewGate(openDocId));
      if (ok) refresh();
    });
    detail.querySelector('#review-note')?.addEventListener('input', (e) => {
      signNote = e.target.value;
    });
    detail.querySelectorAll('[data-sign]').forEach((btn) => {
      btn.addEventListener('click', async () => {
      const ok = await run('签字', () => api.reviewSign(wantedDoc, {
          base_version: gate.base_version,
          anchor: btn.dataset.anchor, decision: btn.dataset.sign,
          note: signNote,
        }), { btn: btn });
        if (ok) refresh();
      });
    });
  },

  /** 产物分页：打开某条作业、签字。 */
  async mountJobs(root, refresh, signal) {
    let issues;
    const desktop = !!root.querySelector('.rv-desk');
    const queue = reviewQueue;
    const updateQueue = bindReviewRail(root,queue,picked,openJobId,jobBadge);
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
      if (issues?.hasDraft() && event.target.closest('[data-pick],[data-batch],[data-open-job],[data-jsign]')) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, {capture:true,signal});
    root.addEventListener('change', event => {
      const box = event.target.closest('[data-pick]');
      if (!box) return;
      const id = Number(box.dataset.pick);
      if (box.checked) picked.set(id, box.dataset.version); else picked.delete(id);
      refresh();
    }, {signal});
    root.querySelectorAll('[data-batch]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const action = btn.dataset.batch;
        if (action === 'clear') { picked = new Map(); return refresh(); }
        const items = [...picked].map(([job_id, base_version]) => ({ job_id, base_version }));
        if (!items.length) return;
        btn.disabled = true;
        let out = null, err = null;
        try {
          const note = root.querySelector('#batch-review-note')?.value || '';
          out = await api.jobReviewBatch({ items, decision: action, note });
        } catch (e) { err = e; }
        btn.disabled = false;
        const bar = root.querySelector('#job-review-detail') || root.querySelector('.card');
        if (err) { if (bar) bar.insertAdjacentHTML('afterbegin', errorBox('批量签字', err, false)); return; }
        const refused = (out.results || []).filter((r) => !r.ok);
        if (bar) {
          bar.insertAdjacentHTML('afterbegin',
            `<div class="bar ${refused.length ? 'bad' : 'good'}">批量${out.decision === 'approved' ? '通过' : '驳回'}：`
            + `${out.signed} 条已签、${out.refused} 条未签。`
            + (refused.length ? `<ul class="t-desc">${refused.map((r) =>
                `<li>#${r.job_id}：${escapeHtml(r.reason)}</li>`).join('')}</ul>` : '')
            + '</div>');
        }
        picked = new Map();
        refresh();
      });
    });
    const returnContext = takeReviewReturn();
    const resumeWork = returnContext?.origin === 'issue' && returnContext.projectId === store.currentId
      && returnContext.episodeId === store.currentEpisodeId;
    if (resumeWork && work && Number(work.dataset.episode) === returnContext.episodeId) openWork(returnContext.issueId);
    if (!resumeWork && returnContext?.origin !== 'issue-location' && !returnContext?.compositionJobId && returnContext?.projectId === store.currentId) {
      requestAnimationFrame(() => {
        const button = root.querySelector(`[data-review-version="${returnContext.jobId}"]`);
        if (button) {
          button.focus({ preventScroll: true });
          root.scrollTop = returnContext.innerTop;
          window.scrollTo(0, returnContext.scrollY);
        }
      });
    }
    root.addEventListener('click', event => {
      const btn = event.target.closest('[data-goto-shot],[data-open-job]');
      if (!btn) return;
      if (btn.hasAttribute('data-goto-shot')) {
        gotoEntry({ module: 'shot', sub: 0, shot_id: Number(btn.dataset.gotoShot),
                    episode_id: btn.dataset.ep ? Number(btn.dataset.ep) : null,
                    job_id: Number(btn.dataset.reviewVersion),
                    reviewReturn: { jobId: Number(btn.dataset.reviewVersion),
                      projectId: store.currentId, scrollY: window.scrollY, innerTop: root.scrollTop } });
      } else {
        gotoEntry({ module: 'review', sub: 1, job_id: Number(btn.dataset.openJob),
          onEnter: () => { jobNote = ''; } });
      }
    }, {signal});
    const detail = root.querySelector('#job-review-detail');
    const jobId = openJobId;
    if (!detail || !jobId) return;

    let rev = null;
    let target;
    let cl = null;
    let comp = null;
    let err = null;
    try {
      rev = await api.jobReview(jobId, { signal });
      if (rev.job_id !== jobId || rev.project_id !== store.currentId) throw new Error('作业与当前项目不符，请从本项目选择。');
      target = reviewSelection(rev, returnContext?.artifactChoice || selectedFile);
      const file = returnContext?.artifactChoice;
      if (returnContext?.fromDesktop && (returnContext.episode !== rev.episode_id || returnContext.shot !== rev.shot_id
          || !matchesVideoChoice(target, file))) throw new Error('原审核文件已变化，请回到分镜重新核对。');
      [cl, comp] = await Promise.all([
        target.anchor ? reviewChecklist(target, signal).catch(() => null) : null,
        compositionOf(rev, signal).catch(() => null),
      ]);
    } catch (e) { err = e; }
    // 详情是异步读的：读回来时人可能已经切走或换了项目，节点不在页面上就别写了
    if (!detail.isConnected || signal.aborted) return;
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
    const split = desktop || finalCut || target.multi;
    const noteKey = `${rev.job_id}.${rev.base_version}.${target.anchor}`;
    if (target.multi) jobNote = fileNotes.get(noteKey) || '';
    const checklist = value => value
      ? checklistHtml(value, { compact: split })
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
          <input id="job-review-note" class="ctl" maxlength="500" placeholder="单件签字备注（可空）" value="${escapeHtml(jobNote)}">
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
                  placeholder="整条签字备注（可空）" value="${target.multi ? '' : escapeHtml(jobNote)}">
          <button class="btn sm primary" data-jsign="approved" data-anchor="artifact">整条通过</button>
          <button class="btn sm" data-jsign="returned" data-anchor="artifact">退回</button>
          <button class="btn sm danger" data-jsign="rejected" data-anchor="artifact">驳回</button>
        </div>` : ''}
      </div>`;
    detail.innerHTML = `
      <div class="card-head cr-head">
        <h2>${summary}</h2>
        <span class="sub">${comp ? `作业 #${rev.job_id} · ` : ''}${escapeHtml(rev.provider_code)} / ${escapeHtml(rev.model_code)} ·
          ${escapeHtml(rev.finished_at || '')} · 版本 ${escapeHtml(rev.base_version.slice(0, 10))}…</span>
        <div class="right">${jobBadge(rev)}</div>
      </div>
      <div class="card-body">
        ${mediaNotice(target)}
        ${comp ? compositionActions(comp, rev, { reviewing: true }) : ''}
        ${desktop ? reviewStage(target,queue,{signPanel,findings,canSign}) : split ? `<div class="cr-layout"><div class="cr-preview">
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
    const initialId = returnContext?.origin === 'issue-location' && returnContext.jobId === rev.job_id
        && returnContext.projectId === store.currentId ? returnContext.issueId : null;
    issues = desktop ? bindReviewStage(detail,target,queue,{signal,initialId,updateQueue,canSign})
      : bindReviewIssues(detail, target, {signal,initialId});
    if (comp) bindCompositionActions(detail, comp, { signal, review: rev, issues,
      player: detail.querySelector('[data-issue-screen] video'),
      resume: returnContext?.projectId === store.currentId ? returnContext : null });
    if (returnContext?.fromDesktop) {
      const player = detail.querySelector('video');
      seekMedia(player, returnContext.artifactChoice.time, signal);
      (player || detail).scrollIntoView({ block: 'center' });
    } else if (!desktop && split && !returnContext) detail.scrollIntoView({ block: 'start' });

    // 勾清单只更新这一小块。短时间内点多项时按点击顺序写入，最后一次回执再恢复签字。
    const checks = detail.querySelector('[data-review-checks]');
    const active = () => !signal.aborted && detail.isConnected && store.currentId === rev.project_id;
    let pending = 0;
    let saves = Promise.resolve();
    let signing = false;
    const filePicker = detail.querySelector('[data-review-file]');
    const changeFile = index => {
      if (!active()) return;
      if (signing || pending || issues?.hasDraft()) {
        filePicker.value = target.itemIndex ?? '';
        filePicker.dispatchEvent(new Event('input'));
        const text = pending || signing ? '正在保存，请稍候。' : '请先保存或取消当前批注。';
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
    const updateApproval = () => {
      if (!canSign) for (const btn of checks.querySelectorAll('[data-check]')) btn.disabled=true;
      for (const button of detail.querySelectorAll('[data-jsign=approved]')) {
        button.disabled = Boolean(pending || signing || !cl?.can_approve);
        button.title = cl?.hint || '请先读取清单';
      }
    };
    updateApproval();
    checks.addEventListener('click', event => {
      const btn = event.target.closest('[data-check], [data-check-retry]');
      if (!btn || signing || !active() || (!canSign && btn.hasAttribute('data-check'))) return;
      const { check, state } = btn.dataset;
      pending++;
      updateApproval();
      checks.setAttribute('aria-busy', 'true');
      saves = saves.then(async () => {
        if (!active()) return;
        const ok = await run('记录清单', async () => {
          cl = await reviewChecklist(target, signal, check, state);
        }, { btn });
        if (!ok) cl = null;
        if (--pending || !active()) return;
        const focus = checks.contains(document.activeElement) || document.activeElement === document.body;
        const expanded = checks.querySelector('details')?.open;
        checks.innerHTML = checklist(cl);
        if (expanded && checks.querySelector('details')) checks.querySelector('details').open = true;
        checks.removeAttribute('aria-busy');
        updateApproval();
        if (focus) [...checks.querySelectorAll('[data-check]')]
          .find(b => b.dataset.check === check && b.dataset.state === state)?.focus({ preventScroll: true });
      });
    });
    detail.querySelector('#job-review-note')?.addEventListener('input', (e) => {
      jobNote = e.target.value;
      if (target.multi) fileNotes.set(noteKey, jobNote);
    });
    detail.querySelectorAll('[data-jsign]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (pending || signing || !active()) return;
        signing = true;
        const wholeJob = target.multi && btn.dataset.anchor === 'artifact';
        const body = {
          anchor: btn.dataset.anchor, decision: btn.dataset.jsign,
          note: wholeJob ? detail.querySelector('#job-whole-note').value : jobNote,
          base_version: rev.base_version,
        };
        const ok = await run('签字', async () => {
          if (wholeJob && body.decision === 'approved') {
            const all = await reviewChecklist(rev, signal);
            if (!all.can_approve) throw new Error(all.hint || '整条清单尚未核对完毕');
            if (!active()) return;
          }
          await api.jobReviewSign(jobId, body);
        }, { btn });
        signing = false;
        if (ok && active()) {
          jobNote = '';
          if (target.anchor === btn.dataset.anchor) fileNotes.delete(noteKey);
          selectedFile = null;
          refresh();
        }
      });
    });
  },
};
