import { formatMoney, escapeHtml } from '../util.js';
import { unitLabel } from '../enums.js';

function modelGridHtml(scope, ai, selected = ai) {
  if (!ai) return '';
  const listed = Array.isArray(ai.availableModels) ? ai.availableModels : [];
  const models = listed.length ? listed : (ai.options ? [ai.options] : []);
  return models.map((m) => {
    const on = m.provider === selected.provider && m.model === selected.model;
    const healthy = m.health_state === 'ok';
    const priceText = m.execution_mode === 'local'
      ? '本地免费'
      : `${formatMoney(m.unit_price_micros, m.currency)} / ${unitLabel(m.unit)}`;
    const healthText = m.health_detail || m.health_state || '未返回健康详情';
    const title = `健康：${healthText}\n定价来源：${m.source || '未提供'}`;
    return `
      <button type="button" class="ex-model-card${on ? ' on' : ''}${healthy ? '' : ' is-unhealthy'}"
              data-${scope}-model-card="1" data-${scope}-provider="${escapeHtml(m.provider)}"
              data-${scope}-model="${escapeHtml(m.model)}" aria-pressed="${on ? 'true' : 'false'}"
              title="${escapeHtml(title)}">
        <span class="ex-model-head">
          <i class="ex-model-dot ${healthy ? 'ok' : 'warn'}" aria-hidden="true"></i>
          <span class="ex-model-name">${escapeHtml(m.model_label || m.model)}</span>
          ${m.is_default ? '<span class="ex-model-default">默认</span>' : ''}
        </span>
        <span class="ex-model-meta">${escapeHtml(m.provider_label || m.provider)} · ${escapeHtml(priceText)}</span>
      </button>`;
  }).join('');
}

// 切换时只更新卡片状态，保留输入内容和已展开的报价明细。
function syncModelGrid(root, scope, loading, selected, html) {
  const grid = root.querySelector(`#${scope}-model-grid`);
  if (!grid) return;
  if (html !== undefined) grid.innerHTML = html;
  grid.classList.toggle('is-loading', loading);
  grid.setAttribute('aria-busy', String(Boolean(loading)));
  grid.querySelectorAll(`[data-${scope}-model-card]`).forEach((btn) => {
    const on = btn.getAttribute(`data-${scope}-provider`) === selected.provider
      && btn.getAttribute(`data-${scope}-model`) === selected.model;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', String(on));
  });
}

export { modelGridHtml, syncModelGrid };
