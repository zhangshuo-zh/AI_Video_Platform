import { tabDraft, textDraft } from '../studio/drafts.js';
import { watchUnload } from '../edit-session.js';
import { fieldError, clearFieldError } from '../ui/form-feedback.js';
import { saveShotForm } from '../shot-edit.js';
import { store } from '../store.js';
import { escapeHtml, run, confirmDanger, bindModalDismiss, openModal } from '../util.js';
import { api } from '../api.js';
import { verifyShotSource } from './storyboard-source.js';
import { bindPrompt, shotLimits } from './storyboard-editor.js';
import { bindShotPicker, waitingForVariants } from './storyboard-picker.js';

export { shotModalHtml } from './storyboard-editor.js';

function requirementsChanged(edit) {
  return edit.requirementsChanged && [...edit.referenceRequirements].some(([key, row]) =>
    edit.selected.has(row.asset_id) && (!row.variant_id || edit.sel.has(row.variant_id)) &&
    row.value !== (edit.initialRequirements.get(key)?.value || ''));
}

function referencesChanged(edit) {
  const changed = (selected, ids = []) => ids.length !== selected.size || ids.some(id => !selected.has(id));
  return changed(edit.selected, edit.original?.asset_ids) || changed(edit.sel, edit.original?.variant_ids)
    || requirementsChanged(edit);
}

export function bindShotEditor(root, refresh, shotCache, signal) {
  const shotModal = root.querySelector('#shot-modal');
  if (!shotModal) return;
  const q = id => shotModal.querySelector('#sm-' + id);
  const userId = store.user?.id;
  const panel = shotModal.querySelector('.modal-body');
  const saveBtn = q('save');
  const errEl = q('error');
  let shotEdit = null;
  const current = () => !signal?.aborted && shotModal.isConnected ? shotEdit : null;
  const prompt = bindPrompt(shotModal);
  const picker = bindShotPicker(shotModal, shotCache, current, signal, prompt);
  signal?.addEventListener('abort', () => shotEdit?.controller.abort(), { once: true });

  function canSave(edit) {
    if (current() !== edit || edit.readOnly) return false;
    if (userId !== store.user?.id || store.currentId !== shotCache.project.id || store.currentEpisodeId !== shotCache.episodeId || !store.can('doc:write')) {
      errEl.textContent = '项目、集或编辑权限已变化。请复制修改后重新打开。';
      return false;
    }
    return true;
  }

  function finish(edit) {
    edit.controller.abort();
    shotEdit = null;
    shotModal.hidden = true;
  }
  async function closeShot() {
    const edit = current();
    if (!edit || edit.saving || saveBtn.getAttribute('aria-busy') === 'true') return;
    if (referencesChanged(edit)) {
      const discard = await confirmDanger({
        title: '放弃本镜的引用改动？', scope: shotModal, okText: '放弃引用改动',
        body: '资产勾选、形态和参考图用途未保存，不会随文字草稿恢复。要保留这些改动，请取消并保存镜头。',
      });
      if (!discard || current() !== edit || edit.saving) return;
    }
    edit.draft.close();
    finish(edit);
  }

  function openShot(shot, excerpt = '', source = null) {
    if (shotEdit || signal?.aborted || !shotModal.isConnected || !store.can('doc:write')
        || userId !== store.user?.id || store.currentId !== shotCache.project?.id) return;
    // 切集先写回上下文再替换清单。旧表可核对原集搭配，不能在即将卸载的表单中输入或提交。
    const readOnly = store.currentEpisodeId !== shotCache.episodeId;
    const edit = {
      id: shot?.id, original: shot, source, readOnly, controller: new AbortController(),
      canRead: store.can('asset:read') && !shotCache.assetError,
      selected: new Set(shot?.asset_ids), sel: new Set(shot?.variant_ids),
      variants: new Map(), errors: new Map(), pending: new Map(), request: 0,
      referenceRequirements: new Map(), variantLabels: shot?.variant_labels || {},
      presets: [], kind: 'all',
    };
    shotEdit = edit;
    for (const { asset_id, variant_id, purpose } of shot?.reference_requirements || []) {
      const key = `${asset_id}/${variant_id ?? ''}`;
      const prev = edit.referenceRequirements.get(key)?.value;
      edit.referenceRequirements.set(key, { asset_id, variant_id, value: prev ? `${prev}\n${purpose}` : purpose });
    }
    edit.initialRequirements = new Map(edit.referenceRequirements);
    watchUnload(() => current() === edit && referencesChanged(edit), edit.controller.signal);
    clearFieldError(shotModal);
    shotModal.querySelector('#shot-modal-title').textContent = shot ? `编辑第 ${shot.seq} 镜` : '新建镜头';
    const context = source ? `对照稿 #${source.id} · ${source.title}` :
      `第 ${shotCache.episode.seq} 集 · ${shotCache.episode.title}`;
    q('context').textContent = context;
    q('context').title = context;
    q('summary').value = shot?.summary ?? excerpt;
    q('prompt').value = shot?.prompt || '';
    q('duration').value = shot?.duration ?? 5;
    q('size').value = shot?.shot_size || '';
    q('move').value = shot?.camera_move || '';
    q('style').value = shot?.style || '';
    panel.inert = readOnly;
    saveBtn.disabled = readOnly;
    errEl.textContent = readOnly ? '正在切换分集，当前只读。新列表载入后请重新打开。' : '';
    prompt.update();
    picker.reset(edit);
    q('preset-name').value = '';
    q('preset-note').textContent = '套用会替换当前勾选的资产与形态，保存镜头后生效。';
    paintPresetList();
    edit.draft = textDraft({
      box: tabDraft('shot-form', store.currentId, shotCache.episodeId, shot?.id, shot?.revision,
        ...(source ? [source.id, source.version, source.start, source.end] : [])),
      host: panel, signal: edit.controller.signal, restored: prompt.update,
      fields: ['summary', 'prompt', 'duration', 'size', 'move', 'style'].map(q),
    });
    if (edit.canRead) void loadPresets(edit);
    openModal(shotModal, q(readOnly ? 'cancel' : 'summary'));
  }

  function paintPresetList() {
    const select = q('preset');
    select.innerHTML = '<option value="">选择搭配</option>' + shotEdit.presets.map((preset, i) =>
      `<option value="${i}">${escapeHtml(preset.name)}${preset.scene_refs ? ' · 仅套用资产和形态' : ''}${preset.missing ? ' · 有失效引用' : ''}</option>`).join('');
  }

  async function loadPresets(edit) {
    const request = (edit.presetRequest || 0) + 1;
    edit.presetRequest = request;
    try {
      const presets = await api.episodeAssetPresets(shotCache.episodeId);
      if (current() !== edit || edit.presetRequest !== request) return;
      if (userId !== store.user?.id || store.currentId !== shotCache.project.id || !store.can('asset:read')) return;
      edit.presets = presets;
      paintPresetList();
      if (edit.readOnly) {
        const names = presets.map(p => p.name);
        const context = q('context');
        context.textContent += ' · 原集搭配：' + (names.slice(0, 2).join('、') || '无') + (names.length > 2 ? '…' : '');
        context.title += ' · 原集搭配：' + (names.join('、') || '无');
      }
    } catch (error) {
      if (current() === edit && edit.presetRequest === request) q('preset-note').textContent = error.message;
    }
  }

  function selectedPreset() {
    const value = q('preset').value;
    return shotEdit && value !== '' ? shotEdit.presets[Number(value)] : null;
  }

  q('apply-preset')?.addEventListener('click', () => {
    const preset = selectedPreset();
    if (!preset) { q('preset-note').textContent = '请先选择一套已存搭配。'; return; }
    if (!preset.asset_ids.length) {
      q('preset-note').textContent = '这套搭配已无可用资产，请重新选择。';
      return;
    }
    shotEdit.selected = new Set(preset.asset_ids);
    shotEdit.sel = new Set(preset.variant_ids);
    picker.reselect();
    q('preset-note').textContent = preset.missing
      ? `已套用可用引用，跳过 ${preset.missing} 项失效引用。确认后保存镜头。`
      : '已套用，可以继续调整并保存镜头。';
  });

  q('save-preset')?.addEventListener('click', async (event) => {
    const edit = current();
    if (!edit?.canRead || !canSave(edit)) return;
    const input = q('preset-name');
    const name = input.value.trim();
    const note = q('preset-note');
    if (edit.variantsLoading) { note.textContent = waitingForVariants; return; }
    if (!name || !edit.selected.size) {
      note.textContent = '请填写名称并选择至少一条资产。';
      return;
    }
    if ([...name].length > shotLimits.preset) {
      return fieldError(input, `搭配名称最多 ${shotLimits.preset} 字，请精简后保存。`, note);
    }
    if (edit.selected.size > 40 || edit.sel.size > 40) {
      note.textContent = '每套搭配最多保存 40 项资产和 40 个形态。';
      return;
    }
    const ok = await run('保存搭配', () => api.saveEpisodeAssetPreset(shotCache.episodeId, {
      name, asset_ids: [...edit.selected], variant_ids: [...edit.sel],
    }), { btn: event.currentTarget });
    if (ok && current() === edit) {
      note.textContent = `已保存「${name}」。`;
      input.value = '';
      await loadPresets(edit);
    }
  });

  q('delete-preset')?.addEventListener('click', async (event) => {
    const edit = current();
    if (!edit?.canRead) return;
    const preset = selectedPreset();
    const button = event.currentTarget;
    if (!preset || !(await confirmDanger({ title: '删除资产搭配', scope: shotModal,
      body: `删除「${escapeHtml(preset.name)}」这套搭配？`, okText: '删除' })) || !canSave(edit)) return;
    const ok = await run('删除搭配', () => api.deleteEpisodeAssetPreset(shotCache.episodeId, preset.name), { btn: button });
    if (ok && current() === edit) await loadPresets(edit);
  });

  async function saveShot() {
    const edit = current();
    if (!edit || edit.saving) return;
    if (edit.variantsLoading) { errEl.textContent = waitingForVariants; return; }
    const summary = q('summary').value.trim();
    if (!summary) return fieldError(q('summary'), '请填写分镜内容。', errEl);
    const labels = { summary: '分镜内容', prompt: '提示词', size: '景别', move: '运镜', style: '镜头风格' };
    for (const [key, label] of Object.entries(labels)) {
      if ([...q(key).value.trim()].length > shotLimits[key]) {
        return fieldError(q(key), `${label}最多 ${shotLimits[key]} 字，请精简后保存。`, errEl);
      }
    }
    const duration = Number(q('duration').value);
    if (!(duration > 0 && duration <= 60)) {
      return fieldError(q('duration'), '时长须大于 0 且不超过 60 秒，例如 0.5。', errEl);
    }
    const requirements = [...edit.referenceRequirements.values()]
      .filter(({ asset_id, variant_id }) => edit.selected.has(asset_id)
        && (variant_id == null || edit.sel.has(variant_id)))
      .flatMap(({ asset_id, variant_id, value }) => value.split(/\r?\n/).map(purpose => purpose.trim())
        .filter(Boolean).map(purpose => ({ asset_id, variant_id, purpose })));
    const invalid = requirements.find(item => [...item.purpose].length > 30) || requirements[120];
    if (invalid) {
      const field = shotModal.querySelector(`[data-reference-asset="${invalid.asset_id}"][data-reference-variant="${invalid.variant_id ?? ''}"]`);
      return fieldError(field, '每镜最多填写 120 项用途，每项不超过 30 个字符。', errEl);
    }
    const body = {
      summary, duration, prompt: q('prompt').value.trim(),
      shot_size: q('size').value.trim(), camera_move: q('move').value.trim(), style: q('style').value.trim(),
      asset_ids: [...edit.selected], variant_ids: [...edit.sel],
      // 没改用途时让服务端按保留的引用裁剪，避免表单分组改变原有顺序。
      ...(!edit.id || requirementsChanged(edit) ? { reference_requirements: requirements } : {}),
    };
    errEl.textContent = '';
    edit.saving = true;
    panel.inert = true;
    let ok, savedId = edit.id;
    try {
      if (edit.source) {
        saveBtn.disabled = true;
        saveBtn.textContent = '核对中…';
        try {
          await verifyShotSource(edit.source, edit.controller.signal);
        } catch (error) {
          if (current() === edit) errEl.textContent = error.message?.includes('复制') ? error.message :
            `对照稿核验失败。${error.message || ''} 请重试，或复制修改后重新对照。`;
          return;
        } finally {
          saveBtn.disabled = false;
          saveBtn.textContent = '保存镜头';
        }
      }
      if (!canSave(edit)) return;
      ok = edit.id
        ? await saveShotForm(edit.original, body, saveBtn, errEl, () => current() === edit)
        : await run('新建镜头', async () => {
          savedId = (await api.createShot(shotCache.episodeId, body)).id;
        }, { btn: saveBtn });
    } finally {
      panel.inert = false;
      edit.saving = false;
    }
    if (!ok || current() !== edit) return;
    edit.draft.clear();
    finish(edit);
    await refresh(savedId);
  }
  root.querySelector('#shot-new')?.addEventListener('click', () => openShot(null));
  root.querySelector('#shot-new-empty')?.addEventListener('click', () => openShot(null));
  root.querySelectorAll('[data-edit-shot]').forEach(btn => {
    btn.addEventListener('click', () => {
      const shot = shotCache.shots.find(s => s.id === Number(btn.dataset.editShot));
      if (shot) openShot(shot);
    });
  });
  q('cancel').addEventListener('click', closeShot);
  q('save').addEventListener('click', saveShot);
  shotModal.addEventListener('click', e => { if (e.target === shotModal) closeShot(); });
  bindModalDismiss(shotModal, closeShot);
  return (excerpt, source) => openShot(null, excerpt, source);
}
