/** 抽取里的两组勾选共用计数和全选逻辑。资产默认不选，镜头默认全选。 */
import { ASSET_KIND_LABELS } from '../enums.js';
import { matchPreview } from './writing-match-plan.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { episodeTargetHtml, bindEpisodeTarget, resolveEpisode } from './writing-episode-target.js';

export function shotImportHtml(ex, shots) {
  if (!shots.length) return '';
  const assets = ex.items.filter(item => item.kind !== 'shot' && item.status === 'pending');
  const fixed = ex.doc.episode_id;
  const ep = ex.target.episodes.find(row => row.id === fixed);
  const destination = fixed
    ? `<p class="modal-meta">目标分集 · <b>${ep ? `第 ${ep.seq} 集 · ${escapeHtml(ep.title)}` : `分集 #${fixed}`}</b>（沿用文档分集）</p>`
    : `<div id="ex-target">${episodeTargetHtml('ex', ex.target)}</div>`;
  const choices = assets.length && store.can('asset:write') ? `
    <details id="ex-batch-assets" ${ex.includeAssets?.size ? 'open' : ''}>
      <summary>同时入库资产 <span id="ex-asset-count" role="status"></span></summary>
      <div class="row u-wrap u-gap-6">
        <button type="button" class="btn xs" id="ex-asset-all">全选资产</button>
        <button type="button" class="btn xs" id="ex-asset-none">全不选</button>
        <span class="hint">按名称和别名关联所选镜头，同名资产请先到对应分类合并。</span>
      </div>
      <div class="ex-asset-options">${assets.map(item => `<label>
        <input type="checkbox" value="${item.id}" class="ex-asset-chk" ${ex.includeAssets?.has(item.id) ? 'checked' : ''}>
        <small>${ASSET_KIND_LABELS[item.kind]}</small>
        <span>${escapeHtml(item.payload.name || '未命名')}</span></label>`).join('')}
      </div>
    </details>` : '';
  const dialogue = shots.some(item => item.payload.dialogue?.length) && store.can('audio:write') ? `
    <label class="row u-wrap u-gap-6 u-mt-8"><input id="ex-dialogue" type="checkbox" ${ex.includeDialogue ? 'checked' : ''}>
      一并登记台词 <span id="ex-dialogue-count" role="status"></span>
      <small class="hint">仅在音频中心建草稿，配音前请核对说话人。</small></label>` : '';
  return `${destination}${choices}${dialogue}
    <div class="ex-matches" data-matches aria-live="polite"></div>
    <div class="row u-between u-wrap u-gap-8 u-mt-8" id="ex-shot-bar">
      <div class="row u-gap-8">
        <button type="button" class="btn xs" id="ex-shot-all">全选待入库 (${shots.length})</button>
        <button type="button" class="btn xs" id="ex-shot-none">全不选</button>
      </div>
      <span class="t-desc" role="status" id="ex-shot-count"></span>
    </div>`;
}

function bindChoices(body, group, sync) {
  const boxes = [...body.querySelectorAll(`.ex-${group}-chk`)];
  if (!boxes.length) return;
  const update = () => {
    const selected = boxes.filter(box => box.checked);
    body.querySelector(`#ex-${group}-count`).textContent = `已选 ${selected.length} / ${boxes.length}${group === 'shot' ? ' 镜' : ''}`;
    sync(boxes);
  };
  for (const box of boxes) box.addEventListener('change', update);
  for (const action of ['all', 'none']) {
    body.querySelector(`#ex-${group}-${action}`).onclick = () => {
      for (const box of boxes) box.checked = action === 'all';
      update();
    };
  }
  update();
}

export function bindShotImport(root, state, active, repaint) {
  const btn = root.querySelector('#ex-import-shots');
  if (!btn) return;
  const body = root.querySelector('#ex-body');
  const target = body.querySelector('#ex-target');
  if (target) bindEpisodeTarget(target, state.target);
  const dialogue = body.querySelector('#ex-dialogue');
  if (dialogue) dialogue.onchange = () => { state.includeDialogue = dialogue.checked; };
  let itemIds = [];
  const preview = store.can('asset:read')
    ? matchPreview(body.querySelector('[data-matches]'), state.run.id, active, () => syncButton(false)) : null;
  const syncButton = (scan = true) => {
    if (scan) preview?.scan({ item_ids: itemIds, asset_item_ids: [...(state.includeAssets || [])] });
    btn.disabled = !itemIds.length || Boolean(preview && !preview.ready());
    if (dialogue) {
      const selected = new Set(itemIds);
      const lines = state.items.reduce((n, item) => n + (selected.has(item.id) ? item.payload.dialogue?.length || 0 : 0), 0);
      dialogue.disabled = !lines;
      body.querySelector('#ex-dialogue-count').textContent = `（所选 ${lines} 条）`;
    }
    const n = state.includeAssets?.size || 0;
    btn.textContent = `导入 ${itemIds.length} 镜${n ? `和 ${n} 项资产` : ''}`;
  };
  bindChoices(body, 'shot', boxes => {
    state.omitted = new Set(boxes.filter(c => !c.checked).map(c => Number(c.value)));
    itemIds = boxes.filter(c => c.checked).map(c => Number(c.value));
    syncButton();
  });
  state.includeAssets = new Set();
  bindChoices(body, 'asset', boxes => {
    state.includeAssets = new Set(boxes.filter(c => c.checked).map(c => Number(c.value)));
    syncButton();
  });

  btn.onclick = async () => {
    if (state.importing || !itemIds.length || !active() || (preview && !preview.ready())) return;
    const payload = { item_ids: itemIds, ...preview?.fields() };
    if (dialogue?.checked && !dialogue.disabled) payload.include_dialogue = true;
    if (state.includeAssets.size) payload.asset_item_ids = [...state.includeAssets];
    state.importing = true;
    btn.disabled = body.inert = true;
    const current = () => active() && btn.isConnected;
    try {
      const episode = state.doc.episode_id ?? await resolveEpisode(state.target, state.doc.title, current, () => {});
      if (!current() || !episode) return;
      const result = await api.extractImportShots(state.run.id, { ...payload, episode_id: episode });
      if (!current()) return;
      state.importedEpisode = result.episode_id;
      const created = result.created_shot_ids?.length || 0;
      const skipped = result.skipped_item_ids?.length || 0;
      const count = result.created_asset_ids?.length || 0;
      const lines = result.dialogue_clip_ids?.length || 0;
      state.importNote = `已导入 ${created} 镜${skipped ? `，跳过 ${skipped} 镜` : ''}${count ? `，新建 ${count} 项资产` : ''}${lines ? `，登记 ${lines} 条台词` : ''}。`;
      state.includeAssets.clear();
      // 写入已成功，后续读取失败也不能再把同一批显示成可导入。
      const submitted = new Set([...payload.item_ids, ...(payload.asset_item_ids || [])]);
      state.items = state.items.filter(item => !submitted.has(item.id));
      if (!store.episodes.some(ep => ep.id === state.importedEpisode)) await store.loadEpisodes(state.pid);
      if (!current()) return;
      if (await store.commitEpisode(state.importedEpisode)) window.dispatchEvent(new CustomEvent('app:context'));
      if (!current()) return;
      try {
        const [run, items, assets] = await Promise.all([
          api.extractRun(state.run.id), api.extractItems(state.run.id),
          count ? api.assets(state.pid) : state.assets,
        ]);
        if (!current()) return;
        Object.assign(state, { run, items, assets, error: '' });
      } catch {
        state.error = '候选状态刷新失败，请重新打开抽取查看。';
      }
    } catch (err) {
      state.error = err.message || '导入镜头失败';
    } finally {
      state.importing = false;
      body.inert = false;
      if (current()) repaint();
    }
  };
}
