/** 只保留当前结果内的稳定 ID。调用方负责在筛选前展示范围说明。 */
import { escapeHtml as esc } from '../util.js';

export function retainVisible(selected, ids) {
  const visible = ids instanceof Set ? ids : new Set(ids);
  const removed = [];
  for (const id of selected) {
    if (!visible.has(id)) {
      selected.delete(id);
      removed.push(id);
    }
  }
  return removed;
}

export function observeSearch(input, change) {
  let previous = input.value;
  const update = event => {
    if (event.isComposing || previous === input.value) return;
    previous = input.value;
    change(previous);
  };
  input.addEventListener('input', update);
  input.addEventListener('compositionend', update);
  return update;
}

export function modeSwitch(list, label) {
  return `<div class="prep-modes" role="group" aria-label="${esc(label)}显示方式">
    <button type="button" class="btn sm" data-grid data-view-mode="grid" aria-pressed="${!list}">网格</button>
    <button type="button" class="btn sm" data-list data-view-mode="list" aria-pressed="${!!list}">清单</button>
  </div>`;
}

export function bindModes(root, list, paint) {
  const grid = root.querySelector('[data-grid]'), rows = root.querySelector('[data-list]');
  if (!grid || !rows) return;
  function apply(next) {
    rows.setAttribute('aria-pressed', String(next));
    grid.setAttribute('aria-pressed', String(!next));
    paint(next);
  }
  grid.onclick = () => apply(false);
  rows.onclick = () => apply(true);
  apply(list);
}

export function mediaThumb(url, label, fallback = '', preview = '') {
  return url ? `<img loading="lazy" decoding="async" src="${esc(url)}" alt="${esc(label)}"${preview ? ' data-preview="' + esc(preview) + '"' : ''}>` : fallback;
}

export function pageSlice(rows, state, size = 48) {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  state.page = Math.min(pages, Math.max(1, state.page || 1));
  const start = size * (state.page - 1);
  return { items: rows.slice(start, start + size), pages, number: state.page };
}

export function pagination({ number, pages }) {
  if (pages < 2) return '';
  return `<nav class="prep-pager" aria-label="分页">
    <button class="btn sm" data-prep-page="${number - 1}" ${number === 1 ? 'disabled' : ''}>上一页</button>
    <span role="status">第 ${number} / ${pages} 页</span>
    <button class="btn sm" data-prep-page="${number + 1}" ${number === pages ? 'disabled' : ''}>下一页</button>
  </nav>`;
}

export const scopeHint = '切换排版保留选择，筛选会取消隐藏项的勾选。';
