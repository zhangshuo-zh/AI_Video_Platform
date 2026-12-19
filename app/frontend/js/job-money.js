/** 金额只读服务端的原币微单位。原始报价、核对值、作业结果三者独立。 */
import { escapeHtml as esc, formatMoney } from './util.js';

export function amountText(micros, currency) {
  if (micros == null || !currency?.trim()) return '未定价';
  return (micros < 0 ? '−' : '') + formatMoney(micros, currency, { exact: true });
}

export function productionAmounts(money = {}) {
  const amounts = Object.entries(money.by_currency_micros || {});
  return amounts.length ? amounts.map(([currency, micros]) => `${micros / 1e6} ${currency}`)
    : Object.entries(money.by_currency || {}).map(([currency, amount]) => `${amount} ${currency}`);
}

export function projectCostText(costs) {
  return (costs || []).map(c => amountText(c.total_micros, c.currency)
    + (c.pending ? `（费用待对账 ${c.pending} 笔）` : '')).join(' · ');
}

export function billLabel(job) {
  if (job.billable_status === 'pending_reconciliation') return '费用待对账';
  if (job.billable_status === 'not_billable') return '不计费';
  if (job.actual_cost_micros != null) return '实付已核对';
  if (job.billable_status === 'known') return '已确认';
  return job.billable_status_label || '账单状态未知';
}

export function deltaText(job) {
  const delta = job.delta_micros;
  if (!delta || !job.currency?.trim()) return '';
  return `较预计 ${delta > 0 ? '+' : ''}${amountText(delta, job.currency)}`;
}

export function jobCostCell(job) {
  if (job.execution_mode === 'local') return '<b>不计费</b><span class="t-desc">本地</span>';
  const amount = amountText(job.actual_cost_micros ?? job.cost_micros, job.currency);
  const text = amount === '未定价' ? '<span class="chip amber">未定价</span>'
    : job.billable_status === 'not_billable' ? `<span class="t-dim">预计 ${esc(amount)}</span>`
      : `<b>${esc(amount)}</b>`;
  return `${text}<span class="t-desc">${esc([billLabel(job), deltaText(job)].filter(Boolean).join(' · '))}</span>`;
}

export function pageCounts(jobs) {
  const counts = { result_attention: 0, pending_cloud: 0, unpriced: 0 };
  for (const row of jobs) {
    if (row.status === 'needs_attention') counts.result_attention++;
    if (row.execution_mode !== 'cloud') continue;
    if (row.billable_status === 'pending_reconciliation') counts.pending_cloud++;
    if ((row.actual_cost_micros ?? row.cost_micros) == null || !row.currency?.trim()) counts.unpriced++;
  }
  return counts;
}

export function countText(c) {
  return `结果待核对 ${c.result_attention ?? '—'} 条 · 费用待对账 ${c.pending_cloud ?? '—'} 笔 · 未定价 ${c.unpriced ?? c.unpriced_jobs ?? c.unpriced_cloud ?? '—'} 条`;
}
