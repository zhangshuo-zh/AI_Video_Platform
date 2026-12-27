/** 编排只呈现工作分工，配置由模型中心维护，签字由审核中心核验。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { gotoEntry } from '../goto.js';
import { getParam, currentSubTab, syncAgentRun } from '../navstate.js';
import { bindSubChips, confirmDanger, escapeHtml, subChipRow } from '../util.js';
import { agentLinks, bindAgentLinks } from '../workspace/agent-links.js';
import { mountAgentEditor } from './agent-editor.js';
import { chatgptPlanCard, mountChatGPTPlan } from './chatgpt-plan.js';

const SUBS = ['工作台', '智能体配置'];
const esc = v => escapeHtml(String(v ?? ''));
const icon = name => `<svg aria-hidden="true"><use href="#ic-${name}"/></svg>`;
const chip = (tone, text) => `<span class="chip ${tone}">${esc(text)}</span>`;
const HEALTH_TONE = {ok:'green', missing:'red', unknown:'amber', unconfigured:'gray', unregistered:'red'};
const TONE = {completed:'green', succeeded:'green', awaiting_approval:'amber', running:'blue',
  approved:'blue', planning:'blue', failed:'red', expired:'red'};
const ended = r => r.finished_at || ['cancelled','completed','failed'].includes(r.status);
function eventLabel(type, d) {
  return d.event_labels?.[type] || type;
}

const QUICK_TEMPLATES = [
  {
    id: 'preflight',
    title: '单集备料与缺口巡检',
    badge: '只读预检',
    tone: 'green',
    desc: '盘点指定集缺失的角色、场景、道具及产线阻塞项，生成生产准备报告。',
    goal: '盘点当前集缺少哪些角色、场景与道具资产，列出所有会阻塞产线的准备项。',
  },
  {
    id: 'shot-audit',
    title: '分镜进度与异常镜头巡检',
    badge: '只读巡检',
    tone: 'green',
    desc: '巡检单集九阶段进度，汇总缺参考图、生成失败、待返工与待审镜头清单。',
    goal: '巡检当前集的分镜生产进度，汇总缺参考图、生成失败与待返工的异常镜头清单。',
  },
  {
    id: 'audio-audit',
    title: '对白与配音缺口巡检',
    badge: '只读巡检',
    tone: 'green',
    desc: '识别单集含台词但尚未生成配音的分镜，统计音频片段状态与缺失说话人。',
    goal: '巡检当前集所有带台词的分镜，列出尚未建立或生成配音的对白缺口与音频状态统计。',
  },
  {
    id: 'consistency-scan',
    title: '项目设定与资产矛盾扫描',
    badge: '审阅写入 · 需审批',
    tone: 'amber',
    desc: '全项目扫描资产别名冲突、分镜漏绑与设定矛盾，写入设定中心审阅列表。',
    goal: '对当前项目执行设定与资产一致性矛盾扫描，并将新发现的矛盾项写入设定中心审阅列表。',
  },
  {
    id: 'asset-register',
    title: '缺口角色识别与资产建档',
    badge: '正式写入 · 需审批',
    tone: 'amber',
    desc: '检查单集分镜缺口，为缺失角色起草正式资产登记单并送审入库。',
    goal: '盘点当前集缺失的角色资产，并为缺失角色起草正式资产登记单等待审核中心批准。',
  },
  {
    id: 'char-bio',
    title: '缺口角色履历与设定扩写',
    badge: '文本作业 · 需审批',
    tone: 'blue',
    desc: '结合单集备料缺口，提交文本生成作业起草角色人物小传与一致性描述。',
    goal: '盘点当前集缺哪些角色资产，并提交文本生成作业为缺失角色起草人物履历与视觉设定描述。',
  },
];


const HEALTH_SHORT = {
  ok: '可用', missing: '未就绪', unknown: '待探测', unconfigured: '未配置',
  unregistered: '未登记',
};

/** 规划推理通道摘要：表内只放标准短态与密钥计价，长说明收进 title 与卡片问号气泡。 */
function legsHtml(configs) {
  if (!configs || !configs.cards) {
    return '<p class="hint">推理通道详细状态需要系统配置权限；当前角色可查看自己的任务记录。</p>';
  }
  const shortResident = (text) => {
    if (!text) return '—';
    const idx = text.indexOf('（');
    return idx > 0 ? text.slice(0, idx) : text;
  };
  const rows = configs.cards.map((c) => {
    const secretText = c.key_env
      ? `${c.key_env}（${c.secret_present ? '已配置' : '未配置'}）`
      : '无需密钥';
    const costShort = !c.cost_note ? '—'
      : c.cost_note.includes('不计费') ? '本地不计费'
      : c.cost_note.split('：').slice(-1)[0].trim();
    return `<tr>
      <td class="ag-nowrap"><b>${escapeHtml(c.backend_label)}</b>
        <span class="ax-tag">${c.is_default ? '默认 · ' : ''}${c.enabled ? '已启用' : '未启用'}</span></td>
      <td>${c.configured ? escapeHtml([c.provider, c.model].filter(Boolean).join(' / '))
        : '<span class="t-desc">未配置默认模型</span>'}</td>
      <td><span title="${escapeHtml(c.health_detail || '未检查')}">${chip(HEALTH_TONE[c.health_state] || 'gray',
        HEALTH_SHORT[c.health_state] || '待探测')}</span></td>
      <td data-field="服务端点"><span class="t-desc">${escapeHtml(c.endpoint || '—')}</span></td>
      <td data-field="驻留状态"><span class="t-desc" title="${escapeHtml(c.resident || '')}">${escapeHtml(shortResident(c.resident))}</span></td>
      <td data-field="密钥与计价"><div class="ag-cred">${escapeHtml(secretText)}</div>
        <div class="t-desc" title="${escapeHtml(c.cost_note || '')}">${escapeHtml(costShort)}</div></td>
      <td class="ag-act-col"><button class="btn bridge sm ag-nowrap" data-goto-models="${escapeHtml(c.backend)}"
        >${c.configured ? '查看' : '配置'}${escapeHtml(c.backend_label)}引擎 <span class="bridge-arrow" aria-hidden="true">→</span></button></td>
    </tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="ag-legs-table" data-ops="compact" aria-label="规划推理通道">
    <thead><tr><th>推理通道</th><th>已配置模型</th><th>配置检查</th><th>服务端点</th>
      <th>驻留状态</th><th>密钥与计价</th><th class="ag-act-col">操作</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function eventText(ev) {
  const p = ev.payload || {};
  switch (ev.event_type) {
    case 'run_created': return `目标「${String(p.goal || '').slice(0, 40)}」`;
    case 'plan_requested': return `排队作业 #${p.job_id}（提示词 ${p.chars || 0} 字）`;
    case 'plan_ready': return `${p.steps} 步：${(p.tools || []).join(' → ')}`;
    case 'approval_requested': return `第 ${p.seq} 步 ${p.tool_code || ''}·风险 ${p.risk || ''}`;
    case 'job_submitted': return `第 ${p.seq} 步排入作业 #${p.job_id}`;
    case 'step_succeeded': return `第 ${p.seq} 步 ${p.tool_code || ('作业 #' + p.job_id) || ''}`;
    case 'step_failed': return `第 ${p.seq} 步失败：${p.code || ''}`;
    case 'run_cancelled': return p.voided_steps ? `同时作废 ${p.voided_steps} 步` : '';
    case 'run_failed': return `${p.code || ''}：${String(p.message || '').slice(0, 60)}`;
    default: return JSON.stringify(p).slice(0, 90);
  }
}


function templates() {
  const symbols = ['sub-doc-check','sub-film','sub-mic','sub-network','assets','sub-script'];
  return `<aside class="card ax-library" tabindex="-1">
    <div class="ax-line"><h2>快捷制片任务</h2><span>选择后可编辑</span></div>
    <div class="ax-presets">${QUICK_TEMPLATES.map((t,i) => `<button type="button" class="ag-tpl-item"
      data-ag-tpl="${t.id}" ${store.can('job:submit') ? '' : 'disabled'} title="${esc(t.desc)}">
      <span class="ax-symbol ${t.tone}">${icon(symbols[i])}</span>
      <div><b>${esc(t.title)}</b><p>${esc(t.badge)}</p></div>
      <span aria-hidden="true">↗</span></button>`).join('')}</div>
    <p class="ax-caption">${store.can('job:submit') ? '云端规划可能计费。实际步骤以计划为准，写入或付费动作须人工审批。' : '当前账号可查看模板，创建任务需要作业提交权限。'}</p>
  </aside>`;
}

function overview(ov) {
  const c = ov.counts;
  const metric = (name, value, title, attr='', note='') => {
    const el = attr ? 'button' : 'div';
    return `<${el} class="ax-metric" ${attr}>${icon(name)}<span>${title}${note}</span>
      <strong class="stat-n">${esc(value ?? '—')}</strong></${el}>`;
  };
  return `<div class="card ax-summary"><div class="ax-metrics">
    ${metric('sub-queue',c.runs,'可见任务','','<small>近 200 条</small>')}
    ${metric('sub-pulse',c.active,'进行中','','<small>近 200 条</small>')}
    ${metric('sub-shield-check',c.needs_signature ?? c.awaiting_approval,'待签步骤',store.can('review:read') ? 'data-ax-inbox' : '')}
    ${metric('sub-cpu',`${c.usable_configs}/${c.total_configs}`,'配置就绪','data-ax-config')}
    </div><details data-fold="scope"><summary>可见项目 · 近期任务取最新 200 条</summary><div class="tip-desc">${esc(ov.caliber)}</div></details></div>`;
}

function workspace() {
  return `<div data-ax-ov></div>
    <div class="ax-layout">
      <div class="card ax-queue">
        <div class="ax-line ax-switch">
          <button data-ax-mode="runs">本项目任务</button>
          ${store.can('review:read') ? '<button data-ax-mode="pending">人工审批 <span data-pending-count></span></button>' : ''}
          <button class="btn sm ax-shortcut" data-templates>选模板 ↓</button>
        </div>
        <div class="ax-find"><label>${icon('search')}<input type="search" aria-label="搜索已加载的目标、编号、工具" title="按目标、编号、工具或错误搜索" placeholder="搜索任务" data-ax-search></label>
          <span data-ax-total></span></div>
        <div class="ax-filters" data-ax-filters></div>
        <div data-ax-list><div class="ax-caption" role="status">正在读取任务…</div></div>
      </div>
      ${templates()}
    </div>${chatgptPlanCard()}<div id="ag-modal-slot"></div>`;
}

function configPane() {
  if (!store.can('system:config')) return '<p class="hint">查看通道与工具目录需要系统配置权限。</p>';
  return `<div class="card ax-config">
    <div class="ax-line"><h2>规划通道与角色分工</h2><button class="btn sm" data-goto-models="policy">场景调用策略 →</button></div>
    <div class="ax-roles">${[
      ['agents','规划智能体','按默认文本通道拆解目标'],
      ['sub-route','执行器','按计划依次调用授权工具'],
      ['sub-shield-check','人工审批','核对写入、付费动作与外发数据'],
      ['generate','生成中心','执行已提交的作业，回传结果'],
    ].map(([name,role,what]) => `<div>${icon(name)}<b>${role}</b><span>${what}</span></div>`).join('')}</div>
    <div data-ax-legs>正在检查通道…</div>
      <p class="ax-caption">通道按本机配置检查。实际连通性请在模型中心验证，场景建议与本次规划路线请在发起前核对。</p>
    </div>
    <div class="card ax-config"><div class="ax-line"><h2>授权工具</h2>
      <div class="ax-filters" data-ax-risk></div></div><div data-ax-tools>正在读取工具…</div></div>`;
}

function catalog(tools, filter) {
  const items = Object.entries(tools.items).filter(([,t]) => !filter || (t.risk === 'read' ? 'auto' : 'review') === filter);
  return `<div class="table-wrap"><table class="ag-tools-table" data-ops="compact" aria-label="授权工具能力目录">
    <thead><tr><th>工具名称与标识</th><th>执行方式</th><th>风险等级</th><th>数据外发范围</th><th>验收标准</th></tr></thead>
    <tbody>${items.map(([code,t]) => `<tr><td><b>${esc(t.label)}</b><code>${esc(code)}</code></td>
      <td>${t.risk === 'read' ? '自动执行' : '人工放行'}</td>
      <td>${chip(t.risk === 'read' ? 'green' : 'amber', t.risk_label)}</td>
      <td data-field="数据外发范围">${esc(t.data_out)}</td>
      <td data-field="验收标准">${esc(t.verify)}</td></tr>`).join('')}</tbody></table></div>
    <p class="ax-caption">每次计划最多 ${esc(tools.max_plan_steps)} 步 · ${esc(tools.forbidden)}</p>`;
}

const dateText = raw => esc((raw || '').replace('T',' ').slice(0,16));
const progress = n => n == null ? '' : ` · ${Math.round(Math.min(1, Math.max(n,0))*100)}%`;
const scope = r => {
  if (!r.episode_id) return '整个项目';
  const ep = r.project_id === store.currentId && store.episodes.find(e => e.id === r.episode_id);
  return ep ? `第 ${ep.seq} 集 · ${ep.title}` : `集 #${r.episode_id}`;
};
const project = s => projectLabel(store.projects.find(p => p.id === s.project_id), store.projects) || `项目 #${s.project_id}`;

function status(s) {
  if (s.status === 'awaiting_approval') {
    if (s.approval_expired) return '审批已超时';
    if (s.decision) return '已签 · 等待处理';
  }
  return s.status_label || s.status;
}
function badge(s) {
  return chip(TONE[s.status] || 'gray', status(s));
}
function review(s, r) {
  if (s.decision || s.approval_expired || s.status !== 'awaiting_approval') return '';
  return store.can('review:read') ? `<button class="btn bridge sm" data-goto-review="2"
    data-step-id="${s.id}" data-run-id="${s.run_id}" data-project-id="${r.project_id}"
    data-episode-id="${r.episode_id || ''}">${r.project_id !== store.currentId ? '切换项目 · ' : ''}去审核中心 →</button>`
    : '<span>请联系有审核权限的成员</span>';
}
function job(r, id, label, n) {
  if (!id) return '—';
  const title = `作业 #${id}`;
  return (store.can('job:read') ? `<button class="btn sm" data-goto-job="${id}" data-run-id="${r.id}">${title} ↗</button>` : title)
    + `<span class="ax-tag">${esc(label)}${progress(n)}</span>`;
}

function inbox(s) {
  return `<article class="ax-sign"><div class="ax-line">${chip('amber', s.risk_label)}
    <b>${esc(s.tool_label)}</b> #${s.run_id} · 第 ${s.seq} 步 ${s.paused ? chip('gray','已暂停') : ''}</div>
    <strong>${esc(s.goal)}</strong><div>${esc(project(s))} · ${esc(scope(s))}</div>
    <div class="ax-line"><span>审批截止 ${dateText(s.approval_expires_at)}</span>${s.decision || s.approval_expired ? badge(s) : review(s,s)}</div></article>`;
}

function trail(r) {
  if (!r.steps.length) return `<span>${esc(r.plan_job?.status_label || r.status_label)}${progress(r.plan_job?.progress)}</span>`;
  const count = r.step_counts.succeeded || 0;
  return `<span class="ax-track"><span>成功 ${count} / ${r.steps.length}</span>
    <span class="ax-rail" aria-hidden="true">${r.steps.map(s => `<i class="${TONE[s.status] || 'gray'}"></i>`).join('')}</span></span>`;
}

function runRow(r, expanded) {
  const s = r.current_step;
  const last = r.steps.find(t => t.status === 'failed' || t.status === 'expired');
  const current = s ? `第 ${s.seq} 步 · ${s.tool_label}${progress(s.job_progress)}`
    : last?.error_message || (r.status === 'failed' ? r.plan_job?.error_message : '');
  return `<tr><td><button type="button" data-open-run="${r.id}" aria-expanded="${expanded}">
    <span class="ax-goal"><b>${esc(r.goal)}</b><span>#${r.id} · ${esc(scope(r))} · ${dateText(r.created_at)}</span></span>
    <span class="ax-stage">${badge(r.status === 'awaiting_approval' && s ? s : r)}${current ? `<span>${esc(current)}</span>` : ''}</span>
    ${trail(r)}<span class="ax-expand">${expanded ? '收起 −' : '详情 ＋'}</span></button></td></tr>`;
}

function stepRow(s, r) {
  const diagnostic = [s.error_code, s.error_message].filter(Boolean).join(' · ');
  return `<tr class="${s.id === r.current_step?.id ? 'ax-current' : ''}">
    <td><b>${s.seq}　${esc(s.tool_label)}</b>
      ${diagnostic ? `<div class="ax-error">${esc(diagnostic)}</div>` : ''}
      <details data-fold="step${s.id}"><summary>参数与结果${s.retry_count ? ' · 已重试 '+s.retry_count+' 次' : ''}</summary>
        <code>${esc(s.tool_code)}</code>
        <pre>${esc(JSON.stringify(s.args,null,2))}</pre>
        ${Object.keys(s.result || {}).length ? `<pre>${esc(JSON.stringify(s.result,null,2))}</pre>` : '暂无结果'}</details></td>
    <td>${esc(s.risk_label)}<span class="ax-tag">${s.risk === 'read' ? '自动执行' : '审核中心放行'}</span></td>
    <td>${badge(s)}</td><td>${job(r,s.job_id,s.job_status_label,s.job_progress)}</td></tr>`;
}

function detailHtml(d) {
  const {steps, failure, events, model_snapshot:model, plan_job:plan} = d;
  const approval = steps.find(s => s.status === 'awaiting_approval');
  const minutes = Number(d.approval_valid_seconds) / 60;
  const duration = minutes % 1 ? d.approval_valid_seconds+' 秒' : minutes % 60 ? minutes+' 分钟' : minutes/60+' 小时';
  const tip = approval?.approval_expired ? '审批已超时，等待执行器核对' : approval?.decision ? '已签字，等待执行器处理'
    : approval ? `第 ${approval.seq} 步 · ${esc(approval.tool_label)} · 审批截止 ${dateText(approval.approval_expires_at)}` : '';
  const retry = ended(d) && ['failed','cancelled'].includes(d.status) && store.can('job:submit');
  const disabled = !store.can('job:cancel') || ended(d);
  return `<section class="ax-detail" id="ag-run-detail" data-run-id="${d.id}">
    <div class="ax-line"><h3>任务 #${d.id}</h3>${badge(d)}<div class="ax-push">
      ${disabled ? '' : `<button class="btn sm" data-ax-action="${d.paused ? 'resume':'pause'}">${d.paused ? '继续执行':'暂停推进'}</button>
      <button class="btn sm ax-error" data-ax-action="cancel">取消任务</button>`}
      ${retry ? `<button class="btn sm" data-ag-replan="${esc(d.goal)}" data-ag-episode="${d.episode_id || ''}">沿用目标重新规划</button>` : ''}
      <button class="btn sm" data-ax-close>收起</button></div></div>
    <strong>${esc(d.goal)}</strong>
    <div class="ax-meta">${esc(scope(d))} · ${esc([({cloud:'云端',local:'本地'})[model?.backend],model?.provider,model?.model].filter(Boolean).join(' / ') || '规划通道待定')}
      ${minutes ? ` · 审批有效期 ${duration}` : ''}
      ${d.plan_job_id ? ` · 规划${job(d,d.plan_job_id,plan?.status_label,plan?.progress)}` : ''}</div>
    ${d.paused && !ended(d) ? '<div class="ax-alert">推进已暂停，已提交的作业可能仍在执行。</div>' : ''}
    ${approval ? `<div class="ax-alert ax-line"><b>${tip}</b>${review(approval,d)}</div>` : ''}
    ${failure || d.status === 'failed' ? `<div class="ax-alert ax-error" role="alert">
      <b>${esc(failure?.where || '执行')}失败 · ${esc(failure?.code)}</b>
      <div>${esc(failure?.message || '请展开执行记录检查失败原因。')}</div>
      ${retry ? '重新规划会新建任务，请先核对已完成的写入和作业，避免重复。' : ''}</div>` : ''}
    ${d.cancelled ? `<div class="ax-alert">${esc(d.cancel_reason || '已停止后续步骤')} · 已完成的写入和已提交的作业请单独核对。</div>` : ''}
    ${agentLinks(d)}
    ${steps.length ? `<div class="table-wrap"><table class="ax-steps"><thead><tr><th>执行步骤</th><th>分工与风险</th><th>状态</th><th>关联作业</th></tr></thead>
      <tbody>${steps.map(s => stepRow(s,d)).join('')}</tbody></table></div>` : '<div class="ax-caption">暂无可执行步骤</div>'}
    <details data-fold="events${d.id}"><summary>执行记录 · 最近 ${events.length} 条</summary>
      ${events.map(e => `<div class="ax-event"><time>${dateText(e.created_at)}</time><b>${esc(eventLabel(e.event_type,d))}</b>
        <span>${esc(eventText(e))}</span></div>`).join('')}</details>
  </section>`;
}

const filters = [
  ['','全部', () => true],
  ['attention','审批中', r => r.status === 'awaiting_approval'],
  ['active','进行中',r => ['running','planning'].includes(r.status)],
  ['failed','异常',r => r.status === 'failed'],
  ['paused','已暂停',r => r.status === 'paused'],
  ['finished','已结束',r => ['completed','cancelled'].includes(r.status)],
];
const PAGE = 8;
const blank = () => ({items:[], query:'', filter:'', page:0, next:null, pages:1});
const find = (row, keyword) => !keyword || [
  '#'+(row.run_id || row.id), row.goal, scope(row), row.run_id ? project(row) : '',
  ...(row.steps || [row]).map(s => [s.tool_label, s.tool_code, s.error_code, s.error_message,
    s.job_id ? '#'+s.job_id : ''].join(' ')),
].join(' ').toLowerCase().includes(keyword.trim().toLowerCase());

function retryBox(message) {
  return `<div class="ax-line ax-alert ax-error" role="alert">${esc(message)}
    <button class="btn sm" data-ax-refresh>重新读取</button></div>`;
}
function replace(el, html) {
  if (el.sourceText === html) return;
  const open = [...el.querySelectorAll('[data-fold][open]')].map(n => n.dataset.fold);
  const active = el.contains(document.activeElement) && document.activeElement;
  const selector = active && [...active.attributes].find(a => a.name.startsWith('data-'));
  const folded = active && active.closest('[data-fold]')?.dataset.fold;
  el.innerHTML = html;
  el.sourceText = html;
  for (const n of el.querySelectorAll('[data-fold]')) n.open = open.includes(n.dataset.fold);
  // 审批按钮都指向同一页。刷新后按项目、任务和步骤找回原项，离队时回到当前列表入口。
  if (active && active.matches('[data-goto-review]')) {
    const { projectId, runId, stepId } = active.dataset;
    const same = [...el.querySelectorAll('[data-goto-review]')].find(({ dataset }) =>
      dataset.projectId === projectId && dataset.runId === runId && dataset.stepId === stepId);
    (same || el.closest('.ax-queue')?.querySelector('[data-ax-mode][aria-pressed="true"]'))?.focus({preventScroll:true});
    return;
  }
  const focus = folded ? `[data-fold="${folded}"] summary` : selector && `[${selector.name}="${CSS.escape(selector.value)}"]`;
  if (focus) el.querySelector(focus)?.focus({preventScroll:true});
}

function drawList(host, state) {
  const q = sel => host.querySelector(sel);
  const pending = state.mode === 'pending';
  const list = state[state.mode];
  const rows = list.items.filter(r => find(r, list.query));
  const filtered = rows.filter(filters.find(([k]) => k === list.filter)[2]);
  const pages = Math.ceil(filtered.length/PAGE);
  list.page = Math.min(list.page, Math.max(0,pages-1));
  const slice = filtered.slice(list.page*PAGE,(list.page+1)*PAGE);
  const id = state.id;
  const block = !id ? '' : `<tr class="ag-detail-row"><td>${state.error ? retryBox(state.error)+'<button class="btn sm" data-ax-close>收起</button>'
    : state.detail ? detailHtml(state.detail) : '<div class="ax-caption" role="status">正在读取运行详情…</div>'}</td></tr>`;
  const empty = !list.ready && !list.error ? '<div class="ax-blank" role="status">正在读取任务…</div>' :
    list.error ? '' : `<div class="ax-blank">${list.query || list.filter
    ? '已加载的记录中没有匹配项。<button class="btn sm" data-ax-clear>清除筛选</button>'
    : pending ? '可见项目暂无审批事项。' : '还没有编排任务，可以从快捷制片任务开始。'}</div>`;
  const body = pending ? slice.map(inbox).join('') : `<div class="table-wrap"><table class="ax-runs" aria-label="编排任务"><tbody>
    ${slice.some(r => r.id === id) ? '' : block}
    ${slice.map(r => runRow(r,r.id === id)+(r.id === id ? block : '')).join('')}</tbody></table></div>`;
  q('[data-ax-total]').textContent = `${pending ? '可见项目 · ' : ''}${filtered.length} / 已加载 ${list.items.length}`;
  if (q('[data-pending-count]')) q('[data-pending-count]').textContent = state.pending.error ? '未更新' : state.pending.needs ?? state.pending.total ?? '—';
  host.querySelectorAll('[data-ax-mode]').forEach(b => b.setAttribute('aria-pressed', b.dataset.axMode === state.mode));
  replace(q('[data-ax-filters]'), pending ? '角标只计有效待签步骤。已签或超时的步骤会保留至执行器处理。'
    : filters.map(([k,label,test]) => `<button data-ax-filter="${k}" aria-pressed="${list.filter===k}">${label} ${rows.filter(test).length}</button>`).join(''));
  replace(q('[data-ax-list]'), (list.error ? retryBox(list.error) : '')+body+(!slice.length && !id ? empty : '')+
    `<div class="ax-page">${pages>1 ? `<button class="btn sm" data-ax-page="-1" ${!list.page?'disabled':''}>上一页</button>
    <span>${list.page+1} / ${pages}</span><button class="btn sm" data-ax-page="1" ${list.page>=pages-1?'disabled':''}>下一页</button>` : ''}
    ${list.next ? '<button class="btn sm" data-ax-more>加载更早记录</button>' : ''}</div>`);
}

function mountCenter(host, signal, config) {
  const q = s => host.querySelector(s);
  const pid = store.currentId;
  const owner = store.user;
  const live = () => !signal.aborted && host.isConnected && owner === store.user && pid === store.currentId;
  const id = Number(getParam('agents'));
  const state = {mode:'runs',runs:blank(),pending:blank(),id:Number.isSafeInteger(id) && id>0 ? id : null};
  const draw = () => drawList(host,state);
  const notice = q('[data-ax-notice]');
  const refreshing = q('.ax-bar [data-ax-refresh]');
  const clock = q('[data-ax-clock]');
  let busy = false, loading = false, detailSeq = 0, revision = 0, toolFilter = '', tools;
  function showTools() {
    replace(q('[data-ax-risk]'), [['','全部工具'],['auto','自动执行'],['review','人工放行']].map(([k,v]) =>
      `<button data-ax-tool="${k}" aria-pressed="${k===toolFilter}">${v}</button>`).join(''));
    replace(q('[data-ax-tools]'), catalog(tools, toolFilter));
  }
  async function readDetail(scroll) {
    const wanted = state.id;
    const token = ++detailSeq;
    if (!wanted) return;
    try {
      const d = await api.agentRun(wanted,{signal});
      if (!live() || token !== detailSeq) return;
      if (d.project_id !== pid || d.id !== wanted) throw new Error('任务不属于当前项目，请切换到来源项目。');
      state.detail = d;
      state.error = '';
    } catch (err) {
      if (!live() || token !== detailSeq) return;
      state.detail = null;
      state.error = '详情读取失败 · '+err.message;
    }
    draw();
    if (scroll) q('.ag-detail-row')?.scrollIntoView({block:'start'});
  }
  function select(wanted) {
    ++detailSeq;
    Object.assign(state,{id:wanted,detail:null,error:''});
    syncAgentRun(wanted);
  }
  function clearPage() {
    state[state.mode].page = 0;
    if (state.id) select(null);
    draw();
  }
  async function loadPage(kind, token, append) {
    const list = state[kind];
    const items = append ? [...list.items] : [];
    let beforeId = append ? list.next : null;
    let total, needs;
    // 从最新一条按游标连续重读已展开的窗口，避免新增任务挤掉跨页记录。
    try {
      for (let n=0; n<(append ? 1 : list.pages); n++) {
        const opts = {signal,beforeId};
        const result = await (kind === 'runs' ? api.agentRuns(pid,opts) : api.agentPending(opts));
        if (!live() || revision !== token) return;
        items.push(...result.items);
        total = result.total;
        needs = result.needs_signature;
        beforeId = result.next_before_id;
        if (!beforeId) break;
      }
      Object.assign(list,{items,total,needs,ready:true,next:beforeId,error:'',pages:append ? list.pages+1 : list.pages});
    } catch (err) {
      if (!live() || revision !== token) return;
      if ([401,403,404].includes(err.status)) Object.assign(list,blank());
      list.error = (items.length && append ? '更早记录加载失败' : '读取失败')+' · '+err.message;
    }
    draw();
  }
  async function readBox(request, paint) {
    try {
      const data = await request;
      if (live()) paint(data);
    } catch (err) {
      if (live()) paint(null,retryBox(err.message));
    }
  }
  async function refresh({append=false, initial=false, force=false}={}) {
    if ((loading || busy) && !force) return;
    const token = ++revision;
    loading = refreshing.disabled = true;
    clock.textContent = '更新中…';
    const tasks = [];
    if (config) {
      tasks.push(readBox(api.agentConfigs({signal}), (c,e) =>
        replace(q('[data-ax-legs]'),e || legsHtml(c))));
      tasks.push(readBox(api.agentTools({signal}), (data,e) => {
        tools = data;
        if (e) {
          replace(q('[data-ax-risk]'),'');
          replace(q('[data-ax-tools]'),e);
        } else showTools();
      }));
    } else if (append) tasks.push(loadPage(state.mode,token,true));
    else {
      if (store.can('system:config')) tasks.push(readBox(api.agentOverview({signal,summary:true}),
        (data,e) => { if (revision === token) replace(q('[data-ax-ov]'), e || overview(data)); }));
      tasks.push(loadPage('runs',token,false));
      if (store.can('review:read')) tasks.push(loadPage('pending',token,false));
      if (state.id) tasks.push(readDetail(false));
    }
    await Promise.all(tasks);
    if (!live() || revision !== token) return;
    if (initial && state.id) q('.ag-detail-row')?.scrollIntoView({block:'start'});
    loading = refreshing.disabled = false;
    clock.textContent = state.runs.error || state.pending.error || state.error || q('[data-ax-list] [data-ax-refresh],[data-ax-ov] [data-ax-refresh],.ax-config [data-ax-refresh]') ?
      '部分数据未更新' : '更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
  }
  async function change(action, button) {
    const d = state.detail;
    if (busy || !d || ended(d) || !store.can('job:cancel')) return;
    busy = true;
    let submitted = false;
    const name = {pause:'暂停',resume:'继续',cancel:'取消'}[action];
    try {
      if (action === 'cancel' && !await confirmDanger({scope:host,returnFocus:button,
        title:`取消任务 #${d.id}？`,okText:'确认取消',
        body:`${esc(d.goal)}<br>未执行步骤与待签请求将作废，无法恢复此任务。已写入的内容不会撤销，已提交的作业请到生成中心核对。`})) return;
      if (!live() || state.id !== d.id || !button.isConnected) return;
      notice.textContent = `正在${name}任务 #${d.id}…`;
      host.querySelectorAll('[data-ax-action]').forEach(b => b.disabled = true);
      submitted = true;
      ++detailSeq;
      const data = await ({pause:api.pauseAgentRun,resume:api.resumeAgentRun,cancel:api.cancelAgentRun})[action](d.id,'用户在智能体中心取消');
      if (!live()) return;
      // 控制回执只有运行摘要。步骤和事件始终用随后读取的完整详情。
      notice.textContent = `任务 #${d.id} · ${data.run.status_label}`;
    } catch (err) {
      if (!live()) return;
      notice.textContent = `任务 #${d.id} · ${err.message} 请先核对最新状态。`;
    } finally {
      if (live() && submitted) {
        await refresh({force:true});
        host.querySelectorAll('[data-ax-action]').forEach(b => b.disabled = false);
      }
      busy = false;
    }
  }
  host.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!live() || !b || b.disabled) return;
    const a = b.dataset;
    if ('axRefresh' in a) return refresh();
    if ('axConfig' in a) return gotoEntry({module:'agents',sub:1});
    if ('gotoModels' in a) return gotoEntry({module:'models',sub:a.gotoModels==='policy' ? 2 : 1});
    if ('axTool' in a && tools) {
      toolFilter = a.axTool;
      showTools();
      return;
    }
    if (config) return;
    const search = q('[data-ax-search]');
    const list = state[state.mode];
    if ('templates' in a) {
      q('.ax-library').focus({preventScroll:true});
      q('.ax-library').scrollIntoView({block:'start'});
    } else if ('axMode' in a || 'axInbox' in a) {
      if (a.axMode === state.mode) return;
      if (state.id) select(null);
      state.mode = a.axMode || 'pending';
      search.value = state[state.mode].query;
      draw();
    } else if ('axFilter' in a || 'axClear' in a) {
      if ('axClear' in a) list.query = search.value = '';
      list.filter = a.axFilter || '';
      clearPage();
    } else if ('axPage' in a) {
      if (state.id) select(null);
      list.page += Number(a.axPage);
      draw();
      q('.ax-queue').scrollIntoView({block:'start'});
    } else if ('axMore' in a) refresh({append:true});
    else if ('axAction' in a) change(a.axAction,b);
    else if ('openRun' in a || 'axClose' in a) {
      const prev = state.id;
      const wanted = Number(a.openRun);
      select(wanted && wanted !== prev ? wanted : null);
      notice.textContent = '';
      draw();
      if (state.id) readDetail(true);
      else q(`[data-open-run="${prev}"]`)?.focus();
    }
  },{signal});
  if (!config) {
    q('[data-ax-search]').addEventListener('input', e => {
      state[state.mode].query = e.target.value;
      clearPage();
    });
    mountAgentEditor(host,signal,pid,QUICK_TEMPLATES);
    mountChatGPTPlan(host,run => gotoEntry({module:'agents',sub:0,param:run}),signal);
    bindAgentLinks(host,signal);
    const poll = () => {
      if (!live() || loading || busy || document.querySelector('.modal:not([hidden])')) return;
      if (state.runs.items.some(r => !ended(r)) || state.pending.total || (state.detail && !ended(state.detail))) refresh();
    };
    const timer = setInterval(() => {
      if (document.hidden) return;
      poll();
    },10000);
    const visibility = () => {
      if (document.hidden) return;
      if (live() && !host.querySelector('.modal:not([hidden])')) refresh();
    };
    document.addEventListener('visibilitychange', visibility);
    signal.addEventListener('abort',() => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visibility);
    },{once:true});
  }
  refresh({initial:true});
}

export default {
  subIndex:0,
  async render() {
    const sub = this.subIndex = currentSubTab('agents',SUBS);
    const allowed = store.current && (!sub || store.can('system:config'));
    return `<section class="view on ops-agents ax-center">
      <div class="page-head"><div class="page-title-wrap"><h1>智能体中心</h1></div>
      <div class="row u-gap-6">${subChipRow(SUBS,sub)}</div></div>
      ${allowed ? `<div class="ax-bar ax-line">
        <b>${icon('agents')} ${esc(projectLabel(store.current, store.projects))}</b><span data-ax-clock></span>
        <div class="ax-push"><button class="btn sm" data-ax-refresh>${icon('retry')}刷新</button>
        ${sub ? '' : `<button class="btn sm" data-agent-to="monitor">${icon('sub-pulse')}平台监控</button>
        ${store.can('job:submit') ? `<button class="btn primary sm" data-ag-new>${icon('add')}新建编排任务</button>` : ''}`}</div>
        </div><div role="status" data-ax-notice></div>` : ''}
      ${!store.current ? '<div class="card empty"><h2>还没有项目</h2>请先到项目中心创建作品。</div>' :
        sub ? configPane() : workspace()}
    </section>`;
  },
  mount(root,signal) {
    const host = root.querySelector('.ax-center');
    bindSubChips(host,sub => gotoEntry({module:'agents',sub}));
    if (host.querySelector('.ax-bar')) mountCenter(host,signal,this.subIndex === 1);
  },
};
