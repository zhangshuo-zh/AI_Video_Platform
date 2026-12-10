import { openAssetPreparation } from './asset-preparation.js';
import { openBatchDrawDialog } from './asset-batch-draw.js';
import { openCharacterQaDialog } from './asset-character-qa.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { bindSubChips, confirmDanger, escapeHtml, run, subChipRow } from '../util.js';
import { getParam } from '../navstate.js';
import { currentViewId, openDetail, renderView } from '../router.js';
import { renderDetail, mountDetail, setAssetGapTarget, setNewAssetKind } from './asset-detail.js';
import { openReferenceImage, referenceDialog } from './asset-reference-actions.js';
import { assignReferenceSlots, PROP_USE_STATE_SLOT, slotsForKind } from './asset-reference-slots.js';
import studio from './asset-studio.js';
import triage from './asset-triage.js';
import { WS_LABELS, setStudioTarget, setWsIndex, workerChip, wsIndex } from './asset-workspaces.js';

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
};
const COMPLETE_TITLES = {
  used_incomplete: '已被分镜引用但缺图或缺提示词，需优先补齐',
};
const INBOX_SLOTS_BY_KIND = {
  character: { front: '封面定妆', turnaround: '三视图', closeup: '面部特写', back: '背面细节' },
  scene: { front: '全景定调', turnaround: '机位结构', closeup: '光影时段', back: '材质细节' },
  prop: { front: '正面全貌', turnaround: '比例对照', closeup: '材质细节', back: '展开状态' },
};
const INBOX_SLOT_KEYS = Object.keys(INBOX_SLOTS_BY_KIND.character);

// 筛选状态放模块级：切分类不清空搜索词（指令 §3.1-B 明写"保留搜索词与其他条件"），
// 批量操作后整页重画也要还在。和项目中心 v0.57 同一条纪律。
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
let sortBy = 'updated';
let viewMode = (() => {
  try { return window.localStorage.getItem('fv.assets.view_mode') === 'grid' ? 'grid' : 'list'; } catch { return 'list'; }
})();
let lastError = '';
let lastList = [];        // 本次渲染拿到的那一批资产：搜索只重画网格，不再回库

const kindCode = () => kind;

function gaps(a) {
  const slots = assignReferenceSlots(a.kind, a.ref_images, a.image_purposes).slots;
  const core = slots.filter((slot) => slot.key !== PROP_USE_STATE_SLOT.key);
  const missing = core.filter((slot) => !slot.path);
  return { missing, noImg: missing.length > 0, noPrompt: !a.consistency_prompt.trim(),
    filled: core.length - missing.length, total: core.length,
    useState: slots.find((slot) => slot.key === PROP_USE_STATE_SLOT.key)?.path,
    requested: a.missingPurposes || [] };
}

function gapHtml(a, g) {
  const jump = (purpose, text, variant = '') => `<button type="button" class="btn xs"
    data-gap-asset="${a.id}" data-gap-purpose="${escapeHtml(purpose)}" data-gap-variant="${variant}">${escapeHtml(text)}</button>`;
  return `<div class="asset-gap-list">
    ${g.missing.map((slot) => jump(slot.key, `缺${slot.key}`)).join('')}
    ${g.requested.map((row) => jump(row.purpose, `分镜缺${row.variant_name ? `${row.variant_name} · ` : ''}${row.purpose}`, row.variant_id ?? '')).join('')}
  </div>`;
}

function matches(a) {
  const kw = keyword.trim().toLowerCase();
  if (kw) {
    const hay = [a.name, ...a.tags, ...a.aliases, a.summary, a.consistency_prompt]
      .join(' ').toLowerCase();
    if (!hay.includes(kw)) return false;
  }
  const g = gaps(a);
  if (complete === 'ready' && (g.noImg || g.noPrompt || g.requested.length)) return false;
  if (complete === 'incomplete' && !g.noImg && !g.noPrompt && !g.requested.length) return false;
  if (complete === 'used_incomplete' && !(a.ref_shot_count > 0 && (g.noImg || g.noPrompt || g.requested.length))) return false;
  if (complete === 'noimg' && !g.noImg) return false;
  if (complete === 'noprompt' && !g.noPrompt) return false;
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
  return { isGlobal, canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml: gapHtml(a, g) };
}

function cardHtml(a) {
  const { isGlobal, canStudio, badge, cover, kindClass, statText, tagsHtml, sumText, gapsHtml } = assetViewMeta(a);
  const checked = selectedAssetIds.has(a.id);
  return `
    <div class="asset-card${batchSelectMode && checked ? ' is-selected' : ''}" data-open="${a.id}" title="打开 ${escapeHtml(a.name)}">
      <div class="asset-cover ${kindClass}">
        ${batchSelectMode ? `<label class="asset-select-box" style="position:absolute;top:8px;left:8px;z-index:2;background:rgba(0,0,0,.55);padding:3px 6px;border-radius:6px;cursor:pointer;display:flex;align-items:center;gap:4px"><input type="checkbox" data-select-asset="${a.id}"${checked ? ' checked' : ''} aria-label="选择 ${escapeHtml(a.name)}"></label>` : ''}
        ${!batchSelectMode && canStudio ? `<button type="button" class="asset-card-del" data-del-asset="${a.id}" data-asset-name="${escapeHtml(a.name)}" data-asset-imgs="${(a.ref_images || []).length}" title="删除资产「${escapeHtml(a.name)}」" aria-label="删除资产「${escapeHtml(a.name)}」">🗑️</button>` : ''}
        ${cover
          ? `<img src="${escapeHtml(cover)}?thumb=true" alt="${escapeHtml(a.name)} 的封面" loading="lazy"
                 data-preview="${escapeHtml(cover)}">`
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
          ? `<img src="${escapeHtml(cover)}?thumb=true" alt="${escapeHtml(a.name)} 的封面" loading="lazy"
                 data-preview="${escapeHtml(cover)}">`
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
  if (lastError) {
    return `<div class="empty" style="padding:26px 20px">
      <div class="empty-t">读不到资产</div>
      <p>${escapeHtml(lastError)}</p>
      <p><button class="btn" data-retry>重试</button></p></div>`;
  }
  if (shown.length) {
    return viewMode === 'list'
      ? `<div class="asset-list">${shown.map(rowHtml).join('')}</div>`
      : `<div class="asset-grid">${shown.map(cardHtml).join('')}</div>`;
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
  const filtering = Boolean(keyword.trim() || complete || kindCode() || scope !== 'all');
  if (box) box.innerHTML = gridHtml(shown, list.length, filtering, canWrite);
  const count = root.querySelector('#asset-count');
  if (count) count.textContent = `${shown.length} / ${list.length} 条`;
  const activeHost = root.querySelector('#asset-active-host');
  if (activeHost) {
    activeHost.innerHTML = activeFiltersHtml();
    activeHost.querySelector('[data-clear-inline]')?.addEventListener('click', () => {
      keyword = ''; complete = ''; scope = 'all'; kind = '';
      window.dispatchEvent(new CustomEvent('app:refresh'));
    });
  }
  bindCards(root);
  bindGridHelp(root);
  syncBatchBar(root, shown);
}

function syncBatchBar(root, shown) {
  const bar = root.querySelector('#asset-batch-bar');
  if (!bar) return;
  bar.hidden = !batchSelectMode;
  const delBtn = root.querySelector('#asset-batch-delete-btn');
  const countEl = root.querySelector('#asset-batch-selected-count');
  const n = selectedAssetIds.size;
  if (countEl) countEl.textContent = `已选 ${n} 项`;
  if (delBtn) {
    delBtn.disabled = n === 0;
    delBtn.textContent = n ? `🗑️ 删除所选 (${n})` : '🗑️ 删除所选';
  }
  const toggleBtn = root.querySelector('#asset-batch-toggle');
  if (toggleBtn) {
    toggleBtn.classList.toggle('primary', batchSelectMode);
    toggleBtn.textContent = batchSelectMode ? '退出批量' : '☑️ 批量管理';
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
    keyword = ''; complete = ''; scope = 'all'; kind = '';
    reload();
  });
}

function sortShown(list) {
  return list.filter(matches).sort((x, y) => (sortBy === 'name'
    ? x.name.localeCompare(y.name, 'zh')
    : (y.updated_at || '').localeCompare(x.updated_at || '')));
}

function openCodexBatch() {
  const projectId = store.currentId;
  const title = 'Codex 批图';
  let inboxDir = 'app/backend/data/inbox/';
  const dialog = referenceDialog(title, `
    <div>
      <p>收件箱 <code data-inbox-dir>${inboxDir}</code></p>
      <p class="hint">命名规则 ${INBOX_SLOT_KEYS.map((slot) =>
        `<code>&lt;资产ID&gt;_${slot}.png</code>`).join('、')}（系统按资产类型识别槽位，道具的使用状态可按需提供）</p>
    </div>
    <label>导出范围 <select class="ctl" data-export-scope>
      <option value="missing">仅导出缺封面/待补图资产</option>
      <option value="all">全部当前筛选资产</option>
    </select></label>
    <textarea class="ctl" rows="9" aria-label="Codex 提示词清单" readonly></textarea>
    <div class="row">
      <button class="btn" type="button" data-copy-inbox>复制清单给 Codex</button>
      <span class="hint" role="status" data-copy-status></span>
    </div>
    <div>
      <p class="hint">扫描会处理收件箱内所有可写的项目资产图片。同一槽位若已有旧图，会自动替换并清理旧图。</p>
      <button class="btn primary" type="button" data-scan-inbox>扫描收件箱并批量入库</button>
    </div>
    <div aria-live="polite" data-inbox-result></div>`);
  dialog.setAttribute('aria-label', title);
  const mode = dialog.querySelector('[data-export-scope]');
  const prompt = dialog.querySelector('textarea');
  const copy = dialog.querySelector('[data-copy-inbox]');
  const copyStatus = dialog.querySelector('[data-copy-status]');
  const scan = dialog.querySelector('[data-scan-inbox]');
  const result = dialog.querySelector('[data-inbox-result]');
  const onAssetList = () => projectId === store.currentId && currentViewId() === 'assets'
    && !getParam('assets') && wsIndex() === 0;

  function paintPrompt() {
    const tasks = sortShown(lastList).flatMap((asset) => {
      if (asset.project_id !== projectId && !(asset.project_id === null && store.isManager)) return [];
      const filled = new Set(asset.ref_images.map((path) => asset.image_purposes[path]));
      const slotMap = new Map(slotsForKind(asset.kind).map((slot) => [slot.key, slot]));
      const slotPurposes = INBOX_SLOTS_BY_KIND[asset.kind] || INBOX_SLOTS_BY_KIND.character;
      const files = Object.entries(slotPurposes)
        .filter(([, purpose]) => !slotMap.get(purpose)?.optional && (mode.value === 'all' || !filled.has(purpose)))
        .map(([slot, purpose]) => {
          const spec = slotMap.get(purpose)?.spec;
          return `${asset.id}_${slot}.png（${purpose}${spec ? ` · ${spec}` : ''}）`;
        });
      if (!files.length) return [];
      return [`资产 ID ${asset.id} · ${asset.name}（${asset.kind_label}）`,
        `目标文件：${files.join('、')}`,
        `一致性提示词：${asset.consistency_prompt || '（未填写）'}`].join('\n');
    });
    prompt.value = tasks.length
      ? [`请按下列资产的类型与一致性提示词逐张生成高清参考图（角色与道具使用干净白底或中性纯背景；场景使用纯环境空镜、严禁出现人物），严格遵守每个文件括号内的槽位要求、宽高比与最低分辨率要求（单张不超过 20MB），按指定名称保存为 PNG 放到 ${inboxDir}。`, ...tasks].join('\n\n')
      : '当前筛选范围内没有待导出的可写资产。';
    copy.disabled = !tasks.length;
    copyStatus.textContent = '';
  }

  mode.addEventListener('change', paintPrompt);
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(prompt.value);
      copyStatus.textContent = '已复制';
    } catch {
      prompt.select();
      copyStatus.textContent = document.execCommand('copy') ? '已复制' : '清单已选中，请手动复制';
    }
  });
  scan.addEventListener('click', async () => {
    if (projectId !== store.currentId) {
      result.textContent = '项目已切换，请重新打开 Codex 批图。';
      return;
    }
    scan.disabled = true;
    result.textContent = '正在扫描收件箱…';
    try {
      const { inbox_dir: resolvedDir, imported, skipped } = await api.assetImportInbox(projectId);
      inboxDir = resolvedDir;
      dialog.querySelector('[data-inbox-dir]').textContent = inboxDir;
      result.innerHTML = `<p>已入库 ${imported.length} 张 · 跳过 ${skipped.length} 个文件</p>
        ${imported.length ? `<ul>${imported.map((item) => `<li>#${item.asset_id} ${escapeHtml(item.asset_name)}
          · ${escapeHtml(item.purpose || INBOX_SLOTS_BY_KIND.character[item.slot] || '附加参考图')} · <code>${escapeHtml(item.path)}</code></li>`).join('')}</ul>` : ''}
        ${skipped.length ? `<ul>${skipped.map((item) => `<li><code>${escapeHtml(item.file)}</code>
          · ${escapeHtml(item.reason)}</li>`).join('')}</ul>` : ''}`;
      if (imported.length && onAssetList()) await renderView('assets');
      if (dialog.open && onAssetList()) paintPrompt();
    } catch (error) {
      result.textContent = `入库失败：${error.message}`;
    } finally {
      scan.disabled = false;
    }
  });
  dialog.addEventListener('close', () => {
    if (onAssetList()) document.getElementById('asset-codex-batch')?.focus({ preventScroll: true });
  }, { once: true });
  paintPrompt();
}

/** 卡片点开的绑定。网格重画后要再来一次，所以单独一条。 */
function bindCards(root) {
  root.querySelectorAll('[data-gap-asset]').forEach((btn) => {
    btn.addEventListener('click', (event) => {
      event.stopPropagation();
      const id = Number(btn.dataset.gapAsset);
      setAssetGapTarget(id, btn.dataset.gapPurpose, Number(btn.dataset.gapVariant) || null);
      openDetail('assets', id);
    });
  });
  root.querySelectorAll('[data-studio]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setStudioTarget(Number(btn.dataset.studio));
      setWsIndex(1);
      window.dispatchEvent(new CustomEvent('app:refresh'));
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
      syncBatchBar(root, sortShown(lastList));
    });
  });
  root.querySelectorAll('[data-open]').forEach((el) => {
    el.addEventListener('click', (e) => {
      if (e.target.closest('button, input, label') && e.target !== el) return;
      if (batchSelectMode) {
        const aid = Number(el.dataset.open);
        const chk = el.querySelector('[data-select-asset]');
        const next = !selectedAssetIds.has(aid);
        if (next) selectedAssetIds.add(aid);
        else selectedAssetIds.delete(aid);
        if (chk) chk.checked = next;
        el.classList.toggle('is-selected', next);
        syncBatchBar(root, sortShown(lastList));
        return;
      }
      openDetail('assets', Number(el.dataset.open));
    });
  });
  root.querySelectorAll('[data-preview]').forEach((image) => {
    image.addEventListener('click', (event) => {
      if (batchSelectMode) return;
      event.stopPropagation();
      openReferenceImage(image.dataset.preview, image.alt);
    });
  });
}

export default {
  async render() {
    const detailId = getParam('assets');
    if (detailId) return renderDetail(detailId);
    // 另外两个工作区各自成页：它们读的是同一批接口，但界面结构完全不同，
    // 塞进这一张卡片里只会让两边的显隐条件互相打架
    if (wsIndex() === 1) return studio.render();
    if (wsIndex() === 2) return triage.render();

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

    const episodeId = store.currentEpisodeId;
    const [assetResult, needsResult] = await Promise.allSettled([
      api.assets(project.id, kindCode() || undefined, scope),
      episodeId && store.can('doc:read') ? api.assetPreparation(episodeId) : Promise.resolve(null),
    ]);
    lastError = assetResult.status === 'rejected' ? (assetResult.reason?.message || '未知错误') : '';
    const needs = needsResult.status === 'fulfilled' ? needsResult.value : null;
    const variantNames = new Map((needs?.variants || []).map((row) => [row.id, row.name]));
    const byAsset = new Map();
    for (const row of needs?.missing_purposes || []) {
      if (!byAsset.has(row.asset_id)) byAsset.set(row.asset_id, new Map());
      byAsset.get(row.asset_id).set(`${row.variant_id}/${row.purpose_key}`, {
        ...row, variant_name: variantNames.get(row.variant_id),
      });
    }
    const list = assetResult.status === 'fulfilled' ? assetResult.value.map((asset) => ({
      ...asset, missingPurposes: [...(byAsset.get(asset.id)?.values() || [])],
    })) : [];
    const shown = sortShown(list);
    lastList = list;
    const stats = {
      total: list.length,
      character: list.filter((a) => a.kind === 'character').length,
      scene: list.filter((a) => a.kind === 'scene').length,
      prop: list.filter((a) => a.kind === 'prop').length,
      incomplete: list.filter((a) => { const g = gaps(a); return g.noImg || g.noPrompt || g.requested.length; }).length,
      global: list.filter((a) => a.project_id === null).length,
    };
    const canWrite = store.can('asset:write');
    // 空态要分清"这一页没有"和"这个 project 真的还没有"：类型与范围也是筛选条件，
    // 只看关键词就把"场景里没有"说成"还没有资产"，人会以为数据丢了
    const filtering = Boolean(keyword.trim() || complete || kindCode() || scope !== 'all');

    const chips = KINDS.map((k) => `
      <button type="button" class="chip ${kind === k.code ? 'blue' : 'plain'}"
              data-kind="${escapeHtml(k.code)}">${k.label}</button>`).join('');
    const scopeChips = Object.entries(SCOPE_LABELS).map(([key, label]) => `
      <button type="button" class="chip ${scope === key ? 'blue' : 'plain'}"
              data-scope="${key}">${label}</button>`).join('');
    const completeChips = Object.entries(COMPLETE_LABELS).map(([key, label]) => {
      const tip = COMPLETE_TITLES[key] ? ` title="${escapeHtml(COMPLETE_TITLES[key])}"` : '';
      return `
      <button type="button" class="chip ${complete === key ? 'blue' : 'plain'}"
              data-complete="${key}"${tip}>${label}</button>`;
    }).join('');

    return `
    <section class="view on">
      <div class="page-head">
        <h1>资产中心</h1>
        <p>${escapeHtml(project.name)} · 定妆图与一致性提示词只在这里改，镜头只引用</p>
        <div class="right">
          ${canWrite && store.can('job:submit') ? '<button type="button" class="btn" id="btn-batch-draw" title="一键批量随机抽卡并提交后台生图队列">🎲 批量抽卡</button>' : ''}
          <button type="button" class="btn" id="btn-character-qa" title="自动扫描当前项目角色图：检测表情撞脸、发冠贴顶裁切与视图缺失">🔍 形象质检</button>
          ${canWrite ? `<button type="button" class="btn${batchSelectMode ? ' primary' : ''}" id="asset-batch-toggle">${batchSelectMode ? '退出批量' : '☑️ 批量管理'}</button>` : ''}
          ${canWrite ? '<button type="button" class="btn" id="asset-codex-batch">Codex 批图</button>' : ''}
          ${canWrite ? '<button class="btn primary" id="btn-new-asset">新建资产</button>' : ''}
          ${subChipRow(WS_LABELS, wsIndex())}
        </div>
      </div>

      <div class="asset-stats">
        <span><b>${stats.total}</b> 条${kindCode() || scope !== 'all' ? '（当前筛选）' : '可见资产'}</span>
        <span class="t-dim">角色 ${stats.character} · 场景 ${stats.scene} · 道具 ${stats.prop}</span>
        <span class="t-dim">其中全局 ${stats.global}</span>
        ${stats.incomplete ? `<button type="button" class="chip amber" data-quick-complete="incomplete" title="点击筛出待完善资产">${stats.incomplete} 条待完善</button>`
                           : '<span class="chip green">都已完善</span>'}
        ${workerChip()}
      </div>

      <div class="card">
        <div class="card-head">
          <h2>资产</h2><span class="sub" id="asset-count">${shown.length} / ${list.length} 条</span>
          <div class="right asset-head-tools">
            <div class="asset-view-toggle" role="group" aria-label="显示模式">
              <button type="button" class="btn xs${viewMode === 'list' ? ' primary' : ''}" data-view-mode="list">列表</button>
              <button type="button" class="btn xs${viewMode === 'grid' ? ' primary' : ''}" data-view-mode="grid">卡片</button>
            </div>
            <input id="asset-search" class="ctl sm" placeholder="搜名称、标签、别名、提示词"
                   value="${escapeHtml(keyword)}">
            ${store.currentEpisodeId && store.can('doc:read')
              ? '<button class="btn sm" id="asset-preparation">本场待备素材</button>' : ''}
          </div>
        </div>
        <div class="card-body asset-filters" id="asset-filters">
          <span class="note">类型</span>${chips}
          <span class="note">范围</span>${scopeChips}
          <span class="note">状态</span>${completeChips}
          <span class="note">排序</span>
          <select id="asset-sort" class="ctl sm">
            <option value="updated"${sortBy === 'updated' ? ' selected' : ''}>最近修改</option>
            <option value="name"${sortBy === 'name' ? ' selected' : ''}>名称</option>
          </select>
        </div>
        ${needsResult.status === 'rejected' ? '<p class="hint">当前集用途缺项暂无法读取。</p>' : ''}
        <div id="asset-active-host">${activeFiltersHtml()}</div>
        ${canWrite ? `<div class="card-body" id="asset-batch-bar" style="padding:8px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:8px;flex-wrap:wrap"${batchSelectMode ? '' : ' hidden'}>
          <b id="asset-batch-selected-count" style="font-size:13px">已选 ${selectedAssetIds.size} 项</b>
          <button type="button" class="btn xs" id="asset-batch-select-shown">全选当前筛出</button>
          <button type="button" class="btn xs" id="asset-batch-clear-sel">清空选择</button>
          <button type="button" class="btn xs danger" id="asset-batch-delete-btn"${selectedAssetIds.size ? '' : ' disabled'}>${selectedAssetIds.size ? `🗑️ 删除所选 (${selectedAssetIds.size})` : '🗑️ 删除所选'}</button>
          <span class="t-dim" style="font-size:12px">提示：已被分镜引用的资产会自动跳过保护，不会强制删除。</span>
        </div>` : ''}
        <div class="card-body" id="asset-grid-box">
          ${gridHtml(shown, list.length, filtering, canWrite)}
        </div>
      </div>
    </section>`;
  },

  mount(root) {
    const detailId = getParam('assets');
    if (detailId) return mountDetail(root, detailId);
    if (wsIndex() === 1) return studio.mount(root);
    if (wsIndex() === 2) return triage.mount(root);

    // 工作区切换器（窄屏才可见）：它改的是二级导航，与侧栏同一个值。
    // **必须带 refresh()**：≤860px 时侧栏那一层整块隐藏（app.css 的 .nav-sub），
    // 这一排 chip 是唯一的出口；只写 setWsIndex 就是"点了没反应、下次刷新莫名跳过去"
    // ——全仓八处 bindSubChips 只有这一处漏了（本轮修的第四条）。
    bindSubChips(root, (i) => { setWsIndex(i); window.dispatchEvent(new CustomEvent('app:refresh')); });

    const toDetail = root.querySelector('#assets-topick');
    toDetail?.addEventListener('click', () => {
      window.dispatchEvent(new CustomEvent('app:go', { detail: 'projects' }));
    });
    if (detailId || !store.current) return;

    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    root.querySelector('#asset-codex-batch')?.addEventListener('click', openCodexBatch);
    root.querySelector('#asset-preparation')?.addEventListener('click', openAssetPreparation);
    const searchEl = root.querySelector('#asset-search');
    const filters = root.querySelector('#asset-filters');

    searchEl?.addEventListener('input', () => {
      keyword = searchEl.value;
      // 只重画网格：搜索词命中的是已经拿到手的那一批，回一次库、重渲染一次整页
      // 都是白付的钱，而重渲染会把焦点从人正在敲的这一个框上摘走。
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-sort')?.addEventListener('change', (e) => {
      sortBy = e.target.value;
      paintGrid(root, lastList);
    });
    root.querySelectorAll('[data-view-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextMode = btn.dataset.viewMode === 'grid' ? 'grid' : 'list';
        if (nextMode === viewMode) return;
        viewMode = nextMode;
        try { window.localStorage.setItem('fv.assets.view_mode', viewMode); } catch { /* ignore */ }
        root.querySelectorAll('[data-view-mode]').forEach((b) => {
          b.classList.toggle('primary', b.dataset.viewMode === viewMode);
        });
        paintGrid(root, lastList);
      });
    });
    // 「重试」「清除筛选」不在这里绑——它们是网格里的节点，随每次重画换新，
    // 绑定住在 paintGrid 末尾（见 bindGridHelp 那段注释）

    // 类型只是本页的查询条件，不进侧栏：侧栏那一层现在是工作区。
    // 范围与状态同理，三个都留在模块变量里，切页回来还在。
    // 这三个要走整页刷新：范围与类型是**服务端**的过滤条件，不是本地筛筛就完事。
    filters?.querySelectorAll('[data-kind]').forEach((el) => {
      el.addEventListener('click', () => { saveKindFilter(el.dataset.kind); refresh(); });
    });
    filters?.querySelectorAll('[data-scope]').forEach((el) => {
      el.addEventListener('click', () => { scope = el.dataset.scope; refresh(); });
    });
    filters?.querySelectorAll('[data-complete]').forEach((el) => {
      el.addEventListener('click', () => { complete = el.dataset.complete; refresh(); });
    });
    root.querySelector('[data-quick-complete]')?.addEventListener('click', (e) => {
      complete = e.currentTarget.dataset.quickComplete || '';
      refresh();
    });
    root.querySelector('[data-clear-inline]')?.addEventListener('click', () => {
      keyword = ''; complete = ''; scope = 'all'; saveKindFilter('');
      refresh();
    });

    // 卡片：整块可点，标题是真按钮（键盘停得住）。卡内若有别的控件要记得 stopPropagation
    bindCards(root);
    root.querySelector('#asset-batch-toggle')?.addEventListener('click', () => {
      batchSelectMode = !batchSelectMode;
      if (!batchSelectMode) selectedAssetIds.clear();
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-select-shown')?.addEventListener('click', () => {
      sortShown(lastList).forEach((item) => selectedAssetIds.add(item.id));
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-clear-sel')?.addEventListener('click', () => {
      selectedAssetIds.clear();
      paintGrid(root, lastList);
    });
    root.querySelector('#asset-batch-delete-btn')?.addEventListener('click', async (e) => {
      const ids = Array.from(selectedAssetIds);
      if (!ids.length) return;
      const go = await confirmDanger({
        title: `批量删除 ${ids.length} 个资产`,
        okText: '确认删除',
        body: `<p>确定要删除选中的 <b>${ids.length}</b> 个资产及其参考图文件吗？此操作不可撤销。</p><p class="t-dim">正被分镜引用的资产，或您无权修改的全局资产将被安全跳过。</p>`,
      });
      if (!go) return;
      let out = null;
      const ok = await run('批量删除资产', async () => {
        out = await api.batchDeleteAssets(store.currentId, ids);
      }, { btn: e.currentTarget });
      if (!ok || !out) return;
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

    /* ---------- 批量抽卡工作台弹窗 ---------- */
    root.querySelector('#btn-batch-draw')?.addEventListener('click', () => {
      openBatchDrawDialog({
        projectId: store.currentId,
        project: store.current,
        onComplete: () => refresh(),
      });
    });

    root.querySelector('#btn-character-qa')?.addEventListener('click', () => {
      openCharacterQaDialog({ projectId: store.currentId });
    });

    /* ---------- 新建资产（直接进入空白详情建档页） ---------- */
    root.querySelector('#btn-new-asset')?.addEventListener('click', () => {
      setNewAssetKind(kindCode() || 'character');
      openDetail('assets', 'new');
    });
  },
};
