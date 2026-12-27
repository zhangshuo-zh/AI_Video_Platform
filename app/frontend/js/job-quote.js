/** 通用生成允许另填报价。清单条件未命中时保留手工输入，不借用别的档位。 */
import { UNITS } from './enums.js';
import { catalogQuote, estimateMicros, formEstimate, modelSpec, quoteMoney } from './model-submission.js';

const priceKeys = new WeakMap();

export function renderJobQuote(root, cloud, option, params, keepManual = false) {
  const costEl = root.querySelector('#jm-cost');
  const label = root.querySelector('#jm-cost-label');
  costEl.hidden = !cloud;
  label.hidden = !cloud;
  if (!cloud) return;
  const cap = root.querySelector('#jm-capability').value;
  const spec = modelSpec(option);
  const quote = catalogQuote(spec, params);
  const priceParams = new Set(['duration','resolution','size','width','height','frames',
    ...(spec?.prices || []).flatMap(price => Object.keys(price.when || {}))]);
  const key = JSON.stringify([cap, option?.provider, option?.model, quote?.estimate,
    ...[...priceParams].map(k => params[k])]);
  if (keepManual && priceKeys.get(costEl) === key && costEl.querySelector('#jm-confirm')) {
    costEl.querySelector('#jm-confirm').checked = false;
    return;
  }
  priceKeys.set(costEl,key);
  const defaultUnit = cap === 'video' || cap === 'music' ? 'second'
    : cap === 'image' ? 'request' : cap === 'tts' ? 'character'
      : cap === 'text' ? 'million_token' : 'token';
  costEl.innerHTML = `
    <div class="cost-inputs">
      <label><span class="field-required">数量</span><input id="jm-qty" aria-required="true" inputmode="decimal" class="ctl" type="number" min="0" max="1000000" step="0.001" value="1"></label>
      <label><span>单位</span><select id="jm-unit" class="ctl">${Object.entries(UNITS)
        .map(([v, l]) => `<option value="${v}" ${v === defaultUnit ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label><span class="field-required">单价</span><input id="jm-price" aria-required="true" inputmode="decimal" class="ctl" type="number" min="0" max="1000000" step="0.000001" placeholder="0.000000"></label>
      <label><span>币种</span><select id="jm-currency" class="ctl">
        <option value="CNY">CNY</option><option value="USD">USD</option></select></label>
      <label class="wide"><span class="field-required">价格来源</span>
        <input id="jm-source" aria-required="true" class="ctl" maxlength="200" value="手工估算（提交人填写）"></label>
    </div>
    <div class="cost-preview"><span>预计</span><b id="jm-estimate">—</b></div>
    <p class="hint cost-source" id="jm-price-note"></p>
    <label class="pf-check cost-confirm"><input type="checkbox" id="jm-confirm" aria-required="true">
      <span class="field-required">我确认这次按供应商计费，预计金额以上方为准</span></label>
    <p class="hint">金额由服务端按 数量 × 单价 计算；失败不默认归零。重试会新建一行、继承这份计价，原行不动。</p>`;
  const control = key => root.querySelector('#jm-' + key);
  const note = control('price-note');
  if (quote) {
    const { price, estimate } = quote;
    control('qty').value = String(estimate.quantity);
    control('unit').value = price.unit;
    control('price').value = String(price.amount_micros / 1e6);
    control('currency').value = price.currency;
    control('source').value = price.source;
    note.textContent = `清单价档 ${price.label} · ${price.source}${price.note ? '。' + price.note : ''}`;
  } else {
    note.textContent = option ? '当前规格没有唯一匹配的清单价，请手工填写本次报价。' : '请先选择可用的模型。';
  }
  function update(event) {
    control('confirm').checked = false;
    if (event && quote && event.target !== control('source') && control('source').value === quote.price.source) {
      control('source').value = '手工估算（提交人填写）';
      note.textContent = '已修改清单预填值，请核对价格来源和本次金额。';
    }
    const estimate = formEstimate(root);
    control('estimate').textContent = estimate ? quoteMoney(estimateMicros(estimate), estimate.currency) : '—';
  }
  for (const field of ['qty', 'price', 'currency', 'unit', 'source']) {
    control(field).addEventListener('input', update);
    control(field).addEventListener('change', update);
  }
  update();
}
