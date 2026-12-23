/** 文稿、分镜和编辑弹窗共用图库。仅显式选择时把参考图交给宿主，浏览不改变引用。 */
import { escapeHtml as esc } from '../util.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { assetReadiness } from '../views/asset-readiness.js';
import { frameUrl } from './media-url.js';
import { mediaThumb, observeSearch, pageSlice, pagination } from './collection.js';
import { openImageGallery } from './image-gallery.js';

export function referenceLibrary(host, { signal, context, visit, choose }) {
  if (!host) return;
  host.classList.add('ref-library');
  host.innerHTML = `<div data-lib-filters>
    <input class="ctl sm" type="search" placeholder="搜名称、别名或形态" aria-label="查找参考图">
    <div class="prep-line" role="group" aria-label="参考图范围">
      ${Object.entries({ all:'全部', related:context, ...ASSET_KIND_LABELS }).map(([key,name]) =>
        `<button type="button" class="btn xs" data-lib-filter="${key}">${name}</button>`).join('')}
    </div></div>
    <div data-lib-content>读取资产中…</div>`;
  const q = key => host.querySelector(key);
  const list = q('[data-lib-content]');
  const input = q('input');
  const page = {};
  let assets, related, variants, data, selected, kind = 'all', term = '';
  const label = a => ASSET_KIND_LABELS[a.kind] || '资产';
  const formFor = a => a.library_forms?.find(f => variants.has(f.id));
  function paint() {
    selected = data = null;
    q('[data-lib-filters]').hidden = false;
    host.querySelectorAll('[data-lib-filter]').forEach(b => b.setAttribute('aria-pressed', String(kind === b.dataset.libFilter)));
    if (!assets) return;
    const filtered = assets.filter(a => (kind === 'all' || (kind === 'related' ? related.has(a.id) : kind === a.kind))
      && (!term || [a.name, ...(a.aliases || []), ...(a.library_forms || []).map(f => f.name)]
        .some(value => String(value).toLowerCase().includes(term))));
    const slice = pageSlice(filtered, page, 24);
    list.innerHTML = `<p class="hint" role="status">${filtered.length ? filtered.length + ' 项' +
      (kind === 'all' && related.size ? ' · ' + context + '优先' : '') : '暂无匹配资产'}</p>
      <div class="lib-grid">${slice.items.map(a => {
        const {images} = assetReadiness(a);
        const first = images.find(img => img.id === formFor(a)?.id) || images[0];
        return `<button type="button" data-lib-asset="${a.id}">
          ${mediaThumb(frameUrl(first?.path,true), '', '<span>暂无图</span>')}
          <strong>${esc(a.name)}</strong>
          <small>${related.has(a.id) ? esc(context) : label(a)} · ${images.length} 图</small></button>`;
      }).join('')}</div>${pagination(slice)}`;
  }

  function show(id, formId) {
    const a = assets?.find(a => a.id === id);
    if (!a) return;
    selected = a;
    data = assetReadiness(a);
    const forms = [data.base, ...data.forms];
    const focus = formId ?? formFor(a)?.id ?? (term && data.forms.find(f => f.name.toLowerCase().includes(term))?.id);
    const form = forms.find(f => f.id === focus) || data.base;
    q('[data-lib-filters]').hidden = true;
    list.innerHTML = `<div class="prep-line">
        <button type="button" class="btn sm" data-lib-back>← 图库</button>
        <strong>${esc(a.name)}</strong>
        ${visit ? '<button type="button" class="btn xs" data-lib-visit>资产详情 ↗</button>' : ''}
      </div>
      <p class="hint">${label(a)} · ${a.project_id == null ? '全局' : '项目'} · 共 ${data.images.length} 张</p>
      <div class="prep-line" role="group" aria-label="参考形态">${forms.map(f =>
        `<button type="button" class="btn sm" data-lib-form="${f.id}" aria-pressed="${f.id === form.id}">${esc(f.name)} · ${f.images.length}</button>`).join('')}</div>
      ${form.images.length ? `<div class="lib-grid lib-images">${form.images.map(img =>
        `${choose ? '<div class="lib-choice">' : ''}<button type="button" data-lib-image="${data.images.indexOf(img)}" ${frameUrl(img.path) ? '' : 'disabled'}>
          ${mediaThumb(frameUrl(img.path,true),img.label,'路径不可用')}<small>${esc(img.label)}</small></button>
          ${choose ? `<button type="button" class="btn xs" data-lib-choose="${data.images.indexOf(img)}" ${frameUrl(img.path) ? '' : 'disabled'}>选用此图</button></div>` : ''}`).join('')}</div>`
        : '<p class="hint" role="status">此形态还没有参考图。</p>'}
      ${a.summary ? `<p class="lib-note">${esc(a.summary)}</p>` : ''}`;
    list.scrollTop = 0;
    q('[data-lib-form][aria-pressed=true]')?.focus({ preventScroll:true });
  }
  observeSearch(input, value => { term = value.toLowerCase().trim(); page.page = 1; paint(); });
  host.addEventListener('click', e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const d = btn.dataset;
    if ('libChoose' in d) choose?.(data.images[Number(d.libChoose)], selected);
    if ('libImage' in d) openImageGallery(selected.name, data.images, data.images[Number(d.libImage)], signal);
    if ('libAsset' in d) show(Number(d.libAsset));
    if ('libForm' in d) show(selected.id, Number(d.libForm));
    if ('libVisit' in d) visit?.(selected.id);
    if ('libBack' in d) {
      const id = selected.id;
      paint();
      (q(`[data-lib-asset="${id}"]`) || input).focus();
    }
    if ('libFilter' in d || 'prepPage' in d) {
      kind = d.libFilter || kind;
      page.page = Number(d.prepPage || 1);
      paint();
      list.scrollTop = 0;
    }
  });
  return {
    show,
    update(rows, ids = [], formIds = [], reset = false) {
      related = new Set(ids);
      variants = new Set(formIds);
      assets = rows?.slice().sort((a,b) => Number(related.has(b.id)) - Number(related.has(a.id)));
      if (reset) {
        input.value = term = '';
        page.page = 1;
        selected = null;
        kind = related.size ? 'related' : 'all';
      }
      if (!assets) {
        list.textContent = '资产清单读取失败，请刷新后重试。';
        return;
      }
      // 输入触发的命中变化不打断正在核对的图。
      if (!selected && !host.hidden) paint();
    },
    reveal() { if (!selected && assets) paint(); },
  };
}
