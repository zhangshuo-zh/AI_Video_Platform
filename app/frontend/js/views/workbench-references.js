/** 本镜引用。浏览参考图只读，资产、形态和分镜用途在同次保存中生效。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { watchUnload } from '../edit-session.js';
import { ASSET_KIND_LABELS, assetKindLabel } from '../enums.js';
import { bindModalDismiss, confirmDanger, escapeHtml as esc, openModal } from '../util.js';
import { mediaThumb, observeSearch, pageSlice, pagination } from '../ui/collection.js';
import { fieldError, clearFieldError } from '../ui/form-feedback.js';
import { openImageGallery } from '../ui/image-gallery.js';
import { frameUrl } from '../ui/media-url.js';
import { assetReadiness } from './asset-readiness.js';

const canEdit = () => store.can('doc:write') && store.can('asset:read');
const count = n => n ? `${n} 张图` : '<span class="chip amber">暂缺图片</span>';

export function refsBlock(r) {
  if (!store.can('asset:read')) return '<p class="hint">没有资产读取权限。</p>';
  return `<div class="swr-summary">
    <div class="actions"><span>${r.assets.length} 项资产 · ${r.variants.length} 个形态</span>
      ${canEdit() ? '<button type="button" class="btn sm" id="sw-edit-refs">编辑引用资产</button>' : ''}
    </div>
    ${r.missing.length ? `<p class="modal-err">引用缺失，生成前请核对 ${esc(r.missing.join('、'))}</p>` : ''}
    ${r.assets.map(a => `<div class="swr-line">
      <div><strong>${esc(a.name)}</strong> · ${esc(assetKindLabel(a.kind))} · ${count(a.images)}
        ${a.consistency_prompt ? '' : '<span class="chip amber">缺一致性提示词</span>'}
        ${r.variants.filter(v => v.asset_id === a.id).map(v =>
          `<div class="hint">形态 · ${esc(v.name)} · ${count(v.images)}</div>`).join('')}
      </div><button class="btn xs" data-asset="${a.id}">资产详情</button></div>`).join('') ||
      '<p class="hint">本镜还没有引用资产。添加角色、场景或道具，方便核对画面一致性。</p>'}
    ${r.variants.filter(v => !r.assets.some(a => a.id === v.asset_id)).map(v =>
      `<p class="hint">形态 · ${esc(v.name)} · ${count(v.images)} · 待核对所属资产</p>`).join('')}
  </div>`;
}

export function refsModalHtml() {
  if (!canEdit()) return '';
  return `<div class="modal ui-dialog ui-form" id="sw-refs-modal" hidden>
    <div class="modal-box wide">
      <div class="modal-head neutral">本镜引用<span id="swr-count" role="status"></span></div>
      <div class="modal-body">
        <div class="swr-tabs" role="group" aria-label="切换引用面板">
          <button class="btn sm" type="button" data-swr-pane="catalog">选资产</button>
          <button class="btn sm" type="button" data-swr-pane="picked">已选形态</button>
          <button class="btn sm" type="button" data-swr-pane="needs">参考用途</button>
        </div>
        <div class="swr-grid">
          <div class="swr-catalog">
            <input type="search" id="swr-q" class="ctl" aria-label="搜索资产" placeholder="搜索名称、别名、标签、形态或 #编号">
            <div class="swr-filters" role="group" aria-label="资产分类">
              ${Object.entries({ all: '全部', ...ASSET_KIND_LABELS }).map(([key, name]) =>
                `<button type="button" class="btn sm" data-swr-kind="${key}">${name}</button>`).join('')}
            </div>
            <div id="swr-assets"></div>
          </div>
          <div class="swr-picked">
            <div class="swr-switch" role="group" aria-label="核对已选资产">
              <button class="btn sm" type="button" data-swr-mode="forms">已选形态</button>
              <button class="btn sm" type="button" data-swr-mode="needs">参考图用途</button>
            </div>
            <div id="swr-variants"></div>
            <div id="swr-needs" class="ui-panel-body" hidden></div>
          </div>
        </div>
      </div>
      <p class="modal-err" id="swr-error" role="alert"></p>
      <div class="modal-actions">
        <button class="btn" type="button" id="swr-cancel">取消</button>
        <button class="btn primary" type="button" id="swr-save">保存引用</button>
      </div>
    </div>
  </div>`;
}

const keyOf = (id, form) => `${id}/${form || ''}`;
const activeNeeds = edit => [...edit.needs.values()].filter(({ asset_id, variant_id }) =>
  edit.selected.has(asset_id) && (!variant_id || edit.sel.has(variant_id)));
const needsChanged = edit => activeNeeds(edit).some(row =>
  row.value !== (edit.originalNeeds.get(keyOf(row.asset_id, row.variant_id)) || ''));
const changed = (set, ids) => set.size !== ids.length || ids.some(id => !set.has(id));
const idsFor = (set, ids) => changed(set, ids) ? [...set] : ids;
const retry = (message, action) => `<div class="swr-retry" role="status">${esc(message)}
  <button type="button" class="btn sm" ${action}>重试</button></div>`;

export function bindWorkbenchReferences(root, shot, signal, saveFields, current) {
  const modal = root.querySelector('#sw-refs-modal');
  if (!modal) return;
  const userId = store.user?.id;
  const q = selector => modal.querySelector(selector);
  const search = q('#swr-q');
  const assets = q('#swr-assets');
  const forms = q('#swr-variants');
  const needs = q('#swr-needs');
  const save = q('#swr-save');
  const error = q('#swr-error');
  const ids = [...shot.refs.assets.map(a => a.id), ...(shot.refs.missing_assets || [])];
  const variants = [...shot.refs.variants.map(v => v.id), ...(shot.refs.missing_variants || [])];
  const dirty = e => changed(e.selected, ids) || changed(e.sel, variants) || needsChanged(e);
  let session;
  const valid = e => e && e === session && current() && canEdit() && store.user?.id === userId;
  signal.addEventListener('abort', () => session?.controller.abort(), { once: true });

  function finish(edit) {
    edit.controller.abort();
    session = null;
    modal.hidden = true;
  }
  async function cancel() {
    const edit = session;
    if (!edit || edit.saving) return;
    if (dirty(edit) && !await confirmDanger({ scope: modal, title: '放弃本镜的引用改动？',
      body: '关闭会丢失尚未保存的资产、形态与参考图用途。', okText: '放弃引用改动' })) return;
    if (session === edit && !edit.saving) finish(edit);
  }
  q('#swr-cancel').addEventListener('click', cancel);
  modal.addEventListener('click', e => { if (e.target === modal) cancel(); });
  bindModalDismiss(modal, cancel);

  function press(key, value) {
    modal.querySelectorAll(`[data-swr-${key}]`).forEach(btn =>
      btn.setAttribute('aria-pressed', String(btn.getAttribute(`data-swr-${key}`) === value)));
  }
  function pane(value) {
    press('pane', value);
    modal.dataset.pane = value;
  }
  function update(edit) {
    const waiting = [...edit.selected].some(id => edit.pending.has(id));
    save.disabled = !edit.assets || edit.saving || waiting || edit.loadingNeeds;
    q('#swr-count').textContent = `${edit.selected.size} 项资产 · ${edit.sel.size} 个形态`;
  }
  function paintList(edit, reset = false) {
    press('kind', edit.kind);
    if (!edit.assets) return;
    const term = search.value.trim().toLowerCase();
    const rows = [...edit.assets.values()].filter(a => (edit.kind === 'all' || a.kind === edit.kind)
      && (!term || edit.index.get(a.id).includes(term)));
    if (reset) edit.page = 1;
    const page = pageSlice(rows, edit, 24);
    assets.innerHTML = `<div class="swr-list">${page.items.map(a => {
      const images = pictures(edit, a);
      const title = `${assetKindLabel(a.kind)} · ${a.project_id == null ? '全局 · ' : ''}#${a.id}`;
      return `<div class="swr-card">
        <button type="button" class="swr-cover" data-swr-view="${a.id}" ${images.length ? '' : 'disabled'}
          aria-label="预览 ${esc(a.name)} 的参考图">${mediaThumb(frameUrl(images[0]?.path, true), '', '暂无图')}</button>
        <button type="button" data-swr-asset="${a.id}" aria-pressed="${edit.selected.has(a.id)}"
          title="${esc(a.summary || a.name)}"><strong>${esc(a.name)}</strong><small>${esc(title)}</small></button>
      </div>`;
    }).join('')}</div>${rows.length ? pagination(page) : '<p class="hint">没有匹配的资产，请更换关键词或分类。</p>'}`;
    if (reset) assets.scrollTop = 0;
  }
  const resetSearch = observeSearch(search, () => { if (valid(session)) paintList(session, true); });

  // 搜索与切换勾选只重绘当前页；相同清单的图库分组每项只算一次。
  function pictures(edit, a) {
    if (!edit.images.has(a.id)) edit.images.set(a.id, assetReadiness(a).images);
    return edit.images.get(a.id);
  }

  // 只读形态失败时保留原引用。用户可单独重试，不必重新勾选，也不重复请求在途项。
  function loadForms(edit, id) {
    if (edit.pending.has(id) || edit.rows.has(id) || !edit.assets.has(id)) return;
    edit.pending.add(id);
    edit.errors.delete(id);
    api.assetVariants(id, { signal: edit.controller.signal }).then(list => {
      if (!valid(edit)) return;
      edit.rows.set(id, list);
      for (const v of list) edit.owners.set(v.id, id);
    }).catch(err => {
      if (valid(edit)) edit.errors.set(id, err.message || '请检查网络。');
    }).finally(() => {
      edit.pending.delete(id);
      if (valid(edit) && edit.selected.has(id)) paintForms(edit);
    });
  }
  function paintForms(edit) {
    update(edit);
    const shown = new Set();
    forms.innerHTML = [...edit.selected].map(id => {
      const a = edit.assets.get(id);
      const rows = edit.rows.get(id);
      const name = a ? esc(a.name) : '未读取的资产';
      const failed = edit.errors.get(id);
      const images = a && pictures(edit, a);
      const options = rows?.map(v => {
        shown.add(v.id);
        return `<button type="button" data-swr-variant="${v.id}" aria-pressed="${edit.sel.has(v.id)}"
          class="btn sm" title="${esc(v.prompt || v.name)}">${esc(v.name)} · ${v.ref_images?.length || 0} 图</button>`;
      }).join('');
      return `<div class="swr-group">
        <div class="swr-line"><strong>${name} <small>#${id}</small></strong>
          ${images?.length ? `<button class="btn xs" type="button" data-swr-view="${id}">看图 · ${images.length}</button>` : ''}
          <button type="button" class="btn xs" data-swr-unpick="${id}" aria-label="移除 ${name} #${id}">移除</button>
        </div>
        <div class="swr-options">${failed ? retry('形态读取失败，保留已有引用。' + failed, `data-swr-retry="${id}"`)
          : options || `<span class="hint">${!a ? '已保留，请核对后再移除。' : !rows ? '读取形态中…'
            : '基础形态 · ' + (a.ref_images?.length || 0) + ' 图'}</span>`}</div>
      </div>`;
    }).join('') + [...edit.sel].filter(id => !shown.has(id) && !edit.pending.has(edit.owners.get(id))).map(id =>
      `<button type="button" class="btn sm" data-swr-variant="${id}" aria-pressed="true">已保留 · 形态 #${id} ×</button>`).join('') ||
      '<p class="hint">尚未选中资产。点击资产名称添加，点击缩略图可预览。</p>';
  }

  function paintNeeds(edit) {
    if (!edit.originalNeeds) return;
    const fields = [...edit.selected].map(id => {
      const a = edit.assets.get(id);
      if (!a) return '';
      const selected = [...edit.sel].filter(v => edit.owners.get(v) === id);
      return [null, ...selected].map(form => {
        const label = (edit.rows.get(id) || a.library_forms)?.find(v => v.id === form)?.name;
        const name = form ? label || `形态 #${form}` : '基础图';
        const value = edit.needs.get(keyOf(id, form))?.value || '';
        return `<label>${esc(a.name)} · ${esc(name)}
          <textarea class="ctl" rows="2" data-swr-need="${id}" data-swr-form="${form || ''}"
            placeholder="例如：侧脸">${esc(value)}</textarea></label>`;
      }).join('');
    }).join('');
    needs.innerHTML = fields ? `<p class="hint">每行一种用途，单项最多 30 字，每镜最多 120 项。保存后与分镜、资产中心同步。</p>${fields}` :
      '<p class="hint">请先选择资产，再填写参考图用途。</p>';
  }
  async function readNeeds(edit) {
    if (!store.can('doc:read') || !edit.assets || edit.loadingNeeds || edit.originalNeeds) return;
    edit.loadingNeeds = true;
    update(edit);
    needs.textContent = '读取分镜用途中…';
    try {
      const rows = await api.shots(shot.episode_id, { signal: edit.controller.signal });
      if (!valid(edit)) return;
      const source = rows.find(row => row.id === shot.shot_id);
      if (!source || source.revision !== shot.setting.revision) {
        throw new Error('分镜版本已变化。请刷新工作台后重新编辑。');
      }
      for (const { asset_id, variant_id, purpose } of source.reference_requirements || []) {
        const key = keyOf(asset_id, variant_id);
        const prev = edit.needs.get(key);
        edit.needs.set(key, { asset_id, variant_id, value: prev ? prev.value + '\n' + purpose : purpose });
        if (variant_id) edit.owners.set(variant_id, asset_id);
      }
      edit.originalNeeds = new Map([...edit.needs].map(([key, item]) => [key, item.value]));
      paintNeeds(edit);
    } catch (err) {
      if (valid(edit)) needs.innerHTML = retry(err.message || '用途读取失败，已有用途不变。', 'data-swr-reload-needs');
    } finally {
      edit.loadingNeeds = false;
      if (valid(edit)) update(edit);
    }
  }
  function mode(edit, key) {
    pane(key === 'needs' ? 'needs' : 'picked');
    press('mode', key);
    forms.hidden = key === 'needs';
    needs.hidden = !forms.hidden;
    if (forms.hidden) void readNeeds(edit);
  }
  needs.addEventListener('input', event => {
    const el = event.target.closest('[data-swr-need]');
    if (!el || !valid(session)) return;
    const id = Number(el.dataset.swrNeed);
    const form = Number(el.dataset.swrForm) || null;
    session.needs.set(keyOf(id, form), { asset_id: id, variant_id: form, value: el.value });
  });

  async function loadList(edit) {
    assets.textContent = '读取资产清单中…';
    forms.textContent = '正在核对已选资产…';
    q('[data-swr-mode="needs"]').disabled = q('[data-swr-pane="needs"]').disabled = true;
    save.disabled = true;
    try {
      const rows = await api.assets(shot.project_id, undefined, 'all', { includeForms: true, signal: edit.controller.signal });
      if (!valid(edit)) return;
      edit.assets = new Map(rows.map(a => [a.id, a]));
      for (const a of rows) {
        const list = a.library_forms || [];
        // 带形态索引的清单已明确告知没有形态，无需再单独取空列表。
        if (a.library_forms?.length === 0) edit.rows.set(a.id, []);
        for (const v of list) edit.owners.set(v.id, a.id);
        edit.index.set(a.id, [a.name, '#' + a.id, assetKindLabel(a.kind), a.summary, ...(a.aliases || []),
          ...(a.tags || []), ...list.map(v => v.name)].join(' ').toLowerCase());
      }
      for (const id of edit.selected) loadForms(edit, id);
      q('[data-swr-mode="needs"]').disabled = q('[data-swr-pane="needs"]').disabled = !store.can('doc:read');
      paintList(edit, true);
      paintForms(edit);
    } catch (err) {
      if (!valid(edit)) return;
      forms.textContent = '清单暂不可用，已有引用不变。';
      assets.innerHTML = retry(err.message || '资产清单读取失败。', 'data-swr-reload');
    }
  }

  modal.addEventListener('click', event => {
    const d = event.target.closest('button')?.dataset;
    const edit = session;
    if (!d || !valid(edit) || edit.saving) return;
    if (d.swrPane === 'catalog') return pane('catalog');
    if (d.swrPane) return mode(edit, d.swrPane === 'picked' ? 'forms' : 'needs');
    if ('swrReload' in d) return loadList(edit);
    if (d.swrKind) {
      edit.kind = d.swrKind;
      return paintList(edit, true);
    }
    if (!edit.assets) return;
    if (d.swrMode) return mode(edit, d.swrMode);
    if ('swrReloadNeeds' in d) return readNeeds(edit);
    if (d.swrRetry) {
      loadForms(edit, Number(d.swrRetry));
      return paintForms(edit);
    }
    if (d.prepPage) {
      edit.page = Number(d.prepPage);
      paintList(edit);
      assets.scrollTop = 0;
      return q('[data-swr-asset]')?.focus();
    }
    if (d.swrView) {
      const a = edit.assets.get(Number(d.swrView));
      const images = pictures(edit, a);
      const selected = images.find(img => edit.sel.has(img.id));
      return openImageGallery(a.name, images, selected || images[0], edit.controller.signal);
    }
    if (d.swrVariant) {
      const id = Number(d.swrVariant);
      if (edit.sel.has(id)) edit.sel.delete(id);
      else edit.sel.add(id);
      paintForms(edit);
      q(`[data-swr-variant="${id}"]`)?.focus({ preventScroll: true });
    } else if (d.swrAsset || d.swrUnpick) {
      const id = Number(d.swrAsset || d.swrUnpick);
      if (edit.selected.has(id)) {
        edit.selected.delete(id);
        for (const v of edit.sel) if (edit.owners.get(v) === id) edit.sel.delete(v);
      } else {
        edit.selected.add(id);
        if (!edit.errors.has(id)) loadForms(edit, id);
      }
      q(`[data-swr-asset="${id}"]`)?.setAttribute('aria-pressed', String(edit.selected.has(id)));
      paintForms(edit);
    } else return;
    paintNeeds(edit);
  });

  root.querySelector('#sw-edit-refs')?.addEventListener('click', () => {
    if (session || !current() || !canEdit() || userId !== store.user?.id) return;
    const edit = {
      selected: new Set(ids), sel: new Set(variants), controller: new AbortController(),
      owners: new Map(shot.refs.variants.map(v => [v.id, v.asset_id])),
      pending: new Set(), errors: new Map(), rows: new Map(), index: new Map(),
      images: new Map(), needs: new Map(), kind: 'all',
    };
    session = edit;
    watchUnload(() => session === edit && dirty(edit), edit.controller.signal);
    error.textContent = search.value = '';
    resetSearch({});
    press('kind', edit.kind);
    clearFieldError(modal);
    needs.replaceChildren();
    mode(edit, 'forms');
    pane('catalog');
    update(edit);
    openModal(modal, q('[data-swr-kind="all"]'));
    void loadList(edit);
  });

  save.addEventListener('click', async () => {
    const edit = session;
    if (!edit || edit.saving || save.disabled) return;
    if (!valid(edit)) {
      error.textContent = '工作区或权限已变化，请核对后重新打开。';
      return;
    }
    const fields = { asset_ids: idsFor(edit.selected, ids), variant_ids: idsFor(edit.sel, variants) };
    // 只改勾选时，由后端按保留的引用裁剪用途。不能重排或清空未改的用途。
    if (needsChanged(edit)) {
      const items = activeNeeds(edit).flatMap(({ asset_id, variant_id, value }) =>
        value.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(purpose => ({ asset_id, variant_id, purpose })));
      const bad = items.find(row => [...row.purpose].length > 30) || items[120];
      if (bad) {
        mode(edit, 'needs');
        return fieldError(q(`[data-swr-need="${bad.asset_id}"][data-swr-form="${bad.variant_id || ''}"]`),
          '每镜最多填写 120 项用途，每项不超过 30 个字符。', error);
      }
      fields.reference_requirements = items;
    }
    edit.saving = true;
    try {
      if (await saveFields(error, fields, save) && session === edit) finish(edit);
    } finally {
      edit.saving = false;
      if (valid(edit)) update(edit);
    }
  });
}
