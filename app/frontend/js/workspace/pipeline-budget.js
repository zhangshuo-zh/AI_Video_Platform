import { duration, escapeHtml as esc, formatMoney } from '../util.js';

const timeText = ms => ms ? duration(ms) : '待估';
const moneyText = b => b.known_cny_micros == null ? '待估'
  : b.known_cny_micros < 100 ? '< ¥0.0001' : formatMoney(b.known_cny_micros, 'CNY');

export function budgetSummary(b) {
  if (!b) return '历史运行未保存预估';
  if (!b.jobs) return '无作业机时';
  if (b.unknown === b.jobs) return `${b.jobs} 次作业 · 耗时待估`;
  return `${b.jobs} 次作业 · ${b.unknown ? '已估小计' : '累计机时'} ${timeText(b.known_ms)}${b.hourly_fen ? ' · ' + moneyText(b) : ''}${b.unknown ? ' · ' + b.unknown + ' 次待估' : ''}`;
}

export function pipelineBudget(b, plan = null) {
  if (!b) return '';
  const edit = !!plan;
  return `<div class="flow-budget">
    <header><b>${edit ? '整线预估' : '启动时预估'}</b><span>${b.total} 节点 · ${b.reviews} 次审核</span></header>
    <strong data-budget-cost>${esc(budgetSummary(b))}</strong>
    ${b.items.map(i => `<div class="flow-line">
      <div><b>${esc(i.label)} × ${i.count}</b>
        <small>${esc(i.model ? i.provider + ' / ' + i.model : '默认模型未就绪')}</small>
        <small>${i.median_ms ? `${i.samples} 次中位数 ${duration(i.median_ms)}` : `样本 ${i.samples}/3`}${i.key in (plan?.seconds_per_job || {}) || (!edit && i.unit_ms && i.unit_ms !== i.median_ms) ? ' · 自填' : ''}</small></div>
      ${edit ? `<label><input class="ctl" type="number" min="1" max="86400" step="1" inputmode="numeric"
        value="${esc(plan.seconds_per_job[i.key] ?? '')}" data-unit="${esc(i.key)}" aria-label="${esc(i.label)}每次秒数" placeholder="${i.median_ms ? '自动' : '选填'}"> 秒/次</label>` : ''}
      <b>${timeText(i.estimated_ms)}</b></div>`).join('')}
    <div class="flow-rate">${edit ? `<label>模拟时租 <input class="ctl" type="number" step="0.01" min="0.01" max="100000" inputmode="decimal" placeholder="选填" data-rate value="${plan.hourly_fen ? plan.hourly_fen / 100 : ''}"> 元/时</label>`
      : b.hourly_fen ? `按 ${b.hourly_fen / 100} 元/时试算` : '未填时租'}
      <span>${b.unknown && b.known_ms ? '部分小计' : '预计费用'} <b>${esc(moneyText(b))}</b></span></div>
    <small>${edit ? '每次耗时适用于该节点的全部镜头，清空恢复自动。' : ''}时租仅供比较，不产生扣费。</small>
    <details><summary>机时如何估算</summary><small>同项目同本地模型最近 30 次成功作业，至少 3 次才自动估算。按各节点成功一次累计，未含排队、审核等待与重试。并发时实际用时可能更短。</small></details>
  </div>`;
}

/** 预演回包只更新估值。保持数字框的 DOM 和光标，避免软键盘先收再弹。 */
export function renderBudget(host, budget, plan) {
  const next = document.createElement('div');
  next.innerHTML = pipelineBudget(budget, plan);
  const keys = root => Array.from(root.querySelectorAll('[data-unit]'), el => el.dataset.unit);
  if (!host.firstElementChild || !budget || JSON.stringify(keys(host)) !== JSON.stringify(keys(next))) {
    host.replaceChildren(...next.childNodes);
    return;
  }
  const selector = 'header, [data-budget-cost], .flow-line>div, .flow-line>b, .flow-rate>span';
  const fields = next.querySelectorAll(selector);
  host.querySelectorAll(selector).forEach((el, i) => el.replaceWith(fields[i]));
}
