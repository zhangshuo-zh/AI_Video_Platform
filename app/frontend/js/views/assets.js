import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { compareCovers, comparisonItems } from '../cut-compare.js';
import { mountAssetInspector } from '../workspace/asset-inspector.js';
import { mediaThumb, modeSwitch, bindModes, scopeHint, observeSearch, pageSlice, pagination, retainVisible } from '../ui/collection.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import { bindSubChips, confirmDanger, escapeHtml, run, subChipRow, withBusy } from '../util.js';
import { getParam } from '../navstate.js';
import { currentViewId, openDetail } from '../router.js';
import { gotoEntry } from '../goto.js';
import { lazyModule } from '../lazy-module.js';
import { setNewAssetKind } from './asset-entry.js';
import { openImageGallery } from '../ui/image-gallery.js';
import { frameUrl } from '../ui/media-url.js';
import { openSources, sourceButton } from './asset-sources.js';
import { groupRequirements, assetReadiness, removableAssets } from './asset-readiness.js';
import { catalogCard, bindCatalog } from '../workspace/asset-catalog.js';
import { followTask, showChecklist } from '../workspace/asset-tasks.js';
import { WS_LABELS, bindWorkerChip, setWsIndex, workerChip, wsIndex } from './asset-workspaces.js';
import { extractVisit, mountExtractReturn } from './extract-links.js';

const detail = lazyModule(new URL('./asset-detail.js', import.meta.url));
const studio = lazyModule(new URL('./asset-studio.js', import.meta.url));
const triage = lazyModule(new URL('./asset-triage.js', import.meta.url));
const assetPreparation = lazyModule(new URL('./asset-preparation.js', import.meta.url));
const batchDraw = lazyModule(new URL('./asset-batch-draw.js', import.meta.url));
const characterQa = lazyModule(new URL('./asset-character-qa.js', import.meta.url));

/**
 * 资产中心：角色／场景／道具的东家，也是三个工作区的调度者。
 *
 * 二级导航（`getSub('assets')`）从 v0.98 起表示**工作区**（资产库／资产创作／文本提取），
 * 不再是类型；类型降为资产库页内的 chip。理由与创作中心、产线中心一样：
 * 侧栏高亮和页面看到的必须是同一个值，而"按类型筛"是一个查询条件，不是一层去处。
 *
 * 这一页同时是详情的入口：地址带 `a<id>` 时（#assets/0/a57）把渲染与绑事件
 * 整个交给 asset-detail.js。分发放在这里而不是往路由注册表里再塞一个 id，
 * 因为"资产这一层的路由归谁"应该只有一个答案——侧栏高亮、二级标签、
 * 深链格式全都是它的私有细节，多一个注册 id 就多一处要和它们对齐的地方。
 */
const KINDS = [
  { code: '', label: '全部' },
  { code: 'character', label: '角色' },
  { code: 'scene', label: '场景' },
  { code: 'prop', label: '道具' },
];

const SCOPE_LABELS = { all: '全部', project: '本项目', global: '全局池' };
const COMPLETE_LABELS = {
  '': '全部',
  ready: '已完整',
  incomplete: '待完善',
  used_incomplete: '已引用待补',
  noimg: '缺图',
  illustrated: '有参考图',
  noprompt: '缺提示词',
  empty_form: '形态未配图',
  requested: '本集指定缺图',
};
const COMPLETE_TITLES = {
  used_incomplete: '已被分镜引用但缺图或缺提示词，需优先补齐',
};

// 筛选状态放模块级：切分类不清空搜索词（指令 §3.1-B 明写"保留搜索词与其他条件"），
// 批量操作后整页重画也要还在。和项目中心 v0.57 同一条纪律。
let batchProject = null;
let purpose = '';
let assetOwner = null;
let visiblePage = [];
let removedFromSelection = 0;
let batchSelectMode = false;
let filtersExpanded = false;
const selectedAssetIds = new Set();

const KIND_STORAGE_KEY = 'fv.assets.kind';
let kind = (() => {
  try {
    const saved = window.localStorage.getItem(KIND_STORAGE_KEY) || '';
    return ['character', 'scene', 'prop'].includes(saved) ? saved : '';
  } catch { return ''; }
})();
const saveKindFilter = (next) => {
  kind = ['character', 'scene', 'prop'].includes(next) ? next : '';
  try {
    if (kind) window.localStorage.setItem(KIND_STORAGE_KEY, kind);
    else window.localStorage.removeItem(KIND_STORAGE_KEY);
  } catch { /* ignore */ }
};
let keyword = '';
let tag = '';
let scope = 'all';
let complete = '';
let sortBy;
let checklistScope = '';
let viewMode;
let layoutOwner;
function preferredMode(items) {
  try {
    const saved = window.localStorage.getItem('fv.assets.view_mode');
    if (saved === 'grid' || saved === 'list') return saved;
  } catch { /* 允许 Safari 禁用持久化 */ }
  // 初次看小型图集时优先呈现封面。显式偏好永远优先，长清单保留原布局。
  const gallery = items.length && items.length <= 12 && items.some(coverOf) && matchMedia('(min-width:960px)').matches;
  return preparation() || gallery ? 'grid' : 'list';
}
let lastError = '';
let lastList = [];        // 本次渲染拿到的那一批资产：搜索只重画网格，不再回库

const kindCode = () => kind;

function gaps(a) {
  return a.readiness;
}

function gapHtml(a, g) {
  const jump = (purpose, text, variant = '') => `<button type="button" class="btn xs"
    data-gap-asset="${a.id}" data-gap-purpose="${escapeHtml(purpose)}" data-gap-variant="${variant}">${escapeHtml(text)}</button>`;
  return `<div class="asset-gap-list">
    ${g.missing.map((slot) => jump(slot.key, `缺${preparation() ? slot.label : slot.key}`)).join('')}
    ${g.requested.map((row) => jump(row.purpose, `分镜缺${row.variant_name ? `${row.variant_name} · ` : ''}${row.purpose}`, row.variant_id ?? '')).join('')}
  </div>`;
}

const normalize = s => s.normalize('NFKC').toLowerCase();
function searchText(a) {
  return normalize([a.name, ...a.tags, ...a.aliases, a.summary, a.consistency_prompt, a.consistency_prompt_en,
    ...a.readiness.forms.map(f => f.name), ...a.readiness.images.map(i => i.label)].join(' '));
}

function matches(a, terms) {
  if (kind && a.kind !== kind) return false;
  if (tag && !a.tags.includes(tag)) return false;
  if (!terms.every(term => a.searchText.includes(term))) return false;
  const g = gaps(a);
  if (preparation() && purpose && !g.missing.some(slot => slot.key === purpose)
      && !g.requested.some(slot => slot.purpose === purpose)) return false;
  if (complete === 'illustrated' && !g.images.length) return false;
  if (complete === 'ready' && (g.incomplete || a.partial)) return false;
  if (complete === 'incomplete' && !g.incomplete) return false;
  if (complete === 'used_incomplete' && !(a.ref_shot_count > 0 && g.incomplete)) return false;
  if (complete === 'noimg' && !g.noImg) return false;
  if (complete === 'noprompt' && !g.noPrompt) return false;
  if (complete === 'empty_form' && !g.emptyForms.length) return false;
  if (complete === 'requested' && !g.requested.length) return false;
  return true;
}

const COVER_PRIORITY = ['面部特写', '封面定妆', '全景定调', '正面全貌'];

function coverOf(a) {
  const imgs = a.ref_images || [];
  if (!imgs.length) return frameUrl(gaps(a).images[0]?.path);
  const purposes = a.image_purposes || {};
  for (const key of COVER_PRIORITY) {
    const hit = imgs.find((p) => purposes[p] === key);
    if (hit) return frameUrl(hit);
  }
  const nonSecondary = imgs.find((p) => !/^(背面|三视图|表情·)/.test(purposes[p] || ''));
  return frameUrl(nonSecondary || imgs[0]);
}

/** 类型占位图：没有参考图时卡片不能是一块死白。用线性图标而不是汉字（外观纪律）。 */
function kindIcon(kind) {
  const paths = {
    character: '<circle cx="12" cy="8" r="3.4"/><path d="M5.5 20c.6-3.8 3.3-5.8 6.5-5.8s5.9 2 6.5 5.8"/>',
    scene: '<path d="M3 17l5-6 3.5 4L15 11l6 6"/><rect x="3" y="4.5" width="18" height="15" rx="2"/>',
    prop: '<path d="M12 3.5l7 4.2v8.6l-7 4.2-7-4.2V7.7z"/><path d="M12 12l7-4.3M12 12v8.5M12 12L5 7.7"/>',
  };
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"
    stroke-linecap="round" aria-hidden="true">${paths[kind] || paths.prop}</svg>`;
}

function picture(a, cover, fallback) {
  if (!cover) return fallback;
  const thumb = mediaThumb(cover + '?thumb=true', a.name + ' 的封面', '', batchSelectMode ? '' : cover);
  if (batchSelectMode) return thumb;
  return `<button type="button" class="library-thumb" data-gallery="${a.id}"
    aria-label="预览${escapeHtml(a.name)}的 ${gaps(a).images.length} 张参考图" aria-haspopup="dialog">
    ${thumb}<span>${gaps(a).images.length} 图</span></button>`;
}

function assetViewMeta(a, { showGlobalChip = false } = {}) {
  const g = gaps(a);
  const isGlobal = a.project_id === null;
  const canStudio = store.can('asset:write') && (!isGlobal || store.isManager);
  const badge = batchSelectMode ? (!canStudio || a.ref_shot_count ? '<span class="chip amber">删除受保护</span>' : '') : g.noPrompt
    ? '<span class="chip amber">缺提示词</span>'
    : '<span class="chip green">已有提示词</span>';
  const cover = coverOf(a);
  const kindClass = ['character', 'scene', 'prop'].includes(a.kind) ? `is-${a.kind}` : '';
  const statText = `基础图 ${g.filled}/${g.total}${a.kind === 'prop'
    ? ` · 使用状态${g.useState ? '已有图' : '可选'}` : ''} · 关联 ${a.ref_shot_count} 镜`;
  const tagsHtml = `
    <span class="chip plain">${escapeHtml(a.kind_label || '')}</span>
    ${showGlobalChip && isGlobal ? '<span class="chip gray">全局</span>' : ''}
    ${(a.tags || []).slice(0, 3).map(t => batchSelectMode ? `<span class="chip">${escapeHtml(t)}</span>` :
      `<button type="button" data-library-tag="${escapeHtml(t)}" aria-pressed="${tag === t}" class="chip" title="按标签筛选">${escapeHtml(t)}</button>`).join('')}
    ${(a.tags || []).length > 3 ? `<span class="chip gray">＋${a.tags.length - 3}</span>` : ''}`;
  const sumText = a.summary || (a.aliases.length ? `别名 ${a.aliases.join('、')}` : '还没有简介');
  const inspect = batchSelectMode ? '' : sourceButton(a);
  return { isGlobal, canStudio, badge: badge + inspect, cover, kindClass, statText, tagsHtml, sumText, gapsHtml: batchSelectMode ? '' : gapHtml(a, g) };
}

function cardHtml(a) {
  const gallery = visiblePage.length <= 12 && !batchSelectMode;
  const g=gaps(a);
  const { isGlobal, canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml } = assetViewMeta(a);
  const checked = selectedAssetIds.has(a.id);
  return `
    <div class="asset-card${gallery ? ' cut-print' : ''}${batchSelectMode && checked ? ' is-selected' : ''}" data-open="${a.id}" title="${batchSelectMode ? '切换选择' : '打开'} ${escapeHtml(a.name)}">
      <div class="asset-cover ${kindClass}">
        ${batchSelectMode ? `<label class="asset-select-box" style="position:absolute;top:8px;left:8px;z-index:2;background:var(--photo-overlay);padding:3px 6px;border-radius:6px;cursor:pointer;display:flex;align-items:center;gap:4px"><input type="checkbox" data-select-asset="${a.id}"${checked ? ' checked' : ''} aria-label="选择 ${escapeHtml(a.name)}"></label>` : ''}
        ${!batchSelectMode && canStudio ? `<button type="button" class="asset-card-del" data-del-asset="${a.id}" data-asset-name="${escapeHtml(a.name)}" data-asset-imgs="${(a.ref_images || []).length}" title="删除资产「${escapeHtml(a.name)}」" aria-label="删除资产「${escapeHtml(a.name)}」"><svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg></button>` : ''}
        ${picture(a,cover,`<span class="asset-noimg">${kindIcon(a.kind)}</span>`)}
        ${isGlobal ? '<span class="asset-scope">全局</span>' : ''}
        ${gallery ? `<div class="cut-caption"><span class="cut-kind">${kindIcon(a.kind)}${escapeHtml(a.kind_label || '')}</span>
          <button class="asset-title" data-open="${a.id}">${escapeHtml(a.name)}</button></div>` : ''}
      </div>
      <div class="asset-body">
        ${gallery ? '' : `<button class="asset-title" data-open="${a.id}">${escapeHtml(a.name)}</button>`}
        <div class="asset-tags">${tagsHtml}</div>
        <p class="asset-sum">${escapeHtml(sumText)}</p>
        ${gapsHtml}
      </div>
      <div class="asset-foot">
        <span class="t-dim take-meta">${escapeHtml(statText)}</span>
        ${gallery && g.total ? `<progress class="cut-readiness" aria-label="基础图齐备数" max="${Number(g.total)}" value="${Number(g.filled)}"></progress>` : ''}
        <span class="asset-foot-right">
          ${badge}
          ${!batchSelectMode && canStudio ? `<button type="button" class="btn xs" data-studio="${a.id}" title="直达资产创作编辑提示词与生图">去创作</button>` : ''}
        </span>
      </div>
    </div>`;
}

function rowHtml(a) {
  const { canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml } = assetViewMeta(a, { showGlobalChip: true });
  const checked = selectedAssetIds.has(a.id);
  return `
    <div class="asset-row${batchSelectMode && checked ? ' is-selected' : ''}" data-open="${a.id}" title="${batchSelectMode ? '切换选择' : '打开'} ${escapeHtml(a.name)}">
      ${batchSelectMode ? `<label class="asset-select-box" style="display:flex;align-items:center;padding:0 6px;cursor:pointer"><input type="checkbox" data-select-asset="${a.id}"${checked ? ' checked' : ''} aria-label="选择 ${escapeHtml(a.name)}"></label>` : ''}
      <div class="asset-row-thumb ${kindClass}">
        ${picture(a,cover,`<span class="asset-noimg">${kindIcon(a.kind)}</span>`)}
      </div>
      <div class="asset-row-main">
        <div class="asset-row-top">
          <button class="asset-title" data-open="${a.id}">${escapeHtml(a.name)}</button>
          <div class="asset-tags">${tagsHtml}</div>
        </div>
        <p class="asset-row-sum">${escapeHtml(sumText)}</p>
        ${gapsHtml}
      </div>
      <div class="asset-row-meta">
        <span class="t-dim asset-row-stat">${escapeHtml(statText)}</span>
        ${badge}
        ${!batchSelectMode && canStudio ? `<button type="button" class="btn xs" data-studio="${a.id}" title="直达资产创作编辑提示词与生图">去创作</button>` : ''}
        ${!batchSelectMode && canStudio ? `<button type="button" class="btn xs danger asset-row-del" data-del-asset="${a.id}" data-asset-name="${escapeHtml(a.name)}" data-asset-imgs="${(a.ref_images || []).length}" title="删除资产「${escapeHtml(a.name)}」" aria-label="删除资产「${escapeHtml(a.name)}」">删除</button>` : ''}
      </div>
    </div>`;
}

/**
 * 网格与空态/错误态那一段。抽出来是因为搜索要**只重画这一段**：
 * 原来每敲一个字都发一次 app:refresh，整页重渲染不但白打一次接口，
 * 还会把焦点从搜索框上摘走——实际效果是一次只能输入一个字。
 * 分镜弹窗的资产筛选（writing.js 的 `paintPicker`）早就是这个写法，这里跟上。
 */
function gridHtml(shown, total, filtering, canWrite) {
  const state = localPosition('assets');
  const query = JSON.stringify([keyword, tag, complete, scope, kind, purpose, sortBy]);
  if (query !== state.query) { state.page = 1; state.query = query; }
  const result = pageSlice(shown, state, preparation() ? 48 : Math.max(shown.length, 1));
  visiblePage = result.items;
  const before = selectedAssetIds.size;
  retainVisible(selectedAssetIds, visiblePage.map(a => a.id));
  removedFromSelection = before - selectedAssetIds.size;
  if (lastError) {
    return `<div class="empty err" role="status">
      <div class="empty-t">暂时读不到资产</div>
      <p>${escapeHtml(lastError)}</p>
      <p><button class="btn" data-retry>重试</button></p></div>`;
  }
  if (shown.length) {
    if (preparation()) {
      const list = viewMode === 'list';
      return pagination(result) + `<div class="asset-${viewMode}">${visiblePage.map(a => catalogCard(a, {
        list, batch: batchSelectMode, checked: selectedAssetIds.has(a.id), icon: kindIcon(a.kind),
      })).join('')}</div>`;
    }
    return pagination(result) + (viewMode === 'list'
      ? `<div class="asset-list">${visiblePage.map(rowHtml).join('')}</div>`
      : `<div class="asset-grid">${visiblePage.map(cardHtml).join('')}</div>`);
  }
  return `<div class="empty" style="padding:30px 20px">
          <div class="empty-t">${filtering ? '没有符合筛选条件的资产' : '还没有资产'}</div>
          <p>${filtering ? '换个关键词，或把类型／范围／状态调回全部。'
              : (canWrite ? '选择「新建资产」登记角色或场景，也可以在创作中心从正文提取候选资产。'
                          : '项目成员添加资产后，你就可以在这里查看。')}</p>
          ${filtering ? '<p><button class="btn ghost" data-clear>清除筛选</button></p>' : ''}
        </div>`;
}

function refresh() { window.dispatchEvent(new CustomEvent('app:refresh')); }

// 重画后只绑定本次新建的空态或错误态节点，清除与顶部筛选栏走同一入口。
function bindGridHelp(root) {
  root.querySelector('#asset-grid-box [data-retry]')?.addEventListener('click', refresh);
  root.querySelector('#asset-grid-box [data-clear]')?.addEventListener('click', () => {
    root.querySelector('[data-clear-inline]')?.click();
  });
}

function activeFiltersHtml() {
  const parts = [];
  function add(key,label) {
    parts.push(`<button class="btn xs" type="button" data-remove-filter="${key}"
      aria-label="移除${escapeHtml(label)}"><span>${escapeHtml(label)}</span> ×</button>`);
  }
  if (kind) add('kind',KINDS.find(k => k.code === kind).label);
  if (scope !== 'all') add('scope',SCOPE_LABELS[scope]);
  if (preparation() && purpose) add('purpose','缺少用途 ' + purpose);
  if (complete) add('complete',COMPLETE_LABELS[complete]);
  if (tag) add('tag','标签 · ' + tag);
  if (keyword.trim()) add('keyword','搜索 · ' + keyword.trim());
  if (!parts.length) return '';
  return `<div class="asset-active-filters" id="asset-active-filters">
    ${parts.join('')}
    <button type="button" class="btn xs ghost" data-clear-inline>清除筛选</button>
  </div>`;
}

function paintGrid(root, list) {
  const shown = sortShown(list);
  const box = root.querySelector('#asset-grid-box');
  const canWrite = store.can('asset:write');
  const filtering = Boolean(keyword.trim() || tag || complete || purpose || kindCode() || scope !== 'all');
  if (box) box.innerHTML = gridHtml(shown, list.length, filtering, canWrite);
  const count = root.querySelector('#asset-count');
  if (count) count.textContent = lastError ? "统计未就绪" : `${shown.length} / ${list.length} 条`;
  const activeHost = root.querySelector('#asset-active-host');
  if (activeHost) activeHost.innerHTML = activeFiltersHtml();
  bindCards(root);
  bindGridHelp(root);
  syncBatchBar(root);
  root.querySelector('[data-asset-pane]')?.dispatchEvent(new Event('results'));
}

function syncBatchBar(root) {
  const bar = root.querySelector('#asset-batch-bar');
  if (!bar) return;
  bar.hidden = !batchSelectMode;
  const delBtn = root.querySelector('#asset-batch-delete-btn');
  const countEl = root.querySelector('#asset-batch-selected-count');
  const n = selectedAssetIds.size;
  const chosen = visiblePage.filter(a => selectedAssetIds.has(a.id));
  const pair = root.querySelector('#asset-pair');
  const pictured = chosen.filter(coverOf).length;
  if (pair) {
    pair.disabled = n !== 2 || pictured !== 2;
    pair.textContent = pair.disabled ? '对照所选 · 选两项有图资产' : '对照所选';
  }
  if (countEl) countEl.textContent = n ? `已选 ${n} 项` : '已选 0 项 · 请先勾选资产';
  if (countEl && removedFromSelection) countEl.textContent += ` · 已取消 ${removedFromSelection} 项勾选`;
  removedFromSelection = 0;
  if (delBtn) {
    const allowed = removableAssets(chosen).length;
    delBtn.disabled = !allowed || allowed > 200 || delBtn.getAttribute('aria-busy') === 'true';
    if (countEl && allowed > 200) countEl.textContent += ' · 一次最多删除 200 项';
    delBtn.textContent = allowed ? `删除所选 (${allowed})` : '删除所选';
    const review = root.querySelector('#asset-checklist');
    if (review) review.disabled = !n;
    if (countEl && allowed !== n) countEl.textContent += ` · ${n - allowed} 项受保护`;
  }
  const toggleBtn = root.querySelector('#asset-batch-toggle');
  if (toggleBtn) {
    toggleBtn.classList.toggle('primary', batchSelectMode);
    toggleBtn.setAttribute('aria-pressed', String(batchSelectMode));
    toggleBtn.textContent = batchSelectMode ? '退出批量' : '批量管理';
  }
}

function sortShown(list) {
  function urgency(a) {
    const g = gaps(a);
    return g.requested.length ? 3 : g.incomplete ? (a.ref_shot_count ? 2 : 1) : 0;
  }
  const terms = normalize(keyword).trim().split(/\s+/u).filter(Boolean);
  return list.filter(a => matches(a,terms)).sort((x, y) => {
    if (sortBy === 'name') return x.name.localeCompare(y.name, 'zh');
    if (sortBy === 'illustrated') {
      const order = Number(!!gaps(y).images.length) - Number(!!gaps(x).images.length);
      if (order) return order;
    }
    if (sortBy === 'priority' && urgency(x) !== urgency(y)) return urgency(y) - urgency(x);
    return (y.updated_at || '').localeCompare(x.updated_at || '') || y.id - x.id;
  });
}

/** 卡片点开的绑定。网格重画后要再来一次，所以单独一条。 */
function bindCards(root) {
  const compare = root.querySelector('#cut-compare');
  if (compare) compare.hidden = batchSelectMode || Boolean(lastError) ||
    (visiblePage.filter(coverOf).length < 2 && comparisonItems(visiblePage,coverOf).length < 2);
  root.querySelectorAll('[data-train-asset]').forEach(btn=>btn.onclick=e=>{
    e.stopPropagation();
    gotoEntry({module:'models',sub:4,param:Number(btn.dataset.trainAsset)});
  });
  root.querySelectorAll('#asset-grid-box [data-gap-asset], #asset-grid-box [data-manage-asset]').forEach(btn => {
    btn.addEventListener('click', () => followTask(btn));
  });
  root.querySelectorAll('[data-studio]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      gotoEntry({ module: 'assets', sub: 1, studioTarget: { assetId: Number(btn.dataset.studio), tab:'looks' } });
    });
  });
  root.querySelectorAll('[data-del-asset]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const aid = Number(btn.dataset.delAsset);
      const name = btn.dataset.assetName || `#${aid}`;
      const imgCount = Number(btn.dataset.assetImgs || 0);
      const go = await confirmDanger({
        title: `删除资产「${name}」`,
        okText: '确认删除',
        body: `<p>确定要删除资产「<b>${escapeHtml(name)}</b>」${imgCount ? `及其 <b>${imgCount}</b> 张参考图` : ''}吗？此操作不可撤销。</p><p class="t-dim">若该资产正被分镜引用，系统会自动拦截并提示对应镜头。</p>`,
      });
      if (!go || !btn.isConnected || !store.can('asset:write') || store.switchingProject || batchSelectMode) return;
      const ok = await run('删除资产', () => api.deleteAsset(aid), { btn });
      if (!ok || !btn.isConnected) return;
      selectedAssetIds.delete(aid);
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: `已删除「${name}」`, kind: 'ok' } }));
      window.dispatchEvent(new CustomEvent('app:refresh'));
    });
  });
  root.querySelectorAll('[data-select-asset]').forEach((chk) => {
    chk.addEventListener('click', (e) => e.stopPropagation());
    chk.addEventListener('change', () => {
      const aid = Number(chk.dataset.selectAsset);
      if (chk.checked) selectedAssetIds.add(aid);
      else selectedAssetIds.delete(aid);
      chk.closest('[data-open]')?.classList.toggle('is-selected', chk.checked);
      syncBatchBar(root);
    });
  });
  root.querySelectorAll('[data-open]').forEach((el) => {
    el.addEventListener('click', (e) => {
      if (e.target.closest('button, input, label') && e.target !== el) return;
      if (batchSelectMode) {
        const aid = Number(el.dataset.open);
        const card = el.closest('.asset-card, .asset-row');
        const chk = card?.querySelector('[data-select-asset]');
        const next = !selectedAssetIds.has(aid);
        if (next) selectedAssetIds.add(aid);
        else selectedAssetIds.delete(aid);
        if (chk) chk.checked = next;
        card?.classList.toggle('is-selected', next);
        syncBatchBar(root);
        return;
      }
      const id = Number(el.dataset.open);
      if (getParam('assets') !== id) openDetail('assets', id);
    });
  });

}

function pageModule(detailId) {
  if (detailId) return detail;
  if (wsIndex() === 1) return studio;
  if (wsIndex() === 2) return triage;
  return null;
}

function bindTools(root, signal, refresh) {
  const project = store.current;
  const projectId = project.id;
  const isCurrent = () => !signal?.aborted && store.currentId === projectId
    && currentViewId() === 'assets' && !getParam('assets') && wsIndex() === 0;
  let opening = false;
  let dialog;
  function bind(selector, feature, open) {
    const btn = root.querySelector(selector);
    btn?.addEventListener('click', async () => {
      if (opening || dialog?.isConnected || !isCurrent()) return;
      opening = true;
      try {
        await withBusy(btn, '加载中…', async () => {
          const mod = await feature.load();
          if (isCurrent() && btn.isConnected) dialog = await open(mod);
        });
      } catch {
        if (isCurrent()) window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { kind: 'err', text: '工具加载失败，请检查连接后再次点击重试。' },
        }));
      } finally {
        opening = false;
      }
    });
  }
  bind('#asset-preparation', assetPreparation, (mod) => mod.openAssetPreparation({ signal }));
  bind('#btn-batch-draw', batchDraw, (mod) => mod.openBatchDrawDialog({
    projectId, project, signal, isCurrent, onComplete: () => { if (isCurrent()) refresh(); },
  }));
  bind('#btn-character-qa', characterQa, (mod) => mod.openCharacterQaDialog({ projectId, signal }));
}

export default {
  async render({ signal } = {}) {
    const detailId = getParam('assets');
    const fromExtract = extractVisit(signal);
    const page = pageModule(detailId);
    if (page) {
      let mod;
      try {
        mod = await page.load();
      } catch {
        if (signal?.aborted) return '';
        return `<section class="view on">
          <div class="page-head"><h1>${detailId ? '资产详情' : '资产中心'}</h1></div>
          <div class="card"><div class="empty">
            <div class="empty-t" role="alert">页面加载失败，请检查连接后重试。</div>
            <p><button class="btn primary" data-asset-module-retry>重试</button>
              <button class="btn" data-asset-library>返回资产库</button></p>
          </div></div></section>`;
      }
      if (signal?.aborted) return '';
      return detailId ? mod.renderDetail(detailId, { signal, fromExtract }) : mod.default.render({ signal });
    }

    const project = store.current;
    if (!project) {
      return `<section class="view on">
        <div class="page-head"><h1>资产中心</h1><p>角色／场景／道具与它们的定妆图、一致性提示词</p></div>
        <div class="card"><div class="empty">
          <div class="empty-t">还没有选择项目</div>
          <p>资产要么属于某个项目，要么在全局资产池里。先选一个项目再往下看。</p>
          <p><button class="btn primary" id="assets-topick">去项目中心选</button></p>
        </div></div></section>`;
    }


    sortBy ??= preparation() ? 'illustrated' : 'updated';

    if (complete === 'requested' && !(store.currentEpisodeId && store.can('doc:read'))) complete = '';
    const episodeId = store.currentEpisodeId;
    if (!preparation() && ['requested','empty_form'].includes(complete)) complete = '';
    if (assetOwner !== preparationScope()) {
      if (assetOwner !== null) { keyword = ''; tag = ''; complete = ''; purpose = ''; scope = 'all'; }
      assetOwner = preparationScope();
      filtersExpanded = false;
      batchSelectMode = false;
      selectedAssetIds.clear();
      purpose = '';
    }
    const [assetResult, needsResult] = await Promise.allSettled([
      api.assets(project.id, undefined, scope, { signal, includeForms:true }),
      episodeId && store.can('doc:read') ? api.assetPreparation(episodeId, { signal }) : Promise.resolve(null),
    ]);
    if (signal?.aborted || store.currentId !== project.id) return '';
    if (batchProject !== project.id || !store.can('asset:write')) {
      batchProject = project.id;
      batchSelectMode = false;
      selectedAssetIds.clear();
    }
    lastError = assetResult.status === 'rejected' ? (assetResult.reason?.message || '未知错误') : '';
    const needs = needsResult.status === 'fulfilled' ? needsResult.value : null;
    const byAsset = groupRequirements(needs);
    const desktop = preparation();
    const partial = needsResult.status === 'rejected';
    const list = assetResult.status === 'fulfilled' ? assetResult.value.map(raw => {
      const asset = { ...raw, missingPurposes: [...(byAsset.get(raw.id)?.values() || [])],
        partial: partial || !Array.isArray(raw.library_forms) };
      asset.readiness = assetReadiness(asset);
      asset.searchText = searchText(asset);
      return asset;
    }) : [];
    if (!lastError && (!viewMode || layoutOwner!==project.id)) { viewMode = preferredMode(list); layoutOwner=project.id; }
    if (!viewMode) viewMode = preferredMode([]);
    checklistScope = [projectLabel(project, store.projects), scope === 'all' ? '项目与全局' : SCOPE_LABELS[scope],
      partial ? '本集分镜用途读取失败，仅统计资产库' :
        needs ? '已核对第 ' + store.currentEpisode?.seq + ' 集指定用途' : '仅统计资产库，未核对分镜用途',
      list.some(a => !a.library_forms) ? '形态摘要不可用' : ''].filter(Boolean).join(' · ');
    const missing = new Set();
    if (preparation()) for (const a of list) {
      const g = gaps(a);
      for (const s of g.missing) missing.add(s.key);
      for (const s of g.requested) missing.add(s.purpose);
    }
    if (!missing.has(purpose)) purpose = '';
    const shown = sortShown(list);
    lastList = list;
    const stats = {
      total: list.length,
      character: list.filter((a) => a.kind === 'character').length,
      scene: list.filter((a) => a.kind === 'scene').length,
      prop: list.filter((a) => a.kind === 'prop').length,
      incomplete: list.filter(a => gaps(a).incomplete).length,
      global: list.filter((a) => a.project_id === null).length,
    };
    const canWrite = store.can('asset:write');
    // 空态要分清"这一页没有"和"这个 project 真的还没有"：类型与范围也是筛选条件，
    // 只看关键词就把"场景里没有"说成"还没有资产"，人会以为数据丢了
    const filtering = Boolean(keyword.trim() || tag || complete || purpose || kindCode() || scope !== 'all');

    const chips = KINDS.map((k) => `
      <button type="button" class="chip ${kind === k.code ? 'blue' : 'plain'}"
              data-kind="${escapeHtml(k.code)}" aria-pressed="${kind === k.code}">${k.label}${lastError ? '' : `<span class="kind-count">${stats[k.code || 'total']}</span>`}</button>`).join('');
    const scopeChips = Object.entries(SCOPE_LABELS).map(([key, label]) => `
      <button type="button" class="chip ${scope === key ? 'blue' : 'plain'}"
              data-scope="${key}" aria-pressed="${key === scope}">${label}</button>`).join('');
    const completeChips = Object.entries(COMPLETE_LABELS).map(([key, label]) => {
      if (!desktop && ['empty_form','requested'].includes(key)) return '';
      if (desktop) {
        if (key === 'requested' && !needs && complete !== key) return '';
        return `<option value="${key}"${key === complete ? ' selected' : ''}>${label}</option>`;
      }
      const tip = COMPLETE_TITLES[key] ? ` title="${escapeHtml(COMPLETE_TITLES[key])}"` : '';
      return `
      <button type="button" class="chip ${complete === key ? 'blue' : 'plain'}"
              data-complete="${key}" aria-pressed="${key === complete}"${tip}>${label}</button>`;
    }).join('');

    return `
    <section class="view on${desktop ? ' ac-page' : ' lib-assets'}">
      <div class="page-head">
        <h1>资产中心</h1>
        <p>${desktop ? escapeHtml(checklistScope) : escapeHtml(projectLabel(project, store.projects)) + ' · 维护定妆图与提示词，供镜头引用'}</p>
        <div class="right">
          ${canWrite && store.can('job:submit') ? '<button type="button" class="btn" id="btn-batch-draw" title="一键批量随机抽卡并提交后台生图队列">批量抽卡</button>' : ''}
          <button type="button" class="btn" id="btn-character-qa" title="自动扫描当前项目角色图：检测表情撞脸、发冠贴顶裁切与视图缺失">形象质检</button>
          ${canWrite ? `<button type="button" class="btn${batchSelectMode ? ' primary' : ''}" id="asset-batch-toggle" aria-pressed="${batchSelectMode}">${batchSelectMode ? '退出批量' : '批量管理'}</button>` : ''}
          ${canWrite ? '<button class="btn primary" id="btn-new-asset">新建资产</button>' : ''}
          ${subChipRow(WS_LABELS, wsIndex())}
        </div>
      </div>

      ${desktop ? '' : lastError ? `<div class="asset-stats"><span role="status">资产统计暂不可用</span>${workerChip()}</div>` : `<div class="asset-stats">
        <span><b>${stats.total}</b> 条${scope !== 'all' ? '（当前范围）' : '可见资产'}</span>

        <span class="t-dim">其中全局 ${stats.global}</span>
        ${!stats.total ? "" : stats.incomplete ? `<button type="button" class="chip amber" data-quick-complete="incomplete" title="点击筛出待完善资产">${stats.incomplete} 条待完善</button>`
                           : list.some(a => a.partial) ? '<span class="chip amber">部分信息待核对</span>' : '<span class="chip green">都已完善</span>'}
        ${workerChip()}
      </div>`}

      <div class="card">
        <div class="card-head">
          <h2>资产库</h2><span class="sub" role="status" id="asset-count">${lastError ? "统计未就绪" : `${shown.length} / ${list.length} 条`}</span>
          <div class="right asset-head-tools">
            ${desktop ? workerChip() + modeSwitch(viewMode === 'list','资产') : `<div class="asset-view-toggle" role="group" aria-label="显示模式">
              <button type="button" class="btn xs${viewMode === 'list' ? ' primary' : ''}" data-view-mode="list" aria-pressed="${viewMode === 'list'}">列表</button>
              <button type="button" class="btn xs${viewMode === 'grid' ? ' primary' : ''}" data-view-mode="grid" aria-pressed="${viewMode === 'grid'}">卡片</button>
            </div>`}
            <button type="button" class="btn sm" id="cut-compare" aria-haspopup="dialog" hidden><svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" stroke="currentColor" stroke-width="2" fill="none"><path d="M12 2v20M9 5H3v14h6m6 0h6V5h-6"/></svg>参考图对照</button>
            <input id="asset-search" type="search" aria-label="搜索资产" class="ctl sm" placeholder="名称、形态、标签等 · 空格组合"
                   value="${escapeHtml(keyword)}">
            ${store.currentEpisodeId && store.can('doc:read')
              ? '<button class="btn sm" id="asset-preparation">本场待备素材</button>' : ''}
          </div>
        </div>
        <div class="card-body asset-filters" id="asset-filters">
          <div class="proj-filter-group"><span class="note">类型</span>${chips}</div>
          ${desktop ? '' : `<button type="button" class="btn sm lib-fold" aria-controls="asset-extra-filters"
            aria-expanded="${filtersExpanded}">筛选与排序</button><div class="lib-extra" id="asset-extra-filters">`}
          <div class="proj-filter-group"><span class="note">范围</span>${scopeChips}</div>
          ${desktop ? `<div class="proj-filter-group"><label>状态
            <select class="ctl sm" id="asset-status">${completeChips}</select></label>
            <button class="btn sm" type="button" data-quick-complete="incomplete"
              aria-pressed="${complete === 'incomplete'}">待完善 ${stats.incomplete}</button></div>` :
            `<div class="proj-filter-group"><span class="note">状态</span>${completeChips}</div>`}
          ${preparation() ? `<label>缺少用途 <select class="ctl sm" id="asset-purpose">
            <option value="">不限</option>${[...missing].map(key => `<option ${key === purpose ? 'selected' : ''}>${escapeHtml(key)}</option>`).join('')}
          </select></label>` : ''}
          <div class="proj-filter-group"><span class="note">排序</span>
          <select id="asset-sort" class="ctl sm" aria-label="排序">
            <option value="illustrated"${sortBy === 'illustrated' ? ' selected' : ''}>有图优先</option>
              <option value="priority"${sortBy === 'priority' ? ' selected' : ''}>待补优先</option>
            <option value="updated"${sortBy === 'updated' ? ' selected' : ''}>最近修改</option>
            <option value="name"${sortBy === 'name' ? ' selected' : ''}>名称</option>
          </select></div>
          ${desktop ? '' : '</div>'}
        </div>
        ${needsResult.status === 'rejected' ? '<p class="hint">当前集用途缺项暂无法读取。</p>' : ''}
        <div id="asset-active-host">${activeFiltersHtml()}</div>
        ${canWrite ? `<div class="card-body" id="asset-batch-bar" style="padding:8px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:8px;flex-wrap:wrap"${batchSelectMode ? '' : ' hidden'}>
          <b id="asset-batch-selected-count" role="status" style="font-size:var(--ui-size-dense)">已选 ${selectedAssetIds.size} 项</b>
          <button type="button" class="btn xs" id="asset-batch-select-shown">${preparation() ? '全选本页' : '全选当前筛出'}</button>
          <small class="hint">${scopeHint}${preparation() ? '翻页仅保留本页内的选择。' : ''}</small>
          <button type="button" class="btn xs" id="asset-pick-missing">只选待补</button>
          <button type="button" class="btn xs primary" id="asset-checklist" aria-describedby="asset-batch-selected-count">核对与导出清单</button>
          <button type="button" class="btn xs" id="asset-pair" disabled>对照所选</button>
          <button type="button" class="btn xs" id="asset-batch-clear-sel">清空选择</button>
          <button type="button" class="btn xs danger" id="asset-batch-delete-btn" aria-describedby="asset-batch-selected-count asset-delete-rules"${selectedAssetIds.size ? '' : ' disabled'}>${selectedAssetIds.size ? `删除所选 (${selectedAssetIds.size})` : '删除所选'}</button>
          <span class="t-dim" id="asset-delete-rules" style="font-size:var(--ui-size-aux)">只能删除有修改权限且未被分镜引用的资产，受保护项会自动跳过。</span>
        </div>` : ''}
        ${preparation() ? '<div class="prep-catalog">' : ''}
        <div class="card-body" id="asset-grid-box">
          ${gridHtml(shown, list.length, filtering, canWrite)}
        </div>
        ${preparation() ? '<aside id="asset-inspector" data-asset-pane hidden></aside></div>' : ''}
      </div>
    </section>`;
  },

  mount(root, signal) {
    bindWorkerChip(root, signal);
    const detailId = getParam('assets');
    mountExtractReturn(root, signal, detailId);
    const retry = root.querySelector('[data-asset-module-retry]');
    if (retry) {
      retry.addEventListener('click', () => { retry.disabled = true; refresh(); });
      root.querySelector('[data-asset-library]').addEventListener('click', () =>
        gotoEntry({ module: 'assets', sub: 0 }));
      return;
    }
    const mod = pageModule(detailId)?.peek();
    if (mod) return detailId ? mod.mountDetail(root, detailId, signal) : mod.default.mount(root, signal);

    // 窄屏侧栏隐藏时，页内切换器仍走同一路由与离页确认。
    bindSubChips(root, setWsIndex);

    const toDetail = root.querySelector('#assets-topick');
    toDetail?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;

    const projectId = store.currentId;
    const box = root.querySelector('#asset-grid-box');
    box.addEventListener('click', event => {
      const button = event.target.closest('[data-gallery],[data-asset-source],[data-library-tag]');
      if (!button || signal.aborted || store.switchingProject || store.currentId !== projectId || batchSelectMode) return;
      if (button.hasAttribute('data-library-tag')) {
        tag = tag === button.dataset.libraryTag ? '' : button.dataset.libraryTag;
        refilter();
        const target = root.querySelector('[data-remove-filter=tag]') || searchEl;
        target.focus({ preventScroll:true });
        target.scrollIntoView({block:'nearest'});
        return;
      }
      const item = visiblePage.find(a => a.id === Number(button.dataset.gallery || button.dataset.assetSource));
      if (!item) return;
      if (button.dataset.assetSource) return openSources(item,button,signal);
      const frames = gaps(item).images;
      const gallery = openImageGallery(item.name, frames, frames.find(f => frameUrl(f.path) === coverOf(item)), signal);
      if (gallery && store.can('job:read')) {
        gallery.querySelector('.ig-caption').insertAdjacentHTML('beforeend',sourceButton(item));
        gallery.querySelector('[data-asset-source]').onclick = () => {
          gallery.close();
          openSources(item,button,signal);
        };
      }
    });
    const library = localPosition('library');
    if (library.restore) {
      const source = box.querySelector(`[data-asset-source="${library.restore}"]`);
      delete library.restore;
      requestAnimationFrame(() => {
        if (signal.aborted) return;
        const target = source?.isConnected ? source : searchEl;
        target.focus({preventScroll:true});
        target.scrollIntoView({block:'center'});
      });
    }
    bindTools(root, signal, refresh);
    const searchEl = root.querySelector('#asset-search');
    const filters = root.querySelector('#asset-filters');
    root.querySelector('#cut-compare')?.addEventListener('click', event => {
      if (signal.aborted || store.currentId !== projectId || store.switchingProject || batchSelectMode || lastError || !store.can('asset:read')) return;
      compareCovers(event.currentTarget, visiblePage, coverOf, signal);
    });

    filters?.querySelector('.lib-fold')?.addEventListener('click', e => {
      filtersExpanded = !filtersExpanded;
      e.currentTarget.setAttribute('aria-expanded', String(filtersExpanded));
    });
    mountAssetInspector(root, lastList, signal);
    bindCatalog(root, lastList, signal);
    const review = items => showChecklist(items, checklistScope, signal);
    root.querySelector('#asset-grid-box')?.addEventListener('click', e => {
      const b = e.target.closest('[data-more-tasks]');
      if (b) review(visiblePage.filter(a => a.id === Number(b.dataset.moreTasks)));
    });
    root.querySelector('#asset-pick-missing')?.addEventListener('click', () => {
      selectedAssetIds.clear();
      visiblePage.filter(a => gaps(a).incomplete).forEach(a => selectedAssetIds.add(a.id));
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-pair')?.addEventListener('click', e => {
      const chosen = visiblePage.filter(a => selectedAssetIds.has(a.id) && coverOf(a));
      if (chosen.length === 2 && batchSelectMode) compareCovers(e.currentTarget,chosen,coverOf,signal);
    });
    root.querySelector('#asset-checklist')?.addEventListener('click', () => {
      review(visiblePage.filter(a => selectedAssetIds.has(a.id)));
    });
    root.querySelector('#asset-purpose')?.addEventListener('change', e => {
      purpose = e.target.value;
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-grid-box')?.addEventListener('click', e => {
      const btn = e.target.closest('[data-prep-page]');
      if (!btn || btn.disabled) return;
      localPosition('assets').page = Number(btn.dataset.prepPage);
      paintGrid(root, lastList);
      const next = root.querySelector('[data-prep-page]:not(:disabled)');
      next?.focus({ preventScroll: true });
      next?.scrollIntoView({ block: 'nearest' });
    });
    if (searchEl) observeSearch(searchEl, value => {
      if (keyword === value) return;
      keyword = value;
      // 只重画网格：搜索词命中的是已经拿到手的那一批，回一次库、重渲染一次整页
      // 都是白付的钱，而重渲染会把焦点从人正在敲的这一个框上摘走。
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-sort')?.addEventListener('change', (e) => {
      sortBy = e.target.value;
      paintGrid(root, lastList);
    });
    const switchMode = mode => {
      if (mode === viewMode) return;
      viewMode = mode;
      try { window.localStorage.setItem('fv.assets.view_mode', mode); } catch { /* ignore */ }
      paintGrid(root, lastList);
    };
    if (preparation()) bindModes(root, viewMode === 'list', list => switchMode(list ? 'list' : 'grid'));
    else root.querySelectorAll('[data-view-mode]').forEach(btn => {
      btn.addEventListener('click', () => {
        switchMode(btn.dataset.viewMode);
        root.querySelectorAll('[data-view-mode]').forEach(b => {
          const current = b.dataset.viewMode === viewMode;
          b.classList.toggle('primary', current);
          b.setAttribute('aria-pressed', String(current));
        });
      });
    });
    // 类型只是本页的查询条件，不进侧栏：侧栏那一层现在是工作区。
    // 范围与状态同理，三个都留在模块变量里，切页回来还在。
    // 桌面库一次读完当前范围。切类型和状态只更新结果，不抢焦点。
    function refilter() {
      if (lastError) return refresh();
      for (const [group, value] of [['kind', kind], ['complete', complete]]) {
        filters.querySelectorAll('[data-' + group + ']').forEach(b => {
          const active = b.dataset[group] === value;
          b.setAttribute('aria-pressed', String(active));
          b.classList.toggle('blue', active);
          b.classList.toggle('plain', !active);
        });
      }
      paintGrid(root, lastList);
    }
    filters?.querySelectorAll('[data-kind]').forEach(el => {
      el.addEventListener('click', () => { saveKindFilter(el.dataset.kind); refilter(); });
    });
    filters?.querySelectorAll('[data-scope]').forEach(el => {
      el.addEventListener('click', () => { scope = el.dataset.scope; refresh(); });
    });
    filters?.querySelectorAll('[data-complete]').forEach(el => {
      el.addEventListener('click', () => { complete = el.dataset.complete; refilter(); });
    });
    const status = root.querySelector('#asset-status');
    const quick = root.querySelector('[data-quick-complete]');
    status?.addEventListener('change', () => {
      complete = status.value;
      quick.setAttribute('aria-pressed', String(complete === 'incomplete'));
      refilter();
    });
    quick?.addEventListener('click', () => {
      complete = complete === 'incomplete' ? '' : 'incomplete';
      if (status) status.value = complete;
      quick.setAttribute('aria-pressed', String(!!complete));
      refilter();
    });
    function clearFilter(key) {
      const clear = field => key === field || key === 'all';
      if (clear('kind')) saveKindFilter('');
      if (clear('tag')) tag = '';
      if (clear('complete')) complete = '';
      if (clear('purpose')) purpose = '';
      if (clear('keyword')) keyword = '';
      if (clear('scope') && scope !== 'all') {
        scope = 'all';
        refresh();
        return;
      }
      if (status) status.value = complete;
      quick?.setAttribute('aria-pressed', String(complete === 'incomplete'));
      const missing = root.querySelector('#asset-purpose');
      if (missing) missing.value = purpose;
      // observeSearch 也记住上次输入。清空时同步该值，下一次输入同一串仍要触发过滤。
      if (searchEl.value !== keyword) {
        searchEl.value = keyword;
        searchEl.dispatchEvent(new Event('input',{ bubbles:true }));
      }
      refilter();
      searchEl.focus({preventScroll:true});
    }
    root.querySelector('#asset-active-host').addEventListener('click', e => {
      const btn = e.target.closest('[data-clear-inline],[data-remove-filter]');
      if (btn) clearFilter(btn.dataset.removeFilter || 'all');
    });

    // 卡片：整块可点，标题是真按钮（键盘停得住）。卡内若有别的控件要记得 stopPropagation
    bindCards(root);
    bindGridHelp(root);
    syncBatchBar(root);
    root.querySelector('#asset-batch-toggle')?.addEventListener('click', () => {
      batchSelectMode = !batchSelectMode;
      if (!batchSelectMode) selectedAssetIds.clear();
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-select-shown')?.addEventListener('click', () => {
      visiblePage.forEach((item) => selectedAssetIds.add(item.id));
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-clear-sel')?.addEventListener('click', () => {
      selectedAssetIds.clear();
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-delete-btn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const targets = removableAssets(visiblePage.filter(a => selectedAssetIds.has(a.id)));
      const ids = targets.map(a => a.id);
      if (!ids.length || ids.length > 200 || btn.disabled || store.switchingProject || !batchSelectMode) return;
      const go = await confirmDanger({
        title: `批量删除 ${ids.length} 个资产`,
        okText: '确认删除',
        body: `<p>确认删除以下 <b>${ids.length}</b> 个资产及其参考图文件吗？此操作不可撤销。</p><p>${targets.map(a => escapeHtml(a.name)).join("、")}</p><p class="t-dim">正被分镜引用的资产，或您无权修改的全局资产将被安全跳过。</p>`,
      });
      if (!go || signal.aborted || store.currentId !== projectId || store.switchingProject || !batchSelectMode
        || !store.can('asset:write') || btn.disabled) return;
      const confirmed = new Set(removableAssets(visiblePage.filter(a => selectedAssetIds.has(a.id))).map(a => a.id));
      if (ids.length !== confirmed.size || ids.some(id => !confirmed.has(id))) return;
      let out = null;
      const ok = await run('批量删除资产', async () => {
        out = await api.batchDeleteAssets(projectId, ids);
      }, { btn });
      if (!ok || !out || signal?.aborted || store.currentId !== projectId) return;
      const delSet = new Set(out.deleted_ids || []);
      delSet.forEach((did) => selectedAssetIds.delete(did));
      const failList = out.failed || [];
      const summary = failList.length
        ? `已删除 ${delSet.size} 个资产；${failList.length} 个跳过（如 ${failList[0].name || `#${failList[0].asset_id}`}：${failList[0].detail}）`
        : `已批量删除 ${delSet.size} 个资产`;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: summary, kind: failList.length && !delSet.size ? 'err' : 'ok' },
      }));
      if (!selectedAssetIds.size) batchSelectMode = false;
      refresh();
    });

    /* ---------- 新建资产（直接进入空白详情建档页） ---------- */
    root.querySelector('#btn-new-asset')?.addEventListener('click', () => {
      gotoEntry({ module: 'assets', sub: 0, param: 'new', onEnter: () => setNewAssetKind(kindCode()) });
    });
  },
};
