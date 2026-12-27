import { escapeHtml } from '../../util.js';
import { VAL_KIND_LABEL } from '../../validation.js';
import { modeLabel } from './route-details.js';
import { cache, stateChip } from './shared.js';

export function jobJumpHtml(jobId) {
  if (!jobId) return '—';
  const id = Number(jobId);
  return `<button type="button" class="btn-link mono" data-goto-job="${id}" title="前往生成中心查看作业 #${id}">#${id}</button>`;
}

/** 验证历史的一条行。首屏渲染与「更早」追加共用这一份——原来两处各抄了一遍
 *  同一段行 HTML，改一处忘另一处，翻到第二页列就错位。 */
export function valRow(v) {
  const when = escapeHtml(String(v.created_at || '').slice(0, 16));
  const model = escapeHtml(v.model || '未记录模型');
  const detail = String(v.detail || '');
  const rowCls = v.state && v.state !== 'ok' ? ' class="mc-val-bad"' : '';
  return `<tr${rowCls}>
    <td class="mc-val-kind"><span class="chip plain">${escapeHtml(v.kind_label || VAL_KIND_LABEL[v.kind] || v.kind)}</span></td>
    <td class="mc-val-result">${stateChip(v.state)}</td>
    <td class="hint mc-val-slot"><strong class="mc-val-mobile-model">${model}</strong>${escapeHtml(v.capability_label || v.capability)} · ${escapeHtml(modeLabel(v.backend))} · ${escapeHtml(v.provider || '—')}<br class="mc-val-desktop-model"><code class="mc-val-desktop-model">${model}</code></td>
    <td class="mc-val-job">${v.job_id ? jobJumpHtml(v.job_id) : '—'}</td>
    <td class="mc-val-detail-cell"><span class="t-desc"${detail ? ` title="${escapeHtml(detail)}"` : ''}>${escapeHtml(detail || '—')}</span>
      ${detail.length > 26 ? '<button type="button" class="btn-link" data-val-expand aria-expanded="false">展开说明</button>' : ''}</td>
    <td class="t-dim mc-val-time">${when}</td>
  </tr>`;
}

export function validationPager() {
  if (cache.validations?.unavailable) return '<span class="hint">记录读取失败</span>';
  const total = cache.validations?.total || 0;
  const loaded = (cache.validations?.items || []).length;
  const page = cache.validationPage || { before: null, pages: 0 };
  const older = loaded > 0 && loaded < total && !page.exhausted;
  return `<span class="hint">共 ${total} 条 · 已加载 ${loaded} 条`
    + `${page.pages ? ` · 已翻 ${page.pages} 页` : ''}</span> `
    + `${older ? '<button class="btn xs" id="mc-val-older">更早的</button>' : ''}`;
}

const routeFields = ['capability', 'backend', 'provider', 'model'];
const evidenceKinds = ['env_check', 'real_call', 'artifact_review', 'target_machine', 'mock'];
const capabilityLabel = cap => cache.providers.find(r => r.capability === cap)?.capability_label || cap;
const matches = (row, filters) => routeFields.every(key => !filters[key] || row[key] === filters[key]);

export function validPage(page, filters) {
  return Array.isArray(page?.items) && page.items.every(row => matches(row, filters) &&
    (!filters.kind || row.kind === filters.kind) && (!filters.onlyBad || row.state !== 'ok'));
}

export function validationScope(filters) {
  const select = (key, label, values, display) => {
    if (filters[key]) values.add(filters[key]);
    return `<select class="ctl sm" id="mc-val-${key}" aria-label="${label}筛选"><option value="">全部${label}</option>
      ${[...values].map(v => `<option value="${escapeHtml(v)}">${escapeHtml(display(v))}</option>`).join('')}</select>`;
  };
  const tracks = cache.providers.filter(r => r.provider && r.model).map(r => `<option value="${escapeHtml(r.id)}">${
    escapeHtml([capabilityLabel(r.capability), modeLabel(r.backend), r.provider, r.model].join(' · '))}</option>`);
  return `<div class="mc-val-scope" data-fluid-picks>
    <select class="ctl sm" id="mc-val-track" aria-label="定位当前能力轨">
      <option value="">按当前能力轨定位…</option>${tracks.join('')}</select>
    ${select('capability', '能力', new Set(cache.providers.map(r => r.capability)), capabilityLabel)}
    ${select('backend', '位置', new Set(['local', 'cloud', 'remote']), modeLabel)}
  </div><div id="mc-evidence" aria-live="polite"></div>`;
}

export function showEvidence(root, filters) {
  const rows = cache.validations?.items || [];
  const { capability, backend, provider, model, dateFrom, dateTo } = filters;
  root.querySelector('.mc-val-applied').textContent = [
    capability && capabilityLabel(capability), backend && modeLabel(backend),
    provider && `供应商 ${provider}`, model && `模型 ${model}`,
    (dateFrom || dateTo) && `${dateFrom || '不限'} 至 ${dateTo || '不限'}`,
  ].filter(Boolean).join(' · ');
  // 历史记录可能来自已替换档位或同名的另一条轨。四项全相等才显示当前验证结论。
  const exact = routeFields.every(key => filters[key]);
  const track = exact && cache.providers.find(r => matches(r, filters));
  root.querySelector('#mc-val-track').value = track ? String(track.id) : '';
  const summary = track?.validation;
  const unavailable = cache.validations?.unavailable;
  const availability = summary
    ? `<b>当前能力轨</b> <span class="chip ${summary.production_ready ? 'green' : 'gray'}">${
      summary.production_ready ? '生产可用' : '未达生产可用'}</span>
      <span class="chip ${summary.target_machine_ready ? 'green' : 'plain'}">${
        summary.target_machine_ready ? '目标机已达标' : summary.target_machine?.state === 'never' ? '目标机未验证' : '目标机未达标'}</span>
      ${!track.enabled ? '<span class="chip amber">已停用</span>' : ''}`
    : unavailable ? '<b>历史统计暂不可用</b>' : `<b>已加载 ${rows.length} 条</b> <span class="hint">${exact && !track
      ? '与当前能力轨不匹配，仅展示该档历史。'
      : '仅统计下方记录。定位当前能力轨，可查看验证结论。'}</span>`;
  const guide = summary ? '<p class="hint">生产可用取决于环境检查、真实调用和产物验收。目标机单独考核，模拟记录不计入。下方筛选仅影响历史清单。</p>' : '';
  const kinds = evidenceKinds.map(kind => {
    const sample = rows.filter(r => r.kind === kind);
    const ok = sample.filter(r => r.state === 'ok').length;
    const current = summary?.[kind];
    const stamp = current?.at ? String(current.at).slice(0, 16) : '';
    const stats = summary ? stateChip(current?.state || 'never')
      : `<span class="hint">${sample.length ? `${ok} / ${sample.length} 通过` : unavailable ? '未读取' : '暂无记录'}</span>`;
    return `<button type="button" data-evidence-kind="${kind}" aria-pressed="${filters.kind === kind}"
      title="${escapeHtml([current?.detail, stamp, '点击筛选历史，再次点击取消'].filter(Boolean).join(' · '))}">
      <b>${escapeHtml(VAL_KIND_LABEL[kind])}</b>${stats}</button>`;
  }).join('');
  root.querySelector('#mc-evidence').innerHTML = `<div class="mc-evidence-head">${availability}
    ${track ? '<button type="button" class="btn xs" data-evidence-route>查看能力轨</button>' : ''}
    </div>${guide}<div class="mc-evidence-kinds" role="group" aria-label="按验证出处筛选">${kinds}</div>`;
}
