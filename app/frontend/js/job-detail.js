/** 两个作业抽屉共用的只读信息和重试确认。提交权限、请求有效期及导航仍由所在页面管理。 */
import { confirmDanger, duration, escapeHtml as esc } from './util.js';
import { unitLabel } from './enums.js';
import { amountText, billLabel, deltaText, jobCostCell } from './job-money.js';

export function kv(label, html) {
  return `<div class="kv"><dt>${esc(label)}</dt><dd>${html}</dd></div>`;
}

export function jobErrorHtml(job) {
  const message = esc(job.error_message || '没有更多说明');
  const error = job.error_code || job.error_message ? `<div class="drawer-err">
    <b>${esc(job.error_label || job.error_code || '作业异常')}</b>
    <span class="t-dim">${esc(job.error_code || '')}</span>
    ${job.error_message?.length > 160
      ? `<details><summary>查看完整错误</summary><p>${message}</p></details>`
      : `<p>${message}</p>`}</div>` : '';
  return error + (job.attention_reason ? `<div class="drawer-err warn">
    <b>结果待核对原因</b><p>${esc(job.attention_reason)}</p></div>` : '');
}

export function jobCostsHtml(job, { compact = false } = {}) {
  const res = job.resources || {};
  const money = value => esc(amountText(value, job.currency));
  if (job.execution_mode !== 'cloud') {
    const cur = job.rental_currency || 'CNY';
    const rate = job.rental_hourly_price_micros;
    const rental = job.rental_cost_micros == null ? '' : kv('参考算力成本',
      `${esc(amountText(job.rental_cost_micros, cur))}（${esc(job.rental_gpu_name || '算力节点')}${rate != null ? ` · ${esc(amountText(rate, cur))}/h` : ''}）`);
    return kv('计费', '本地作业不按量计费') + rental + (compact ? '' : `
      ${kv('机时', duration(res.wall_ms ?? job.elapsed_ms))}
      ${kv('worker CPU', res.cpu_ms == null ? '—' : duration(res.cpu_ms))}
      ${kv('模型子进程 CPU', res.child_cpu_ms == null ? '—' : duration(res.child_cpu_ms))}
      ${kv('worker 峰值内存', res.max_rss_kb == null ? '—' : `${Math.round(res.max_rss_kb / 1024)} MB`)}
      ${kv('子进程峰值内存', res.child_max_rss_kb == null ? '—' : `${Math.round(res.child_max_rss_kb / 1024)} MB`)}`);
  }
  const color = job.billable_status === 'pending_reconciliation' ? 'amber'
    : job.billable_status === 'known' ? 'green' : 'gray';
  const amount = job.actual_cost_micros;
  const delta = deltaText(job);
  const core = `${kv('预计记账', money(job.cost_micros))}
    ${kv('账单状态', `<span class="chip ${color}">${esc(billLabel(job))}</span>`)}
    ${amount != null ? kv('实际金额（已核对）',
      `<b>${money(amount)}</b>${delta ? ` <span class="t-desc">${esc(delta)}</span>` : ''}`) : ''}`;
  if (compact) return core;
  const unit = esc(unitLabel(job.unit));
  return core + `
    ${job.reconciled_at ? kv('核对人 / 时间',
      `${esc(job.reconciled_by_name || '—')} · ${esc(String(job.reconciled_at).slice(0, 16))}`) : ''}
    ${job.reconcile_note ? kv('核对备注', esc(job.reconcile_note)) : ''}
    ${kv('数量', `${esc(String(job.quantity ?? '—'))} ${unit}`)}
    ${kv('提交时单价', `${money(job.unit_price_micros)} / ${unit}`)}
    ${kv('币种', esc(job.currency || '—'))}
    ${kv('定价来源', esc(job.pricing_snapshot?.source || '—'))}
    ${kv('确认时间', esc(job.pricing_snapshot?.confirmed_at || '—'))}`;
}

export function confirmJobRetry(preview, scope, returnFocus) {
  const cloud = preview.execution_mode === 'cloud' || !!preview.may_charge_again;
  const uncertain = !!preview.submission_uncertain;
  const rows = (preview.chain || []).map(c => `<tr>
    <td>#${esc(String(c.id))}</td><td>${esc(c.status_label)}</td><td>第 ${esc(String(c.attempt))} 次</td>
    <td>${jobCostCell({ execution_mode: preview.execution_mode, currency: preview.currency, ...c })}</td></tr>`).join('');
  const amounts = Object.entries(preview.chain_by_currency || {})
    .map(([cur, value]) => amountText(value, cur)).join(' · ');
  const subtotal = cloud && rows ? `<p class="t-dim">${amounts ? `已计价合计 ${esc(amounts)} · ` : ''}
    费用待对账 ${preview.chain_pending ?? '—'} 笔 · 未定价 ${preview.chain_unpriced ?? '—'} 条</p>` : '';
  return confirmDanger({
    title: cloud ? '重试会再走一次云端调用'
      : (uncertain ? '已核对 ComfyUI 队列，确认重新提交？' : '重试这条作业？'),
    body: `<p>${esc(preview.warning || '')}</p>
      <p class="t-dim">${esc(preview.provider_code || '')} / ${esc(preview.model_code || '')}
        · ${esc(preview.prompt_preview || '（无提示词）')}</p>
      ${rows ? `<div class="table-wrap"><table class="retry-chain"><thead><tr>
        <th>作业</th><th>状态</th><th>尝试</th><th>记账</th></tr></thead>
        <tbody>${rows}</tbody></table></div>${subtotal}` : ''}
      <p>重试会<b>新建一条作业</b>并继承参数快照，保留原作业记录。</p>`,
    okText: cloud ? '仍要重试（可能再计费）' : (uncertain ? '已核对，确认重新提交' : '确认重试'),
    scope, returnFocus, charge: cloud, danger: cloud || uncertain,
  });
}
