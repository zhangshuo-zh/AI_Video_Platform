/**
 * 动作审批（0041）。审核中心的第三栏：审的不是内容，是"允不允许发生一次动作"。
 *
 * 为什么这一栏住在审核中心而不是智能体中心：
 * 签字只有这一个写入口（不变量 3）。智能体中心可以显示"等你审批 3 步"，
 * 但按钮必须把人送到这里来签——否则一个月后平台上会有两个"待审批"，
 * 而它们互不知道对方签过什么。
 *
 * 与另两栏的唯一区别是版本令牌：
 *   文档 → 正文 sha256；产物 → 产物清单摘要；动作 → 那一步的参数指纹。
 * 参数一改指纹就变，旧批准自然失配，和"正文改一个字旧签字作废"同一条道理。
 *
 * 这里**不执行任何东西**。批准写完就结束，推进由 worker 的节拍来读这一行；
 * 所以批完之后界面说的话是"下一拍会执行"，而不是"已执行"。
 */
import { api } from '../api.js';
import { store } from '../store.js';
import { bindRetryButtons, errorBox, escapeHtml, run, skeleton } from '../util.js';
import { DECISION_TONE } from '../validation.js';
import { agentApprovalTarget } from '../workspace/agent-links.js';

const RISK_TONE = { read: 'gray', write: 'amber', paid: 'amber', formal: 'red' };
const DECISIONS = [
  { key: 'approved', label: '批准', cls: 'primary' },
  { key: 'rejected', label: '驳回', cls: '' },
  { key: 'returned', label: '退回', cls: '' },
];

// 签字只改同一指纹下的结论。下一拍前队列可能仍含该步，可主动重开核对、改判。
let panel;
const decisionLabel = key => DECISIONS.find(d => d.key === key)?.label || key;

export function actionsTabAvailable() {
  return true;
}

export async function renderActions(project) {
  const target = agentApprovalTarget();
  if (panel?.owner !== store.user || panel?.project !== project.id || panel.target !== target) {
    const same = panel?.owner === store.user && panel.project === project.id;
    panel = { owner:store.user, project:project.id, target, single:!!target, pages:[],
      step:target?.step, reveal:!!target, notes:same ? panel.notes : new Map(), flash:null };
  }
  const current = panel;
  const { single, pages } = current;
  let queue = [];
  let total = 0;
  let unsigned;
  let anchor = 'execute';
  let err = null;
  try {
    // 队列按步骤编号降序，直接取目标所在位置，不用从第一屏逐页找。
    // 若已离队，游标会返回它的前一条记录，绝不能把这条记录代为打开。
    const before = single ? target.step + 1 : pages.at(-1);
    const data = await api.agentActionReviews(project.id, before, single);
    queue = (data.items || []).filter(s => !single || (s.id === target.step && s.run_id === target.run
      && s.project_id === project.id));
    total = data.total ?? queue.length;
    unsigned = data.needs_signature;
    current.next = data.next_before_id;
    anchor = data.anchor || 'execute';
  } catch (e) { err = e; }
  if (current !== panel || current.owner !== store.user || current.project !== store.currentId) return '';
  current.row = queue.find(s => s.id === current.step);
  if (!err && !current.row) current.step = null;
  const { step: openStepId, flash } = current;
  const canSign = store.can('review:sign');
  const pager = single
    ? '<button type="button" class="btn sm" data-action-page="all">查看全部</button>'
    : (pages.length ? '<button type="button" class="btn sm" data-action-page="prev">上一页</button>' : '')
      + (!err && current.next ? '<button type="button" class="btn sm" data-action-page="next">下一页</button>' : '');

  const rows = queue.map((s) => `
    <tr data-agent-step="${s.id}" class="${s.id === openStepId ? 'sel' : ''}">
      <td class="num" data-field="步骤">${s.seq}</td>
      <td><b>${escapeHtml(s.tool_label)}</b>
        <span class="t-desc">${escapeHtml(s.args_preview || '（无参数）')}</span></td>
      <td><span class="chip ${RISK_TONE[s.risk] || 'gray'}">${escapeHtml(s.risk_label)}</span></td>
      <td data-field="目标">${escapeHtml(s.goal)}
        <span class="t-desc">运行 #${escapeHtml(s.run_id)}${s.episode_id ? ' · 集 #' + escapeHtml(s.episode_id) : ''}
          ${s.paused ? ' · 已暂停' : ''}</span></td>
      <td><span class="chip ${s.backend === 'cloud' ? 'amber' : 'gray'}">
        ${escapeHtml(s.backend === 'cloud' ? '云端' : (s.backend === 'local' ? '本地' : '未定'))}</span>
        <span class="t-desc">${escapeHtml([s.provider, s.model].filter(Boolean).join(' / ') || '—')}</span></td>
      <td class="num" data-field="审批有效期"><span class="t-desc">${escapeHtml(s.approval_expires_at || '—')}</span>
        ${s.approval_expired ? '<span class="chip red">已过期</span>'
          : s.decision ? `<span class="chip ${DECISION_TONE[s.decision] || 'gray'}">已${escapeHtml(decisionLabel(s.decision))}</span>` : ''}</td>
      <td class="r"><button class="btn sm ${s.id === openStepId ? '' : 'primary'}"
        data-open-action="${s.id}" aria-expanded="${s.id === openStepId}">${s.id === openStepId ? '收起'
          : s.approval_expired || !canSign ? '查看' : s.decision || flash?.step === s.id ? '复核签字' : '查看并签'}</button></td>
    </tr>`).join('');

  // 成功时收起详情。回执留在列表上方，记录刚才签署的对象和时间。
  const flashBar = flash
    ? `<div class="card ops-action-list"><div class="bar ${flash.tone}" role="status">${escapeHtml(flash.text)}`
      + `<button class="btn xs u-ml-8" data-dismiss-flash>知道了</button>`
      + '</div></div>'
    : '';
  return `
    ${flashBar}
    <div class="card ops-action-list">
      <div class="card-head" data-agent-anchor="${escapeHtml(anchor)}"><h2>${single ? '当前审批动作' : '动作审批队列'}</h2>
        ${!single && total ? `<span class="sub">共 ${total} 项${Number.isInteger(unsigned) ? ' · 待签 ' + unsigned : ''}
          ${pager ? ' · 第 ' + (pages.length + 1) + ' 页' : ''}</span>` : ''}${pager}</div>
      ${err ? errorBox('待审批动作', err) : queue.length ? `<div class="table-wrap"><table data-ops="compact" aria-label="待审批动作">
        <thead><tr><th class="num">步</th><th>工具与参数</th><th>风险</th><th>目标</th>
          <th>走哪条轨</th><th class="num">审批有效期</th><th class="r"></th></tr></thead>
        <tbody>${rows}</tbody></table></div>`
        : single ? '<p class="bar warn" role="status">指定步骤已不在待审批队列中，请返回智能体核对运行状态。</p>'
        : pages.length ? '<p class="bar warn" role="status">本页已没有待审批的动作，请返回上一页。</p>'
        : '<div class="empty"><div class="empty-t">当前项目没有待审批的动作</div><p>智能体有需要你确认的操作时，会在这里列出执行内容和风险。</p></div>'}
    </div>
    ${openStepId && !err ? '<div id="action-detail" class="card mt-card" >'
      + '<div class="card-body">' + skeleton(3, 'text') + '</div></div>' : ''}`;
}

/** 详情那张卡：把"要送出去什么、按什么计价、绑的是哪个指纹"一次说全。 */
function detailHtml(d, note) {
  const s = d.step;
  const args = Object.entries(d.args || {}).map(([k, v]) =>
    `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(typeof v === 'string' ? v : JSON.stringify(v))}</dd>`
  ).join('') || '<dt>—</dt><dd>这个工具不收参数</dd>';
  const signed = (d.signed || []).map((r) =>
    `<span class="chip ${DECISION_TONE[r.decision] || 'gray'}">${r.signed_by === store.user?.id ? '本人' : '账号 #' + escapeHtml(String(r.signed_by))} · ${escapeHtml(decisionLabel(r.decision))}
      ${escapeHtml(r.signed_at || '')}</span>`).join(' ') || '<span class="t-desc">还没有签字记录</span>';
  return `
    <div class="card-head"><h2>第 ${s.seq} 步：${escapeHtml(s.tool_label)}</h2>
      <span class="sub">运行目标：${escapeHtml(d.goal)}</span></div>
    <div class="card-body">
      <dl class="kv">${args}</dl>
      <p class="modal-meta">
        <b>往外送什么：</b>${escapeHtml(d.data_out || '（这一档没有登记）')}<br>
        <b>计价：</b>${escapeHtml(d.cost_note || '—')}<br>
        <b>怎么验收：</b>${escapeHtml(d.verify || '—')}<br>
        <b>参数指纹：</b><code>${escapeHtml(d.args_hash)}</code>
        （参数变更后需重新审批）<br>
        <b>有效期到：</b>${escapeHtml(d.expires_at || '未设')}</p>
      <p class="modal-meta">${escapeHtml(d.binding || '')}
        ${d.paused ? '运行已暂停，恢复后且审批仍有效时才会处理。' : '批准后由 Worker 在下一次调度时执行。'}</p>
      ${d.paid ? `<p class="bar warn u-warn-box">
        <b>这一步会花钱。</b>${escapeHtml(d.cloud_confirm_note || '')}</p>` : ''}
      <p class="hint">已签记录：${signed}</p>
      ${d.approval_expired || s.approval_expired ? '<p class="bar warn">审批已过期，请返回智能体重新发起运行。</p>'
        : !store.can('review:sign') ? '<p class="hint">当前账号可以查看记录，签字需要审核签字权限。</p>'
        : s.status !== 'awaiting_approval' ? '<p class="hint">这一步已离开待审批状态，请刷新列表。</p>'
        : `${d.signed?.length ? '<p class="hint">再次签字会更新本次参数的现有结论。执行状态以智能体工作台为准。</p>' : ''}
      <label class="modal-label mt-card" for="action-note" >批注（可选，会跟着签字落库）</label>
      <textarea class="ctl" id="action-note" rows="2" maxlength="500"
        placeholder="为什么批／为什么驳，写在这里。复审的人看的是这一句。">${escapeHtml(note)}</textarea>
      <div class="modal-actions">
        ${DECISIONS.map((x) => `<button class="btn ${x.cls}" data-sign="${x.key}">${x.label}</button>`).join('')}
      </div>
      <p class="bar bad" id="action-err" role="alert" hidden></p>
      <button type="button" class="btn sm" data-refresh-action hidden>重新核对</button>`}
    </div>`;
}

export async function bindActions(root, refresh) {
  bindRetryButtons(root, refresh);
  const current = panel;
  const head = root.querySelector('[data-agent-anchor]');
  const active = () => head?.isConnected && panel === current
    && current.owner === store.user && current.project === store.currentId && store.can('review:read')
    && !store.switchingProject && !store.pendingEpisodeWrite;
  if (!active()) return;
  if (current.flash?.reveal) {
    const receipt = root.querySelector('.ops-action-list [role="status"]');
    current.flash.reveal = false;
    requestAnimationFrame(() => {
      if (active() && receipt?.isConnected) receipt.scrollIntoView({block:'nearest'});
    });
  }
  root.querySelector('[data-dismiss-flash]')?.addEventListener('click', () => {
    if (!active()) return;
    current.flash = null;
    refresh();
  });
  const entries = [...root.querySelectorAll('[data-open-action],[data-action-page]')];
  entries.forEach(btn => btn.addEventListener('click', () => {
    if (!active() || btn.disabled) return;
    const page = btn.dataset.actionPage;
    if (page) {
      if (page === 'next') current.pages.push(current.next);
      if (page === 'prev') current.pages.pop();
      current.single = false;
      current.step = null;
      current.flash = null;
      refresh();
      return;
    }
    const id = Number(btn.dataset.openAction);
    current.step = current.step === id ? null : id;
    current.reveal = !!current.step;
    current.flash = null;
    refresh();
  }));

  const box = root.querySelector('#action-detail');
  const step = current.step;
  const row = current.row;
  if (!box || !step || !row) return;
  const selected = () => active() && box.isConnected && current.step === step;
  const reveal = () => {
    if (!current.reveal) return;
    current.reveal = false;
    box.tabIndex = -1;
    box.focus({preventScroll:true});
    box.scrollIntoView({block:'start'});
  };
  let detail;
  try {
    detail = await api.agentStepReview(step);
    if (detail?.project_id !== current.project || detail.step?.id !== step || detail.run_id !== row.run_id
        || !detail.args_hash || detail.args_hash !== row.args_hash || detail.args_hash !== detail.step.args_hash) {
      throw new Error('审批对象已改变，请刷新列表');
    }
  } catch (error) {
    if (!selected()) return;
    box.innerHTML = errorBox('这一步的审批详情', error);
    box.querySelector('[data-retry]')?.addEventListener('click', refresh);
    reveal();
    return;
  }
  if (!selected()) return;
  const key = step + '/' + detail.args_hash;
  box.innerHTML = detailHtml(detail, current.notes.get(key) || '');
  reveal();
  const noteEl = box.querySelector('#action-note');
  if (!noteEl) return;
  noteEl.addEventListener('input', () => {
    if (!selected()) return;
    if (noteEl.value) current.notes.set(key, noteEl.value);
    else current.notes.delete(key);
  });
  const errEl = box.querySelector('#action-err');
  const reload = box.querySelector('[data-refresh-action]');
  reload.addEventListener('click', () => {
    if (!selected()) return;
    current.reveal = true;
    refresh();
  });
  const buttons = [...box.querySelectorAll('[data-sign]')];
  const busy = value => {
    for (const control of [...buttons, ...entries, noteEl]) control.disabled = value;
    box.setAttribute('aria-busy', String(value));
  };
  buttons.forEach(btn => btn.addEventListener('click', async () => {
    if (!selected() || btn.disabled || !store.can('review:sign')) return;
    errEl.hidden = true;
    reload.hidden = true;
    const decision = btn.dataset.sign;
    busy(true);
    let out;
    let stale = false;
    const ok = await run('签字', async () => {
      try {
        out = await api.signAgentStep(step, {
          anchor: head.dataset.agentAnchor, decision, note: noteEl.value.trim(), base_version: detail.args_hash,
        });
      } catch (err) {
        stale = err.status === 409;
        throw err;
      }
      if (out?.signed?.decision !== decision || out.signed.base_version !== detail.args_hash) {
        stale = true;
        throw new Error('签字回执与当前参数不符，请重新打开详情核对');
      }
    });
    if (!selected()) return;
    if (!ok) {
      busy(false);
      if (stale) for (const control of [...buttons, noteEl]) control.disabled = true;
      reload.hidden = false;
      errEl.hidden = false;
      errEl.textContent = stale ? '审批状态或参数已变更。请重新核对后再签字。'
        : '未能确认签字结果。请核对参数、审批状态和已签记录后重试。';
      return;
    }
    current.flash = { tone: 'ok', step, reveal:true,
      text: `第 ${detail.step.seq} 步 · ${detail.step.tool_label} · 本人${decisionLabel(decision)} · ${out.signed.signed_at}。${out.note}`,
    };
    current.notes.delete(key);
    current.step = null;
    refresh();
  }));
}
