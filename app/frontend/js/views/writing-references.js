import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { charCount, KIND_LABEL } from './writing-shared.js';
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { renderView } from '../router.js';
import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { referenceLibrary } from '../ui/reference-library.js';

export function refDrawerHtml(title) {
  return `<aside class="card ref-drawer" id="ref-drawer-panel" hidden aria-label="创作参考">
    <div class="card-head">
      <h2>${esc(title)}</h2>
      <span class="sub" id="ref-drawer-chars"></span>
      <div class="right"><button type="button" class="btn xs" id="ref-drawer-close">收起</button></div>
    </div>
    <div class="wr-comparison">
      <div class="wr-doc-choice" data-fluid-picks>
        <select id="ref-drawer-doc" class="ctl sm" aria-label="选择对照稿件"></select>
        ${preparation() ? '<button type="button" class="btn xs" data-open-manuscript disabled>打开这份稿</button>' : ''}
      </div>
      <textarea class="ref-drawer-body" id="ref-drawer-body" readonly aria-label="已保存的对照正文" rows="24"></textarea>
      ${preparation() && store.can('doc:write') ? `<div class="wr-send" hidden>
        <span class="hint" role="status">在上方选一段文字</span>
        <button type="button" class="btn sm" data-use-excerpt disabled></button></div>` : ''}
    </div>
    ${preparation() && store.can('asset:read') ? '<div data-writing-library hidden></div>' : ''}
  </aside>`;
}

export function mountRefDrawer(root, { wrapSelector, toggleSelector, preferredKind, episodeId, excludeDocId, signal, shotCache, newShot }) {
  const wrap = root.querySelector(wrapSelector);
  const panel = wrap?.querySelector('#ref-drawer-panel');
  const compare = root.querySelector(toggleSelector);
  if (!panel || !compare) return;
  const project = store.currentId;
  const tab = shotCache ? 2 : preferredKind === 'novel' ? 1 : 0;
  const state = localPosition('writing-ref-' + tab + '-' + preparation());
  const libraryButton = root.querySelector('[data-open-library]');
  const host = panel.querySelector('[data-writing-library]');
  const select = panel.querySelector('#ref-drawer-doc');
  const body = panel.querySelector('#ref-drawer-body');
  const chars = panel.querySelector('#ref-drawer-chars');
  const jump = panel.querySelector('[data-open-manuscript]');
  const library = referenceLibrary(host, {
    signal, context: shotCache ? '本集引用' : '本文命中',
    visit: id => renderView('assets', { sub:0, param:id, evidenceOrigin:{
      scope:preparationScope(), destination:'assets', object:id, tab:0, title:'创作中心', id:'writing', sub:tab,
    }}),
  });
  if (shotCache) library?.update(shotCache.assetError ? null : shotCache.assets,
    shotCache.shots.flatMap(s => s.asset_ids || []), shotCache.shots.flatMap(s => s.variant_ids || []));

  let docs = [], pending;
  const send = panel.querySelector('.wr-send');
  const target = root.querySelector('#doc-text');
  if (send && (newShot || (target && !target.readOnly))) {
    const action = send.querySelector('button');
    const hint = send.querySelector('.hint');
    action.textContent = newShot ? '选段建镜' : '在光标后插入';
    const excerpt = () => body.value.slice(body.selectionStart, body.selectionEnd);
    const update = () => {
      const value = excerpt();
      const exceeds = newShot && value.length > 500;
      action.disabled = !value.trim() || exceeds;
      hint.textContent = exceeds ? '一镜最多 500 字，请缩短选段' :
        action.disabled ? '在上方选一段文字' : '已选 ' + charCount(value) + ' 字';
    };
    body.onselect = body.onkeyup = body.onmouseup = update;
    action.onclick = () => {
      update();
      if (action.disabled || send.hidden || panel.hidden || pending?.signal.aborted) return;
      const text = excerpt();
      if (newShot) { newShot(text); return; }
      const start = target.selectionEnd;
      target.setRangeText(text, start, start, 'select');
      target.dispatchEvent(new Event('input', { bubbles:true }));
      target.focus({ preventScroll:true });
      hint.textContent = '已插入草稿，尚未保存';
    };
  }
  const active = request => !request.signal.aborted && panel.isConnected && project === store.currentId;
  signal?.addEventListener('abort', () => pending?.abort(), { once:true });
  async function load(id) {
    pending?.abort();
    const request = pending = new AbortController();
    body.value = '载入中…';
    if (send) send.hidden = true;
    chars.textContent = '';
    if (jump) jump.disabled = true;
    try {
      if (!id) {
        select.replaceChildren();
        const rows = await api.documents(project, undefined, { signal:request.signal });
        if (!active(request)) return;
        const rank = d => (episodeId && d.episode_id === episodeId ? 0 : d.episode_id == null ? 2 : 4)
          + Number(d.kind !== preferredKind);
        docs = rows.filter(d => d.id !== excludeDocId).sort((a,b) =>
          rank(a) - rank(b) || a.episode_seq - b.episode_seq || a.id - b.id);
        select.innerHTML = docs.map(d => {
          const ep = d.episode_seq ? '第 ' + d.episode_seq + ' 集' : '共用';
          return `<option value="${d.id}">${esc(ep + ' · ' + KIND_LABEL[d.kind] + ' · ' + d.title)}</option>`;
        }).join('') || '<option value="">暂无可选文档</option>';
        if (!docs.length) { body.value = '项目还没有可供对照的其他稿件。'; return; }
        const remembered = state.forDoc === excludeDocId && docs.find(d => d.id === state.docId);
        const previous = localPosition('manuscripts')[preferredKind];
        const same = docs.find(d => d.id === previous && d.episode_id === episodeId);
        id = (remembered || same || docs[0]).id;
        select.value = String(id);
      }
      const data = await api.docContent(id, { signal:request.signal });
      if (!active(request)) return;
      state.docId = id;
      state.forDoc = excludeDocId;
      chars.textContent = charCount(data.content || '') + ' 字 · 已保存';
      body.value = data.content || '（空文档）';
      body.setSelectionRange(0,0);
      const source = docs.find(d => d.id === id);
      if (send && body.onselect && data.content && (source.episode_id == null || source.episode_id === episodeId)) {
        send.hidden = false;
        body.onselect();
      }
      body.scrollTop = 0;
      if (jump) jump.disabled = false;
    } catch (err) {
      if (active(request)) body.value = '读取失败，收起后可重试。' + err.message;
    }
  }
  function display(mode) {
    pending?.abort();
    if (!library && mode === 'library') mode = '';
    state.mode = mode;
    panel.hidden = !mode;
    wrap.classList.toggle('has-ref', !!mode);
    for (const [button,which] of [[compare,'compare'],[libraryButton,'library']]) {
      button?.classList.toggle('primary', mode === which);
      button?.setAttribute('aria-expanded',String(mode === which));
    }
    panel.querySelector('h2').textContent = mode === 'library' ? '参考图库' : '稿件对照';
    panel.querySelector('.wr-comparison').hidden = mode !== 'compare';
    if (host) host.hidden = mode !== 'library';
    chars.textContent = '';
    if (mode === 'compare') void load();
    if (mode === 'library') library.reveal();
  }
  compare.onclick = () => display(state.mode === 'compare' ? '' : 'compare');
  if (libraryButton) libraryButton.onclick = () => display(state.mode === 'library' ? '' : 'library');
  panel.querySelector('#ref-drawer-close').onclick = () => {
    const trigger = state.mode === 'library' ? libraryButton : compare;
    display('');
    trigger?.focus({ preventScroll:true });
  };
  select.onchange = () => { if (Number(select.value)) void load(Number(select.value)); };
  if (jump) jump.onclick = () => {
    const doc = docs.find(d => d.id === Number(select.value));
    if (doc) gotoEntry({ module:'writing', sub:doc.kind === 'script' ? 1 : 0, param:doc.id, episode_id:doc.episode_id });
  };
  display(state.mode || '');
  return {
    update:library?.update,
    preview(id, form) {
      display('library');
      library?.show(id, form);
      const bounds = panel.getBoundingClientRect();
      if (bounds.bottom < 70 || bounds.top > window.innerHeight) panel.scrollIntoView({block:'nearest'});
    },
  };
}
