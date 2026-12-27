import { askFixReferenceImage, evaluateReferenceImage, prepareSlotUpload, slotsForKind } from './asset-reference-slots.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { escapeHtml, run } from '../util.js';

// 新建页预选的文件在资产创建后才上传。释放时一并撤销本地预览 URL。
export let pendingImages = [];

export function clearPendingImages() {
  pendingImages.forEach((p) => { if (p.url) URL.revokeObjectURL(p.url); });
  pendingImages = [];
}

export async function uploadPendingImages(created) {
  const known = new Set(created.ref_images || []);
  for (const item of pendingImages) {
    const updated = await api.uploadAssetImage(created.id, item.file);
    const added = (updated?.ref_images || []).find((p) => !known.has(p));
    if (added) {
      known.add(added);
      if (item.slotKey) {
        await api.setAssetImagePurpose(created.id, {
          path: added, variant_id: null, purpose: item.slotKey,
        });
      }
    }
  }
}

export function bindAssetReferences({ root, id, a, isNew, refresh, canRefresh, onPendingChange }) {
  root.querySelector('[data-prop-scale-card]')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    let out = null;
    const ok = await run('生成尺度卡', async () => { out = await api.generatePropScaleCard(a.id); }, { btn });
    if (ok && out) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '已生成道具尺度卡并入槽', kind: 'ok' } }));
      if (canRefresh()) refresh();
    }
  });

  const bindDimBadges = (scopeEl) => {
    const canEdit = isNew ? store.can('asset:write') : (store.can('asset:write') && (a.project_id !== null || store.isManager));
    const curKind = root.querySelector('#ad-kind')?.value || a.kind;
    const slotMap = new Map(slotsForKind(curKind).map((s) => [s.key, s]));
    scopeEl.querySelectorAll('.ad-img img').forEach((img) => {
      const fill = () => {
        if (img.naturalWidth <= 0 || img.naturalHeight <= 0) return;
        const fig = img.closest('.ad-img');
        const b = img.parentElement?.querySelector('[data-dim-badge]');
        const msgEl = fig?.querySelector('[data-check-msg]');
        const slot = img.dataset.slotKey ? slotMap.get(img.dataset.slotKey) || null : null;
        const check = evaluateReferenceImage(img.naturalWidth, img.naturalHeight, slot);
        if (b) {
          const icon = check.level === 'bad' ? '✕ ' : (check.level === 'warn' ? '⚠ ' : '✓ ');
          b.textContent = `${icon}${img.naturalWidth}×${img.naturalHeight}`;
          b.classList.remove('is-ok', 'is-warn', 'is-bad');
          b.classList.add(`is-${check.level}`);
          b.title = check.reasons.length ? check.reasons.join('；') : '符合参考图规格要求';
          b.hidden = false;
        }
        if (fig) {
          fig.classList.toggle('is-check-warn', check.level === 'warn');
          fig.classList.toggle('is-check-bad', check.level === 'bad');
        }
        if (msgEl) {
          if (check.reasons.length) {
            const text = (check.level === 'bad' ? '✕ ' : '⚠ ') + check.reasons.join(' · ');
            const canFix = !isNew && canEdit && check.ratioMismatch && slot && img.dataset.refPath;
            const canUpscale = !isNew && canEdit && check.lowRes && img.dataset.refPath;
            msgEl.innerHTML = `<span>${escapeHtml(text)}</span>${canUpscale
              ? ' <button type="button" class="btn xs ad-fix-btn" data-upscale-ref title="调用已启用的 ComfyUI 节点做 4x 动漫超分并替换原图"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>AI 超分提清</button>' : ''}${canFix
              ? ' <button type="button" class="btn xs ad-fix-btn" data-fix-ref><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>修正比例</button>' : ''}`;
            msgEl.classList.remove('is-warn', 'is-bad');
            msgEl.classList.add(`is-${check.level}`);
            msgEl.hidden = false;
            const upscaleBtn = msgEl.querySelector('[data-upscale-ref]');
            if (upscaleBtn) {
              upscaleBtn.addEventListener('click', async () => {
                const oldPath = img.dataset.refPath;
                if (!oldPath) return;
                let res = null;
                const ok = await run('AI 动漫超分提清', async () => {
                  res = await api.upscaleAssetImage(id, { path: oldPath });
                }, { btn: upscaleBtn });
                if (ok) {
                  const dimTip = res?.width && res?.height ? `（${res.width}×${res.height}）` : '';
                  window.dispatchEvent(new CustomEvent('app:toast', {
                    detail: { text: `已通过 ComfyUI 超分提清并替换原图${dimTip}`, kind: 'ok' },
                  }));
                  refresh();
                }
              });
            }
            const fixBtn = msgEl.querySelector('[data-fix-ref]');
            if (fixBtn) {
              fixBtn.addEventListener('click', async () => {
                const oldPath = img.dataset.refPath;
                if (!oldPath) return;
                let fixedFile = null;
                try {
                  fixedFile = await askFixReferenceImage(`/files/${oldPath}`, slot);
                } catch (err) {
                  window.dispatchEvent(new CustomEvent('app:toast', {
                    detail: { text: `无法读取参考图：${err?.message || err}`, kind: 'bad' },
                  }));
                  return;
                }
                if (!fixedFile) return;
                const wasCover = oldPath === (a.ref_images || [])[0];
                const prevSet = new Set(a.ref_images || []);
                const ok = await run('修正参考图比例', async () => {
                  const updated = await api.uploadAssetImage(id, fixedFile);
                  const newPath = (updated?.ref_images || []).find((p) => !prevSet.has(p))
                    || (updated?.ref_images || [])[(updated?.ref_images?.length || 1) - 1]
                    || '';
                  if (!newPath) throw new Error('上传修正图后未拿到新路径');
                  await api.setAssetImagePurpose(id, { path: newPath, variant_id: null, purpose: slot.key });
                  if (wasCover) {
                    await api.setAssetCover(id, newPath);
                  }
                  await api.deleteAssetImage(id, oldPath);
                }, { btn: fixBtn });
                if (ok) refresh();
              });
            }
          } else {
            msgEl.hidden = true;
          }
        }
      };
      if (img.complete) fill();
      else img.addEventListener('load', fill, { once: true });
    });
  };
  bindDimBadges(root);

  const uploadOneFile = async (file, slot = null, triggerEl = null, purpose = slot?.key) => {
    const owner = root.querySelector('[data-ad-snap]');
    const prepared = await prepareSlotUpload(file, slot);
    if (!prepared || !owner?.isConnected) return;
    if (isNew) {
      if (slot) {
        const existingIdx = pendingImages.findIndex((p) => p.slotKey === slot.key);
        if (existingIdx >= 0) {
          const [old] = pendingImages.splice(existingIdx, 1);
          if (old?.url) URL.revokeObjectURL(old.url);
        }
      }
      const entry = { file: prepared.file, url: URL.createObjectURL(prepared.file), slotKey: slot?.key || null };
      if (slot?.isCover) pendingImages.unshift(entry);
      else pendingImages.push(entry);
      onPendingChange?.();
      paintPending();
      return;
    }
    const prevSet = new Set(a.ref_images || []);
    let uploadedPath = '';
    const ok = await run('上传', async () => {
      const updated = await api.uploadAssetImage(id, prepared.file);
      uploadedPath = (updated?.ref_images || []).find((p) => !prevSet.has(p))
        || (updated?.ref_images || [])[(updated?.ref_images?.length || 1) - 1]
        || '';
      if (uploadedPath && purpose) {
        await api.setAssetImagePurpose(id, { path: uploadedPath, variant_id: null, purpose });
      }
      if (uploadedPath && slot?.isCover && (a.ref_images || []).length > 0) {
        await api.setAssetCover(id, uploadedPath);
      }
    }, { btn: triggerEl });
    if (ok) refresh();
  };

  const paintPending = () => {
    const slotsHost = root.querySelector('[data-ad-slots]');
    const host = root.querySelector('[data-ad-imgs]');
    if (!host || !slotsHost) return;
    const cntBadge = root.querySelector('[data-ad-tab="refs"] .ad-sec-cnt');
    if (cntBadge) cntBadge.textContent = String(pendingImages.length);
    const completeBtn = root.querySelector('[data-complete-from-cover]');
    if (completeBtn) completeBtn.hidden = pendingImages.length === 0;
    const curKind = root.querySelector('#ad-kind')?.value || a.kind;
    const slots = slotsForKind(curKind);
    const validSlotKeys = new Set(slots.map((s) => s.key));
    const byKey = new Map();
    const extra = [];
    pendingImages.forEach((item, idx) => {
      if (item.slotKey && validSlotKeys.has(item.slotKey) && !byKey.has(item.slotKey)) {
        byKey.set(item.slotKey, { item, idx });
      } else {
        if (item.slotKey && !validSlotKeys.has(item.slotKey)) item.slotKey = '';
        extra.push({ item, idx });
      }
    });

    const pendingCard = ({ item, idx }, slotMeta = null) => `
      <figure class="ad-img${idx === 0 ? ' cover' : ''}">
        ${slotMeta ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(slotMeta.label)}</b><span class="ad-slot-ratio">${escapeHtml(slotMeta.spec)}</span></div>` : ''}
        <div class="ad-img-wrap">
          <img src="${escapeHtml(item.url)}" alt="${escapeHtml(item.file.name)}"${slotMeta ? ` data-slot-key="${escapeHtml(slotMeta.key)}"` : ''}>
          <span class="ad-dim-badge" data-dim-badge hidden></span>
        </div>
        <div class="ad-check-msg" data-check-msg hidden></div>
        <figcaption>
          ${idx === 0 ? '<span class="chip blue">预选封面</span>' : `<span class="t-dim">图 ${idx + 1}</span>`}
          <button type="button" class="btn xs danger" data-rm-pending="${idx}">移除</button>
        </figcaption>
      </figure>`;

    slotsHost.innerHTML = slots.map((s) => {
      const hit = byKey.get(s.key);
      if (hit) return pendingCard(hit, s);
      return `<div class="ad-slot-empty">
        <div class="ad-slot-bar">
          <b class="ad-slot-title">${escapeHtml(s.label)}</b>
          <span class="ad-slot-ratio">${escapeHtml(s.spec)}</span>
        </div>
        <div class="ad-slot-drop">
          <p class="ad-slot-hint">${escapeHtml(s.hint)}</p>
          <label class="btn xs primary ad-slot-upload">预选到此槽
            <input type="file" data-slot-upload="${escapeHtml(s.key)}" accept="image/png,image/jpeg,image/webp" hidden>
          </label>
        </div>
      </div>`;
    }).join('');

    host.innerHTML = extra.length
      ? extra.map((entry) => pendingCard(entry, null)).join('')
      : '';

    const container = root.querySelector('[data-ad-slots]')?.parentElement;
    if (container) bindDimBadges(container);

    slotsHost.querySelectorAll('[data-slot-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        const slot = slots.find((s) => s.key === inp.dataset.slotUpload) || null;
        await uploadOneFile(f, slot, inp);
      });
    });

    container?.querySelectorAll('[data-rm-pending]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const i = Number(btn.dataset.rmPending);
        const [removed] = pendingImages.splice(i, 1);
        if (removed?.url) URL.revokeObjectURL(removed.url);
        onPendingChange?.();
        paintPending();
      });
    });
  };

  if (isNew) {
    paintPending();
    root.querySelector('#ad-kind')?.addEventListener('change', paintPending);
  } else {
    root.querySelectorAll('[data-slot-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        const slot = slotsForKind(a.kind).find((s) => s.key === inp.dataset.slotUpload) || null;
        await uploadOneFile(f, slot, inp);
      });
    });
  }

  // 注意选择器：这个 input 是 id="ad-upload"（藏在 label 里），
  // 老列表页用的是 data-upload，抄过来会绑到一个不存在的节点上、上传静默失效
  root.querySelector('#ad-upload')?.addEventListener('change', async (e) => {
    const files = [...(e.target.files || [])];
    e.target.value = '';
    if (!files.length) return;
    if (isNew) {
      for (const file of files) {
        await uploadOneFile(file, null, e.target);
      }
      return;
    }
    await uploadOneFile(files[0], null, e.target);
  });

  root.querySelector('[data-ad-gap-upload]')?.addEventListener('change', async (event) => {
    const input = event.target;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    const { purpose } = input.dataset;
    const variantId = Number(input.dataset.variant);
    const trigger = input.closest('label');
    if (!variantId) {
      await uploadOneFile(file, null, trigger, purpose);
      return;
    }
    const ok = await run('上传用途参考图', async () => {
      const updated = await api.uploadVariantImage(variantId, file);
      const path = updated.ref_images.at(-1);
      if (purpose) await api.setAssetImagePurpose(id, { path, variant_id: variantId, purpose });
    }, { btn: trigger });
    if (ok) refresh();
  });

  root.querySelectorAll('[data-cover]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const ok = await run('设为封面', () => api.setAssetCover(id, btn.dataset.cover));
      if (ok) refresh();
    });
  });

  root.querySelectorAll('[data-rm-img]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const ok = await run('删除这张图', () => api.deleteAssetImage(id, btn.dataset.rmImg));
      if (ok) refresh();
    });
  });
}
