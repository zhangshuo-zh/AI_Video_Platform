import { escapeHtml } from '../util.js';
import { KIND_LABEL } from './writing-shared.js';

function paintAssetPicker(root, prefix, state, onChange) {
  const wrap = root.querySelector(`#${prefix}-ctx-assets`);
  const headRight = root.querySelector(`#${prefix}-asset-head-right`);
  if (!wrap || !state) return;
  if (!state.assetsLoaded) {
    if (headRight) headRight.innerHTML = '';
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">正在加载项目资产…</p>';
    return;
  }
  const assets = Array.isArray(state.availableAssets) ? state.availableAssets : [];
  if (!assets.length) {
    if (headRight) headRight.innerHTML = '';
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">暂无已入库资产（可先用右上角「抽取」识别入库）</p>';
    return;
  }
  const pickedSet = new Set(state.assetIds || []);
  if (headRight) {
    headRight.innerHTML = `
      <span class="ai-ctx-count">已选 ${pickedSet.size} / ${assets.length} 项</span>
      <button type="button" class="ai-ctx-link-btn" data-${prefix}-assets-all>全选</button>
      <button type="button" class="ai-ctx-link-btn" data-${prefix}-assets-clear>清空</button>`;
  }
  wrap.innerHTML = `<div class="ai-ref-list ai-asset-list">${assets.map((a) => {
    const on = pickedSet.has(a.id);
    const kindLabel = a.kind_label || a.kind || '资产';
    return `
      <label class="ai-ref-item${on ? ' on' : ''}">
        <input type="checkbox" data-${prefix}-asset="${a.id}" ${on ? 'checked' : ''}>
        <span>[${escapeHtml(kindLabel)}] ${escapeHtml(a.name || '')}</span>
      </label>`;
  }).join('')}</div>`;

  const applySelection = (ids) => {
    if (!state) return;
    const target = state;
    target.assetsTouched = true;
    target.assetIds = [...ids];
    onChange();
  };
  headRight?.querySelector(`[data-${prefix}-assets-all]`)?.addEventListener('click', () => {
    applySelection(assets.map((a) => a.id));
  });
  headRight?.querySelector(`[data-${prefix}-assets-clear]`)?.addEventListener('click', () => {
    applySelection([]);
  });
  wrap.querySelectorAll(`[data-${prefix}-asset]`).forEach((checkbox) => {
    checkbox.addEventListener('change', (e) => {
      if (!state) return;
      const aid = Number(checkbox.getAttribute(`data-${prefix}-asset`));
      const next = new Set(state.assetIds || []);
      if (e.target.checked) next.add(aid);
      else next.delete(aid);
      applySelection(next);
    });
  });
}

function paintReferencePicker(root, prefix, state, onChange) {
  const wrap = root.querySelector(`#${prefix}-ref-docs`);
  if (!wrap || !state) return;
  if (!state.refDocsLoaded) {
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">正在加载同项目参考文档…</p>';
    return;
  }
  const docs = Array.isArray(state.refDocs) ? state.refDocs : [];
  if (!docs.length) {
    wrap.innerHTML = `<p class="modal-meta u-mt-6 u-m-0">暂无${prefix === 'ai' ? '其他' : ''}同项目文档可参考（可先新建「全项目共用」总纲或上一集稿件）。</p>`;
    return;
  }
  const pickedSet = new Set(state.refDocIds || []);
  const atLimit = pickedSet.size >= 2;
  const items = docs.map((d) => {
    const on = pickedSet.has(d.id);
    const disabled = !on && atLimit;
    const scopeTag = d.episode_seq ? `第${d.episode_seq}集` : '共用';
    const kindTag = KIND_LABEL[d.kind] || d.kind;
    return `
      <label class="ai-ref-item${on ? ' on' : ''}${disabled ? ' disabled' : ''}">
        <input type="checkbox" data-${prefix}-ref-doc="${d.id}" ${on ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
        <span>[${escapeHtml(scopeTag)}·${escapeHtml(kindTag)}] ${escapeHtml(d.title)}</span>
      </label>`;
  }).join('');
  wrap.innerHTML = `
    <div class="ai-ref-list">${items}</div>
    <p class="modal-meta u-mt-6 u-m-0">最多选 2 篇参考文档（前集取末尾 6000 字，共用文档取开头，总上限 15000 字）。</p>`;
  wrap.querySelectorAll(`[data-${prefix}-ref-doc]`).forEach((chk) => {
    chk.addEventListener('change', (e) => {
      if (!state) return;
      const target = state;
      target.refDocsTouched = true;
      const rid = Number(chk.getAttribute(`data-${prefix}-ref-doc`));
      const next = new Set(target.refDocIds || []);
      if (e.target.checked) {
        if (next.size >= 2) { e.target.checked = false; return; }
        next.add(rid);
      } else {
        next.delete(rid);
      }
      target.refDocIds = [...next];
      target.options = null;
      onChange();
    });
  });
}

export { paintAssetPicker, paintReferencePicker };
