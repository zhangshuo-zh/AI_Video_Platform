/** 一次选取只读一个对象。用途沿用槽位定义，影响范围取服务端引用清单。 */
import { escapeHtml as esc } from '../util.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { mediaThumb } from '../ui/collection.js';
import { frameUrl } from '../ui/media-url.js';
import { openImageGallery } from '../ui/image-gallery.js';
import { canChangeAsset, assetReadiness } from '../views/asset-readiness.js';
import { taskButton, followTask } from './asset-tasks.js';
import { setAssetGapTarget } from '../views/asset-entry.js';
import { preparationScope, localPosition } from './preparation.js';

export function affectedShots(shots, error, impact) {
  if (error) return '<p role="alert">引用范围读取失败，请重新核对后再替换。</p>';
  const local = shots.filter(s => s.project_id === store.currentId);
  if (!local.length) return '<p class="hint">本项目还没有引用这条资产的镜头。</p>';
  const byId = new Map((impact?.shots || []).map(s => [s.shot_id, s]));
  return `<details class="prep-affected"><summary>替换前核对 · 本项目 ${local.length} 镜</summary>
    <p class="hint">列出引用资产的镜头。实际用图请在「生成与引用」核对作业回执。</p>
    ${local.map(s => `<p>第 ${s.episode_seq} 集 · 第 ${s.seq} 镜　${esc(s.summary)}
      ${esc((s.variant_names || []).join(' · '))}${byId.get(s.shot_id)?.signed ? ' · 已签' : ''}</p>`).join('')}</details>`;
}

function formReferenceContent(a, data, selected) {
  const current = data.forms.find(v => v.id === selected) || data.base;
  const canEdit = canChangeAsset(a);
  function tile(s) {
    const url = frameUrl(s.path);
    const needed = data.requested.some(r => (r.variant_id || 0) === current.id && r.purpose === s.key);
    const optional = (s.optional || current.id) && !needed;
    const empty = s.path ? '路径不可用' : optional ? '可选' : '缺图';
    return `<button type="button" data-slot="${esc(s.key)}" data-form="${current.id}"
      ${url ? 'data-image="' + esc(url) + '"' : ''}
      ${!url && (!canEdit || s.path) ? 'disabled' : ''} title="${esc(s.label)}">
      ${mediaThumb(frameUrl(s.path,true), s.label, `<span class="${optional ? 'ac-optional' : ''}">${empty}</span>`)}
      <small>${esc(s.label)}</small></button>`;
  }
  const targeted = data.tasks.filter(t => t.form === current.id && t.seqs);
  return `<div class="prep-line ac-manage"><strong>${esc(current.name)}</strong>
    ${current.id ? `<button type="button" class="btn sm" data-manage-asset="${a.id}" data-manage-form="${current.id}">查看形态</button>` : ''}
    ${canEdit ? `<button type="button" class="btn sm" data-edit-form="${current.id}">${current.id ? '编辑形态' : '去创作'}</button>` : ''}
  </div>
  ${current.id && !current.images.length ? '<p class="ac-warning">此形态尚无参考图，请先为它配图。</p>' : ''}
  ${targeted.map(t => taskButton(a.id,t)).join('')}
  <div class="prep-slots">${current.slots.map(tile).join('')}</div>
  ${current.extras.length ? `<strong>补充参考 · ${current.extras.length}</strong>
    <div class="prep-slots ac-extra">${current.extras.map(tile).join('')}</div>` : ''}`;
}

async function populateReferences(pane, a, options, scope, state = {}) {
  const id = a.id;
  const affected = Promise.allSettled([
    api.assetShots(id, options),
    a.ref_shot_count && store.can('job:read') ? api.assetImpact(id, options) : null,
  ]);
  const [forms] = await Promise.allSettled([a.library_forms ?? api.assetVariants(id, options)]);
  const active = () => !options.signal.aborted && pane.isConnected && scope === preparationScope();
  if (!active()) return;
  const data = a.readiness && a.library_forms ? a.readiness : assetReadiness({ ...a, library_forms: forms.value });
  const body = pane.querySelector('[data-inspect-body]');
  const views = [data.base, ...data.forms];
  body.innerHTML = `<div class="prep-line ac-toolbar">
    <button type="button" data-open-refs class="btn sm">资产详情</button>
    ${canChangeAsset(a) && forms.status === 'fulfilled' ? `<button type="button" class="btn sm"
      data-manage-asset="${id}" data-manage-form="new">＋ 新建形态</button>` : ''}
    </div>
    <div data-usage>正在核对引用范围…</div>
    ${forms.status === 'rejected' ? '<p role="alert">形态读取失败，请重新打开。</p>' : ''}
    <div class="ac-forms" role="group" aria-label="切换参考图形态">
      ${views.map(v => `<button type="button" class="btn sm" data-switch-form="${v.id}">
        ${esc(v.name)} <span>${v.images.length} 图</span></button>`).join('')}
    </div><div data-active-form></div>`;
  const render = value => {
    state.form = views.some(v => v.id === value) ? value : 0;
    body.querySelectorAll('[data-switch-form]').forEach(b =>
      b.setAttribute('aria-pressed', String(Number(b.dataset.switchForm) === state.form)));
    body.querySelector('[data-active-form]').innerHTML = formReferenceContent(a, data, state.form);
  };
  render(state.form);
  body.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || scope !== preparationScope()) return;
    if (b.hasAttribute('data-switch-form')) return render(Number(b.dataset.switchForm));
    if (b.dataset.editForm) {
      gotoEntry({module:'assets', sub:1, studioTarget:{assetId:id, variantId:Number(b.dataset.editForm) || null}});
    } else if (b.dataset.image) {
      const image = data.images.find(i => i.id === Number(b.dataset.form) && frameUrl(i.path) === b.dataset.image);
      if (image) openImageGallery(a.name, data.images, image, options.signal);
    } else if (b.hasAttribute('data-slot')) {
      gotoEntry({module:'assets', sub:0, asset_id:id, onEnter:() =>
        setAssetGapTarget(id, b.dataset.slot, Number(b.dataset.form) || null)});
    } else if (b.hasAttribute('data-open-refs')) {
      gotoEntry({ module:'assets', sub:0, asset_id:id });
    } else if (b.dataset.gapAsset || b.dataset.manageAsset) followTask(b);
  }, options);
  const [usage, impact] = await affected;
  if (!active() || !body.isConnected) return;
  body.querySelector('[data-usage]').innerHTML = affectedShots(usage.value || [], usage.reason, impact.value)
    + (impact.status === 'rejected' ? '<p role="alert">镜头签字状态未能读取。</p>' : '');
}

export function studioReferences(asset) {
  return asset ? '<details class="card prep-studio mb-card" data-studio-refs="'+asset.id+'">'
    + '<summary>对照基础图、形态图与受影响镜头</summary>'
    + '<div class="card-body" data-inspect-body role="status"></div></details>' : '';
}

export function mountStudioReferences(root, signal) {
  const pane = root.querySelector('[data-studio-refs]');
  if (!pane) return;
  const id = Number(pane.dataset.studioRefs), scope = preparationScope();
  let read;
  signal.addEventListener('abort', () => read?.abort(), {once:true});
  pane.addEventListener('toggle', async () => {
    read?.abort();
    if (!pane.open || signal.aborted || scope !== preparationScope()) return;
    read = new AbortController();
    const options = {signal:read.signal};
    const body = pane.querySelector('[data-inspect-body]');
    body.textContent = '读取参考图与引用…';
    try {
      const asset = await api.asset(id, options);
      if (!options.signal.aborted && scope === preparationScope()) await populateReferences(pane, asset, options, scope);
    } catch {
      if (!options.signal.aborted) body.textContent = '读取失败，请收起后重试。';
    }
  }, {signal});
}

export function mountAssetInspector(root, list, signal) {
  const pane = root.querySelector('[data-asset-pane]');
  if (!pane) return;
  const state = localPosition('assets');
  const scope = preparationScope();
  const assets = new Map(list.map(a => [a.id, a]));
  let read, trigger;
  const close = () => {
    read?.abort();
    state.inspect = null;
    state.form = 0;
    pane.hidden = true;
    pane.replaceChildren();
    root.querySelectorAll('[data-inspect-asset]').forEach(b => b.setAttribute('aria-expanded', 'false'));
  };
  async function show(id) {
    const a = assets.get(id);
    if (!a || signal.aborted || scope !== preparationScope()) return;
    const restoreForm = state.inspect === id ? state.form : 0;
    close();
    state.inspect = id;
    state.form = restoreForm;
    trigger = root.querySelector('[data-inspect-asset="' + id + '"]');
    trigger?.setAttribute('aria-expanded', 'true');
    pane.hidden = false;
    pane.innerHTML = `<div class="prep-line"><h2>${esc(a.name)}</h2><button type="button" class="btn sm" data-pane-close>收起</button></div>
      <p class="hint ac-description">${esc(a.consistency_prompt || a.summary || '待补设定')}</p>
      <div data-inspect-body role="status">读取形态与引用…</div>`;
    read = new AbortController();
    const options = { signal: read.signal };
    pane.scrollTop = 0;
    if (pane.getBoundingClientRect().bottom < 0 || pane.getBoundingClientRect().top > innerHeight) {
      pane.scrollIntoView({ block:'nearest' });
    }
    await populateReferences(pane, a, options, scope, state);
  }
  signal.addEventListener('abort', () => read?.abort(), { once: true });
  root.addEventListener('click', event => {
    const b = event.target.closest('[data-inspect-asset], [data-pane-close]');
    if (!b || signal.aborted || scope !== preparationScope()) return;
    if (b.dataset.inspectAsset) {
      if (state.inspect === Number(b.dataset.inspectAsset)) close();
      else void show(Number(b.dataset.inspectAsset));
    } else if (b.hasAttribute('data-pane-close')) {
      close();
      trigger?.focus({ preventScroll: true });
    }
  }, { signal });
  const restore = () => {
    if (!state.inspect) return;
    trigger = root.querySelector('[data-inspect-asset="' + state.inspect + '"]');
    if (!trigger) close();
    else if (pane.hidden) void show(state.inspect);
    else trigger.setAttribute('aria-expanded','true');
  };
  pane.addEventListener('results', restore);
  restore();
}
