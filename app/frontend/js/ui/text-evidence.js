/** 提取偏移按 Unicode 码位计，textarea 选区使用 UTF-16，下标只在这里换算。 */
import { escapeHtml as esc } from '../util.js';

export function textRange(content, { quote, start, end, line }) {
  if (Number.isInteger(line) && line > 0) {
    const parts = content.split('\n', line);
    if (parts.length !== line) return null;
    const to = parts.join('\n').length;
    return [to - parts.at(-1).length, to];
  }
  if (!quote || !Number.isInteger(start) || start < 0 || !Number.isInteger(end) || end <= start) return null;
  const points = Array.from(content);
  if (end > points.length || points.slice(start, end).join('') !== quote) return null;
  const from = points.slice(0, start).join('').length;
  return [from, from + quote.length];
}

export function excerpt(text, range) {
  if (!range) return '<p class="hint">没有精确位置，请核对来源。</p>';
  const [a, b] = range;
  return `<blockquote class="prep-excerpt">${a > 125 ? '…' : ''}${esc(text.slice(Math.max(0,a-125),a))}<mark>${esc(text.slice(a,b))}</mark>${esc(text.slice(b,b+125))}${text.length > b+125 ? '…' : ''}</blockquote>`;
}

export function selectRange(area, start, end) {
  area.focus({ preventScroll: true });
  area.setSelectionRange(start, end);
  const style = getComputedStyle(area);
  const mirror = document.createElement('div');
  Object.assign(mirror.style, { position: 'fixed', left: '-10000px', top: '0', whiteSpace: 'pre-wrap',
    overflowWrap: 'break-word', font: style.font, lineHeight: style.lineHeight, letterSpacing: style.letterSpacing,
    width: area.clientWidth + 'px', boxSizing: 'border-box', padding: style.padding });
  mirror.textContent = area.value.slice(0, start) + '│';
  document.body.append(mirror);
  area.scrollTop = Math.max(0, mirror.offsetHeight - area.clientHeight / 2);
  mirror.remove();
  area.scrollIntoView({ block: 'nearest' });
}

// 连续编辑范围，只标首尾相同部分之间的内容。多处编辑时不伪造逐行对齐。
export function changedSpan(saved, draft) {
  let start = 0, a = saved.length, b = draft.length;
  while (start < a && start < b && saved[start] === draft[start]) start++;
  while (a > start && b > start && saved[a-1] === draft[b-1]) { a--; b--; }
  return start === a && start === b ? null : {start, a, b};
}
