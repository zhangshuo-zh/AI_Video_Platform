/** 清单来自服务端。界面只按当前槽位取规格和预计费用，最终核价仍由作业准入完成。 */
import { formatMoney } from './util.js';
import { UNITS } from './enums.js';

export function modelSpec(option, code = option?.model) {
  if (!code || option?.model !== code) return null;
  return option.models?.find(m => m.code === code) || null;
}

export function routeSpec(options, route) {
  const { execution_mode, provider_code, model_code } = route;
  return modelSpec(options?.find(o => o.backend === execution_mode && o.provider === provider_code && o.model === model_code));
}

export function paramValue(input, type) {
  if (type === 'bool' || input.type === 'checkbox') return input.checked;
  const raw = input.value;
  if (input.validity?.badInput) return NaN;
  if (raw.trim() !== '' && (type === 'int' || type === 'float')) return Number(raw);
  return raw;
}

function checkParam(p, v) {
  if (v == null || v === '' || (p.type === 'image' && !String(v).trim())) {
    if (p.type === 'image' && p.required !== false) return `请先填写必需的参考图 ${p.name}`;
    return '';
  }
  const label = `参数 ${p.name}`;
  if (p.choices?.length && !p.choices.includes(v)) return `${label} 不在清单选项中`;
  if (p.type === 'bool' && typeof v !== 'boolean') return `${label} 请选择开或关`;
  if (!['int', 'float'].includes(p.type)) return '';
  if (p.type === 'int' && !Number.isSafeInteger(v)) return `${label} 需要整数`;
  if (!Number.isFinite(v)) return `${label} 需要有效数字`;
  if (p.min != null && v < p.min) return `${label} 不能小于 ${p.min}`;
  if (p.max != null && v > p.max) return `${label} 不能大于 ${p.max}`;
  if (p.multiple_of > 1 && v % p.multiple_of) return `${label} 需要是 ${p.multiple_of} 的倍数`;
  return '';
}

export function paramIssue(spec, params) {
  for (const p of spec?.params || []) {
    const message = checkParam(p, params[p.name]);
    if (message) return { name: p.name, message };
  }
  return null;
}

export function paramError(spec, params) {
  return paramIssue(spec, params)?.message || '';
}

export function paramHint(p) {
  const parts = [];
  if (p.type === 'int') parts.push('整数');
  if (p.type === 'float') parts.push('数值');
  if (p.min != null && p.max != null) parts.push(`${p.min} 至 ${p.max}`);
  else if (p.min != null) parts.push(`最小 ${p.min}`);
  else if (p.max != null) parts.push(`最大 ${p.max}`);
  if (p.multiple_of > 1) parts.push(`${p.multiple_of} 的倍数`);
  if (typeof p.default === 'boolean') parts.push(p.default ? '默认开启' : '默认关闭');
  else if (Number.isFinite(p.default)) parts.push(`默认 ${p.default}`);
  return parts.join(' · ');
}

export function catalogQuote(spec, params = {}, unit = null) {
  if (!spec?.prices?.length) return null;
  const defaults = Object.fromEntries((spec.params || []).map(p => [p.name, p.default]));
  const values = { ...defaults, ...params };
  const matches = spec.prices.filter(p => (!unit || unit === p.unit) &&
    Object.entries(p.when || {}).every(([k, v]) => values[k] === v));
  const rank = p => Object.keys(p.when || {}).length;
  const top = Math.max(...matches.map(rank));
  const best = matches.filter(p => rank(p) === top);
  if (best.length !== 1) return null;
  const price = best[0];
  const estimate = {
    quantity: (price.unit === 'second' ? params.duration : null) ?? price.default_quantity ?? 1,
    unit: price.unit, unit_price_micros: price.amount_micros, currency: price.currency,
    source: price.source,
  };
  return validEstimate(estimate) ? { price, estimate } : null;
}

export function imageEstimate(options, mode, provider, model, params = {}) {
  if (mode !== 'cloud') return null;
  const spec = routeSpec(options, { execution_mode: mode, provider_code: provider, model_code: model });
  return catalogQuote(spec, params, 'image')?.estimate ?? null;
}

// 三位数量和六位单价均以十进制解析，拒绝截断小数后仍代为提交。
export function fixed(text, places) {
  const value = String(text).trim();
  if (!/^(?:\d+\.?\d*|\.\d+)$/.test(value)) return null;
  const [whole, fraction = ''] = value.split('.');
  if (fraction.slice(places).replaceAll('0', '')) return null;
  const scaled = Number(whole + fraction.slice(0, places).padEnd(places, '0'));
  return Number.isSafeInteger(scaled) ? scaled : null;
}

function estimateIssue(e) {
  const units = fixed(e.quantity, 3);
  if (!(units > 0 && units <= 1e9)) return ['qty', '数量须大于 0 且不超过 100 万，最多三位小数。'];
  if (!Object.hasOwn(UNITS, e.unit)) return ['unit', '请选择计价单位。'];
  if (!Number.isSafeInteger(e.unit_price_micros) || e.unit_price_micros < 0 || e.unit_price_micros > 1e12) {
    return ['price', '单价须在 0 至 100 万之间，最多六位小数。'];
  }
  if (!/^[A-Z]{3}$/.test(e.currency)) return ['currency', '请选择币种。'];
  if (!e.source?.trim() || e.source.length > 200) return ['source', '请填写价格来源，最多 200 个字符。'];
  return null;
}

export function validEstimate(e) {
  return !estimateIssue(e);
}

export function formEstimate(root, onIssue) {
  const value = field => root.querySelector('#jm-' + field).value.trim();
  const qty = fixed(value('qty'), 3);
  const estimate = { quantity: qty / 1000, unit: value('unit'), unit_price_micros: fixed(value('price'), 6),
    currency: value('currency'), source: value('source') };
  const issue = estimateIssue(estimate);
  if (issue) onIssue?.(...issue);
  return issue ? null : estimate;
}

export function estimateMicros(estimate) {
  // 与服务端一致，逐作业对微单位四舍五入，然后按币种累计。
  const units = BigInt(fixed(estimate.quantity, 3));
  return Number((units * BigInt(estimate.unit_price_micros) + 500n) / 1000n);
}

export const quoteMoney = (micros, currency) => formatMoney(micros, currency, { exact: true });

// 只消费当前表单的勾选。重新提交（含预检失败后的重试）需重新核对。
export function takeCloudQuote(control, estimate) {
  if (!control?.checked || !estimate || !validEstimate(estimate)) return null;
  control.checked = false;
  return { estimate, user_confirmed_cloud: true };
}

export function imageCharges(steps) {
  return steps.filter(s => s.execution_mode === 'cloud')
    .map(route => ({ kind: '生图', route, count: 1, estimate: route.estimate }));
}

/** 逐笔取整后汇总。未定价的调用单列，绝不按零价计入。 */
export function summarizeCharges(charges) {
  const totals = new Map();
  const groups = new Map();
  for (const { route, estimate, count, kind } of charges) {
    const name = `${route.provider_code} / ${route.model_code} · ${kind}`;
    const key = JSON.stringify([name, estimate]);
    const group = groups.get(key) || { name, estimate, count: 0 };
    group.count += count;
    groups.set(key, group);
    if (!estimate) continue;
    const { currency } = estimate;
    totals.set(currency, (totals.get(currency) || 0) + count * estimateMicros(estimate));
  }
  const parts = Array.from(groups.values(), ({ name, estimate, count }) => {
    const unit = estimate ? `每次约 ${quoteMoney(estimateMicros(estimate), estimate.currency)}` : '未标价，费用另计';
    return `${name} ${count} 次（${unit}）`;
  });
  if (totals.size) {
    const amounts = Array.from(totals, ([currency, micros]) => quoteMoney(micros, currency));
    parts.push(`已标价部分预计 ${amounts.join(' + ')}，按实际用量结算。`);
  }
  return parts.join('\n');
}
