import { preparation } from '../workspace/preparation.js';
import { referenceLibrary } from '../ui/reference-library.js';
import { saveShotForm } from '../shot-edit.js';
import { store } from '../store.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { escapeHtml, run, confirmDanger, mergeShotSpecsToPrompt, bindModalDismiss } from '../util.js';
import { api } from '../api.js';

function shotModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal ui-panel" id="shot-modal" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral" id="shot-modal-title">编辑镜头</div>
        <div class="modal-body">
          <div class="form-grid">
            <label for="sm-summary">内容</label>
            <textarea id="sm-summary" class="ctl" rows="3" maxlength="500"
                      placeholder="这一镜发生什么"></textarea>

            <label for="sm-prompt">提示词</label>
            <div>
              <textarea id="sm-prompt" class="ctl" rows="4" maxlength="2000"
                        placeholder="可留空；生成时用内容那一栏"></textarea>
              <div class="row u-gap-6 u-mt-6">
                <button type="button" class="btn xs" id="sm-merge-spec"
                        title="把下方填写的景别、运镜与镜头风格拼入提示词，拼后可继续修改">把景别/运镜/风格并进提示词</button>
              </div>
            </div>

            <label for="sm-duration">时长（秒）</label>
            <input id="sm-duration" class="ctl u-w-120" type="number" min="1" max="60"
                   step="1" value="5">

            <label for="sm-size">景别</label>
            <input id="sm-size" class="ctl u-w-120" list="wr-shot-sizes" maxlength="40"
                   placeholder="如：中景 / 特写">
            <datalist id="wr-shot-sizes">
              <option value="远景"><option value="全景"><option value="中景">
              <option value="近景"><option value="特写"><option value="大特写">
            </datalist>

            <label for="sm-move">运镜</label>
            <input id="sm-move" class="ctl u-w-120" list="wr-camera-moves" maxlength="40"
                   placeholder="如：推镜 / 环绕">
            <datalist id="wr-camera-moves">
              <option value="固定"><option value="推镜"><option value="拉镜"><option value="摇镜">
              <option value="移镜"><option value="环绕"><option value="跟随"><option value="升降">
            </datalist>

            <label for="sm-style">镜头风格</label>
            <input id="sm-style" class="ctl" maxlength="60" placeholder="如：冷色调雨夜 / 赛璐璐平涂">

            <label class="top">引用资产</label>
            <div class="shot-pick">
              <details class="shot-asset-presets">
                <summary>本集资产搭配</summary>
                <label>已存搭配 <select id="sm-preset" class="ctl"></select></label>
                <button type="button" class="btn xs" id="sm-apply-preset">套用到当前镜头</button>
                <button type="button" class="btn xs" id="sm-delete-preset">删除搭配</button>
                <label>搭配名称 <input id="sm-preset-name" class="ctl" maxlength="60" placeholder="如雨夜车站"></label>
                <button type="button" class="btn xs" id="sm-save-preset">保存当前搭配</button>
                <p class="hint" id="sm-preset-note" role="status">套用会替换弹窗中勾选的资产与形态，保存镜头后生效。</p>
              </details>
              ${preparation() && store.can('asset:read') ? `<details class="wr-shot-library">
                <summary>参考图库 <span class="hint">只读 · 不改变本镜引用</span></summary>
                <div data-shot-library hidden></div>
              </details>` : ''}
              <input id="sm-asset-q" class="ctl" placeholder="搜名字、标签或别名">
              <div id="sm-assets" class="asset-pick"></div>
              <div id="sm-variants" class="variant-pick"></div>
              <details id="sm-reference-needs" hidden>
                <summary>参考图用途要求</summary>
                <p class="hint">填写此镜需要的用途，例如「侧脸」或「反打」。每行填写一个用途，留空只检查有无参考图。</p>
                <div id="sm-reference-fields" class="shot-reference-fields"></div>
              </details>
              <p class="hint u-text-left"
                 title="角色／场景／道具的内容到资产中心改。选中的是哪一套形态会记在这一镜上；旧素材会不会因此过期，看分镜表那格「源已变」。">
                只选引用。换衣服不用另建人物，形态记在这一镜上。</p>
            </div>
          </div>
          <p class="modal-err" id="sm-error"></p>
        </div>
        <div class="modal-actions">
          <button class="btn" id="sm-cancel">取消</button>
          <button class="btn primary" id="sm-save">保存镜头</button>
        </div>
      </div>
    </div>`;
}

function bindShotEditor(root, refresh, shotCache, signal) {
    /* ---------- 镜头：新建与编辑共用一张弹窗 ---------- */
    const shotModal = root.querySelector('#shot-modal');
    const shelf = shotModal?.querySelector('[data-shot-library]');
    const library = referenceLibrary(shelf, { signal, context:'本镜已选' });
    function inspectSelection() {
      if (!shotEdit || !shelf || !shelf.parentElement.open) return;
      library.update(shotCache.assetError ? null : shotCache.assets, shotEdit.selected, shotEdit.sel, true);
    }
    shelf?.parentElement.addEventListener('toggle', () => {
      shelf.hidden = !shelf.parentElement.open;
      inspectSelection();
    });
    let shotEdit = null;      // { id: number|null, selected: Set, query: string }

    function removeShotAsset(id) {
      shotEdit.selected.delete(id);
      for (const [variantId, owner] of shotEdit.variantOwners) {
        if (owner === id) shotEdit.sel.delete(variantId);
      }
    }

    const paintPicker = () => {
      const box = root.querySelector('#sm-assets');
      if (!box || !shotEdit) return;
      const q = shotEdit.query.trim().toLowerCase();
      const match = (a) => !q || [a.name, a.kind_label, a.summary,
        ...(a.aliases || []), ...(a.tags || [])]
        .join(' ').toLowerCase().includes(q);
      const groups = Object.entries(ASSET_KIND_LABELS);
      const blocks = [];
      groups.forEach(([kind, label]) => {
        const list = (shotCache.assets || []).filter((a) => a.kind === kind && match(a));
        if (!list.length) return;
        const chips = list.map((a) => {
          const on = shotEdit.selected.has(a.id);
          const scope = a.project_id === null ? ' · 全局' : '';
          return `<button type="button" class="chip ${on ? 'blue' : 'plain'}"
            data-pick-asset="${a.id}" title="${escapeHtml(a.kind_label + scope)}">
            ${escapeHtml(a.name)}</button>`;
        }).join('');
        // 组名独占一行：三类混在一行里读起来像一串没有层次的标签云
        blocks.push(`<div class="pick-block">
          <div class="pick-grp">${label}</div><div class="pick-row">${chips}</div></div>`);
      });
      if (!blocks.length) {
        blocks.push('<span class="t-dim">没有匹配的资产。</span>');
      }
      const picked = [...shotEdit.selected].map((id) => {
        const a = (shotCache.assets || []).find((x) => x.id === id);
        return `<button type="button" class="chip green" data-unpick="${id}"
                  title="点一下取消引用">${escapeHtml(a ? a.name : `#${id}`)} ×</button>`;
      });
      box.innerHTML = `
        ${picked.length ? `<div class="pick-picked"><span class="grp">已选 ${picked.length}</span>
          ${picked.join(' ')}</div>` : ''}
        <div class="pick-list">${blocks.join('')}</div>`;
      box.querySelectorAll('[data-pick-asset]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = Number(btn.dataset.pickAsset);
          if (shotEdit.selected.has(id)) removeShotAsset(id);
          else shotEdit.selected.add(id);
          paintPicker();
          paintVariants();     // 刚点的那个人有没有形态，要立刻在这一格里回答
        });
      });
      box.querySelectorAll('[data-unpick]').forEach((btn) => {
        btn.addEventListener('click', () => {
          removeShotAsset(Number(btn.dataset.unpick));
          paintPicker();
          paintVariants();
        });
      });
    };

    function paintReferenceRequirements(edit, selectedAssets, loadedVariants) {
      const panel = root.querySelector('#sm-reference-needs');
      panel.hidden = !selectedAssets.length;
      const variants = new Map(loadedVariants.map((variant) => [variant.id, variant]));
      for (const entry of edit.referenceRequirements.values()) {
        if (entry.variant_id && !variants.has(entry.variant_id) && edit.variantError[entry.asset_id]) {
          variants.set(entry.variant_id, {
            id: entry.variant_id, asset_id: entry.asset_id,
            name: edit.variantLabels[entry.variant_id] || `形态 #${entry.variant_id}`,
          });
        }
      }
      const usedVariants = [...variants.values()].filter((variant) => edit.sel.has(variant.id));
      const rows = selectedAssets.flatMap((asset) => [
        { assetId: asset.id, variantId: null, name: `${asset.name} · 基础图` },
        ...usedVariants.filter((variant) => variant.asset_id === asset.id)
          .map((variant) => ({ assetId: asset.id, variantId: variant.id, name: `${asset.name} · ${variant.name}` })),
      ]);
      const host = panel.querySelector('#sm-reference-fields');
      host.innerHTML = rows.map(({ assetId, variantId, name }) => {
        const key = `${assetId}/${variantId ?? ''}`;
        const value = edit.referenceRequirements.get(key)?.value || '';
        return `<label><span>${escapeHtml(name)}</span><textarea class="ctl" rows="2"
          data-reference-asset="${assetId}" data-reference-variant="${variantId ?? ''}"
          maxlength="3720">${escapeHtml(value)}</textarea></label>`;
      }).join('');
    }

    root.querySelector('#sm-reference-fields')?.addEventListener('input', (event) => {
      const input = event.target.closest('[data-reference-asset]');
      if (!input || !shotEdit) return;
      const assetId = Number(input.dataset.referenceAsset);
      const variantId = Number(input.dataset.referenceVariant) || null;
      shotEdit.requirementsChanged = true;
      shotEdit.referenceRequirements.set(`${assetId}/${variantId ?? ''}`, {
        asset_id: assetId, variant_id: variantId, value: input.value,
      });
    });

    /**
     * 形态选择（0034）。只有**已选中的资产**才有形态可挑，
     * 所以形态清单是点开后按需拉的：一镜通常两三个引用，那就是两三个请求，
     * 而不是把项目里每条资产的形态都读回来。
     * 缓存挂在 shotEdit 上（弹窗一次生命周期），不模块级常驻——
     * 形态在资产中心随时会被改名或删掉，跨次打开还拿旧缓存就会显示过期的名字。
     */
    const paintVariants = async () => {
      const box = root.querySelector('#sm-variants');
      if (!box || !shotEdit) return;
      const edit = shotEdit;
      inspectSelection();
      const request = (edit.variantRequest || 0) + 1;
      edit.variantRequest = request;
      const selectedAssets = [...edit.selected]
        .map((id) => (shotCache.assets || []).find((a) => a.id === id))
        .filter(Boolean);
      if (!selectedAssets.length) {
        edit.variantsLoading = false;
        if (!edit.selected.size) edit.sel.clear();
        box.innerHTML = '';
        paintReferenceRequirements(edit, [], []);
        return;
      }
      edit.variantsLoading = true;
      for (const a of selectedAssets) {
        if (!edit.variants[a.id]) {
          try {
            edit.variants[a.id] = await api.assetVariants(a.id);
          } catch (e) {
            edit.variants[a.id] = null;      // 读失败要在界面上说出来，不能当"没有形态"
            edit.variantError = edit.variantError || {};
            edit.variantError[a.id] = e.message || String(e);
          }
        }
      }
      if (shotEdit !== edit || edit.variantRequest !== request) return;
      edit.variantsLoading = false;
      const all = selectedAssets.flatMap((a) => edit.variants[a.id] || []);
      const loadedIds = new Set(all.map((variant) => variant.id));
      const allLoaded = selectedAssets.length === edit.selected.size
        && selectedAssets.every((asset) => Array.isArray(edit.variants[asset.id]));
      for (const id of edit.sel) {
        const owner = edit.variantOwners.get(id);
        if ((owner && !edit.selected.has(owner)) || (allLoaded && !loadedIds.has(id))) edit.sel.delete(id);
      }
      for (const variant of all) edit.variantOwners.set(variant.id, variant.asset_id);
      paintReferenceRequirements(edit, selectedAssets, all);
      box.innerHTML = selectedAssets.map((a) => {
        const list = shotEdit.variants[a.id];
        if (list === null) {
          return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
            <span class="t-desc">读不到：${escapeHtml(shotEdit.variantError?.[a.id] || '未知错误')}</span></div>`;
        }
        if (!list.length) {
          return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
            <span class="t-desc">这条资产还没有形态。可到「资产创作」添加。</span></div>`;
        }
        const chips = list.map((v) => `<button type="button" class="chip ${shotEdit.sel.has(v.id) ? 'blue' : 'plain'}"
            data-pick-variant="${v.id}" title="${escapeHtml(v.prompt || '')}">
            ${escapeHtml(v.name)}</button>`).join('');
        return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
          <div class="pick-row">${chips}</div></div>`;
      }).join('') + (shotEdit.sel.size ? `
        <div class="as-actions u-mt-6">
          <button type="button" class="btn xs" data-merge-variant-prompt
            title="把选中形态的提示词并进这一镜的提示词；并进的是文本，你还能改">
            把形态描述并进提示词</button>
          <span class="t-dim">已选 ${shotEdit.sel.size} 个形态</span>
        </div>` : '');
      box.querySelectorAll('[data-pick-variant]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = Number(btn.dataset.pickVariant);
          if (shotEdit.sel.has(id)) shotEdit.sel.delete(id);
          else shotEdit.sel.add(id);
          paintVariants();
        });
      });
      box.querySelector('[data-merge-variant-prompt]')?.addEventListener('click', () => {
        const el = root.querySelector('#sm-prompt');
        const lines = all.filter((v) => shotEdit.sel.has(v.id) && v.prompt)
          .map((v) => `${v.name}：${v.prompt}`);
        if (!lines.length) { el.focus(); return; }
        const cur = el.value.trim();
        el.value = [cur, ...lines].filter(Boolean).join('；');
      });
    };

    const closeShot = () => {
      if (shotModal?.querySelector('#sm-save[aria-busy="true"]')) return;
      shotEdit = null;
      if (shotModal) shotModal.hidden = true;
    };

    const openShot = (shot, excerpt = '') => {
      if (!shotModal) return;
      if (shelf) shelf.parentElement.open = false;
      shotEdit = {
        id: shot ? shot.id : null,
        selected: new Set(shot ? shot.asset_ids : []),
        sel: new Set(shot ? shot.variant_ids : []),
        original: shot,
        variants: {}, variantError: {}, variantOwners: new Map(), presets: [],
        referenceRequirements: new Map(), variantLabels: shot?.variant_labels || {},
        query: '',
      };
      for (const { asset_id, variant_id, purpose } of shot?.reference_requirements || []) {
        const key = `${asset_id}/${variant_id ?? ''}`;
        const prev = shotEdit.referenceRequirements.get(key)?.value;
        shotEdit.referenceRequirements.set(key, { asset_id, variant_id, value: prev ? `${prev}\n${purpose}` : purpose });
        if (variant_id) shotEdit.variantOwners.set(variant_id, asset_id);
      }
      const referencePanel = root.querySelector('#sm-reference-needs');
      referencePanel.hidden = true;
      referencePanel.open = Boolean(shotEdit.referenceRequirements.size);
      root.querySelector('#sm-reference-fields').replaceChildren();
      root.querySelector('#shot-modal-title').textContent = shot
        ? `编辑第 ${shot.seq} 镜` : '新建镜头';
      root.querySelector('#sm-summary').value = shot ? shot.summary : excerpt;
      root.querySelector('#sm-prompt').value = shot ? shot.prompt : '';
      root.querySelector('#sm-duration').value = shot ? shot.duration : 5;
      const sizeEl = root.querySelector('#sm-size');
      if (sizeEl) sizeEl.value = shot ? (shot.shot_size || '') : '';
      const moveEl = root.querySelector('#sm-move');
      if (moveEl) moveEl.value = shot ? (shot.camera_move || '') : '';
      const styleEl = root.querySelector('#sm-style');
      if (styleEl) styleEl.value = shot ? (shot.style || '') : '';
      const qEl = root.querySelector('#sm-asset-q');
      qEl.value = '';
      qEl.oninput = () => { if (shotEdit) { shotEdit.query = qEl.value; paintPicker(); } };
      root.querySelector('#sm-error').textContent = '';
      paintPicker();
      paintVariants();
      shotModal.hidden = false;
      root.querySelector('#sm-preset-name').value = '';
      root.querySelector('#sm-preset-note').textContent = '套用只修改当前弹窗，保存镜头后生效。';
      paintPresetList();
      void loadPresets(shotEdit);
      root.querySelector('#sm-summary').focus();
    };

    function paintPresetList() {
      const select = root.querySelector('#sm-preset');
      select.innerHTML = '<option value="">选择搭配</option>' + shotEdit.presets.map((preset, i) =>
        `<option value="${i}">${escapeHtml(preset.name)}${preset.scene_refs ? ' · 仅套用资产和形态' : ''}${preset.missing ? ' · 有失效引用' : ''}</option>`).join('');
    }

    async function loadPresets(edit) {
      const request = (edit.presetRequest || 0) + 1;
      edit.presetRequest = request;
      try {
        const presets = await api.episodeAssetPresets(shotCache.episodeId);
        if (shotEdit !== edit || edit.presetRequest !== request) return;
        edit.presets = presets;
        paintPresetList();
      } catch (error) {
        if (shotEdit === edit) root.querySelector('#sm-preset-note').textContent = error.message;
      }
    }

    function selectedPreset() {
      const value = root.querySelector('#sm-preset').value;
      return shotEdit && value !== '' ? shotEdit.presets[Number(value)] : null;
    }

    root.querySelector('#sm-apply-preset')?.addEventListener('click', () => {
      const preset = selectedPreset();
      if (!preset) return;
      if (!preset.asset_ids.length) {
        root.querySelector('#sm-preset-note').textContent = '这套搭配已无可用资产，请重新选择。';
        return;
      }
      shotEdit.selected = new Set(preset.asset_ids);
      shotEdit.sel = new Set(preset.variant_ids);
      paintPicker();
      paintVariants();
      root.querySelector('#sm-preset-note').textContent = preset.missing
        ? `已套用可用引用，跳过 ${preset.missing} 项失效引用。确认后保存镜头。`
        : '已套用，可以继续调整并保存镜头。';
    });

    root.querySelector('#sm-save-preset')?.addEventListener('click', async (event) => {
      const edit = shotEdit;
      if (!edit) return;
      const input = root.querySelector('#sm-preset-name');
      const name = input.value.trim();
      const note = root.querySelector('#sm-preset-note');
      if (edit.variantsLoading) { note.textContent = '请等形态读取完成。'; return; }
      if (!name || !edit.selected.size) {
        note.textContent = '请填写名称并选择至少一条资产。';
        return;
      }
      const ok = await run('保存搭配', () => api.saveEpisodeAssetPreset(shotCache.episodeId, {
        name, asset_ids: [...edit.selected], variant_ids: [...edit.sel],
      }), { btn: event.currentTarget });
      if (ok && shotEdit === edit) {
        note.textContent = `已保存「${name}」。`;
        input.value = '';
        await loadPresets(edit);
      }
    });

    root.querySelector('#sm-delete-preset')?.addEventListener('click', async (event) => {
      const edit = shotEdit;
      const preset = selectedPreset();
      const button = event.currentTarget;
      if (!preset || !(await confirmDanger({ title: '删除资产搭配',
        body: `删除「${escapeHtml(preset.name)}」这套搭配？`, okText: '删除' })) || shotEdit !== edit) return;
      const ok = await run('删除搭配', () => api.deleteEpisodeAssetPreset(shotCache.episodeId, preset.name), { btn: button });
      if (ok && shotEdit === edit) await loadPresets(edit);
    });

    const saveShot = async () => {
      if (!shotEdit) return;
      const summary = root.querySelector('#sm-summary').value.trim();
      const errEl = root.querySelector('#sm-error');
      if (shotEdit.variantsLoading) { errEl.textContent = '请等形态读取完成。'; return; }
      if (!summary) { errEl.textContent = '内容不能为空'; return; }
      const duration = Number(root.querySelector('#sm-duration').value);
      if (!(duration > 0 && duration <= 60)) {
        errEl.textContent = '时长要在 1—60 秒之间';
        return;
      }
      const requirements = [...shotEdit.referenceRequirements.values()]
        .filter(({ asset_id, variant_id }) => shotEdit.selected.has(asset_id)
          && (variant_id === null || shotEdit.sel.has(variant_id)))
        .flatMap(({ asset_id, variant_id, value }) => value.split(/\r?\n/).map((purpose) => purpose.trim())
          .filter(Boolean).map((purpose) => ({ asset_id, variant_id, purpose })));
      if (requirements.length > 120 || requirements.some((item) => Array.from(item.purpose).length > 30)) {
        errEl.textContent = '每镜最多填写 120 项用途，每项不超过 30 个字符。';
        return;
      }
      const body = {
        summary,
        prompt: root.querySelector('#sm-prompt').value.trim(),
        duration,
        shot_size: root.querySelector('#sm-size')?.value.trim() || '',
        camera_move: root.querySelector('#sm-move')?.value.trim() || '',
        style: root.querySelector('#sm-style')?.value.trim() || '',
        asset_ids: [...shotEdit.selected],
        // 服务端会保证父资产也在 asset_ids 里（只勾形态没勾人的那种手滑由它补上）
        variant_ids: [...shotEdit.sel],
        // 没改用途时让服务端按保留的引用裁剪，避免表单分组改变原有顺序。
        ...(!shotEdit.id || shotEdit.requirementsChanged ? { reference_requirements: requirements } : {}),
      };
      const saveBtn = root.querySelector('#sm-save');
      errEl.textContent = '';
      const edit = shotEdit;
      const ok = edit.id
        ? await saveShotForm(edit.original, body, saveBtn, errEl, () => shotEdit === edit && saveBtn.isConnected)
        : await run('新建镜头', () => api.createShot(shotCache.episodeId, body), { btn: saveBtn });
      if (!ok || shotEdit !== edit) return;
      closeShot();
      refresh();
    };
    root.querySelector('#shot-new')?.addEventListener('click', () => openShot(null));
    root.querySelector('#shot-new-empty')?.addEventListener('click', () => openShot(null));
    root.querySelectorAll('[data-edit-shot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const shot = shotCache.shots.find((s) => s.id === Number(btn.dataset.editShot));
        if (shot) openShot(shot);
      });
    });
    if (shotModal) {
      root.querySelector('#sm-merge-spec')?.addEventListener('click', () => {
        const promptEl = root.querySelector('#sm-prompt');
        if (!promptEl) return;
        promptEl.value = mergeShotSpecsToPrompt(promptEl.value, {
          shot_size: root.querySelector('#sm-size')?.value || '',
          camera_move: root.querySelector('#sm-move')?.value || '',
          style: root.querySelector('#sm-style')?.value || '',
        });
        promptEl.focus();
      });
      root.querySelector('#sm-cancel')?.addEventListener('click', closeShot);
      root.querySelector('#sm-save')?.addEventListener('click', saveShot);
      shotModal.addEventListener('click', (e) => { if (e.target === shotModal) closeShot(); });
      bindModalDismiss(shotModal, closeShot);
      return excerpt => openShot(null, excerpt);
    }
}

export { shotModalHtml, bindShotEditor };
