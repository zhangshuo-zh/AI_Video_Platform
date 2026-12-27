/** 快捷入口只更改现有状态筛选。分布图取当前响应页，含默认收起的无主记录。 */
import { publicStatus } from '../validation.js';
import { escapeHtml as esc } from '../util.js';

const paths = {
  all: 'M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v6H3z M14 15h7v6h-7z',
  pending: 'M12 3a9 9 0 1 1-9 9 M12 7v5l3 2 M3 4h5M2 8h4',
  attention: 'M12 3 2 20h20z M12 9v5 M12 16.8v.2',
  failed: 'M12 3a9 9 0 1 0 .01 0 M9 9l6 6m0-6-6 6',
  success: 'M12 3a9 9 0 1 0 .01 0 M8 12l3 3 5-6',
  video: 'M2 5h15v14H2z M17 10l5-3v10l-5-3z M6 9h4',
  image: 'M3 4h18v16H3z M3 16l6-6 5 5 3-3 4 4 M16 8h.1',
  music: 'M9 17V6l11-3v12 M9 17a3 3 0 1 1-3-3h3 M20 15a3 3 0 1 1-3-3h3',
  tts: 'M3 10v4 M7 6v12 M12 3v18 M17 8v8 M21 10v4',
  text: 'M5 4h14v16H5z M9 9h6 M9 13h6 M9 17h3',
};
export function cutIcon(kind) {
  const d = Object.hasOwn(paths,kind) ? paths[kind] : paths.all;
  return `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
}

export function cutSwitches(inFlight) {
  const groups = [['','全部状态','all'],[inFlight,'排队与执行','pending'],['needs_attention','结果待核对','attention'],
    ['failed','已失败','failed'],['succeeded','已成功','success']];
  return `<nav class="cq-switch" aria-label="按作业状态快速筛选">${groups.map(([value,name,kind]) =>
    `<button type="button" data-cq-status="${esc(value)}" aria-controls="gen-rows">${cutIcon(kind)}${name}</button>`).join('')}</nav>`;
}

export function bindCutSwitches(root) {
  const nav = root.querySelector('.cq-switch');
  if (!nav) return () => {};
  const select = root.querySelector('#gen-status');
  const sync = () => {
    for (const item of nav.children) item.setAttribute('aria-pressed', String(item.dataset.cqStatus === select.value));
  };
  nav.addEventListener('click', e => {
    const item = e.target.closest('[data-cq-status]');
    if (!item || select.value === item.dataset.cqStatus) return;
    select.value = item.dataset.cqStatus;
    select.dispatchEvent(new Event('change', { bubbles:true }));
  });
  select.addEventListener('change', sync);
  sync();
  return sync;
}

const tones = new Map([['已成功','success'],['进行中','running'],['等待中','pending'],
  ['已失败','failed'],['需要处理','attention'],['已取消','idle']]);

export function cutBreakdown(jobs) {
  if (!jobs.length) return '';
  const counts = new Map();
  for (const job of jobs) {
    const label = publicStatus(job.status);
    counts.set(label, 1 + (counts.get(label) || 0));
  }
  const arcs = [], legend = [];
  let total = 0;
  for (const [label,n] of counts) {
    const part = n / jobs.length * 100;
    const tone = tones.get(label) || 'idle';
    arcs.push(`<circle class="cq-${tone}" cx="50" cy="50" r="45" pathLength="100" stroke="currentColor"
      stroke-dasharray="${part} 100" stroke-dashoffset="${-total}"/>`);
    total += part;
    legend.push(`<div><i class="cq-${tone}"></i>${esc(label)}<b>${n}</b></div>`);
  }
  return `<div class="cq-graph" title="按本页返回的作业统计，含已折叠的无主记录">
    <div class="cq-ring"><svg viewBox="0 0 100 100" aria-hidden="true" fill="none" stroke-width="7">${arcs.join('')}</svg>
      <span>本页</span><strong>${jobs.length}</strong></div>
    <div class="cq-key">${legend.join('')}</div></div>`;
}
