import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { referenceDialog } from './asset-reference-actions.js';
import { editor, selection } from './writing-state.js';
import { sourceAnchor } from './script-source.js';
import { charCount, DOC_STATUS } from './writing-shared.js';

const episodeLabel = episode => '第 ' + episode.seq + ' 集 · ' + episode.title;
export const versionLabel = source => '原文 #' + source.id + ' · 版本 ' + source.version.replace(/^sha256:/, '').slice(0, 8);

function checkDocument(doc, id, kind, project, episode) {
  if (doc.id !== id || doc.kind !== kind || doc.project_id !== project || doc.episode_id !== episode) {
    throw new Error('稿件归属已更改，请重新打开后核对。');
  }
}

// 只在路由守卫放行后调用。只记定位信息，不持久化章节正文，也不建立虚假的来源关系。
export function rememberAdaptation(source, scriptId) {
  if (!source?.id || !scriptId || !source.version || source.project !== store.currentId
      || !source.target || source.target !== store.currentEpisodeId
      || (source.episode != null && source.episode !== source.target)) return;
  localPosition('novel-script').source = { ...source, scriptId };
  Object.assign(localPosition('writing-ref-1-' + preparation()), {
    mode: 'compare', forDoc: scriptId, docId: source.id,
  });
}

function mountReturn(root, signal, resetEditor) {
  const source = localPosition('novel-script').source;
  const episode = store.currentEpisode;
  if (!source || episode?.id !== source.target || selection.pickedDocId !== source.scriptId
      || source.project !== store.currentId || editor.draftFor !== source.scriptId) return;
  const bar = document.createElement('div');
  bar.className = 'novel-script-return';
  bar.innerHTML = `<span>第 ${episode.seq} 集 · 本次原章</span>
    <strong title="${esc(source.title)}">${esc(source.title)}</strong><small>${esc(versionLabel(source))}</small>
    <button type="button" class="btn sm" data-return-novel>返回原章</button>
    <span role="status" hidden></span>`;
  root.querySelector('.writing-doc-view > .page-head > .right')?.before(bar);
  const button = bar.querySelector('button');
  const status = bar.querySelector('[role=status]');
  button.addEventListener('click', async () => {
    if (button.disabled) return;
    button.disabled = true;
    status.hidden = true;
    const anchor = sourceAnchor(root, source.id);
    try {
      const doc = await api.document(source.id, { signal });
      if (signal?.aborted || !bar.isConnected || store.currentId !== source.project
          || store.currentEpisodeId !== source.target) return;
      checkDocument(doc, source.id, 'novel', source.project, source.episode);
      gotoEntry({ module: 'writing', sub: 0, param: source.id, project_id: source.project,
        episode_id: source.target, onEnter: () => {
          delete localPosition('novel-script').source;
          if (anchor) localPosition('novel-script').anchor = anchor;
          resetEditor();
        } });
    } catch (error) {
      status.hidden = false;
      status.textContent = '无法返回原章。' + error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function chooseScript(root, signal, resetEditor) {
  const project = store.currentId;
  const current = store.currentEpisodeId;
  const id = selection.pickedDocId;
  const episode = Number(root.querySelector('#doc-editor-title')?.dataset.docEp) || null;
  const version = editor.draftVersion;
  const dialog = referenceDialog('改编剧本', '<div class="novel-script-options" aria-live="polite"></div>');
  const panel = dialog.querySelector('.novel-script-options');
  const close = () => dialog.close();
  signal?.addEventListener('abort', close, { once: true });
  dialog.addEventListener('close', () => signal?.removeEventListener('abort', close), { once: true });
  const active = () => !signal?.aborted && root.isConnected && store.currentId === project
    && store.currentEpisodeId === current && selection.pickedDocId === id && editor.draftFor === id;
  const unsaved = () => editor.dirty || editor.briefDraft || editor.serverCopy != null;
  let changed = false;

  async function verify() {
    const [doc, data] = await Promise.all([api.document(id, { signal }), api.docContent(id, { signal })]);
    checkDocument(doc, id, 'novel', project, episode);
    if (!active() || unsaved() || !version || data.version !== version || editor.draftVersion !== version) {
      changed = true;
      throw new Error('原章内容已变化，请返回小说核对最新正文后再改编。');
    }
    if (!data.content.trim()) throw new Error('原章还没有正文，请写入并保存后再改编。');
    return doc;
  }

  function failed(error) {
    if (!dialog.open || signal?.aborted) return;
    const refresh = changed && active() && !unsaved();
    panel.innerHTML = `<p role="alert">${esc(error.message)}</p>
      <button class="btn sm" type="button">${refresh ? '查看最新原章' : '重新核对'}</button>`;
    panel.querySelector('button').onclick = refresh ? () => {
      if (!active() || unsaved()) return;
      close();
      gotoEntry({ module: 'writing', sub: 0, project_id: project, episode_id: current, param: id });
    } : load;
  }

  async function load() {
    if (unsaved()) {
      panel.innerHTML = '<p role="alert">原章有未保存的改动，请先核对并保存，再开始改编。</p>';
      return;
    }
    if (!current || (episode && episode !== current) || !store.currentEpisode) {
      panel.innerHTML = '<p role="alert">请先从分集栏选择要改编的集，再打开本集或共用原章。</p>';
      return;
    }
    panel.innerHTML = '<p role="status">核对已保存原文与本集剧本…</p>';
    try {
      const [doc, scripts] = await Promise.all([verify(), api.documents(project, 'script', { signal })]);
      if (!active() || !dialog.open) return;
      const source = { id, version, project, episode, target: current, title: doc.title };
      const label = episodeLabel(store.currentEpisode);
      const rows = scripts.filter(row => row.episode_id === current && row.kind === 'script' && row.project_id === project);
      const modal = root.querySelector('#nd-modal');
      const writable = store.can('doc:write') && modal;
      panel.innerHTML = `<div class="novel-script-source">
          <strong>${episode ? '' : '共用原文 · '}${esc(source.title)}</strong>
          <small>${esc(versionLabel(source))} · ${charCount(editor.draft).toLocaleString()} 字</small>
        </div>
        <strong>${esc(label)}</strong>
        <p>${rows.length ? '选择已有剧本，与原章同屏对照。' : '本集还没有剧本。'}${writable ? '' : '当前仅可阅读已有剧本。'}</p>
        ${writable ? '<button type="button" class="btn primary" data-new-script>新建本集剧本</button>' : ''}
        <div class="novel-script-list">${rows.map(row => `
          <button type="button" data-open-script="${row.id}">
            <span><strong>${esc(row.title)}</strong>
              <small>#${row.id} · ${esc(DOC_STATUS[row.status]?.[0] || row.status)} · ${esc(row.updated_at)}</small></span>
            <span>打开对照</span>
          </button>`).join('')}</div>`;
      const create = panel.querySelector('[data-new-script]');
      if (create) create.onclick = () => {
        dialog.addEventListener('close', () => {
          if (!active() || !store.can('doc:write')) return;
          modal.dispatchEvent(new CustomEvent('start-script', { detail: { source, label, verify } }));
          modal.querySelector('#nd-tab-manual')?.focus({ preventScroll: true });
        }, { once: true });
        close();
      };
      panel.querySelectorAll('[data-open-script]').forEach(button => {
        button.onclick = async () => {
          const scriptId = Number(button.dataset.openScript);
          panel.inert = true;
          try {
            const [script] = await Promise.all([api.document(scriptId, { signal }), verify()]);
            if (!active() || !dialog.open) return;
            checkDocument(script, scriptId, 'script', project, current);
            close();
            gotoEntry({ module: 'writing', sub: 1, project_id: project, episode_id: current,
              param: scriptId, onEnter: () => { resetEditor(); rememberAdaptation(source, scriptId); } });
          } catch (error) {
            failed(error);
          } finally {
            panel.inert = false;
          }
        };
      });
    } catch (error) {
      failed(error);
    }
  }
  load();
}

export function mountNovelScript(root, tab, signal, resetEditor) {
  const link = localPosition('novel-script');
  if (link.source && (tab !== 1 || selection.pickedDocId !== link.source.scriptId)) delete link.source;
  if (tab === 1) mountReturn(root, signal, resetEditor);
  if (tab === 0) root.querySelector('[data-novel-script]')?.addEventListener('click', () => {
    chooseScript(root, signal, resetEditor);
  });
}
