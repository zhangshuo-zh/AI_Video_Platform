import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { charCount, KIND_LABEL } from './writing-shared.js';
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { renderView } from '../router.js';
import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { referenceLibrary } from '../ui/reference-library.js';
import { selectRange } from '../ui/text-evidence.js';
import { mountStoryboardSource } from './storyboard-source.js';
import { mountScriptSource, verifySource } from './script-source.js';

const jumpAction = '<button type="button" class="btn xs" data-open-manuscript disabled>打开这份稿</button>';
const sendAction = `<div class="wr-send" hidden>
  <span class="hint" role="status">在上方选一段文字</span>
  <button type="button" class="btn sm" data-use-excerpt disabled></button></div>`;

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
        ${preparation() ? jumpAction : ''}
      </div>
      <textarea class="ref-drawer-body" id="ref-drawer-body" readonly aria-label="已保存的对照正文" rows="24"></textarea>
      ${preparation() && store.can('doc:write') ? sendAction : ''}
    </div>
    ${preparation() && store.can('asset:read') ? '<div data-writing-library hidden></div>' : ''}
  </aside>`;
}

export function mountRefDrawer(root, { wrapSelector, toggleSelector, preferredKind, episodeId, excludeDocId, signal, shotCache, newShot, importedSource }) {
  const wrap = root.querySelector(wrapSelector);
  const panel = wrap?.querySelector('#ref-drawer-panel');
  const compare = root.querySelector(toggleSelector);
  if (!panel || !compare) return;
  const project = store.currentId;
  const scope = preparationScope();
  const tab = shotCache ? 2 : preferredKind === 'novel' ? 1 : 0;
  const state = localPosition('writing-ref-' + tab + '-' + preparation());
  // 只在分镜对照中优先定位本次来源，不改稿件目录或强行展开抽屉。
  if (shotCache && importedSource) Object.assign(state, {
    docId: importedSource.id, episode: importedSource.episode, forDoc: excludeDocId,
    manuscript: localPosition('manuscripts').script, imported: importedSource,
  });
  const origin = tab === 1 ? localPosition('novel-script').source : null;
  const chapter = origin && origin.scriptId === excludeDocId ? origin : null;
  const libraryButton = root.querySelector('[data-open-library]');
  const host = panel.querySelector('[data-writing-library]');
  const select = panel.querySelector('#ref-drawer-doc');
  const body = panel.querySelector('#ref-drawer-body');
  const chars = panel.querySelector('#ref-drawer-chars');
  if (tab !== 0 && !preparation()) {
    select.insertAdjacentHTML('afterend', jumpAction);
    if (store.can('doc:write')) body.insertAdjacentHTML('afterend', sendAction);
  }
  const jump = panel.querySelector('[data-open-manuscript]');
  const params = { episodeId, state, signal, reload:() => load() };
  const board = tab === 2 ? mountStoryboardSource(panel, params) : null;
  const sourcePane = board || (tab === 1 ? mountScriptSource(panel, params) : null);
  if (board && state.imported && state.manuscript !== localPosition('manuscripts').script) delete state.imported;
  if (board && state.imported) compare.textContent = '对照来源';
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
    action.textContent = newShot ? '选段建镜' : sourcePane ? '插入剧本' : '在光标后插入';
    const excerpt = () => body.value.slice(body.selectionStart, body.selectionEnd);
    const update = () => {
      const value = excerpt();
      const exceeds = newShot && charCount(value) > 500;
      action.disabled = !value.trim() || exceeds || !!(sourcePane && !sourcePane.eligible());
      hint.textContent = exceeds ? '一镜最多 500 字，请缩短选段' :
        action.disabled ? '在上方选一段文字' : '已选 ' + charCount(value) + ' 字';
    };
    body.onselect = body.onkeyup = body.onmouseup = update;
    action.onclick = () => {
      update();
      if (action.disabled || send.hidden || panel.hidden || pending?.signal.aborted) return;
      const text = excerpt();
      if (newShot) {
        const source = board?.snapshot();
        if (source) newShot(text, source);
        return;
      }
      if (!target.isConnected || target.readOnly || !store.can('doc:write')) return;
      const start = target.selectionEnd;
      target.setRangeText(text, start, start, 'select');
      target.dispatchEvent(new Event('input', { bubbles:true }));
      if (sourcePane) selectRange(target, start, start + text.length);
      else target.focus({ preventScroll:true });
      hint.textContent = '已插入草稿，尚未保存';
    };
  }
  const active = request => !request.signal.aborted && !signal?.aborted && panel.isConnected
    && state.mode === 'compare' && scope === preparationScope();
  function chooseManually(message) {
    const placeholder = new Option('请选择对照稿', '');
    placeholder.disabled = true;
    select.prepend(placeholder);
    select.value = '';
    body.value = message;
  }
  signal?.addEventListener('abort', () => pending?.abort(), { once:true });
  async function load(id) {
    pending?.abort();
    const fromMenu = !!id;
    const request = pending = new AbortController();
    sourcePane?.set();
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
        docs = rows.filter(d => d.id !== excludeDocId && (!sourcePane || d.project_id === project)).sort((a,b) =>
          rank(a) - rank(b) || a.episode_seq - b.episode_seq || a.id - b.id);
        select.innerHTML = docs.map(d => {
          const ep = d.episode_seq ? '第 ' + d.episode_seq + ' 集' : '共用';
          const label = ep + ' · ' + KIND_LABEL[d.kind] + (sourcePane ? ' #' + d.id : '') + ' · ' + d.title;
          return `<option value="${d.id}">${esc(label)}</option>`;
        }).join('') || '<option value="">暂无可选文档</option>';
        const previous = localPosition('manuscripts')[preferredKind];
        const switchedScript = board && previous && state.manuscript !== previous;
        const remembered = !switchedScript && state.forDoc === excludeDocId && docs.find(d => d.id === state.docId);
        const expected = chapter && state.docId === chapter.id ? chapter.episode : state.episode;
        if (sourcePane && !switchedScript && state.docId && state.forDoc === excludeDocId && (!remembered ||
            remembered.episode_id !== expected || (state.docId === chapter?.id && remembered.kind !== 'novel')
            || (state.imported && remembered.kind !== state.imported.kind))) {
          return chooseManually(board ? '对照稿已移走或不可见，请重新选择。' :
            '原章已移走或不可见，请返回核对，或手动选择其他稿件。');
        }
        if (!docs.length) { body.value = '项目还没有可供对照的其他稿件。'; return; }
        const same = docs.find(d => d.id === previous && d.kind === preferredKind &&
          (d.episode_id === episodeId || (board && d.episode_id == null)));
        const suggested = sourcePane ? docs.find(d => d.kind === preferredKind &&
          (d.episode_id === episodeId || d.episode_id == null)) : docs[0];
        id = (remembered || same || suggested)?.id;
        if (!id) return chooseManually(board ? '没有本集或共用剧本，请手动选择其他对照稿。' :
          '没有本集或共用小说，可手动选择其他稿件对照。');
        select.value = String(id);
      }
      const source = docs.find(d => d.id === id);
      if (!source) return;
      if (fromMenu && state.imported && state.imported.id !== id) {
        delete state.imported;
        compare.textContent = '对照剧本';
      }
      if (board) panel.querySelector('h2').textContent = KIND_LABEL[source.kind] + '对照';
      // 手动切换时菜单可能已打开很久。记住用户点中的 ID，失败时刷新仍重试这一篇。
      if (sourcePane) Object.assign(state, { docId:id, forDoc:excludeDocId, episode:source.episode_id });
      if (board) state.manuscript = localPosition('manuscripts').script;
      const [data] = await Promise.all([
        api.docContent(id, { signal:request.signal }),
        sourcePane && fromMenu && verifySource(source, request.signal),
      ]);
      if (!active(request)) return;
      if (sourcePane && (data.id !== source.id || data.title !== source.title || !data.version)) {
        throw new Error('稿件信息已变化。');
      }
      if (!sourcePane) Object.assign(state, { docId:id, forDoc:excludeDocId });
      chars.textContent = charCount(data.content || '') + ' 字 · 已保存';
      if (sourcePane) chars.textContent += ' · ' + data.version.replace(/^sha256:/, '').slice(0,8);
      if (chapter?.id === id && data.version !== chapter.version) chars.textContent += ' · 原章已更新，显示最新版';
      if (state.imported?.id === id && data.version !== state.imported.version) chars.textContent += ' · 导入后原稿已更新，显示最新版';
      body.value = data.content || '（空文档）';
      body.setSelectionRange(0,0);
      body.scrollTop = 0;
      sourcePane?.set(source, data, () => active(request), request.signal);
      if (send && body.onselect && data.content && (source.episode_id == null || source.episode_id === episodeId)) {
        send.hidden = false;
        body.onselect();
      }
      if (sourcePane && !sourcePane.eligible()) chars.textContent += ' · 跨集只读';

      if (jump) jump.disabled = false;
    } catch (err) {
      if (active(request)) body.value = (sourcePane ? '读取失败，请刷新对照。' : '读取失败，收起后可重试。') + err.message;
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
    panel.querySelector('h2').textContent = mode === 'library' ? '参考图库' : board ? '剧本对照' : sourcePane ? '原文对照' : '稿件对照';
    panel.querySelector('.wr-comparison').hidden = mode !== 'compare';
    if (host) host.hidden = mode !== 'library';
    chars.textContent = '';
    if (mode === 'compare') void load();
    else sourcePane?.set();
    if (mode === 'library') library.reveal();
  }
  // 只在手动展开时带到标题，恢复上次状态时保留阅读位置。
  function toggle(which) {
    if (state.mode === which) return display('');
    display(which);
    const bounds = panel.getBoundingClientRect();
    if (bounds.top < 60 || bounds.top + Math.min(window.innerHeight - 76, bounds.height) > window.innerHeight + 1) {
      panel.scrollIntoView({ block:'start', behavior:'instant' });
    }
  }
  compare.onclick = () => toggle('compare');
  if (libraryButton) libraryButton.onclick = () => toggle('library');
  panel.querySelector('#ref-drawer-close').onclick = () => {
    const trigger = state.mode === 'library' ? libraryButton : compare;
    display('');
    trigger?.focus({ preventScroll:true });
    const rect = trigger?.getBoundingClientRect();
    if (rect && (rect.top < 60 || rect.bottom > innerHeight)) {
      trigger.scrollIntoView({ block:'center', behavior:'instant' });
    }
  };
  select.onchange = () => { if (Number(select.value)) void load(Number(select.value)); };
  if (jump && !sourcePane) jump.onclick = () => {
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
