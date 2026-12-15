import { escapeHtml } from '../util.js';
import { store } from '../store.js';
import { charCount, KIND_LABEL } from './writing-shared.js';
import { api } from '../api.js';

let refDrawer = { open: false, docId: null, docs: [], content: '', loading: false, error: '', projectId: null };
let refDrawerSeq = 0;

function refDrawerHtml(titleLabel) {
  return `<aside class="card ref-drawer" id="ref-drawer-panel" ${refDrawer.open ? '' : 'hidden'} aria-label="${escapeHtml(titleLabel)}">
    <div class="card-head">
      <h2>${escapeHtml(titleLabel)}</h2>
      <span class="sub" id="ref-drawer-chars"></span>
      <div class="right"><button type="button" class="btn xs" id="ref-drawer-close">收起</button></div>
    </div>
    <div class="card-body u-pad-sm" style="padding:10px 14px;border-bottom:1px solid var(--line)">
      <select id="ref-drawer-doc" class="ctl sm"></select>
    </div>
    <pre class="ref-drawer-body" id="ref-drawer-body">载入中…</pre>
  </aside>`;
}

function mountRefDrawer(root, { wrapSelector, toggleSelector, preferredKind, episodeId, excludeDocId = null }) {
  const wrap = root.querySelector(wrapSelector);
  const panel = root.querySelector('#ref-drawer-panel');
  const toggleBtn = root.querySelector(toggleSelector);
  const selectEl = root.querySelector('#ref-drawer-doc');
  const bodyEl = root.querySelector('#ref-drawer-body');
  const charsEl = root.querySelector('#ref-drawer-chars');
  if (!wrap || !panel || !toggleBtn || !selectEl || !bodyEl) return;

  if (refDrawer.projectId !== store.currentId) {
    refDrawer.docId = null;
    refDrawer.docs = [];
    refDrawer.content = '';
    refDrawer.error = '';
    refDrawer.projectId = store.currentId;
  }

  const syncVisibility = () => {
    panel.hidden = !refDrawer.open;
    wrap.classList.toggle('has-ref', refDrawer.open);
    toggleBtn.classList.toggle('primary', refDrawer.open);
  };

  const paintContent = () => {
    if (refDrawer.loading) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = '载入中…';
      return;
    }
    if (refDrawer.error) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = refDrawer.error;
      return;
    }
    if (!refDrawer.docs.length) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = '当前项目还没有可对照的稿件。';
      return;
    }
    if (charsEl) charsEl.textContent = `${charCount(refDrawer.content)} 字`;
    bodyEl.textContent = refDrawer.content || '（这篇文档目前还是空的）';
  };

  const loadContent = async (docId) => {
    const seq = ++refDrawerSeq;
    refDrawer.docId = docId;
    refDrawer.loading = true;
    refDrawer.error = '';
    paintContent();
    try {
      const data = await api.docContent(docId);
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.content = data.content || '';
      refDrawer.loading = false;
      paintContent();
    } catch (err) {
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.loading = false;
      refDrawer.error = `读取失败：${err.message}`;
      paintContent();
    }
  };

  const loadDocsAndPaint = async () => {
    const seq = ++refDrawerSeq;
    refDrawer.loading = true;
    refDrawer.error = '';
    paintContent();
    try {
      const all = await api.documents(store.currentId);
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      const rank = (d) => {
        const sameEp = episodeId != null && d.episode_id === episodeId ? 0 : (d.episode_id == null ? 1 : 2);
        const sameKind = d.kind === preferredKind ? 0 : 1;
        return [sameEp, sameKind, d.episode_seq || 0, d.id];
      };
      refDrawer.docs = all
        .filter((d) => d.id !== excludeDocId)
        .sort((a, b) => {
          const ra = rank(a);
          const rb = rank(b);
          return ra[0] - rb[0] || ra[1] - rb[1] || ra[2] - rb[2] || ra[3] - rb[3];
        });
      selectEl.innerHTML = refDrawer.docs.length
        ? refDrawer.docs.map((d) => {
            const ep = d.episode_seq ? `第${d.episode_seq}集` : '共用';
            return `<option value="${d.id}">[${escapeHtml(ep)}·${escapeHtml(KIND_LABEL[d.kind] || d.kind)}] ${escapeHtml(d.title)}</option>`;
          }).join('')
        : '<option value="">暂无可选文档</option>';
      if (!refDrawer.docs.length) {
        refDrawer.docId = null;
        refDrawer.loading = false;
        paintContent();
        return;
      }
      if (!refDrawer.docs.some((d) => d.id === refDrawer.docId)) {
        refDrawer.docId = refDrawer.docs[0].id;
      }
      selectEl.value = String(refDrawer.docId);
      await loadContent(refDrawer.docId);
    } catch (err) {
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.loading = false;
      refDrawer.error = `拉取文档列表失败：${err.message}`;
      paintContent();
    }
  };

  syncVisibility();
  if (refDrawer.open) void loadDocsAndPaint();

  toggleBtn.addEventListener('click', () => {
    refDrawer.open = !refDrawer.open;
    syncVisibility();
    if (refDrawer.open) void loadDocsAndPaint();
  });
  root.querySelector('#ref-drawer-close')?.addEventListener('click', () => {
    refDrawer.open = false;
    syncVisibility();
  });
  selectEl.addEventListener('change', (e) => {
    const id = Number(e.target.value);
    if (Number.isFinite(id) && id > 0) void loadContent(id);
  });
}

export { refDrawer, refDrawerHtml, mountRefDrawer };
