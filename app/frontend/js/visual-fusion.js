/** 只呈现服务器已核对的证据。一次按需操作最多发起全幅和局部各一步。 */
import { sampleForm } from './visual-samples.js';
import { reviewInfo, reviewRow } from './visual-feedback.js';
import { escapeHtml as esc } from './util.js';

export const dimensions = { face: '角色外观', outfit: '服装', prop: '道具', motion: '动作衔接' };
export const judgments = { risk: ['amber', '疑点'], unclear: ['gray', '证据不足'], clear: ['green', '未见疑点'] };
const names = { four: '四帧带图', full: '两帧全幅', crop: '局部' };
const whole = [0, 0, 1000, 1000];

export function viewName(region) {
  return ['left','right'].every(s => whole.every((v,i) => v === region[s].box[i])) ? 'full' : 'crop';
}

export function fusionInfo(summary, queue, writable) {
  if (!summary) return '';
  return `<div class="vf-summary">
    <div class="vi-title"><strong>证据核对</strong><span class="hint">两帧取景合计 ${(summary.elapsed_ms/1000).toFixed(1)} 秒</span></div>
    ${Object.entries(summary.items).map(([code, item]) => {
      const row = reviewRow(queue, summary.key, summary.asset_id, code);
      const [tone, label] = judgments[item.state];
      const reasons = Object.entries(item.contradictions).map(([v, why]) => names[v] + ' · ' + esc(why));
      const states = Object.entries(names).filter(([v]) => item.states[v])
        .map(([v, title]) => title + ' · ' + judgments[item.states[v]][1]).join('　');
      return `<div class="vf-decision" data-vf-item="${code}">
        <b>${dimensions[code]}</b> <span class="chip ${tone}">${label}</span>
        ${item.conflict ? '<b class="vf-attention">证据分歧</b>' : ''}
        <div>原判断 · ${esc(item.reason)} · ${names[item.source]} 图 ${item.frame}</div>
        ${reasons.map(text => `<div class="vf-attention">${text}</div>`).join('')}
        <div class="hint">${states}</div>
        ${reviewInfo(row, writable, dimensions[code])}
        ${sampleForm(code)}
      </div>`;
    }).join('')}
  </div>`;
}

export function checkReply(next, token, request, matches) {
  const { key, model_key, reference_keys, region, adaptive } = request;
  const step = next.adaptive;
  const stale = () => { throw new Error('本组回执不匹配，请返回重新读取。'); };
  if (!next.report?.token || !!adaptive !== !!step) stale();
  if (step && (!['reuse','full','crop'].includes(step.action) ||
    (step.next !== null && (step.action !== 'full' || step.next !== 'supplement')) ||
    (adaptive === 'supplement' && step.action !== 'crop'))) stale();
  const v = next.report.visual;
  const saved = region ? v?.regions?.find(g => g.key === key && g.region.asset_id === region.asset_id)
    : v?.groups.find(g => g.key === key);
  const reuse = step?.action === 'reuse';
  const expected = step && (reuse || step.action === 'full')
    ? { asset_id: region.asset_id, left: { frame: region.left.frame, box: whole },
      right: { frame: region.right.frame, box: whole } } : region;
  const result = reuse && saved && viewName(saved.region) !== 'full' ? saved.other_view : saved;
  if (!result || result.model_key !== model_key || (next.report.token === token) !== reuse ||
      (expected && !matches(result.region, expected)) ||
      JSON.stringify((result.references || []).map(ref => ref.key)) !== JSON.stringify(reference_keys)) stale();
  return result;
}
