/** 调用策略只预选，不改变引擎管理保存的默认轨。 */
import { escapeHtml as esc } from '../../util.js';
import { cache } from './shared.js';

export const modeLabel = mode => ({ local: '本地', cloud: '云端', remote: '远程自建' })[mode] || mode || '未指定位置';
const tier = (provider, model, mode) => provider ? `${modeLabel(mode)} · ${provider} / ${model || '未选模型'}` : '未指定';
const tierKey = c => `${c.backend}|${c.provider}|${c.model_code}`;
const slotMatch = (p, c) => p.slot_provider === c.provider && p.slot_model === c.model_code;
const configurable = c => ['local', 'cloud'].includes(c.backend);

export function slotOptions(p) {
  const options = cache.catalog.items.filter(i => i.capability === p.capability && i.registered);
  // 旧记录可能未指定执行位置，或对应档位已撤销。禁止取同名第一项或把它清空。
  const exact = options.find(c => slotMatch(p, c) && p.suggested_mode === c.backend && configurable(c));
  const retained = !exact && (p.slot_provider || p.slot_model || p.suggested_mode);
  return `<option value="">— 不指定 —</option>` + (retained
    ? `<option selected value="retained">保留原值 · ${esc(tier(p.slot_provider, p.slot_model, p.suggested_mode))}</option>`
    : '') + options.map(c => {
    const name = c.display_name || c.model_label || c.model_code;
    const marks = [modeLabel(c.backend), name];
    if (c.status !== 'available') marks.push(cache.catalog.status_labels[c.status] || c.status);
    if (c.backend === 'cloud') marks.push('需确认计费');
    if (!configurable(c)) marks.push('不支持预选');
    marks.push(c.provider, ...(name.includes(c.model_code) ? [] : [c.model_code]));
    return `<option value="${esc(tierKey(c))}" ${c === exact ? 'selected' : ''} ${configurable(c) ? '' : 'disabled'}
      data-mode="${esc(c.backend)}" data-provider="${esc(c.provider)}" data-model="${esc(c.model_code)}">${esc(marks.join(' · '))}</option>`;
  }).join('');
}

export function selectedRoute(p, sel) {
  if (sel.value === 'retained') return {
    suggested_mode: p.suggested_mode || '', slot_provider: p.slot_provider || '', slot_model: p.slot_model || '',
  };
  const d = sel.selectedOptions[0]?.dataset || {};
  return { suggested_mode: d.mode || '', slot_provider: d.provider || '', slot_model: d.model || '' };
}

export function defaultRoutes() {
  const capabilities = new Map(cache.providers.map(r => [r.capability, r.capability_label]));
  return [...capabilities].map(([capability, label]) => {
    const r = cache.providers.find(item => item.capability === capability && item.is_default);
    if (!r) return `<div class="mc-route"><span>${esc(label)}</span><b>未选默认轨</b></div>`;
    const name = r.model || r.provider || '未配置';
    const desc = tier(r.provider, r.model, r.backend);
    return `<button class="mc-route" type="button" data-default-cap="${esc(r.capability)}" data-backend="${esc(r.backend)}"
      title="${esc(desc)}" aria-label="查看${esc(r.capability_label)}默认轨 · ${esc(desc)}">
      <span>${esc(r.capability_label)}<small>${esc(modeLabel(r.backend))}${!r.enabled ? ' · 停用' : ''}</small></span>
      <b>${esc(name)}</b></button>`;
  }).join('') || '<span class="hint">未指定默认轨，请在引擎管理中检查。</span>';
}

export function candidatesMarkup(p, out, changed) {
  // primary 只代表不是备用轨。未指定位置时，仅允许唯一的可选执行位置匹配。
  const matches = out.candidates.filter(c => slotMatch(out, c) &&
    (!out.suggested_mode || out.suggested_mode === c.backend));
  const suggested = matches.length === 1 && configurable(matches[0]) && matches[0].role !== 'fallback'
    ? matches[0] : null;
  const candidates = out.candidates.map((c, i) => {
    const backup = c.role === 'fallback';
    const isSuggestion = !backup && c === suggested;
    const choice = !backup && configurable(c) && !isSuggestion;
    return `<li data-role="${backup ? 'fallback' : isSuggestion ? 'suggested' : 'other'}">
      <div class="mc-cand-tags">
        <span class="chip ${backup ? 'blue' : isSuggestion ? 'green' : 'plain'}">${backup ? '备用轨' : isSuggestion ? (out.enabled ? '建议轨' : '建议轨 · 未启用') : '其他候选'}</span>
        <span class="chip ${c.status === 'available' ? 'green' : 'amber'}">${esc(c.status_label || c.status)}</span>
        ${c.needs_cloud_confirm ? '<span class="chip amber">逐次确认计费</span>' : ''}
      </div>
      <b>${esc(c.label)}</b>
      <div class="hint">${esc(tier(c.provider, c.model_code, c.backend))}</div>
      <div class="mc-cand-actions">
        <button type="button" class="btn xs" data-evidence="${i}">验证记录</button>
        ${choice ? `<button type="button" class="btn xs" data-use-candidate="${esc(tierKey(c))}">填为建议</button>` : ''}
      </div></li>`;
  }).join('');
  const summary = [
    ['必需能力', out.required.join('、') || '不限'],
    [out.enabled ? '建议轨' : '建议轨 · 未启用', tier(out.slot_provider, out.slot_model, out.suggested_mode)],
    ['备用轨', tier(p.fallback_provider, p.fallback_model, p.fallback_mode)],
  ];
  return `${changed ? '<p class="mc-route-warning">本行有未保存更改。以下结果按已保存规则匹配。</p>' : ''}
    <dl class="mc-cand-summary">${summary.map(([label, value]) => `<dt>${label}</dt><dd>${esc(value)}</dd>`).join('')}</dl>
    ${out.slot_provider && !suggested ? '<p class="mc-route-warning">没有唯一匹配的建议轨，请核对位置、模型和未入选原因。</p>' : ''}
    <h3 class="drawer-h">候选模型 · ${out.candidates.length}</h3>
    <p class="hint">候选只说明符合筛选条件。填入建议后仍需启用并保存，备用轨仅供手动改选。</p>
    <ul class="mc-cand-list">${candidates}</ul>
    ${out.blockers.length ? `<details class="mc-cand-blockers" ${!candidates || !suggested ? 'open' : ''}>
      <summary>未入选原因 · ${out.blockers.length}</summary>
      <ul>${out.blockers.map(text => `<li>${esc(text.replaceAll('**',''))}</li>`).join('')}</ul></details>` : ''}`;
}
