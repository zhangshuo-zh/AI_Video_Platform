import { api } from '../api.js';
import { escapeHtml as esc } from '../util.js';
import { changedSpan, excerpt, selectRange } from '../ui/text-evidence.js';
import { localPosition } from './preparation.js';

export const readingTools = `<div class="prep-line prep-reading">
  <button class="btn sm" type="button" data-read-mode aria-pressed="false">专注写作</button>
  <button class="btn sm" type="button" data-read-diff aria-expanded="false" aria-controls="prep-copy">对照已保存稿</button>
  <span class="hint" data-read-status role="status"></span>
</div>`;

export function mountReading(root, area, docId, editor) {
  const current = () => area.isConnected && editor.draftFor === docId;
  const status = root.querySelector('[data-read-status]');
  const origin = localPosition('origin').value;
  const adaptation = localPosition('novel-script');
  const selected = adaptation.anchor;
  delete adaptation.anchor;
  const range = (origin?.object === docId && origin.anchor) || (selected?.object === docId && selected);
  if (range) {
    if (origin) delete origin.anchor;
    const matches = () => !editor.dirty && range.version === editor.draftVersion;
    if (matches()) {
      requestAnimationFrame(() => { if (current() && matches()) selectRange(area, ...range.range); });
      if (status) status.textContent = range === selected ? '已定位到对照选段' : '已定位到证据原文';
    } else {
      const text = '正文已变化，请重新核对位置';
      if (status) status.textContent = text;
      else window.dispatchEvent(new CustomEvent('app:toast', { detail: { kind:'warn', text } }));
    }
  }
  const compare = root.querySelector('[data-read-diff]');
  if (!compare && !area.closest('.np-view')) return;
  const panel = root.querySelector('#prep-copy');
  const read = root.querySelector('[data-read-mode]');
  const state = localPosition('reader');
  // 只记已保存版本的数字位置，不保留正文。来源引文优先于上次阅读位置。
  const positions = state.positions ??= new Map();
  const savedPlace = positions.get(docId);
  function remember() {
    if (editor.draftFor !== docId || editor.dirty) return;
    positions.set(docId, { version:editor.draftVersion, start:area.selectionStart,
      end:area.selectionEnd, top:area.scrollTop, direction:area.selectionDirection });
  }
  for (const event of ['blur','select','keyup','pointerup','scroll','writing-saved']) area.addEventListener(event, remember);
  if (!range && !editor.dirty && savedPlace?.version === editor.draftVersion) {
    requestAnimationFrame(() => {
      if (!current() || editor.dirty || editor.draftVersion !== savedPlace.version) return;
      area.setSelectionRange(savedPlace.start, savedPlace.end, savedPlace.direction);
      area.scrollTop = savedPlace.top;
    });
  }
  if (!compare) return remember;
  const mode = on => {
    state.focus = on;
    root.querySelector('#doc-split')?.classList.toggle('prep-writing', on);
    read.setAttribute('aria-pressed', String(on));
    read.textContent = on ? '退出专注' : '专注写作';
  };
  mode(!!state.focus);
  read.onclick = () => {
    mode(!state.focus);
    area.focus({ preventScroll: true });
  };
  let saved, pending, timer;
  const close = () => {
    pending?.abort();
    clearTimeout(timer);
    saved = null;
    panel.hidden = true;
    panel.replaceChildren();
    compare.setAttribute('aria-expanded', 'false');
  };
  function paint() {
    if (!current() || !saved) return;
    const span = changedSpan(saved.content, area.value);
    status.textContent = editor.draftVersion !== saved.version ? '版本有变化，请重新打开对照' :
      span ? '已标出首处至末处改动' : '与读取时的保存稿一致';
    panel.innerHTML = `<h3>已保存 · ${esc(saved.version.slice(7,17))}</h3>` +
      (span ? excerpt(saved.content, [span.start,span.a]) + '<h3>当前编辑</h3>' + excerpt(area.value,[span.start,span.b])
        + '<button type="button" class="btn sm" data-read-locate>回到改动处</button>'
        : '<p class="prep-copy">' + esc(saved.content) + '</p>');
    const locate = panel.querySelector('[data-read-locate]');
    if (locate) locate.onclick = () => {
      const next = changedSpan(saved.content, area.value);
      if (next) selectRange(area, next.start, next.b);
    };
  }
  compare.onclick = async () => {
    if (!panel.hidden) { close(); status.textContent = ''; return; }
    panel.hidden = false;
    panel.textContent = '读取已保存稿…';
    compare.setAttribute('aria-expanded','true');
    pending = new AbortController();
    const {signal} = pending;
    try {
      const result = await api.docContent(docId, {signal});
      if (!signal.aborted && current()) { saved = result; paint(); }
    } catch {
      if (!signal.aborted && current()) panel.textContent = '读取失败，草稿已保留。关闭后可重试。';
    }
  };
  area.addEventListener('input', () => {
    if (!saved) return;
    clearTimeout(timer);
    timer = setTimeout(paint, 125);
  });
  return () => { remember(); close(); };
}
