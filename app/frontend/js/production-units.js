/** 费用用原币微单位，明细时间用微秒。展示舍入不参与计算。 */
import { escapeHtml } from './util.js';

const decimal = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 });
export const money = x => x == null ? '—' : decimal.format(x / 1e6);
export const seconds = x => x == null ? '—' : `${money(x)} 秒`;
const signed = (x, format) => (x > 0 ? '+' : '') + format(x);

export function difference(forecast, time) {
  if (!forecast) return '';
  const estimate = time ? forecast.ms == null ? null : forecast.ms * 1000 : forecast.cost_micros;
  if (estimate == null) return '';
  const format = time ? seconds : money;
  const delta = time ? forecast.delta_us : forecast.delta_micros;
  const unit = time ? '' : escapeHtml(forecast.currency || '');
  return `<small>提交时 ${unit} ${format(estimate)}${delta == null ? '' :
    ` · 实际差额 ${signed(delta, format)}`}</small>`;
}
