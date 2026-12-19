import { escapeHtml } from './util.js';

const names = { identity: '人物身份', hands: '手部结构', duplicate: '道具重复', flicker: '画面闪烁', av_sync: '音画同步' };
const labels = { unclear: '待确认', na: '不适用', risk: '疑似异常', clear: '未见异常' };
const action = { review: '人工审核', repair: '局部修复', rerun: '整镜重跑' };

function replay(item, job, index) {
  const { start_ms: start, end_ms: end } = item;
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || start >= end) return '';
  return `<button type="button" class="btn xs" data-note-play="${start / 1000}" data-note-end="${end / 1000}"
    data-note-index="${index}" data-note-job="${job}">回放 ${(start / 1000).toFixed(2)}–${(end / 1000).toFixed(2)} 秒</button>`;
}

export function shotQuality(target) {
  const { media_index: index, job_id: job } = target;
  const report = target.quality?.find(r => r.index === index);
  if (!report || !Object.hasOwn(action, report.recommendation)) return '';
  const { checks, recommendation } = report;
  const rows = Object.keys(names);
  const count = state => rows.filter(code => checks[code]?.state === state).length;
  const risk = count('risk');
  return `<details class="sd-quality" data-shot-quality="${recommendation}" ${risk ? 'open' : ''}>
    <summary>自动质检 · 建议${action[recommendation]} <span class="hint">${risk} 项疑似异常 · ${count('unclear')} 项待确认</span></summary>
    <p>${escapeHtml(report.reason)}</p>
    ${rows.map(code => {
      const item = checks[code] || {};
      const state = Object.hasOwn(labels, item.state) ? item.state : 'unclear';
      return `<div data-qc-code="${code}" data-qc-state="${state}">
        <strong>${names[code]}<span>${labels[state]}</span></strong>
        <div>${escapeHtml(item.evidence || '请人工检查')} ${replay(item, job, index)}</div>
      </div>`;
    }).join('')}
    <p class="hint">${report.model ? `${escapeHtml(report.model)} · 镜内抽查 ${report.times_ms?.length || 0} 帧` : '未完成视觉抽查'}
      · 本机质检 ${(Number(report.elapsed_ms) / 1000).toFixed(1)} 秒。回放区间可带入局部返工。口型需听看确认，结论以人工签字为准。</p>
  </details>`;
}
