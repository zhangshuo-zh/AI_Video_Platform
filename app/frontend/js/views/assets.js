import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { mountAssetInspector } from '../workspace/asset-inspector.js';
import { mediaThumb, modeSwitch, bindModes, scopeHint, observeSearch, pageSlice, pagination, retainVisible } from '../ui/collection.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { bindSubChips, confirmDanger, escapeHtml, run, subChipRow, withBusy } from '../util.js';
import { getParam } from '../navstate.js';
import { currentViewId, openDetail } from '../router.js';
import { gotoEntry } from '../goto.js';
import { lazyModule } from '../lazy-module.js';
import { setNewAssetKind } from './asset-entry.js';
import { openReferenceImage } from './asset-reference-actions.js';
import { groupRequirements, assetReadiness, removableAssets } from './asset-readiness.js';
import { catalogCard, bindCatalog } from '../workspace/asset-catalog.js';
import { followTask, showChecklist } from '../workspace/asset-tasks.js';
import { WS_LABELS, setWsIndex, workerChip, wsIndex } from './asset-workspaces.js';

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
let batchSelectMode = false;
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
let scope = 'all';
let complete = '';
let sortBy;
let checklistScope = '';
let viewMode;
function preferredMode() {
  try {
    const saved = window.localStorage.getItem('fv.assets.view_mode');
    if (saved === 'grid' || saved === 'list') return saved;
  } catch { /* 允许 Safari 禁用持久化 */ }
  return preparation() ? 'grid' : 'list';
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

function matches(a) {
  if (kind && a.kind !== kind) return false;
  const kw = keyword.trim().toLowerCase();
  if (kw) {
    const hay = [a.name, ...a.tags, ...a.aliases, a.summary, a.consistency_prompt,
      ...(a.library_forms || []).map(v => v.name)]
      .join(' ').toLowerCase();
    if (!hay.includes(kw)) return false;
  }
  const g = gaps(a);
  if (preparation() && purpose && !g.missing.some(slot => slot.key === purpose)
      && !g.requested.some(slot => slot.purpose === purpose)) return false;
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
  if (!imgs.length) return '';
  const purposes = a.image_purposes || {};
  for (const key of COVER_PRIORITY) {
    const hit = imgs.find((p) => purposes[p] === key);
    if (hit) return `/files/${hit}`;
  }
  const nonSecondary = imgs.find((p) => !/^(背面|三视图|表情·)/.test(purposes[p] || ''));
  return `/files/${nonSecondary || imgs[0]}`;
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

function assetViewMeta(a, { showGlobalChip = false } = {}) {
  const g = gaps(a);
  const isGlobal = a.project_id === null;
  const canStudio = store.can('asset:write') && (!isGlobal || store.isManager);
  const badge = g.noPrompt
    ? '<span class="chip amber">资料 · 缺提示词</span>'
    : '<span class="chip green">资料 · 已有提示词</span>';
  const cover = coverOf(a);
  const kindClass = ['character', 'scene', 'prop'].includes(a.kind) ? `is-${a.kind}` : '';
  const statText = `基础图 ${g.filled}/${g.total}${a.kind === 'prop'
    ? ` · 使用状态${g.useState ? '已有图' : '可选'}` : ''} · 关联 ${a.ref_shot_count} 镜`;
  const tagsHtml = `
    <span class="chip plain">${escapeHtml(a.kind_label || '')}</span>
    ${showGlobalChip && isGlobal ? '<span class="chip gray">全局</span>' : ''}
    ${(a.tags || []).slice(0, 3).map((t) => `<span class="chip">${escapeHtml(t)}</span>`).join('')}
    ${(a.tags || []).length > 3 ? `<span class="chip gray">＋${a.tags.length - 3}</span>` : ''}`;
  const sumText = a.summary || (a.aliases.length ? `别名 ${a.aliases.join('、')}` : '还没有简介');
  const inspect = preparation() && !batchSelectMode ? `<button class="btn xs" type="button"
    data-inspect-asset="${a.id}" aria-expanded="false" aria-controls="asset-inspector">检查参考</button>` : '';
  return { isGlobal, canStudio, badge: badge + inspect, cover, kindClass, statText, tagsHtml, sumText, gapsHtml: gapHtml(a, g) };
}

function cardHtml(a) {
  const { isGlobal, canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml } = assetViewMeta(a);
  const checked = selectedAssetIds.has(a.id);
  return `
    <div class="asset-card${batchSelectMode && checked ? ' is-selected' : ''}" data-open="${a.id}" title="打开 ${escapeHtml(a.name)}">
      <div class="asset-cover ${kindClass}">
        ${batchSelectMode ? `<label class="asset-select-box" style="position:absolute;top:8px;left:8px;z-index:2;background:var(--photo-overlay);padding:3px 6px;border-radius:6px;cursor:pointer;display:flex;align-items:center;gap:4px"><input type="checkbox" data-select-asset="${a.id}"${checked ? ' checked' : ''} aria-label="选择 ${escapeHtml(a.name)}"></label>` : ''}
        ${!batchSelectMode && canStudio ? `<button type="button" class="asset-card-del" data-del-asset="${a.id}" data-asset-name="${escapeHtml(a.name)}" data-asset-imgs="${(a.ref_images || []).length}" title="删除资产「${escapeHtml(a.name)}」" aria-label="删除资产「${escapeHtml(a.name)}」">🗑️</button>` : ''}
        ${cover
          ? mediaThumb(cover + '?thumb=true', a.name + ' 的封面', '', cover)
          : `<span class="asset-noimg">${kindIcon(a.kind)}</span>`}
        ${isGlobal ? '<span class="asset-scope">全局</span>' : ''}
      </div>
      <div class="asset-body">
        <button class="asset-title" data-open="${a.id}">${escapeHtml(a.name)}</button>
        <div class="asset-tags">${tagsHtml}</div>
        <p class="asset-sum">${escapeHtml(sumText)}</p>
        ${gapsHtml}
      </div>
      <div class="asset-foot">
        <span class="t-dim">${escapeHtml(statText)}</span>
        <span class="asset-foot-right">
          ${badge}
          ${canStudio ? `<button type="button" class="btn xs" data-studio="${a.id}" title="直达资产创作编辑提示词与生图">去创作</button>` : ''}
        </span>
      </div>
    </div>`;
}

function rowHtml(a) {
  const { canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml } = assetViewMeta(a, { showGlobalChip: true });
  const checked = selectedAssetIds.has(a.id);
  return `
    <div class="asset-row${batchSelectMode && checked ? ' is-selected' : ''}" data-open="${a.id}" title="打开 ${escapeHtml(a.name)}">
      ${batchSelectMode ? `<label class="asset-select-box" style="display:flex;align-items:center;padding:0 6px;cursor:pointer"><input type="checkbox" data-select-asset="${a.id}"${checked ? ' checked' : ''} aria-label="选择 ${escapeHtml(a.name)}"></label>` : ''}
      <div class="asset-row-thumb ${kindClass}">
        ${cover
          ? mediaThumb(cover + '?thumb=true', a.name + ' 的封面', '', cover)
          : `<span class="asset-noimg">${kindIcon(a.kind)}</span>`}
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
        ${canStudio ? `<button type="button" class="btn xs" data-studio="${a.id}" title="直达资产创作编辑提示词与生图">去创作</button>` : ''}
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
  const query = JSON.stringify([keyword, complete, scope, kind, purpose, sortBy]);
  if (query !== state.query) { state.page = 1; state.query = query; }
  const result = pageSlice(shown, state, preparation() ? 48 : Math.max(shown.length, 1));
  visiblePage = result.items;
  retainVisible(selectedAssetIds, visiblePage.map(a => a.id));
  if (lastError) {
    return `<div class="empty" style="padding:26px 20px">
      <div class="empty-t">读不到资产</div>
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
              : (canWrite ? '点右上角「新建资产」登记第一个角色或场景；也可以从创作中心的正文里抽取候选再确认入库。'
                          : '等项目里有人登记资产。')}</p>
          ${filtering ? '<p><button class="btn ghost" data-clear>清除筛选</button></p>' : ''}
        </div>`;
}

/** 只更新网格与那一格计数；搜索框、chip、焦点一概不碰。 */
function activeFiltersHtml() {
  const parts = [];
  if (kind) parts.push(`类型：${KINDS.find((k) => k.code === kind)?.label || kind}`);
  if (scope !== 'all') parts.push(`范围：${SCOPE_LABELS[scope] || scope}`);
  if (preparation() && purpose) parts.push('缺少用途 ' + purpose);
  if (complete) parts.push(`状态：${COMPLETE_LABELS[complete] || complete}`);
  if (keyword.trim()) parts.push(`关键词：「${keyword.trim()}」`);
  if (!parts.length) return '';
  return `<div class="asset-active-filters" id="asset-active-filters">
    <span class="t-dim">当前筛选：${escapeHtml(parts.join(' · '))}</span>
    <button type="button" class="btn xs ghost" data-clear-inline>清除筛选</button>
  </div>`;
}

function paintGrid(root, list) {
  const shown = sortShown(list);
  const box = root.querySelector('#asset-grid-box');
  const canWrite = store.can('asset:write');
  const filtering = Boolean(keyword.trim() || complete || purpose || kindCode() || scope !== 'all');
  if (box) box.innerHTML = gridHtml(shown, list.length, filtering, canWrite);
  const count = root.querySelector('#asset-count');
  if (count) count.textContent = `${shown.length} / ${list.length} 条`;
  const activeHost = root.querySelector('#asset-active-host');
  if (activeHost) {
    activeHost.innerHTML = activeFiltersHtml();
    activeHost.querySelector('[data-clear-inline]')?.addEventListener('click', () => {
      keyword = ''; complete = ''; purpose = ''; scope = 'all'; saveKindFilter('');
      window.dispatchEvent(new CustomEvent('app:refresh'));
    });
  }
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
  if (countEl) countEl.textContent = `已选 ${n} 项`;
  if (delBtn) {
    const allowed = removableAssets(visiblePage.filter(a => selectedAssetIds.has(a.id))).length;
    delBtn.disabled = !allowed;
    delBtn.textContent = allowed ? `删除所选 (${allowed})` : '删除所选';
    const review = root.querySelector('#asset-checklist');
    if (review) review.disabled = !n;
    if (countEl && allowed !== n) countEl.textContent += ` · ${n - allowed} 项受保护`;
  }
  const toggleBtn = root.querySelector('#asset-batch-toggle');
  if (toggleBtn) {
    toggleBtn.classList.toggle('primary', batchSelectMode);
    toggleBtn.textContent = batchSelectMode ? '退出批量' : '批量管理';
  }
}

/**
 * 空态与错误态里的两颗钮。
 *
 * 它们**只能在这里绑**：这两颗是 paintGrid 刚画出来的新节点，而 mount 跑的时候
 * 网格里还是首屏那一批（有结果时压根没有这两颗），`querySelector` 拿到 null 等于
 * 从来没绑上——于是"搜一个没命中的词之后点『清除筛选』没反应"（本轮修的第三条）。
 * 每次重画都是新节点，所以这里不需要防重复绑定。
 */
function bindGridHelp(root) {
  const reload = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  root.querySelector('#asset-grid-box [data-retry]')?.addEventListener('click', reload);
  root.querySelector('#asset-grid-box [data-clear]')?.addEventListener('click', () => {
    // 清除的是"这一页所有筛选条件"，包括类型与范围——不然按钮名不副实
    keyword = ''; complete = ''; purpose = ''; scope = 'all'; saveKindFilter('');
    reload();
  });
}

function sortShown(list) {
  function urgency(a) {
    const g = gaps(a);
    return g.requested.length ? 3 : g.incomplete ? (a.ref_shot_count ? 2 : 1) : 0;
  }
  return list.filter(matches).sort((x, y) => {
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
      gotoEntry({ module: 'assets', sub: 1, studioTarget: { assetId: Number(btn.dataset.studio) } });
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
      if (!go) return;
      const ok = await run('删除资产', () => api.deleteAsset(aid), { btn });
      if (!ok) return;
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
  root.querySelectorAll('#asset-grid-box [data-preview]:not(.ac-item img)').forEach((image) => {
    image.addEventListener('click', (event) => {
      if (batchSelectMode) return;
      event.stopPropagation();
      openReferenceImage(image.dataset.preview, image.alt);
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
      return detailId ? mod.renderDetail(detailId, { signal }) : mod.default.render({ signal });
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

    viewMode ??= preferredMode();
    sortBy ??= preparation() ? 'illustrated' : 'updated';
    if (!preparation() && !['updated','name'].includes(sortBy)) sortBy = 'updated';
    if ((!preparation() && ['requested','empty_form'].includes(complete)) ||
        (complete === 'requested' && !(store.currentEpisodeId && store.can('doc:read')))) complete = '';
    const episodeId = store.currentEpisodeId;
    if (assetOwner !== preparationScope()) {
      if (assetOwner !== null) { keyword = ''; complete = ''; purpose = ''; scope = 'all'; }
      assetOwner = preparationScope();
      batchSelectMode = false;
      selectedAssetIds.clear();
      purpose = '';
    }
    const [assetResult, needsResult] = await Promise.allSettled([
      api.assets(project.id, preparation() ? undefined : kindCode() || undefined, scope,
        { signal, includeForms:preparation() }),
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
        partial: partial || (desktop && !Array.isArray(raw.library_forms)) };
      asset.readiness = assetReadiness(asset);
      return asset;
    }) : [];
    checklistScope = [project.name, scope === 'all' ? '项目与全局' : SCOPE_LABELS[scope],
      partial ? '本集分镜用途读取失败，仅统计资产库' :
        needs ? '已核对第 ' + store.currentEpisode?.seq + ' 集指定用途' : '仅统计资产库，未核对分镜用途',
      desktop && list.some(a => !a.library_forms) ? '形态摘要不可用' : ''].filter(Boolean).join(' · ');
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
    const filtering = Boolean(keyword.trim() || complete || purpose || kindCode() || scope !== 'all');

    const chips = KINDS.map((k) => `
      <button type="button" class="chip ${kind === k.code ? 'blue' : 'plain'}"
              data-kind="${escapeHtml(k.code)}" aria-pressed="${kind === k.code}">${k.label}${desktop ? ' ' + stats[k.code || 'total'] : ''}</button>`).join('');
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
    <section class="view on${desktop ? ' ac-page' : ''}">
      <div class="page-head">
        <h1>资产中心</h1>
        <p>${desktop ? escapeHtml(checklistScope) : escapeHtml(project.name) + ' · 定妆图与一致性提示词只在这里改，镜头只引用'}</p>
        <div class="right">
          ${canWrite && store.can('job:submit') ? '<button type="button" class="btn" id="btn-batch-draw" title="一键批量随机抽卡并提交后台生图队列">批量抽卡</button>' : ''}
          <button type="button" class="btn" id="btn-character-qa" title="自动扫描当前项目角色图：检测表情撞脸、发冠贴顶裁切与视图缺失">形象质检</button>
          ${canWrite ? `<button type="button" class="btn${batchSelectMode ? ' primary' : ''}" id="asset-batch-toggle">${batchSelectMode ? '退出批量' : '批量管理'}</button>` : ''}
          ${canWrite ? '<button class="btn primary" id="btn-new-asset">新建资产</button>' : ''}
          ${subChipRow(WS_LABELS, wsIndex())}
        </div>
      </div>

      ${desktop ? '' : `<div class="asset-stats">
        <span><b>${stats.total}</b> 条${kindCode() || scope !== 'all' ? '（当前筛选）' : '可见资产'}</span>
        <span class="t-dim">角色 ${stats.character} · 场景 ${stats.scene} · 道具 ${stats.prop}</span>
        <span class="t-dim">其中全局 ${stats.global}</span>
        ${stats.incomplete ? `<button type="button" class="chip amber" data-quick-complete="incomplete" title="点击筛出待完善资产">${stats.incomplete} 条待完善</button>`
                           : '<span class="chip green">都已完善</span>'}
        ${workerChip()}
      </div>`}

      <div class="card">
        <div class="card-head">
          <h2>资产库</h2><span class="sub" role="status" id="asset-count">${shown.length} / ${list.length} 条</span>
          <div class="right asset-head-tools">
            ${desktop ? workerChip() + modeSwitch(viewMode === 'list','资产') : `<div class="asset-view-toggle" role="group" aria-label="显示模式">
              <button type="button" class="btn xs${viewMode === 'list' ? ' primary' : ''}" data-view-mode="list">列表</button>
              <button type="button" class="btn xs${viewMode === 'grid' ? ' primary' : ''}" data-view-mode="grid">卡片</button>
            </div>`}
            <input id="asset-search" type="search" aria-label="搜索资产" class="ctl sm" placeholder="${desktop ? '搜名称、形态、标签、别名或提示词' : '搜名称、标签、别名、提示词'}"
                   value="${escapeHtml(keyword)}">
            ${store.currentEpisodeId && store.can('doc:read')
              ? '<button class="btn sm" id="asset-preparation">本场待备素材</button>' : ''}
          </div>
        </div>
        <div class="card-body asset-filters" id="asset-filters">
          <div class="proj-filter-group"><span class="note">类型</span>${chips}</div>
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
            ${desktop ? `<option value="illustrated"${sortBy === 'illustrated' ? ' selected' : ''}>有图优先</option>
              <option value="priority"${sortBy === 'priority' ? ' selected' : ''}>待补优先</option>` : ''}
            <option value="updated"${sortBy === 'updated' ? ' selected' : ''}>最近修改</option>
            <option value="name"${sortBy === 'name' ? ' selected' : ''}>名称</option>
          </select></div>
        </div>
        ${needsResult.status === 'rejected' ? '<p class="hint">当前集用途缺项暂无法读取。</p>' : ''}
        <div id="asset-active-host">${activeFiltersHtml()}</div>
        ${canWrite ? `<div class="card-body" id="asset-batch-bar" style="padding:8px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:8px;flex-wrap:wrap"${batchSelectMode ? '' : ' hidden'}>
          <b id="asset-batch-selected-count" style="font-size:var(--ui-size-dense)">已选 ${selectedAssetIds.size} 项</b>
          <button type="button" class="btn xs" id="asset-batch-select-shown">${preparation() ? '全选本页' : '全选当前筛出'}</button>
          <small class="hint">${scopeHint}${preparation() ? '翻页仅保留本页内的选择。' : ''}</small>
          ${desktop ? `<button type="button" class="btn xs" id="asset-pick-missing">只选待补</button>
            <button type="button" class="btn xs primary" id="asset-checklist">核对与导出清单</button>` : ''}
          <button type="button" class="btn xs" id="asset-batch-clear-sel">清空选择</button>
          <button type="button" class="btn xs danger" id="asset-batch-delete-btn"${selectedAssetIds.size ? '' : ' disabled'}>${selectedAssetIds.size ? `删除所选 (${selectedAssetIds.size})` : '删除所选'}</button>
          <span class="t-dim" style="font-size:var(--ui-size-aux)">提示：已被分镜引用的资产会自动跳过保护，不会强制删除。</span>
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
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    const retry = root.querySelector('[data-asset-module-retry]');
    if (retry) {
      retry.addEventListener('click', () => { retry.disabled = true; refresh(); });
      root.querySelector('[data-asset-library]').addEventListener('click', () =>
        gotoEntry({ module: 'assets', sub: 0 }));
      return;
    }
    const detailId = getParam('assets');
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
    bindTools(root, signal, refresh);
    const searchEl = root.querySelector('#asset-search');
    const filters = root.querySelector('#asset-filters');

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
        root.querySelectorAll('[data-view-mode]').forEach(b =>
          b.classList.toggle('primary', b.dataset.viewMode === viewMode));
      });
    });
    // 「重试」「清除筛选」不在这里绑——它们是网格里的节点，随每次重画换新，
    // 绑定住在 paintGrid 末尾（见 bindGridHelp 那段注释）

    // 类型只是本页的查询条件，不进侧栏：侧栏那一层现在是工作区。
    // 范围与状态同理，三个都留在模块变量里，切页回来还在。
    // 桌面库一次读完当前范围。切类型和状态只更新结果，不抢焦点。
    function refilter() {
      if (!preparation()) return refresh();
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
    root.querySelector('[data-clear-inline]')?.addEventListener('click', () => {
      keyword = ''; complete = ''; purpose = ''; scope = 'all'; saveKindFilter('');
      refresh();
    });

    // 卡片：整块可点，标题是真按钮（键盘停得住）。卡内若有别的控件要记得 stopPropagation
    bindCards(root);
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
      if (!ids.length) return;
      const go = await confirmDanger({
        title: `批量删除 ${ids.length} 个资产`,
        okText: '确认删除',
        body: `<p>确认删除以下 <b>${ids.length}</b> 个资产及其参考图文件吗？此操作不可撤销。</p><p>${targets.map(a => escapeHtml(a.name)).join("、")}</p><p class="t-dim">正被分镜引用的资产，或您无权修改的全局资产将被安全跳过。</p>`,
      });
      if (!go || signal?.aborted || store.currentId !== projectId) return;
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
