/** 审核质量清单的一块面板（§8.2）。从审核中心抽出来共用：
 * 镜头工作台也要能就地看清单、就地签字，但不该存在第二份渲染代码——
 * 两处各画一遍，早晚会一处显示「已看 4 项」另一处显示「还差 1 项」。
 * 判据与结论都在服务端（`reviewkit.py`），这里只画。
 */
import { escapeHtml } from '../util.js';

/** 质量清单那一屏（§8.2）。自动项只读、每次服务端现算；
 *  人工项是三枚按钮——勾完才能签通过，但驳回永远不需要先填表。 */
export function checklistHtml(cl, { compact = false, meter = false, review = false } = {}) {
  if (!cl) return '';
  const LEVEL = { pass: 'green', warn: 'amber', block: 'red' };
  const autoRow = (a) => `<li>
      <span class="chip ${LEVEL[a.level] || 'gray'}">${a.level === 'block' ? '阻塞'
        : a.level === 'warn' ? '提醒' : a.level === 'pass' ? '通过' : '待核实'}</span>
      <b>${escapeHtml(a.label)}</b>
      <span class="t-desc">${escapeHtml(a.detail || '')}</span></li>`;
  const STATE_BTN = [['pass', '合格'], ['issue', '不合格'], ['na', '不适用']];
  const human = (cl.human || []).map((h, i) => `<li${review && cl.missing?.includes(h.code)
    ? ' data-rv-unchecked tabindex="-1"' : ''}>
      <div><b>${escapeHtml(h.label)}</b>${h.required ? ' <span class="chip red">必看</span>' : ''}
        <span class="chip ${h.state === 'pass' ? 'green' : h.state === 'issue' ? 'red'
          : h.state === 'na' ? 'gray' : 'amber'}">${escapeHtml(h.state_label)}</span></div>
      <p class="t-desc"${compact ? ` id="sd-question-${i}"` : ''}>${escapeHtml(h.question)}</p>
      <div class="row" style="gap:6px">
        ${STATE_BTN.map(([st, label]) => `<button class="btn xs${h.state === st ? ' primary' : ''}"
            data-check="${h.code}" data-state="${st}"${compact ? ` aria-pressed="${h.state === st}"
            aria-describedby="sd-question-${i}" aria-label="${escapeHtml(h.label)} · ${label}"` : ''}>${label}</button>`).join('')}
        ${h.checked_by ? `<span class="t-dim">${escapeHtml(h.checked_by)} 看过</span>` : ''}
      </div></li>`).join('');
  const c = cl.counts || {};
  if (compact) {
    // 只允许收起服务端明确标为 pass 的检查。未知等级与阻塞、提醒一起保留。
    const passed = (cl.auto || []).filter(a => a.level === 'pass');
    const attention = (cl.auto || []).filter(a => a.level !== 'pass');
    const alerts = attention.length || c.auto_blocking || c.auto_warning;
    const rows = items => items.length ? `<ul class="rev-check-list">${items.map(autoRow).join('')}</ul>` : '';
    const passedHtml = alerts && passed.length
      ? `<details class="sd-passed"><summary>已通过 ${passed.length} 项 · 查看明细</summary>${rows(passed)}</details>`
      : rows(passed);
    return `<div class="rev-checklist sd-checks">
      <div class="sd-check-title"><strong>${review ? `质量清单 · 已看 ${c.human_done || 0} 项 / ${c.human_required || 0}` : `人工核对 · ${c.human_done || 0}/${c.human_required || 0}`}</strong>
        <button type="button" class="btn xs sd-to-picture">画面 ↑</button>
        ${human ? `<button type="button" class="btn xs sd-explain" aria-expanded="false"
          aria-controls="sd-human">逐项说明</button>` : ''}
        <span role="status" class="chip ${cl.can_approve ? 'green' : 'amber'}">${escapeHtml(cl.decision_label)}</span></div>
      ${meter && c.human_required ? `<progress class="take-meter" aria-label="已核对的必看项" value="${Number(c.human_done||0)}" max="${Number(c.human_required)}"></progress>` : ''}
      <details ${alerts ? 'open' : ''}><summary>自动检查 ${c.auto_total || 0} 项 · 阻塞 ${c.auto_blocking || 0} · 提醒 ${c.auto_warning || 0}${review && passed.length ? `<span class="t-desc">${passed.map(a => escapeHtml(a.label)).join(' · ')}</span>` : ''}</summary>
        <p class="hint">${escapeHtml(cl.hint || '')}</p>
        ${rows(attention)}${passedHtml}</details>
      <ul class="rev-check-list" id="sd-human">${human || '<li class="hint">无需人工检查。</li>'}</ul>
    </div>`;
  }
  return `<div class="card rev-checklist">
    <div class="card-head"><h2>质量清单</h2>
      <div class="right"><span class="chip ${cl.can_approve ? 'green' : 'amber'}">
        ${escapeHtml(cl.decision_label)}</span></div></div>
    <div class="card-body">
      <p class="modal-meta">${escapeHtml(cl.hint || '')}
        <span class="t-desc">｜自动 ${c.auto_total || 0} 项（阻塞 ${c.auto_blocking || 0}
          ／提醒 ${c.auto_warning || 0}）｜人工必看 ${c.human_required || 0} 项，
          已看 ${c.human_done || 0} 项｜判了不合格 ${c.human_issues || 0} 项</span></p>
      <h3 class="drawer-h">自动项（每次现算，不入库）</h3>
      <ul class="rev-check-list">${(cl.auto || []).map(autoRow).join('')}</ul>
      <h3 class="drawer-h">人工项（勾完才能签通过；驳回不用先填）</h3>
      <ul class="rev-check-list">${human || '<li class="hint">这一类能力没有人工清单项。</li>'}</ul>
    </div></div>`;
}

// 说明开关属于当前版本。逐项写回只替换清单内部，不覆盖用户展开的说明。
export function bindChecklistNotes(host) {
  const sync = () => {
    const toggle = host.querySelector('.sd-explain');
    if (!toggle) return;
    const expanded = host.classList.contains('sd-explained');
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.textContent = expanded ? '收起说明' : '逐项说明';
  };
  host?.addEventListener('click', (event) => {
    if (!event.target.closest('.sd-explain')) return;
    host.classList.toggle('sd-explained');
    sync();
  });
  return sync;
}
