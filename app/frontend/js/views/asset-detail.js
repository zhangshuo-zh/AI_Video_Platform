import { preparation } from '../workspace/preparation.js';
import { affectedShots } from '../workspace/asset-inspector.js';
import { bindAssetModels, CONCEPT_BY_KIND, PROP_GENERATION_MODES, renderCharacterTools, textModelOptions } from './asset-detail-models.js';
import { bindAssetAiEditor } from './asset-detail-ai.js';
import { bindAssetGenerationDialogs, completeCoverMeta, supportsViewTemplate } from './asset-detail-generation.js';
import { bindAssetForm, ATTR_FIELDS_BY_KIND } from './asset-detail-form.js';
import { bindAssetVariants } from './asset-detail-variants.js';
import { bindAssetReferences, pendingImages, clearPendingImages, uploadPendingImages } from './asset-detail-references.js';
import { bindAssetJobDrawer } from './asset-job-drawer.js';
import { generationRequestKey } from './generation-steps.js';
import { watchAssetGenerations } from './asset-generation-watch.js';
import { openCharacterAppearances } from './asset-appearances.js';
import { openReferenceUsage } from './asset-reference-usage.js';
import { canChangeAsset as canEditAsset } from './asset-readiness.js';
import { openAssetGallery, referenceActions, bindReferenceActions } from './asset-reference-actions.js';
import { assignReferenceSlots } from './asset-reference-slots.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import { bindModalDismiss, openModal, escapeHtml, formatMoney, run, safeOpenUrl } from '../util.js';
import { jobTone, publicStatus } from '../validation.js';
import { gotoEntry } from '../goto.js';
import { getParam } from '../navstate.js';
import { closeDetail, openDetail } from '../router.js';
import { setAssetDetailSection, setNewAssetKind, takeAssetEntry, takeAssetViewPlan, viewPlanSource } from './asset-entry.js';
import { ASSET_KIND_LABELS } from '../enums.js';


/**
 * 资产详情。由 assets.js 在地址带 `a<id>` 时调起来——它不是一个独立模块，
 * 所以不往 views/index.js 里注册，也不进侧栏。
 *
 * 五条口径：
 * - 基本信息一次整体提交（PUT），同一个字段不在两处各给一个编辑入口。
 * - 全局资产人人可读，只有管理员可改可删；界面上的按钮按这个显隐，
 *   真正的门在服务端（access.ensure_asset）。
 * - 关联分镜只读＋跳转，不在这里改镜头。
 * - 被引用的资产不给删。这里不藏这个事实：删除弹窗直接把引用数摆出来。
 * - **这一页全是已保存的正式资料**。生成中的作业与还没导入的候选只**显示**，
 *   要改设定、要存图，都跳到资产创作那一页——同一个字段不在两个地方各写一次。
 */
let cache = null;   // 本次挂载拿到的资产、引用、档案与形态，mount 里复用，不再跑第二趟
let refs = [];
let renderSnapSeq = 0;
const renderSnapshots = new Map();
const TURNAROUND_STORAGE_KEY = 'avp.turnaround.pending';
function loadTurnaroundPending() {
  try {
    const raw = JSON.parse(window.localStorage.getItem(TURNAROUND_STORAGE_KEY) || '[]');
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}
function saveTurnaroundPending(list) {
  pendingTurnaroundJobs = list;
  try {
    if (list.length) window.localStorage.setItem(TURNAROUND_STORAGE_KEY, JSON.stringify(list));
    else window.localStorage.removeItem(TURNAROUND_STORAGE_KEY);
  } catch { /* ignore storage restrictions */ }
}

const turnaroundJobLabels = new Map();
function rememberTurnaroundJobLabels(items) {
  for (const item of items || []) {
    const label = item?.label || item?.purpose;
    if (item?.jobId && label) turnaroundJobLabels.set(Number(item.jobId), label);
  }
}

function getPendingFollowupsForAsset(assetId, steps = null, gens = null) {
  if (!assetId) return [];
  const items = [];
  const stepList = Array.isArray(steps) ? steps : [];
  if (stepList.length) {
    const genMap = new Map((Array.isArray(gens) ? gens : []).map((g) => [Number(g.job_id), g]));
    const leadByBatch = new Map();
    for (const s of stepList) {
      if (s.job_id && !leadByBatch.has(s.batch_id)) leadByBatch.set(s.batch_id, s);
    }
    for (const step of stepList) {
      if (step.status !== 'waiting' || step.job_id) continue;
      const lead = step.template ? null : leadByBatch.get(step.batch_id);
      const leadGen = lead?.job_id ? genMap.get(Number(lead.job_id)) : null;
      items.push({
        parent: { jobId: lead?.job_id || null, variantId: step.variant_id || null },
        spec: {
          label: step.label,
          template: step.template,
          purpose: step.purpose,
          execution_mode: leadGen?.execution_mode || '',
          provider_code: leadGen?.provider_code || '',
          model_code: leadGen?.model_code || '',
          params: { checkpoint: leadGen?.checkpoint || '', lora: leadGen?.lora || '' },
        },
      });
    }
  }
  for (const item of pendingTurnaroundJobs) {
    if (item.assetId !== assetId || item.imported) continue;
    if (item.status === 'failed' || item.status === 'canceled') continue;
    if (!Array.isArray(item.followupSpecs) || !item.followupSpecs.length) continue;
    for (const spec of item.followupSpecs) {
      items.push({ parent: item, spec });
    }
  }
  return items;
}

function countUnsubmittedSteps(assetId, steps = null) {
  const stepList = Array.isArray(steps) ? steps : [];
  const durablePending = stepList.filter(
    (s) => !s.job_id && !['imported', 'failed', 'blocked', 'superseded'].includes(s.status),
  ).length;
  const legacyPending = getPendingFollowupsForAsset(assetId, null).length;
  return durablePending + legacyPending;
}

function formatRecentGensCount(gensCount, assetId, steps = null) {
  const pendingCount = getPendingFollowupsForAsset(assetId, steps).length;
  return pendingCount ? `${gensCount} 条（+${pendingCount} 待接力） · 只读` : `${gensCount} 条 · 只读`;
}

function renderRecentGensMarkup(gens, assetId = null, steps = null) {
  const allGens = Array.isArray(gens) ? gens : [];
  if (Array.isArray(steps) && steps.length) {
    rememberTurnaroundJobLabels(steps.map((s) => ({ jobId: s.job_id, label: s.label, purpose: s.purpose })));
  }
  const pendingFollowups = getPendingFollowupsForAsset(assetId, steps, allGens);
  const isOldRetry = (j) => j.superseded_by_job_id != null && j.status !== 'succeeded';
  const activeGens = allGens.filter((j) => !isOldRetry(j));
  const oldGens = allGens.filter(isOldRetry);
  const genRowHtml = (j) => {
    const slotLabel = turnaroundJobLabels.get(Number(j.job_id)) || '';
    const titleText = `${j.operation_label || j.operation}${slotLabel ? ` · ${slotLabel}` : ''}`;
    const when = j.finished_at || j.created_at || '';
    const snapshot = steps?.find((step) => step.job_id === j.job_id)?.template;
    const metaParts = [
      `作业 #${j.job_id}`,
      snapshot ? `补侧背面 v${snapshot.version}` : '',
      `${j.execution_mode === 'cloud' ? '云端' : '本地'} ${j.provider_code || ''}/${j.model_code || ''}`,
      j.checkpoint ? `权重 ${j.checkpoint}` : '',
      j.lora ? `风格 ${j.lora}` : '',
      when ? `时间 ${when}` : '',
      j.cost_micros ? `预计 ${formatMoney(j.cost_micros, j.currency)}` : '',
      j.target_variant_id ? `形态 #${j.target_variant_id}` : '',
      j.superseded_by_job_id ? `已重投 → #${j.superseded_by_job_id}` : '',
    ].filter(Boolean);
    return `
    <div class="ad-ref">
      <div>
        <div class="t-strong">${escapeHtml(titleText)}
          <span class="chip ${jobTone(j.status)}" title="${escapeHtml(j.status_label || j.status)}">${escapeHtml(publicStatus(j.status))}</span></div>
        <p class="t-dim">${escapeHtml(metaParts.join(' · '))}</p>
      </div>
      <button type="button" class="btn xs" data-ad-job-open="${j.job_id}">查看</button>
    </div>`;
  };
  const pendingRowHtml = ({ parent, spec }) => {
    const p = spec.params || {};
    const metaParts = [
      spec.template ? `补侧背面 v${spec.template.version} · 参考封面定妆照`
        : (parent.jobId ? `依赖作业 #${parent.jobId} 完成后自动提交` : '等待前置作业完成后自动提交'),
      spec.provider_code ? `${spec.execution_mode === 'cloud' ? '云端' : '本地'} ${spec.provider_code || ''}/${spec.model_code || ''}` : '',
      p.checkpoint ? `权重 ${p.checkpoint}` : '',
      p.lora ? `风格 ${p.lora}` : '',
      parent.variantId ? `形态 #${parent.variantId}` : '',
    ].filter(Boolean);
    return `
    <div class="ad-ref">
      <div>
        <div class="t-strong">资产图像候选 · ${escapeHtml(spec.label || spec.purpose || '接力视角')}
          ${spec.template ? '<span class="chip gray">待派单</span>'
            : '<span class="chip gray" title="等待前置参考图生成完成后自动入队">等待前置完成</span>'}</div>
        <p class="t-dim">${escapeHtml(metaParts.join(' · '))}</p>
      </div>
      <span class="t-dim" style="font-size:var(--ui-size-aux)">${spec.template ? '已确认' : '待自动接力'}</span>
    </div>`;
  };
  const pendingSuffix = pendingFollowups.length ? ` · 另有 ${pendingFollowups.length} 条待提交任务` : '';
  const summaryText = allGens.length || pendingFollowups.length
    ? (oldGens.length
      ? `共 ${activeGens.length} 条记录（另有 ${oldGens.length} 条已重投的旧失败记录）${pendingSuffix}`
      : `共 ${allGens.length} 条生成记录${pendingSuffix}`)
    : '暂无生成记录（产物需在「资产创作」显式存入）';
  const bodyHtml = allGens.length || pendingFollowups.length
    ? `${pendingFollowups.map(pendingRowHtml).join('')}
       ${activeGens.map(genRowHtml).join('')}
       ${oldGens.length ? `<details class="ad-fold" data-ad-old-gens style="margin-top:8px">
         <summary class="ad-fold-sum">已重投的旧失败记录（${oldGens.length} 条）</summary>
         <div class="ad-fold-body">${oldGens.map(genRowHtml).join('')}</div>
       </details>` : ''}`
    : '<p class="t-dim">暂无记录。图像生成成功后需预览并显式存入资产。</p>';
  return `<summary class="ad-fold-sum">${summaryText}</summary><div class="ad-fold-body">${bodyHtml}</div>`;
}

let pendingTurnaroundJobs = loadTurnaroundPending(); // [{ assetId, jobId, purpose, label, status, imported, importError, error }] 创建角色后待自动挂入标准槽位的生成作业
rememberTurnaroundJobLabels(pendingTurnaroundJobs);
let activeDetailMountToken = 0;
function trackTurnaroundJobs(submitted) {
  rememberTurnaroundJobLabels(submitted);
  const slotKey = ({ assetId, variantId, purpose }) => `${assetId}:${variantId || 0}:${purpose}`;
  const slots = new Set(submitted.map(slotKey));
  saveTurnaroundPending([...pendingTurnaroundJobs.filter((item) => !slots.has(slotKey(item))), ...submitted]);
}

async function enqueueTurnaround(projectId, assetId, variantId, steps, intent = null) {
  const request = {
    ...(intent || { request_key: generationRequestKey() }),
    variant_id: variantId,
    steps,
  };
  try {
    return await api.enqueueAssetGeneration(projectId, assetId, request);
  } catch (err) {
    if (!err.outcomeUnknown) throw err;
    return api.enqueueAssetGeneration(projectId, assetId, request);
  }
}
let pendingTurnaroundNotice = null; // { assetId, kind, text } 创建后跳转到详情页时展示的三视图提交反馈
let activeSection = 'basic';
let activeSectionAssetKey = null;
let keepDrawCardAssetId = null; // 生成角色设定集后保持抽卡面板展开，方便连续重抽或再抽新角色
const imageUrl = (path) => `/files/${path}`;

function renderReferenceMiniStrip(slots) {
  if (!slots.length) return '';
  return `<div class="ad-ref-mini-strip" id="ad-ref-mini-strip" role="group" aria-label="当前参考图">
    ${slots.map(({ label, path }) => `<button type="button" class="ad-ref-mini-item" data-switch-tab="refs"
      aria-label="${escapeHtml(label)}（${path ? '已添加' : '待补'}） · 查看参考图">
      <span class="ad-ref-mini-thumb${path ? '' : ' is-empty'}">${path
        ? `<img src="${escapeHtml(imageUrl(path))}" alt="" loading="lazy"><span class="ad-ref-mini-check" aria-hidden="true">✓</span>`
        : '<span aria-hidden="true">+</span>'}</span>
      <span>${escapeHtml(label)}</span>
    </button>`).join('')}
  </div>`;
}

async function loadModels(asset, signal) {
  if (!store.currentId || !canEditAsset(asset) || !store.can('job:submit')) return { textOptions: [], imageOptions: [] };
  const rows = await api.providerOptions({ includeUnregistered: true, signal });
  return {
    textOptions: rows.filter((o) => o.capability === 'text'),
    imageOptions: rows.filter((o) => o.capability === 'image'),
  };
}

async function load(id, signal) {
  let asset = null;
  try {
    asset = await api.asset(id, { signal });
  } catch (err) {
    return { error: err.message || '读不到这条资产', status: err.status };
  }
  if (signal?.aborted) return null;
  const [shotsRes, profileRes, variantsRes, gensRes, impactRes, optsRes, stepsRes] = await Promise.allSettled([
    api.assetShots(id, { signal }),
    asset.kind === 'character' ? api.assetProfile(id, { signal }) : Promise.resolve(null),
    api.assetVariants(id, { signal }),
    store.currentId && store.can('job:read') ? api.assetGenerations(store.currentId, id, 50, { signal }) : Promise.resolve([]),
    asset.ref_shot_count > 0 ? api.assetImpact(id, { signal }) : Promise.resolve(null),
    loadModels(asset, signal),
    store.currentId && store.can('job:read') && (asset.project_id == null || asset.project_id === store.currentId)
      ? api.assetGenerationSteps(store.currentId, id, { signal }) : Promise.resolve([]),
  ]);
  // 读失败不演成"没有镜头引用它"：那会让人以为这条资产可以放心删
  const shots = shotsRes.status === 'fulfilled' ? shotsRes.value : [];
  const refsError = shotsRes.status === 'rejected' ? (shotsRes.reason?.message || String(shotsRes.reason)) : '';
  // 人物档案与命名形态是附属信息：读不到不挡住这一页，但原因要说出来
  const profile = profileRes.status === 'fulfilled' ? profileRes.value : null;
  const profileError = profileRes.status === 'rejected' ? (profileRes.reason?.message || String(profileRes.reason)) : '';
  const variants = variantsRes.status === 'fulfilled' ? variantsRes.value : [];
  const variantsError = variantsRes.status === 'rejected' ? (variantsRes.reason?.message || String(variantsRes.reason)) : '';
  // 最近生成记录：刷新后"我刚跑的那两条"还要看得见，读的是 job 表而不是浏览器记忆。
  const gens = gensRes.status === 'fulfilled'
    ? (gensRes.value || []).filter((j) => j.target_asset_id === id)
    : [];
  const gensError = gensRes.status === 'rejected' ? (gensRes.reason?.message || String(gensRes.reason)) : '';
  const impact = impactRes.status === 'fulfilled' ? impactRes.value : null;
  return { asset, shots, refsError, profile, profileError, variants, variantsError,
    steps: stepsRes.status === 'fulfilled' ? stepsRes.value : [],
    stepsError: stepsRes.status === 'rejected' ? (stepsRes.reason?.message || '暂时无法读取') : '',
    gens, gensError, impact,
    ...(optsRes.status === 'fulfilled' ? optsRes.value : { optionsError: true, textOptions: [], imageOptions: [] }),
  };
}

function renderAppearanceAttrFields(attrs, { kind, canEdit, canAi }) {
  const safeAttrs = attrs && typeof attrs === 'object' ? attrs : {};
  return ATTR_FIELDS_BY_KIND[kind].map(({ key, label, placeholder }) => {
    const val = escapeHtml(safeAttrs[key] || '');
    const rerollBtn = canEdit && canAi
      ? `<button type="button" class="btn xs ad-attr-reroll" data-reroll-attr="${key}" title="保留其他属性，仅重骰「${label}」"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-retry"/></svg>重骰</button>`
      : '';
    return `
      <div class="ad-attr-field">
        <div class="ad-attr-label-row">
          <label for="ad-attr-${key}">${label}</label>
          ${rerollBtn}
        </div>
        <input id="ad-attr-${key}" class="ctl" data-attr-key="${key}" maxlength="200"
               value="${val}" placeholder="${placeholder}"${canEdit ? '' : ' disabled'}>
      </div>`;
  }).join('');
}

function renderAppearanceAttrsCard(attrs, options) {
  const { kind, canEdit } = options;
  return `
    <div class="ad-field ad-field-full ad-attrs-card" id="ad-attrs-card">
      <div class="ad-attrs-head">
        <div>
          <span class="ad-attrs-title">${kind === 'character' ? '外貌' : ASSET_KIND_LABELS[kind]}属性拆解</span>
          <span class="ad-attrs-sub">随机生成可自动填充，也可单独微调或重骰</span>
        </div>
        ${canEdit ? `
          <div class="ad-attrs-acts">
            <label class="chk ad-attrs-sync-chk">
              <input type="checkbox" id="ad-attrs-auto-sync" checked>
              <span>变动时同步提示词</span>
            </label>
          </div>` : ''}
      </div>
      <div class="ad-attrs-grid">${renderAppearanceAttrFields(attrs, options)}</div>
      <p class="ad-character-status" id="ad-attrs-status" role="status"></p>
    </div>`;
}

export async function renderDetail(id, { signal, fromExtract } = {}) {
  const isNew = id === 'new';
  const viewPlan = takeAssetViewPlan(id);
  const existing = isNew ? null : await load(id, signal);
  const models = isNew ? await loadModels(null, signal).catch(() => ({
    optionsError: true, textOptions: [], imageOptions: [],
  })) : null;
  if (signal?.aborted) return '';
  const entry = existing?.error ? {} : takeAssetEntry(id);
  const extracted = fromExtract?.assetId === id && !fromExtract.studio;
  if (extracted) {
    entry.section = fromExtract.variantId ? 'profile' : 'basic';
    entry.formId = fromExtract.variantId;
    entry.gap = null;
  }
  const data = isNew ? {
    isNew: true,
    asset: {
      id: null, project_id: store.currentId, kind: entry.kind,
      kind_label: ASSET_KIND_LABELS[entry.kind] || '角色',
      name: '', summary: '', consistency_prompt: '', tags: [], aliases: [],
      appearance_attrs: {}, ref_images: [], ref_shot_count: 0, image_purposes: {}, version: '',
      created_at: '', updated_at: '',
    },
    shots: [], refsError: '', profile: null, profileError: '',
    variants: [], variantsError: '', gens: [], gensError: '', impact: null,
    ...models,
  } : existing;
  data.gap = entry.gap;
  data.formId = entry.formId;
  data.viewPlan = extracted ? null : viewPlan;
  const snapToken = String(++renderSnapSeq);
  renderSnapshots.set(snapToken, data);
  if (renderSnapshots.size > 8) {
    const oldest = renderSnapshots.keys().next().value;
    if (oldest !== undefined) renderSnapshots.delete(oldest);
  }
  const localRefs = data.shots || [];
  const variants = data.variants || [];

  if (data.error) {
    return `
    <section class="view on" data-ad-snap="${snapToken}">
      <div class="page-head"><h1>资产详情</h1></div>
      <div class="card"><div class="empty">
        <div class="empty-t">打不开这条资产</div>
        <p>${escapeHtml(data.error)}${data.status === 404 ? '（可能已被删除）' : ''}</p>
        <p>${data.status === 404 ? '' : '<button class="btn primary" data-ad-retry>重试</button>'}
          <button class="btn" data-back>返回资产列表</button></p>
      </div></div>
    </section>`;
  }

  const a = data.asset;
  const referenceSlots = isNew ? null : assignReferenceSlots(a.kind, a.ref_images, a.image_purposes);
  const isGlobal = a.project_id === null;
  const impactShots = (data.impact && data.impact.shots) || [];
  const impactMap = new Map(impactShots.map((item) => [Number(item.shot_id), item]));
  const impactCounts = data.impact?.counts || null;
  const signedCount = impactShots.filter((item) => item.signed).length;
  // 能不能改：全局要管理员，项目要 asset:write（服务端同样判一遍）
  const canEdit = canEditAsset(a);
  const gap = data.gap;
  const gapUpload = (target) => `<div class="ad-slot-bar" data-ad-gap-destination>
    <b>${target.purpose ? '待补 · ' + escapeHtml(target.purpose) : '此形态还没有图'}</b>
    ${canEdit ? `<label class="btn xs primary">${target.purpose ? '上传此用途参考图' : '为此形态上传首图'}
      <input type="file" accept="image/png,image/jpeg,image/webp" data-ad-gap-upload
        data-purpose="${escapeHtml(target.purpose)}" data-variant="${target.variantId ?? ''}" hidden>
    </label>` : ''}
  </div>`;

  // 译名从 enums.js 取（2026-11-10 统一为「角色」）：这里原来又抄了一份，
  // 三处副本迟早会和 `ASSET_KINDS` 分叉。
  const kindOptions = Object.entries(ASSET_KIND_LABELS)
    .map(([v, l]) => `<option value="${v}"${a.kind === v ? ' selected' : ''}>${l}</option>`).join('');

  const sectionAssetKey = isNew ? 'new' : String(id);
  if (activeSectionAssetKey !== sectionAssetKey) {
    activeSection = 'basic';
    activeSectionAssetKey = sectionAssetKey;
  }
  activeSection = entry.section ?? activeSection;
  const validSections = isNew ? ['basic', 'refs'] : ['basic', 'refs', 'profile', 'usage'];
  if (!validSections.includes(activeSection)) activeSection = 'basic';
  const refCount = isNew ? pendingImages.length : (a.ref_images || []).length;
  const usageCount = (data.gens || []).length + countUnsubmittedSteps(a.id, data.steps) + localRefs.length;
  const secTabs = isNew
    ? [
      { key: 'basic', label: '基本信息' },
      { key: 'refs', label: '参考图', count: refCount },
    ]
    : [
      { key: 'basic', label: '基本信息' },
      { key: 'refs', label: '参考图', count: refCount },
      { key: 'profile', label: a.kind === 'character' ? '档案与形态' : '命名形态', count: variants.length },
      { key: 'usage', label: '生成与引用', count: usageCount },
    ];

  const canDraw = canEdit && store.can('job:submit') && store.currentId && !data.optionsError;
  const drawHidden = !isNew && keepDrawCardAssetId !== a.id;
  const drawLabel = a.kind === 'character' ? '角色人设与设定图' : `${CONCEPT_BY_KIND[a.kind].title}生成`;
  const characterTools = canDraw ? renderCharacterTools(data, isNew, drawHidden) : { persona: '', images: '' };

  return `
    <section class="view on" data-ad-snap="${snapToken}">
      <div class="page-head ad-page-head">
        <h1><button class="crumb" data-back>资产中心</button>
          <span class="crumb-sep">›</span> ${isNew ? '新建资产' : escapeHtml(a.name)}</h1>
        <p>${isNew
          ? '填写基本信息，也可在「参考图」预选图片'
          : `${a.kind_label} · ${isGlobal ? '全局资产池（各项目共享引用，不属于单个项目）'
             : '本项目资产'} · ${a.ref_images.length} 张参考图 · 被 ${a.ref_shot_count} 条镜头引用`}</p>
        <div class="right">
          ${!isNew && canEdit ? `<button type="button" class="btn" id="ad-new-draw" title="保留当前${escapeHtml(a.kind_label)}，直接开启一张新${escapeHtml(a.kind_label)}设定页">另建一个${escapeHtml(a.kind_label)}</button>` : ''}
          ${!isNew && canEdit ? '<button class="btn danger" id="ad-del">删除</button>' : ''}
          ${canEdit ? `<button class="btn primary" id="ad-save">${isNew ? '保存并创建' : '保存'}</button>` : ''}
        </div>
      </div>

      <div class="ad-sec-tabs" role="tablist" aria-label="切换展示板块">
        ${secTabs.map((t) => `<button type="button" class="ad-sec-tab${activeSection === t.key ? ' on' : ''}" role="tab" aria-selected="${activeSection === t.key ? 'true' : 'false'}" data-ad-tab="${t.key}">${escapeHtml(t.label)}${typeof t.count === 'number' ? ` <span class="ad-sec-cnt">${t.count}</span>` : ''}</button>`).join('')}
      </div>

      <div class="ad-panel" data-ad-panel="basic"${activeSection === 'basic' ? '' : ' hidden'}>
        ${data.optionsError ? `<div class="bar warn" role="alert">模型列表暂时无法读取，仍可编辑基本信息。
          <button class="btn sm" data-ad-retry>重新加载</button></div>` : ''}
        ${(characterTools.persona || characterTools.images) ? `
        <div class="card" id="ad-gen-studio-card">
          <div class="card-head"><h2 id="ad-gen-studio-title">AI ${a.kind_label}生成台</h2>
            <span class="sub" id="ad-gen-studio-sub">${a.kind === 'character' ? '随机人设抽卡与设定图生成' : `随机生成${CONCEPT_BY_KIND[a.kind].title}`}</span>
            <div class="right">
              <button type="button" class="btn sm" id="ad-studio-collapse" aria-expanded="${!drawHidden}">${drawHidden ? '展开生成台' : '收起生成台'}</button>
            </div>
          </div>
          <div class="card-body ad-studio-body" id="ad-gen-studio-body"${drawHidden ? ' hidden' : ''}>
            ${characterTools.persona}
            ${characterTools.images}
          </div>
        </div>` : ''}

        <div class="card">
          <div class="card-head"><h2>基本档案</h2>
            <span class="sub">名称在同一范围、同一类型里唯一</span>
          </div>
          <div class="card-body">
            <div class="ad-basic-meta-grid">
              <div class="ad-field">
                <label for="ad-kind">资产类型</label>
                <select id="ad-kind" class="ctl"${canEdit ? '' : ' disabled'}>${kindOptions}</select>
              </div>
              <div class="ad-field">
                <label for="ad-name" class="field-required">名称</label>
                <input id="ad-name" aria-required="true" class="ctl" maxlength="60" value="${escapeHtml(a.name)}"
                       autocomplete="off"${canEdit ? '' : ' disabled'}>
              </div>
              <div class="ad-field">
                <label for="ad-tags">标签</label>
                <input id="ad-tags" class="ctl" value="${escapeHtml((a.tags || []).join(', '))}"
                       placeholder="逗号分隔，最多 10 个"${canEdit ? '' : ' disabled'}>
              </div>
              <div class="ad-field">
                <label for="ad-aliases">别名</label>
                <input id="ad-aliases" class="ctl" value="${escapeHtml((a.aliases || []).join(', '))}"
                       placeholder="逗号分隔"${canEdit ? '' : ' disabled'}>
              </div>
            </div>
            <div class="ad-basic-form">
              <div class="ad-field ad-field-full">
                <label for="ad-summary">简介</label>
                <textarea id="ad-summary" class="ctl" rows="2" maxlength="500"
                          ${canEdit ? '' : 'disabled'}>${escapeHtml(a.summary)}</textarea>
              </div>
              <div class="ad-field ad-field-full ad-field-inline">
                <span class="ad-field-label">归属</span>
                ${isGlobal
                  ? '<span class="t-dim">全局资产池 —— 已属于所有项目，不能收回成单个项目资产'
                    + '（可能正被多个项目的镜头引用，收回会让引用悬空）</span>'
                  : (store.isManager
                      ? `<label class="chk"><input type="checkbox" id="ad-global">
                           <span>${isNew ? '放进全局资产池（各项目都能引用，不属于当前项目）' : '升为全局资产（id 不变，现有引用照旧有效）'}</span></label>`
                      : '<span class="t-dim">本项目资产（全局资产只有管理员能建）</span>')}
                ${isNew ? ''
                  : `<span class="modal-meta ad-scope-meta">创建于 ${a.created_at}　最后修改 ${a.updated_at}${canEdit ? '' : '　· 你对此资产只读'}</span>`}
              </div>
            </div>
            <div class="ad-basic-meta-grid" id="ad-prop-dims-box" style="margin-top:10px"${a.kind === 'prop' ? '' : ' hidden'}>
              <div class="ad-field">
                <label for="ad-prop-length">道具长度 (mm)</label>
                <input id="ad-prop-length" type="number" min="0.1" step="any" class="ctl" placeholder="例如 980"
                       value="${a.prop_dimensions?.length_mm ?? ''}"${canEdit ? '' : ' disabled'}>
              </div>
              <div class="ad-field">
                <label for="ad-prop-width">道具宽度 (mm)</label>
                <input id="ad-prop-width" type="number" min="0.1" step="any" class="ctl" placeholder="例如 55"
                       value="${a.prop_dimensions?.width_mm ?? ''}"${canEdit ? '' : ' disabled'}>
              </div>
              <div class="ad-field">
                <label for="ad-prop-thickness">道具厚度 (mm)</label>
                <input id="ad-prop-thickness" type="number" min="0.1" step="any" class="ctl" placeholder="例如 18"
                       value="${a.prop_dimensions?.thickness_mm ?? ''}"${canEdit ? '' : ' disabled'}>
              </div>
              <div class="ad-field" style="justify-content:flex-end">
                <label class="chk" style="margin-top:20px">
                  <input id="ad-prop-estimated" type="checkbox"${a.prop_dimensions?.is_estimated ? ' checked' : ''}${canEdit ? '' : ' disabled'}>
                  <span>估算尺寸（非实测）</span>
                </label>
              </div>
            </div>
            ${a.ref_shot_count ? `<p class="note" style="margin-top:8px">当前被 <b>${a.ref_shot_count}</b> 条镜头引用${signedCount ? `（含 <b>${signedCount}</b> 条已签字正式产物）` : ''}${impactCounts?.stale ? `，其中 <b>${impactCounts.stale}</b> 镜来源待复核` : ''}。修改一致性提示词或替换用过的参考图后，请在「本集变更」核对。</p>` : ''}
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2 id="ad-attrs-heading">${a.kind === 'character' ? '外貌' : '视觉'}属性与一致性提示词</h2></div>
          <div class="card-body ad-studio-body">
            ${renderAppearanceAttrsCard(a.appearance_attrs, {
              kind: a.kind,
              canEdit,
              canAi: Boolean(canDraw),
            })}
            <div class="ad-field ad-field-full">
              <label for="ad-prompt">一致性提示词</label>
              <div class="ad-prompt-col">
                <textarea id="ad-prompt" class="ctl" rows="5" maxlength="1000"
                          placeholder="可先写几个关键特征词，再点下方「AI 完善提示词」扩写润色"${canEdit ? '' : ' disabled'}
                    >${escapeHtml(a.consistency_prompt)}</textarea>
                <label class="ad-prompt-en-label" for="ad-prompt-en" style="display:block;font-size:var(--ui-size-aux);color:var(--ink-2);margin-top:8px;margin-bottom:4px">英文生图提示词</label>
                <textarea id="ad-prompt-en" class="ctl" rows="3" maxlength="1000"
                          placeholder="可点「译为英文」或手动填写。本地生图未采用英文稿时使用当前中文"${canEdit ? '' : ' disabled'}
                    >${escapeHtml(a.consistency_prompt_en || '')}</textarea>
                <input id="ad-prompt-en-source" type="hidden" value="${escapeHtml(JSON.stringify(a.consistency_prompt_en_source ?? null))}">
                <p class="hint" id="ad-prompt-en-status" role="status"></p>
                ${canEdit ? '<button type="button" class="btn xs" id="ad-keep-prompt-en" hidden>作为独立英文稿使用</button>' : ''}
                ${canEdit ? `<div class="ad-ai-bar">
                ${canDraw ? `
                    <div class="ad-ai-group ad-ai-group-grow">
                      <select class="ctl sm ad-ai-model" id="ad-ai-model" aria-label="选择文本模型">
                        ${textModelOptions(data.textOptions)}
                      </select>
                      <button type="button" class="btn sm" id="ad-ai-refine"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>AI 完善提示词</button>
                      <button type="button" class="btn sm" id="ad-ai-translate" title="将上方中文一致性提示词提炼翻译为 FLUX/ComfyUI 专用英文短语"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-globe"/></svg>译为英文</button>
                    </div>
                  ` : ''}
                  ${isNew ? '' : `<details class="ad-prompt-history" id="ad-prompt-history">
                    <summary>提示词历史</summary>
                    <div class="ad-prompt-history-list"></div>
                  </details>`}
                  </div>
                  <div class="ad-ai-feedback">
                    <span class="t-dim" id="ad-ai-status" role="status"></span>
                    <button type="button" class="btn xs ghost" id="ad-ai-undo" hidden>撤销还原</button>
                  </div>` : ''}
                <p class="ad-prompt-tip" id="ad-prompt-tip">写作要点：${a.kind === 'character'
                  ? '面部与识别特征、发型、服装、体型与总体风格、必须保持不变的细节。'
                  : a.kind === 'scene'
                    ? '空间结构、建筑风格、环境与光照氛围、需要保持一致的固定元素。'
                    : '形状、材质、颜色、尺寸与比例、独特标记。'}喂给生成模型的稳定描述，最终由你定稿。</p>
              </div>
            </div>
            ${referenceSlots ? renderReferenceMiniStrip(referenceSlots.slots) : ''}
          </div>
        </div>
      </div>

      <div class="ad-panel" data-ad-panel="refs"${activeSection === 'refs' ? '' : ' hidden'}>
        <div class="card">
            <div class="card-head"><h2>参考图</h2>
              <span class="sub">第一张是封面</span>
              <div class="right">
                ${!isNew && a.project_id===store.currentId && store.can('system:config')
                  ? '<button type="button" class="btn sm" data-ref-train>训练 LoRA</button>':''}
                ${!isNew && a.kind === 'character' && store.currentId && store.can('job:read') && (a.project_id == null || a.project_id === store.currentId)
                  ? '<button class="btn sm" data-appearance-open>角色出镜对照</button>' : ''}
                ${canEdit
                  ? (() => {
                    const meta = completeCoverMeta(a.kind);
                    const hasPrimary = !isNew && Boolean(a.ref_images.find((p) => String(a.image_purposes?.[p] || '').trim() === meta.primaryPurpose));
                    const hasCover = isNew
                      ? pendingImages.length > 0
                      : Boolean(hasPrimary || a.cover_path || a.ref_images[0]);
                    const btnText = isNew
                      ? meta.newBtnText
                      : (hasPrimary ? meta.hasPrimaryBtnText : meta.fallbackBtnText);
                    const template = hasPrimary && a.kind === 'character' && canDraw
                      && a.project_id === store.currentId && store.pilotEnabled('generation_steps');
                    return `${template ? '<button type="button" class="btn sm" data-step-template>补侧背面</button>' : ''}
                      <button type="button" class="btn sm primary" data-complete-from-cover${hasCover ? '' : ' hidden'} title="${escapeHtml(meta.title)}">${btnText}</button>`;
                  })() : ''}
                ${a.kind === 'character'
                  ? `${!isNew && canDraw && a.ref_images.length ? '<button type="button" class="btn sm" data-gen-exprs title="以面部特写或封面定妆为参考图，直接生成角色表情差分并支持复制提示词"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>生成表情差分</button>' : ''}` : ''}
                ${a.kind === 'prop' && !isNew && canEdit && a.ref_images.length
                  ? '<button type="button" class="btn sm" data-prop-scale-card title="根据道具物理尺寸与已入槽主图，程序化合成 100mm 标尺与 180mm 成人手掌 / 1700mm 人体比例尺度卡"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-sliders"/></svg>生成尺度卡</button>' : ''}
                ${canEdit && isNew ? `<label class="btn sm ad-upload">预选补充参考图
                  <input type="file" id="ad-upload" accept="image/png,image/jpeg,image/webp" multiple hidden>
                </label>` : ''}
              </div></div>
            <div class="card-body">
              ${!isNew && preparation() ? affectedShots(localRefs, data.refsError, data.impact) : ''}
              ${!isNew ? '<div class="bar info ad-tv-watch" data-ad-durable-watch="base" role="status" hidden></div>' : ''}
              ${(() => {
                const activeJobs = !isNew
                  ? pendingTurnaroundJobs.filter((j) => j.assetId === a.id && !j.variantId && !j.imported)
                  : [];
                if (activeJobs.length) {
                  return '<div class="bar info ad-tv-watch" id="ad-tv-watch" data-ad-base-watch role="status"></div>';
                }
                if (!isNew && pendingTurnaroundNotice && pendingTurnaroundNotice.assetId === a.id) {
                  const notice = pendingTurnaroundNotice;
                  pendingTurnaroundNotice = null;
                  return `<div class="bar ${notice.kind === 'bad' ? 'bad' : 'info'} ad-tv-watch" id="ad-tv-watch" role="status">${escapeHtml(notice.text)} <a href="#models">检查模型中心</a> · <a href="#asset-studio">去资产创作重试</a></div>`;
                }
                return '';
              })()}
              ${isNew ? '<div class="ad-slots" data-ad-slots></div><div class="ad-imgs" data-ad-imgs></div>' : (() => {
                const { slots, extra } = referenceSlots;
                const canUse = Boolean(store.currentEpisodeId && store.can('job:submit'));
                const coverPath = a.ref_images[0] || '';
                const renderCard = (p, slotMeta = null) => {
                  const isCover = p === coverPath;
                  const isStale = (a.stale_derived_paths || []).includes(p);
                  return `<figure class="ad-img${isCover ? ' cover' : ''}">
                    ${slotMeta ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(slotMeta.label)}</b><span class="ad-slot-ratio">${escapeHtml(slotMeta.spec)}</span></div>` : ''}
                    <div class="ad-img-wrap">
                      <img src="${escapeHtml(imageUrl(p))}" alt="${escapeHtml(slotMeta ? slotMeta.label : '参考图')}" loading="lazy" data-preview="${escapeHtml(imageUrl(p))}" data-ref-path="${escapeHtml(p)}"${slotMeta ? ` data-slot-key="${escapeHtml(slotMeta.key)}"` : ''}>
                      <span class="ad-dim-badge" data-dim-badge hidden></span>
                    </div>
                    ${isStale ? '<div class="bar warn asset-stale" title="该衍生图生成后，主参考图（母图）已变更或被替换，建议重新生成或复核">⚠️ 母图已变更 · 待复核</div>' : ''}
                    <div class="ad-check-msg" data-check-msg hidden></div>
                    <figcaption>
                      ${isCover ? '<span class="chip blue">封面</span>'
                        : (canEdit ? `<button class="btn xs" data-cover="${escapeHtml(p)}">设为封面</button>` : '')}
                      ${canEdit ? `<button class="btn xs danger" data-rm-img="${escapeHtml(p)}">删除</button>` : ''}
                    </figcaption>
                    ${referenceActions(p, a.image_purposes?.[p], canEdit, canUse, Boolean(slotMeta))}
                  </figure>`;
                };
                const slotsHtml = slots.map((s) => (s.path ? renderCard(s.path, s) : `
                  <div class="ad-slot-empty" data-ad-gap-slot="${escapeHtml(s.key)}">
                    <div class="ad-slot-bar">
                      <b class="ad-slot-title">${escapeHtml(s.label)}</b>
                      <span class="ad-slot-ratio">${escapeHtml(s.spec)}</span>
                    </div>
                    <div class="ad-slot-drop">
                      <p class="ad-slot-hint">${escapeHtml(s.hint)}</p>
                      ${canEdit ? `<label class="btn xs primary ad-slot-upload">上传到此槽
                        <input type="file" data-slot-upload="${escapeHtml(s.key)}" accept="image/png,image/jpeg,image/webp" hidden>
                      </label>` : '<span class="t-dim">待补</span>'}
                    </div>
                  </div>`)).join('');
                const extraHtml = `
                  <div class="ad-extra-section">
                    <div class="ad-extra-bar">
                      <div class="ad-extra-info">
                        <b class="ad-extra-title">补充参考图（${extra.length}）</b>
                        <span class="t-dim">${a.kind === 'scene' ? '可上传局部机位、时段光影、核心地标与材质细节，并逐张命名' : a.kind === 'prop' ? '可上传不同角度、使用状态、材质纹样与局部结构特写，并逐张命名' : '可上传表情差分、服饰拆解、武器与配饰特写，并逐张命名'}</span>
                      </div>
                      ${canEdit ? `<label class="btn sm">+ 上传补充参考图
                        <input type="file" id="ad-upload" accept="image/png,image/jpeg,image/webp" hidden>
                      </label>` : ''}
                    </div>
                    ${extra.length
                      ? `<div class="ad-imgs" data-ad-imgs>${extra.map((p) => renderCard(p, null)).join('')}</div>`
                      : '<div class="ad-extra-empty">暂无补充参考图，点击右上角「+ 上传补充参考图」即可添加（支持交互式裁剪与自定义用途名称）。</div>'}
                  </div>`;
                const customGap = gap && !gap.variantId && !slots.some((slot) => slot.key === gap.purpose && !slot.path);
                return `${customGap ? gapUpload(gap) : ''}<div class="ad-slots">${slotsHtml}</div>${extraHtml}`;
              })()}
              ${canEdit ? `<p class="modal-meta">短边 ≥ 512px，支持 PNG / JPEG / WebP（≤20MB），按槽位上传可对齐推荐比例。</p>` : ''}
            </div>
          </div>
      </div>

      ${isNew ? '' : `
      <div class="ad-panel" data-ad-panel="profile"${activeSection === 'profile' ? '' : ' hidden'}>
        ${data.profileError ? `<div class="card"><div class="bar bad">
          人物档案读不到：${escapeHtml(data.profileError)}</div></div>` : ''}
        ${a.kind === 'character' && !data.profileError ? `
        <div class="card">
          <div class="card-head"><h2>人物档案</h2>
            <span class="sub">${data.profile && data.profile.exists ? '最后改于 ' + escapeHtml(data.profile.updated_at) : '还没写过'}</span>
            <div class="right"><button class="btn sm" data-goto-studio>去创作</button></div></div>
          <div class="card-body">
            <div class="ad-profile-grid">
              ${[['履历', 'biography'], ['性格', 'personality'], ['成长过程', 'growth_arc'],
                 ['文字设定提示词', 'text_prompt']].map(([label, key]) => `
                <div class="ad-profile-item">
                  <b>${label}</b>
                  <p>${escapeHtml((data.profile && data.profile[key]) || '—')}</p>
                </div>`).join('')}
            </div>
            ${data.profile ? `<p class="note" style="margin-top:12px"><b>专属 TTS 配音绑定：</b>
              声线 ${escapeHtml(data.profile.tts_voice || '默认')} ·
              语速 ${escapeHtml(String(data.profile.tts_rate ?? 1.0))}x ·
              情绪／造声 ${escapeHtml(data.profile.tts_mood || '默认')}</p>` : ''}
            <p class="ad-prompt-tip">档案与一致性提示词是两回事：这一份讲"这个人是怎么走到今天的"，基本信息里讲"他画出来必须长什么样"。这里只读，改在资产创作。</p>
          </div>
        </div>` : ''}
        ${data.variantsError ? `<div class="card"><div class="bar bad">
          形态清单读不到：${escapeHtml(data.variantsError)}</div></div>` : ''}
        ${!data.variantsError ? `
        <div class="card">
          <div class="card-head"><h2>命名形态</h2>
            <span class="sub">${variants.length} 个 · 图跟着形态走</span>
            <div class="right" style="display:flex;gap:8px;align-items:center">
              ${canEdit ? `<button type="button" class="btn sm primary" data-quick-variant>${a.kind === 'scene' ? '+ 新建场景视角' : a.kind === 'prop' ? '+ 新建道具形态' : '+ 新建换装/形态'}</button>` : ''}
              <button class="btn sm" data-goto-studio>去资产创作</button>
            </div></div>
          <div class="card-body">
            ${(gap?.variantId || Number(data.formId)) && !variants.some(v => v.id === (gap?.variantId || data.formId))
              ? '<p role="alert">目标形态已不可用，请返回资产库刷新后重新选择。</p>' : ''}
            <div class="bar info ad-tv-watch" data-ad-durable-watch="variant" role="status" hidden></div>
            ${pendingTurnaroundJobs.some((j) => j.assetId === a.id && j.variantId && !j.imported)
              ? '<div class="bar info ad-tv-watch" data-ad-variant-watch role="status"></div>' : ''}
            ${variants.length ? variants.map((v) => `
              <div class="as-variant" data-ad-form="${v.id}">
                <div class="as-variant-head"><b>${escapeHtml(v.name)}</b>
                  <span class="chip plain">${escapeHtml(v.variant_type_label)}</span>
                  <span class="t-dim">${v.image_count} 图${v.source_job_id ? ` · 来源作业 #${v.source_job_id}` : ''}</span>
                  ${canEdit ? `
                    <div style="margin-left:auto;display:flex;gap:6px;flex-wrap:wrap">
                      ${canDraw && a.ref_images.length ? `
                      ${v.ref_images.length ? `<button type="button" class="btn xs" data-gen-variant-views="${v.id}" title="${a.kind === 'scene' ? '以当前视角首图为参考，补全机位结构、光影时段或材质细节并归档到该视角' : a.kind === 'prop' ? '以当前形态首图为参考，补全比例对照、材质细节或使用状态并归档到该形态' : '以当前形态首图为参考，补全面部特写、侧面90°或背面180°并归档到该形态'}"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>补全视角</button>` : ''}
                      ${a.kind === 'character' && v.ref_images.length ? `<button type="button" class="btn xs" data-gen-variant-exprs="${v.id}" title="以当前形态特写或定妆图为参考，生成表情差分并归档到该形态"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-spark"/></svg>表情差分</button>` : ''}
                      <button type="button" class="btn xs primary" data-gen-variant="${v.id}" title="${a.kind === 'scene' ? '以场景全景基础图为参考，生成该视角的场景图并自动归档' : a.kind === 'prop' ? '以道具正面全貌为参考，生成该形态的道具图并自动归档' : '以角色本体正面定妆照锁脸，仅替换服饰/造型生成该形态定妆图并自动归档'}">${a.kind === 'scene' ? '✨ 视角生图' : a.kind === 'prop' ? '✨ 形态生图' : '✨ 保脸生图'}</button>` : ''}
                      <button type="button" class="btn xs danger" data-del-variant="${v.id}"
                        aria-label="删除形态「${escapeHtml(v.name)}」">删除形态</button>
                    </div>` : ''}</div>
                ${gap?.variantId === v.id ? gapUpload(gap) : ''}
                ${v.prompt ? `<p class="t-desc">${escapeHtml(v.prompt)}</p>` : ''}
                ${v.ref_images.length ? `<div class="ad-imgs">${v.ref_images.map((ip) => {
                  const pLabel = v.image_purposes?.[ip] || '';
                  const isStale = (v.stale_derived_paths || []).includes(ip);
                  return `<figure class="ad-img">
                    ${pLabel ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(pLabel)}</b></div>` : ''}
                    <div class="ad-img-wrap">
                      <img src="${escapeHtml(`/files/${ip}`)}" alt="${escapeHtml(v.name)} 的图"
                        loading="lazy" data-preview="${escapeHtml(`/files/${ip}`)}">
                    </div>
                    ${isStale ? '<div class="bar warn asset-stale" title="该衍生图生成后，主参考图（母图）已变更或被替换，建议重新生成或复核">⚠️ 母图已变更 · 待复核</div>' : ''}
                    ${canEdit ? `<figcaption><button type="button" class="btn xs danger" data-rm-variant-img="${escapeHtml(ip)}" data-variant-id="${v.id}">删除</button></figcaption>` : ''}
                  </figure>`;
                }).join('')}</div>`
                  : preparation() && canEdit && !gap && data.formId === v.id
                    ? gapUpload({ variantId:v.id, purpose:'' }) : '<p class="t-dim">这个形态还没有图。</p>'}
              </div>`).join('')
              : `<p class="t-dim">${a.kind === 'scene' ? '还没有场景视角。不同机位或时段各存各的图，下游分镜才不会把视角混在一起。' : a.kind === 'prop' ? '还没有道具形态。展开、损毁、发光等形态各存各的图，下游才不会用混。' : '还没有形态。服饰、视角、形态各存各的图，下游才不会被互相矛盾的服装带跑。'}</p>`}
          </div>
        </div>` : ''}
      </div>

      <div class="ad-panel" data-ad-panel="usage"${activeSection === 'usage' ? '' : ' hidden'}>
        <div class="card">
          <div class="card-head"><h2>最近生成记录</h2>
            <span class="sub" data-ad-gens-count>${formatRecentGensCount((data.gens || []).length, a.id, data.steps)}</span>
            <div class="right"><button class="btn sm" data-goto-studio>去生成</button></div></div>
          <div class="card-body">
            ${data.gensError ? `<div class="bar bad">生成记录读不到：${escapeHtml(data.gensError)}</div>` : ''}
            <details class="ad-fold" open data-ad-gens-fold>
              ${renderRecentGensMarkup(data.gens, a.id, data.steps)}
            </details>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2>被哪些镜头引用</h2>
            <span class="sub">${localRefs.length} 条 · 只读${impactCounts?.stale ? ` · ${impactCounts.stale} 镜源已变` : ''}</span>
            ${store.currentId && store.can('job:read') && (a.project_id == null || a.project_id === store.currentId)
              ? `<div class="right"><button class="btn xs" data-reference-usage-open>查作业实际用图</button>
                ${a.kind === 'character' ? '<button class="btn xs" data-appearance-open>角色出镜对照</button>' : ''}</div>` : ''}</div>
          <div class="card-body">
            ${data.refsError ? `<div class="bar bad">引用清单读不到：${escapeHtml(data.refsError)}
              ——这一格先别当成"没有引用"，更别照着它决定删不删</div>` : ''}
            <details class="ad-fold" open>
              <summary class="ad-fold-sum">${localRefs.length ? `共 ${localRefs.length} 条引用镜头明细` : '暂无镜头引用（在创作中心分镜表引用）'}</summary>
              <div class="ad-fold-body">
                ${localRefs.length ? localRefs.map((s) => {
                  const imp = impactMap.get(Number(s.shot_id));
                  const impBadge = !imp ? ''
                    : imp.stale ? '<span class="chip amber">源已变 · 待复核</span>'
                    : imp.job_id ? `<span class="chip green">${imp.signed ? '已签字仍可用' : '产物仍可用'}</span>`
                    : '<span class="chip gray">未生成</span>';
                  return `
                  <div class="ad-ref">
                    <div>
                      <div class="t-strong">${escapeHtml(projectLabel({id: s.project_id, name: s.project_name}, store.projects))}
                        <span class="t-dim">第 ${s.episode_seq} 集 · ${escapeHtml(s.episode_title)}</span> ${impBadge}</div>
                      <p class="t-dim">镜 ${s.seq} · ${escapeHtml(s.summary)}
                        ${s.variant_names && s.variant_names.length
                          ? `<br>用的形态：${escapeHtml(s.variant_names.join('、'))}` : ''}</p>
                    </div>
                    <button class="btn xs" data-goto-shot="${s.episode_id}">去分镜</button>
                  </div>`;
                }).join('')
                  : '<p class="t-dim">还没有镜头引用它。在创作中心的分镜表里选资产即可引用。</p>'}
              </div>
            </details>
          </div>
        </div>
      </div>`}

      <div class="modal ui-dialog" id="ad-del-modal" hidden>
        <div class="modal-box">
          <div class="modal-head">删除资产</div>
          <div class="modal-body">
            <p class="modal-warn">此操作不可撤销，资产本身与它登记过的参考图都会没掉。</p>
            <p>要删除的是「<b>${escapeHtml(a.name)}</b>」${a.ref_images.length
              ? `，含 ${a.ref_images.length} 张参考图` : ''}。</p>
            ${a.ref_shot_count ? `<p class="modal-warn">它正被 ${a.ref_shot_count} 条镜头引用，`
              + '删不掉——先去创作中心把这些镜头的引用去掉。这里不提供"强行删除"，'
              + '悬空的引用会在分镜表里显示成一个没有名字的编号。</p>' : ''}
          </div>
          <div class="modal-actions">
            <button class="btn" id="ad-del-cancel">取消</button>
            <button class="btn danger-solid" id="ad-del-ok"${a.ref_shot_count ? ' disabled' : ''}>
              确认删除</button>
          </div>
        </div>
      </div>
      <div class="drawer ui-panel" id="ad-job-drawer" hidden tabindex="-1">
        <div class="drawer-panel" role="dialog" aria-modal="true" aria-labelledby="ad-job-drawer-title">
          <div class="drawer-head">
            <div><h2 id="ad-job-drawer-title">作业</h2><div id="ad-job-drawer-sub"></div></div>
            <button type="button" class="btn ghost" id="ad-job-drawer-close" aria-label="关闭">关闭</button>
          </div>
          <div class="drawer-body" id="ad-job-drawer-body"></div>
        </div>
      </div>
    </section>`;
}

export function mountDetail(root, id, signal) {
  const snapToken = root.querySelector('[data-ad-snap]')?.dataset.adSnap;
  if (snapToken && renderSnapshots.has(snapToken)) {
    const snap = renderSnapshots.get(snapToken);
    renderSnapshots.delete(snapToken);
    cache = snap;
    refs = snap.shots || [];
  }
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  const back = async () => {
    const project = store.currentId;
    await closeDetail('assets');
    const origin = root.querySelector(`.take.lib-assets .asset-title[data-open="${Number(id)}"]`);
    if (!origin || project !== store.currentId || document.activeElement !== document.body) return;
    origin.focus({preventScroll:true});
    origin.scrollIntoView({block:'nearest',behavior:'instant'});
  };
  root.querySelectorAll('[data-back]').forEach((el) => el.addEventListener('click', back));

  root.querySelector('[data-ref-train]')?.addEventListener('click',()=>{
    if(store.can('system:config')&&cache?.asset?.project_id===store.currentId)
      gotoEntry({module:'models',sub:4,param:Number(id)});
  },{signal});
  root.querySelector('[data-ad-retry]')?.addEventListener('click', (event) => {
    event.currentTarget.disabled = true;
    refresh();
  });
  if (!cache || cache.error) return;
  const isNew = Boolean(cache.isNew);
  let unmounted = false;
  const myMountToken = ++activeDetailMountToken;
  const a = cache.asset;
  const kindSel = root.querySelector('#ad-kind');
  const randomCard = root.querySelector('#ad-random-card');
  const imageCard = root.querySelector('#ad-tv-card');
  const saveBtn = root.querySelector('#ad-save');
  const saveTvBtn = root.querySelector('#ad-save-tv');
  const tvStatus = root.querySelector('#ad-tv-status');
  const projectId = store.currentId;
  let models;
  const form = bindAssetForm({
    root, id, a, projectId, isNew, kindSel, saveBtn, saveTvBtn, imageCard,
    hasPendingImages: () => isNew && pendingImages.length > 0,
    cache, activeTab: () => activeSection, renderTvPreview: () => models?.renderTvPreview(),
  });
  const {
    readBasicFields, discardBasicDraft, finishAssetSave, syncTopSave, collectAppearanceAttrs,
    buildAssetPayload, onBasicFieldsChanged,
  } = form;

  const applySection = (sec) => {
    activeSection = sec;
    root.querySelectorAll('[data-ad-tab]').forEach((btn) => {
      const on = btn.dataset.adTab === sec;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    root.querySelectorAll('[data-ad-panel]').forEach((panel) => {
      panel.hidden = panel.dataset.adPanel !== sec;
    });
    syncTopSave();
  };
  root.querySelectorAll('[data-ad-tab]').forEach((btn) => {
    btn.addEventListener('click', () => applySection(btn.dataset.adTab));
  });
  root.querySelectorAll('[data-switch-tab]').forEach((btn) => {
    btn.addEventListener('click', () => applySection(btn.dataset.switchTab));
  });
  applySection(activeSection);
  if (cache.gap || (cache.formId && !cache.viewPlan)) {
    const target = cache.gap;
    const destination = target
      ? root.querySelector('[data-ad-gap-destination]')
        || (!target.variantId && root.querySelector(`[data-ad-gap-slot="${CSS.escape(target.purpose)}"]`))
      : cache.formId === 'new' ? root.querySelector('[data-quick-variant]')
        : root.querySelector(`[data-ad-form="${Number(cache.formId)}"]`);
    if (destination) {
      destination.classList.add('asset-gap-focus');
      const create = cache.formId === 'new';
      if (!create) destination.tabIndex = -1;
      requestAnimationFrame(() => {
        if (destination.isConnected) {
          destination.scrollIntoView({ block: 'center' });
          destination.focus({ preventScroll: true });
          if (create && !unmounted) destination.click();
        }
      });
    }
  }


  if (isNew) {
    root.querySelector('#ad-name')?.focus({ preventScroll: true });
  } else {
    bindReferenceActions(root, a);
  }
  root.querySelectorAll('[data-appearance-open]').forEach((btn) => {
    btn.addEventListener('click', () => openCharacterAppearances(a, cache.variants || []));
  });

  bindAssetJobDrawer(root, refresh);
  root.querySelector('[data-reference-usage-open]')?.addEventListener('click', () => openReferenceUsage(a));

  root.querySelectorAll('[data-preview]').forEach((img) => {
    // 打开前先验一遍同源白名单：`dataset` 读回来的已经是**解转义后**的字符串，
    // 上面那层 escapeHtml 保护的是 HTML 结构，不是这里的跳转目标。
    // 只放行本站 /files/ 与 /api/——这两条是后端给的图片/产物路径；
    // 其余一律不跳（含 javascript:、data:、外站），免得一个被污染的路径变成
    // 「点图执行一段脚本」或把人带去钓鱼页。
    // noopener,noreferrer：新窗口不能通过 window.opener 反向操作本页，
    // 也不把本站地址放进 Referer 带给第三方。
    img.addEventListener('click', () => {
      if (preparation()) {
        const form = Number(img.closest('[data-ad-form]')?.dataset.adForm || 0);
        if (openAssetGallery(a, cache.variants, form, img.dataset.preview, signal)) return;
      }
      const url = safeOpenUrl(img.dataset.preview);
      if (url) window.open(url, '_blank', 'noopener,noreferrer');
    });
  });

  // 档案编辑及形态改名、排序等维护操作跳到资产创作。
  root.querySelectorAll('[data-goto-studio]').forEach((btn) => {
    btn.addEventListener('click', () => {
      // 交棒而不是只切工作区：上一轮这里只把工作区切过去，创作页仍停在人
      // 上一次留下的草稿上，看起来像"点了没反应"。
      gotoEntry({ module: 'assets', sub: 1, studioTarget: { assetId: cache.asset.id } });
    });
  });

  root.querySelectorAll('[data-goto-shot]').forEach((btn) => {
    btn.addEventListener('click', () => {
      gotoEntry({ module: 'writing', sub: 2, episode_id: Number(btn.dataset.gotoShot) });
    });
  });

  const createNewAsset = async (payload, btn, submittedFields = readBasicFields()) => {
    let created = null;
    const ok = await run('创建资产', async () => {
      created = await api.createAsset(store.currentId, payload);
      await uploadPendingImages(created);
    }, { btn });
    if (!created?.id) return null;
    if (!ok) {
      // 已拿到资产编号，后续上传失败不能让用户重新创建或继续提交生图。
      clearPendingImages();
      finishAssetSave(created.id, payload, submittedFields);
      window.dispatchEvent(new CustomEvent('app:toast', { detail: {
        kind: 'warn', text: `资产 #${created.id} 已创建，参考图未全部保存。请在该资产中核对并补传。`,
      } }));
      if (btn.isConnected) openDetail('assets', created.id);
      return null;
    }
    clearPendingImages();
    return created;
  };

  const saveAsset = async (event) => {
    if (form.saving) return;
    const payload = buildAssetPayload();
    if (!payload) return;
    const submittedFields = readBasicFields();
    const btn = event.currentTarget;
    form.saving = true;
    try {
      if (isNew) {
        const created = await createNewAsset(payload, btn, submittedFields);
        if (created) {
          finishAssetSave(created.id, payload, submittedFields);
          window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '已创建并保存', kind: 'ok' } }));
          if (btn.isConnected) openDetail('assets', created.id);
        }
      } else {
        const ok = await run('保存', () => api.updateAsset(id, {
          ...payload,
          seen_version: a.version || '',
        }), { btn });
        if (ok) {
          finishAssetSave(a.id, payload, submittedFields);
          window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '已保存', kind: 'ok' } }));
          if (btn.isConnected) refresh();
        }
      }
    } finally {
      form.saving = false;
    }
  };
  saveBtn?.addEventListener('click', saveAsset);

  const toggleDrawBtn = root.querySelector('#ad-toggle-draw');
  const studioCollapseBtn = root.querySelector('#ad-studio-collapse');
  const genStudioCard = root.querySelector('#ad-gen-studio-card');
  const genStudioBody = root.querySelector('#ad-gen-studio-body');
  const currentKind = () => {
    const val = root.querySelector('#ad-kind')?.value || a.kind || 'character';
    return ['character', 'scene', 'prop'].includes(val) ? val : 'character';
  };
  const setDrawVisible = (visible) => {
    if (!genStudioBody) return;
    genStudioBody.hidden = !visible;
    if (randomCard) randomCard.hidden = false;
    if (imageCard) imageCard.hidden = false;
    if (genStudioCard) genStudioCard.hidden = false;
    if (!isNew) keepDrawCardAssetId = visible ? a.id : null;
    const k = currentKind();
    const kLabel = ASSET_KIND_LABELS[k] || '角色';
    if (toggleDrawBtn) {
      toggleDrawBtn.textContent = visible
        ? `直达${kLabel}生成台 ↓`
        : (k === 'character' ? '角色人设与设定图' : `${kLabel}设定与参考图`);
    }
    if (studioCollapseBtn) {
      studioCollapseBtn.textContent = visible ? '收起生成台' : '展开生成台';
      studioCollapseBtn.setAttribute('aria-expanded', String(visible));
    }
    syncTopSave();
    if (visible) void models?.syncComfyCheckpoint();
  };
  const openNewSameKindDraw = () => {
    const kind = currentKind();
    gotoEntry({ module: 'assets', sub: 0, param: 'new', onEnter: () => setNewAssetKind(kind) });
  };
  root.querySelector('#ad-new-draw')?.addEventListener('click', openNewSameKindDraw);
  root.querySelectorAll('[data-new-draw]').forEach((btn) => {
    btn.addEventListener('click', () => {
      gotoEntry({ module: 'assets', sub: 0, param: 'new', onEnter: () => setNewAssetKind('character') });
    });
  });
  toggleDrawBtn?.addEventListener('click', () => {
    if (genStudioBody?.hidden) setDrawVisible(true);
    genStudioCard?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  });
  studioCollapseBtn?.addEventListener('click', () => {
    setDrawVisible(Boolean(genStudioBody?.hidden));
  });
  root.querySelectorAll('[data-goto-draw]').forEach((btn) => {
    btn.addEventListener('click', () => {
      applySection('basic');
      setDrawVisible(true);
      (randomCard || genStudioCard)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });
  });
  const attrsCard = root.querySelector('#ad-attrs-card');
  const aiEditor = bindAssetAiEditor({ root, id, a, isNew, kindSel, currentKind, form });

  kindSel?.addEventListener('change', () => {
    const k = ['character', 'scene', 'prop'].includes(kindSel.value) ? kindSel.value : 'character';
    const kLabel = ASSET_KIND_LABELS[k] || '角色';
    const concept = CONCEPT_BY_KIND[k] || CONCEPT_BY_KIND.character;
    if (attrsCard) {
      attrsCard.hidden = false;
      const titleEl = attrsCard.querySelector('.ad-attrs-title');
      if (titleEl) titleEl.textContent = `${k === 'character' ? '外貌' : kLabel}属性拆解`;
      const gridEl = attrsCard.querySelector('.ad-attrs-grid');
      if (gridEl) {
        gridEl.innerHTML = renderAppearanceAttrFields(collectAppearanceAttrs(), {
          kind: k,
          canEdit: !kindSel.disabled,
          canAi: Boolean(store.can('job:submit') && store.currentId && !cache.optionsError),
        });
      }
    }
    const attrsHeading = root.querySelector('#ad-attrs-heading');
    if (attrsHeading) attrsHeading.textContent = `${k === 'character' ? '外貌' : '视觉'}属性与一致性提示词`;
    const propDimsBox = root.querySelector('#ad-prop-dims-box');
    if (propDimsBox) propDimsBox.hidden = k !== 'prop';
    const completeBtn = root.querySelector('[data-complete-from-cover]');
    if (completeBtn) {
      const meta = completeCoverMeta(k);
      if (!isNew && k !== a.kind) {
        completeBtn.disabled = true;
        completeBtn.textContent = meta.fallbackBtnText;
        completeBtn.title = '资产类型已变更，请先点击「保存」后再按主图补全 3 视角';
      } else {
        completeBtn.disabled = false;
        const hasPrimary = !isNew && Boolean((a.ref_images || []).find((p) => String(a.image_purposes?.[p] || '').trim() === meta.primaryPurpose));
        completeBtn.textContent = isNew
          ? meta.newBtnText
          : (hasPrimary ? meta.hasPrimaryBtnText : meta.fallbackBtnText);
        completeBtn.title = meta.title;
      }
    }
    const promptTip = root.querySelector('#ad-prompt-tip');
    if (promptTip) {
      const tipBody = k === 'character'
        ? '面部与识别特征、发型、服装、体型与总体风格、必须保持不变的细节。'
        : (k === 'scene'
          ? '空间结构、建筑风格、环境与光照氛围、需要保持一致的固定元素。'
          : '形状、材质、颜色、尺寸与比例、独特标记。');
      promptTip.textContent = `写作要点：${tipBody}喂给生成模型的稳定描述，最终由你定稿。`;
    }
    const genTitle = root.querySelector('#ad-gen-studio-title');
    if (genTitle) genTitle.textContent = `AI ${kLabel}生成台`;
    const genSub = root.querySelector('#ad-gen-studio-sub');
    if (genSub) genSub.textContent = k === 'character' ? '随机人设抽卡与设定图生成' : `随机生成${concept.title}`;
    const personaTitle = root.querySelector('#ad-persona-title');
    if (personaTitle) personaTitle.textContent = concept.title;
    aiEditor.updateConcept(concept);
    const randModelLabel = root.querySelector('#ad-rand-model-label');
    if (randModelLabel) randModelLabel.textContent = `${concept.term}模型`;
    const tvModeEl = root.querySelector('#ad-tv-mode');
    if (tvModeEl) {
      const opts = k === 'scene'
        ? [['quad', '场景四视角设定集（全景定调、机位结构、光影时段、材质细节）'], ['single', '仅全景定调（1 张）']]
        : (k === 'prop'
          ? PROP_GENERATION_MODES
          : [['quad', '四格设定集（正面定妆、面部特写、侧面90°、背面180°）'], ['single', '仅正面定妆（1 张）']]);
      const prevMode = tvModeEl.value;
      tvModeEl.innerHTML = opts.map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
      if (opts.some(([v]) => v === prevMode)) tvModeEl.value = prevMode;
    }
    const saveTvEl = root.querySelector('#ad-save-tv');
    if (saveTvEl) saveTvEl.textContent = isNew ? '保存并生成设定集' : `为当前${kLabel}重生成设定集`;
    if (isNew && genStudioBody) {
      setDrawVisible(true);
    } else if (toggleDrawBtn) {
      const visible = !genStudioBody?.hidden;
      toggleDrawBtn.textContent = visible
        ? `直达${kLabel}生成台 ↓`
        : (k === 'character' ? '角色人设与设定图' : `${kLabel}设定与参考图`);
    }
    models.renderTvPreview();
    onBasicFieldsChanged();
  });

  models = bindAssetModels({ root, cache, a, isNew, imageCard, saveTvBtn, currentKind, form });

  bindAssetVariants({
    root, cache, a, projectId, currentKind, refresh, setAssetDetailSection,
    clearNotice: () => { pendingTurnaroundNotice = null; },
    pendingJobs: () => pendingTurnaroundJobs, saveTurnaroundPending, enqueueTurnaround,
    generation: models,
  });

  bindAssetGenerationDialogs({
    root, cache, a, isNew, projectId, saveTvBtn, tvStatus, currentKind, form, models,
    createNewAsset, enqueueTurnaround, isUnmounted: () => unmounted,
    setNotice: (notice) => { pendingTurnaroundNotice = notice; },
    keepDrawOpen: (assetId) => { keepDrawCardAssetId = assetId; },
  });

  if (cache.viewPlan) {
    const plan = cache.viewPlan;
    const {formId, hasImages} = plan;
    cache.viewPlan = null;
    const variant = formId && cache.variants?.find(v => v.id === formId);
    const template = (cache.imageOptions || []).some(supportsViewTemplate) && root.querySelector('[data-step-template]');
    const target = formId
      ? root.querySelector(`[data-gen-variant${hasImages ? '-views' : ''}="${Number(formId)}"]`)
      : template || root.querySelector('[data-complete-from-cover]');
    requestAnimationFrame(() => {
      if (unmounted || myMountToken !== activeDetailMountToken) return;
      if (store.switchingProject || store.currentId !== plan.projectId) return;
      if ((formId && !variant) || plan.source !== viewPlanSource(a, variant)) {
        window.dispatchEvent(new CustomEvent('app:toast', {detail:{kind:'warn',text:'参考图或形态已变化，请核对后再打开生成配置。'}}));
        return;
      }
      if (!target?.isConnected || target.closest('[hidden],[inert]') || target.disabled
          || !canEditAsset(a) || !store.can('job:submit') || cache.optionsError || document.querySelector('dialog[open]')) {
        window.dispatchEvent(new CustomEvent('app:toast', {detail:{kind:'warn',text:'当前无法打开配置，请核对参考图、形态和生图权限。'}}));
        return;
      }
      target.scrollIntoView({block:'center'});
      target.focus({preventScroll:true});
      target.dataset.fillGaps = '';
      try { target.click(); } finally { delete target.dataset.fillGaps; }
    });
  }

  const stopWatching = watchAssetGenerations({
    root, projectId, a, cache, saveBtn, isNew, refresh,
    isActive: () => !unmounted && myMountToken === activeDetailMountToken && root.isConnected,
    pendingJobs: () => pendingTurnaroundJobs, saveTurnaroundPending, trackTurnaroundJobs,
    rememberTurnaroundJobLabels, renderRecentGensMarkup, formatRecentGensCount, countUnsubmittedSteps,
  });

  bindAssetReferences({
    root, id, a, isNew, refresh, onPendingChange: onBasicFieldsChanged,
    canRefresh: () => !form.dirty && !unmounted && myMountToken === activeDetailMountToken,
  });

  const delModal = root.querySelector('#ad-del-modal');
  const delOk = root.querySelector('#ad-del-ok');
  const closeDel = () => { delModal.hidden = true; };
  root.querySelector('#ad-del')?.addEventListener('click', (e) => {
    openModal(delModal, root.querySelector('#ad-del-cancel'), e.currentTarget);
  });
  root.querySelector('#ad-del-cancel')?.addEventListener('click', closeDel);
  delModal?.addEventListener('click', (e) => { if (e.target === delModal) closeDel(); });
  // Escape 走 util 的那一个实现：绑在 delModal 上只有"焦点已经 Tab 进弹窗"
  // 才收得到 keydown，而打开这个确认框时焦点还留在外面那张卡片上。
  if (delModal) bindModalDismiss(delModal, closeDel);
  delOk?.addEventListener('click', async () => {
    // 关闭确认框不能解除引用保护，也不能在请求未结束时重新放开按钮。
    if (a.ref_shot_count || delOk.disabled) return;
    const ok = await run('删除资产', () => api.deleteAsset(id), { btn: delOk });
    if (!ok) return;
    if (pendingTurnaroundJobs.some((j) => j.assetId === a.id)) {
      saveTurnaroundPending(pendingTurnaroundJobs.filter((j) => j.assetId !== a.id));
    }
    closeDel();
    discardBasicDraft();
    back();                      // 删完停在列表，别停在这条已经不存在的详情上
    refresh();
  });
  return () => {
    unmounted = true;
    // 同一新建页刷新模型时保留已选文件，离页或切项目才释放预览。
    if (isNew && (getParam('assets') !== 'new' || store.currentId !== projectId)) clearPendingImages();
    stopWatching();
    aiEditor.dispose();
    form.dispose();
  };
}
