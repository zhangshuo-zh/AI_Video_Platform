/** 抽取里的两组勾选共用计数和全选逻辑。资产默认不选，镜头默认全选。 */
import { ASSET_KIND_LABELS } from '../enums.js';
import { matchPreview } from './writing-match-plan.js';
import { sameSource } from './script-shots.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { episodeTargetHtml, bindEpisodeTarget, resolveEpisode } from './writing-episode-target.js';

export function shotImportHtml(ex, shots) {
  if (!shots.length) return '';
  const pending = ex.items.filter(item => item.kind !== 'shot' && item.status === 'pending');
  const assets = pending.filter(item => item.evidence?.quote?.trim() && !ex.hasDraft(item.id));
  const excluded = assets.length < pending.length && store.can('asset:write')
    ? '<p class="hint">有校对草稿或缺少原文证据的资产已排除，请点「校对这批资产」核对。</p>' : '';
  const fixed = ex.doc.episode_id;
  const ep = ex.target.episodes.find(row => row.id === fixed);
  const destination = fixed
    ? `<p class="modal-meta">${ex.script ? '沿用剧本分集' : '沿用文档分集'} <b>${ep ? `第 ${ep.seq} 集 · ${escapeHtml(ep.title)}` : `分集 #${fixed}`}</b></p>`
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
  const select = `<div class="row u-between u-wrap u-gap-8 u-mt-8" id="ex-shot-bar">
      <div class="row u-gap-8">
        <button type="button" class="btn xs" id="ex-shot-all">全选 (${shots.length})</button>
        <button type="button" class="btn xs" id="ex-shot-none">全不选</button>
      </div>
      <span class="t-desc" role="status" id="ex-shot-count"></span>
    </div>`;
  return `${destination}${ex.script ? select : ''}${excluded}${choices}${dialogue}
    <div class="ex-matches" data-matches aria-live="polite"></div>
    ${ex.script ? '' : select}`;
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
    btn.disabled = state.importing || !itemIds.length || Boolean(preview && !preview.ready());
    const selected = new Set(itemIds);
    if (state.script) {
      const duration = state.items.reduce((sum, item) =>
        sum + (selected.has(item.id) ? Number(item.payload.duration_hint) || 5 : 0), 0);
      body.querySelector('#ex-shot-count').textContent =
        `已选 ${selected.size} / ${body.querySelectorAll('.ex-shot-chk').length} 镜 · 约 ${+duration.toFixed(2)} 秒`;
    }
    if (dialogue) {
      const lines = state.items.reduce((n, item) => n + (selected.has(item.id) ? item.payload.dialogue?.length || 0 : 0), 0);
      dialogue.disabled = !lines;
      body.querySelector('#ex-dialogue-count').textContent = `（所选 ${lines} 条）`;
    }
    const n = state.includeAssets?.size || 0;
    btn.textContent = itemIds.length ? `导入 ${itemIds.length} 镜${n ? `和 ${n} 项资产` : ''}` : '请先选择镜头';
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
    if (state.importing || !itemIds.length || !btn.isConnected || !active() || (preview && !preview.ready())) return;
    if ([...state.includeAssets].some(state.hasDraft)) {
      state.error = '所选资产有校对草稿，请先校对后再导入。';
      repaint();
      return;
    }
    const payload = { item_ids: itemIds, ...preview?.fields() };
    if (dialogue?.checked && !dialogue.disabled) payload.include_dialogue = true;
    if (state.includeAssets.size) payload.asset_item_ids = [...state.includeAssets];
    state.importing = true;
    btn.disabled = body.inert = true;
    btn.textContent = '正在核对候选…';
    btn.setAttribute('aria-busy', 'true');
    const actions = root.querySelector('#ex-actions');
    const current = () => active() && btn.isConnected;
    try {
      // 服务端允许把已接受的镜头导入别集。此入口只处理待办，先复查版本与所选候选，
      // 避免别处刚处理过的镜头被再写入另一集，也避免文稿失效后先建出空集。
      const [fresh, latest, doc] = await Promise.all([
        api.extractRun(state.run.id), api.extractItems(state.run.id), api.document(state.docId),
      ]);
      if (!current()) return;
      if (fresh.id !== state.run.id || fresh.status !== 'done' || !sameSource(state, fresh)) {
        state.run = { ...state.run, stale: true };
        return;
      }
      if (doc.episode_id !== state.doc.episode_id) {
        state.error = '文档所属分集已变化，请刷新文档后重新核对。';
        state.blocked = true;
        return;
      }
      const submitted = new Set([...payload.item_ids, ...(payload.asset_item_ids || [])]);
      const previous = new Map(state.items.map(i => [i.id, i]));
      const pending = latest.filter(i => submitted.has(i.id) && i.status === 'pending');
      if (pending.length !== submitted.size || pending.some(i =>
          JSON.stringify(i) !== JSON.stringify(previous.get(i.id)))) {
        state.items = latest;
        state.run = fresh;
        state.error = '所选候选已变化，已更新列表，请重新核对后导入。';
        return;
      }
      state.writing = actions.inert = true;
      btn.textContent = '正在导入…';
      const episode = state.doc.episode_id ?? await resolveEpisode(state.target, state.doc.title, current, () => {});
      if (!current() || !episode) return;
      const result = await api.extractImportShots(state.run.id, { ...payload, episode_id: episode });
      if (!current()) return;
      // 镜头按导入顺序返回，去掉服务端实际跳过项才能一一对应；资产按请求顺序返回。
      state.receipt = {
        ...result,
        shot: payload.item_ids.filter(id => !result.skipped_item_ids?.includes(id))
          .map(id => previous.get(id).payload.summary),
        asset: (payload.asset_item_ids || []).map(id => previous.get(id).payload.name),
      };
      state.error = '';
      state.importedEpisode = result.episode_id;
      const created = result.created_shot_ids?.length || 0;
      const skipped = result.skipped_item_ids?.length || 0;
      const count = result.created_asset_ids?.length || 0;
      const lines = result.dialogue_clip_ids?.length || 0;
      const targetEp = state.target.episodes.find(ep => ep.id === result.episode_id);
      const where = targetEp ? `第 ${targetEp.seq} 集 · ${targetEp.title}  ` : '';
      state.importNote = `${where}已导入 ${created} 镜${skipped ? `，跳过 ${skipped} 镜` : ''}${count ? `，新建 ${count} 项资产` : ''}${lines ? `，登记 ${lines} 条台词` : ''}。`;
      for (const id of result.skipped_item_ids || []) state.omitted.add(id);
      state.includeAssets.clear();
      // 写入已成功，后续读取失败也不能再把同一批显示成可导入。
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
        Object.assign(state, { run, items, assets });
      } catch {
        state.error = '写入已完成，候选状态刷新失败，请重新打开抽取查看。';
        state.blocked = true;
      }
    } catch (err) {
      state.error = err.message || '导入镜头失败';
      if (state.writing && (err.outcomeUnknown || err.verifyResult)) {
        state.blocked = true;
        state.error = '写入结果未确认。请先核对分集与分镜表，重新打开提取后再继续。';
      }
    } finally {
      btn.removeAttribute('aria-busy');
      state.importing = state.writing = false;
      if (current()) {
        actions.inert = body.inert = false;
        repaint();
        state.modal.querySelector('.modal-body').scrollTop = 0;
      }
    }
  };
}
