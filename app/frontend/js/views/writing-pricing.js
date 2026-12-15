import { escapeHtml, formatMoney } from '../util.js';
import { unitLabel } from '../enums.js';

/**
 * 「这个数字是估算」那句话，由**服务端下发**（`docai.estimate_meta`）。
 *
 * 为什么不让前端写死一句：它跟 `estimate_quantity` 的算法是一体的——
 * 那句话里的「输入字数 + 输出上限」正是算法本身。放前端就是第二份真相，
 * 算法改了（比如以后换成真实分词）文案不会跟着改，于是界面开始说假话。
 * 服务端没下发就不显示：宁可不解释，也不要编一个口径出来。
 */
function estimateNote(o) {
  const note = (o && o.estimate_note) || '';
  if (!note) return '';
  const tag = (o && o.estimate_kind) === 'exact' ? '' : '预估';
  return `<p class="ai-estimate-note t-dim">${
    tag ? `<span class="chip gray u-fs-10">${tag}</span> ` : ''
  }${escapeHtml(note)}</p>`;
}

function extractionPriceHtml(o, models, detailsOpen = false) {
  const current = (models || []).find(
    (m) => m.provider === o.provider && m.model === o.model,
  ) || o;
  const modelName = current.model_label || o.model;
  const health = o.health_state === 'ok'
    ? '<span class="chip green">可用</span>'
    : `<span class="chip amber">${escapeHtml(o.health_state)}</span>`;
  const unit = escapeHtml(unitLabel(o.unit));
  if (o.execution_mode === 'local') {
    return `
      <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
        <summary class="ai-price-summary">
          <span class="ai-price-main"><b>${escapeHtml(modelName)}</b>${health}</span>
          <span class="ai-price-cost"><b>本地免费</b><span class="ai-price-toggle">明细 ▾</span></span>
        </summary>
        <div class="ai-price">
          <div><span class="grp">健康详情</span>${escapeHtml(o.health_detail || '运行正常')}</div>
          <div><span class="grp">本次输入</span><b>${o.chars}</b> 字</div>
          <div class="ai-source"><span class="grp">来源</span>
            <span class="t-dim">${escapeHtml(o.source || '未提供')}</span></div>
        </div>
      </details>`;
  }
  const priceText = formatMoney(o.unit_price_micros, o.currency);
  const quantity = Number(o.estimated_quantity || 0);
  const costText = formatMoney(Math.round(quantity * Number(o.unit_price_micros || 0)), o.currency);
  return `
    <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
      <summary class="ai-price-summary">
        <span class="ai-price-main"><b>${escapeHtml(modelName)}</b>${health}</span>
        <span class="ai-price-cost"><span class="t-dim">预计 ${o.estimated_quantity} ${unit}</span>
          <b>${costText}</b><span class="ai-price-toggle">明细 ▾</span></span>
      </summary>
      <div class="ai-price">
        <div><span class="grp">单价（清单价）</span><b>${priceText}</b> / ${unit}</div>
        <div><span class="grp">预计用量</span><b>${o.estimated_quantity}</b> ${unit}</div>
        <div><span class="grp">预计费用</span><b>${costText}</b></div>
        <div><span class="grp">健康详情</span>${escapeHtml(o.health_detail || '运行正常')}</div>
        ${estimateNote(o)}
        <div class="ai-source"><span class="grp">价格来源</span>
          <span class="t-dim">${escapeHtml(o.source || '未提供')}</span></div>
      </div>
    </details>`;
}

function documentPriceHtml(o, scope, detailsOpen = false) {
  const health = o.health_state === 'ok'
    ? '<span class="chip green">可用</span>'
    : `<span class="chip amber">${escapeHtml(o.health_state)}</span>`;
  const ctxChars = Number(o.context_chars || 0);
  const draftInput = ctxChars > 0
    ? `注入上下文 <b>${ctxChars.toLocaleString()}</b> 字，输出上限 ${o.max_tokens} token`
    : `未注入额外上下文，输出上限 ${o.max_tokens} token`;
  const inputText = scope === 'nd' ? draftInput : ctxChars > 0
    ? `<b>${o.chars}</b> 字 + 上下文 <b>${ctxChars}</b> 字，输出上限 ${o.max_tokens} token`
    : `<b>${o.chars}</b> 字，输出上限 ${o.max_tokens} token`;
  const ctxRow = o.context_summary
    ? `<div class="ai-source"><span class="grp">已注入参考上下文</span>
         <span class="t-dim">${escapeHtml(o.context_summary)}</span></div>`
    : '';
  if (o.execution_mode === 'local') {
    return `
      <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
        <summary class="ai-price-summary">
          <span class="ai-price-main"><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b>${health}</span>
          <span class="ai-price-cost"><b>本地模型 · 免费</b><span class="ai-price-toggle">详情 ▾</span></span>
        </summary>
        <div class="ai-price">
          <div><span class="grp">健康详情</span>${o.health_state === 'ok' ? '<span class="t-dim">运行正常</span>' : escapeHtml(o.health_detail)}</div>
          <div><span class="grp">本次输入</span>${inputText}</div>
          ${ctxRow}
          ${scope === 'nd' ? estimateNote(o) : ''}
          <div class="ai-source"><span class="grp">来源</span>
            <span class="t-dim">${escapeHtml(o.source)}</span></div>
        </div>
      </details>`;
  }
  const unit = escapeHtml(unitLabel(o.unit));
  const priceText = formatMoney(o.unit_price_micros, o.currency);
  const costMicros = Math.round(o.estimated_quantity * o.unit_price_micros);
  // 金额一律走 `formatMoney()`——它按金额自适应小数位（< 0.01 给 4 位），
  // 正是为了"一笔 ¥0.0036 不被显示成 ¥0.00"。
  const costText = formatMoney(costMicros, o.currency);
  const tokens = Math.round(o.estimated_quantity * 1_000_000);
  return `
    <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
      <summary class="ai-price-summary">
        <span class="ai-price-main"><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b>${health}</span>
        <span class="ai-price-cost">预计 <b>${costText}</b> <span class="t-dim">（≈ ${tokens.toLocaleString()} token）</span><span class="ai-price-toggle">明细 ▾</span></span>
      </summary>
      <div class="ai-price">
        <div><span class="grp">单价（清单价）</span><b>${priceText}</b> / ${unit}</div>
        <div><span class="grp">本次输入</span>${inputText}</div>
        ${ctxRow}
        <div><span class="grp">预计用量</span><b>${o.estimated_quantity}</b> ${unit}</div>
        <div><span class="grp">预计费用</span><b>${costText}</b> <span class="t-dim">（向上取整到 0.001）</span></div>
        ${estimateNote(o)}
        <div class="ai-source"><span class="grp">价格来源</span>
          <span class="t-dim">${escapeHtml(o.source)}</span></div>
      </div>
    </details>`;
}

export { extractionPriceHtml, documentPriceHtml };
