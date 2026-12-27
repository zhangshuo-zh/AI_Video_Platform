/** 单次编辑内复用资产形态查询；点击图库只查看，修改引用必须明确勾选。 */
import { api } from '../api.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { pageSlice, pagination } from '../ui/collection.js';
import { referenceLibrary } from '../ui/reference-library.js';
import { escapeHtml as esc } from '../util.js';

export const waitingForVariants = '请等形态读取完成。';

export function bindShotPicker(modal, cache, current, signal, prompt) {
  const q = selector => modal.querySelector(selector);
  const assets = new Map((cache.assets || []).map(a => [a.id, a]));
  const index = new Map();
  const names = new Set();
  const duplicates = new Set();
  const owners = new Map();
  for (const a of assets.values()) {
    if (names.has(a.name)) duplicates.add(a.name);
    names.add(a.name);
    const forms = a.library_forms || [];
    for (const v of forms) owners.set(v.id, a.id);
    index.set(a.id, [a.name, '#' + a.id, a.kind_label, a.summary,
      ...(a.aliases || []), ...(a.tags || []), ...forms.map(v => v.name)].join(' ').toLowerCase());
  }
  const caption = a => esc(a.name) + (duplicates.has(a.name) ? ` #${a.id}` : '') +
    (a.project_id == null ? ' · 全局' : '');
  const box = q('#sm-assets');
  const search = q('#sm-asset-q');
  const variants = q('#sm-variants');
  const filters = modal.querySelectorAll('[data-sm-filter]');
  const requirements = q('#sm-reference-needs');
  const shelf = q('[data-shot-library]');
  const library = referenceLibrary(shelf, { signal, context:'本镜已选' });
  function inspectSelection() {
    const edit = current();
    if (!edit || !shelf?.parentElement.open) return;
    shelf.hidden = false;
    library.update(cache.assetError ? null : cache.assets, edit.selected, edit.sel, true);
  }
  shelf?.parentElement.addEventListener('toggle', () => {
    if (!shelf.parentElement.open) shelf.hidden = true;
    else if (shelf.hidden) inspectSelection();
  });

  function paintList(reset = false) {
    const edit = current();
    if (!edit) return;
    const query = search.value.trim().toLowerCase();
    const rows = [...assets.values()].filter(a => (edit.kind === 'all' || edit.kind === a.kind)
      && (!query || index.get(a.id).includes(query)));
    if (reset) edit.page = 1;
    const page = pageSlice(rows, edit);
    for (const btn of filters) btn.setAttribute('aria-pressed', String(edit.kind === btn.dataset.smFilter));
    const blocks = Object.entries(ASSET_KIND_LABELS).map(([kind, label]) => {
      const list = page.items.filter(a => a.kind === kind);
      if (!list.length) return '';
      const chips = list.map(a => {
        const on = edit.selected.has(a.id);
        return `<button type="button" class="chip ${on ? 'blue' : 'plain'}" aria-pressed="${on}"
          data-pick-asset="${a.id}" title="${label} #${a.id} · ${esc(a.summary || a.name)}">${caption(a)}</button>`;
      });
      return `<div class="pick-block"><span class="pick-grp">${label}</span>
        <div class="pick-row">${chips.join('')}</div></div>`;
    });
    const picked = [...edit.selected].map(id => {
      const a = assets.get(id);
      return `<button type="button" class="chip green" data-unpick="${id}" title="取消引用 #${id}"
        aria-label="取消引用 ${a ? caption(a) : '#' + id}">${a ? caption(a) : '#' + id} ×</button>`;
    });
    const scroll = box.querySelector('.pick-list')?.scrollTop || 0;
    const empty = assets.size ? '没有匹配项，请更换关键词或分类。' : '资产中心还没有可引用的角色、场景或道具。';
    box.innerHTML = `${picked.length ? `<div class="pick-picked"><span class="grp">已选</span>
      ${picked.join('')}</div>` : ''}
      <div class="pick-list">${rows.length ? blocks.join('') : `<span class="hint">${empty}</span>`}</div>
      ${pagination(page)}`;
    if (!reset) box.querySelector('.pick-list').scrollTop = scroll;
  }
  search.addEventListener('input', () => paintList(true));
  for (const btn of filters) btn.addEventListener('click', () => {
    if (!current()) return;
    current().kind = btn.dataset.smFilter;
    paintList(true);
  });
  box.addEventListener('click', event => {
    const btn = event.target.closest('button');
    const edit = current();
    if (!btn || !edit) return;
    const { prepPage, pickAsset, unpick } = btn.dataset;
    if (prepPage) {
      edit.page = Number(prepPage);
      paintList();
      box.querySelector('.pick-list').scrollTop = 0;
      box.querySelector('[data-pick-asset]')?.focus();
      return;
    }
    const id = Number(pickAsset || unpick);
    if (edit.selected.has(id)) {
      edit.selected.delete(id);
      for (const variant of edit.sel) {
        if (edit.variantOwners.get(variant) === id || !edit.selected.size) edit.sel.delete(variant);
      }
    } else if (assets.has(id)) edit.selected.add(id);
    paintList();
    paintVariants();
    (q(`[data-pick-asset="${id}"]`) || search).focus({ preventScroll: true });
  });

  function paintRequirements(edit, selected, forms) {
    requirements.hidden = !selected.length;
    const names = new Map(forms.map(v => [v.id, v.name]));
    const rows = selected.flatMap(a => [
      [a.id, null, `${a.name} · 基础图`],
      ...[...edit.sel].filter(id => edit.variantOwners.get(id) === a.id)
        .map(id => [a.id, id, `${a.name} · ${names.get(id) || edit.variantLabels[id] || '形态 #' + id}`]),
    ]);
    q('#sm-reference-fields').innerHTML = rows.map(([assetId, variantId, name]) => {
      const key = `${assetId}/${variantId ?? ''}`;
      const value = edit.referenceRequirements.get(key)?.value || '';
      return `<label><span>${esc(name)}</span><textarea class="ctl" rows="2"
        data-reference-asset="${assetId}" data-reference-variant="${variantId ?? ''}">${esc(value)}</textarea></label>`;
    }).join('');
  }
  requirements.addEventListener('input', event => {
    const el = event.target.closest('[data-reference-asset]');
    const edit = current();
    if (!el || !edit) return;
    const assetId = Number(el.dataset.referenceAsset);
    const variantId = Number(el.dataset.referenceVariant) || null;
    edit.requirementsChanged = true;
    edit.referenceRequirements.set(`${assetId}/${variantId ?? ''}`, {
      asset_id: assetId, variant_id: variantId, value: el.value,
    });
  });

  // 清单只有形态索引。合并提示词需要按需读取详情，同一编辑中共享在途请求。
  function load(edit, id) {
    if (edit.pending.has(id)) return edit.pending.get(id);
    const task = api.assetVariants(id, { signal: edit.controller.signal }).then(rows => {
      if (current() !== edit) return;
      edit.variants.set(id, rows);
      for (const form of rows) edit.variantOwners.set(form.id, form.asset_id);
    }).catch(err => {
      if (current() === edit) edit.errors.set(id, err.message || '请检查网络。');
    }).finally(() => edit.pending.delete(id));
    edit.pending.set(id, task);
    return task;
  }

  function group(edit, a) {
    const error = edit.errors.get(a.id);
    const list = edit.variants.get(a.id) || [];
    const chips = list.map(v => `<button type="button" class="chip ${edit.sel.has(v.id) ? 'blue' : 'plain'}"
      data-pick-variant="${v.id}" aria-pressed="${edit.sel.has(v.id)}"
      title="${esc(v.prompt || v.name)}">${esc(v.name)}</button>`);
    const failed = `<span class="hint">形态读取失败，已保留引用。${esc(error || '')}</span>
      <button class="btn xs" type="button" data-retry-variant="${a.id}">重试</button>`;
    return `<div class="pick-block">
      <button type="button" class="btn xs" data-sm-inspect="${a.id}">${caption(a)} · 看图</button>
      <div class="pick-row">${error ? failed : chips.join('') || '<span class="hint">基础形态</span>'}</div>
    </div>`;
  }
  async function paintVariants() {
    const edit = current();
    if (!edit) return;
    q('#sm-count').textContent = edit.selected.size;
    q('#sm-selected').textContent = `${edit.selected.size} 项资产 · ${edit.sel.size} 个形态`;
    if (!edit.canRead) return;
    const request = ++edit.request;
    const selected = [...edit.selected].map(id => assets.get(id)).filter(Boolean);
    inspectSelection();
    const missing = selected.filter(a => !edit.variants.has(a.id) && !edit.errors.has(a.id));
    if (missing.length) {
      edit.variantsLoading = true;
      variants.innerHTML = '<span class="hint" role="status">正在读取所选形态…</span>';
      requirements.hidden = true;
      for (const a of missing) {
        await load(edit, a.id);
        if (current() !== edit || request !== edit.request) return;
      }
    }
    edit.variantsLoading = false;
    if (q('#sm-error').textContent === waitingForVariants) q('#sm-error').textContent = '';
    const all = selected.flatMap(a => edit.variants.get(a.id) || []);
    paintRequirements(edit, selected, all);
    const unknown = [...edit.sel].filter(id => !all.some(v => v.id === id));
    variants.innerHTML = selected.map(a => group(edit, a)).join('') +
      unknown.map(id => `<button type="button" class="chip plain" data-pick-variant="${id}" aria-pressed="true"
        title="取消这条引用">已保留 · ${esc(edit.variantLabels[id] || '形态 #' + id)} ×</button>`).join('') +
      (edit.sel.size ? `<div class="sm-tools">
        <button type="button" class="btn xs" data-merge-variant-prompt ${unknown.length ? 'disabled' : ''}
          title="将所选形态描述追加到提示词，可继续编辑">把形态描述并进提示词</button>
        <span class="hint">${unknown.length ? '请先核对未读取的形态' : '已选 ' + edit.sel.size + ' 个形态'}</span>
      </div>` : '');
  }
  variants.addEventListener('click', event => {
    const btn = event.target.closest('button');
    const edit = current();
    if (!btn || !edit) return;
    const d = btn.dataset;
    if (d.pickVariant) {
      const id = Number(d.pickVariant);
      if (edit.sel.has(id)) edit.sel.delete(id);
      else edit.sel.add(id);
      paintVariants();
      q(`[data-pick-variant="${id}"]`)?.focus({ preventScroll: true });
    } else if (d.retryVariant) {
      edit.errors.delete(Number(d.retryVariant));
      paintVariants();
    } else if (d.smInspect) {
      shelf.parentElement.open = true;
      inspectSelection();
      library.show(Number(d.smInspect));
      shelf.parentElement.scrollIntoView({ block: 'nearest' });
    } else if ('mergeVariantPrompt' in d) {
      const lines = [...edit.selected].flatMap(id => edit.variants.get(id) || [])
        .filter(v => edit.sel.has(v.id) && v.prompt?.trim()).map(v => `${v.name}：${v.prompt.trim()}`);
      prompt.append(lines, '所选形态尚未填写提示词。可到资产创作中补充。');
    }
  });

  return {
    reset(edit) {
      edit.variantOwners = new Map(owners);
      for (const ref of edit.referenceRequirements.values()) {
        if (ref.variant_id) edit.variantOwners.set(ref.variant_id, ref.asset_id);
      }
      if (shelf) shelf.hidden = true;
      for (const details of modal.querySelectorAll('#sm-picker > details')) details.open = false;
      requirements.open = Boolean(edit.referenceRequirements.size);
      q('#sm-reference-fields').replaceChildren();
      search.value = '';
      q('#sm-picker').hidden = !edit.canRead;
      const warn = q('#sm-assets-warning');
      warn.hidden = edit.canRead;
      warn.textContent = (cache.assetError ? '资产清单读取失败，请刷新后重试。' : '没有资产读取权限。') +
        '已有引用不变，仍可编辑镜头文字。';
      if (edit.canRead) paintList(true);
      paintVariants();
    },
    reselect() { paintList(true); paintVariants(); },
  };
}
