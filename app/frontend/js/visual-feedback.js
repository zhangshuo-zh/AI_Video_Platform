/** 只调整复核顺序。原始判断、整版复核及返工操作各自独立。 */
import { escapeHtml as esc } from './util.js';

const reasons = { angle: '正常视角或光照变化', issue: '确实异常', occluded: '遮挡或看不清', reference: '参考图不适用' };
const statuses = { pending: '待复核', reviewed: '已人工核对', spot: '可抽看', risk: '保留疑点', clear: '未见疑点' };

export function reviewCount(queue) {
  return queue ? `对象复核 · 待看 ${queue.pending} · 可抽看 ${queue.spot} · 已核对 ${queue.reviewed} · 保留疑点 ${queue.risk}` : '';
}

export function reviewRow(queue, key, asset, code) {
  return queue?.items.find(r => r.key === key && r.asset_id === asset && r.code === code);
}

export function reviewInfo(row, writable, label) {
  if (!row) return '';
  const { status, feedback, source } = row;
  const origin = source ? `沿用 v${source.version} 镜头组 ${esc(source.key)} 的${label}反馈。仅全幅报疑点，局部与四帧带图均正常。` : '';
  const receipt = feedback ? `${reasons[feedback.verdict]}${feedback.calibrate ? ' · 供下一版校准' : ''} · ${esc(feedback.at.replace('T',' '))}` : '';
  const choices = Object.entries(reasons).map(([key, name]) =>
    `<button type="button" class="btn sm" data-vb-verdict="${key}">${name}</button>`).join('');
  const ask = writable ? `<details class="vb-choices"><summary>${feedback ? '修改反馈' : '记录反馈'} · ${label}</summary>
      <div class="hint">点选即保存。确认异常会加入提示，正常反馈不会清除已有疑点。遮挡和参考不适用仍需复核。</div>
      <div class="vb-actions">${choices}
      ${feedback ? '<button type="button" class="btn sm" data-vb-verdict="undo">撤回反馈</button>' : ''}</div>
      ${row.eligible ? `<div class="hint">可单独授权下一版将同角色、同参考、同模型下仅全幅报疑点的${label}列为可抽看。</div>
      <button type="button" class="btn sm" data-vb-verdict="angle" data-vb-learn>正常变化，并用于下一版校准</button>` : ''}
    </details>` : '';
  return `<div class="vb-review" data-vb-status="${status}" tabindex="-1">
    <strong>${statuses[status]}</strong> ${receipt}${origin}${ask}</div>`;
}

export function verifyFeedback(next, sent) {
  const row = reviewRow(next.report?.visual?.review, sent.key, sent.asset_id, sent.code);
  if (!row || !next.report.token || next.report.token === sent.token ||
      (sent.verdict === 'undo' ? row.feedback != null :
        row.feedback?.verdict !== sent.verdict || row.feedback.calibrate !== sent.calibrate)) {
    throw new Error('复核结果未对应当前证据，请重读报告。');
  }
}
