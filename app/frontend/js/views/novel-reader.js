import { api } from '../api.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { observeSearch } from '../ui/collection.js';
import { selectRange } from '../ui/text-evidence.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { charCount } from './writing-shared.js';
import { mountScriptReader } from './script-reader.js';

export function manuscriptToolbar(actions, history, script) {
  const compare = script && !preparation() ? '<button type="button" class="btn sm" id="doc-ref-toggle" title="同屏阅读小说原文">对照原文</button>' : '';
  const handoff = script ? '' : '<button type="button" class="btn sm" data-novel-script>改编剧本</button>';
  return `<div class="np-tools">
    <div class="np-reading">
      ${script ? '<button class="btn sm" type="button" aria-pressed="false" aria-controls="sp-paper" data-sp-read><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-board"/></svg><span>排版阅读</span></button>' : ''}
      ${preparation() ? '' : '<button class="btn sm" type="button" aria-pressed="false" data-np-focus>专注</button>'}
      <button class="btn sm" type="button" data-np-find aria-controls="np-find" aria-expanded="false" title="查找正文、调整字号和行距"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-search"/></svg>${script ? '查找' : '查找与排版'}</button>
      <button class="btn sm" type="button" data-np-notes aria-controls="np-notes" aria-expanded="false">${script ? '场次资料' : '章节资料'}</button>
    </div>
    <div class="np-actions">${compare}${history}${actions}${handoff}</div>
  </div>
  <div class="np-find" id="np-find" hidden>
    <div><input data-np-term class="ctl sm" type="search" placeholder="在正文中查找" aria-label="在正文中查找">
      <span role="status" data-np-results></span>
      <button type="button" class="btn sm" data-np-hit="-1">上处</button>
      <button type="button" class="btn sm" data-np-hit="1">下处</button></div>
    <div><select class="ctl sm" data-np-font aria-label="正文字号">
      <option value="">默认字号</option><option value="16px">16 px</option><option value="18px">18 px</option><option value="20px">20 px</option><option value="24px">24 px</option></select>
      <select class="ctl sm" data-np-leading aria-label="正文行距">
      <option value="">标准行距</option><option value="1.65">紧凑</option><option value="2.2">宽松</option></select>
      <button class="btn sm" type="button" data-np-close>收起</button></div>
  </div>`;
}

export function manuscriptNotes(brief, script) {
  return `<aside id="np-notes" aria-label="${script ? '场次资料' : '章节资料'}">
    <section class="np-index">${script ? `<div class="sp-scenes"><h3>场次 <span data-sp-total></span></h3>
      <button type="button" class="btn sm" data-sp-select>选中本场</button></div>` : '<h3>篇内小节</h3>'}<div data-np-index></div></section>
    ${brief}
    <section id="doc-matched-assets">
      <h3>命中资产 <span id="doc-matched-count">…</span></h3>
      ${script ? '<button type="button" class="btn sm" data-script-shots hidden>查看本稿候选</button>' : ''}
      <button type="button" class="btn sm" data-np-batch hidden></button>
      <p class="hint" data-np-hint hidden></p>
      <div id="doc-matched-list" class="doc-matched-list" hidden></div>
    </section>
  </aside>`;
}

// 只按可核对的标题行建临时索引。正文始终保留原样，不渲染用户输入的 HTML。
function outline(host, area, returnToText) {
  const text = area.value;
  const fragment = document.createDocumentFragment();
  const titles = /^[ \t　]*(?:#{1,6}[ \t]+|第[零〇一二三四五六七八九十百千万两\d]+[章回卷节部篇]|[一二三四五六七八九十百]+、)[^\n]{0,100}$/gm;
  for (const m of text.matchAll(titles)) {
    const item = document.createElement('button');
    item.type = 'button';
    item.textContent = m[0].trim().replace(/^#+\s*/, '');
    item.onclick = () => {
      if (text !== area.value) { outline(host, area, returnToText); return; }
      returnToText();
      selectRange(area, m.index, m.index + m[0].length);
    };
    fragment.append(item);
  }
  if (!fragment.childNodes.length) fragment.append('用「第一节」或「## 」开头的标题可在这里跳转。');
  host.replaceChildren(fragment);
}

function bindSearch(root, area, state) {
  const find = root.querySelector('[data-np-find]');
  const panel = root.querySelector('#np-find');
  const input = panel.querySelector('input');
  const result = panel.querySelector('[data-np-results]');
  const steps = panel.querySelectorAll('[data-np-hit]');
  let hits = [], current = -1;
  function scan() {
    hits = [];
    current = -1;
    const term = input.value;
    if (term) {
      const text = area.value;
      for (let i = text.indexOf(term); i !== -1; i = text.indexOf(term, i + term.length)) hits.push(i);
    }
    result.textContent = term ? hits.length + ' 处' : '';
    for (const button of steps) button.disabled = !hits.length;
  }
  const step = direction => {
    if (!hits.length) return;
    current = current < 0 ? (direction > 0 ? 0 : hits.length - 1) : (current + direction + hits.length) % hits.length;
    selectRange(area, hits[current], hits[current] + input.value.length);
    result.textContent = (current + 1) + ' / ' + hits.length;
  };
  observeSearch(input, scan);
  for (const button of steps) button.onclick = () => step(Number(button.dataset.npHit));
  const toggle = () => {
    panel.hidden = !panel.hidden;
    find.setAttribute('aria-expanded', String(!panel.hidden));
    if (!panel.hidden) { scan(); input.focus(); input.select(); }
    else area.focus({ preventScroll: true });
  };
  find.onclick = panel.querySelector('[data-np-close]').onclick = toggle;
  for (const el of [area, input]) el.addEventListener('keydown', e => {
    if (e.isComposing || panel.hidden || !['Escape', 'Enter'].includes(e.key)) return;
    if (e.key === 'Enter' && el === area) return;
    e.preventDefault();
    if (e.key === 'Escape') toggle();
    else step(e.shiftKey ? -1 : 1);
  });
  area.addEventListener('input', () => { if (!panel.hidden && input.value) scan(); });
  for (const key of ['font', 'leading']) {
    const select = panel.querySelector(`[data-np-${key}]`);
    select.value = state[key] || '';
    select.onchange = () => {
      state[key] = select.value;
      area.style.setProperty('--np-' + key, select.value);
      root.querySelector('#sp-paper')?.style.setProperty('--np-' + key, select.value);
    };
    select.onchange();
  }
}

// 只提供同项目、同稿、同版本且已出结果的批次，跳转前再次核对工作区版本。
function bindBatch(root, area, editor, signal) {
  if (!store.can('asset:read') || !store.can('doc:write')) return;
  const pid = store.currentId, docId = editor.draftFor;
  const button = root.querySelector('[data-np-batch]');
  const hint = root.querySelector('[data-np-hint]');
  const shots = root.querySelector('[data-script-shots]');
  let latest, seq = 0;
  if (shots) shots.onclick = () => {
    if (shots.hidden || editor.dirty || latest?.base_version !== editor.draftVersion) return;
    root.querySelector('#doc-extract').dispatchEvent(new CustomEvent('script:shots', { detail:{ runId:latest.id } }));
  };
  function paint() {
    button.hidden = !latest || editor.dirty || latest.base_version !== editor.draftVersion;
    if (shots) {
      shots.hidden = button.hidden;
      if (!shots.hidden) {
        shots.textContent = latest.counts?.pending ? `本稿候选 · ${latest.counts.pending} 条待处理` : '查看本稿候选';
        button.textContent = '在资产中心校对';
      }
      return;
    }
    if (!button.hidden) button.textContent = latest.counts?.pending ?
      `继续校对 · ${latest.counts.pending} 条待处理` : '查看本稿提取结果';
  }
  async function refresh(openId) {
    const request = ++seq;
    const version = editor.draftVersion;
    const active = () => request === seq && area.isConnected && !signal.aborted && version === editor.draftVersion;
    try {
      const runs = await api.extractRuns(pid, docId, { signal });
      if (!active()) return;
      latest = runs.find(r => r.project_id === pid && r.doc_id === docId && r.status === 'done' &&
        !r.stale && r.base_version === version && r.current_version === version);
      paint();
      if (!openId) return;
      if (editor.dirty || latest?.id !== openId) {
        hint.hidden = false;
        hint.textContent = '批次或正文已更新，请重新核对。';
        return;
      }
      gotoEntry({ module:'assets', sub:2, project_id:pid, onEnter: () => {
        localPosition('extractDesk').fromRun = openId;
      }});
    } catch {
      if (active() && openId) {
        hint.hidden = false;
        hint.textContent = '暂时无法核对批次，请重试。';
      }
    } finally {
      if (active()) button.disabled = false;
    }
  }
  button.onclick = () => {
    if (button.hidden || button.disabled || editor.dirty) return;
    button.disabled = true;
    hint.hidden = true;
    refresh(latest.id);
  };
  area.addEventListener('input', paint);
  area.addEventListener('writing-extraction-changed', () => refresh());
  area.addEventListener('writing-saved', () => { paint(); refresh(); });
  refresh();
}

export function mountManuscriptReader(root, area, editor, signal, script) {
  const state = localPosition(script ? 'scriptReader' : 'novelReader');
  const split = root.querySelector('#doc-split');
  const toggle = root.querySelector('[data-np-notes]');
  const notes = root.querySelector('#np-notes');
  const canvas = notes.parentElement;
  const focus = root.querySelector('[data-np-focus]');
  const index = notes.querySelector('[data-np-index]');
  const progress = root.querySelector('[data-np-progress]');
  const wide = () => canvas.clientWidth >= 950;
  let forced = editor.briefDraft ? true : undefined;
  function showNotes(open) {
    notes.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
  }
  const layout = () => {
    canvas.classList.toggle('np-stack', !wide());
    showNotes(forced ?? (wide() && !split.matches('.np-focus,.prep-writing')));
  };
  let frame, lastWide = wide();
  const observer = new ResizeObserver(() => {
    if (lastWide === wide()) return;
    lastWide = wide();
    // 对照分栏时，桌面上手动打开的资料不应挤到正文前占掉半屏。
    if (script && !lastWide && !editor.briefDraft && forced) forced = undefined;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(layout);
  });
  observer.observe(canvas);
  layout();
  toggle.onclick = () => { forced = notes.hidden; layout(); };
  if (script) root.querySelector('#doc-ref-toggle')?.addEventListener('click', () => {
    if (split.querySelector('.has-ref') && !wide() && !editor.briefDraft && forced) {
      forced = undefined;
      layout();
    }
  });
  const returnToText = () => { if (!wide()) { forced = false; layout(); } };
  if (focus) focus.onclick = () => {
    const on = split.classList.toggle('np-focus');
    focus.setAttribute('aria-pressed', String(on));
    focus.textContent = on ? '退出专注' : '专注';
    forced = on ? false : undefined;
    layout();
    area.focus({ preventScroll: true });
    if (on) split.scrollIntoView({ block:'start' });
  };
  const selection = () => {
    progress.textContent = area.selectionEnd > area.selectionStart ?
      '选中 ' + charCount(area.value.slice(area.selectionStart, area.selectionEnd)) + ' 字' : '';
  };
  for (const event of ['select', 'selectionchange', 'input']) area.addEventListener(event, selection);
  let timer;
  const stopScript = script && mountScriptReader(root, area, index, returnToText);
  if (!script) {
    const update = () => outline(index, area, returnToText);
    update();
    area.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(update, 250); });
  }
  bindSearch(root, area, state);
  bindBatch(root, area, editor, signal);
  return () => { if (stopScript) stopScript(); clearTimeout(timer); cancelAnimationFrame(frame); observer.disconnect(); };
}
