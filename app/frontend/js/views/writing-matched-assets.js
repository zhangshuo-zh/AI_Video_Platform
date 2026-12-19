import { ASSET_KIND_LABELS } from '../enums.js';
import { escapeHtml } from '../util.js';
import { gotoEntry } from '../goto.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { editorMatcher } from './writing-match.js';

function bindMatchedAssets(root, ta, signal, references) {
  /* ---------- 左侧下半区：本文命中资产速查 ----------
     资产清单只拉一次（资产变动后整页刷新会重来），打字时只在本地重扫
     ta.value。防抖回调只重画 #doc-matched-count / #doc-matched-list，
     绝不碰 textarea —— 光标、选区和输入法组合态都不受影响。 */
  const docsPanel = root.querySelector('#doc-split');
  let matchedAssets = [];
  let matcher;
  let lastMatches;
  let matchedTimer = null;

  const matchedItemHtml = (a) => {
    const kindLabel = ASSET_KIND_LABELS[a.kind] || a.kind || '资产';
    const summary = String(a.summary || a.consistency_prompt || '').replace(/\s+/g, ' ').trim();
    return `
      <div class="wr-hit"><div class="doc-matched-item" data-matched-asset="${a.id}" role="button" tabindex="0"
           title="${escapeHtml(`${kindLabel} · ${a.name || ''}${summary ? ' · ' + summary : ''}`)}">
        <span class="doc-matched-head">
          <span class="chip gray doc-matched-kind">${escapeHtml(kindLabel)}</span>
          <span class="doc-matched-name">${escapeHtml(a.name || '')}</span>
        </span>
        <span class="doc-matched-summary">${escapeHtml(summary || '还没有简介')}</span>
      </div>${references?.update ? `<button type="button" class="btn xs" data-peek-asset="${a.id}" aria-label="查看${escapeHtml(a.name)}的参考图">看图</button>` : ''}</div>`;
  };

  const paintMatched = (indexes) => {
    if (!docsPanel?.isConnected) return;
    if (lastMatches?.length === indexes.length && indexes.every((id, i) => lastMatches[i] === id)) return;
    lastMatches = indexes;
    const countEl = root.querySelector('#doc-matched-count');
    const listEl = root.querySelector('#doc-matched-list');
    if (!countEl || !listEl) return;
    const hits = indexes.map((i) => matchedAssets[i]);
    references?.update?.(matchedAssets, hits.map(a => a.id));
    countEl.textContent = `${hits.length} 项`;
    if (!hits.length) {
      listEl.hidden = true;
      listEl.innerHTML = '';
      return;
    }
    listEl.hidden = false;
    listEl.innerHTML = hits.map(matchedItemHtml).join('');
    listEl.querySelectorAll('[data-peek-asset]').forEach(btn => {
      btn.onclick = () => references.preview(Number(btn.dataset.peekAsset));
    });
    listEl.querySelectorAll('[data-matched-asset]').forEach((el) => {
      const jump = () => {
        const id = Number(el.dataset.matchedAsset);
        if (Number.isFinite(id)) gotoEntry({ module: 'assets', sub: 0, asset_id: id });
      };
      el.addEventListener('click', jump);
      el.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); jump(); }
      });
    });
  };

  const scheduleMatched = () => {
    matcher?.invalidate();
    if (matchedTimer) clearTimeout(matchedTimer);
    matchedTimer = setTimeout(() => {
      matchedTimer = null;
      if (!docsPanel?.isConnected) return;
      matcher?.scan(ta.value);
    }, 250);
  };

  const loadMatchedAssets = async () => {
    try {
      if (!store.can('asset:read')) {
        root.querySelector('#doc-matched-assets')?.setAttribute('hidden','');
        return;
      }
      const list = await api.assets(store.currentId, undefined, 'all', { signal, includeForms: !!references?.update });
      if (!docsPanel?.isConnected) return;
      matchedAssets = Array.isArray(list) ? list : [];
      matcher = editorMatcher(matchedAssets, paintMatched);
      matcher.scan(ta.value);
    } catch {
      // 静默兜底：资产清单读不到不该挡住写作，也不弹错误框
      if (!docsPanel?.isConnected) return;
      matchedAssets = [];
      references?.update?.(null);
      const countEl = root.querySelector('#doc-matched-count');
      const listEl = root.querySelector('#doc-matched-list');
      if (countEl) countEl.textContent = '—';
      if (listEl) { listEl.hidden = true; listEl.innerHTML = ''; }
    }
  };
  void loadMatchedAssets();
  // 换页/换文档后防抖还没落地：定时器自己会看 isConnected，这里再兜一次
  const dispose = () => {
    if (matchedTimer) clearTimeout(matchedTimer);
    matcher?.close();
  };
  return { scheduleMatched, dispose };
}

export { bindMatchedAssets };
