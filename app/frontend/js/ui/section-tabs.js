import { escapeHtml as esc } from '../util.js';

// 保留原有路由编号，允许任务流按阅读顺序呈现。
export function sectionTabs(label, labels, current, order = labels.map((_, i) => i)) {
  return `<nav class="wr-tabs" aria-label="${esc(label)}">${order.map(i =>
    `<button type="button" data-sub="${i}" ${i === current ? 'aria-current="page"' : ''}>${esc(labels[i])}</button>`).join('')}</nav>`;
}
