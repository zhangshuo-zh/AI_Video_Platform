/**
 * 产线中心（0026／阶段 C，v0.90）：单集生产的编排层。
 *
 * 三条边界写在这一页里，别的模块不替它做：
 *   * 只做编排：生成节点派成 Job，仍然由生成中心那一个队列与 worker 执行；
 *     这一页不显示成本账、不读日志、不自己算产物——那些是 Job 的事实。
 *   * 不写审核结论：审核节点只给出「去审核」的入口，签字仍在审核中心落。
 *   * 节点状态只读服务端：进度条与计数都来自 run.progress，页面不自己数。
 *
 * 模板规定必经步骤。桌面编排只在单次运行内选择镜头和追加等待边。
 */
import { checkpoint, eventHistory, bindNodeBrowser, nodeBrowser } from '../workspace/pipeline-progress.js';
import { shelf } from '../studio/memory.js';
import { pipelineLinks, fromPipeline, takePipelineRun, requestedPipelineRun, revealPipelineRun } from '../workspace/pipeline-links.js';
import { attemptFor } from '../studio/attempts.js';
import { textDraft, tabDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { pollWhileVisible } from '../ui/visible-poll.js';
import { sectionTabs } from '../ui/section-tabs.js';
import { isClosed, liveMap, mountRail, primaryRun, runRail, templateDesk } from '../workspace/pipeline-desk.js';
import { mountPipelineEditor, pipelineDialog } from '../workspace/pipeline-editor.js';
import { bindFlowMap, flowMap, revealMapSelection } from '../workspace/pipeline-map.js';
import { bindSeasonBoard, seasonBoard, setupSeasonPicker } from '../workspace/pipeline-season.js';
import { api } from '../api.js';
import { MODULES } from '../modules.js';
import { store, watchWorker } from '../store.js';
import { projectLabel } from '../project-label.js';
import { currentSubTab } from '../navstate.js';
import { openModelTarget } from '../workspace/model-links.js';
import { agoText, bindModalDismiss, bindSubChips, confirmDanger, errorBox, escapeHtml, formatMoney, run, subChipRow } from '../util.js';
import { publicStatus } from '../validation.js';
import { bindPreflightLinks, gotoEntry } from '../goto.js';
import { diagnosisHtml } from './diagnosis.js';

const TABS = MODULES.find(m => m.id === 'pipeline').subs;
// 与后端 pipeline.RUN_STATUS_LABELS／NODE_STATUS_LABELS 同一套词，这里只决定颜色
const RUN_TONE = {
  running: 'blue', waiting_review: 'amber', attention: 'amber', paused: 'amber',
  cancelled: 'gray', completed: 'green', completed_with_errors: 'green', failed: 'red',
};
const NODE_TONE = {
  blocked: 'gray', pending: 'gray', ready: 'plain', running: 'blue',
  waiting_review: 'amber', attention: 'amber', completed: 'green',
  failed: 'red', skipped: 'gray', cancelled: 'gray',
};
// 模板里只有 type，没有 type_label（节点行才有）。这张表要和后端
// pipeline.NODE_TYPE_LABELS 一字不差；新增节点类型时两处一起改。
const TYPE_LABEL = {
  project_input: '读项目', episode_input: '读集', document_input: '读剧本',
  shot_validate: '分镜检查', asset_validate: '资产检查',
  artifact_validate: '产物检查', audio_prepare: '音频准备',
  image_generate: '关键帧生成', video_generate: '镜头视频',
  lip_sync: '视频对口型',
  image_review: '关键帧验收', shot_review: '镜头审核',
  human_gate: '人工确认', export_prepare: '成片准备',
  export_compose: '成片合成', export_validate: '成片验收', export_review: '成片审核',
};
const deskState = () => localPosition('pipeline');
const layout = () => shelf('pipeline-layout', [store.user?.id, store.currentId, preparation()], { tab:true });
const useDesk = () => layout().read() ?? preparation();
/**
 * 产线事件的中文名**不在这里**：它由服务端随详情下发（`pipeline.EVENT_LABELS`，
 * `GET /pipeline/runs/{id}` 的 `event_labels` 键）。
 *
 * 这一段原来是一份 17 档的手抄字典，与 `0031_shot_source_version.sql` 里
 * `pipeline_event.event_type` 的 CHECK 各写一份，中间没有任何守卫——
 * 清单加一档，界面会安静地把一句话变成事件码。与智能体那 23 档同一类问题
 * （《写作与引用规范》§2「第二份定义」），同一轮一并收回服务端。
 *
 * 兜底：响应没带（老后端）就原样显示事件码，不显示空白。
 */
let eventLabels = {};

function eventLabel(eventType) {
  return eventLabels[eventType] || eventType;
}

// 打开的运行与同一句提示都要跨重绘活着；提示带上「项目 × 页签」的键，
// 换项目或换页签就收走——同一个失败的提示不该跟着人到下一个项目。
let openRunId = null;
let notice = '';
let noticeKey = '';
// 整季页的 worker 表默认只列在线进程（与模型中心·进程验证同一档行为）。
// 视图状态、不进地址栏也不进库，但必须活过轮询重绘，否则刚点开就被折回去。
let showWorkerHistory = false;

const RES_LABEL = { text: '文本', image: '图片', video: '视频', audio: '音频', compose: '合成' };

function eventText(ev) {
  const p = ev.payload || {};
  const base = eventLabel(ev.event_type);
  const who = ev.node_label || ev.node_key;
  if (ev.event_type === 'run_created') {
    return `${base} · ${p.template || '模板'} v${p.version ?? ''} · ${p.nodes ?? '?'} 个节点 · ${p.shots ?? 0} 镜`;
  }
  if (ev.event_type === 'job_submitted') {
    const parts = [`#${p.job_id}`];
    if (p.capability) parts.push(p.capability === 'image' ? '图像' : '视频');
    if (p.provider) parts.push(`${p.provider}/${p.model}`);
    return `${base} ${parts.join(' · ')}${p.reused ? '（认回已提交的那一条）' : ''}`;
  }
  if (ev.event_type === 'node_retried') {
    return `${base}：#${p.old_job_id ?? '—'} → #${p.new_job_id ?? '—'}（第 ${p.retry_count ?? 1} 次）`;
  }
  if (ev.event_type === 'node_failed') {
    const reason = p.reason || p.job_status;
    return `${who ? who + ' · ' : ''}${base}${reason ? ' · ' + reason : ''}`;
  }
  if (ev.event_type === 'preflight_warning') {
    const list = (p.warnings || []).slice(0, 3);
    const more = (p.warnings || []).length > list.length ? ' …' : '';
    return `${base} · ${list.join('；')}${more}`;
  }
  if (ev.event_type === 'run_cancelled' && p.reason) return `${base} · ${p.reason}`;
  if (ev.event_type === 'run_completed' || ev.event_type === 'run_failed') {
    return `${base} · ${p.nodes ?? '?'} 个节点${p.failed ? `，失败 ${p.failed}` : ''}`;
  }
  return `${who ? who + ' · ' : ''}${base}`;
}

function progressBar(p, stopped = false) {
  const pct = Math.max(0, Math.min(100, Number(p?.percent) || 0));
  // 跑完的条不再流光：一直动会让人以为还在跑（CSS 里 .done 摘掉那层高光）
  const done = stopped || pct >= 100 || (p?.total != null && (p?.done ?? 0) >= p.total);
  return `<div class="pl-bar${done ? ' done' : ''}" role="img" aria-label="完成 ${pct}%">
      <i style="width:${pct}%"></i></div>
    <div class="t-desc">${p?.done ?? 0} / ${p?.total ?? 0} 完成${p?.failed ? ` · ${p.failed} 失败` : ''}${p?.waiting_review ? ` · ${p.waiting_review} 待审` : ''}${p?.attention ? ` · ${p.attention} 待核对` : ''}</div>`;
}

/** 发起运行弹窗：只收「哪一集、哪个模板」——参数由模板冻结，不在这里改。 */
function createModal(episodes, templates, busy) {
  const epOptions = episodes.map((e) => {
    const blocked = busy.has(e.id);
    return `<option value="${e.id}" ${blocked ? 'disabled' : ''}>第 ${e.seq} 集 · ${escapeHtml(e.title)}${blocked ? '（已有未结束的运行）' : ''}</option>`;
  }).join('');
  const tplOptions = templates.map((t) =>
    `<option value="${t.id}">${escapeHtml(t.name)} v${t.version} · ${t.nodes.length} 个节点</option>`).join('');
  if (useDesk()) return pipelineDialog(epOptions, tplOptions);
  return `<div class="modal ui-dialog ui-form" id="pl-modal" hidden role="dialog" aria-modal="true" aria-label="发起生产运行">
    <div class="modal-box">
      <div class="modal-head neutral">发起生产运行</div>
      <div class="modal-body">
        <label class="field-required modal-label" for="pl-ep">哪一集</label>
        <select id="pl-ep" aria-required="true" class="ctl">${epOptions || '<option value="">本项目还没有集</option>'}</select>
        <label class="field-required u-mt-12 modal-label" for="pl-tpl">用哪个模板</label>
        <select id="pl-tpl" aria-required="true" class="ctl">${tplOptions || '<option value="">没有可用模板</option>'}</select>
        <div class="pl-pre" id="pl-pre"><p class="hint">正在做生产前检查…</p></div>
        <p class="modal-meta">发起后由 worker 的节拍按依赖推进；同一集同时只允许一条未结束的运行。
          生成节点会派成普通作业，走平台配的默认模型轨——<b>不会</b>替人切云端、也不会替人确认计费。</p>
        <p class="bar bad" id="pl-modal-err" hidden></p>
      </div>
      <div class="modal-actions">
        <button class="btn" data-pl-cancel>取消</button>
        <button class="btn primary" data-pl-ok>开始生产</button>
      </div>
    </div>
  </div>`;
}

/** 生产前检查的三档渲染。阻断红、警告琥珀；都空时说一句"检查过"。
 *
 * 数据来自统一预检（`precheck.episode_precheck`）而不是 `pipeline.preflight` 原样：
 * 任务书 §10 要「产线与人工两种模式共用一套」，落到界面上就是——
 * 发起弹窗里看到的这一张清单，与工作台、生成中心提交前看到的是**同一份条目与同一份结论**，
 * 每条还带一个跳转（认不出位置的就不摆按钮，比丢回默认页诚实）。
 * 老版响应只有 `blocking`／`warnings` 两组字符串时照样能画（不硬依赖新字段）。
 */
function preflightHtml(data) {
  const items = data?.items || [];
  if (items.length) {
    const group = (level, title, tone) => {
      const list = items.filter((i) => i.level === level);
      if (!list.length) return '';
      return `<div class="pl-pre-group ${tone}"><b>${title}（${list.length}）</b><ul>
        ${list.map((i) => {
          const loc = i.locate || {};
          const jump = loc.module
            ? ` <button class="btn xs" data-goto="${escapeHtml(JSON.stringify(loc))}">${
                loc.shot_id ? '去这一镜' : '去处理'}</button>` : '';
          return `<li class="${tone}">${escapeHtml(i.text)}${jump}</li>`;
        }).join('')}</ul></div>`;
    };
    return group('阻塞', '不能发起', 'bad') + group('警告', items.some(i=>i.level==='阻塞') ? '另需注意' : '可以发起，但要注意', 'warn')
      + (items.some((i) => i.level === '通过') && items.length === 1
        ? '<p class="hint">生产前检查通过：分镜、引用资产、默认模型轨与运行冲突都没问题。</p>' : '');
  }
  const block = data?.blocking || [];
  const warn = data?.warnings || [];
  if (!block.length && !warn.length) {
    return '<p class="hint">生产前检查通过：分镜、引用资产、默认模型轨与运行冲突都没问题。</p>';
  }
  const items2 = (list, tone) => list.map((t) => `<li class="${tone}">${escapeHtml(t)}</li>`).join('');
  return `${block.length ? `<div class="pl-pre-group bad">
      <b>不能发起（${block.length}）</b><ul>${items2(block, 'bad')}</ul></div>` : ''}
    ${warn.length ? `<div class="pl-pre-group warn">
      <b>${block.length ? '另需注意' : '可以发起，但要注意'}（${warn.length}）</b><ul>${items2(warn, 'warn')}</ul></div>` : ''}`;
}

// 发起弹窗里生产前检查的请求序号：改集/改模板都会重问一次，先发的请求可能后到，不挡就会把上一集的阻断结果显示成这一集的，或者反过来——按钮的禁用状态必须跟着最后一次点击的判断走。
let preReqId = 0;

function nodeRows(detail, canSubmit, key = null) {
  const labelOf = {};
  detail.nodes.forEach((n) => { labelOf[n.node_key] = n.label; });
  return detail.nodes.map((n, i) => {
    if (typeof key === 'function' ? !key(n) : key && key !== n.node_key) return '';
    const tone = NODE_TONE[n.status] || 'gray';
    const deps = (n.depends_on || []).map((d) => labelOf[d] || d).join('、');
    // 「能不能重试」是服务端的规则（`pipeline.retry_gate`），不是前端按状态猜的：
    // 被驳回的审核节点 status 也是 failed，但那颗钮点了必吃 409。
    // 权限这一半仍在前端：服务端那道 `job:submit` 已经拦在接口上，
    // 这里只是不给只读账号摆一颗注定 403 的钮。
    const retryable = canSubmit && n.retryable === true;
    const retryHint = n.retry_hint || '只有失败的节点能重试';
    // 读项目／读集／读剧本这三格，类型名和节点名几乎一样（"读取项目"与"读项目"），
    // 再挂一枚类型 chip 只是噪音；从生成节点往后类型才是有用的信息
    const quietType = ['project_input', 'episode_input', 'document_input'].includes(n.node_type);
    const reviewJobId = n.review_job_id || n.job_id;
    // 节点失败与作业失败给的是同一张七字段目录：服务端 `pipeline._node_view` 直接把
    // `diagnosis` 挂在节点上带下来，所以这里不再另打一次接口（两处问会问出两份答复）。
    return `<li class="pl-node st-${n.status}" data-pl-key="${escapeHtml(n.node_key)}">
      <span class="pl-idx">${i + 1}</span>
      <div class="pl-main">
        <div class="pl-title"><b>${escapeHtml(n.label)}</b>
          <span class="chip ${tone}">${escapeHtml(n.status_label)}</span>
          ${quietType || n.label === n.type_label ? '' : `<span class="chip plain">${escapeHtml(n.type_label || TYPE_LABEL[n.node_type] || n.node_type)}</span>`}
          ${n.retry_count ? `<span class="t-desc">已重试 ${n.retry_count} 次</span>` : ''}
        </div>
        <div class="pl-meta">
          <span class="mono">${escapeHtml(n.node_key)}</span>
          ${deps ? `<span>前置：${escapeHtml(deps)}</span>` : ''}
          ${n.job_id ? `<span>作业 #${n.job_id}${n.job_status ? ' · ' + escapeHtml(publicStatus(n.job_status)) : ''}${n.job_status_label ? `（原词：${escapeHtml(n.job_status_label)}）` : ''}</span>
            <button type="button" class="btn xs" data-go-generate="${n.job_id}">去生成中心</button>
            <button type="button" class="btn xs" data-go-generate="${n.job_id}" data-pl-log>执行日志</button>` : ''}
          ${modelNodeCapability(n) && store.can('system:config')
            ? `<button type="button" class="btn xs" data-pl-model="${n.id}">查看本地${modelNodeCapability(n)==='video'?'视频':'图像'}轨</button>` : ''}
          ${n.review_id ? `<span>签字 #${n.review_id}</span>` : ''}
          ${n.review_id || n.review_job_id || n.status === 'waiting_review'
            ? `<button type="button" class="btn xs" data-go-review="${reviewJobId || ''}" data-doc-id="${n.node_type === 'human_gate' ? detail.document?.id || '' : ''}">去审核</button>` : ''}
          ${n.started_at ? `<span class="t-dim">开始 ${escapeHtml(n.started_at)}</span>` : ''}
          ${n.finished_at ? `<span class="t-dim">结束 ${escapeHtml(n.finished_at)}</span>` : ''}
        </div>
        ${n.error_code === 'document_missing' && store.can('doc:read')
          ? '<button class="btn sm" type="button" data-fix-document>去补正文</button>' : ''}
        ${n.error_message ? `<p class="pl-err">${escapeHtml(n.error_message)}</p>` : ''}
        ${n.error_code === 'shots_incomplete' && Array.isArray(n.output?.issues)
          ? n.output.issues.map(s => `<button class="btn sm" data-fix-shot="${Number(s.id)}">修正第 ${Number(s.seq)} 镜</button>`).join('') : ''}
        ${n.diagnosis && n.error_code ? `<details class="pl-diag" ${useDesk() ? '' : 'open'}><summary>${escapeHtml(n.diagnosis.action || '查看原因与建议')}</summary>`
          + diagnosisHtml({ error_message: n.error_message, diagnosis: n.diagnosis },
            '这一格为什么停在这里，接下来怎么办') + `</details>` : ''}
        ${retryable ? `<div class="u-gap-6 u-mt-6 row">
          <button class="btn sm" data-retry-node="${n.id}">重试这一格</button>
          <span class="t-desc">${n.job_id ? '仅补本节点的作业，保留原始产物和签字' : '重试后可能派发作业。修改冻结输入需重新编排。'}</span></div>` : ''}
        ${canSubmit && !retryable && n.status === 'failed'
          ? `<p class="u-mt-6 t-desc">${escapeHtml(n.retry_hint || retryHint)}</p>`
          : ''}
      </div>
    </li>`;
  }).join('');
}

function modelNodeCapability(node) {
  return node?.node_type==='image_generate' ? 'image' : node?.node_type==='video_generate' ? 'video' : '';
}

function detailHtml(detail) {
  const canSubmit = store.can('job:submit');
  const canCancel = store.can('job:cancel');
  const tone = RUN_TONE[detail.status] || 'gray';
  const finished = isClosed(detail);
  const modern = useDesk();
  const position = deskState();
  const canSync = detail.paused || (detail.cancelled && detail.nodes.some(n => ['running','attention'].includes(n.status)));
  return `<div class="card mt-card" id="pl-detail" >
    <div class="card-head">
      <h2>${escapeHtml(detail.episode_title || `集 #${detail.episode_id}`)} · 运行 #${detail.id}</h2>
      <span class="sub">${escapeHtml(detail.template_name)} v${detail.template_version}
        · ${detail.shots} 镜</span>
      <div class="right">
        <span class="chip ${tone}">${escapeHtml(detail.status_label)}</span>
        ${canSync && canSubmit ? '<button class="btn sm" data-advance title="读取作业和签字结果，保持当前暂停或取消状态">同步结果</button>'
          : !finished && canSubmit ? '<button class="btn sm" data-advance title="worker 的节拍本来也会推进；这里只是手动催一下">推进</button>' : ''}
        ${!finished && canCancel ? `<button class="btn sm" data-pause>${detail.paused ? '恢复' : '暂停'}</button>` : ''}
        ${!finished && canCancel ? '<button class="btn sm danger" data-cancel>取消</button>' : ''}
      </div>
    </div>
    <div class="card-body">
      ${detail.cancelled && detail.cancel_reason
        ? `<div class="bar warn"><p>这条运行已取消：${escapeHtml(detail.cancel_reason)}</p></div>` : ''}
      ${checkpoint(detail, canSubmit)}
      <div class="pl-context">
        <span class="t-desc">${detail.started_at ? `开始 ${escapeHtml(detail.started_at.slice(5,16))}` : ''}
        ${detail.finished_at ? ` · 结束 ${escapeHtml(detail.finished_at.slice(5,16))}` : ''}</span>
        ${pipelineLinks(detail)}
      </div>
      ${modern ? liveMap(detail,position) + nodeBrowser(detail,position)
        : `<ol class="pl-nodes">${nodeRows(detail,canSubmit)}</ol>`}
      ${eventHistory(detail,position,modern,eventText)}
    </div>
  </div>`;
}

/* ---------------- 整季生产（阶段 E-2／E-3） ---------------- */

/** 整季成本：后端按币种分好桶了（`seasons.py` 的 `_season_cost`）。
 *
 * 口径（与 `schemas/costs.py:44` 的 `CostSummaryOut` 同一条）：
 * **一种币种一个桶，绝不跨币种相加**。
 *
 * 金额格式化只有一份实现——`util.js` 的 `formatMoney()`（`generate.js:48`
 * 也是这么转的）。这里先前自带一份 `toFixed(2)`，代价有三条：
 *   * `null` 显示成 `¥0.00`：凭空造一个金额，本该是「—」；
 *   * 小额被吃掉：云端按秒计价，一笔 ¥0.0036 显示成 `¥0.00`；
 *   * 大额没有千分位。
 *
 * **没有币种就返回「—」**：本地作业不按量计费（`cost_micros` 计 0、
 * `currency` 为 NULL），显示 `¥0.00` 是在说"花了 0 元"，而事实是
 * "没有可计价的花费"——前者会被当成对账结论。
 *
 * 2026-11-09：后端改成按币种分桶后，这条路**不再靠猜**。多币种时后端给
 * `by_currency = {CNY: ..., USD: ...}` 且 `cost_micros` 为 `null`，
 * 这里就逐币种列出来——每个数都是真和，不再是一个既不是 A 也不是 B 的加法。
 */
export function money(cost) {
  const by = cost?.by_currency || {};
  const codes = Object.keys(by);
  if (!codes.length) return '—';
  // 单币种：`cost_micros` 就是真和，走统一格式化
  if (codes.length === 1) return formatMoney(by[codes[0]], codes[0]);
  // 多币种：逐桶列出，谁也不加谁
  return codes.map((c) => formatMoney(by[c], c)).join(' + ');
}

function workerContent(w) {
  const unknown = !w;
  const workers = w?.workers || [];
  const byRes = w?.queue?.by_resource || {};
  const resChips = Object.keys(RES_LABEL).map((key) => {
    const q = byRes[key] || { queued: 0, running: 0 };
    return `<span class="chip ${q.running ? 'blue' : 'plain'}">${RES_LABEL[key]}
      ${q.running ? `跑 ${q.running}` : ''}${q.queued ? ` 等 ${q.queued}` : ''}
      ${!q.running && !q.queued ? (w?.online ? '空闲' : '无任务') : ''}</span>`;
  }).join('');
  const liveNodes = workers.filter((n) => n.online);
  const deadCount = w?.history_count != null
    ? Number(w.history_count) : workers.length - liveNodes.length;
  const shownNodes = showWorkerHistory ? workers : liveNodes;
  const rows = shownNodes.map((node) => {
    const limits = node.limits || {};
    const per = limits.per || {};
    const cap = Object.keys(RES_LABEL)
      .map((key) => `${RES_LABEL[key]}${per[key] ?? 1}`).join(' · ');
    const r = node.resources || {};
    // 占用是机器实况、上限是人声明的意愿：出问题时先看左边那一列，
    // 而不是先去调上限——负载 8 而 cores 4 时再怎么调上限都只是排队更久
    const busy = r.cores ? `负载 ${r.load1 ?? 0}/${r.cores} 核` : '';
    const use = `CPU ${r.cpu_pct ?? 0}% · 内存峰值 ${r.rss_peak_mb ?? 0}MB`;
    const disk = r.disk_total_gb ? `盘余 ${r.disk_free_gb ?? 0}/${r.disk_total_gb}GB` : '';
    const occ = [busy, use, disk].filter(Boolean).join(' · ');
    return `<tr>
      <td class="mono">${escapeHtml(node.host || node.worker_id)}<span class="t-desc">pid ${node.pid}</span></td>
      <td><span class="chip ${node.online ? 'green' : 'gray'}">${node.online ? '在线' : '离线'}</span></td>
      <td class="num">${escapeHtml(agoText(node.age_seconds))}</td>
      <td class="num">${escapeHtml(occ || '—')}<span class="t-desc">全局 ${limits.global ?? 1} · ${escapeHtml(cap)}</span></td>
      <td>${node.current_job_id
        ? `<button class="btn xs" data-go-job="${node.current_job_id}">作业 #${node.current_job_id}</button>`
        : '<span class="t-desc">空闲</span>'}</td>
    </tr>`;
  }).join('');
  return `<div class="card-head"><h2>${unknown ? '执行状态待确认' : w.online ? '执行器在线' : '队列等待执行器'}</h2>
      <span class="sub">${unknown ? '暂时无法确认本机 Worker 状态，请刷新重试。'
        : w.online ? '本机 Worker 可领取作业，实际并发受各类槽位和全局上限约束。'
        : '本机 Worker 离线，队列不会自动推进。数据同步只负责更新页面。'}</span>
      <div class="right"><button class="btn sm" type="button" id="sp-status-refresh">刷新状态</button></div></div>
    ${unknown ? '' : `
    <div class="card-body">
      <div class="u-gap-6 u-wrap row"><b>队列负载</b>${resChips}</div>
      ${workers.length ? `<div class="u-mt-10 table-wrap"><table data-records="workers">
        <thead><tr><th>进程</th><th>状态</th><th class="num">心跳</th>
          <th class="num">占用与上限</th><th>正在跑</th></tr></thead>
        <tbody>${rows}</tbody></table></div>
        ${deadCount ? `<div class="u-mt-10 u-gap-8 row worker-history">
          <button class="btn xs" id="sp-worker-history" aria-expanded="${showWorkerHistory}">${
            showWorkerHistory ? '收起离线进程'
              : `查看 ${deadCount} 个离线进程`}</button>
          <span class="t-desc">离线进程不领取任务，记录保留 7 天后自动清理。每行单独显示该进程的并发上限和当前任务。</span>
        </div>` : ''}` : ''}
      ${!w.online ? '<p class="hint">准备执行时，在项目终端运行 <code>./run.sh worker</code>，然后刷新状态。</p>' : ''}
    </div>`}`;
}

function bindSeasonWorker(panel, signal) {
  if (!panel) return;
  let previous;
  function sync() {
    const w = store.confirmedWorker;
    const html = workerContent(w);
    if (html === previous) return;
    previous = html;
    const focus = panel.contains(document.activeElement) ? document.activeElement : null;
    const left = panel.querySelector('.table-wrap')?.scrollLeft;
    panel.dataset.workerState = !w ? 'unknown' : w.online ? 'online' : 'offline';
    panel.innerHTML = html;
    const table = panel.querySelector('.table-wrap');
    if (table && left) table.scrollLeft = left;
    if (focus) {
      const target = [...panel.querySelectorAll('button')].find(btn =>
        btn.id === focus.id && btn.dataset.goJob === focus.dataset.goJob);
      (target || panel.querySelector('#sp-status-refresh')).focus({ preventScroll: true });
    }
  }
  panel.addEventListener('click', event => {
    const btn = event.target.closest('button');
    if (!btn) return;
    if (btn.id === 'sp-status-refresh') store.loadWorker({ signal });
    if (btn.id === 'sp-worker-history') {
      showWorkerHistory = !showWorkerHistory;
      sync();
    }
    if (btn.dataset.goJob) gotoEntry({ module: 'generate', sub: 0, job_id: Number(btn.dataset.goJob) });
  }, { signal });
  watchWorker(signal, sync);
  sync();
}

function seasonModal(templates, episodes) {
  const tplOptions = templates.map((t) =>
    `<option value="${t.id}">${escapeHtml(t.name)} v${t.version} · ${t.nodes.length} 个节点</option>`).join('');
  const epOptions = episodes.map((e) => `<label class="season-ep">
      <input type="checkbox" value="${e.id}" data-shots="${Number(e.shot_count)}" checked>
      <span>第 ${e.seq} 集 · ${escapeHtml(e.title)}</span>
      <span class="t-desc">${e.shot_count} 镜</span>
    </label>`).join('');
  return `<div class="modal ui-dialog ui-form" id="season-modal" hidden role="dialog" aria-modal="true" aria-label="发起整季生产">
    <div class="modal-box wide">
      <div class="modal-head neutral">发起整季生产</div>
      <div class="modal-body">
        <div class="pl-batch-config">
          <div><label class="modal-label" for="season-name">批次名（可不填）</label>
            <input class="ctl" id="season-name" maxlength="80" placeholder="例如：第一季 · 十二集"></div>
          <div><label class="field-required modal-label" for="season-tpl">用哪个模板</label>
            <select class="ctl" id="season-tpl" aria-required="true">${tplOptions || '<option value="">没有可用模板</option>'}</select></div>
          <div><label class="modal-label" for="season-max">同时推进几集</label>
            <select class="ctl" id="season-max">
              <option value="1">1 集（串行，默认）</option>
              <option value="2">2 集</option>
              <option value="3">3 集</option>
              <option value="4">4 集</option>
            </select></div>
        </div>
        <div class="season-ep-head"><span class="modal-label field-required">按集序排产（至少一集）</span>
          <input class="ctl" id="season-search" type="search" placeholder="按集号或集名搜索" aria-label="搜索分集">
          <button class="btn sm" type="button" data-season-all>取消全选</button></div>
        <div class="season-eps" id="season-eps">${epOptions || '<p class="hint">本项目还没有集。</p>'}
          <p class="hint" data-season-none hidden>没有匹配的集，清空搜索可查看全部。</p></div>
        <p class="modal-meta">筛选不会取消已选。若启动时该集仍有未结束的运行，可能直接关联到本批次，取消整季也会影响该运行。</p>
        <p class="modal-meta">实际并行数取决于服务上限和执行器资源。使用默认模型轨，不代发云端作业。</p>
        <p class="bar bad" id="season-modal-err" role="alert" hidden></p>
      </div>
      <div class="modal-actions">
        <strong data-season-count role="status"></strong>
        <button class="btn" data-season-cancel-modal>取消</button>
        <button class="btn primary" data-season-ok>开始整季</button>
      </div>
    </div>
  </div>`;
}

function bindSeasons(root, refresh, signal) {
  const position = deskState();
  const pid = store.currentId, uid = store.user?.id;
  const board = root.querySelector('[data-season-board]');
  if (board) bindSeasonBoard(board, position, signal, money);
  bindSeasonWorker(root.querySelector('.season-workers'), signal);
  root.querySelector('[data-season-monitor]')?.addEventListener('click', () => gotoEntry({ module: 'monitor' }));
  const modal = root.querySelector('#season-modal');
  if (!modal) return;
  const current = () => !signal?.aborted && modal.isConnected && store.currentId === pid && store.user?.id === uid;
  const resetSearch = setupSeasonPicker(modal);
  let submitting = false;
  let draft;
  const submit = modal.querySelector('[data-season-ok]');
  const openModal = () => {
    if (submitting || !modal.hidden || !current()) return;
    resetSearch();
    draft = textDraft({
      box: tabDraft('season-name', pid), signal, fields: [modal.querySelector('#season-name')],
      host: modal.querySelector('.modal-body'),
    });
    modal.hidden = false;
  };
  const closeModal = () => {
    if (submitting) return;
    draft?.close();
    draft = null;
    modal.hidden = true;
    board.dispatchEvent(new Event('season-sync'));
  };
  bindModalDismiss(modal, closeModal);
  modal.querySelector('[data-season-cancel-modal]').addEventListener('click', closeModal);
  modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(); });
  root.querySelectorAll('[data-new-season]').forEach((b) => b.addEventListener('click', openModal));
  submit.addEventListener('click', async () => {
    if (submitting || modal.hidden || !current() || !store.can('job:submit')) return;
    const err = modal.querySelector('#season-modal-err');
    const templateId = Number(modal.querySelector('#season-tpl').value);
    const episodeIds = [...modal.querySelectorAll('#season-eps input[type="checkbox"]:checked')]
      .map((b) => Number(b.value));
    const maxActive = Number(modal.querySelector('#season-max').value) || 1;
    const name = modal.querySelector('#season-name').value.trim();
    if (!templateId) return fieldError(modal.querySelector('#season-tpl'), '先选一个模板。', err);
    if (!episodeIds.length) {
      resetSearch();
      const group = modal.querySelector('#season-eps');
      group.tabIndex = -1;
      const check = group.querySelector('input:not(:disabled)');
      return fieldError(check || group, check ? '至少勾一集。' : '请先在创作中心新建一集。', err, [group]);
    }
    const body = { template_id: templateId, episode_ids: episodeIds, max_active_runs: maxActive, name };
    submitting = submit.disabled = modal.querySelector('.modal-body').inert = true;
    submit.textContent = '正在排产…';
    try {
      const attempt = await attemptFor({ project_id: pid, ...body }, 'season');
      if (!current()) return;
      const view = await api.createSeason(pid, { ...body, idempotency_key: attempt.key });
      if (!view?.id || view.project_id !== pid) throw new Error('未收到目标项目的整季编号，请先核对排产列表。');
      attempt.clear();
      if (!current()) return;
      draft?.clear();
      draft = null;
      position.seasonId = view.id;
      position.seasonFilter = 'all';
      modal.hidden = true;
    } catch (e) {
      if (!current()) return;
      err.textContent = e.message || '没发起成功。';
      err.hidden = false;
      err.scrollIntoView({ block:'nearest' });
      return;
    } finally {
      submit.textContent = '开始整季';
      submitting = submit.disabled = modal.querySelector('.modal-body').inert = false;
    }
    refresh();
  });
}

export default {
  subIndex: 0,

  async render({ signal } = {}) {
    const project = store.current;
    if (!project) {
      openRunId = null; notice = ''; noticeKey = '';
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>产线运行按项目与集组织；去项目中心选一个再回来。</p>
        <p><button class="btn primary" id="pipeline-topick">去项目中心选</button></p>
      </div></div></section>`;
    }
    const tab = currentSubTab('pipeline', TABS);
    const key = `${project.id}:${tab}`;
    if (noticeKey !== key) { notice = ''; noticeKey = ''; }
    const modern = useDesk(), position = deskState();
    const switcher = tab === 2 ? '' : `<button type="button" class="btn sm" data-pl-layout>${modern ? '切回列表' : '流程工作区'}</button>`;
    let creationReady = store.can('job:submit') && store.can('doc:read');
    const heading = () => modern ? `<div class="page-head">
        <h1>产线中心</h1><p>${escapeHtml(projectLabel(project, store.projects))}</p>
        ${sectionTabs('产线视图', TABS, tab)}
        <div class="right">${switcher}<span class="sse-live-badge" id="pl-sse-badge"><span class="sse-dot"></span> 正在连接</span>
          ${tab === 0 && creationReady ? '<button class="btn primary" data-new-run>编排运行</button>' : ''}</div>
      </div>` : `<div class="page-head">
        <h1>产线中心</h1>
        <p>${TABS[tab] || TABS[0]} · ${escapeHtml(projectLabel(project, store.projects))}</p>
        <div class="u-gap-6 row">${subChipRow(TABS, tab)}${switcher}
          <span class="sse-live-badge" id="pl-sse-badge"><span class="sse-dot"></span> 实时待命</span>
        </div>
      </div>`;

    if (tab === 2) {
      const canSubmit = creationReady;
      let list = [], templates = [], episodes = [], err, setupError;
      try {
        // 模板或集表读不到只影响新建，已排批次仍可查阅、暂停和恢复。
        const options = canSubmit ? Promise.all([
          api.pipelineTemplates({ signal }), api.episodes(project.id, { signal }),
        ]).catch(e => { setupError = e; return [[], []]; }) : [[], []];
        [list, [templates, episodes]] = await Promise.all([
          api.seasons(project.id, { signal }),
          options,
          store.loadWorker({ signal }),
        ]);
      } catch (e) { err = e; }
      if (signal?.aborted || store.currentId !== project.id) return;
      position.seasonList = list;
      return `<section class="view on pl-batch">
        ${heading()}
        ${err ? errorBox('整季生产', err) : `<div data-season-board>
          <div class="pl-batch-heading"><h2>整季批次</h2>
            <span>最近 ${list.length} 个批次 · 按集排队，按节点恢复</span>
            <button class="btn sm" type="button" data-season-monitor>平台监控</button>
            ${setupError ? '' : canSubmit ? '<button class="btn sm primary" data-new-season>发起整季</button>'
              : '<span>只读 · 发起整季需要 job:submit</span>'}
          </div>
          ${setupError ? errorBox('新建批次所需的模板或分集', setupError) : ''}
          <div data-season-message role="status" hidden></div>
          <div class="t-bad" data-season-stale role="status" hidden>同步暂时中断，保留上次读取结果。稍后将自动重试。</div>
          <div data-season-content>${seasonBoard(list, position, money)}</div>
        </div>`}
        <div class="card season-workers"></div>
        ${!err && !setupError && canSubmit ? seasonModal(templates.filter((t) => t.enabled !== false), episodes) : ''}
      </section>`;
    }

    if (tab === 1) {
      let templates = [];
      let err = null;
      try { templates = await api.pipelineTemplates({ signal }); } catch (e) { err = e; }
      if (modern) {
        templates = templates.filter(t => t.enabled !== false);
        const can = creationReady;
        let episodes = [], runs = [], setupError;
        if (can && !err) {
          try { [episodes,runs] = await Promise.all([api.episodes(project.id, { signal }), api.pipelineRuns(project.id, { signal })]); }
          catch (e) { setupError = e; }
        }
        if (signal?.aborted) return;
        return `<section class="view on flow-desk prep-page">${heading()}
          ${setupError ? errorBox('编排选项', setupError) : ''}
          ${err ? errorBox('模板', err) : templateDesk(templates, position, can && !setupError, false)}
          ${can && !err && !setupError ? createModal(episodes, templates, new Set(runs.filter(r=>!isClosed(r)).map(r=>r.episode_id))) : ''}</section>`;
      }
      const cards = templates.map((t) => {
        const nodes = t.nodes.map((n, i) => `<li>
            <span class="pl-idx">${i + 1}</span>
            <b>${escapeHtml(n.label)}</b>
            <span class="chip plain">${escapeHtml(TYPE_LABEL[n.type] || n.type)}</span>
            <span class="mono">${escapeHtml(n.key)}</span>
            ${n.fan_out === 'shot' ? '<span class="chip blue">按镜头展开</span>' : ''}
            ${n.depends_on.length ? `<span class="t-desc">前置 ${escapeHtml(n.depends_on.join('、'))}</span>` : ''}
          </li>`).join('');
        return `<div class="card pl-tpl">
          <div class="card-head"><h2>${escapeHtml(t.name)}</h2>
            <span class="sub">${escapeHtml(t.description || '')}</span>
            <div class="right">
              <span class="chip plain">v${t.version}</span>
              <span class="chip ${t.builtin ? 'blue' : 'gray'}">${t.builtin ? '内置' : '自建'}</span>
              <span class="chip gray">${t.nodes.length} 个节点</span>
            </div></div>
          <div class="card-body">
            <details>
              <summary class="pl-summary">展开看节点与依赖</summary>
              <ol class="pl-tpl-nodes">${nodes}</ol>
            </details>
          </div>
        </div>`;
      }).join('');
      return `<section class="view on">
        ${heading()}
        <div class="bar"><p>模板只读。发布新版本后，已有运行仍沿用创建时的版本。</p></div>
        ${err ? errorBox('模板', err) : ''}
        ${templates.length ? `<div class="pl-tpls">${cards}</div>` : (err ? '' : `<div class="card"><div class="empty">
          <div class="empty-t">还没有模板</div><p>请刷新页面。如果列表仍为空，请联系管理员检查内置模板是否已加载。</p>
        </div></div>`)}
      </section>`;
    }

    let list = [];
    let templates = [];
    let episodes = [];
    let err = null, setupError;
    try {
      const options = Promise.all([
        modern || creationReady ? api.pipelineTemplates({signal}) : [],
        creationReady ? api.episodes(project.id, {signal}) : [],
      ]).catch(e => { setupError = e; return [[],[]]; });
      [list, [templates,episodes]] = await Promise.all([
        api.pipelineRuns(project.id, {signal}), options,
      ]);
    } catch (e) { err = e; }
    if (signal?.aborted) return;
    if (err || setupError) creationReady = false;
    if (err) {
      delete position.runList;
    }
    if (!err) {
      const exact = requestedPipelineRun() || (position.pinnedRun === openRunId && openRunId);
      if (exact && !list.some(r => r.id === exact)) {
        try {
          const extra = await api.pipelineRun(exact, {signal});
          if (extra.id === exact && extra.project_id === project.id) list.push(extra);
        } catch (e) { if (e.status !== 404) err = e; }
      }
      if (signal?.aborted || store.currentId !== project.id) return;
      if (!err) {
        openRunId = takePipelineRun(list, position, openRunId);
        if (openRunId && !list.some(r => r.id === openRunId)) openRunId = null;
        position.pinnedRun = openRunId;
        position.runList = list;
      }
    }
    const miss = position.pipelineMiss ? `<div class="bar warn" role="status">${escapeHtml(position.pipelineMiss)}</div>` : '';

    const canSubmit = creationReady;
    const busy = new Set(list.filter(r => !isClosed(r)).map(r => r.episode_id));
    if (modern) {
      if (!openRunId && !position.pipelineMiss) openRunId = primaryRun(list)?.id || null;
      const enabled = templates.filter(t => t.enabled !== false);
      return `<section class="view on flow-desk prep-page">
        ${heading()}${miss}${!err && setupError ? errorBox('编排选项', setupError) : ''}
        ${notice ? `<div class="bar ok"><p>${escapeHtml(notice)}</p></div>` : ''}
        ${err ? errorBox('产线运行', err) : list.length ? `<div class="flow-layout">
          ${runRail(list, openRunId, progressBar, RUN_TONE)}
          <div id="pl-detail-host"><div class="card"><p class="hint">${openRunId ? '正在读取运行…' : '请选择要查看的运行。'}</p></div></div>
        </div>` : setupError ? '' : templateDesk(enabled, position, canSubmit, true)}
        ${canSubmit ? createModal(episodes, enabled, busy) : ''}
      </section>`;
    }
    const rows = list.map((r) => {
      const tone = RUN_TONE[r.status] || 'gray';
      // 集的标题常常就是「第 1 集」，跟前面那列重复；只有真有名字时才再显示一次
      const epName = r.episode_title && r.episode_title !== `第 ${r.episode_seq} 集`
        ? `<span class="t-desc">${escapeHtml(r.episode_title)}</span>` : '';
      return `<tr class="${r.id === openRunId ? 'sel' : ''}">
        <td><b>第 ${r.episode_seq ?? '—'} 集</b>
          ${epName}</td>
        <td>${escapeHtml(r.template_name)} <span class="t-desc">v${r.template_version}</span></td>
        <td><span class="chip ${tone}">${escapeHtml(r.status_label)}</span></td>
        <td class="pl-progress-cell">${progressBar(r.progress, isClosed(r) || r.paused)}</td>
        <td class="num t-dim">${escapeHtml(r.started_at || r.created_at)}</td>
        <td class="r"><button class="btn sm primary" data-open-run="${r.id}">查看</button></td>
      </tr>`;
    }).join('');

    return `<section class="view on">
      ${heading()}${miss}${!err && setupError ? errorBox('编排选项', setupError) : ''}
      ${notice ? `<div class="bar ok"><p>${escapeHtml(notice)}</p></div>` : ''}
      ${err ? errorBox('产线运行', err) : ''}
      <div class="card">
        <div class="card-head"><h2>生产运行</h2>
          <span class="sub">选择模板与分集。同一集同时只能有一条未结束的运行。</span>
          <div class="right">
            ${canSubmit ? '<button class="btn sm primary" data-new-run>发起运行</button>'
              : err || setupError ? '' : '<span class="t-desc">只读 · 发起运行需要分集读取和作业提交权限</span>'}
          </div></div>
        ${err ? '' : list.length ? `<div class="table-wrap"><table data-records="runs">
          <thead><tr><th>集</th><th>模板</th><th>状态</th><th>进度</th>
            <th class="r">开始</th><th class="r"></th></tr></thead>
          <tbody>${rows}</tbody></table></div>` : `<div class="empty">
          <div class="empty-t">还没有运行</div>
          <p>按模板推进分镜、关键帧与视频生成，遇到审核节点会等待签字。</p>
          <button class="btn sm" type="button" data-view-templates>先看模板与依赖 →</button>
        </div>`}
      </div>
      ${!err && openRunId ? '<div id="pl-detail-host"><div class="card mt-card" ><div class="card-body"><p class="hint">正在读运行…</p></div></div></div>' : ''}
      ${canSubmit ? createModal(episodes, templates.filter(t => t.enabled !== false), busy) : ''}
    </section>`;
  },

  async mount(root, signal) {
    // 空状态里的「去项目中心选」：一条直达，别让人自己去找侧栏
    root.querySelector('#pipeline-topick')?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    const modern = useDesk(), position = deskState();
    const pid = store.current.id;
    const modalOpen = () => !!document.querySelector('.modal:not([hidden]),dialog[open]');
    let resync = () => {};
    let operating = false;
    const tab = currentSubTab('pipeline', TABS);
    root.querySelector('[data-pl-layout]')?.addEventListener('click', () => {
      layout().write(!modern);
      refresh();
    });
    bindSubChips(root, sub => gotoEntry({ module: 'pipeline', sub }));
    root.querySelector('[data-view-templates]')?.addEventListener('click', () => gotoEntry({ module: 'pipeline', sub: 1 }));

    const sseBadge = root.querySelector('#pl-sse-badge');
    let pipelineEs = null;
    const closeEs = () => {
      if (pipelineEs) { pipelineEs.close(); pipelineEs = null; }
    };
    // 详情可能尚未返回，路由卸载时也必须立刻断开本次挂载自己的连接。
    signal?.addEventListener('abort', closeEs, { once: true });
    const alive = () => !signal?.aborted && !!sseBadge?.isConnected && pid === store.currentId && position === deskState();
    const connect = () => {
      if (pipelineEs || !alive() || typeof EventSource === 'undefined') return;
      let lastSig = null;
      const es = new EventSource(api.eventsStreamUrl(store.current.id));
      pipelineEs = es;
      es.addEventListener('open', () => {
        if (pipelineEs !== es) return;
        if (!alive()) { closeEs(); return; }
        sseBadge.classList.add('on');
        sseBadge.innerHTML = '<span class="sse-dot"></span> 实时推送已连接';
      });
      es.addEventListener('snapshot', (ev) => {
        if (pipelineEs !== es) return;
        if (!alive()) { closeEs(); return; }
        try {
          const snap = JSON.parse(ev.data || '{}');
          sseBadge.classList.add('on');
          sseBadge.innerHTML = `<span class="sse-dot"></span> 实时同步 · 已连接`;
          const sig = JSON.stringify({ r: snap.pipeline_runs || [], a: snap.active_jobs || 0 });
          if (lastSig !== null && sig !== lastSig) {
            if (tab === 2) root.querySelector('[data-season-board]')?.dispatchEvent(new Event('season-sync'));
            else if (tab === 0) resync();
          }
          lastSig = sig;
        } catch { /* ignore invalid sse chunk */ }
      });
      es.addEventListener('error', () => {
        if (pipelineEs !== es) return;
        if (!alive()) { closeEs(); return; }
        sseBadge.classList.remove('on');
        sseBadge.innerHTML = '<span class="sse-dot"></span> 实时推流重连中';
      });
    };
    connect();
    const resumeStream = event => {
      if (!event.persisted || !alive()) return;
      connect();
      if (tab===2) root.querySelector('[data-season-board]')?.dispatchEvent(new Event('season-sync'));
      else resync();
    };
    if (signal) {
      window.addEventListener('pagehide', closeEs, { signal });
      window.addEventListener('pageshow', resumeStream, { signal });
    }

    // 错误卡片自带的「重试」：只重画这一页，不重新发起任何动作
    root.querySelectorAll('.empty.err [data-retry]').forEach((btn) => {
      btn.addEventListener('click', refresh);
    });
    if (currentSubTab('pipeline', TABS) === 2) {
      bindSeasons(root, refresh, signal);
      return closeEs;
    }

    const detailHost = root.querySelector('#pl-detail-host');
    root.querySelector('[data-flow-refresh]')?.addEventListener('click', refresh);
    const sample = root.querySelector('.flow-sample');
    if (sample) bindFlowMap(sample, () => position.sample);
    root.querySelectorAll('[data-flow-template]').forEach(b => b.addEventListener('click', () => {
      position.templateId = Number(b.dataset.flowTemplate);
      refresh();
    }));
    if (modern) mountRail(root, position, signal);
    let detail = null;
    const wanted = openRunId;
    const selectRun = btn => {
      if (!alive() || operating) return;
      const target = Number(btn.dataset.openRun);
      if (target === openRunId && detail?.id === target) {
        // 当前卡片再点一次只校对数据。读回前保留原详情、焦点和已展开的诊断。
        if (!modern || matchMedia('(max-width:1040px)').matches) {
          detailHost.querySelector('#pl-detail')?.scrollIntoView({block:'start'});
        }
        resync();
        return;
      }
      openRunId = target;
      position.pinnedRun = openRunId;
      delete position.pipelineMiss;
      position.revealRun = openRunId;
      refresh();
    };
    root.querySelectorAll('[data-open-run]').forEach(b => b.onclick = () => selectRun(b));

    const same = () => alive() && wanted === openRunId;
    const busy = () => operating || modalOpen() || document.hidden;
    // 推送只包含最近五条。显式读取列表与选中详情，筛选与展开状态仍留在本页。
    let reading = false;
    const stale = document.createElement('span');
    stale.className = 'pl-sync-error';
    stale.setAttribute('role','status');
    stale.hidden = true;
    stale.textContent = '同步中断，保留上次结果。稍后自动重试。';
    sseBadge?.after(stale);
    resync = async () => {
      if (tab || reading || !same() || busy()) return;
      reading = true;
      try {
        const [runs,next] = await Promise.all([
          api.pipelineRuns(pid, { signal }),
          wanted && detailHost && (!isClosed(detail || {}) || detail?.status==='failed' || detail?.cancelled)
            ? api.pipelineRun(wanted, { signal }) : detail,
        ]);
        if (!same() || busy()) return;
        if (next && (next.id !== wanted || next.project_id !== pid)) throw new Error('目标运行已变化');
        if (next && !runs.some(r=>r.id===wanted) && runs.length >= 100) runs.push(next);
        stale.hidden = true;
        if (JSON.stringify(runs)!==JSON.stringify(position.runList)) {
          const oldRail = root.querySelector('[data-run-query]')?.closest('.flow-runs');
          if (!modern || !oldRail || !runs.length || (wanted && !runs.some(r=>r.id===wanted))) return refresh();
          position.stopRail?.();
          const focused = oldRail.querySelector(':focus');
          const cursor = focused?.selectionStart;
          oldRail.outerHTML = runRail(runs, wanted, progressBar, RUN_TONE);
          mountRail(root, position, signal);
          root.querySelectorAll('[data-open-run]').forEach(b => b.onclick = () => selectRun(b));
          root.querySelector('[data-flow-refresh]').onclick = refresh;
          if (focused) {
            const fresh = root.querySelector(focused.dataset.openRun ? `[data-open-run="${focused.dataset.openRun}"]`
              : focused.dataset.runFilter ? `[data-run-filter="${focused.dataset.runFilter}"]` : '[data-run-query]');
            fresh?.focus({preventScroll:true});
            if (cursor != null) fresh?.setSelectionRange(cursor,cursor);
          }
          position.runList = runs;
          const busyIds = new Set(runs.filter(r=>!isClosed(r)).map(r=>r.episode_id));
          for (const opt of root.querySelectorAll('#pl-ep option[value]')) {
            if (!opt.value) continue;
            opt.disabled = busyIds.has(Number(opt.value));
            opt.textContent = opt.textContent.replace(/（已有未结束的运行）$/, '') + (opt.disabled ? '（已有未结束的运行）' : '');
          }
        }
        if (next && JSON.stringify(next)!==JSON.stringify(detail)) paint(next);
      } catch {
        if (same()) stale.hidden = false;
      } finally { reading = false; }
    };

    function paint(next) {
      const host = detailHost;
      const active = host.querySelector(':focus');
      const current = active?.closest('[data-pl-key]')?.dataset.plKey;
      const keep = ['.pl-events','.flow-peers','.flow-alerts>div'].map(sel=>[sel,host.querySelector(sel)?.scrollTop]);
      const diagnoses = new Set([...host.querySelectorAll('.pl-diag[open]')].map(el=>el.closest('[data-pl-key]').dataset.plKey));
      detail = next;
      eventLabels = detail.event_labels || {};
      host.innerHTML = detailHtml(detail);
      const card = host.querySelector('#pl-detail');
      const select = key => {
        const slot = card.querySelector('[data-current-detail]');
        if (!slot || !key) return;
        slot.innerHTML = nodeRows(detail,store.can('job:submit'),key);
      };
      if (modern) {
        select(card.querySelector('[data-current-node]')?.dataset.currentNode);
        bindFlowMap(card, () => detail.nodes, item => {
          position.nodes ??= {};
          position.nodes[detail.id] = item.node_key;
          select(item.node_key);
        });
        bindNodeBrowser(card,detail,position,match=>nodeRows(detail,store.can('job:submit'),match));
        card.querySelectorAll('[data-live-fold]').forEach(fold => {
          fold.addEventListener('toggle', () => {
            if (fold.isConnected) position[fold.dataset.liveFold] = fold.open;
          });
        });
      }
      card.querySelector('[data-event-issues]')?.addEventListener('click', e => {
        const pressed = e.currentTarget.getAttribute('aria-pressed')==='true';
        position.issueRun = pressed ? null : detail.id;
        e.currentTarget.setAttribute('aria-pressed',String(!pressed));
      });
      card.addEventListener('click', e => {
        const id = Number(e.target.closest('[data-pl-jump]')?.dataset.plJump);
        if (!id) return;
        const node = detail.nodes.find(n=>n.id===id);
        if (!node) return;
        if (modern) {
          position.nodes ??= {};
          position.nodes[detail.id] = node.node_key;
          card.querySelector('[data-flow=live]').innerHTML = flowMap(detail.nodes,node.node_key,true);
          revealMapSelection(card);
          select(node.node_key);
        }
        const row = [...card.querySelectorAll('[data-pl-key]')].find(el=>el.dataset.plKey===node.node_key);
        if (row) {
          row.tabIndex = -1;
          row.focus({preventScroll:true});
          row.scrollIntoView({block:'center'});
        }
      });
      for (const el of card.querySelectorAll('.pl-diag')) {
        if (diagnoses.has(el.closest('[data-pl-key]').dataset.plKey)) el.open = true;
      }
      for (const [sel,top] of keep) {
        const el = card.querySelector(sel);
        if (el && top) el.scrollTop = top;
      }
      if (active) {
        const parent = current ? [...card.querySelectorAll('[data-pl-key]')].find(n=>n.dataset.plKey===current) : card;
        const attr = active.getAttributeNames().find(a=>a.startsWith('data-'));
        const fresh = attr ? [...(parent?.querySelectorAll('['+attr+']') || [])].find(el=>el.getAttribute(attr)===active.getAttribute(attr)) : null;
        fresh?.focus({preventScroll:true});
        if (fresh && active.selectionStart != null) fresh.setSelectionRange(active.selectionStart,active.selectionEnd);
      }
      if (position.revealRun === detail.id) {
        delete position.revealRun;
        if (!modern || matchMedia('(max-width:1040px)').matches) card.scrollIntoView({block:'start'});
      }
      revealPipelineRun(host, detail, position);
    }
    async function loadInitial() {
      reading = true;
      try {
        const next = position.runList?.find(r => r.id === wanted && Array.isArray(r.nodes) && Array.isArray(r.events))
          || await api.pipelineRun(wanted, { signal });
        if (!same() || !detailHost.isConnected) return;
        if (next.id !== wanted || next.project_id !== pid) throw new Error('运行不属于当前项目，请刷新。');
        paint(next);
      } catch (e) {
        if (!same() || !detailHost.isConnected) return;
        detailHost.innerHTML = errorBox('这次运行', e);
        detailHost.querySelector('[data-retry]')?.addEventListener('click', refresh);
      } finally { reading = false; }
    }
    if (detailHost && openRunId) void loadInitial();
    if (tab===0 && position.runList) pollWhileVisible(resync, 12000, signal);
    // 「去生成中心／去审核」只是跳转：看成本、日志、产物与签字都在东家模块
    detailHost?.addEventListener('click', e => {
      const button = e.target.closest('[data-go-generate],[data-go-review],[data-fix-shot],[data-fix-document],[data-pl-model]');
      if (!button || !detail || !alive() || wanted !== openRunId) return;
      const { goGenerate, goReview, docId } = button.dataset;
      const scope = { project_id: pid, episode_id: detail.episode_id };
      if (button.hasAttribute('data-pl-model')) {
        const node=detail.nodes.find(n=>n.id===Number(button.dataset.plModel));
        const capability=modelNodeCapability(node);
        if (capability && detail.project_id===pid && pid===store.currentId && detail.id===wanted) {
          openModelTarget({sub:1,capability,backend:'local'},
            {...scope,module:'pipeline',id:detail.id,node_key:node.node_key});
        }
        return;
      }
      if (button.hasAttribute('data-fix-document')) gotoEntry({...scope, module:'writing',sub:1});
      else if (button.dataset.fixShot) gotoEntry({ ...scope, module:'shot', sub:0, shot_id:Number(button.dataset.fixShot) });
      else if (goGenerate) fromPipeline(detail, { ...scope, module:'generate', sub:0,
        job_id:Number(goGenerate), showLog:button.hasAttribute('data-pl-log') }, button.closest('[data-pl-key]')?.dataset.plKey);
      else if (goReview) gotoEntry({ ...scope, module:'review', sub:1, job_id:Number(goReview) });
      else gotoEntry({ ...scope, module:'review', sub:0, param:docId ? 'doc-' + docId : undefined });
    });

    const act = async (btn, label, fn, okText) => {
      if (operating || !same() || !btn.isConnected) return;
      operating = true;
      let accepted;
      try {
        accepted = await run(label, async () => {
          const receipt = await fn();
          if (receipt?.id !== wanted || receipt?.project_id !== pid) {
            throw new Error('未确认本次运行结果，请先刷新核对。');
          }
        }, {btn});
      } finally { operating = false; }
      if (!same()) return;
      if (!accepted) { resync(); return; }
      // 保持旧按钮锁定到刷新交接完成，避免紧接成功回执的第二次提交。
      operating = true;
      detailHost.querySelectorAll('[data-advance],[data-pause],[data-cancel],[data-retry-node]')
        .forEach(b => { b.disabled = true; });
      if (btn.hasAttribute('data-retry-node')) {
        // 重试复查通过时，切换到下一个待处理节点。失败时仍能立即查看原问题。
        if (position.nodes) delete position.nodes[wanted];
        position.revealRun = wanted;
      }
      notice = okText;
      noticeKey = `${pid}:0`;
      if (position.filter !== 'all') position.filter = 'all';
      refresh();
    };
    detailHost?.addEventListener('click', async event => {
      const btn = event.target.closest('[data-advance],[data-pause],[data-cancel],[data-retry-node]');
      if (!btn || !detail || !same() || operating) return;
      if (btn.hasAttribute('data-advance')) {
        const sync = detail.paused || detail.cancelled;
        return act(btn,sync ? '同步' : '推进', () => api.advancePipelineRun(wanted),
          sync ? '已同步结果，未改变运行状态。' : '已推进一轮，后续按依赖自动执行。');
      }
      if (btn.hasAttribute('data-pause')) {
        return detail.paused
          ? act(btn,'恢复',()=>api.resumePipelineRun(wanted),'已恢复，已完成节点保留。')
          : act(btn,'暂停',()=>api.pausePipelineRun(wanted),'已暂停自动派发，已排队的作业仍可执行。');
      }
      if (btn.hasAttribute('data-cancel')) {
        if (await confirmDanger({
          title: `取消运行 #${wanted}`,
          body: '未开始的节点会取消，已派发的作业将尽量安全停止。保留已有产物和签字。取消后无法恢复。',
          okText: '取消运行',
        })) await act(btn,'取消',()=>api.cancelPipelineRun(wanted,'在产线中心取消'),'这条运行已取消。');
        return;
      }
      const node = detail.nodes.find(n=>n.id===Number(btn.dataset.retryNode));
      if (!node?.retryable || !store.can('job:submit')) return;
      const consequence = node.job_id
        ? `将按作业 #${node.job_id} 的原参数另建一次作业，可能增加执行机时和费用。${detail.paused ? '本次补交会立即排队，其他节点仍暂停。' : ''}`
        : detail.paused ? '节点将重置为待执行。恢复后可能派发作业并产生费用。'
          : '重新检查并执行此节点。条件满足时可能按冻结输入派发本节点和后续作业，产生费用。';
      if (await confirmDanger({
        title:'只重试这一格',
        body:`运行 #${wanted} · <b>${escapeHtml(node.label)}</b><br>${consequence}保留已有产物和签字。`,
        okText:'重试', danger:false,
      })) await act(btn,'重试',()=>api.retryPipelineNode(node.id, node.retry_count),'已提交单节点重试，请核对最新执行结果。');
    });

    if (modern) {
      mountPipelineEditor(root, pid, store.currentEpisodeId, preflightHtml, view => {
        openRunId = view.id;
        position.filter = 'all';
        position.query = '';
        position.horizontal = position.scroll = 0;
        notice = '运行已发起，可在流程图中查看进度。';
        noticeKey = `${pid}:0`;
        if (currentSubTab('pipeline', TABS) === 0) refresh();
        else gotoEntry({ module:'pipeline', sub:0 });
      }, signal);
      return closeEs;
    }

    // ---- 发起运行弹窗 ----
    const modal = root.querySelector('#pl-modal');
    if (!modal) return closeEs;
    let submitting = false;
    const openModal = () => {
      const err = modal.querySelector('#pl-modal-err');
      err.hidden = true;
      if (submitting || !modal.hidden) return;
      modal.hidden = false;
      okBtn.disabled = true;
      const ep = modal.querySelector('#pl-ep');
      const available = [...ep.options].filter(o=>!o.disabled);
      ep.value = (available.find(o=>Number(o.value)===store.currentEpisodeId) || available[0])?.value || '';
      modal.querySelector('#pl-ep')?.focus();
      checkPreflight();
    };
    const closeModal = () => { if (!submitting) modal.hidden = true; };
    const preBox = modal.querySelector('#pl-pre');
    const okBtn = modal.querySelector('[data-pl-ok]');
    const checkPreflight = async () => {
      const episodeId = Number(modal.querySelector('#pl-ep').value);
      const templateId = Number(modal.querySelector('#pl-tpl').value);
      const req = ++preReqId;      // 连改两次集／模板：旧响应不许盖掉新的一次
      if (!episodeId || !templateId || modal.querySelector('#pl-ep').selectedOptions[0]?.disabled) {
        preBox.innerHTML = '<p class="hint">请先选择空闲分集和可用模板。</p>';
        okBtn.disabled = true;
        return;
      }
      okBtn.disabled = true;
      preBox.innerHTML = '<p class="hint">正在做生产前检查…</p>';
      try {
        // 走统一预检（`GET /api/projects/{p}/precheck`）：它内部就是 `pipeline.preflight`，
        // 但翻成了三档条目并带上跳转——于是发起弹窗与工作台看到的是同一张清单，
        // 不会再出现"弹窗说能发起、点下去吃 422"那种界面骗人的事。
        const data = await api.precheckEpisode(store.current.id, episodeId, templateId);
        if (req !== preReqId || !preBox.isConnected) return;
        preBox.innerHTML = preflightHtml(data);
        // 禁不禁只认服务端那句 `can_start`（= 一条阻塞都没有），页面不自己数
        okBtn.disabled = data.can_start !== true;
      } catch (e) {
        if (req !== preReqId || !preBox.isConnected) return;
        preBox.innerHTML = `<p class="pl-err">暂时无法核对预检结果，尚未发起。${escapeHtml(e.message || e)}</p>
          <button class="btn sm" data-precheck-again>重试预检</button>`;
        okBtn.disabled = true;
        preBox.querySelector('[data-precheck-again]').onclick = checkPreflight;
      }
    };
    // 清单里的「去这一镜／去处理」：先收弹窗再跳，不然人落在目标页上还被一层蒙着
    bindPreflightLinks(modal, closeModal);
    modal.querySelector('#pl-ep')?.addEventListener('change', checkPreflight);
    modal.querySelector('#pl-tpl')?.addEventListener('change', checkPreflight);
    bindModalDismiss(modal, closeModal);
    modal.querySelector('[data-pl-cancel]').addEventListener('click', closeModal);
    modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(); });
    root.querySelectorAll('[data-new-run]').forEach((b) => b.addEventListener('click', openModal));
    okBtn.addEventListener('click', async () => {
      if (submitting || okBtn.disabled || modal.hidden || !modal.isConnected || store.currentId !== pid) return;
      const err = modal.querySelector('#pl-modal-err');
      const episodeId = Number(modal.querySelector('#pl-ep').value);
      const templateId = Number(modal.querySelector('#pl-tpl').value);
      if (!episodeId || !templateId) {
        return fieldError(modal.querySelector(episodeId ? '#pl-tpl' : '#pl-ep'),
          episodeId ? '先选一个模板。' : '先选一集。', err);
      }
      submitting = okBtn.disabled = modal.querySelector('.modal-body').inert = true;
      try {
        const body = { episode_id: episodeId, template_id: templateId };
        const attempt = await attemptFor({ project_id: pid, ...body }, 'pipeline');
        if (!modal.isConnected || store.currentId !== pid) return;
        const view = await api.createPipelineRun(pid, { ...body, idempotency_key: attempt.key });
        if (!view?.id || view.project_id !== pid || view.episode_id !== episodeId || view.template_id !== templateId) {
          throw new Error('运行回执与本次选择不符，请先核对运行列表。');
        }
        attempt.clear();
        if (!modal.isConnected || store.currentId !== pid) return;
        openRunId = view.id;
        modal.hidden = true;
      } catch (e) {
        // 409／422 的原话就在弹窗里说，别让人关了弹窗再猜
        err.textContent = e.message || '没发起成功。';
        err.hidden = false;
        return;
      } finally {
        submitting = okBtn.disabled = modal.querySelector('.modal-body').inert = false;
      }
      notice = '运行已发起，worker 的节拍会按依赖往下走。';
      noticeKey = `${store.current.id}:0`;
      refresh();
    });
    return closeEs;
  },
};
