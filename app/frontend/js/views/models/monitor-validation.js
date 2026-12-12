import { escapeHtml } from '../../util.js';
import { VAL_KIND_LABEL } from '../../validation.js';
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
    <td class="hint mc-val-slot"><strong class="mc-val-mobile-model">${model}</strong>${escapeHtml(v.capability_label || v.capability)} · ${escapeHtml(v.backend)} · ${escapeHtml(v.provider || '—')}<br class="mc-val-desktop-model"><code class="mc-val-desktop-model">${model}</code></td>
    <td class="mc-val-job">${v.job_id ? jobJumpHtml(v.job_id) : '—'}</td>
    <td class="mc-val-detail-cell"><span class="t-desc"${detail ? ` title="${escapeHtml(detail)}"` : ''}>${escapeHtml(detail || '—')}</span></td>
    <td class="t-dim mc-val-time">${when}</td>
  </tr>`;
}

export function validationPager() {
  const total = cache.validations?.total || 0;
  const loaded = (cache.validations?.items || []).length;
  const page = cache.validationPage || { before: null, pages: 0 };
  const older = loaded > 0 && loaded < total && !page.exhausted;
  return `<span class="hint">共 ${total} 条 · 已加载 ${loaded} 条`
    + `${page.pages ? ` · 已翻 ${page.pages} 页` : ''}</span> `
    + `${older ? '<button class="btn xs" id="mc-val-older">更早的</button>' : ''}`;
}
