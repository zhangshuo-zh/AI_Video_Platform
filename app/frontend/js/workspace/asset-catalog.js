/** 同一张资产卡在网格里按图找人，在清单里按用途核对。 */
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { mediaThumb } from '../ui/collection.js';
import { frameUrl } from '../ui/media-url.js';
import { openImageGallery } from '../ui/image-gallery.js';
import { canChangeAsset } from '../views/asset-readiness.js';
import { sourceButton } from '../views/asset-sources.js';
import { taskButton } from './asset-tasks.js';
import { progressTrack } from './stage-progress.js';

function artwork(a, list, batch, icon) {
  const { images } = a.readiness;
  const show = images.slice(0, list || a.kind === 'scene' ? 1 : 3);
  return `<div class="ac-art is-${esc(a.kind)}" data-tiles="${show.length}">
    ${show.length ? show.map((image, index) => {
      const label = esc(image.name + ' · ' + image.label);
      const thumb = mediaThumb(frameUrl(image.path, true), image.label, '路径不可用', frameUrl(image.path));
      return batch ? `<span>${thumb}</span>` : `<button data-art="${index}" type="button"
        aria-label="浏览${esc(a.name)} · ${label}" title="${label}">${thumb}</button>`;
    }).join('') : `<div class="ac-empty">${icon}<span>暂无参考图</span></div>`}
    ${images.length ? `<small>${images[0].id ? esc(images[0].name) + ' · ' : ''}${images.length} 图</small>` : ''}
  </div>`;
}

export function catalogCard(a, { list, batch, checked, icon }) {
  const g = a.readiness;
  const canEdit = canChangeAsset(a);
  const label = esc(a.name);
  const summary = esc(a.summary || a.aliases.join('、') || a.tags.join(' · ') || '暂未填写简介');
  const formLabel = !a.library_forms ? '形态待核对' : g.forms.length ? g.forms.length + ' 个形态' : '基础设定';
  const top = g.tasks.slice(0, Math.max(1, Math.min(2, g.requested.length)));
  const extra = g.tasks.length - top.length;
  const tasks = batch
    ? `<span>${g.tasks.length ? g.tasks.length + ' 项待补图' : a.partial ? '待核对' : '参考已齐'}</span>`
    : top.map(t => taskButton(a.id,t)).join('') +
      (extra ? `<button type="button" class="ac-more" data-more-tasks="${a.id}">另有 ${extra} 项</button>` : '');
  return `<article class="ac-item ${list ? 'asset-row' : 'asset-card'}${checked ? ' is-selected' : ''}" data-open="${a.id}">
    ${batch ? `<label class="asset-select-box"><input type="checkbox" data-select-asset="${a.id}"
      ${checked ? 'checked' : ''} aria-label="选择 ${label}"></label>` : ''}
    ${artwork(a, list, batch, icon)}
    <div class="ac-body">
      <div class="ac-name"><button type="button" class="asset-title" data-open="${a.id}" title="${label}">${label}</button>
        <small>${a.project_id === null ? '全局 · ' : ''}${esc(a.kind_label)}</small>
      </div><p title="${summary}">${summary}</p>
      <div class="ac-state">
        <span>基础图 ${g.filled}/${g.total}</span><span>${formLabel}</span>
        ${progressTrack({done:g.filled, total:g.total})}
      </div>
      <div class="ac-issues">${tasks}
        ${g.noPrompt ? '<span>缺提示词</span>' : ''}
        ${!g.incomplete && !batch ? (a.partial ? '<span>部分信息待核对</span>' : '<span class="ac-ok">参考和提示词已齐</span>') : ''}
        ${a.kind === 'prop' && !g.useState && !g.requested.some(t => t.purpose === '展开状态')
          ? '<small>使用状态可选</small>' : ''}
      </div>
    </div>
    <footer class="asset-foot"><span class="t-dim">关联 ${a.ref_shot_count} 镜</span>
      ${batch ? (!canEdit || a.ref_shot_count ? '<small>删除受保护</small>' : '') : `
      ${sourceButton(a)}
      <button class="btn xs" type="button" data-inspect-asset="${a.id}"
        aria-expanded="false" aria-controls="asset-inspector">参考与形态</button>
      ${a.project_id===store.currentId && store.can('system:config') ? `<button type="button" class="btn xs" data-train-asset="${a.id}">训练 LoRA</button>`:''}
      ${canEdit ? `<button type="button" class="btn xs" data-studio="${a.id}">去创作</button>` : ''}`}
    </footer>
  </article>`;
}

export function bindCatalog(root, items, signal) {
  const grid = root.querySelector('#asset-grid-box');
  grid?.addEventListener('click', e => {
    const button = e.target.closest('[data-art]');
    if (!button) return;
    const id = Number(button.closest('.ac-item').dataset.open);
    const a = items.find(item => item.id === id);
    if (!a) return;
    const { images } = a.readiness;
    openImageGallery(a.name, images, images[Number(button.dataset.art)], signal);
  }, { signal });
  grid?.addEventListener('error', e => {
    const cell = e.target.closest('.ac-art button, .ac-art span');
    if (cell) cell.textContent = '预览不可用';
  }, {capture:true, signal});
}
