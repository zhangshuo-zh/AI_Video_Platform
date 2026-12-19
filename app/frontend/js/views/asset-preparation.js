import { gotoEntry } from '../goto.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { canChangeAsset, groupRequirements } from './asset-readiness.js';
import { setAssetDetailSection, setAssetGapTarget } from './asset-entry.js';
import { referenceDialog } from './asset-reference-actions.js';

function collectNeeds(shots, assets, variants, missingPurposes) {
  const needs = new Map();
  function add(assetId, variant, issue, seq, issueKey = issue, purpose = '') {
    const key = `${assetId}/${variant?.id ?? ''}/${issueKey}`;
    if (!needs.has(key)) needs.set(key, { assetId, variant, issue, purpose, seqs: new Set() });
    needs.get(key).seqs.add(seq);
  }

  const seqs = new Set(shots.map((shot) => shot.seq));
  const covered = new Set();
  const groups = groupRequirements({variants: [...variants.values()], missing_purposes: missingPurposes});
  for (const rows of groups.values()) for (const item of rows.values()) {
    const variant = variants.get(item.variant_id);
    if (item.variant_id && variant?.asset_id !== item.asset_id) continue;
    for (const seq of item.seqs) {
      if (!seqs.has(seq)) continue;
      covered.add(`${seq}/${item.asset_id}/${variant?.id ?? ''}`);
      add(item.asset_id, variant, `缺「${item.purpose}」参考图`, seq, `purpose/${item.purpose_key}`, item.purpose);
    }
  }
  for (const shot of shots) {
    const selectedVariants = shot.variant_ids.map((id) => variants.get(id)).filter(Boolean);
    for (const id of shot.variant_ids) {
      if (!variants.has(id)) add(null, null, `无法核对形态 #${id}`, shot.seq);
    }
    for (const id of shot.asset_ids) {
      const asset = assets.get(id);
      if (!asset) {
        add(id, null, '无法读取这条引用', shot.seq);
        continue;
      }
      const selected = selectedVariants.filter((variant) => variant.asset_id === id);
      if (selected.length) {
        for (const variant of selected) {
          if (!variant.image_count && !covered.has(`${shot.seq}/${id}/${variant.id}`)) {
            add(id, variant, '缺形态参考图', shot.seq);
          }
        }
      } else if (!asset.image_count && !covered.has(`${shot.seq}/${id}/`)) {
        add(id, null, '缺基础参考图', shot.seq);
      }
    }
  }
  return [...needs.values()];
}

export async function openAssetPreparation({ signal } = {}) {
  if (signal?.aborted) return;
  const projectId = store.currentId;
  const episodeId = store.currentEpisodeId;
  const dialog = referenceDialog('本场待备素材', '<div data-preparation><p role="status">正在读取当前集分镜…</p></div>');
  const host = dialog.querySelector('[data-preparation]');
  const request = new AbortController();
  const leave = () => dialog.close();
  signal?.addEventListener('abort', leave, { once: true });
  dialog.addEventListener('close', () => {
    request.abort();
    signal?.removeEventListener('abort', leave);
  }, { once: true });
  try {
    const { shots, assets: assetRows, variants: variantRows, missing_purposes: missingPurposes = [] } = await api.assetPreparation(episodeId, { signal: request.signal });
    if (!dialog.open || projectId !== store.currentId || episodeId !== store.currentEpisodeId) return;

    const assets = new Map(assetRows.map((asset) => [asset.id, asset]));
    const sceneIds = [...new Set(shots.flatMap((shot) =>
      shot.asset_ids.filter((id) => assets.get(id)?.kind === 'scene')))];
    const variants = new Map(variantRows.map((variant) => [variant.id, variant]));
    host.innerHTML = `<label>场景 <select class="ctl" data-preparation-scene>
      <option value="">当前集全部镜头</option>
      ${sceneIds.map((id) => `<option value="${id}">${escapeHtml(assets.get(id).name)}</option>`).join('')}
      <option value="unassigned">未引用场景的镜头</option>
    </select></label><div data-preparation-list></div>`;
    const select = host.querySelector('select');
    const results = host.querySelector('[data-preparation-list]');
    function paint() {
      const chosen = select.value;
      const scoped = shots.filter((shot) => !chosen || (chosen === 'unassigned'
        ? !shot.asset_ids.some((id) => sceneIds.includes(id)) : shot.asset_ids.includes(Number(chosen))));
      const needs = collectNeeds(scoped, assets, variants, missingPurposes);
      results.innerHTML = `<p class="hint">${scoped.length} 个镜头 · ${needs.length} 项待核对</p>`
        + (needs.length ? `<ul class="asset-preparation-list">${needs.map((item) => {
          const asset = assets.get(item.assetId);
          const title = [asset?.name, item.variant?.name].filter(Boolean).join(' · ');
          const canPrepare = asset && canChangeAsset(asset);
          return `<li><strong>${escapeHtml(title || (item.assetId ? '#' + item.assetId : '形态引用'))}</strong>
            <span>${escapeHtml(item.issue)}</span>
            <span>${scoped.filter((shot) => item.seqs.has(shot.seq)).map((shot) =>
              `<button type="button" class="btn xs ghost" data-prepare-shot="${shot.id}">第 ${shot.seq} 镜</button>`).join(' ')}</span>
            ${asset ? `<button type="button" class="btn xs" data-prepare-asset="${asset.id}"
              data-prepare-purpose="${escapeHtml(item.purpose)}" data-prepare-variant="${item.variant?.id ?? ''}" data-prepare-edit="${Boolean(canPrepare)}">${canPrepare ? '去补素材' : '查看资产'}</button>` : ''}</li>`;
        }).join('')}</ul>` : `<p>${!scoped.length ? '没有匹配的分镜。'
          : scoped.some((shot) => shot.asset_ids.length) ? '已引用的资产和形态没有待补的参考图。'
            : '这些分镜还没有引用资产。'}</p>`);
    }
    select.addEventListener('change', paint);
    results.addEventListener('click', (event) => {
      if (projectId !== store.currentId || episodeId !== store.currentEpisodeId) return;
      const shot = event.target.closest('[data-prepare-shot]');
      if (shot) {
        dialog.close();
        gotoEntry({ module: 'shot', shot_id: Number(shot.dataset.prepareShot),
          episode_id: episodeId, focus: 'assets' });
        return;
      }
      const button = event.target.closest('[data-prepare-asset]');
      if (!button) return;
      const id = Number(button.dataset.prepareAsset);
      const entry = { module: 'assets', project_id: projectId };
      if (button.dataset.preparePurpose) {
        entry.sub = 0;
        entry.asset_id = id;
        entry.onEnter = () => setAssetGapTarget(id, button.dataset.preparePurpose,
          Number(button.dataset.prepareVariant) || null);
      } else if (button.dataset.prepareEdit === 'true' && button.dataset.prepareVariant) {
        entry.studioTarget = { assetId: id, variantId: Number(button.dataset.prepareVariant) };
      } else {
        entry.sub = 0;
        entry.asset_id = id;
        entry.onEnter = () => setAssetDetailSection('refs');
      }
      if (gotoEntry(entry)) dialog.close();
    });
    paint();
  } catch (error) {
    if (dialog.open) host.textContent = `读取待备素材失败：${error.message}`;
  }
}
