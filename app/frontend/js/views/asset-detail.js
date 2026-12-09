import { deleteNamedVariant } from './asset-variant-delete.js';
import { openCharacterAppearances } from './asset-appearances.js';
import { openReferenceUsage } from './asset-reference-usage.js';
import { referenceActions, bindReferenceActions, referenceDialog } from './asset-reference-actions.js';
import { askFixReferenceImage, assignReferenceSlots, evaluateReferenceImage, prepareSlotUpload, PROP_USE_STATE_SLOT, slotsForKind } from './asset-reference-slots.js';
import { setEditSession } from '../edit-session.js';
import { store } from '../store.js';
import { api } from '../api.js';
import {
  allComfyLoras, allComfyModels, checkpointOptionsMarkup, instanceOptionsMarkup,
  isLoraCompatibleWithCheckpoint, loadComfyCheckpoints, loadComfyInstances,
  loraOptionsMarkup, pickRecommendedComfyCheckpoint, rememberCheckpoint,
  rememberInstanceId, rememberLora, rememberedCheckpoint, rememberedInstanceId,
  rememberedLora, resolveComfyAutoLora,
} from '../comfyui.js';
import { bindModalDismiss, confirmDanger, errorBox, escapeHtml, formatMoney, run, safeOpenUrl, skeleton } from '../util.js';
import { diagnosisHtml } from './diagnosis.js';
import { openComfyGraphModal } from '../comfyui-graph.js';
import { attachEngineFilter, supportsRefImage } from '../engine-model-picker.js';
import { HEALTH_LABEL, jobLabel, jobTone, publicStatus } from '../validation.js';
import { getSub, setParam, setSub } from '../navstate.js';
import { gotoEntry } from '../goto.js';
import { closeDetail, openDetail } from '../router.js';
import { setStudioTarget } from './asset-workspaces.js';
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
let newAssetKind = 'character';
let pendingImages = [];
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
const ACTIVE_GEN_STATUSES = new Set(['queued', 'starting', 'running', 'cancel_requested']);

function resolveAutoLora(rawLora, kind, artStyle, checkpoint = '') {
  return resolveComfyAutoLora(rawLora, { kind, artStyle, checkpoint });
}

function setComfySelectUnused(sel, isUsed, label = '无需填写') {
  if (!sel) return;
  const unusedVal = '__unused__';
  if (!isUsed) {
    if (sel.value !== unusedVal) {
      sel.dataset.lastComfyValue = sel.value || '';
    }
    let opt = sel.querySelector('option[data-unused-opt]');
    if (!opt) {
      opt = document.createElement('option');
      opt.value = unusedVal;
      opt.dataset.unusedOpt = '1';
      sel.prepend(opt);
    }
    opt.textContent = label;
    sel.value = unusedVal;
    return;
  }
  const stale = sel.querySelector('option[data-unused-opt]');
  if (stale) stale.remove();
  if (sel.value === unusedVal || !sel.value) {
    const prev = sel.dataset.lastComfyValue;
    if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
      sel.value = prev;
    } else if (sel.options.length) {
      sel.selectedIndex = 0;
    }
  }
}

function renderDialogComfyFields(prefix, initInstHtml, initCkptHtml, initLoraVal) {
  return `
        <div data-${prefix}-comfy-wrap>
          <label data-${prefix}-inst-wrap style="display:grid;gap:4px"><span>节点实例</span><select class="ctl" data-${prefix}-inst>${initInstHtml}</select></label>
          <label data-${prefix}-ckpt-wrap style="display:grid;gap:4px"><span>Checkpoint 权重</span><select class="ctl" data-${prefix}-ckpt>${initCkptHtml}</select></label>
          <label data-${prefix}-lora-wrap style="display:grid;gap:4px"><span>风格 LoRA</span>
            <select class="ctl" data-${prefix}-lora>
              ${loraOptionsMarkup(null, initLoraVal)}
            </select>
          </label>
        </div>`;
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
      const lead = leadByBatch.get(step.batch_id);
      const leadGen = lead?.job_id ? genMap.get(Number(lead.job_id)) : null;
      items.push({
        parent: { jobId: lead?.job_id || null, variantId: step.variant_id || null },
        spec: {
          label: step.label,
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
    const metaParts = [
      `作业 #${j.job_id}`,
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
      parent.jobId ? `依赖作业 #${parent.jobId} 完成后自动提交` : '等待前置作业完成后自动提交',
      spec.provider_code ? `${spec.execution_mode === 'cloud' ? '云端' : '本地'} ${spec.provider_code || ''}/${spec.model_code || ''}` : '',
      p.checkpoint ? `权重 ${p.checkpoint}` : '',
      p.lora ? `风格 ${p.lora}` : '',
      parent.variantId ? `形态 #${parent.variantId}` : '',
    ].filter(Boolean);
    return `
    <div class="ad-ref">
      <div>
        <div class="t-strong">资产图像候选 · ${escapeHtml(spec.label || spec.purpose || '接力视角')}
          <span class="chip gray" title="等待前置参考图生成完成后自动入队">等待前置完成</span></div>
        <p class="t-dim">${escapeHtml(metaParts.join(' · '))}</p>
      </div>
      <span class="t-dim" style="font-size:12px">待自动接力</span>
    </div>`;
  };
  const pendingSuffix = pendingFollowups.length ? ` · 另有 ${pendingFollowups.length} 条待接力任务` : '';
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
const importingTurnaroundJobIds = new Set(); // 跨挂载实例去重，避免重渲染/重复路由后并发入槽同一 jobId
let activeDetailMountToken = 0;
function trackTurnaroundJobs(submitted) {
  rememberTurnaroundJobLabels(submitted);
  const slotKey = ({ assetId, variantId, purpose }) => `${assetId}:${variantId || 0}:${purpose}`;
  const slots = new Set(submitted.map(slotKey));
  saveTurnaroundPending([...pendingTurnaroundJobs.filter((item) => !slots.has(slotKey(item))), ...submitted]);
}

async function enqueueTurnaround(projectId, assetId, variantId, steps) {
  const request = {
    request_key: globalThis.crypto?.randomUUID?.() || `asset-${Date.now()}-${Math.random().toString(36).slice(2)}`,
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
let nextSection = null;
let keepDrawCardAssetId = null; // 生成角色设定集后保持抽卡面板展开，方便连续重抽或再抽新角色
let basicDraft = null;

const BASIC_FIELDS = '#ad-kind, #ad-name, #ad-tags, #ad-aliases, #ad-summary, #ad-global, [data-attr-key], #ad-prompt, #ad-prompt-en, #ad-prompt-en-source';

function englishPromptState({ consistency_prompt, consistency_prompt_en, consistency_prompt_en_source }) {
  if (!consistency_prompt_en) return 'empty';
  if (consistency_prompt_en_source === '') return 'manual';
  return consistency_prompt_en_source === consistency_prompt ? 'current' : 'stale';
}
const PROMPT_HISTORY_LIMIT = 8;
const COMPLETE_COVER_META = {
  character: {
    primaryPurpose: '封面定妆',
    newBtnText: '✨ 保存并按正视图补全3视角',
    hasPrimaryBtnText: '✨ 按正面定妆照补全3视角',
    fallbackBtnText: '✨ 按当前主图补全3视角',
    title: '优先以「正面定妆照（全身）」作为参考图，生成其余 3 个视角（三视图、面部特写、背面细节）',
    emptyErr: '请先在第 1 格「封面定妆」导入一张正视图。',
    newEmptyErr: '请先预选一张正视图作为封面。',
    modalNewTitle: '创建角色并补全其余 3 个视角',
    modalEditTitle: '以当前封面图补全其余 3 个视角',
    otherLabels: '三视图、面部特写、背面细节',
    unitWord: '视角',
  },
  scene: {
    primaryPurpose: '全景定调',
    newBtnText: '✨ 保存并按全景定调补全3视角',
    hasPrimaryBtnText: '✨ 按全景定调补全3视角',
    fallbackBtnText: '✨ 按当前主图补全3视角',
    title: '优先以「全景定调」作为参考图，保持建筑地标与氛围一致，生成其余 3 张场景设定图（机位结构、光影时段、材质细节）',
    emptyErr: '请先在第 1 格「全景定调」导入一张场景主图。',
    newEmptyErr: '请先预选一张场景图作为全景定调参考。',
    modalNewTitle: '创建场景并补全其余 3 张设定图',
    modalEditTitle: '以当前全景图补全其余 3 张设定图',
    otherLabels: '机位结构、光影时段、材质细节',
    unitWord: '场景设定图',
  },
  prop: {
    primaryPurpose: '正面全貌',
    newBtnText: '✨ 保存并按正面全貌补全设定图',
    hasPrimaryBtnText: '✨ 按正面全貌补全设定图',
    fallbackBtnText: '✨ 按当前主图补全设定图',
    title: '优先以「正面全貌」作为参考图，补全比例对照、材质细节，可按需生成使用状态',
    emptyErr: '请先在第 1 格「正面全貌」导入一张道具主图。',
    newEmptyErr: '请先预选一张道具图作为正面全貌参考。',
    modalNewTitle: '创建道具并补全设定图',
    modalEditTitle: '以当前主图补全设定图',
    otherLabels: '比例对照、材质细节、可选使用状态',
    unitWord: '道具设定图',
  },
};
function completeCoverMeta(kind) {
  return COMPLETE_COVER_META[kind] || COMPLETE_COVER_META.character;
}
const SCENE_VARIANT_DESCRIPTION_INSTRUCTION = [
  '把【形态名称】和【变化描述草稿】整理成60～180字中文参考图编辑指令。开头先写必须画出的变化，逐项保留用户点名的要素。',
  '用“点燃”“新增”“加深”等动作写清变化对象、画面位置和可见结果。描述火光时，写出画内可见的火源或火焰、位置和颜色，再写它照亮的物体或表面。明确要求画外光源时，写清入光方向和受光范围。',
  '要求变更机位或景别时，明确新的机位、高低和朝向。只改光照、天气或战损状态时，沿用底图机位和构图。',
  '最后简述要保留的固定建筑、地形、地标和画风，保留原场景空间关系，避免复述整份基础设定。输出一段可直接生图的文本。',
].join('');

const SCENE_FOLLOWUP_PROMPTS = {
  '全景定调': 'Keep the exact same environment, architecture, focal landmarks, and atmosphere from the reference image; generate a wide establishing shot showing full spatial layout and architectural perspective, quiet uninhabited architectural environment',
  '机位结构': 'Dramatically relocate the camera far above and diagonally to the side (do NOT keep the ground-level eye-level frontal framing or centered symmetry of the reference image): render an elevated 45-degree high-angle bird\'s-eye aerial shot looking diagonally down over the exact same environment, architecture, structures, pathways, and focal landmarks from the reference image, clearly showing top-down spatial layout and relative positions, quiet uninhabited architectural environment',
  '光影时段': 'Relight the exact same architecture and environment from the reference image into a balanced golden twilight dusk atmosphere: warm low-angle sunlight breaking diagonally through mist, cool blue-slate shadow fill across the stone surfaces, gentle warm lanterns with volumetric light, and natural filmic color balance (avoid oversaturated orange or red cast), quiet uninhabited architectural environment',
  '材质细节': 'Zoom in tightly for a macro close-up still-life detail shot focusing strictly on the architectural surface textures, stone, wood, metal craftsmanship, floor materials, and signature environmental props from the reference image; shallow depth of field, tight framing, quiet uninhabited environment',
};
const PROP_FOLLOWUP_PROMPTS = {
  '比例对照': 'Change layout from the single angled view in the reference image into a 3-view orthographic prop turnaround sheet (still life product render): arrange [1] LEFT straight-on front view, [2] CENTER strict side profile view, and [3] RIGHT straight-on back view side by side with a clean minimal scale reference bar on a pure solid white background, preserving the exact prop materials and markings',
  '材质细节': 'Extreme 10x macro close-up of the existing surface details, material grain, and craftsmanship of the reference prop (tight crop, shallow depth of field, still life macro photography on a clean neutral background)',
};
const PROP_GENERATION_MODES = [
  ['quad', '道具基础设定集（3 张）'],
  ['with-state', '道具设定集＋使用状态（4 张）'],
  ['single', '仅正面全貌（1 张）'],
];

function buildPropUseStatePrompt(asset, variant = null) {
  return [
    'Show one isolated prop on a clean neutral background. Apply only the visual use-state change explicitly defined below. Preserve the existing silhouette, materials, ornamentation, and all parts unaffected by that change. Do not invent components or internal structures. If the design defines no visible use-state change, retain the existing appearance.',
    variant ? `Current form: ${variant.name}. ${variant.prompt || ''}`.trim() : '',
    asset.summary ? `Prop function: ${asset.summary}` : '',
    asset.consistency_prompt ? `Prop design: ${asset.consistency_prompt}` : '',
  ].filter(Boolean).join('\n');
}

const VARIANT_CHANGE_DIMS = [
  { key: 'outfit', label: '服饰', en: 'outfit and clothing', lockEn: 'outfit', defaultOn: true },
  { key: 'hair', label: '发饰/发型', en: 'hairstyle and hair accessories', lockEn: 'hairstyle, hair color, and hairpins', defaultOn: false },
  { key: 'accessory', label: '配饰/器物', en: 'accessories and handheld props', lockEn: 'accessories', defaultOn: false },
  { key: 'form', label: '容貌/形态变化', en: 'facial expression/marks, eyes, and form transformation', lockEn: 'face, eyes, and body proportions', defaultOn: false },
];

function readVariantDims(variant) {
  if (Array.isArray(variant?.change_dims) && variant.change_dims.length) {
    return new Set(variant.change_dims);
  }
  const variantId = typeof variant === 'object' && variant !== null ? variant.id : variant;
  try {
    const arr = JSON.parse(window.localStorage.getItem(`fv.variant_dims.${variantId}`) || 'null');
    if (Array.isArray(arr) && arr.length) return new Set(arr);
  } catch { /* ignore */ }
  return new Set(VARIANT_CHANGE_DIMS.filter((d) => d.defaultOn).map((d) => d.key));
}

function saveVariantDims(variantId, keys) {
  try {
    window.localStorage.setItem(`fv.variant_dims.${variantId}`, JSON.stringify([...keys]));
  } catch { /* ignore */ }
}

function renderVariantDimChecks(selectedSet, attrName) {
  return `<div style="display:flex;flex-wrap:wrap;gap:8px 14px">${VARIANT_CHANGE_DIMS.map((d) => `
    <label class="chk" style="min-width:110px">
      <input type="checkbox" ${attrName}="${d.key}"${selectedSet.has(d.key) ? ' checked' : ''}>
      <span>${escapeHtml(d.label)}</span>
    </label>`).join('')}</div>`;
}

function buildVariantLockPrompt(selectedSet, genderWord, variantDesc) {
  const locked = VARIANT_CHANGE_DIMS.filter((d) => !selectedSet.has(d.key)).map((d) => d.lockEn);
  const changed = VARIANT_CHANGE_DIMS.filter((d) => selectedSet.has(d.key)).map((d) => d.en);
  const keepClause = locked.length
    ? `Keep the exact same ${genderWord}character's ${locked.join(', ')} 100% unchanged from the reference image`
    : `Keep the core facial identity, bone structure, and art style of the ${genderWord}character from the reference image`;
  const changeClause = changed.length ? `modifying ONLY the ${changed.join(' and ')}` : 'updating the character form';
  return `${keepClause}; generate a head-to-toe full-body front view standing straight facing viewer on a clean solid white background, ${changeClause} according to: ${variantDesc}`;
}
const EXPRESSION_PRESETS = [
  { key: 'smile', label: '自然微笑', zh: '嘴角明显上扬、眼角微弯的温柔闭口微笑（抿唇不露齿）', en: 'warm closed-mouth smile with clearly upturned mouth corners, gently raised cheeks, soft crinkling smiling eyes, relaxed cheerful gaze (lips softly closed, no teeth showing)' },
  { key: 'calm', label: '平静', zh: '日常放松的平静神态，眉眼舒展、双唇自然微合', en: 'calm, peaceful relaxed expression with softly resting neutral lips, relaxed eyebrows, and steady serene gaze' },
  { key: 'surprised', label: '惊讶', zh: '挑眉瞪眼、双唇明显微张的惊讶神态', en: 'wide-eyed shocked and surprised expression with raised eyebrows and clearly parted open lips' },
  { key: 'shy', label: '害羞', zh: '脸颊与耳尖明显泛红、眼神害羞侧避的含蓄神态', en: 'noticeably shy blushing expression with rosy cheeks and red ear tips, eyes glancing bashfully aside, softly pressed lips' },
  { key: 'serious', label: '认真', zh: '双眉紧蹙、目光锐利坚定的战斗/认真神态', en: 'intense focused combat expression with deeply furrowed angry brows, sharp narrowed determined eyes, and firm clenched jaw' },
  { key: 'aggrieved', label: '委屈', zh: '眉梢下垂、眼眶湿润且明显嘟嘴的委屈神态', en: 'sad aggrieved expression with upturned inner eyebrows, glistening teary eyes, and noticeably pouting downturned lips' },
];
const imageUrl = (path) => `/files/${path}`;

function readPromptHistory(assetId) {
  try {
    const items = JSON.parse(window.localStorage.getItem(`fv.prompt_history.${assetId}`) || '[]');
    if (!Array.isArray(items)) return [];
    const history = [];
    for (const item of items) {
      if (typeof item?.prompt !== 'string' || typeof item.savedAt !== 'string'
        || !Number.isFinite(Date.parse(item.savedAt))) continue;
      const { prompt, savedAt, attrs, summary, source } = item;
      const snapshot = { prompt, savedAt };
      if (attrs && typeof attrs === 'object' && !Array.isArray(attrs)) {
        snapshot.attrs = Object.fromEntries(Object.entries(attrs).filter(([, value]) => typeof value === 'string'));
      }
      if (typeof summary === 'string') snapshot.summary = summary;
      if (typeof source === 'string') snapshot.source = source;
      history.push(snapshot);
      if (history.length === PROMPT_HISTORY_LIMIT) break;
    }
    return history;
  } catch {
    return [];
  }
}

function savePromptSnapshot(assetId, prompt, { attrs = null, summary = null, source = '' } = {}) {
  const history = readPromptHistory(assetId);
  const normAttrs = attrs && typeof attrs === 'object' ? attrs : null;
  const samePrompt = history[0]?.prompt === prompt;
  const sameAttrs = JSON.stringify(history[0]?.attrs || null) === JSON.stringify(normAttrs);
  if (samePrompt && sameAttrs) return history;
  const snapshot = {
    prompt,
    ...(normAttrs ? { attrs: normAttrs } : {}),
    ...(typeof summary === 'string' ? { summary } : {}),
    ...(source ? { source } : {}),
    savedAt: new Date().toISOString(),
  };
  const updated = [snapshot, ...history.slice(0, PROMPT_HISTORY_LIMIT - 1)];
  try {
    window.localStorage.setItem(`fv.prompt_history.${assetId}`, JSON.stringify(updated));
    return updated;
  } catch {
    return history;
  }
}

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

export function setNewAssetKind(kind) {
  newAssetKind = ['character', 'scene', 'prop'].includes(kind) ? kind : 'character';
}

export function setAssetDetailSection(sec) {
  nextSection = sec;
}

let pendingGapTarget = null;

export function setAssetGapTarget(assetId, purpose, variantId) {
  pendingGapTarget = { assetId, purpose, variantId };
  setAssetDetailSection(variantId ? 'profile' : 'refs');
}

const split = (v) => v.split(/[,，]/).map((x) => x.trim()).filter(Boolean);

async function load(id) {
  let asset = null;
  try {
    asset = await api.asset(id);
  } catch (err) {
    return { error: err.message || '读不到这条资产', status: err.status };
  }
  const [shotsRes, profileRes, variantsRes, gensRes, impactRes, optsRes, stepsRes] = await Promise.allSettled([
    api.assetShots(id),
    asset.kind === 'character' ? api.assetProfile(id) : Promise.resolve(null),
    api.assetVariants(id),
    store.currentId ? api.assetGenerations(store.currentId, id) : Promise.resolve([]),
    asset.ref_shot_count > 0 ? api.assetImpact(id) : Promise.resolve(null),
    store.can('job:submit') ? api.providerOptions({ includeUnregistered: true }) : Promise.resolve([]),
    store.currentId && store.can('job:read') && (asset.project_id == null || asset.project_id === store.currentId)
      ? api.assetGenerationSteps(store.currentId, id) : Promise.resolve([]),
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
  const textOptions = optsRes.status === 'fulfilled'
    ? (optsRes.value || []).filter((o) => o.capability === 'text')
    : [];
  const imageOptions = optsRes.status === 'fulfilled'
    ? (optsRes.value || []).filter((o) => o.capability === 'image')
    : [];
  return { asset, shots, refsError, profile, profileError, variants, variantsError,
    steps: stepsRes.status === 'fulfilled' ? stepsRes.value : [],
    stepsError: stepsRes.status === 'rejected' ? (stepsRes.reason?.message || '暂时无法读取') : '',
           gens, gensError, impact, textOptions, imageOptions };
}

const ATTR_FIELDS_BY_KIND = {
  character: [
    { key: 'vibe_render', label: '画风质感与体态', placeholder: '例：电影级 UE5 3D 国漫 CG 渲染，清冷克制' },
    { key: 'body_age', label: '年龄段与体型', placeholder: '例：成年女性，约 7.5 头身清瘦修长' },
    { key: 'face_shape', label: '脸型与骨相', placeholder: '例：东亚清雅美型骨相，鹅蛋脸，下颌收敛' },
    { key: 'eyes_makeup', label: '眉眼与眼妆', placeholder: '例：眼型狭长微垂，淡霜灰蓝瞳，眼尾淡绯' },
    { key: 'hair_style', label: '发型与发色', placeholder: '例：银灰近白长发，中分垂顺及腰，额前碎发' },
    { key: 'hair_accessory', label: '发饰与头饰', placeholder: '例：头顶素银小莲冠，白绢松系' },
    { key: 'outfit', label: '主服饰与材质', placeholder: '例：月白窄袖道袍，外罩半透霜青长披' },
    { key: 'accessories', label: '随身配饰与器物', placeholder: '例：左腰青铜小丹炉，右腰素鞘长剑' },
  ],
  scene: [
    { key: 'vibe_render', label: '画风质感与氛围', placeholder: '例：赛璐璐线稿，幽静而空旷' },
    { key: 'space_layout', label: '空间结构与构图', placeholder: '例：石阶从前景通向中庭，回廊沿两侧延伸' },
    { key: 'architecture', label: '建筑风格与时期', placeholder: '例：明代木构院落，歇山顶与斗拱' },
    { key: 'lighting_weather', label: '光照与天气时段', placeholder: '例：薄雾清晨，东侧斜光穿过回廊' },
    { key: 'palette_material', label: '主色调与材质', placeholder: '例：灰青石板与栗色木梁，铜件带锈绿' },
    { key: 'focal_landmarks', label: '核心地标与陈设', placeholder: '例：中庭中央立一口青铜钟，左侧摆两只石灯' },
  ],
  prop: [
    { key: 'vibe_render', label: '画风质感与风格', placeholder: '例：半写实厚涂，复古机械风' },
    { key: 'shape_scale', label: '造型轮廓与尺寸比例', placeholder: '例：掌心大小的扁圆表壳，短柄约占全长三分之一' },
    { key: 'material_craft', label: '主体材质与工艺', placeholder: '例：冲压黄铜外壳，玻璃镜面嵌入铜框' },
    { key: 'color_finish', label: '配色与表面质感', placeholder: '例：暗金配墨绿，主体拉丝，边缘抛光' },
    { key: 'wear_detail', label: '岁月痕迹与特殊纹样', placeholder: '例：边缘有细划痕，背面蚀刻三圈同心纹' },
    { key: 'functional_parts', label: '结构细节与部件', placeholder: '例：顶部有滚花旋钮，右侧铰链连接翻盖' },
  ],
};

const CONSISTENCY_SUFFIX_BY_KIND = {
  character: '正面、侧面、背面比例一致。',
  scene: '不同镜头下空间布局、光照与核心地标保持一致。',
  prop: '不同视角下道具比例、材质与部件位置保持一致。',
};

const CONCEPT_BY_KIND = {
  character: { title: '角色人设', term: '人设', theme: '例如：白发剑客、异色瞳' },
  scene: { title: '场景设定', term: '场景设定', theme: '例如：雨夜旧码头、青铜钟庭院' },
  prop: { title: '道具设定', term: '道具设定', theme: '例如：齿轮怀表、星纹罗盘' },
};

function renderAppearanceAttrFields(attrs, { kind, canEdit, canAi }) {
  const safeAttrs = attrs && typeof attrs === 'object' ? attrs : {};
  return ATTR_FIELDS_BY_KIND[kind].map(({ key, label, placeholder }) => {
    const val = escapeHtml(safeAttrs[key] || '');
    const rerollBtn = canEdit && canAi
      ? `<button type="button" class="btn xs ad-attr-reroll" data-reroll-attr="${key}" title="保留其他属性，仅重骰「${label}」">🎲 重骰</button>`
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

function renderCharacterTools(data, isNew, hidden) {
  const { kind } = data.asset;
  const concept = CONCEPT_BY_KIND[kind];
  const isBadHealth = (o) => ['missing', 'unconfigured', 'unregistered'].includes(o.health_state);
  const textOpts = data.textOptions || [];
  const textPref = textOpts.find((o) => o.backend === 'local' && !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || textOpts.find((o) => !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || textOpts.find((o) => !isBadHealth(o))
    || textOpts[0];
  const textOptHtml = textOpts.map((o, idx) => {
    const val = `${o.backend}|${o.provider}|${o.model}`;
    const sel = textPref && o === textPref ? ' selected' : (!textPref && idx === 0 ? ' selected' : '');
    const tag = o.backend === 'cloud' ? '云端' : '本地';
    const warn = isBadHealth(o)
      ? (o.backend === 'local' && o.provider === 'ollama' ? '（未启动，将自动拉起）' : `（${HEALTH_LABEL[o.health_state] || '不可用'}）`)
      : (o.validation_state === 'ok' ? '（已验证）' : '');
    return `<option value="${escapeHtml(val)}"${sel}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${warn}</option>`;
  }).join('');
  const imgOpts = data.imageOptions || [];
  const imgPref = imgOpts.find((o) => o.backend === 'local' && !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || imgOpts.find((o) => !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || imgOpts.find((o) => !isBadHealth(o))
    || imgOpts[0];
  const imgOptHtml = imgOpts.map((o, idx) => {
    const val = `${o.backend}|${o.provider}|${o.model}`;
    const sel = imgPref && o === imgPref ? ' selected' : (!imgPref && idx === 0 ? ' selected' : '');
    const tag = o.backend === 'cloud' ? '云端' : '本地';
    const warn = isBadHealth(o) ? `（${HEALTH_LABEL[o.health_state] || '不可用'}）`
      : (o.validation_state === 'ok' ? '（已验证）' : '');
    return `<option value="${escapeHtml(val)}"${sel}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${warn}</option>`;
  }).join('');
  const leadOptHtml = imgOpts.map((o) => {
    const val = `${o.backend}|${o.provider}|${o.model}`;
    const tag = o.backend === 'cloud' ? '云端' : '本地';
    const warn = isBadHealth(o) ? `（${HEALTH_LABEL[o.health_state] || '不可用'}）`
      : (o.validation_state === 'ok' ? '（已验证）' : '');
    return `<option value="${escapeHtml(val)}">${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${warn}</option>`;
  }).join('');
  const styleKey = store.current?.art_style || '2d';
  const genreKey = store.current?.genre_style || 'anime_fantasy';
  const styleLabel = styleKey === '3d' ? '3D 国漫 CG'
    : (styleKey === '25d' ? '2.5D 半写实' : '2D 赛璐璐');
  const GENRE_LABELS = {
    xianxia: '东方仙侠', guofeng_wuxia: '国风武侠', anime_fantasy: '日系奇幻',
    urban_romance: '现代都市', cyberpunk: '赛博朋克', apocalypse: '末世废土',
    western_fantasy: '欧美奇幻', cute_comedy: '萌系日常',
  };
  const genreLabel = GENRE_LABELS[genreKey] || '日系奇幻';
  const notes = (store.current?.style_notes || '').trim();
  const styleTitle = notes || '可在项目中心修改项目画风';
  const hasReferenceSlots = !isNew && data.asset.ref_images.some((path) =>
    slotsForKind('character').some(({ key }) => key === data.asset.image_purposes?.[path]));
  return {
    persona: `<section class="ad-character-tools ad-persona-tools" id="ad-random-card"
                     aria-labelledby="ad-persona-title"${hidden ? ' hidden' : ''}>
      <h3 id="ad-persona-title">${concept.title}</h3>
      <div class="ad-persona-grid">
        <div class="ad-persona-row">
          <label class="ad-character-field" for="ad-rand-theme">
            <span>灵感词 <small>选填</small></span>
            <input id="ad-rand-theme" class="ctl" maxlength="100" placeholder="${concept.theme}">
          </label>
          <button type="button" class="btn" id="ad-rand-btn">随机生成${concept.term}</button>
          <button type="button" class="btn" id="ad-rand-cancel" hidden>取消</button>
        </div>
        <div class="ad-character-field ad-persona-model-field">
          <span id="ad-rand-model-label">${concept.term}模型</span>
          <select class="ctl" id="ad-rand-model" aria-labelledby="ad-rand-model-label">
            ${textOptHtml || '<option value="">暂无可用文本模型</option>'}
          </select>
        </div>
      </div>
      <p class="ad-character-status" id="ad-rand-status" role="status"></p>
    </section>`,
    images: `<section class="ad-character-tools ad-image-tools" id="ad-tv-card"
                     aria-labelledby="ad-tv-title"${hidden ? ' hidden' : ''}>
      <div class="ad-image-head">
        <h3 id="ad-tv-title">生成设定图</h3>
        <span class="ad-project-style" title="${escapeHtml(styleTitle)}">项目画风 · ${escapeHtml(`${styleLabel} / ${genreLabel}`)}</span>
      </div>
      <div class="ad-generation-fields" id="ad-tv-settings">
        <label class="ad-character-field" for="ad-tv-mode">
          <span>生成内容</span>
          <select class="ctl" id="ad-tv-mode" aria-label="生成内容">
            ${kind === 'scene' ? `
              <option value="quad">场景四视角设定集（全景定调、机位结构、光影时段、材质细节）</option>
              <option value="single">仅全景定调（1 张）</option>` : kind === 'prop' ? `
              ${PROP_GENERATION_MODES.map(([value, label]) => `<option value="${value}">${label}</option>`).join('')}` : `
              <option value="quad">四格设定集（封面、三视图、特写、背面）</option>
              <option value="single">仅三视图（1 张）</option>`}
          </select>
        </label>
        <label class="ad-character-field" id="ad-tv-tpl-wrap" hidden><span>工作流模板</span>
          <select class="ctl" id="ad-tv-template" aria-label="生图参数模板">
            <option value="">默认参数（不套模板）</option>
          </select>
        </label>
        <div class="ad-engine-group">
          <div class="ad-engine-group-title"><span>主力生图引擎与权重</span><small>用于生成单图或接力后的全部视图</small></div>
          <div class="ad-character-field">
            <span>生图引擎与模型</span>
            <select class="ctl" id="ad-tv-model" aria-label="生图模型">
              ${imgOptHtml || '<option value="">暂无可用生图模型（请先到模型中心配置）</option>'}
            </select>
          </div>
          <label class="ad-character-field" id="ad-tv-inst-wrap"><span>节点实例</span>
            <select class="ctl" id="ad-tv-instance" aria-label="ComfyUI 节点实例">
              <option value="">默认启用实例</option>
            </select>
          </label>
          <label class="ad-character-field" id="ad-tv-ckpt-wrap"><span>Checkpoint</span>
            <select class="ctl" id="ad-tv-checkpoint" aria-label="ComfyUI Checkpoint">
              <option value="">自动匹配（仅 ComfyUI 时生效）</option>
            </select>
          </label>
          <label class="ad-character-field" id="ad-tv-lora-wrap"><span>风格 LoRA</span>
            <select class="ctl" id="ad-tv-lora" aria-label="FLUX 风格 LoRA">
              ${loraOptionsMarkup(null, 'auto')}
            </select>
          </label>
        </div>
        <div class="ad-engine-group" id="ad-tv-lead-group">
          <div class="ad-engine-group-title"><span>首图接力引擎</span><small>可选 · 先用高质模型出首图，再交由主引擎补全视图</small></div>
          <div class="ad-character-field ad-generation-wide" id="ad-tv-lead-wrap">
            <span>首图接力引擎与模型</span>
            <select class="ctl" id="ad-tv-lead-model" aria-label="首图接力模型">
              <option value="">同「生图引擎与模型」（不接力）</option>
              ${leadOptHtml}
            </select>
          </div>
          <label class="ad-character-field is-disabled" id="ad-tv-lead-ckpt-wrap"><span>首图 Checkpoint</span>
            <select class="ctl" id="ad-tv-lead-ckpt" aria-label="首图 ComfyUI Checkpoint" disabled>
              <option value="">未选择接力 ComfyUI</option>
            </select>
          </label>
          <label class="ad-character-field is-disabled" id="ad-tv-lead-lora-wrap"><span>首图风格 LoRA</span>
            <select class="ctl" id="ad-tv-lead-lora" aria-label="首图 ComfyUI LoRA" disabled>
              <option value="">未选择接力 ComfyUI</option>
            </select>
          </label>
        </div>
      </div>
      <div class="ad-checkpoint-feedback" id="ad-tv-checkpoint-feedback" hidden>
        <div class="ad-checkpoint-message">
          <span id="ad-tv-checkpoint-status" role="status"></span>
          <button class="btn xs" type="button" id="ad-tv-checkpoint-retry" hidden>重试</button>
        </div>
        <details id="ad-tv-checkpoint-error" hidden>
          <summary>技术详情</summary>
          <p id="ad-tv-checkpoint-error-text"></p>
        </details>
      </div>
      ${hasReferenceSlots ? '<p class="ad-character-note">任务入队后，若对应槽位已有图，会清除旧图。</p>' : ''}
      <p class="ad-character-status" id="ad-tv-status" role="status">${imgOpts.length ? '' : '请在模型中心配置生图模型。'}</p>
      <details class="ad-tv-preview" id="ad-tv-prompt-preview">
        <summary>最终拼装 Prompt 与预估费用</summary>
        <div class="ad-tv-preview-body"></div>
      </details>
      <div class="ad-image-actions">
        <button type="button" class="btn primary" id="ad-save-tv"${imgOpts.length ? '' : ' disabled'}>${isNew ? '保存并生成设定集' : `为当前${ASSET_KIND_LABELS[kind] || '角色'}重生成设定集`}</button>
        <button type="button" class="btn ghost" id="ad-copy-gpt">复制 GPT 设定图提示词</button>
      </div>
    </section>`,
  };
}

export async function renderDetail(id) {
  const isNew = id === 'new';
  const requestedSection = nextSection;
  nextSection = null;
  if (isNew) {
    pendingImages.forEach((p) => { if (p.url) URL.revokeObjectURL(p.url); });
    pendingImages = [];
  }
  const newProviderOptions = isNew && store.can('job:submit')
    ? await api.providerOptions({ includeUnregistered: true }).catch(() => [])
    : [];
  const newTextOptions = newProviderOptions.filter((o) => o.capability === 'text');
  const newImageOptions = newProviderOptions.filter((o) => o.capability === 'image');
  const data = isNew ? {
    isNew: true,
    asset: {
      id: null, project_id: store.currentId, kind: newAssetKind,
      kind_label: ASSET_KIND_LABELS[newAssetKind] || '角色',
      name: '', summary: '', consistency_prompt: '', tags: [], aliases: [],
      appearance_attrs: {}, ref_images: [], ref_shot_count: 0, image_purposes: {}, version: '',
      created_at: '', updated_at: '',
    },
    shots: [], refsError: '', profile: null, profileError: '',
    variants: [], variantsError: '', gens: [], gensError: '', impact: null,
    textOptions: newTextOptions, imageOptions: newImageOptions,
  } : await load(id);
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
        <p><button class="btn" data-back>返回资产列表</button></p>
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
  const canEdit = isNew ? store.can('asset:write') : (store.can('asset:write') && (!isGlobal || store.isManager));
  const gap = pendingGapTarget?.assetId === a.id ? pendingGapTarget : null;
  const gapUpload = (target) => `<div class="ad-slot-bar" data-ad-gap-destination>
    <b>待补 · ${escapeHtml(target.purpose)}</b>
    ${canEdit ? `<label class="btn xs primary">上传此用途参考图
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
  activeSection = requestedSection ?? activeSection;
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

  const canDraw = canEdit && store.can('job:submit') && store.currentId;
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
                <label for="ad-name">名称</label>
                <input id="ad-name" class="ctl" maxlength="60" value="${escapeHtml(a.name)}"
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
            ${a.ref_shot_count ? `<p class="note" style="margin-top:8px">当前被 <b>${a.ref_shot_count}</b> 条镜头引用${signedCount ? `（含 <b>${signedCount}</b> 条已签字正式产物）` : ''}${impactCounts?.stale ? `，其中 <b>${impactCounts.stale}</b> 镜源已过期` : ''}；修改一致性提示词或更换封面后，相关镜头产物将标记为源已变。</p>` : ''}
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2 id="ad-attrs-heading">${a.kind === 'character' ? '外貌' : '视觉'}属性与一致性提示词</h2></div>
          <div class="card-body ad-studio-body">
            ${renderAppearanceAttrsCard(a.appearance_attrs, {
              kind: a.kind,
              canEdit,
              canAi: Boolean(store.can('job:submit') && store.currentId),
            })}
            <div class="ad-field ad-field-full">
              <label for="ad-prompt">一致性提示词</label>
              <div class="ad-prompt-col">
                <textarea id="ad-prompt" class="ctl" rows="5" maxlength="1000"
                          placeholder="可先写几个关键特征词，再点下方「AI 完善提示词」扩写润色"${canEdit ? '' : ' disabled'}
                    >${escapeHtml(a.consistency_prompt)}</textarea>
                <label class="ad-prompt-en-label" for="ad-prompt-en" style="display:block;font-size:12px;color:var(--ink-2);margin-top:8px;margin-bottom:4px">英文生图提示词</label>
                <textarea id="ad-prompt-en" class="ctl" rows="3" maxlength="1000"
                          placeholder="可点「译为英文」或手动填写。本地生图未采用英文稿时使用当前中文"${canEdit ? '' : ' disabled'}
                    >${escapeHtml(a.consistency_prompt_en || '')}</textarea>
                <input id="ad-prompt-en-source" type="hidden" value="${escapeHtml(JSON.stringify(a.consistency_prompt_en_source ?? null))}">
                <p class="hint" id="ad-prompt-en-status" role="status"></p>
                ${canEdit ? '<button type="button" class="btn xs" id="ad-keep-prompt-en" hidden>作为独立英文稿使用</button>' : ''}
                ${canEdit ? `<div class="ad-ai-bar">
                ${store.can('job:submit') && store.currentId ? (() => {
                  const textOpts = data.textOptions || [];
                  const isBadHealth = (o) => ['missing', 'unconfigured', 'unregistered'].includes(o.health_state);
                  const preferred = textOpts.find((o) => o.backend === 'local' && !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
                    || textOpts.find((o) => !isBadHealth(o) && (o.health_state === 'ok' || o.validation_state === 'ok'))
                    || textOpts.find((o) => !isBadHealth(o))
                    || textOpts[0];
                  const optHtml = textOpts.map((o, idx) => {
                    const val = `${o.backend}|${o.provider}|${o.model}`;
                    const sel = preferred && o === preferred ? ' selected' : (!preferred && idx === 0 ? ' selected' : '');
                    const tag = o.backend === 'cloud' ? '云端' : '本地';
                    const warn = isBadHealth(o) ? `（${HEALTH_LABEL[o.health_state] || '不可用'}）`
                      : (o.validation_state === 'ok' ? '（已验证）' : '');
                    return `<option value="${escapeHtml(val)}"${sel}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${warn}</option>`;
                  }).join('');
                  return `
                    <div class="ad-ai-group ad-ai-group-grow">
                      <select class="ctl sm ad-ai-model" id="ad-ai-model" aria-label="选择文本模型">
                        ${optHtml || '<option value="">暂无可用文本模型</option>'}
                      </select>
                      <button type="button" class="btn sm" id="ad-ai-refine">✨ AI 完善提示词</button>
                      <button type="button" class="btn sm" id="ad-ai-translate" title="将上方中文一致性提示词提炼翻译为 FLUX/ComfyUI 专用英文短语">🌐 译为英文</button>
                    </div>
                  `;
                })() : ''}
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
                    return `<button type="button" class="btn sm primary" data-complete-from-cover${hasCover ? '' : ' hidden'} title="${escapeHtml(meta.title)}">${btnText}</button>`;
                  })() : ''}
                ${a.kind === 'character'
                  ? `${!isNew && canEdit && store.can('job:submit') && store.currentId && a.ref_images.length ? '<button type="button" class="btn sm" data-gen-exprs title="以面部特写或封面定妆为参考图，直接生成角色表情差分并支持复制提示词">✨ 生成表情差分</button>' : ''}` : ''}
                ${canEdit && isNew ? `<label class="btn sm ad-upload">预选补充参考图
                  <input type="file" id="ad-upload" accept="image/png,image/jpeg,image/webp" multiple hidden>
                </label>` : ''}
              </div></div>
            <div class="card-body">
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
                  return `<figure class="ad-img${isCover ? ' cover' : ''}">
                    ${slotMeta ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(slotMeta.label)}</b><span class="ad-slot-ratio">${escapeHtml(slotMeta.spec)}</span></div>` : ''}
                    <div class="ad-img-wrap">
                      <img src="${escapeHtml(imageUrl(p))}" alt="${escapeHtml(slotMeta ? slotMeta.label : '参考图')}" loading="lazy" data-preview="${escapeHtml(imageUrl(p))}" data-ref-path="${escapeHtml(p)}"${slotMeta ? ` data-slot-key="${escapeHtml(slotMeta.key)}"` : ''}>
                      <span class="ad-dim-badge" data-dim-badge hidden></span>
                    </div>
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
            <div class="bar info ad-tv-watch" data-ad-durable-watch="variant" role="status" hidden></div>
            ${pendingTurnaroundJobs.some((j) => j.assetId === a.id && j.variantId && !j.imported)
              ? '<div class="bar info ad-tv-watch" data-ad-variant-watch role="status"></div>' : ''}
            ${variants.length ? variants.map((v) => `
              <div class="as-variant">
                <div class="as-variant-head"><b>${escapeHtml(v.name)}</b>
                  <span class="chip plain">${escapeHtml(v.variant_type_label)}</span>
                  <span class="t-dim">${v.image_count} 图${v.source_job_id ? ` · 来源作业 #${v.source_job_id}` : ''}</span>
                  ${canEdit ? `
                    <div style="margin-left:auto;display:flex;gap:6px;flex-wrap:wrap">
                      ${canDraw && a.ref_images.length ? `
                      ${v.ref_images.length ? `<button type="button" class="btn xs" data-gen-variant-views="${v.id}" title="${a.kind === 'scene' ? '以当前视角首图为参考，补全机位结构、光影时段或材质细节并归档到该视角' : a.kind === 'prop' ? '以当前形态首图为参考，补全比例对照、材质细节或使用状态并归档到该形态' : '以当前形态首图为参考，补全三视图、面部特写或背面图并归档到该形态'}">✨ 补全视角</button>` : ''}
                      ${a.kind === 'character' && v.ref_images.length ? `<button type="button" class="btn xs" data-gen-variant-exprs="${v.id}" title="以当前形态特写或定妆图为参考，生成表情差分并归档到该形态">✨ 表情差分</button>` : ''}
                      <button type="button" class="btn xs primary" data-gen-variant="${v.id}" title="${a.kind === 'scene' ? '以场景全景基础图为参考，生成该视角的场景图并自动归档' : a.kind === 'prop' ? '以道具正面全貌为参考，生成该形态的道具图并自动归档' : '以角色本体正面定妆照锁脸，仅替换服饰/造型生成该形态定妆图并自动归档'}">${a.kind === 'scene' ? '✨ 视角生图' : a.kind === 'prop' ? '✨ 形态生图' : '✨ 保脸生图'}</button>` : ''}
                      <button type="button" class="btn xs danger" data-del-variant="${v.id}"
                        aria-label="删除形态「${escapeHtml(v.name)}」">删除形态</button>
                    </div>` : ''}</div>
                ${gap?.variantId === v.id ? gapUpload(gap) : ''}
                ${v.prompt ? `<p class="t-desc">${escapeHtml(v.prompt)}</p>` : ''}
                ${v.ref_images.length ? `<div class="ad-imgs">${v.ref_images.map((ip) => {
                  const pLabel = v.image_purposes?.[ip] || '';
                  return `<figure class="ad-img">
                    ${pLabel ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(pLabel)}</b></div>` : ''}
                    <div class="ad-img-wrap">
                      <img src="${escapeHtml(`/files/${ip}`)}" alt="${escapeHtml(v.name)} 的图"
                        loading="lazy" data-preview="${escapeHtml(`/files/${ip}`)}">
                    </div>
                    ${canEdit ? `<figcaption><button type="button" class="btn xs danger" data-rm-variant-img="${escapeHtml(ip)}" data-variant-id="${v.id}">删除</button></figcaption>` : ''}
                  </figure>`;
                }).join('')}</div>`
                  : '<p class="t-dim">这个形态还没有图。</p>'}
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
                    : imp.stale ? '<span class="chip amber">源已变 · 建议重跑</span>'
                    : imp.job_id ? `<span class="chip green">${imp.signed ? '已签字仍可用' : '产物仍可用'}</span>`
                    : '<span class="chip gray">未生成</span>';
                  return `
                  <div class="ad-ref">
                    <div>
                      <div class="t-strong">${escapeHtml(s.project_name)}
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

      <div class="modal" id="ad-del-modal" hidden>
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
      <div class="drawer" id="ad-job-drawer" hidden tabindex="-1">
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

export function mountDetail(root, id) {
  const snapToken = root.querySelector('[data-ad-snap]')?.dataset.adSnap;
  if (snapToken && renderSnapshots.has(snapToken)) {
    const snap = renderSnapshots.get(snapToken);
    renderSnapshots.delete(snapToken);
    cache = snap;
    refs = snap.shots || [];
  }
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  const back = () => closeDetail('assets');
  root.querySelectorAll('[data-back]').forEach((el) => el.addEventListener('click', back));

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
  let savedAssetId = id;
  const draftKey = (assetId) => `${projectId}:${assetId}`;
  const fieldKey = (el) => el.dataset.attrKey || el.id;
  const basicFields = saveBtn ? [...root.querySelectorAll(BASIC_FIELDS)] : [];
  const readBasicFields = () => new Map(basicFields.map((el) => [fieldKey(el),
    el.type === 'checkbox' ? el.checked : el.value]));
  let savedFields = readBasicFields();
  if (basicDraft?.key === draftKey(id)) {
    for (const el of basicFields) {
      const key = fieldKey(el);
      if (!basicDraft.values.has(key)) continue;
      if (el.type === 'checkbox') el.checked = basicDraft.values.get(key);
      else el.value = basicDraft.values.get(key);
    }
    if (kindSel) {
      const attrsCard = root.querySelector('#ad-attrs-card');
      if (attrsCard) attrsCard.hidden = false;
    }
  }
  let dirty = false;
  const onBeforeUnload = (event) => {
    event.preventDefault();
    event.returnValue = '';
  };
  const setDirty = (value) => {
    if (dirty === value) return;
    dirty = value;
    saveBtn?.classList.toggle('is-dirty', value);
    syncTopSave();
    if (value) {
      saveBtn?.setAttribute('aria-description', '有未保存的变更');
      window.addEventListener('beforeunload', onBeforeUnload);
    } else {
      saveBtn?.removeAttribute('aria-description');
      window.removeEventListener('beforeunload', onBeforeUnload);
    }
  };
  const syncBasicDirty = (assetId = id) => {
    if (!saveBtn?.isConnected) return;
    const values = readBasicFields();
    for (const [key, value] of values) {
      if (value === savedFields.get(key)) values.delete(key);
    }
    basicDraft = values.size ? { key: draftKey(assetId), values } : null;
    setDirty(values.size > 0);
  };
  const discardBasicDraft = () => {
    basicDraft = null;
    setDirty(false);
  };
  const promptHistoryDetails = root.querySelector('#ad-prompt-history');
  const promptHistoryList = promptHistoryDetails?.querySelector('.ad-prompt-history-list');
  let renderedPromptHistory = [];
  const renderPromptHistoryList = (history) => {
    if (!promptHistoryList || isNew) return;
    renderedPromptHistory = history ?? readPromptHistory(id);
    // 越新的越靠近底部按钮，点开即可就近选择
    promptHistoryList.innerHTML = renderedPromptHistory.map((item, index) => {
      const time = new Date(item.savedAt).toLocaleString('zh-CN', { hour12: false });
      const snippet = item.prompt.length > 72 ? `${item.prompt.slice(0, 72)}…` : item.prompt;
      const srcTag = item.source ? ` · ${item.source}` : '';
      return `<button type="button" class="ad-prompt-history-item" data-restore-history="${index}">
        <span class="t-dim" style="font-size:11px">${escapeHtml(time)}${escapeHtml(srcTag)}${index === 0 ? ' · 最新' : ''}</span>
        <span>${escapeHtml(snippet || '（空提示词）')}</span>
      </button>`;
    }).reverse().join('');
  };
  promptHistoryList?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-restore-history]');
    if (!btn) return;
    const idx = Number(btn.dataset.restoreHistory);
    const item = renderedPromptHistory[idx];
    const promptEl = root.querySelector('#ad-prompt');
    if (!item || !promptEl) return;
    promptEl.value = item.prompt;
    if (item.attrs) fillAppearanceAttrs(item.attrs);
    const summaryEl = root.querySelector('#ad-summary');
    if (summaryEl && typeof item.summary === 'string') {
      summaryEl.value = item.summary;
    }
    onBasicFieldsChanged();
    if (promptHistoryDetails) promptHistoryDetails.open = false;
  });
  const closeHistoryOnOutside = (event) => {
    if (promptHistoryDetails.open && !promptHistoryDetails.contains(event.target)) {
      promptHistoryDetails.open = false;
    }
  };
  const closeHistoryOnEscape = (event) => {
    if (event.key === 'Escape' && promptHistoryDetails.open) promptHistoryDetails.open = false;
  };
  const unbindHistoryDismiss = () => {
    document.removeEventListener('pointerdown', closeHistoryOnOutside);
    document.removeEventListener('keydown', closeHistoryOnEscape);
  };
  const syncHistoryDismiss = () => {
    if (promptHistoryDetails.open) {
      document.addEventListener('pointerdown', closeHistoryOnOutside);
      document.addEventListener('keydown', closeHistoryOnEscape);
    } else {
      unbindHistoryDismiss();
    }
  };
  promptHistoryDetails?.addEventListener('toggle', syncHistoryDismiss);
  const recordFormSnapshot = (source = '', assetId = savedAssetId || id) => {
    if (!assetId || assetId === 'new') return;
    const promptVal = root.querySelector('#ad-prompt')?.value.trim() || '';
    const attrsVal = collectAppearanceAttrs();
    if (!promptVal && !Object.keys(attrsVal).length) return;
    const summaryVal = root.querySelector('#ad-summary')?.value.trim() || '';
    const history = savePromptSnapshot(assetId, promptVal, {
      attrs: attrsVal,
      summary: summaryVal,
      source,
    });
    renderPromptHistoryList(history);
  };
  renderPromptHistoryList();
  const finishAssetSave = (assetId, payload, submittedFields) => {
    savedAssetId = assetId;
    savedFields = submittedFields || readBasicFields();
    syncBasicDirty(assetId);
    const history = savePromptSnapshot(assetId, payload?.consistency_prompt || '', {
      attrs: payload?.appearance_attrs || collectAppearanceAttrs(),
      summary: payload?.summary ?? (root.querySelector('#ad-summary')?.value.trim() || ''),
      source: '已保存',
    });
    renderPromptHistoryList(history);
  };
  if (saveBtn) {
    const sub = getSub('assets');
    setEditSession({
      dirty: () => dirty,
      matches: (target) => target.project === projectId
        && (!target.view || (target.view === 'assets' && (target.asset === id || target.asset === savedAssetId))),
      confirmDiscard: () => confirmDanger({
        title: '基本信息尚未保存',
        body: '离开此页会丢失尚未保存的变更。',
        okText: '放弃变更并离开',
      }),
      discard: discardBasicDraft,
      cancel: () => {
        setSub('assets', sub);
        setParam('assets', id);
        const hash = `#assets/${sub ?? 0}/a${id}`;
        if (location.hash !== hash) history.replaceState(history.state, '', hash);
      },
    });
    syncBasicDirty();
  }

  let savingAsset = false;
  const setSavingAsset = (busy) => {
    savingAsset = busy;
    for (const button of [saveBtn, saveTvBtn]) {
      if (button) button.disabled = busy || (button === saveTvBtn && !cache.imageOptions?.length);
    }
  };
  function syncTopSave() {
    if (isNew && saveBtn) {
      saveBtn.hidden = !dirty && activeSection === 'basic' && imageCard?.hidden === false;
      if (!saveBtn.hasAttribute('aria-busy')) {
        saveBtn.textContent = imageCard ? '仅保存' : '保存并创建';
      }
    }
  }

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
  if (pendingGapTarget?.assetId === a.id) {
    const target = pendingGapTarget;
    pendingGapTarget = null;
    const destination = root.querySelector('[data-ad-gap-destination]')
      || root.querySelector(`[data-ad-gap-slot="${CSS.escape(target.purpose)}"]`);
    if (destination) {
      destination.classList.add('asset-gap-focus');
      destination.tabIndex = -1;
      requestAnimationFrame(() => {
        if (destination.isConnected) {
          destination.scrollIntoView({ block: 'center' });
          destination.focus({ preventScroll: true });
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

  const jobDrawer = root.querySelector('#ad-job-drawer');
  const jobDrawerBody = root.querySelector('#ad-job-drawer-body');
  const jobDrawerTitle = root.querySelector('#ad-job-drawer-title');
  const jobDrawerSub = root.querySelector('#ad-job-drawer-sub');
  const kv = (label, value) => `<div class="kv"><span>${label}</span><b>${value}</b></div>`;
  const duration = (ms) => {
    if (ms == null) return '—';
    if (ms < 1000) return `${ms} ms`;
    const s = ms / 1000;
    if (s < 60) return `${s.toFixed(1)} s`;
    return `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`;
  };
  let openAdJobId = null;
  const closeAdJobDrawer = () => {
    openAdJobId = null;
    if (jobDrawer) jobDrawer.hidden = true;
  };
  const renderAdJobArtifacts = (jobId, arts) => (arts || []).length ? arts.map((art, i) => {
    const name = art.path.split('/').pop() || art.path;
    const url = api.jobArtifactUrl(jobId, i);
    const ext = name.split('.').pop().toLowerCase();
    let preview = '';
    if (art.exists && /^(mp4|webm|mov|m4v)$/.test(ext)) {
      preview = `<video class="artifact-video" controls preload="metadata" src="${url}"></video>`;
    } else if (art.exists && /^(png|jpg|jpeg|webp|gif)$/.test(ext)) {
      preview = `<img class="artifact-image" src="${url}" alt="${escapeHtml(name)}" loading="lazy">`;
    } else if (art.exists && /^(mp3|wav|m4a|flac|ogg)$/.test(ext)) {
      preview = `<audio class="artifact-audio" controls preload="metadata" src="${url}"></audio>`;
    }
    return `<div class="artifact-item">
      <a class="artifact" href="${url}" target="_blank" rel="noopener">
        <span>${escapeHtml(name)}</span>
        <i>${art.exists ? `${(art.size / 1024).toFixed(1)} KB` : '文件已不在'}</i>
      </a>
      ${preview}
    </div>`;
  }).join('') : '<p class="hint">还没有产物。</p>';

  const openAdJobDrawer = async (jobId) => {
    if (!jobDrawer || !jobDrawerBody) return;
    openAdJobId = jobId;
    jobDrawer.hidden = false;
    jobDrawer.focus();
    if (jobDrawerTitle) jobDrawerTitle.textContent = `作业 #${jobId}`;
    if (jobDrawerSub) jobDrawerSub.innerHTML = '';
    jobDrawerBody.innerHTML = skeleton(3, 'text');
    try {
      const [job, artsRes, diag] = await Promise.all([
        api.job(jobId),
        api.jobArtifacts(jobId).catch(() => ({ items: [] })),
        api.jobDiagnosis(jobId).catch(() => null),
      ]);
      if (openAdJobId !== jobId || !jobDrawer.isConnected) return;
      const arts = artsRes?.items || [];
      if (jobDrawerSub) {
        jobDrawerSub.innerHTML = `
          <span class="chip ${jobTone(job.status)}">${escapeHtml(publicStatus(job.status))}</span>
          <span class="t-dim">${escapeHtml(job.capability || '')} · ${escapeHtml(job.provider_code || '')}/${escapeHtml(job.model_code || '')}</span>`;
      }
      const params = job.params || {};
      const errHtml = job.error_code ? `<div class="drawer-err">
        <b>${escapeHtml(job.error_label || job.error_code)}</b>
        <span class="t-dim">${escapeHtml(job.error_code)}</span>
        ${job.error_message ? `<p>${escapeHtml(job.error_message)}</p>` : ''}
      </div>` : '';
      const canRetryJob = (typeof job.retryable === 'boolean'
        ? job.retryable
        : ['failed', 'cancelled', 'needs_attention'].includes(job.status)) && store.can('job:submit');
      const actions = [];
      if (canRetryJob) {
        const retryTip = job.retry_hint ? ` title="${escapeHtml(job.retry_hint)}"` : '';
        actions.push(`<button type="button" class="btn sm primary" data-ad-retry-job${retryTip}>↻ 重试</button>`);
      }
      if (job.provider_code === 'comfyui') {
        actions.push(`<button type="button" class="btn sm" data-ad-open-comfy-graph>🧩 工作流节点图</button>`);
      }
      actions.push(`<a class="btn sm" href="#generate/0/a${job.id}">去生成中心查看完整队列</a>`);
      jobDrawerBody.innerHTML = `
        <div class="drawer-actions">${actions.join('')}</div>
        ${diag ? diagnosisHtml(diag) : ''}
        <div class="kv-grid">
          ${kv('状态', `<span class="chip ${jobTone(job.status)}">${escapeHtml(publicStatus(job.status))}</span>`)}
          ${kv('执行', `${job.execution_mode === 'cloud' ? '云端' : '本地'} · ${escapeHtml(job.provider_code || '')} / ${escapeHtml(job.model_code || '')}`)}
          ${params.checkpoint ? kv('权重', escapeHtml(String(params.checkpoint))) : ''}
          ${params.lora ? kv('风格', escapeHtml(String(params.lora))) : ''}
          ${kv('入队', escapeHtml(String(job.created_at || '—').slice(0, 16).replace('T', ' ')))}
          ${kv('开始', escapeHtml(job.started_at ? String(job.started_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('结束', escapeHtml(job.finished_at ? String(job.finished_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('耗时', job.elapsed_ms == null ? '—' : duration(job.elapsed_ms))}
          ${kv('成本', job.execution_mode === 'cloud'
            ? (job.cost_micros == null ? '待补价' : formatMoney(job.cost_micros, job.currency))
            : '本地作业不计费（记 0 元）')}
        </div>
        ${errHtml}
        <h3 class="drawer-h">产物（${arts.length}）</h3>
        ${renderAdJobArtifacts(job.id, arts)}
        ${job.prompt_snapshot ? `<h3 class="drawer-h">提示词快照</h3><pre class="code-block">${escapeHtml(job.prompt_snapshot)}</pre>` : ''}`;
      jobDrawerBody.querySelector('[data-ad-retry-job]')?.addEventListener('click', async (ev) => {
        const retryBtn = ev.currentTarget;
        let preview;
        const ready = await run('读取重试预览', async () => { preview = await api.retryPreview(job.id); }, { btn: retryBtn });
        if (!ready || !jobDrawer.isConnected) return;
        closeAdJobDrawer();
        const ok = await confirmDanger({
          title: preview?.may_charge_again
            ? '重试会再走一次云端调用'
            : (preview?.submission_uncertain ? `已核对 ComfyUI 队列，确认重新提交作业 #${job.id}？` : `重试作业 #${job.id}？`),
          body: `
            ${preview?.warning ? `<p>${escapeHtml(preview.warning)}</p>` : ''}
            <p class="t-dim">${escapeHtml(preview?.provider_code || job.provider_code || '')} / ${escapeHtml(preview?.model_code || job.model_code || '')}${preview?.prompt_preview ? ` · ${escapeHtml(preview.prompt_preview)}` : ''}</p>
            <p>重试会<b>新建一条作业</b>并继承原参数快照，原行的日志、耗时与错误记录保持不变。</p>`,
          okText: preview?.may_charge_again
            ? '仍要重试（可能再计费）'
            : (preview?.submission_uncertain ? '已核对，确认重新提交' : '确认重试'),
          danger: !!(preview?.may_charge_again || preview?.submission_uncertain),
        });
        if (!ok || !jobDrawer.isConnected) return;
        const created = await run('重试', () => api.retryJob(job.id, { confirmUncertain: !!preview?.submission_uncertain }), { btn: retryBtn });
        if (!created) return;
        closeAdJobDrawer();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `已提交重试作业${created.id ? ` #${created.id}` : ''}`, kind: 'ok' },
        }));
        if (root.isConnected) refresh();
      });
      jobDrawerBody.querySelector('[data-ad-open-comfy-graph]')?.addEventListener('click', () => {
        void openComfyGraphModal(job, {
          onRerunCreated: async (created) => {
            if (created?.id) void openAdJobDrawer(created.id);
          },
        });
      });
    } catch (err) {
      if (openAdJobId === jobId && jobDrawer.isConnected) {
        jobDrawerBody.innerHTML = errorBox('作业详情', err, false);
      }
    }
  };
  const gensFoldEl = root.querySelector('[data-ad-gens-fold]');
  const gensCountEl = root.querySelector('[data-ad-gens-count]');
  gensFoldEl?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ad-job-open]');
    if (btn) void openAdJobDrawer(Number(btn.dataset.adJobOpen));
  });
  root.querySelector('#ad-job-drawer-close')?.addEventListener('click', closeAdJobDrawer);
  jobDrawer?.addEventListener('click', (e) => { if (e.target === jobDrawer) closeAdJobDrawer(); });
  jobDrawer?.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAdJobDrawer(); });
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
      const url = safeOpenUrl(img.dataset.preview);
      if (url) window.open(url, '_blank', 'noopener,noreferrer');
    });
  });

  // 跳创作中心并定位到那一集：只留一个"下一次进去看哪一集"的提示，
  // 不越界去改创作中心的状态
  // 档案编辑及形态改名、排序等维护操作跳到资产创作。
  root.querySelectorAll('[data-goto-studio]').forEach((btn) => {
    btn.addEventListener('click', () => {
      // 交棒而不是只切工作区：上一轮这里只把工作区切过去，创作页仍停在人
      // 上一次留下的草稿上，看起来像"点了没反应"。
      setStudioTarget(cache.asset.id);
      setSub('assets', 1);
      closeDetail('assets');   // 它自己就会重渲染，不再另发一次跳转事件
    });
  });

  root.querySelectorAll('[data-goto-shot]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setParam('writing', Number(btn.dataset.gotoShot));
      window.dispatchEvent(new CustomEvent('app:go', { detail: 'writing' }));
    });
  });

  const collectAppearanceAttrs = () => {
    const out = {};
    root.querySelectorAll('[data-attr-key]').forEach((el) => {
      const val = el.value.trim();
      if (val) out[el.dataset.attrKey] = val;
    });
    return out;
  };
  const fillAppearanceAttrs = (attrs) => {
    const safe = attrs && typeof attrs === 'object' ? attrs : {};
    root.querySelectorAll('[data-attr-key]').forEach((el) => {
      el.value = safe[el.dataset.attrKey] || '';
    });
  };
  const composePromptFromAttrs = () => {
    const curKind = root.querySelector('#ad-kind')?.value || a.kind || 'character';
    const fields = ATTR_FIELDS_BY_KIND[curKind] || APPEARANCE_ATTR_FIELDS;
    const suffix = CONSISTENCY_SUFFIX_BY_KIND[curKind] || CONSISTENCY_SUFFIX_BY_KIND.character;
    const attrs = collectAppearanceAttrs();
    const parts = fields.map(({ key }) => attrs[key]).filter(Boolean);
    if (!parts.length) return '';
    return `${parts.join('；')}；${suffix}`.slice(0, 1000);
  };

  const buildAssetPayload = ({ validate = true } = {}) => {
    const nameEl = root.querySelector('#ad-name');
    const name = nameEl.value.trim();
    if (!name && validate) { nameEl.focus(); return null; }
    const globalEl = root.querySelector('#ad-global');
    const kind = root.querySelector('#ad-kind').value;
    return {
      kind,
      name,
      summary: root.querySelector('#ad-summary').value.trim(),
      consistency_prompt: root.querySelector('#ad-prompt').value.trim(),
      consistency_prompt_en: root.querySelector('#ad-prompt-en')?.value.trim() || '',
      consistency_prompt_en_source: JSON.parse(root.querySelector('#ad-prompt-en-source')?.value || 'null'),
      tags: split(root.querySelector('#ad-tags').value),
      aliases: split(root.querySelector('#ad-aliases').value),
      appearance_attrs: collectAppearanceAttrs(),
      scope: globalEl?.checked ? 'global' : 'project',
    };
  };

  const promptEnField = root.querySelector('#ad-prompt-en');
  const promptEnSource = root.querySelector('#ad-prompt-en-source');
  const promptEnStatus = root.querySelector('#ad-prompt-en-status');
  const keepPromptEn = root.querySelector('#ad-keep-prompt-en');
  const setPromptEn = (english, source) => {
    if (!promptEnField || !promptEnSource) return;
    promptEnField.value = english;
    promptEnSource.value = JSON.stringify(source);
  };
  const paintPromptEnStatus = () => {
    if (!promptEnStatus) return;
    const state = englishPromptState(buildAssetPayload({ validate: false }));
    promptEnStatus.textContent = {
      empty: '本地生图时可自动翻译当前中文。',
      manual: '当前英文稿由用户独立维护。',
      current: '当前英文稿与中文来源一致。',
      stale: '英文稿来源待核对。本地生图会使用当前中文或它的新译稿。',
    }[state];
    if (keepPromptEn) keepPromptEn.hidden = state !== 'stale';
  };
  promptEnField?.addEventListener('input', () => {
    if (promptEnSource) promptEnSource.value = JSON.stringify(promptEnField.value.trim() ? '' : null);
  });
  keepPromptEn?.addEventListener('click', () => {
    setPromptEn(promptEnField.value, '');
    onBasicFieldsChanged();
  });
  paintPromptEnStatus();

  const createNewAsset = async (payload, btn) => {
    let created = null;
    const ok = await run('创建资产', async () => {
      created = await api.createAsset(store.currentId, payload);
      const known = new Set(created.ref_images || []);
      for (const item of pendingImages) {
        const updated = await api.uploadAssetImage(created.id, item.file);
        const added = (updated?.ref_images || []).find((p) => !known.has(p));
        if (added) {
          known.add(added);
          if (item.slotKey) {
            await api.setAssetImagePurpose(created.id, {
              path: added, variant_id: null, purpose: item.slotKey,
            });
          }
        }
      }
    }, { btn });
    if (!ok || !created) return null;
    pendingImages.forEach((p) => { if (p.url) URL.revokeObjectURL(p.url); });
    pendingImages = [];
    return created;
  };

  const saveAsset = async (event) => {
    if (savingAsset) return;
    const payload = buildAssetPayload();
    if (!payload) return;
    const submittedFields = readBasicFields();
    const btn = event.currentTarget;
    savingAsset = true;
    try {
      if (isNew) {
        const created = await createNewAsset(payload, btn);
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
      savingAsset = false;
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
    if (visible) void syncComfyCheckpoint();
  };
  const openNewSameKindDraw = () => {
    setNewAssetKind(currentKind());
    openDetail('assets', 'new');
  };
  root.querySelector('#ad-new-draw')?.addEventListener('click', openNewSameKindDraw);
  root.querySelectorAll('[data-new-draw]').forEach((btn) => {
    btn.addEventListener('click', () => {
      setNewAssetKind('character');
      openDetail('assets', 'new');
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
  const attrsAutoSync = root.querySelector('#ad-attrs-auto-sync');
  const attrsStatus = root.querySelector('#ad-attrs-status');
  const syncPromptFromAttrs = () => {
    const composed = composePromptFromAttrs();
    if (!composed) return;
    const promptEl = root.querySelector('#ad-prompt');
    if (promptEl) promptEl.value = composed;
    onBasicFieldsChanged();
  };
  attrsCard?.addEventListener('input', (e) => {
    if (!e.target.matches('[data-attr-key]')) return;
    if (attrsAutoSync?.checked) syncPromptFromAttrs();
  });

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
          canAi: Boolean(store.can('job:submit') && store.currentId),
        });
      }
    }
    const attrsHeading = root.querySelector('#ad-attrs-heading');
    if (attrsHeading) attrsHeading.textContent = `${k === 'character' ? '外貌' : '视觉'}属性与一致性提示词`;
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
    if (randThemeInput) randThemeInput.placeholder = concept.theme;
    if (randBtn && !randAbort) randBtn.textContent = `随机生成${concept.term}`;
    const randModelLabel = root.querySelector('#ad-rand-model-label');
    if (randModelLabel) randModelLabel.textContent = `${concept.term}模型`;
    const tvModeEl = root.querySelector('#ad-tv-mode');
    if (tvModeEl) {
      const opts = k === 'scene'
        ? [['quad', '场景四视角设定集（全景定调、机位结构、光影时段、材质细节）'], ['single', '仅全景定调（1 张）']]
        : (k === 'prop'
          ? PROP_GENERATION_MODES
          : [['quad', '四格设定集（封面、三视图、特写、背面）'], ['single', '仅三视图（1 张）']]);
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
    renderTvPreview();
    onBasicFieldsChanged();
  });

  const randBtn = root.querySelector('#ad-rand-btn');
  const randCancelBtn = root.querySelector('#ad-rand-cancel');
  const randThemeInput = root.querySelector('#ad-rand-theme');
  const randStatus = root.querySelector('#ad-rand-status');
  let randAbort = null;
  let randCanceled = false;
  randCancelBtn?.addEventListener('click', () => {
    if (!randAbort) return;
    randCanceled = true;
    randAbort.abort();
  });
  randThemeInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing && randBtn && !randBtn.disabled) {
      e.preventDefault();
      randBtn.click();
    }
  });
  randBtn?.addEventListener('click', async () => {
    const modelSel = root.querySelector('#ad-rand-model') || root.querySelector('#ad-ai-model');
    const picked = modelSel?.value ? modelSel.value.split('|') : null;
    const mode = picked && picked.length === 3 ? picked[0] : 'auto';
    const providerCode = picked && picked.length === 3 ? picked[1] : null;
    const modelCode = picked && picked.length === 3 ? picked[2] : null;
    const randKind = currentKind();
    const randKindLabel = ASSET_KIND_LABELS[randKind] || '角色';
    const randConcept = CONCEPT_BY_KIND[randKind] || CONCEPT_BY_KIND.character;
    const randSettingWord = randKind === 'character' ? '角色人设' : (randKind === 'scene' ? '场景设定' : '道具设定');
    if (mode === 'cloud') {
      const go = await confirmDanger({
        title: `使用云端文本模型生成随机${randKindLabel}`,
        danger: false,
        okText: '确认生成',
        body: `<p>当前将使用云端文本模型 <b>${escapeHtml(providerCode)} / ${escapeHtml(modelCode)}</b> 随机生成${randSettingWord}，可能产生少量云端调用费用。</p>`,
      });
      if (!go || !randBtn.isConnected) return;
    }
    const modelLabel = providerCode && modelCode ? `${providerCode} / ${modelCode}` : '默认文本模型';
    const startedAt = Date.now();
    const ctl = new AbortController();
    randAbort = ctl;
    randCanceled = false;
    let timedOut = false;
    const timeoutId = setTimeout(() => {
      timedOut = true;
      ctl.abort();
    }, 120_000);
    const updateWaiting = () => {
      if (!randStatus || !randBtn.isConnected) return;
      const sec = Math.max(1, Math.floor((Date.now() - startedAt) / 1000));
      const hint = mode === 'local' || mode === 'auto' ? '，本地模型首次加载可能较慢' : '';
      randStatus.textContent = `正在通过 ${modelLabel} 构思${randKindLabel}设定…（已等待 ${sec}s${hint}）`;
    };
    let tickId = 0;
    const scheduleTick = () => {
      tickId = setTimeout(() => {
        if (!randBtn.isConnected) {
          ctl.abort();
          return;
        }
        if (!document.hidden) updateWaiting();
        scheduleTick();
      }, 1000);
    };
    scheduleTick();
    randBtn.disabled = true;
    if (randCancelBtn) randCancelBtn.hidden = false;
    if (randStatus) randStatus.textContent = `正在通过 ${modelLabel} 构思${randKindLabel}设定…`;
    try {
      const theme = randThemeInput?.value.trim() || '';
      const out = await api.assetRandomCharacter(store.currentId, {
        kind: randKind, theme, execution_mode: mode, provider_code: providerCode, model_code: modelCode,
      }, { signal: ctl.signal });
      if (!randBtn.isConnected) return;
      recordFormSnapshot('生成前');
      root.querySelector('#ad-name').value = out.name || '';
      root.querySelector('#ad-summary').value = out.summary || '';
      root.querySelector('#ad-tags').value = (out.tags || []).join(', ');
      root.querySelector('#ad-aliases').value = (out.aliases || []).join(', ');
      fillAppearanceAttrs(out.appearance_attrs || {});
      root.querySelector('#ad-prompt').value = out.consistency_prompt || '';
      setPromptEn((out.image_prompt_en || '').trim(), (out.consistency_prompt || '').trim());
      if (attrsStatus) attrsStatus.textContent = '';
      onBasicFieldsChanged();
      recordFormSnapshot('AI随机');
      randBtn.textContent = `换一个${randConcept.term}`;
      const elapsed = ((Date.now() - startedAt) / 1000).toFixed(1);
      const startedHint = out.ollama_auto_started ? '已自动拉起本地 Ollama 并' : '已';
      if (randStatus) {
        randStatus.textContent = `${startedHint}通过 ${out.provider} / ${out.model} 生成「${out.name}」（耗时 ${elapsed}s）。可在下方继续编辑设定。`;
      }
    } catch (err) {
      if (!randStatus || !randBtn.isConnected) return;
      if (randCanceled) {
        randStatus.textContent = '已取消本次随机生成';
      } else if (timedOut) {
        randStatus.textContent = '随机生成超时（120 秒未返回），请确认文本模型运行正常，或切换更快的模型后重试';
      } else {
        randStatus.textContent = `随机生成失败：${err.message || err}`;
      }
    } finally {
      clearTimeout(timeoutId);
      clearTimeout(tickId);
      if (randAbort === ctl) randAbort = null;
      if (randBtn.isConnected) randBtn.disabled = false;
      if (randCancelBtn?.isConnected) randCancelBtn.hidden = true;
    }
  });

  attrsCard?.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-reroll-attr]');
    if (!btn) return;
    const field = btn.dataset.rerollAttr;
    const curKind = ['character', 'scene', 'prop'].includes(kindSel?.value) ? kindSel.value : a.kind;
    const fields = ATTR_FIELDS_BY_KIND[curKind] || ATTR_FIELDS_BY_KIND.character;
    const spec = fields.find((f) => f.key === field);
    const label = spec ? spec.label : field;
    const modelSel = root.querySelector('#ad-rand-model') || root.querySelector('#ad-ai-model');
    const picked = modelSel?.value ? modelSel.value.split('|') : null;
    const mode = picked && picked.length === 3 ? picked[0] : 'auto';
    const providerCode = picked && picked.length === 3 ? picked[1] : null;
    const modelCode = picked && picked.length === 3 ? picked[2] : null;
    if (mode === 'cloud') {
      const go = await confirmDanger({
        title: `使用云端文本模型重骰「${label}」`,
        danger: false,
        okText: '确认重骰',
        body: `<p>当前将使用云端文本模型 <b>${escapeHtml(providerCode)} / ${escapeHtml(modelCode)}</b> 单独重设「${escapeHtml(label)}」，可能产生少量云端调用费用。</p>`,
      });
      if (!go || !btn.isConnected) return;
    }
    const prevText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '重骰中…';
    if (attrsStatus) attrsStatus.textContent = `正在单独重骰「${label}」…`;
    try {
      const out = await api.assetRerollAttribute(store.currentId, {
        kind: curKind,
        field,
        current_attrs: collectAppearanceAttrs(),
        name: root.querySelector('#ad-name')?.value.trim() || '',
        summary: root.querySelector('#ad-summary')?.value.trim() || '',
        theme: randThemeInput?.value.trim() || '',
        execution_mode: mode,
        provider_code: providerCode,
        model_code: modelCode,
      });
      if (!btn.isConnected) return;
      recordFormSnapshot('重骰前');
      const input = root.querySelector(`#ad-attr-${field}`);
      if (input) input.value = out.value || '';
      if (attrsAutoSync?.checked) syncPromptFromAttrs();
      else onBasicFieldsChanged();
      recordFormSnapshot(`重骰·${label}`);
      if (attrsStatus) {
        attrsStatus.textContent = `已通过 ${out.provider} / ${out.model} 更新「${label}」。`;
      }
    } catch (err) {
      if (attrsStatus && btn.isConnected) {
        attrsStatus.textContent = `重骰「${label}」失败：${err.message || err}`;
      }
    } finally {
      if (btn.isConnected) {
        btn.disabled = false;
        btn.textContent = prevText;
      }
    }
  });

  const copyToClipboard = async (text) => {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  };

  const buildExprCopyPrompt = (items, variant = null) => {
    const name = root.querySelector('#ad-name')?.value.trim() || a.name || '未命名角色';
    const summary = root.querySelector('#ad-summary')?.value.trim() || a.summary || '';
    const prompt = (variant?.prompt || '').trim() || root.querySelector('#ad-prompt')?.value.trim() || a.consistency_prompt || '';
    const core = prompt || summary || name;
    const roleLabel = variant ? `${name}（${variant.name}）` : name;
    const list = items && items.length ? items : EXPRESSION_PRESETS;
    return [
      `请参考我附上的角色「${variant ? `${variant.name} 定妆` : '面部特写 / 封面定妆'}」图片及以下设定，为我**分别生成 ${list.length} 张独立的高清角色表情差分特写图**（不要拼成九宫格，也不要在画面上添加任何文字、标签或水印）：`,
      '',
      `【角色名称】${roleLabel}`,
      summary ? `【角色简介】${summary}` : '',
      `【核心外形一致性设定】${core}`,
      '',
      `【统一画面规格】全部为正方 1:1 宽高比（高分辨率 ≥1024×1024 像素），胸部以上正面/微侧特写，干净纯白背景，严格保持参考图中的画风、脸型五官、瞳色、发型发色、耳饰发卡与领口服装 100% 不变，仅变化面部神态与微手势：`,
      ...list.map((item, idx) => `${idx + 1}. 第 ${idx + 1} 张【${item.label}】：${item.zh}。`),
    ].filter((line) => line !== '').join('\n');
  };

  const copyGptBtn = root.querySelector('#ad-copy-gpt');
  const tvModeSel = root.querySelector('#ad-tv-mode');
  const handleCopyQuadPrompt = async (event) => {
    const curKind = currentKind();
    const kLabel = ASSET_KIND_LABELS[curKind] || '角色';
    const name = root.querySelector('#ad-name')?.value.trim() || a.name || `未命名${kLabel}`;
    const summary = root.querySelector('#ad-summary')?.value.trim() || a.summary || '';
    const prompt = root.querySelector('#ad-prompt')?.value.trim() || a.consistency_prompt || '';
    const core = prompt || summary;
    const propMode = tvModeSel?.value;
    const imageCount = curKind === 'prop' ? (propMode === 'single' ? 1 : propMode === 'with-state' ? 4 : 3) : 4;
    if (!core) {
      if (event.currentTarget === copyGptBtn && tvStatus) tvStatus.textContent = '请先填写简介或一致性提示词。';
      else {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '请先在「基本信息」填写一致性提示词后再复制', kind: 'warn' },
        }));
      }
      root.querySelector('#ad-prompt')?.focus();
      return;
    }
    const gptPrompt = (curKind === 'scene'
      ? [
        '请根据以下场景设定，为我**分别生成 4 张独立的高清场景设定空镜图**（适用于 ChatGPT GPT Image / Google Nano Banana，不要拼在一张图里，画面中**严禁出现任何人物**，也不要添加任何文字、标签、水印或标尺）：',
        '',
        `【场景名称】${name}`,
        summary ? `【场景简介】${summary}` : '',
        `【核心空间与视觉一致性设定】${core}`,
        '',
        '请严格按以下 4 个画面规格与比例逐张生成并输出独立图片，并确保 4 张图中的画风质感、建筑形制、空间结构、相对位置、核心地标与材质色调 100% 一致（强烈建议先输出第 1 张「全景定调」作为空间母版参考）：',
        '1. 第 1 张【全景定调（空间母版基准）】（宽屏横版 16:9 宽高比，高分辨率 ≥1280×720 像素）：远景建立镜头，完整交代整个场景的空间层次、建筑风格、地形地貌、核心地标与整体光照氛围，纯空镜无人物，无文字。',
        '2. 第 2 张【机位结构（空间动线视角）】（宽屏横版 16:9 宽高比，高分辨率 ≥1280×720 像素）：中远景转换机位，清晰展示场景内部通道、出入口、前后景建筑的相对位置与尺度关系，空间结构与第 1 张严格对齐，无人物，无文字。',
        '3. 第 3 张【光影时段（氛围光照参考）】（宽屏横版 16:9 宽高比，高分辨率 ≥1280×720 像素）：保持同一建筑结构与地标位置不变，重点刻画主光源方向、天气水汽、冷暖光影对比与空气透视氛围，无人物，无文字。',
        '4. 第 4 张【材质细节（地标与陈设近景）】（宽屏横版 16:9 宽高比，高分辨率 ≥1280×720 像素）：中近景聚焦核心地标、建筑构件纹理、地面材质与常驻陈设细节，材质工艺与前 3 张完全统一，无人物，无文字。',
      ]
      : (curKind === 'prop'
        ? [
          `请根据以下道具设定生成 ${imageCount} 张独立的高清道具概念设定图。每张单独输出，采用纯色背景和静物构图，省略文字、标签、水印、人物和手部。`,
          '',
          `【道具名称】${name}`,
          summary ? `【道具简介】${summary}` : '',
          `【核心造型与材质一致性设定】${core}`,
          '',
          '以正面全貌为母版，统一各图的造型、尺寸比例、配色、工艺、纹饰与画风。',
          '1. 第 1 张【正面全貌（造型母版基准）】（正方 1:1 宽高比，高分辨率 ≥1024×1024 像素）：道具居中四分之三视角展示完整轮廓、比例与主材质，干净纯白背景，无人物与手部，无文字。',
          ...(imageCount > 1 ? [
            '2. 第 2 张【比例对照】（4:3，≥1024×768 像素）。展示同一道具的正面、侧面和背面，呈现各部件的相对尺寸。',
            '3. 第 3 张【材质细节】（1:1，≥1024×1024 像素）。用微距特写呈现道具现有的材质肌理、纹样和工艺。',
          ] : []),
          imageCount === 4 ? '4. 第 4 张【使用状态】（1:1，≥1024×1024 像素）。只表现设定明确存在的可见变化，沿用其他部件、材质和纹饰。设定缺少可见状态变化时沿用原有外观。禁止补造部件或内部结构。' : '',
        ]
        : [
          `请根据以下角色设定，为我**分别生成 4 张独立的高清角色设定图**（适用于 ChatGPT GPT Image / Google Nano Banana，不要拼在一张图里，也不要在画面上添加任何文字、标签、水印或标尺）：`,
          '',
          `【角色名称】${name}`,
          summary ? `【角色简介】${summary}` : '',
          `【核心外形一致性设定】${core}`,
          '',
          `请严格按以下 4 个画面规格与比例逐张生成并输出独立图片，并确保 4 张图中的画风质感、脸型五官、瞳色、发型发色、服装配色材质、鞋履与配饰 100% 一致（强烈建议先输出第 1 张全身正面定妆照作为母版参考）：`,
          `1. 第 1 张【正面定妆照（全身母版基准）】（竖版 3:4 宽高比，高分辨率 ≥1024×1365 像素）：同一角色正面全身站姿定妆照，从头顶发冠到双脚鞋履完整入镜、面向镜头，干净纯白背景，无文字。`,
          `2. 第 2 张【面部特写（头像封面）】（正方 1:1 宽高比，高分辨率 ≥1024×1024 像素）：胸部以上面部特写，清晰展现五官、眼神光、发饰与表情细节，干净纯白背景，无文字。`,
          `3. 第 3 张【三视图（正/侧/背）】（宽屏横版 16:9 宽高比，高分辨率 ≥1536×864 像素）：同一角色的正面、90度纯侧面、背面全身三视图，水平等高并排对齐，干净纯白背景，无文字。`,
          `4. 第 4 张【背面高清图】（竖版 3:4 宽高比，高分辨率 ≥1024×1365 像素）：同一角色的背面全身图，清晰展现背部发型层次、服装剪裁、鞋履与随身配饰，干净纯白背景，无文字。`,
        ])).filter((line) => line !== '').join('\n');
    try {
      await copyToClipboard(gptPrompt);
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `已复制 ${imageCount} 图设定提示词（适配 ChatGPT / Nano Banana）`, kind: 'ok' },
      }));
    } catch (err) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `复制失败：${err.message || err}`, kind: 'err' },
      }));
    }
  };
  copyGptBtn?.addEventListener('click', handleCopyQuadPrompt);
  const tvModelSel = root.querySelector('#ad-tv-model');
  const randModelSel = root.querySelector('#ad-rand-model');
  const aiModelSel = root.querySelector('#ad-ai-model');
  attachEngineFilter(randModelSel, cache.textOptions || [], {
    storageKey: 'asset_detail_text',
    healthLabel: HEALTH_LABEL,
    engineAriaLabel: '随机设定文本引擎',
  });
  attachEngineFilter(tvModelSel, cache.imageOptions || [], {
    storageKey: 'asset_detail_image',
    healthLabel: HEALTH_LABEL,
    engineAriaLabel: '生图引擎',
  });
  attachEngineFilter(aiModelSel, cache.textOptions || [], {
    storageKey: 'asset_detail_text',
    healthLabel: HEALTH_LABEL,
    engineAriaLabel: '扩写文本引擎',
    wrapClass: 'emp-pair-grow',
  });
  const randEngineSel = root.querySelector('[aria-label="随机设定文本引擎"]');
  const aiEngineSel = root.querySelector('[aria-label="扩写文本引擎"]');
  let syncingTextModel = false;
  const syncTextModelChoice = (fromSel, toSel, fromEng, toEng) => {
    if (!fromSel || !toSel || syncingTextModel) return;
    syncingTextModel = true;
    try {
      if (fromEng && toEng && fromEng.value && toEng.value !== fromEng.value
          && [...toEng.options].some((o) => o.value === fromEng.value)) {
        toEng.value = fromEng.value;
        toEng.dispatchEvent(new Event('change', { bubbles: false }));
      }
      const targetVal = fromSel.value;
      if (targetVal && [...toSel.options].some((o) => o.value === targetVal) && toSel.value !== targetVal) {
        toSel.value = targetVal;
        toSel.dispatchEvent(new Event('change', { bubbles: false }));
      }
    } finally {
      syncingTextModel = false;
    }
  };
  randModelSel?.addEventListener('change', () => syncTextModelChoice(randModelSel, aiModelSel, randEngineSel, aiEngineSel));
  aiModelSel?.addEventListener('change', () => syncTextModelChoice(aiModelSel, randModelSel, aiEngineSel, randEngineSel));
  const tvTplWrap = root.querySelector('#ad-tv-tpl-wrap');
  const tvTplSel = root.querySelector('#ad-tv-template');
  const tvInstWrap = root.querySelector('#ad-tv-inst-wrap');
  const tvInstSel = root.querySelector('#ad-tv-instance');
  const leadGroup = root.querySelector('#ad-tv-lead-group');
  const leadSel = root.querySelector('#ad-tv-lead-model');
  const leadCkptWrap = root.querySelector('#ad-tv-lead-ckpt-wrap');
  const leadCkptSel = root.querySelector('#ad-tv-lead-ckpt');
  const leadLoraWrap = root.querySelector('#ad-tv-lead-lora-wrap');
  const leadLoraSel = root.querySelector('#ad-tv-lead-lora');
  attachEngineFilter(leadSel, cache.imageOptions || [], {
    healthLabel: HEALTH_LABEL,
    engineAriaLabel: '首图接力引擎',
    emptyOptionLabel: '同「生图引擎与模型」（不接力）',
    emptyModelLabel: '同主引擎',
  });
  const tvCkptWrap = root.querySelector('#ad-tv-ckpt-wrap');
  const tvCkptSel = root.querySelector('#ad-tv-checkpoint');
  const tvLoraWrap = root.querySelector('#ad-tv-lora-wrap');
  const tvLoraSel = root.querySelector('#ad-tv-lora');
  const feedback = root.querySelector('#ad-tv-checkpoint-feedback');
  const checkpointStatus = root.querySelector('#ad-tv-checkpoint-status');
  const checkpointRetry = root.querySelector('#ad-tv-checkpoint-retry');
  const checkpointError = root.querySelector('#ad-tv-checkpoint-error');
  const checkpointErrorText = root.querySelector('#ad-tv-checkpoint-error-text');
  const textModelSel = root.querySelector('#ad-rand-model');
  const personaSummary = root.querySelector('#ad-rand-model-summary');
  const imageSummary = root.querySelector('#ad-tv-model-summary');
  const isComfySelected = () => tvModelSel?.value === 'local|comfyui|comfyui-workflow';
  const modelSummary = (select) => {
    const [track, , model] = (select?.value || '').split('|');
    return model ? `${track === 'local' ? '本地' : '云端'} · ${model}` : '暂无可用模型';
  };
  const syncPersonaSummary = () => {
    if (personaSummary) personaSummary.textContent = modelSummary(textModelSel);
  };
  textModelSel?.addEventListener('change', syncPersonaSummary);
  syncPersonaSummary();

  let checkpointData = null;
  let leadCheckpointData = null;
  let leadInstanceId = null;
  const resolveAssetSourceCheckpoint = () => {
    const gens = Array.isArray(cache?.gens) ? cache.gens : [];
    const hit = gens.find((j) => j?.status === 'succeeded' && j?.checkpoint);
    return String(hit?.checkpoint || '').trim();
  };
  const getComfyRecommendContext = () => ({
    artStyle: store.current?.art_style || '2d',
    sourceCheckpoint: resolveAssetSourceCheckpoint(),
  });
  const resolveSmartComfyCheckpoint = (rawCkpt, data = checkpointData) => {
    const val = String(rawCkpt || '').trim();
    if (val && val !== '__unused__') return val;
    return pickRecommendedComfyCheckpoint(data, getComfyRecommendContext()) || '';
  };
  const syncLoraForCheckpoint = (loraSel, rawCheckpoint, ckptData = checkpointData, { forceAuto = false } = {}) => {
    if (!loraSel) return;
    const effCkpt = resolveSmartComfyCheckpoint(rawCheckpoint, ckptData);
    const curLora = loraSel.value === '__unused__' ? '' : String(loraSel.value || '').trim();
    const compatible = isLoraCompatibleWithCheckpoint(curLora, effCkpt);
    if (!forceAuto && curLora && curLora !== 'auto' && loraSel.dataset.touched === '1' && compatible) {
      return;
    }
    const rec = resolveComfyAutoLora('auto', {
      kind: a.kind || 'character',
      artStyle: store.current?.art_style || '2d',
      checkpoint: effCkpt,
      installedLoras: allComfyLoras(ckptData),
      lorasProbed: Boolean(ckptData?.ok && ckptData?.loras_probed),
    });
    const targetVal = rec && [...loraSel.options].some((o) => o.value === rec) ? rec : '';
    if ([...loraSel.options].some((o) => o.value === targetVal)) {
      loraSel.value = targetVal;
    }
    loraSel.dataset.touched = '0';
  };
  const mountDialogComfyController = (dialog, prefix, modelSel, { syncTv = false } = {}) => {
    const comfyWrap = dialog.querySelector(`[data-${prefix}-comfy-wrap]`);
    const instWrap = dialog.querySelector(`[data-${prefix}-inst-wrap]`);
    const ckptWrap = dialog.querySelector(`[data-${prefix}-ckpt-wrap]`);
    const loraWrap = dialog.querySelector(`[data-${prefix}-lora-wrap]`);
    const instSel = dialog.querySelector(`[data-${prefix}-inst]`);
    const ckptSel = dialog.querySelector(`[data-${prefix}-ckpt]`);
    const loraSel = dialog.querySelector(`[data-${prefix}-lora]`);
    instSel?.querySelector('option[data-unused-opt]')?.remove();
    ckptSel?.querySelector('option[data-unused-opt]')?.remove();
    const initInstVal = tvInstSel?.value === '__unused__' ? (tvInstSel?.dataset.lastComfyValue || '') : (tvInstSel?.value || '');
    const initCkptVal = tvCkptSel?.value === '__unused__' ? (tvCkptSel?.dataset.lastComfyValue || '') : (tvCkptSel?.value || '');
    if (instSel && initInstVal) instSel.value = initInstVal;
    if (ckptSel && initCkptVal) ckptSel.value = initCkptVal;
    let comfyLoaded = false;
    let instCount = Math.max(0, (instSel?.options?.length || 0) - (instSel?.options?.[0]?.value === '' ? 1 : 0));
    const applyDisabled = (isComfy) => {
      if (comfyWrap) comfyWrap.hidden = false;
      setComfySelectUnused(instSel, isComfy, '无需填写');
      setComfySelectUnused(ckptSel, isComfy, '无需填写');
      setComfySelectUnused(loraSel, isComfy, '无需填写');
      const instDisabled = !isComfy || instCount <= 1;
      instWrap?.classList.toggle('is-disabled', instDisabled);
      if (instSel) instSel.disabled = instDisabled;
      const ckptMissing = comfyLoaded && checkpointData && !checkpointData.ok && !allComfyModels(checkpointData).length;
      ckptWrap?.classList.toggle('is-disabled', !isComfy || ckptMissing);
      if (ckptSel) ckptSel.disabled = !isComfy || ckptMissing;
      loraWrap?.classList.toggle('is-disabled', !isComfy);
      if (loraSel) loraSel.disabled = !isComfy;
    };
    let ckptReq = 0;
    const refreshCheckpoints = async (instId = null) => {
      if (!ckptSel || !dialog.isConnected) return;
      const req = ++ckptReq;
      const data = await loadComfyCheckpoints({ force: false, instanceId: instId || undefined });
      if (!dialog.isConnected || req !== ckptReq) return;
      const currentInst = instSel?.value ? Number(instSel.value) : null;
      if ((instId ?? null) !== currentInst) return;
      checkpointData = data;
      const preferred = ckptSel.value || initCkptVal || rememberedCheckpoint();
      const html = checkpointOptionsMarkup(data, preferred, getComfyRecommendContext());
      ckptSel.innerHTML = html;
      if (preferred && [...ckptSel.options].some((o) => o.value === preferred)) ckptSel.value = preferred;
      if (loraSel) {
        const preferredLora = (loraSel.dataset.touched === '1' && loraSel.value !== '__unused__')
          ? loraSel.value
          : (rememberedLora() ?? 'auto');
        loraSel.innerHTML = loraOptionsMarkup(data, preferredLora);
        syncLoraForCheckpoint(loraSel, ckptSel.value, data);
      }
      if (syncTv && tvCkptSel) {
        tvCkptSel.innerHTML = html;
        tvCkptSel.disabled = !data.ok && !allComfyModels(data).length;
        if (preferred && [...tvCkptSel.options].some((o) => o.value === preferred)) tvCkptSel.value = preferred;
      }
      if (syncTv && tvLoraSel && loraSel) {
        tvLoraSel.innerHTML = loraSel.innerHTML;
        if ([...tvLoraSel.options].some((o) => o.value === loraSel.value)) tvLoraSel.value = loraSel.value;
      }
      if (syncTv) {
        syncImageSummary();
        renderTvPreview();
        void syncLeadCheckpoint();
      }
      const [, prov] = (modelSel?.value || '').split('|');
      applyDisabled(prov === 'comfyui');
    };
    const syncComfy = async () => {
      const [, prov] = (modelSel?.value || '').split('|');
      const isComfy = prov === 'comfyui';
      applyDisabled(isComfy);
      if (!isComfy || comfyLoaded) return;
      comfyLoaded = true;
      const hintInstVal = instSel?.value || initInstVal || rememberedInstanceId();
      const hintInstNum = hintInstVal ? Number(hintInstVal) : null;
      const [instances] = await Promise.all([
        loadComfyInstances(),
        hintInstNum ? refreshCheckpoints(hintInstNum) : Promise.resolve(null),
      ]);
      if (!dialog.isConnected) return;
      instCount = instances.length;
      if (instSel) {
        const preferredInst = instSel.value || initInstVal || rememberedInstanceId();
        instSel.innerHTML = instanceOptionsMarkup(instances, preferredInst);
        if (preferredInst && [...instSel.options].some((o) => o.value === String(preferredInst))) {
          instSel.value = String(preferredInst);
        }
      }
      applyDisabled(true);
      const chosenInst = instSel?.value ? Number(instSel.value) : null;
      if (!hintInstNum || chosenInst !== hintInstNum) {
        await refreshCheckpoints(chosenInst);
      }
    };
    instSel?.addEventListener('change', () => {
      rememberInstanceId(instSel.value);
      if (syncTv && tvInstSel && [...tvInstSel.options].some((o) => o.value === instSel.value)) tvInstSel.value = instSel.value;
      void refreshCheckpoints(instSel.value ? Number(instSel.value) : null);
    });
    ckptSel?.addEventListener('change', () => {
      if (ckptSel.value && ckptSel.value !== '__unused__') rememberCheckpoint(ckptSel.value);
      syncLoraForCheckpoint(loraSel, ckptSel.value, checkpointData, { forceAuto: true });
      if (loraSel && loraSel.value !== '__unused__') rememberLora(loraSel.value);
      if (syncTv && tvCkptSel && [...tvCkptSel.options].some((o) => o.value === ckptSel.value)) {
        tvCkptSel.value = ckptSel.value;
        if (tvLoraSel && loraSel && [...tvLoraSel.options].some((o) => o.value === loraSel.value)) {
          tvLoraSel.value = loraSel.value;
          tvLoraSel.dataset.touched = '0';
        }
        syncImageSummary();
        renderTvPreview();
      }
    });
    if (syncTv) {
      loraSel?.addEventListener('change', () => {
        loraSel.dataset.touched = '1';
        if (loraSel.value !== '__unused__') rememberLora(loraSel.value);
        if (tvLoraSel && [...tvLoraSel.options].some((o) => o.value === loraSel.value)) {
          tvLoraSel.value = loraSel.value;
          tvLoraSel.dataset.touched = '1';
          syncImageSummary();
          renderTvPreview();
        }
      });
    } else {
      loraSel?.addEventListener('change', () => {
        loraSel.dataset.touched = '1';
        if (loraSel.value !== '__unused__') rememberLora(loraSel.value);
      });
    }
    return {
      instSel, ckptSel, loraSel, initInstVal, initCkptVal, syncComfy,
    };
  };
  const syncImageSummary = () => {
    if (!imageSummary) return;
    const parts = [modelSummary(tvModelSel)];
    if (isComfySelected()) {
      const checkpoint = tvCkptSel?.value || checkpointData?.recommended || '';
      const label = /^flux1-dev-kontext_fp8/i.test(checkpoint)
        ? 'FLUX Kontext FP8' : checkpoint.replace(/\.(safetensors|ckpt|pt|pth)$/i, '');
      parts[0] = '本地 · ComfyUI';
      parts.push(label || '底模自动匹配');
      if ((/flux.*kontext|flux[-_.]?2[-_.]?klein/i.test(checkpoint)) && tvLoraSel) {
        parts.push(tvLoraSel.value === 'auto' ? 'LoRA 自动匹配' : tvLoraSel.selectedOptions[0].textContent.trim());
      }
    }
    if (tvTplSel?.value) parts.push(tvTplSel.selectedOptions[0].textContent.trim());
    imageSummary.textContent = parts.join(' · ');
    imageSummary.title = imageSummary.textContent;
  };

  let cachedImgProfiles = [];
  let templateRequest = 0;
  const syncTvTemplates = async () => {
    if (!tvTplWrap || !tvTplSel || !tvModelSel) return;
    const request = ++templateRequest;
    const picked = tvModelSel.value ? tvModelSel.value.split('|') : [];
    const provider = picked[1] || '';
    if (!provider || !store.currentId) { tvTplWrap.hidden = true; return; }
    try {
      const list = await api.generationProfiles(store.currentId);
      if (!tvTplSel.isConnected || request !== templateRequest) return;
      cachedImgProfiles = (Array.isArray(list) ? list : []).filter(
        (p) => p.capability === 'image' && (!p.provider_code || p.provider_code === provider),
      );
      const previous = tvTplSel.value;
      tvTplWrap.hidden = cachedImgProfiles.length === 0;
      tvTplSel.innerHTML = '<option value="">默认参数（不套模板）</option>'
        + cachedImgProfiles.map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join('');
      if (cachedImgProfiles.some((p) => String(p.id) === previous)) tvTplSel.value = previous;
    } catch {
      if (!tvTplSel.isConnected || request !== templateRequest) return;
      cachedImgProfiles = [];
      tvTplSel.value = '';
      tvTplWrap.hidden = true;
    }
    syncImageSummary();
    renderTvPreview();
  };

  const paintCheckpointStatus = ({ notify = false } = {}) => {
    if (feedback) feedback.hidden = true;
    if (!checkpointData || !notify) return;
    const data = checkpointData;
    const models = allComfyModels(data);
    const unknown = tvCkptSel.value && !models.includes(tvCkptSel.value);
    if (!data.ok) {
      const detail = data.error ? `：${data.error}` : '';
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `无法读取 ComfyUI 模型列表${detail}`, kind: 'err' },
      }));
    } else if (unknown) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '所选底模不在该实例列表中，当前选择未核验。', kind: 'warn' },
      }));
    } else if (models.length) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `ComfyUI 已连接，共 ${models.length} 个权重可用`, kind: 'ok' },
      }));
    }
  };

  let leadCheckpointRequest = 0;
  const syncLeadCheckpoint = async () => {
    const inQuad = tvModeSel?.value !== 'single';
    const isComfyLead = leadSel?.value.split('|')[1] === 'comfyui';
    const enabled = inQuad && isComfyLead;
    if (leadGroup) leadGroup.hidden = !inQuad;
    if (leadCkptWrap) {
      leadCkptWrap.hidden = !inQuad;
      leadCkptWrap.classList.toggle('is-disabled', !enabled);
    }
    if (leadLoraWrap) {
      leadLoraWrap.hidden = !inQuad;
      leadLoraWrap.classList.toggle('is-disabled', !enabled);
    }
    if (leadCkptSel) leadCkptSel.disabled = !enabled;
    if (leadLoraSel) leadLoraSel.disabled = !enabled;
    const request = ++leadCheckpointRequest;
    if (!enabled) {
      leadCheckpointData = null;
      leadInstanceId = null;
      setComfySelectUnused(leadCkptSel, false, '无需填写');
      setComfySelectUnused(leadLoraSel, false, '无需填写');
      renderTvPreview();
      return;
    }
    setComfySelectUnused(leadCkptSel, true);
    setComfySelectUnused(leadLoraSel, true);
    const targetInstId = isComfySelected() && tvInstSel?.value ? Number(tvInstSel.value) : null;
    const data = await loadComfyCheckpoints({ instanceId: targetInstId });
    if (request !== leadCheckpointRequest || !leadCkptSel.isConnected) return;
    leadCheckpointData = data;
    leadInstanceId = targetInstId;
    const previous = leadCkptSel.value;
    const models = allComfyModels(data);
    const qwen = models.find((name) => /qwen[-_]?image/i.test(name)) || '';
    leadCkptSel.innerHTML = checkpointOptionsMarkup(data, previous || qwen, getComfyRecommendContext());
    if (previous && models.includes(previous)) leadCkptSel.value = previous;
    else if (qwen) leadCkptSel.value = qwen;
    if (leadLoraSel) {
      const prevLora = (leadLoraSel.dataset.touched === '1' && leadLoraSel.value !== '__unused__')
        ? leadLoraSel.value
        : 'auto';
      leadLoraSel.innerHTML = loraOptionsMarkup(data, prevLora);
    }
    renderTvPreview();
  };
  leadSel?.addEventListener('change', () => { void syncLeadCheckpoint(); });
  leadCkptSel?.addEventListener('change', renderTvPreview);
  leadLoraSel?.addEventListener('change', () => {
    if (leadLoraSel) leadLoraSel.dataset.touched = '1';
    renderTvPreview();
  });
  let checkpointRequest = 0;
  const syncComfyCheckpointsOnly = async ({ force = false, notify = false } = {}) => {
    if (!tvCkptSel) return null;
    const request = ++checkpointRequest;
    const instId = tvInstSel?.value ? Number(tvInstSel.value) : null;
    if (feedback) feedback.hidden = true;
    checkpointData = null;
    const data = await loadComfyCheckpoints({ instanceId: instId, force });
    if (!tvCkptSel.isConnected || request !== checkpointRequest || !isComfySelected()) return null;
    checkpointData = data;
    const remembered = rememberedCheckpoint();
    tvCkptSel.innerHTML = checkpointOptionsMarkup(data, remembered, getComfyRecommendContext());
    if (!data.ok) tvCkptSel.options[0].textContent = '自动匹配（未核验）';
    const models = allComfyModels(data);
    for (const option of tvCkptSel.options) {
      if (option.value && !models.includes(option.value)) {
        option.textContent = `${option.value}${option.value === remembered ? '（上次选择 · 未核验）' : '（未核验）'}`;
      }
    }
    if (tvLoraSel) {
      const prevLora = (tvLoraSel.dataset.touched === '1' && tvLoraSel.value !== '__unused__')
        ? tvLoraSel.value
        : (rememberedLora() ?? 'auto');
      tvLoraSel.innerHTML = loraOptionsMarkup(data, prevLora);
      syncLoraForCheckpoint(tvLoraSel, tvCkptSel.value, data);
    }
    paintCheckpointStatus({ notify });
    syncImageSummary();
    renderTvPreview();
    return data;
  };

  let instanceRequest = 0;
  const syncComfyCheckpoint = async ({ notify = false, force = false } = {}) => {
    if (!tvModelSel || !tvCkptWrap || !tvCkptSel) return;
    const request = ++instanceRequest;
    const isComfy = isComfySelected();
    ++checkpointRequest;
    tvCkptWrap.hidden = false;
    tvCkptWrap.classList.toggle('is-disabled', !isComfy);
    tvCkptSel.disabled = !isComfy;
    if (tvLoraWrap) {
      tvLoraWrap.hidden = false;
      tvLoraWrap.classList.toggle('is-disabled', !isComfy);
    }
    if (tvLoraSel) tvLoraSel.disabled = !isComfy;
    if (tvInstWrap) tvInstWrap.hidden = false;
    if (!isComfy) {
      if (tvInstWrap) tvInstWrap.classList.add('is-disabled');
      if (tvInstSel) tvInstSel.disabled = true;
      if (feedback) feedback.hidden = true;
      setComfySelectUnused(tvInstSel, false, '无需填写');
      setComfySelectUnused(tvCkptSel, false, '无需填写');
      setComfySelectUnused(tvLoraSel, false, '无需填写');
    } else {
      setComfySelectUnused(tvInstSel, true);
      setComfySelectUnused(tvCkptSel, true);
      setComfySelectUnused(tvLoraSel, true);
    }
    void syncTvTemplates();
    syncImageSummary();
    if (!isComfy) {
      void syncLeadCheckpoint();
      return;
    }
    if (tvInstSel) {
      const instances = await loadComfyInstances();
      if (!tvInstSel.isConnected || request !== instanceRequest) return;
      tvInstSel.innerHTML = instanceOptionsMarkup(instances, rememberedInstanceId());
      const instDisabled = instances.length <= 1;
      if (tvInstWrap) tvInstWrap.classList.toggle('is-disabled', instDisabled);
      tvInstSel.disabled = instDisabled;
    }
    await syncComfyCheckpointsOnly({ force, notify });
    void syncLeadCheckpoint();
  };
  tvModelSel?.addEventListener('change', () => { void syncComfyCheckpoint({ notify: true }); });
  tvInstSel?.addEventListener('change', () => {
    rememberInstanceId(tvInstSel.value);
    void syncComfyCheckpointsOnly({ notify: true });
    void syncLeadCheckpoint();
  });
  checkpointRetry?.addEventListener('click', () => { void syncComfyCheckpointsOnly({ force: true }); });
  tvTplSel?.addEventListener('change', syncImageSummary);
  tvLoraSel?.addEventListener('change', () => {
    if (tvLoraSel) tvLoraSel.dataset.touched = '1';
    if (tvLoraSel.value !== '__unused__') rememberLora(tvLoraSel.value);
    syncImageSummary();
    renderTvPreview();
  });
  tvCkptSel?.addEventListener('change', () => {
    rememberCheckpoint(tvCkptSel.value);
    syncLoraForCheckpoint(tvLoraSel, tvCkptSel.value, checkpointData, { forceAuto: true });
    if (tvLoraSel && tvLoraSel.value !== '__unused__') rememberLora(tvLoraSel.value);
    paintCheckpointStatus();
    syncImageSummary();
  });
  tvModeSel?.addEventListener('change', () => {
    if (leadGroup) leadGroup.hidden = tvModeSel.value === 'single';
    void syncLeadCheckpoint();
    if (!saveTvBtn || savingAsset) return;
    const k = currentKind();
    const kLabel = ASSET_KIND_LABELS[k] || '角色';
    const singleLabel = k === 'scene' ? '全景定调' : (k === 'prop' ? '正面全貌' : '三视图');
    if (tvModeSel.value === 'single') {
      saveTvBtn.textContent = isNew ? `保存并生成${singleLabel}` : `为当前${kLabel}重生成${singleLabel}`;
    } else {
      saveTvBtn.textContent = isNew ? '保存并生成设定集' : `为当前${kLabel}重生成设定集`;
    }
  });
  const estimateForImage = (mode, prov, mod) => {
    if (mode !== 'cloud' || prov === 'mock') return null;
    const opt = (cache.imageOptions || []).find(
      (o) => o.backend === mode && o.provider === prov && o.model === mod,
    );
    const modelPrices = opt?.models?.find((m) => m.code === mod)?.prices || opt?.models?.[0]?.prices || [];
    const p = opt?.prices?.[0] || modelPrices[0];
    return p ? { quantity: 1, unit: p.unit, unit_price_micros: p.amount_micros, currency: p.currency, source: p.source } : null;
  };
  function buildTurnaroundPlan(payload) {
    const picked = tvModelSel?.value.split('|');
    if (picked?.length !== 3) return null;
    const [execMode, providerCode, modelCode] = picked;
    const generationMode = tvModeSel?.value || 'quad';
    const isSet = generationMode !== 'single';
    const leadPicked = (isSet && leadSel && !leadGroup?.hidden && leadSel.value) ? leadSel.value.split('|') : null;
    const [leadExecMode, leadProviderCode, leadModelCode] = leadPicked?.length === 3 ? leadPicked : [execMode, providerCode, modelCode];
    const leadCkpt = (leadCkptSel && !leadCkptSel.disabled) ? leadCkptSel.value.trim() : '';
    const rawLeadLora = (leadProviderCode === 'comfyui' && leadLoraSel && !leadLoraSel.disabled) ? leadLoraSel.value : '';
    const planKind = payload.kind || a.kind || 'character';
    const tvStyle = store.current?.art_style || '2d';
    const chosenCheckpoint = (providerCode === 'comfyui' && tvCkptSel && !tvCkptSel.disabled)
      ? resolveSmartComfyCheckpoint(tvCkptSel.value) : '';
    const autoCkptLabel = (!chosenCheckpoint && tvCkptSel && !tvCkptSel.disabled)
      ? (tvCkptSel.selectedOptions[0]?.textContent || '')
      : '';
    const effCkptName = chosenCheckpoint || autoCkptLabel;
    const isKontext = providerCode === 'comfyui'
      && ((/flux/i.test(chosenCheckpoint) && /kontext/i.test(chosenCheckpoint))
        || (/flux/i.test(autoCkptLabel) && /kontext/i.test(autoCkptLabel)));
    const canUseLora = providerCode === 'comfyui' && (isKontext || /flux[-_.]?2[-_.]?klein/i.test(effCkptName));
    const rawLora = (canUseLora && tvLoraSel && !tvLoraSel.disabled) ? tvLoraSel.value : '';
    const chosenLora = resolveComfyAutoLora(rawLora, {
      kind: planKind,
      artStyle: tvStyle,
      checkpoint: effCkptName,
      installedLoras: allComfyLoras(checkpointData),
      lorasProbed: Boolean(checkpointData?.ok && checkpointData?.loras_probed),
    });
    const leadLora = leadProviderCode === 'comfyui'
      ? resolveComfyAutoLora(rawLeadLora, {
        kind: planKind,
        artStyle: tvStyle,
        checkpoint: leadCkpt || effCkptName,
        installedLoras: allComfyLoras(leadCheckpointData),
        lorasProbed: Boolean(leadCheckpointData?.ok && leadCheckpointData?.loras_probed),
      })
      : '';
    const isHybrid = Boolean(leadPicked?.length === 3 && (leadSel.value !== tvModelSel.value
      || (leadProviderCode === 'comfyui' && (leadCkpt !== chosenCheckpoint || leadLora !== chosenLora))));
    const coreDesc = payload.consistency_prompt || payload.summary || payload.name;
    const isLocalImg = (isHybrid ? leadExecMode : execMode) === 'local';
    const englishState = englishPromptState(payload);
    const hasFreshEn = englishState === 'current' || englishState === 'manual';
    const enCore = hasFreshEn ? payload.consistency_prompt_en : coreDesc;
    const isMflux = providerCode === 'mflux';

    const buildSlotPrompt = (enPrefix, zhPrefix, sourceText = null) => {
      const enText = sourceText ?? enCore;
      const rawText = sourceText ?? coreDesc;
      if (isLocalImg && hasFreshEn) return `${enPrefix}, ${enText}`.slice(0, 3800);
      if (isLocalImg) return `${enPrefix}, ${rawText}`.slice(0, 3800);
      return `${zhPrefix}${rawText}`.slice(0, 3800);
    };
    const stripFacialTraits = (text) => String(text || '')
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter((s) => s && !/\b(face|eyes?|brows?|eyebrows?|nose|mouth|smile|smiling|expression|looking at viewer|gaze|pupils?|lips)\b/i.test(s)
        && !/(五官|眼神|微笑|表情|面向镜头|眉毛|眼睛|鼻|嘴)/.test(s))
      .join(', ');
    const backEnCore = stripFacialTraits(enCore) || enCore;
    const backCoreDesc = stripFacialTraits(coreDesc) || coreDesc;
    const genreKey = store.current?.genre_style || 'anime_fantasy';
    const styleNotes = (store.current?.style_notes || '').trim();
    const isNon2D = tvStyle === '25d' || tvStyle === '3d';
    const wantsYouth = genreKey === 'cute_comedy'
      || /(幼年|童年|萝莉|正太|Q版|二头身|chibi|loli|shota|child|toddler|kid)/i.test(`${coreDesc} ${enCore}`);
    const genderText = `${coreDesc} ${enCore} ${payload.summary || ''}`;
    const isFemale = /(女性|女子|女修|少女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderText)
      && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderText);
    const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderText);
    const genderAnchorEn = isMale ? '1boy, male focus, masculine jawline, flat chest, ' : (isFemale ? '1girl, female focus, ' : '');
    const genderPronoun = isMale ? 'his' : (isFemale ? 'her' : 'their');
    const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
    const negGender = isMale
      ? ', 1girl, female, woman, girl, feminine face, breasts, cleavage, skirt, lipstick, heavy eyelashes'
      : (isFemale ? ', 1boy, male, man, beard, mustache' : '');
    const isScenePlan = planKind === 'scene';
    const isPropPlan = planKind === 'prop';
    const negAntiChibi = isNon2D && !wantsYouth && planKind === 'character'
      ? ', chibi, loli, shota, child, toddler, kid, baby face, big head, oversized eyes, super deformed, Q-version, cute cartoon, doll, nendoroid, 2-head-tall, 2d, cel-shaded, lineart'
      : (isNon2D && planKind !== 'character' ? ', 2d, cel-shaded, lineart, anime sketch' : '');
    const negCommon = isScenePlan
      ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, human, crowd, portrait${negAntiChibi}`
      : (isPropPlan
        ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, hands, holding${negAntiChibi}`
        : `lowres, bad anatomy, bad hands, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text${negAntiChibi}${negGender}`);
    const negSingle = `${negCommon}, multiple views, character sheet, grid, collage, comic, small portraits, insets, border, split screen, high angle, top-down view, two people, two figures, 2girls, 2boys, multiple people, duplicate, clone, back view, side view`;
    const negThreeView = `${negCommon}, (four views, 4 views, four figures, 4 figures, duplicate view, 2 front views:1.4), 5 views, 6 views, 4koma, comic, crowded, overlapping, floating heads, insets, close-up bubble, high angle, top-down view, bird's eye view`;
    const negBackOnly = `${negSingle}, face, eyes, nose, mouth, smile, looking at viewer, looking back, over shoulder, profile, side view, portrait, palms facing viewer, front-facing hands, front torso, front collar`;

    const GENRE_EN = {
      xianxia: 'Chinese xianxia cultivation world, delicate East Asian facial features, graceful ancient Taoist robes and jade ornaments',
      guofeng_wuxia: 'Chinese wuxia martial arts world, delicate East Asian facial features, traditional hanfu attire',
      anime_fantasy: 'anime fantasy world, refined anime character aesthetics',
      urban_romance: 'modern East Asian urban setting, refined contemporary fashion',
      cyberpunk: 'futuristic cyberpunk sci-fi world, techwear and subtle cybernetic accents',
      apocalypse: 'post-apocalyptic survival world, weathered tactical gear',
      western_fantasy: 'Western high fantasy and steampunk world, sculpted European features, ornate leather armor',
      cute_comedy: 'charming lighthearted slice-of-life comedy aesthetic, expressive eyes',
    };
    const GENRE_SCENE_EN = {
      xianxia: 'Chinese xianxia cultivation world, traditional ancient wooden architecture, misty mountains and stone courtyards',
      guofeng_wuxia: 'Chinese wuxia world, classical ink-and-timber architecture, atmospheric waterways and stone streets',
      anime_fantasy: 'anime fantasy world, richly detailed environmental concept art',
      urban_romance: 'modern East Asian urban architecture, realistic streetscape and interior lighting',
      cyberpunk: 'futuristic cyberpunk sci-fi cityscape, neon reflections and industrial architecture',
      apocalypse: 'post-apocalyptic ruined world, weathered concrete and overgrown structures',
      western_fantasy: 'Western high fantasy and steampunk architecture, stone castles and brass mechanisms',
      cute_comedy: 'warm cozy slice-of-life background art, clean sunlit neighborhood',
    };
    const GENRE_PROP_EN = {
      xianxia: 'Chinese xianxia cultivation artifact, ornate bronze jade and carved wood craftsmanship',
      guofeng_wuxia: 'Chinese wuxia traditional craftsmanship, lacquered wood forged iron and bamboo',
      anime_fantasy: 'anime fantasy prop design, clean silhouette and fine material details',
      urban_romance: 'modern everyday object design, clean industrial materials',
      cyberpunk: 'futuristic cyberpunk gadget design, matte alloy and glowing holographic accents',
      apocalypse: 'post-apocalyptic improvised gear, worn metal leather and scratches',
      western_fantasy: 'Western fantasy and steampunk artifact, brass gears etched leather and crystal',
      cute_comedy: 'charming stylized everyday prop, rounded shapes and clean pastel materials',
    };
    const GENRE_ZH = {
      xianxia: '东方仙侠修真画风（东亚清雅美型骨相、道袍玉饰），',
      guofeng_wuxia: '国风武侠古韵（东亚骨相、汉服劲装），',
      anime_fantasy: '日系奇幻画风，',
      urban_romance: '现代都市画风，',
      cyberpunk: '赛博朋克科幻画风，',
      apocalypse: '末世废土画风，',
      western_fantasy: '欧美奇幻蒸汽朋克画风，',
      cute_comedy: '萌系治愈日常画风，',
    };
    const GENRE_CONCEPT_ZH = {
      xianxia: '东方仙侠修真画风，',
      guofeng_wuxia: '国风武侠古韵画风，',
      anime_fantasy: '日系奇幻画风，',
      urban_romance: '现代都市画风，',
      cyberpunk: '赛博朋克科幻画风，',
      apocalypse: '末世废土画风，',
      western_fantasy: '欧美奇幻蒸汽朋克画风，',
      cute_comedy: '萌系治愈日常画风，',
    };
    const genreEn = (isScenePlan ? GENRE_SCENE_EN : (isPropPlan ? GENRE_PROP_EN : GENRE_EN))[genreKey]
      || (isScenePlan ? GENRE_SCENE_EN.anime_fantasy : (isPropPlan ? GENRE_PROP_EN.anime_fantasy : GENRE_EN.anime_fantasy));
    const genreZh = (planKind === 'character' ? GENRE_ZH : GENRE_CONCEPT_ZH)[genreKey] || '';
    const strip2DStyle = (text) => String(text || '')
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter((s) => s && !/\b(cel[- ]?shad(?:ed|ing)|flat colors?|lineart|clean crisp lineart|2d|anime style)\b/i.test(s)
        && !/(赛璐璐|平涂|线稿)/.test(s))
      .join(', ');
    const chosenInstanceId = (providerCode === 'comfyui' && tvInstSel?.value)
      ? Number(tvInstSel.value)
      : null;
    const isRefCapableComfy = providerCode === 'comfyui'
      && (isKontext || /flux[-_.]?[23][-_.]?(?:image[-_.]?)?klein|qwen[-_]?image[-_.]?2[._]?1/i.test(effCkptName));
    const matureEn = wantsYouth ? '' : 'adult, slender 1:7.5 head-to-body ratio, ';
    const styleEn = isScenePlan
      ? (tvStyle === '3d'
        ? `masterpiece, 3D donghua CG environment render, ${genreEn}, Unreal Engine 5, volumetric lighting, realistic textures, no lineart, quiet uninhabited empty environment`
        : (tvStyle === '25d'
          ? `masterpiece, 2.5D semi-realistic painted environment concept art, ${genreEn}, rich dimensional lighting, no crisp lineart, quiet uninhabited empty environment`
          : `masterpiece, best quality, 2D anime cel-shaded background art, ${genreEn}, clean environmental layout, quiet uninhabited empty environment`))
      : (isPropPlan
        ? (tvStyle === '3d'
          ? `masterpiece, 3D donghua CG prop render, ${genreEn}, Unreal Engine 5, studio lighting, clean PBR materials, no lineart, isolated still life object`
          : (tvStyle === '25d'
            ? `masterpiece, 2.5D semi-realistic painted prop concept art, ${genreEn}, studio lighting, no crisp lineart, isolated still life object`
            : `masterpiece, best quality, 2D anime cel-shaded prop design sheet, ${genreEn}, clean lineart, isolated still life object`))
        : (isKontext && isNon2D
          ? `${genderAnchorEn}masterpiece, modern 3D digital character art, ${genreEn}, ${matureEn}subsurface scattering, soft rim lighting, eye-level camera, no lineart`
          : (tvStyle === '3d'
            ? `${genderAnchorEn}masterpiece, 3D donghua CG render, ${genreEn}, ${matureEn}Unreal Engine 5, subsurface scattering, volumetric rim lighting, eye-level camera, no lineart`
            : (tvStyle === '25d'
              ? `${genderAnchorEn}masterpiece, 2.5D semi-realistic thick-paint illustration, ${genreEn}, ${matureEn}soft dimensional shading, eye-level camera, no crisp lineart`
              : `${genderAnchorEn}masterpiece, best quality, 2D anime cel-shaded illustration, ${genreEn}, consistent anime character design`))));
    const styleZh = planKind === 'character'
      ? `${tvStyle === '3d'
        ? `高端3D电影级CG渲染，${wantsYouth ? '' : '成年7.5头身写实比例，'}无线稿，次表面散射与体积光影，`
        : (tvStyle === '25d' ? `2.5D半写实厚涂立绘，${wantsYouth ? '' : '成年写实比例与立体明暗，'}` : '二次元日漫赛璐璐风格，')}${genreZh}${styleNotes ? `${styleNotes}，` : ''}`
      : `${tvStyle === '3d'
        ? '高端3D电影级CG渲染，无线稿，细腻表面材质与体积光影，'
        : (tvStyle === '25d' ? '2.5D半写实厚涂概念设定，立体光影与丰富材质笔触，' : '二次元日漫赛璐璐风格，清晰线稿，')}${genreZh}${styleNotes ? `${styleNotes}，` : ''}`;
    const anchorEnCore = isNon2D ? (strip2DStyle(enCore) || enCore) : enCore;
    const anchorCoreDesc = isNon2D ? (strip2DStyle(coreDesc) || coreDesc) : coreDesc;
    const anchorSource = isLocalImg && hasFreshEn ? anchorEnCore : anchorCoreDesc;
    const stripMultiViewHint = (text) => String(text || '')
      .replace(/[；;，,]?\s*(?:正面[、,，]?侧面[、,，]?背面|三视图)[^。；;]*[。；;]?/g, '')
      .trim();
    const singleAnchorSource = stripMultiViewHint(anchorSource) || anchorSource;
    const negFullBody = `${negSingle}, cropped, half-body, upper body, waist-up, thigh-up, cowboy shot, cut off feet, cut off shoes, out of frame`;
    const sceneWideParams = isMflux
      ? { width: 1024, height: 576 }
      : { width: 1280, height: 720, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
    const sceneSqParams = isMflux
      ? { width: 768, height: 768 }
      : { width: 1024, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
    const propSqParams = isMflux
      ? { width: 768, height: 768 }
      : { width: 1024, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
    const specs = isScenePlan
      ? (isSet ? [
        {
          purpose: '全景定调',
          label: '全景定调',
          prompt: buildSlotPrompt(
            `${styleEn}, wide establishing shot, architectural perspective, full spatial layout and focal landmarks clearly visible, cinematic composition`,
            `${styleZh}【纯环境空镜全景定调，画面中严禁出现任何人物或分格拼图】宽画幅远景建立镜头，清晰交代空间层次、建筑风格、核心地标与整体光照氛围：`,
            singleAnchorSource,
          ),
          params: sceneWideParams,
        },
        {
          purpose: '机位结构',
          label: '机位结构',
          prompt: buildSlotPrompt(
            `${styleEn}, high-angle 45-degree diagonal bird's-eye aerial overview looking down across the courtyard, layered roofs, pathways and relative landmark positions consistent, NOT eye-level frontal framing`,
            `${styleZh}【纯环境空镜机位结构，无人物】高位 45 度斜向俯瞰航拍视角，清晰展示院落屋顶层次、石阶动线与前后景建筑相对位置，核心地标与材质完全保持一致：`,
            singleAnchorSource,
          ),
          params: providerCode === 'comfyui'
            ? { ...sceneWideParams, negative_prompt: `${negCommon}, eye-level view, ground-level straight-on view, identical framing, same camera angle, centered frontal gate` }
            : sceneWideParams,
        },
        {
          purpose: '光影时段',
          label: '光影时段',
          prompt: buildSlotPrompt(
            `${styleEn}, atmospheric lighting study, dramatic light direction, shadows and weather mood across the exact same architecture`,
            `${styleZh}【纯环境光影时段氛围图，无人物】同一场景结构下的光影方向、天气水汽、冷暖对比与空气透视表现：`,
            singleAnchorSource,
          ),
          params: sceneWideParams,
        },
        {
          purpose: '材质细节',
          label: '材质细节',
          prompt: buildSlotPrompt(
            `${styleEn}, close-up architectural and material detail shot, stone wood metal textures and signature props of the landmark`,
            `${styleZh}【纯环境材质与地标细节近景，无人物】聚焦核心地标、建筑构件、地面材质与常驻陈设的质感细节：`,
            singleAnchorSource,
          ),
          params: sceneSqParams,
        },
      ] : [
        {
          purpose: '全景定调',
          label: '全景定调',
          prompt: buildSlotPrompt(
            `${styleEn}, wide establishing shot, architectural perspective, full spatial layout and focal landmarks clearly visible, cinematic composition`,
            `${styleZh}【纯环境空镜全景定调，画面中严禁出现任何人物或分格拼图】宽画幅远景建立镜头，清晰交代空间层次、建筑风格、核心地标与整体光照氛围：`,
            singleAnchorSource,
          ),
          params: sceneWideParams,
        },
      ])
      : (isPropPlan
        ? (isSet ? [
          {
            purpose: '正面全貌',
            label: '正面全貌',
            prompt: buildSlotPrompt(
              `${styleEn}, single isolated prop object, centered three-quarter product view, pure solid white background`,
              `${styleZh}【单个独立道具正面全貌，无人物与手部，干净纯白背景】道具居中四分之三视角展示完整轮廓、比例与主材质：`,
              singleAnchorSource,
            ),
            params: propSqParams,
          },
          {
            purpose: '比例对照',
            label: '比例对照',
            prompt: buildSlotPrompt(
              `${styleEn}, prop turnaround sheet, front side and back orthographic views of the exact same single prop on clean white background`,
              `${styleZh}【同一道具多角度比例对照视图，无人物，纯白背景】展示该道具正面、侧面、背面比例与部件连接关系：`,
              singleAnchorSource,
            ),
            params: isMflux ? { width: 768, height: 576 } : { width: 1024, height: 768, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) },
          },
          {
            purpose: '材质细节',
            label: '材质细节',
            prompt: buildSlotPrompt(
              `${styleEn}, extreme 10x macro close-up of the existing prop surface, material grain and craftsmanship, tight crop, shallow depth of field, clean neutral background`,
              `${styleZh}【道具材质与工艺微距特写】聚焦已有表面质感、纹样与工艺，干净中性背景：`,
              singleAnchorSource,
            ),
            params: propSqParams,
          },
          ...(generationMode === 'with-state' ? [{
            purpose: PROP_USE_STATE_SLOT.key,
            label: '使用状态',
            prompt: `${buildPropUseStatePrompt(payload)}\n${styleEn}`,
            params: propSqParams,
          }] : []),
        ] : [
          {
            purpose: '正面全貌',
            label: '正面全貌',
            prompt: buildSlotPrompt(
              `${styleEn}, single isolated prop object, centered three-quarter product view, pure solid white background`,
              `${styleZh}【单个独立道具正面全貌，无人物与手部，干净纯白背景】道具居中四分之三视角展示完整轮廓、比例与主材质：`,
              singleAnchorSource,
            ),
            params: propSqParams,
          },
        ])
        : (isSet ? [
          {
            purpose: '封面定妆',
            label: '封面定妆',
            prompt: buildSlotPrompt(
              `${styleEn}, solo, strictly 1 person only, single full-length figure centered, head-to-toe full body from crown to footwear, standing feet and traditional boots/shoes clearly visible, front view, straight-on, standing pose, looking at viewer, pure solid white background, do not crop at waist or thighs, not two figures, no back view, no side view`,
              `${styleZh}【严格单人全身照，画面中只能出现1个人物，严禁多视角拼图或分格】角色正面全身立绘（从头顶发饰到双脚鞋履必须100%完整入镜，完整露出脚部与古风靴履/绣鞋，严禁半身或到大腿裁切），单人居中，站姿清晰，面向镜头，干净纯白无杂色背景，保持五官发型服装配色完全一致：`,
              singleAnchorSource,
            ),
            params: isMflux
              ? { width: 576, height: 768 }
              : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negFullBody } : {}) },
          },
          {
            purpose: '三视图',
            label: '三视图',
            prompt: buildSlotPrompt(
              `${styleEn}, triptych, three-view character turnaround sheet, eye-level orthographic camera, horizontal ground line, exactly three full-body figures arranged left to right: left is straight-on front view, center is strict 90-degree side profile view facing right, right is straight-on back view, standing pose, simple white background, clean background`,
              `${styleZh}角色三视图设定稿（平视正交机位，严格仅左正面、中90度纯侧面、右背面共三个全身像并排，禁止俯视或出现第四个人物），站姿清晰，干净纯白背景，保持五官发型服装配色完全一致：`,
            ),
            params: isMflux
              ? { width: 768, height: 512 }
              : { width: 1536, height: 864, ...(providerCode === 'comfyui' ? { negative_prompt: negThreeView } : {}) },
          },
          {
            purpose: '面部特写',
            label: '面部特写',
            prompt: buildSlotPrompt(
              `${styleEn}, solo, close-up portrait, upper body, facing viewer, detailed face and eyes, simple white background, clean background`,
              `${styleZh}【严格单人近景特写，画面中绝对只能出现1个人物，严禁出现三视图、多角度并排或分格拼图】仅画胸部以上面部与半身特写，单人居中面向镜头，清晰展现五官、眼神、发饰与表情细节，干净纯白背景：`,
              singleAnchorSource,
            ),
            params: isMflux
              ? { width: 512, height: 512 }
              : { width: 768, height: 768, ...(providerCode === 'comfyui' ? { negative_prompt: `${negSingle}, full body` } : {}) },
          },
          {
            purpose: '背面细节',
            label: '背面细节',
            prompt: buildSlotPrompt(
              `${styleEn}, (from behind:1.4), (back view:1.4), solo, full body, facing away from viewer, looking away, back of head, showing back of hair and outfit, standing pose, simple white background, clean background`,
              `${styleZh}【严格单人纯背面全身图，画面中绝对只能出现1个人物，严禁出现多个人物、多张并排或九宫格】完全背对镜头不露脸，仅此1个全身背影居中站立，清晰展现后脑勺发型、背部服装剪裁与随身配饰细节，干净纯白背景：`,
              stripMultiViewHint(isLocalImg && hasFreshEn ? backEnCore : backCoreDesc) || (isLocalImg && hasFreshEn ? backEnCore : backCoreDesc),
            ),
            params: isMflux
              ? { width: 576, height: 768 }
              : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negBackOnly } : {}) },
          },
        ] : [
          {
            purpose: '三视图',
            label: '三视图',
            prompt: buildSlotPrompt(
              `${styleEn}, triptych, three-view character turnaround sheet, eye-level orthographic camera, horizontal ground line, exactly three full-body figures arranged left to right: left is straight-on front view, center is strict 90-degree side profile view facing right, right is straight-on back view, standing pose, simple white background, clean background`,
              `${styleZh}角色三视图设定稿（平视正交机位，严格仅左正面、中90度纯侧面、右背面共三个全身像并排，禁止俯视或出现第四个人物），站姿清晰，干净纯白背景，保持五官发型服装配色完全一致：`,
            ),
            params: isMflux
              ? { width: 768, height: 512 }
              : { width: 1536, height: 864, ...(providerCode === 'comfyui' ? { negative_prompt: negThreeView } : {}) },
          },
        ]));

    const useQwenLeadPrompt = planKind === 'character' && isHybrid
      && leadProviderCode === 'comfyui' && /qwen[-_]?image/i.test(leadCkpt);
    if (useQwenLeadPrompt) {
      specs[0].prompt = `${styleZh}角色正面全身立绘，远景完整构图，从头顶发饰到双脚鞋履必须100%完整入镜，脚踏纯白地面、严禁半身或到大腿裁切，单人居中站立面向镜头，清晰展示东亚面容、指定发色发型、服装、古风靴履与配饰，纯白无杂色背景，无文字水印。角色设定：${anchorCoreDesc}`.slice(0, 3800);
    }

    const estimate = estimateForImage(execMode, providerCode, modelCode);
    const leadEstimate = isHybrid ? estimateForImage(leadExecMode, leadProviderCode, leadModelCode) : estimate;

    const chosenTpl = tvTplSel?.value
      ? cachedImgProfiles.find((p) => String(p.id) === tvTplSel.value)
      : null;
    const tplParams = (chosenTpl?.params && typeof chosenTpl.params === 'object') ? chosenTpl.params : {};
    const applyComfyLoraChoice = (params, runProv, activeLora, strength) => {
      if (runProv !== 'comfyui') return params;
      const next = { ...params };
      if (activeLora) {
        next.lora = activeLora;
        next.lora_strength = strength;
      } else {
        delete next.lora;
        delete next.lora_strength;
      }
      return next;
    };
    const buildFollowupList = (extraSpecs) => extraSpecs.map((sp) => ({
      purpose: sp.purpose,
      label: sp.label,
      prompt: isScenePlan
        ? (SCENE_FOLLOWUP_PROMPTS[sp.purpose] || SCENE_FOLLOWUP_PROMPTS['机位结构'])
        : (isPropPlan
          ? (PROP_FOLLOWUP_PROMPTS[sp.purpose] || sp.prompt)
          : (sp.purpose === '面部特写'
            ? `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (framed tightly from upper chest/collarbone up with generous white headroom above top of hair and hairpin so the crown is never cropped; do NOT show waist, belt, skirt, censer, or hands; strictly 1 person, NOT multiple views) facing viewer on a clean solid white background`
            : (sp.purpose === '背面细节'
              ? `Keep the exact same ${genderWord}character, hair color, outfit, and accessories from the reference image; generate ONLY ONE single full-body figure (strictly 1 person, NOT multiple copies, NOT a grid) strictly from behind, facing away from viewer, back of head visible, no face visible, arms naturally at sides with back of hands facing viewer and thumbs pointing inward toward thighs, heels and back of robe visible, clean solid white background`
              : `Keep the exact same East Asian ${genderWord}character, outfit, hair, and accessories from the reference image; generate a wide 16:9 horizontal eye-level orthographic 3-view turnaround sheet with STRICTLY THREE (3) full-body figures ONLY (exact count = 3 figures side by side with generous wide empty white space separating each silhouette so sleeves and robes never touch or overlap, NEVER draw 4 figures, NEVER draw both left and right side profiles): [1] LEFT: straight-on front view facing camera; [2] CENTER: one single strict 90-degree side profile view facing right (body, nose, chest, and toes pointing strictly right, only one eye and one ear visible); [3] RIGHT: straight-on back view facing away with back of head visible; clean solid white background, do not use high-angle view`))),
      params: applyComfyLoraChoice(
        {
          ...tplParams,
          ...sp.params,
          ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
        },
        providerCode,
        chosenLora,
        0.55,
      ),
      execution_mode: execMode,
      provider_code: providerCode,
      model_code: modelCode,
      ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
      estimate,
    }));
    const supportsRefFollowup = isRefCapableComfy || providerCode === 'volcengine' || providerCode === 'openai' || providerCode === 'gemini';
    const useTwoStage = isSet && (supportsRefFollowup || isHybrid);
    const followupSpecs = useTwoStage ? buildFollowupList(specs.slice(1)) : [];
    const submitSpecs = (useTwoStage ? specs.slice(0, 1) : specs).map((spec, idx) => {
      const useLead = isHybrid && idx === 0;
      const runMode = useLead ? leadExecMode : execMode;
      const runProv = useLead ? leadProviderCode : providerCode;
      const runMod = useLead ? leadModelCode : modelCode;
      const runEst = useLead ? leadEstimate : estimate;
      const runInst = runProv === 'comfyui' ? (useLead ? (leadInstanceId || chosenInstanceId) : chosenInstanceId) : null;
      const submitParams = useLead && runProv !== 'comfyui'
        ? (() => {
          const { negative_prompt: _dropNeg, ...rest } = spec.params || {};
          return runProv === 'draw_things' ? { ...spec.params } : rest;
        })()
        : applyComfyLoraChoice(
          {
            ...tplParams,
            ...spec.params,
            ...(runProv === 'comfyui' && (useLead ? leadCkpt : chosenCheckpoint) ? { checkpoint: useLead ? leadCkpt : chosenCheckpoint } : {}),
          },
          runProv,
          useLead ? leadLora : chosenLora,
          0.75,
        );
      return {
        ...spec,
        params: submitParams,
        execution_mode: runMode,
        provider_code: runProv,
        model_code: runMod,
        ...(runInst ? { engine_instance_id: runInst } : {}),
        estimate: runEst,
      };
    });
    return { isSet, isHybrid, submitSpecs, followupSpecs, templateName: chosenTpl?.name,
      promptSource: isLocalImg && hasFreshEn && !useQwenLeadPrompt
        ? (englishState === 'manual' ? '独立英文稿' : '当前中文的英文译稿') : '当前中文设定' };
  }

  const tvPreview = root.querySelector('#ad-tv-prompt-preview');
  const tvPreviewBody = tvPreview?.querySelector('.ad-tv-preview-body');
  function renderTvPreview() {
    if (!tvPreview?.open || !tvPreview.isConnected) return;
    const plan = buildTurnaroundPlan(buildAssetPayload({ validate: false }));
    if (!plan) {
      tvPreviewBody.textContent = '请在模型中心配置生图模型。';
      return;
    }
    const { isHybrid, submitSpecs, followupSpecs, templateName } = plan;
    const jobs = [...submitSpecs, ...followupSpecs];
    const estimateLabel = (specs) => {
      const cloud = specs.filter((spec) => spec.execution_mode === 'cloud');
      if (!cloud.length) return '本地运行 · 无云端计费';
      const totals = new Map();
      for (const { estimate } of cloud) {
        if (!estimate || estimate.unit_price_micros == null) continue;
        const { currency, unit_price_micros, quantity } = estimate;
        totals.set(currency, (totals.get(currency) || 0) + unit_price_micros * quantity);
      }
      const prices = [...totals].map(([currency, micros]) => formatMoney(micros, currency));
      if (cloud.some(({ estimate }) => estimate?.unit_price_micros == null)) prices.push('部分或全部云端任务暂无定价');
      return prices.join(' · ');
    };
    const phaseLabel = (name, jobs) => `${name} ${jobs.length} 条 · ${jobs[0].provider_code} / ${jobs[0].model_code} · ${estimateLabel(jobs)}`;
    tvPreviewBody.innerHTML = `
      <p>预计 ${jobs.length} 条任务 · ${escapeHtml(estimateLabel(jobs))}</p>
      <p class="t-dim">主要提示词来源：${escapeHtml(plan.promptSource)}</p>
      ${isHybrid ? `<ul><li>${escapeHtml(phaseLabel('首图', submitSpecs))}</li>
        <li>${escapeHtml(phaseLabel('接力', followupSpecs))}</li></ul>` : ''}
      ${templateName ? `<p>工作流模板 · ${escapeHtml(templateName)}</p>` : ''}
      ${jobs.map(({ label, prompt, params }) => `<div class="ad-tv-preview-job">
        <strong>${escapeHtml(label)}${params.width && params.height ? ` · ${params.width}×${params.height}` : ''}</strong>
        ${params.checkpoint || params.lora ? `<p class="t-dim">${escapeHtml([params.checkpoint, params.lora].filter(Boolean).join(' · '))}</p>` : ''}
        <pre>${escapeHtml(prompt)}</pre>
        ${params.negative_prompt ? `<span class="t-dim">负面提示词</span><pre>${escapeHtml(params.negative_prompt)}</pre>` : ''}
      </div>`).join('')}`;
  }
  function onBasicFieldsChanged() {
    syncBasicDirty();
    paintPromptEnStatus();
    renderTvPreview();
  }
  const onFieldEdit = (event) => {
    if (event.target.matches(BASIC_FIELDS)) onBasicFieldsChanged();
  };
  root.querySelector('[data-ad-panel="basic"]')?.addEventListener('input', onFieldEdit);
  root.querySelector('[data-ad-panel="basic"]')?.addEventListener('change', onFieldEdit);
  tvPreview?.addEventListener('toggle', renderTvPreview);
  root.querySelector('#ad-tv-settings')?.addEventListener('change', renderTvPreview);
  if (imageCard && !imageCard.hidden) void syncComfyCheckpoint();

  const translateCurrentPrompt = async (source, kind) => {
    if (!source || !store.currentId) return '';
    const previousEnglish = promptEnField?.value;
    const previousSource = promptEnSource?.value;
    const modelSel = root.querySelector('#ad-ai-model') || root.querySelector('#ad-rand-model');
    const picked = modelSel?.value ? modelSel.value.split('|') : null;
    const mode = picked && picked.length === 3 ? picked[0] : 'auto';
    const providerCode = picked && picked.length === 3 ? picked[1] : null;
    const modelCode = picked && picked.length === 3 ? picked[2] : null;
    try {
      const res = await api.assetTranslatePrompt(store.currentId, {
        kind,
        consistency_prompt: source,
        execution_mode: mode,
        provider_code: providerCode,
        model_code: modelCode,
      });
      const en = String(res?.image_prompt_en || '').trim().slice(0, 3000);
      if (en && promptEnField?.isConnected && promptEnField.value === previousEnglish
          && promptEnSource?.value === previousSource && root.querySelector('#ad-prompt').value.trim() === source) {
        setPromptEn(en, source);
        onBasicFieldsChanged();
      }
      return en;
    } catch {
      return '';
    }
  };

  saveTvBtn?.addEventListener('click', async () => {
    if (savingAsset) return;
    const payload = buildAssetPayload();
    if (!payload) return;
    setSavingAsset(true);
    try {
      if (isComfySelected()) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '正在连接 ComfyUI 并核验权重…', kind: 'info' },
        }));
        await syncComfyCheckpointsOnly({ force: true, notify: true });
        if (unmounted || !saveTvBtn.isConnected) return;
      }
      const plan = buildTurnaroundPlan(payload);
      if (!plan) {
        if (tvStatus) tvStatus.textContent = '请在模型中心配置生图模型。';
        return;
      }
      const { isSet, isHybrid, submitSpecs, followupSpecs } = plan;
      const lead = submitSpecs[0];
      const main = followupSpecs[0] || lead;
      const jobCount = submitSpecs.length + followupSpecs.length;
      const submittedFields = readBasicFields();
      const kLabel = ASSET_KIND_LABELS[currentKind()] || '角色';
      const singleLabel = currentKind() === 'scene' ? '全景定调' : (currentKind() === 'prop' ? '正面全貌' : '三视图');
      if (main.execution_mode === 'cloud' || lead.execution_mode === 'cloud') {
        const desc = isHybrid
          ? `首图将提交至 <b>${escapeHtml(lead.provider_code)} / ${escapeHtml(lead.model_code)}</b>，完成后自动由 <b>${escapeHtml(main.provider_code)} / ${escapeHtml(main.model_code)}</b> 接力生成其余 ${followupSpecs.length} 张视角图。`
          : `将提交 <b>${jobCount} 条</b>生图任务到云端模型 <b>${escapeHtml(main.provider_code)} / ${escapeHtml(main.model_code)}</b>（按模型中心口径计费）。`;
        const go = await confirmDanger({
          title: isNew
            ? (isSet ? `创建${kLabel}并提交设定集生成` : `创建${kLabel}并提交云端${singleLabel}生成`)
            : (isSet ? `更新${kLabel}并重新提交设定集生成` : `更新${kLabel}并重新提交云端${singleLabel}生成`),
          danger: false,
          okText: isNew ? '确认创建并生图' : '确认保存并生图',
          body: `<p>将先${isNew ? '创建' : '保存'}${kLabel}「<b>${escapeHtml(payload.name)}</b>」。${desc}</p>`,
        });
        if (!go || unmounted || !saveTvBtn.isConnected) return;
      }
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `正在${isNew ? '创建' : '保存'}${kLabel}并提交 ${jobCount} 条生图任务…`, kind: 'info' },
      }));
      let targetAsset = null;
      if (isNew) {
        targetAsset = await createNewAsset(payload, saveTvBtn);
      } else {
        const updated = await run('保存', () => api.updateAsset(a.id, {
          ...payload,
          seen_version: a.version || '',
        }), { btn: saveTvBtn });
        if (updated) targetAsset = typeof updated === 'object' && updated.id ? updated : { id: a.id };
      }
      if (!targetAsset) {
        if (tvStatus) tvStatus.textContent = `保存${kLabel}失败，未提交生图任务。`;
        return;
      }
      saveTvBtn.disabled = true;
      const created = targetAsset;
      keepDrawCardAssetId = created.id;
      finishAssetSave(created.id, payload, submittedFields);
      const submittedList = [];
      let firstErr = null;
      try {
        const toStep = (spec, depends_on_first) => {
          const { prompt, ...step } = spec;
          return { ...step, image_prompt: prompt, depends_on_first,
            user_confirmed_cloud: spec.execution_mode === 'cloud' };
        };
        const steps = await enqueueTurnaround(projectId, created.id, null, [
          ...submitSpecs.map((spec) => toStep(spec, false)),
          ...followupSpecs.map((spec) => toStep(spec, true)),
        ]);
        submittedList.push(...steps);
      } catch (err) {
        firstErr = err;
      }

      if (submittedList.length) {
        pendingTurnaroundNotice = null;
        const actionVerb = isNew ? '创建' : '更新';
        const msg = followupSpecs.length
          ? `已${actionVerb}${kLabel}「${payload.name}」，正在生成第 1 张基础图，完成后将自动生成其余 ${followupSpecs.length} 张`
          : `已${actionVerb}${kLabel}「${payload.name}」并提交 ${submittedList.length} 张设定图，完成后将自动填入对应槽位`;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: msg, kind: 'ok' },
        }));
      } else {
        const errMsg = `${kLabel}「${payload.name}」已保存，但设定图任务提交失败：${firstErr?.message || firstErr || '未知错误'}`;
        pendingTurnaroundNotice = { assetId: created.id, kind: 'bad', text: errMsg };
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: errMsg, kind: 'err' },
        }));
      }
      if (!unmounted && saveTvBtn.isConnected) openDetail('assets', created.id);
    } finally {
      setSavingAsset(false);
    }
  });

  root.querySelector('[data-quick-variant]')?.addEventListener('click', () => {
    const textOpts = cache.textOptions || [];
    const textOptHtml = textOpts.map((o) => {
      const val = `${o.backend}|${o.provider}|${o.model}`;
      const tag = o.backend === 'cloud' ? '云端' : '本地';
      return `<option value="${escapeHtml(val)}">${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}</option>`;
    }).join('');
    const canAiText = Boolean(store.can('job:submit') && store.currentId && textOpts.length);
    const defaultDims = new Set(VARIANT_CHANGE_DIMS.filter((d) => d.defaultOn).map((d) => d.key));
    const curKind = currentKind();
    const inferVariantType = () => {
      if (curKind === 'scene') return 'scene_view';
      if (curKind === 'prop') return 'prop_form';
      return dialog.querySelector('[data-qv-dim="form"]')?.checked ? 'other' : 'outfit';
    };
    const qvTitle = curKind === 'scene' ? '新建场景视角' : (curKind === 'prop' ? '新建道具形态' : '新建命名形态');
    const qvNameLabel = curKind === 'scene' ? '视角名称' : '形态名称';
    const qvNamePh = curKind === 'scene'
      ? '例如：俯瞰全景、雨夜近景、室内正视、黄昏逆光'
      : (curKind === 'prop' ? '例如：展开态、损毁态、充能发光态' : '例如：战损服、夜行斗篷、大婚红衣、黑化入魔态');
    const qvDescPh = curKind === 'scene'
      ? '填写要画出的变化和位置，如「左侧石龛内的香炉有可见火苗」，也可只填视角名称后点「AI 补全描述」'
      : (curKind === 'prop'
        ? '描述道具在展开、充能、发光、破损等态下的外观与部件变化；也可只填名称后点下方「AI 补全描述」'
        : '描述需要改动的外观、服饰材质、配饰或形态特征；也可只填名称+勾选部位后点下方「AI 补全描述」');
    const qvSaveText = curKind === 'scene' ? '保存视角' : '保存形态';
    const dialog = referenceDialog(qvTitle, `
      <label style="display:grid;gap:5px">${qvNameLabel} <input class="ctl" data-qv-name maxlength="40" placeholder="${qvNamePh}"></label>
      ${curKind === 'character' ? `
        <div style="display:grid;gap:6px">
          <span style="font-size:12px;color:var(--ink-2)">重点变化部位（多选，未选部位生图时将严格锁定不变）</span>
          ${renderVariantDimChecks(defaultDims, 'data-qv-dim')}
        </div>` : ''}
      <label style="display:grid;gap:5px">变化描述 <textarea class="ctl" rows="4" data-qv-prompt maxlength="600" placeholder="${qvDescPh}"></textarea></label>
      ${canAiText ? `
        <div style="display:grid;gap:6px;padding:10px 12px;border:1px solid var(--line);border-radius:var(--r-ctl);background:var(--hover-soft)">
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <select class="ctl sm" style="flex:1 1 200px" data-qv-model aria-label="选择补全文本模型">${textOptHtml}</select>
            <button class="btn sm" type="button" data-qv-ai>✨ AI 补全描述</button>
          </div>
          <span class="hint" data-qv-ai-status role="status"></span>
        </div>` : ''}
      <div class="row" style="justify-content:flex-end;gap:8px">
        <button class="btn" type="button" data-qv-cancel>取消</button>
        <button class="btn primary" type="button" data-qv-save>${qvSaveText}</button>
      </div>`);
    const nameEl = dialog.querySelector('[data-qv-name]');
    const promptEl = dialog.querySelector('[data-qv-prompt]');
    const modelEl = dialog.querySelector('[data-qv-model]');
    if (modelEl && textOpts.length) {
      attachEngineFilter(modelEl, textOpts, {
        storageKey: 'asset_detail_text',
        healthLabel: HEALTH_LABEL,
        engineAriaLabel: '形态补全文本引擎',
        wrapClass: 'emp-pair-grow',
      });
    }
    const aiBtnEl = dialog.querySelector('[data-qv-ai]');
    const aiStatusEl = dialog.querySelector('[data-qv-ai-status]');
    const saveEl = dialog.querySelector('[data-qv-save]');
    dialog.querySelector('[data-qv-cancel]')?.addEventListener('click', () => dialog.close());
    aiBtnEl?.addEventListener('click', async () => {
      const vName = nameEl?.value.trim() || '';
      const vPrompt = promptEl?.value.trim() || '';
      if (!vName && !vPrompt) {
        if (aiStatusEl) aiStatusEl.textContent = '请先填写形态名称或变化描述关键词，再点 AI 补全。';
        nameEl?.focus();
        return;
      }
      const picked = (modelEl?.value || '').split('|');
      if (picked.length !== 3) return;
      const [execMode, providerCode, modelCode] = picked;
      const checkedDims = VARIANT_CHANGE_DIMS
        .filter((d) => dialog.querySelector(`[data-qv-dim="${d.key}"]`)?.checked)
        .map((d) => d.label);
      const operation = curKind === 'scene' ? 'scene_setting' : curKind === 'prop' ? 'prop_setting' : 'character_profile';
      const dimNote = checkedDims.length
        ? `重点变化部位为【${checkedDims.join('、')}】，请重点围绕这些部位展开描述，未勾选的部位保持原角色设定不要改动。`
        : '';
      const instr = curKind === 'character'
        ? `请综合【形态名称】、【重点变化部位】和【已有变化描述草稿】，结合角色背景扩写为一段用于角色形态生图的纯视觉描述（60～180字中文）。${dimNote}突出款式、材质纹理、配色或视觉变化细节，不要包含动作或背景。`
        : (curKind === 'scene'
          ? SCENE_VARIANT_DESCRIPTION_INSTRUCTION
          : '请严格保持道具的主体材质、基本轮廓与核心标识不变，仅围绕【形态名称】带来的开启、展开、充能发光或损毁等形态差异，扩写为一段纯视觉变化描述（60～180字中文），重点写清动起来的部件、光效颜色与表面细节变化，不要重复整段基础设定，也不要包含人物或手部。');
      const variantDraft = [
        vName ? `形态名称：${vName}` : '',
        checkedDims.length ? `重点变化部位：${checkedDims.join('、')}` : '',
        vPrompt ? `变化描述草稿：${vPrompt}` : '',
      ].filter(Boolean).join('\n');
      aiBtnEl.disabled = true;
      if (aiStatusEl) aiStatusEl.textContent = `正在用 ${providerCode} / ${modelCode} 补全描述…`;
      try {
        if (providerCode === 'chatgpt') {
          const baseAssetPrompt = (a.consistency_prompt || '').trim();
          const baseLabel = curKind === 'scene' ? '原场景基础设定' : (curKind === 'prop' ? '原道具基础设定' : '原角色基础设定');
          const draft = baseAssetPrompt ? `${variantDraft}\n${baseLabel}（固定不可篡改）：${baseAssetPrompt}` : variantDraft;
          const out = await api.assetRefinePrompt(store.currentId, {
            kind: curKind,
            name: `${a.name} · ${vName || '新形态'}`,
            summary: a.summary || '',
            draft_prompt: Array.from(draft).slice(0, 1000).join(''),
            instruction: instr,
            execution_mode: execMode,
            provider_code: providerCode,
            model_code: modelCode,
          });
          if (!dialog.isConnected) return;
          if (out?.prompt && promptEl) {
            promptEl.value = out.prompt.slice(0, 600);
            if (aiStatusEl) aiStatusEl.textContent = `已由 ${out.provider} / ${out.model} 补全，可继续微调后保存。`;
          }
          return;
        }
        const sub = await api.assetGenerationSubmit(store.currentId, {
          operation,
          target_asset_id: a.id,
          text_mode: 'expand',
          target_field: 'consistency_prompt',
          // 已保存的资产由队列读取基础设定，本次形态要求通过 instruction 传递。
          instruction: `${instr}\n${variantDraft}`,
          execution_mode: execMode,
          provider_code: providerCode,
          model_code: modelCode,
          user_confirmed_cloud: execMode === 'cloud',
          idempotency_key: `ad-qv-ai-${a.id}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        });
        if (!dialog.isConnected) return;
        if (aiStatusEl) aiStatusEl.textContent = `生成中（作业 #${sub.job_id}）…`;
        for (let i = 0; i < 60; i += 1) {
          await new Promise((r) => setTimeout(r, 1200));
          if (!dialog.isConnected) return;
          const res = await api.assetGeneration(store.currentId, sub.job_id);
          if (!dialog.isConnected) return;
          if (res.status === 'succeeded') {
            const raw = String(res.fields?.consistency_prompt || res.raw || '').trim();
            const cleaned = raw
              .replace(/^```[\w-]*\n([\s\S]*?)\n```$/m, '$1')
              .replace(/^#{1,6}\s*一致性提示词[^\n]*\n+/m, '')
              .trim();
            if (cleaned && promptEl) {
              promptEl.value = cleaned.slice(0, 600);
              if (aiStatusEl) aiStatusEl.textContent = `已由 ${providerCode} / ${modelCode} 补全，可继续微调后保存。`;
            } else if (aiStatusEl) {
              aiStatusEl.textContent = res.note || '生成完成但结果为空，请调整关键词重试。';
            }
            return;
          }
          if (res.status === 'failed' || res.status === 'cancelled' || res.status === 'needs_attention') {
            if (aiStatusEl) aiStatusEl.textContent = `补全失败：${res.error_message || res.note || res.status_label}`;
            return;
          }
        }
        if (aiStatusEl) aiStatusEl.textContent = '等待超时，请稍后到生成中心查看。';
      } catch (err) {
        if (aiStatusEl && dialog.isConnected) aiStatusEl.textContent = `提交失败：${err.message || err}`;
      } finally {
        if (aiBtnEl.isConnected) aiBtnEl.disabled = false;
      }
    });
    saveEl?.addEventListener('click', async () => {
      const name = nameEl?.value.trim() || '';
      if (!name) { nameEl?.focus(); return; }
      const chosenKeys = a.kind === 'character'
        ? VARIANT_CHANGE_DIMS
          .filter((d) => dialog.querySelector(`[data-qv-dim="${d.key}"]`)?.checked)
          .map((d) => d.key)
        : [];
      const saved = await run('新建形态', () => api.createAssetVariant(a.id, {
        variant_type: inferVariantType(),
        name,
        prompt: promptEl?.value.trim() || '',
        change_dims: chosenKeys,
      }), { btn: saveEl });
      if (!saved) return;
      if (saved.id && chosenKeys.length) saveVariantDims(saved.id, chosenKeys);
      dialog.close();
      nextSection = 'profile';
      refresh();
    });
  });

  root.querySelectorAll('[data-gen-variant]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const vid = Number(btn.dataset.genVariant);
      const v = (cache.variants || []).find((x) => x.id === vid);
      const imgOpts = cache.imageOptions || [];
      if (!v || !imgOpts.length) {
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '请先在模型中心配置生图模型。', kind: 'err' } }));
        return;
      }
      const curKind = currentKind();
      const primarySlots = curKind === 'scene'
        ? ['全景定调', '机位结构']
        : (curKind === 'prop' ? ['正面全貌', '比例对照'] : ['封面定妆', '面部特写']);
      const refPath = primarySlots
        .map((slot) => (a.ref_images || []).find((p) => a.image_purposes?.[p] === slot))
        .find(Boolean)
        || a.cover_path || (a.ref_images || [])[0] || '';
      if (!refPath) {
        const missingMsg = curKind === 'scene'
          ? '请先为场景本体上传「全景定调」基础图作为视角参考底图。'
          : (curKind === 'prop'
            ? '请先为道具本体上传「正面全貌」作为形态参考底图。'
            : '请先为角色本体上传「封面定妆」或「面部特写」作为锁脸参考底图。');
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: missingMsg, kind: 'err' } }));
        return;
      }
      const refLabel = a.image_purposes?.[refPath] || '当前主图';
      const currentTvVal = root.querySelector('#ad-tv-model')?.value || '';
      const defaultOpt = imgOpts.find((o) => `${o.backend}|${o.provider}|${o.model}` === currentTvVal)
        || imgOpts.find((o) => o.backend === 'cloud') || imgOpts[0];
      const optHtml = imgOpts.map((o) => {
        const val = `${o.backend}|${o.provider}|${o.model}`;
        const tag = o.backend === 'cloud' ? '云端' : '本地';
        const sel = defaultOpt && o === defaultOpt ? ' selected' : '';
        return `<option value="${escapeHtml(val)}"${sel}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}</option>`;
      }).join('');
      const genderCorp = [a.name, a.summary, a.consistency_prompt].filter(Boolean).join(' ');
      const isFemale = /(女性|女子|女修|少女|成年女|青年女|御姐|萝莉|淑女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderCorp)
        && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderCorp);
      const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderCorp);
      const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
      const variantDesc = v.prompt?.trim();
      const savedDims = readVariantDims(v);
      const buildCurPrompt = (dims) => (curKind === 'character'
        ? buildVariantLockPrompt(dims, genderWord, variantDesc || v.name)
        : (curKind === 'scene'
          ? [
            `Apply the requested scene edit "${v.name}" to the reference image.`,
            variantDesc,
            'Preserve the architecture, terrain, spatial layout, landmarks, and art style. Keep the reference camera and framing unless the requested edit specifies a new viewpoint. Keep the environment uninhabited.',
          ].filter(Boolean).join('\n')
          : `Keep the exact same prop object, materials, silhouette, colors, and markings from the reference prop image (isolated still life object); render the "${v.name}" form: ${variantDesc || v.name}`));
      const defaultPrompt = buildCurPrompt(savedDims);
      const gvTitle = curKind === 'scene'
        ? `为视角「${v.name}」生成场景图`
        : (curKind === 'prop' ? `为形态「${v.name}」生成道具图` : `为形态「${v.name}」保脸生图`);
      const gvHint = curKind === 'scene'
        ? `参考基础图：<b>${escapeHtml(refLabel)}</b>（将保持原场景建筑、地标与材质一致，出图后直接存入当前视角）。`
        : (curKind === 'prop'
          ? `参考基础图：<b>${escapeHtml(refLabel)}</b>（将保持道具主体造型与材质一致，出图后直接存入当前形态）。`
          : `锁脸参考底图：<b>${escapeHtml(refLabel)}</b>（未勾选的部位将严格锁定与底图一致，出图后直接存入当前形态）。`);
      const gvPromptLabel = curKind === 'scene'
        ? '视角生图提示词（提交前可微调）'
        : (curKind === 'prop' ? '形态生图提示词（提交前可微调）' : '保脸换装提示词（提交前可微调）');
      const initInstHtml = tvInstSel?.innerHTML || '<option value="">默认启用实例</option>';
      const initCkptHtml = tvCkptSel?.innerHTML || '<option value="">自动匹配（探测中…）</option>';
      const initLoraVal = (tvLoraSel?.value === '__unused__' ? tvLoraSel?.dataset.lastComfyValue : tvLoraSel?.value) ?? 'auto';
      const dialog = referenceDialog(gvTitle, `
        <p class="hint">${gvHint}</p>
        ${curKind === 'character' ? `
          <div style="display:grid;gap:6px">
            <span style="font-size:12px;color:var(--ink-2)">重点变化部位（已同步形态预设，仅临时微调时改勾并自动保存）</span>
            ${renderVariantDimChecks(savedDims, 'data-gv-dim')}
          </div>` : ''}
        <label style="display:grid;gap:5px">生图模型 <select class="ctl" data-gv-model>${optHtml}</select></label>
        ${renderDialogComfyFields('gv', initInstHtml, initCkptHtml, initLoraVal)}
        <label style="display:grid;gap:5px">${gvPromptLabel} <textarea class="ctl" rows="4" data-gv-prompt>${escapeHtml(defaultPrompt)}</textarea></label>
        <p class="hint" data-gv-estimate></p>
        <div class="row" style="justify-content:flex-end;gap:8px">
          <button class="btn" type="button" data-gv-cancel>取消</button>
          <button class="btn primary" type="button" data-gv-submit>提交生成并归档到该${curKind === 'scene' ? '视角' : '形态'}</button>
        </div>`);
      const modelSel = dialog.querySelector('[data-gv-model]');
      if (modelSel && imgOpts.length) {
        attachEngineFilter(modelSel, imgOpts, {
          storageKey: 'asset_detail_image',
          healthLabel: HEALTH_LABEL,
          engineAriaLabel: '形态生图引擎',
          requireRefImage: true,
        });
      }
      const {
        instSel: gvInstSel, ckptSel: gvCkptSel, loraSel: gvLoraSel, syncComfy: syncGvComfy,
      } = mountDialogComfyController(dialog, 'gv', modelSel);
      const promptEl = dialog.querySelector('[data-gv-prompt]');
      dialog.querySelectorAll('[data-gv-dim]').forEach((cb) => {
        cb.addEventListener('change', () => {
          const curDims = new Set(VARIANT_CHANGE_DIMS
            .filter((d) => dialog.querySelector(`[data-gv-dim="${d.key}"]`)?.checked)
            .map((d) => d.key));
          const dimList = [...curDims];
          saveVariantDims(v.id, curDims);
          v.change_dims = dimList;
          api.updateAssetVariant(v.id, {
            variant_type: v.variant_type,
            name: v.name,
            prompt: v.prompt || '',
            sort_order: v.sort_order ?? 0,
            change_dims: dimList,
          }).catch(() => {});
          if (promptEl) promptEl.value = buildCurPrompt(curDims);
        });
      });
      const estEl = dialog.querySelector('[data-gv-estimate]');
      const submitBtn = dialog.querySelector('[data-gv-submit]');
      const updateEstimate = () => {
        const [mode, prov, mod] = (modelSel?.value || '').split('|');
        const est = mode === 'cloud' ? estimateForImage(mode, prov, mod) : null;
        void syncGvComfy();
        if (mode !== 'cloud') estEl.textContent = '预计提交 1 条本地生图任务 · 无云端计费';
        else if (est?.unit_price_micros != null) estEl.textContent = `预计提交 1 条云端任务（${prov} / ${mod}）· 预估费用 ${formatMoney(est.unit_price_micros, est.currency)}`;
        else estEl.textContent = `预计提交 1 条云端任务（${prov} / ${mod}）· 按模型中心口径计费`;
      };
      modelSel?.addEventListener('change', updateEstimate);
      updateEstimate();
      dialog.querySelector('[data-gv-cancel]')?.addEventListener('click', () => dialog.close());
      submitBtn?.addEventListener('click', async () => {
        const picked = (modelSel?.value || '').split('|');
        const finalPrompt = promptEl?.value.trim() || defaultPrompt;
        if (picked.length !== 3 || !finalPrompt) return;
        const [execMode, providerCode, modelCode] = picked;
        const estimate = estimateForImage(execMode, providerCode, modelCode);
        const isComfy = execMode === 'local' && providerCode === 'comfyui';
        const chosenInstanceId = isComfy && (gvInstSel?.value || tvInstSel?.value)
          ? Number(gvInstSel?.value || tvInstSel?.value)
          : null;
        const chosenCheckpoint = isComfy
          ? resolveSmartComfyCheckpoint((gvCkptSel && !gvCkptSel.disabled ? gvCkptSel.value : '') || (tvCkptSel && !tvCkptSel.disabled ? tvCkptSel.value : ''))
          : '';
        const rawLora = isComfy
          ? (gvLoraSel ? gvLoraSel.value : (tvLoraSel && !tvLoraSel.disabled ? tvLoraSel.value : ''))
          : '';
        const tvStyle = store.current?.art_style || '2d';
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint);
        const gvSize = curKind === 'scene'
          ? { width: 1280, height: 720 }
          : (curKind === 'prop' ? { width: 1024, height: 1024 } : { width: 768, height: 1024 });
        submitBtn.disabled = true;
        submitBtn.textContent = '正在提交…';
        try {
          await enqueueTurnaround(projectId, a.id, v.id, [{
            purpose: curKind === 'scene' ? '全景定调' : (curKind === 'prop' ? '正面全貌' : '封面定妆'),
            label: v.name,
            image_prompt: finalPrompt,
            execution_mode: execMode,
            provider_code: providerCode,
            model_code: modelCode,
            ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
            params: {
              image: refPath,
              ...gvSize,
              ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
              ...(chosenLora ? { lora: chosenLora, lora_strength: 0.55 } : {}),
            },
            estimate,
            user_confirmed_cloud: execMode === 'cloud',
          }]);
          dialog.close();
          pendingTurnaroundNotice = null;
          nextSection = 'profile';
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: {
              text: curKind === 'scene'
                ? `已提交视角「${v.name}」生图任务，完成后将自动归档到该视角`
                : (curKind === 'prop'
                  ? `已提交形态「${v.name}」道具生图任务，完成后将自动归档到该形态`
                  : `已提交形态「${v.name}」保脸生图任务，完成后将自动归档到该形态`),
              kind: 'ok',
            },
          }));
          openDetail('assets', a.id);
        } catch (err) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `提交失败：${err.message || err}`, kind: 'err' },
          }));
        } finally {
          if (submitBtn.isConnected) {
            submitBtn.disabled = false;
            submitBtn.textContent = `提交生成并归档到该${curKind === 'scene' ? '视角' : '形态'}`;
          }
        }
      });
    });
  });

  root.querySelectorAll('[data-del-variant]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const variant = cache.variants.find((item) => item.id === Number(btn.dataset.delVariant));
      if (!variant) return;
      const deleted = await deleteNamedVariant(variant, cache.variants, btn);
      if (!deleted) return;
      const remaining = pendingTurnaroundJobs.filter((job) => job.variantId !== variant.id);
      if (remaining.length !== pendingTurnaroundJobs.length) saveTurnaroundPending(remaining);
      if (btn.isConnected) {
        btn.disabled = true;
        refresh();
      }
    });
  });

  root.querySelectorAll('[data-rm-variant-img]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const vid = Number(btn.dataset.variantId);
      const path = btn.dataset.rmVariantImg;
      if (!vid || !path) return;
      const ok = await confirmDanger({
        title: '删除这张形态图片',
        body: '删除后将从当前形态图库与磁盘中移除（不影响角色本体图）。',
        okText: '确认删除',
      });
      if (!ok || !btn.isConnected) return;
      const done = await run('删除形态图片', () => api.deleteAssetVariantImage(vid, path), { btn });
      if (done !== undefined && btn.isConnected) {
        nextSection = 'profile';
        refresh();
      }
    });
  });

  const openExprGenDialog = ({ variant = null, refPath, refLabel }) => {
    const imgOpts = cache.imageOptions || [];
    if (!imgOpts.length) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '请先在模型中心配置生图模型。', kind: 'err' } }));
      return;
    }
    const optHtml = imgOpts.map((o) => {
      const val = `${o.backend}|${o.provider}|${o.model}`;
      const tag = o.backend === 'cloud' ? '云端' : '本地';
      return `<option value="${escapeHtml(val)}">${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}</option>`;
    }).join('');
    const exprChecksHtml = EXPRESSION_PRESETS.map((item) => `
      <label class="chk" style="min-width:140px">
        <input type="checkbox" data-expr-key="${item.key}" checked>
        <span>${escapeHtml(item.label)}</span>
      </label>`).join('');
    const title = variant ? `为形态「${variant.name}」生成表情差分` : '云端生成角色表情差分';
    const destText = variant ? `形态「${escapeHtml(variant.name)}」图库` : '「补充参考图」';
    const initExprInstHtml = tvInstSel?.innerHTML || '<option value="">默认启用实例</option>';
    const initExprCkptHtml = tvCkptSel?.innerHTML || '<option value="">自动匹配（探测中…）</option>';
    const initExprLoraVal = (tvLoraSel?.value === '__unused__' ? tvLoraSel?.dataset.lastComfyValue : tvLoraSel?.value) ?? 'auto';
    const dialog = referenceDialog(title, `
      <p class="hint">参考底图：<b>${escapeHtml(refLabel)}</b>（自动锁定脸型五官、发饰与领口服装不变，生成 1:1 高清表情特写并归档到${destText}）。</p>
      <label style="display:grid;gap:5px">生图模型 <select class="ctl" data-expr-model>${optHtml}</select></label>
      ${renderDialogComfyFields('expr', initExprInstHtml, initExprCkptHtml, initExprLoraVal)}
      <div>
        <span style="display:block;font-size:12px;color:var(--ink-2);margin-bottom:6px">选择要生成的表情（已默认全选，可取消勾选以节省费用）</span>
        <div style="display:flex;flex-wrap:wrap;gap:8px 14px">${exprChecksHtml}</div>
      </div>
      <div style="display:grid;gap:6px">
        <span style="font-size:12px;color:var(--ink-2)">表情差分提示词（随上方勾选实时更新，可直接复制给 GPT 等外部生图）</span>
        <textarea class="ctl" rows="5" readonly data-expr-prompt-preview></textarea>
        <div class="row" style="justify-content:flex-start">
          <button class="btn sm" type="button" data-expr-copy>📋 复制提示词</button>
        </div>
      </div>
      <p class="hint" data-expr-estimate></p>
      <div class="row" style="justify-content:flex-end;gap:8px">
        <button class="btn" type="button" data-expr-cancel>取消</button>
        <button class="btn primary" type="button" data-expr-submit>提交生成队列</button>
      </div>`);
    const modelSel = dialog.querySelector('[data-expr-model]');
    if (modelSel && imgOpts.length) {
      attachEngineFilter(modelSel, imgOpts, {
        storageKey: 'asset_detail_image',
        healthLabel: HEALTH_LABEL,
        engineAriaLabel: '表情差分生图引擎',
        requireRefImage: true,
      });
    }
    const {
      instSel: exprInstSel,
      ckptSel: exprCkptSel,
      loraSel: exprLoraSel,
      initInstVal: exprInitInstVal,
      initCkptVal: exprInitCkptVal,
      syncComfy: syncExprComfy,
    } = mountDialogComfyController(dialog, 'expr', modelSel, { syncTv: true });
    const estEl = dialog.querySelector('[data-expr-estimate]');
    const submitBtn = dialog.querySelector('[data-expr-submit]');
    const promptPreviewEl = dialog.querySelector('[data-expr-prompt-preview]');
    const copyBtn = dialog.querySelector('[data-expr-copy]');
    const selectedExprs = () => EXPRESSION_PRESETS.filter((item) =>
      dialog.querySelector(`[data-expr-key="${item.key}"]`)?.checked);
    const updateEstimate = () => {
      const pickedExprs = selectedExprs();
      const count = pickedExprs.length;
      if (promptPreviewEl) {
        promptPreviewEl.value = count ? buildExprCopyPrompt(pickedExprs, variant) : '';
      }
      if (copyBtn) copyBtn.disabled = !count;
      const [mode, prov, mod] = (modelSel?.value || '').split('|');
      const est = mode === 'cloud' ? estimateForImage(mode, prov, mod) : null;
      if (!count) {
        estEl.textContent = '请至少勾选 1 种表情。';
        submitBtn.disabled = true;
        return;
      }
      submitBtn.disabled = false;
      if (mode !== 'cloud') {
        estEl.textContent = `预计提交 ${count} 条本地生图任务 · 无云端计费`;
      } else if (est?.unit_price_micros != null) {
        estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 预估费用 ${formatMoney(est.unit_price_micros * count, est.currency)}`;
      } else {
        estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 按模型中心口径计费`;
      }
    };
    copyBtn?.addEventListener('click', async () => {
      const text = promptPreviewEl?.value || '';
      if (!text) return;
      try {
        await copyToClipboard(text);
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `已复制 ${selectedExprs().length} 种表情差分提示词（建议附上面部特写/定妆图发给外部生图）`, kind: 'ok' },
        }));
      } catch (err) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `复制失败：${err.message || err}`, kind: 'err' },
        }));
      }
    });
    modelSel?.addEventListener('change', () => {
      updateEstimate();
      void syncExprComfy();
    });
    dialog.querySelectorAll('[data-expr-key]').forEach((cb) => cb.addEventListener('change', updateEstimate));
    updateEstimate();
    void syncExprComfy();
    dialog.querySelector('[data-expr-cancel]')?.addEventListener('click', () => dialog.close());
    submitBtn?.addEventListener('click', async () => {
      const picked = (modelSel?.value || '').split('|');
      const items = selectedExprs();
      if (picked.length !== 3 || !items.length) return;
      const [execMode, providerCode, modelCode] = picked;
      const estimate = estimateForImage(execMode, providerCode, modelCode);
      const isComfy = execMode === 'local' && providerCode === 'comfyui';
      const rawInstId = isComfy ? (exprInstSel?.value || exprInitInstVal) : '';
      const chosenInstanceId = rawInstId && rawInstId !== '__unused__' ? Number(rawInstId) : null;
      const chosenCheckpoint = isComfy
        ? resolveSmartComfyCheckpoint((exprCkptSel && !exprCkptSel.disabled ? exprCkptSel.value : '') || exprInitCkptVal)
        : '';
      const rawLora = isComfy
        ? (exprLoraSel ? exprLoraSel.value : (tvLoraSel && !tvLoraSel.disabled ? tvLoraSel.value : ''))
        : '';
      const tvStyle = store.current?.art_style || '2d';
      const chosenLora = resolveComfyAutoLora(rawLora, {
        kind: 'character',
        artStyle: tvStyle,
        checkpoint: chosenCheckpoint,
        installedLoras: allComfyLoras(checkpointData),
        lorasProbed: Boolean(checkpointData?.ok && checkpointData?.loras_probed),
      });
      submitBtn.disabled = true;
      submitBtn.textContent = '正在提交…';
      try {
        const genderCorp = [
          root.querySelector('#ad-name')?.value,
          root.querySelector('#ad-summary')?.value,
          root.querySelector('#ad-prompt')?.value,
          a.name, a.summary, a.consistency_prompt, variant?.prompt || '',
        ].filter(Boolean).join(' ');
        const isFemale = /(女性|女子|女修|少女|成年女|青年女|御姐|萝莉|淑女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderCorp)
          && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderCorp);
        const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderCorp);
        const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
        const steps = items.map((expr) => {
          const purpose = `表情·${expr.label}`;
          const promptText = `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (1:1 square frame, generous white headroom above top of hair and hairpin so the crown is never cropped, clean solid white background, NO text or grid) showing expression: ${expr.en}`;
          return {
              purpose,
              label: variant ? `${variant.name}·${expr.label}` : expr.label,
              image_prompt: promptText,
              execution_mode: execMode,
              provider_code: providerCode,
              model_code: modelCode,
              ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
              params: {
                image: refPath,
                width: 1024,
                height: 1024,
                ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
                ...(chosenLora ? { lora: chosenLora, lora_strength: 0.55 } : {}),
              },
              estimate,
              user_confirmed_cloud: execMode === 'cloud',
          };
        });
        await enqueueTurnaround(projectId, a.id, variant?.id ?? null, steps);
        dialog.close();
        if (variant) nextSection = 'profile';
        pendingTurnaroundNotice = null;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: {
            text: `已提交 ${steps.length} 张表情差分生成任务，完成后将自动归档`,
            kind: 'ok',
          },
        }));
        openDetail('assets', a.id);
      } catch (err) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `表情差分提交失败：${err.message || err}`, kind: 'err' },
        }));
      } finally {
        if (submitBtn.isConnected) {
          submitBtn.disabled = false;
          submitBtn.textContent = '提交生成队列';
        }
      }
    });
  };

  root.querySelector('[data-gen-exprs]')?.addEventListener('click', () => {
    const refPath = (a.ref_images || []).find((p) => a.image_purposes?.[p] === '面部特写')
      || (a.ref_images || []).find((p) => a.image_purposes?.[p] === '封面定妆')
      || a.cover_path || (a.ref_images || [])[0] || '';
    if (!refPath) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '请先上传至少一张面部特写或封面定妆图作为参考底图。', kind: 'err' } }));
      return;
    }
    openExprGenDialog({ variant: null, refPath, refLabel: a.image_purposes?.[refPath] || '当前主图' });
  });

  root.querySelectorAll('[data-gen-variant-exprs]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const vid = Number(btn.dataset.genVariantExprs);
      const v = (cache.variants || []).find((x) => x.id === vid);
      if (!v) return;
      const refPath = (v.ref_images || []).find((p) => v.image_purposes?.[p] === '面部特写')
        || (v.ref_images || []).find((p) => v.image_purposes?.[p] === '封面定妆')
        || (v.ref_images || [])[0] || '';
      if (!refPath) return;
      openExprGenDialog({ variant: v, refPath, refLabel: v.image_purposes?.[refPath] || `${v.name} 首图` });
    });
  });

  root.querySelectorAll('[data-gen-variant-views]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const vid = Number(btn.dataset.genVariantViews);
      const v = (cache.variants || []).find((x) => x.id === vid);
      const imgOpts = cache.imageOptions || [];
      if (!v || !imgOpts.length) {
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '请先在模型中心配置生图模型。', kind: 'err' } }));
        return;
      }
      const curKind = currentKind();
      const primaryViewSlot = curKind === 'scene' ? '全景定调' : (curKind === 'prop' ? '正面全貌' : '封面定妆');
      const refPath = (v.ref_images || []).find((p) => v.image_purposes?.[p] === primaryViewSlot)
        || (v.ref_images || [])[0] || '';
      if (!refPath) return;
      const refLabel = v.image_purposes?.[refPath] || `${v.name} 首图`;
      const genderCorp = [a.name, a.summary, a.consistency_prompt, v.prompt || ''].filter(Boolean).join(' ');
      const isFemale = /(女性|女子|女修|少女|成年女|青年女|御姐|萝莉|淑女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderCorp)
        && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderCorp);
      const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderCorp);
      const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
      const viewDesc = (v.prompt || v.name).trim();
      const isAerialVariant = /(俯瞰|鸟瞰|航拍|high-angle|aerial|top-down|bird)/i.test(`${v.name} ${viewDesc}`);
      const viewSpecs = curKind === 'scene'
        ? [
          {
            key: 'layout', purpose: '机位结构', label: '机位结构', width: 1280, height: 720,
            prompt: isAerialVariant
              ? `Dramatically change camera height and framing while preserving the exact same architecture, landmarks, and materials of "${a.name}" from the reference scene image (quiet uninhabited environment): descend from the aerial viewpoint to a ground-level 45-degree oblique low angle standing right before the main stone gate/entrance, looking forward and slightly upward through the space`
              : `Change the camera perspective dramatically while preserving the exact same architecture, materials, and landmarks of "${a.name}" from the reference scene image (quiet uninhabited environment): move the camera forward into the space and shoot from a distinct 45-degree oblique low angle looking upward`,
          },
          {
            key: 'lighting', purpose: '光影时段', label: '光影时段', width: 1280, height: 720,
            prompt: `Relight the exact same architecture, framing, and environment of "${a.name}" from the reference scene image into a balanced golden twilight / dusk atmosphere with warm low-angle sunlight, cool blue-slate shadow fill, subtle atmospheric haze, and natural filmic color balance (avoid oversaturated orange or red color cast; quiet uninhabited environment)`,
          },
          {
            key: 'detail', purpose: '材质细节', label: '材质细节', width: 1024, height: 1024,
            prompt: `Zoom in tightly for a macro close-up still-life detail shot focusing strictly on the architectural surface textures, stone, wood, and metal craftsmanship from the reference scene image of "${a.name}" (shallow depth of field, tight framing, quiet uninhabited environment)`,
          },
        ]
        : (curKind === 'prop'
          ? [
            {
              key: 'multi', purpose: '比例对照', label: '比例对照', width: 1024, height: 768,
              prompt: `Change layout from the single angled view in the reference prop image into a 3-view orthographic turnaround sheet for "${v.name}" (isolated still life object, NO single-object copy): arrange [1] LEFT straight-on front view, [2] CENTER strict side profile view, and [3] RIGHT straight-on back view side by side with a clean minimal scale bar on a pure solid white background, preserving the exact prop materials and markings`,
            },
            {
              key: 'detail', purpose: '材质细节', label: '材质细节', width: 1024, height: 1024,
              prompt: PROP_FOLLOWUP_PROMPTS['材质细节'],
            },
            {
              key: 'state', purpose: PROP_USE_STATE_SLOT.key, label: PROP_USE_STATE_SLOT.label, width: 1024, height: 1024,
              prompt: buildPropUseStatePrompt(a, v),
            },
          ]
          : [
            {
              key: 'turnaround', purpose: '三视图', label: '三视图（正/侧/背）', width: 1536, height: 864,
              prompt: `Keep the exact same East Asian ${genderWord}character, outfit, hair, and accessories from the reference image; generate an eye-level orthographic 3-view turnaround sheet with STRICTLY THREE (3) full-body figures ONLY (exact count = 3 figures side by side with generous spacing, NEVER draw 4 figures, NEVER draw both left and right side profiles): [1] LEFT: straight-on front view facing camera; [2] CENTER: one single strict 90-degree side profile view facing right (body, nose, chest, and toes pointing strictly right, only one eye and one ear visible); [3] RIGHT: straight-on back view facing away with back of head visible; clean solid white background, do not use high-angle view`,
            },
            {
              key: 'closeup', purpose: '面部特写', label: '面部特写', width: 1024, height: 1024,
              prompt: `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (framed tightly from upper chest/collarbone up with generous white headroom above top of hair and hairpin so the crown is never cropped; do NOT show waist, belt, skirt, or hands; strictly 1 person, NOT multiple views) facing viewer on a clean solid white background`,
            },
            {
              key: 'back', purpose: '背面细节', label: '背面细节', width: 768, height: 1024,
              prompt: `Keep the exact same ${genderWord}character, hair color, outfit, and accessories from the reference image; generate ONLY ONE single full-body figure (strictly 1 person, NOT multiple copies, NOT a grid) strictly from behind, facing away from viewer, back of head visible, no face visible, arms naturally at sides with back of hands facing viewer and thumbs pointing inward toward thighs, heels and back of robe visible, clean solid white background`,
            },
          ]);
      const optHtml = imgOpts.map((o) => {
        const val = `${o.backend}|${o.provider}|${o.model}`;
        const tag = o.backend === 'cloud' ? '云端' : '本地';
        return `<option value="${escapeHtml(val)}">${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}</option>`;
      }).join('');
      const checksHtml = viewSpecs.map((sp) => `
        <label class="chk" style="min-width:140px">
          <input type="checkbox" data-vv-key="${sp.key}"${sp.purpose === PROP_USE_STATE_SLOT.key ? '' : ' checked'}>
          <span>${escapeHtml(sp.label)}</span>
        </label>`).join('');
      const initInstHtml = tvInstSel?.innerHTML || '<option value="">默认启用实例</option>';
      const initCkptHtml = tvCkptSel?.innerHTML || '<option value="">自动匹配（探测中…）</option>';
      const initLoraVal = (tvLoraSel?.value === '__unused__' ? tvLoraSel?.dataset.lastComfyValue : tvLoraSel?.value) ?? 'auto';
      const dialog = referenceDialog(curKind === 'scene' ? `为视角「${v.name}」补全多视角` : `为形态「${v.name}」补全视角`, `
        <p class="hint">参考底图：<b>${escapeHtml(refLabel)}</b>（${curKind === 'scene' ? '按当前视角首图补全机位/光影/材质并直接归档到该视角图库' : '按当前形态定妆图生成多视角并直接归档到该形态图库'}）。</p>
        <label style="display:grid;gap:5px">生图模型 <select class="ctl" data-vv-model>${optHtml}</select></label>
        ${renderDialogComfyFields('vv', initInstHtml, initCkptHtml, initLoraVal)}
        <div>
          <span style="display:block;font-size:12px;color:var(--ink-2);margin-bottom:6px">选择要补全的视角</span>
          <div style="display:flex;flex-wrap:wrap;gap:8px 14px">${checksHtml}</div>
        </div>
        <p class="hint" data-vv-estimate></p>
        <div class="row" style="justify-content:flex-end;gap:8px">
          <button class="btn" type="button" data-vv-cancel>取消</button>
          <button class="btn primary" type="button" data-vv-submit>提交生成队列</button>
        </div>`);
      const modelSel = dialog.querySelector('[data-vv-model]');
      if (modelSel && imgOpts.length) {
        attachEngineFilter(modelSel, imgOpts, {
          storageKey: 'asset_detail_image',
          healthLabel: HEALTH_LABEL,
          engineAriaLabel: '形态视角生图引擎',
          requireRefImage: true,
        });
      }
      const {
        instSel: vvInstSel, ckptSel: vvCkptSel, loraSel: vvLoraSel,
        initInstVal: initVvInstVal, initCkptVal: initVvCkptVal, syncComfy: syncVvComfy,
      } = mountDialogComfyController(dialog, 'vv', modelSel);
      const estEl = dialog.querySelector('[data-vv-estimate]');
      const submitBtn = dialog.querySelector('[data-vv-submit]');
      const selectedViews = () => viewSpecs.filter((sp) => dialog.querySelector(`[data-vv-key="${sp.key}"]`)?.checked);
      const updateEstimate = () => {
        const count = selectedViews().length;
        const [mode, prov, mod] = (modelSel?.value || '').split('|');
        const est = mode === 'cloud' ? estimateForImage(mode, prov, mod) : null;
        void syncVvComfy();
        if (!count) {
          estEl.textContent = '请至少勾选 1 个视角。';
          submitBtn.disabled = true;
          return;
        }
        submitBtn.disabled = false;
        if (mode !== 'cloud') estEl.textContent = `预计提交 ${count} 条本地生图任务 · 无云端计费`;
        else if (est?.unit_price_micros != null) estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 预估费用 ${formatMoney(est.unit_price_micros * count, est.currency)}`;
        else estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 按模型中心口径计费`;
      };
      modelSel?.addEventListener('change', updateEstimate);
      dialog.querySelectorAll('[data-vv-key]').forEach((cb) => cb.addEventListener('change', updateEstimate));
      updateEstimate();
      dialog.querySelector('[data-vv-cancel]')?.addEventListener('click', () => dialog.close());
      submitBtn?.addEventListener('click', async () => {
        const picked = (modelSel?.value || '').split('|');
        const items = selectedViews();
        if (picked.length !== 3 || !items.length) return;
        const [execMode, providerCode, modelCode] = picked;
        const estimate = estimateForImage(execMode, providerCode, modelCode);
        const isComfy = execMode === 'local' && providerCode === 'comfyui';
        const rawInstId = isComfy ? (vvInstSel?.value || initVvInstVal) : '';
        const chosenInstanceId = rawInstId && rawInstId !== '__unused__' ? Number(rawInstId) : null;
        const chosenCheckpoint = isComfy
          ? resolveSmartComfyCheckpoint((vvCkptSel && !vvCkptSel.disabled ? vvCkptSel.value : '') || initVvCkptVal)
          : '';
        const rawLora = isComfy
          ? (vvLoraSel ? vvLoraSel.value : (tvLoraSel && !tvLoraSel.disabled ? tvLoraSel.value : ''))
          : '';
        const tvStyle = store.current?.art_style || '2d';
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint);
        submitBtn.disabled = true;
        submitBtn.textContent = '正在提交…';
        try {
          const steps = items.map((sp) => ({
              purpose: sp.purpose,
              label: `${v.name}·${sp.label}`,
              image_prompt: sp.prompt,
              execution_mode: execMode,
              provider_code: providerCode,
              model_code: modelCode,
              ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
              params: {
                image: refPath,
                width: sp.width,
                height: sp.height,
                ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
                ...(chosenLora ? { lora: chosenLora, lora_strength: 0.55 } : {}),
              },
              estimate,
              user_confirmed_cloud: execMode === 'cloud',
          }));
          await enqueueTurnaround(projectId, a.id, v.id, steps);
          dialog.close();
          pendingTurnaroundNotice = null;
          nextSection = 'profile';
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `已提交 ${steps.length} 张形态视角任务，完成后将自动归档`, kind: 'ok' },
          }));
          openDetail('assets', a.id);
        } catch (err) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `提交失败：${err.message || err}`, kind: 'err' },
          }));
        } finally {
          if (submitBtn.isConnected) {
            submitBtn.disabled = false;
            submitBtn.textContent = '提交生成队列';
          }
        }
      });
    });
  });

  root.querySelector('[data-complete-from-cover]')?.addEventListener('click', async (ev) => {
    if (savingAsset) return;
    const btn = ev.currentTarget;
    const curKind = currentKind();
    if (!isNew && curKind !== a.kind) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '资产类型已变更，请先点击「保存」后再按主图补全设定图。', kind: 'err' } }));
      return;
    }
    const coverMeta = completeCoverMeta(curKind);
    const pickCoverPath = (assetObj) => (assetObj?.ref_images || []).find(
      (p) => String(assetObj.image_purposes?.[p] || '').trim() === coverMeta.primaryPurpose,
    ) || assetObj?.cover_path || (assetObj?.ref_images || [])[0] || '';
    const preCheckPath = !isNew ? pickCoverPath(a) : '';
    if (!isNew) {
      if (!preCheckPath) {
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: coverMeta.emptyErr, kind: 'err' } }));
        return;
      }
    } else if (!pendingImages.length) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: coverMeta.newEmptyErr, kind: 'err' } }));
      return;
    }
    const imgOpts = cache.imageOptions || [];
    const tvSel = root.querySelector('#ad-tv-model');
    const rawPick = tvSel?.value || (imgOpts[0]
      ? `${imgOpts[0].backend}|${imgOpts[0].provider}|${imgOpts[0].model}` : '');
    if (!imgOpts.length && (!rawPick || rawPick.split('|').length !== 3)) {
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '请在模型中心配置生图模型。', kind: 'err' } }));
      return;
    }
    let payload = null;
    if (isNew) {
      payload = buildAssetPayload();
      if (!payload) return;
    }
    const coreText = payload ? `${payload.consistency_prompt || ''} ${payload.summary || ''}` : `${a.consistency_prompt || ''} ${a.summary || ''}`;
    const tvStyle = store.current?.art_style || '2d';
    const genreKey = store.current?.genre_style || 'anime_fantasy';
    const wantsYouth = genreKey === 'cute_comedy' || /(幼年|童年|萝莉|正太|Q版|chibi)/i.test(coreText);
    const isFemale = /(女性|女子|女修|少女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(coreText)
      && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(coreText);
    const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(coreText);
    const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
    const genderPronoun = isMale ? 'his' : (isFemale ? 'her' : 'their');
    const isNon2D = tvStyle === '25d' || tvStyle === '3d';
    const negGender = isMale ? ', 1girl, female, woman, girl, breasts, skirt, lipstick' : (isFemale ? ', 1boy, male, man, beard' : '');
    const negAntiChibi = isNon2D && !wantsYouth ? ', chibi, loli, shota, child, 2d, cel-shaded, lineart' : '';
    const isAncient = genreKey === 'xianxia' || genreKey === 'guofeng_wuxia';
    const negModernFootwear = isAncient
      ? ', striped socks, socks, stockings, modern shoes, leather shoes, oxfords, sneakers, sandals, flip-flops, bare feet, cropped pants, shorts, capri pants, exposed ankles, modern clothing'
      : '';
    const ancientLowerEn = isAncient
      ? ', wearing floor-length flowing traditional Chinese hanfu robes extending down to the ankles and traditional Chinese cloth boots matching the upper outfit'
      : '';
    const negCommon = `lowres, bad anatomy, bad hands, worst quality, low quality, jpeg artifacts, watermark, text${negAntiChibi}${negGender}${negModernFootwear}`;
    const negSingle = `${negCommon}, multiple views, character sheet, grid, collage, high angle, top-down view`;
    const negThreeView = `${negCommon}, (four views, 4 views, four figures, duplicate view, 2 front views:1.4), high angle, top-down view`;
    const negBackOnly = `${negSingle}, face, eyes, nose, mouth, smile, looking at viewer, over shoulder, profile, side view, palms facing viewer`;
    const sceneNegCommon = 'lowres, bad anatomy, worst quality, low quality, jpeg artifacts, watermark, text, people, character, person, human, crowd, split screen, collage, grid';
    const propNegCommon = 'lowres, bad anatomy, worst quality, low quality, jpeg artifacts, watermark, text, person, character, hands, fingers, holding, human';
    const tplOpt = (tvTplSel?.value && cache.imageTemplates?.length)
      ? cache.imageTemplates.find((t) => String(t.id) === String(tvTplSel.value)) : null;
    const tplParams = (tplOpt && typeof tplOpt.params === 'object' && tplOpt.params) ? tplOpt.params : {};

    const buildViewSpecs = (ck, useMflux) => {
      const sceneWideParams = useMflux
        ? { width: 1024, height: 576 }
        : { width: 1280, height: 720, ...(ck === 'comfyui' ? { negative_prompt: sceneNegCommon } : {}) };
      const sceneSqParams = useMflux
        ? { width: 768, height: 768 }
        : { width: 1024, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: sceneNegCommon } : {}) };
      const propSqParams = useMflux
        ? { width: 768, height: 768 }
        : { width: 1024, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: propNegCommon } : {}) };
      const propRatioParams = useMflux
        ? { width: 768, height: 576 }
        : { width: 1024, height: 768, ...(ck === 'comfyui' ? { negative_prompt: propNegCommon } : {}) };
      const sceneLayoutParams = useMflux
        ? { width: 1024, height: 576 }
        : { width: 1280, height: 720, ...(ck === 'comfyui' ? { negative_prompt: `${sceneNegCommon}, eye-level view, ground-level straight-on view, identical framing, same camera angle, centered frontal gate` } : {}) };
      if (curKind === 'scene') {
        return [
          { purpose: '全景定调', label: '全景定调', prompt: SCENE_FOLLOWUP_PROMPTS['全景定调'], params: sceneWideParams },
          { purpose: '机位结构', label: '机位结构', prompt: SCENE_FOLLOWUP_PROMPTS['机位结构'], params: sceneLayoutParams },
          { purpose: '光影时段', label: '光影时段', prompt: SCENE_FOLLOWUP_PROMPTS['光影时段'], params: sceneWideParams },
          { purpose: '材质细节', label: '材质细节', prompt: SCENE_FOLLOWUP_PROMPTS['材质细节'], params: sceneSqParams },
        ];
      }
      if (curKind === 'prop') {
        return [
          {
            purpose: '正面全貌', label: '正面全貌',
            prompt: 'Keep the exact same isolated prop object, shape, engravings, and materials from the reference image; centered three-quarter still-life product view on a pure solid white background',
            params: propSqParams,
          },
          {
            purpose: '比例对照', label: '比例对照',
            prompt: PROP_FOLLOWUP_PROMPTS['比例对照'],
            params: propRatioParams,
          },
          {
            purpose: '材质细节', label: '材质细节',
            prompt: PROP_FOLLOWUP_PROMPTS['材质细节'],
            params: propSqParams,
          },
          {
            purpose: PROP_USE_STATE_SLOT.key, label: PROP_USE_STATE_SLOT.label,
            prompt: buildPropUseStatePrompt(payload || a),
            params: propSqParams,
          },
        ];
      }
      return [
        {
          purpose: '封面定妆', label: '封面定妆',
          prompt: `Keep the exact same East Asian ${genderWord}character, face, hair, hairpin, outfit fabric, and accessories from the reference image; generate STRICTLY ONE single full-body figure centered facing viewer (exact count = 1 person ONLY, NOT two figures, NO duplicate, NO back view, NO side view, NO split screen); show ${genderPronoun} head-to-toe full body front view standing straight facing viewer${ancientLowerEn}, traditional boots clearly visible, clean solid white background`,
          params: useMflux ? { width: 576, height: 768 } : { width: 768, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: `${negSingle}, cropped, half-body, waist-up, thigh-up` } : {}) },
        },
        {
          purpose: '三视图', label: '三视图',
          prompt: `Keep the exact same East Asian ${genderWord}character, outfit, hair, and accessories from the reference image${ancientLowerEn}; generate a wide 16:9 horizontal eye-level orthographic 3-view turnaround sheet with STRICTLY THREE (3) full-body figures ONLY (exact count = 3 figures side by side with generous wide empty white space separating each silhouette so sleeves and robes never touch or overlap, NEVER draw 4 figures, NEVER draw both left and right side profiles): [1] LEFT: straight-on front view facing camera; [2] CENTER: one single strict 90-degree side profile view facing right (body, nose, chest, and toes pointing strictly right, only one eye and one ear visible); [3] RIGHT: straight-on back view facing away with back of head visible; clean solid white background, do not use high-angle view`,
          params: useMflux ? { width: 768, height: 512 } : { width: 1536, height: 864, ...(ck === 'comfyui' ? { negative_prompt: negThreeView } : {}) },
        },
        {
          purpose: '面部特写', label: '面部特写',
          prompt: `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (framed tightly from upper chest/collarbone up with generous white headroom above top of hair and hairpin so the crown is never cropped; do NOT show waist, belt, skirt, censer, or hands; strictly 1 person, NOT multiple views) facing viewer on a clean solid white background`,
          params: useMflux ? { width: 512, height: 512 } : { width: 768, height: 768, ...(ck === 'comfyui' ? { negative_prompt: `${negSingle}, full body` } : {}) },
        },
        {
          purpose: '背面细节', label: '背面细节',
          prompt: `Keep the exact same ${genderWord}character, hair color, outfit, and accessories from the reference image${ancientLowerEn}; generate ONLY ONE single full-body figure (strictly 1 person, NOT multiple copies, NOT a grid) strictly from behind, facing away from viewer, back of head visible, no face visible, arms naturally at sides with back of hands facing viewer and thumbs pointing inward toward thighs, heels and back of long robe visible, clean solid white background`,
          params: useMflux ? { width: 576, height: 768 } : { width: 768, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: negBackOnly } : {}) },
        },
      ];
    };

    const previewSpecs = buildViewSpecs('', false);
    const preCoverPurpose = isNew
      ? String(pendingImages.find((it) => it.slotKey === coverMeta.primaryPurpose)?.slotKey || pendingImages[0]?.slotKey || '').trim()
      : String(a.image_purposes?.[preCheckPath] || '').trim();
    const preSkippedPurpose = previewSpecs.some((s) => s.purpose === preCoverPurpose) ? preCoverPurpose : coverMeta.primaryPurpose;
    const preFollowSpecs = previewSpecs.filter((s) => s.purpose !== preSkippedPurpose);

    const optHtml = imgOpts.length
      ? imgOpts.map((o) => {
        const val = `${o.backend}|${o.provider}|${o.model}`;
        const tag = o.backend === 'cloud' ? '云端' : '本地';
        const noRef = !supportsRefImage(o);
        return `<option value="${escapeHtml(val)}"${val === rawPick && !noRef ? ' selected' : ''}${noRef ? ' disabled' : ''}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${noRef ? '（不支持参考图）' : ''}</option>`;
      }).join('')
      : `<option value="${escapeHtml(rawPick)}" selected>${escapeHtml(rawPick.replace(/\|/g, ' / '))}</option>`;
    const checksHtml = preFollowSpecs.map((sp) => `
      <label class="chk">
        <input type="checkbox" data-cc-purpose="${escapeHtml(sp.purpose)}"${sp.purpose === PROP_USE_STATE_SLOT.key ? '' : ' checked'}>
        <span>${escapeHtml(sp.label)}</span>
      </label>`).join('');
    const initInstHtml = tvInstSel?.innerHTML || '<option value="">默认启用实例</option>';
    const initCkptHtml = tvCkptSel?.innerHTML || '<option value="">自动匹配（探测中…）</option>';
    const initLoraVal = (tvLoraSel?.value === '__unused__' ? tvLoraSel?.dataset.lastComfyValue : tvLoraSel?.value) ?? 'auto';
    const dialog = referenceDialog(isNew ? coverMeta.modalNewTitle : coverMeta.modalEditTitle, `
      <p class="hint">将以当前第 1 张主图作为参考底图（可先用高质模型出首图，再选本地低成本模型补全其余设定图）。</p>
      <label style="display:grid;gap:5px">生图模型 <select class="ctl" data-cc-model>${optHtml}</select></label>
      ${renderDialogComfyFields('cc', initInstHtml, initCkptHtml, initLoraVal)}
      <div>
        <span style="display:block;font-size:12px;color:var(--ink-2);margin-bottom:6px">选择要补全的视角</span>
        <div style="display:flex;flex-wrap:wrap;gap:8px 20px">${checksHtml}</div>
      </div>
      <p class="hint" data-cc-estimate></p>
      <div class="row" style="justify-content:flex-end;gap:8px">
        <button class="btn" type="button" data-cc-cancel>取消</button>
        <button class="btn primary" type="button" data-cc-submit>${isNew ? '确认创建并提交' : '提交补全任务'}</button>
      </div>`);
    const modelSel = dialog.querySelector('[data-cc-model]');
    if (modelSel && imgOpts.length) {
      attachEngineFilter(modelSel, imgOpts, {
        storageKey: 'asset_detail_image',
        healthLabel: HEALTH_LABEL,
        engineAriaLabel: '按主图补全生图引擎',
        requireRefImage: true,
      });
      const rawOpt = imgOpts.find((o) => `${o.backend}|${o.provider}|${o.model}` === rawPick);
      if (rawPick && (!rawOpt || supportsRefImage(rawOpt)) && [...modelSel.options].some((o) => o.value === rawPick && !o.disabled)) {
        modelSel.value = rawPick;
      }
    }
    const {
      instSel: ccInstSel, ckptSel: ccCkptSel, loraSel: ccLoraSel, syncComfy: syncDialogComfy,
    } = mountDialogComfyController(dialog, 'cc', modelSel, { syncTv: true });

    const estEl = dialog.querySelector('[data-cc-estimate]');
    const submitBtn = dialog.querySelector('[data-cc-submit]');
    const selectedPurposes = () => {
      const checked = new Set(
        [...dialog.querySelectorAll('[data-cc-purpose]:checked')].map((el) => el.dataset.ccPurpose),
      );
      return preFollowSpecs.filter((sp) => checked.has(sp.purpose)).map((sp) => sp.purpose);
    };
    const updateEstimate = () => {
      const count = selectedPurposes().length;
      const selOptEl = modelSel?.selectedOptions?.[0];
      const [mode, prov, mod] = (modelSel?.value || '').split('|');
      const est = mode === 'cloud' ? estimateForImage(mode, prov, mod) : null;
      syncDialogComfy();
      if (selOptEl?.disabled) {
        estEl.textContent = '当前所选模型不支持传入参考图，请改选支持参考图的引擎（如 ComfyUI / 云端模型）。';
        submitBtn.disabled = true;
        return;
      }
      if (!count) {
        estEl.textContent = `请至少勾选 1 个${coverMeta.unitWord}。`;
        submitBtn.disabled = true;
        return;
      }
      submitBtn.disabled = false;
      if (mode !== 'cloud') estEl.textContent = `预计提交 ${count} 条本地生图任务（${prov || '本地'} / ${mod || '默认'}）· 无云端计费`;
      else if (est?.unit_price_micros != null) estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 预估费用 ${formatMoney(est.unit_price_micros * count, est.currency)}`;
      else estEl.textContent = `预计提交 ${count} 条云端任务（${prov} / ${mod}）· 按模型中心口径计费`;
    };
    modelSel?.addEventListener('change', updateEstimate);
    dialog.querySelectorAll('[data-cc-purpose]').forEach((cb) => cb.addEventListener('change', updateEstimate));
    updateEstimate();
    dialog.querySelector('[data-cc-cancel]')?.addEventListener('click', () => dialog.close());

    submitBtn?.addEventListener('click', async () => {
      if (savingAsset) return;
      const picked = (modelSel?.value || '').split('|');
      const chosenPurposes = new Set(selectedPurposes());
      if (picked.length !== 3 || !chosenPurposes.size) return;
      const [execMode, providerCode, modelCode] = picked;
      const estimate = estimateForImage(execMode, providerCode, modelCode);
      if (execMode === 'cloud') {
        const feeTip = estimate?.unit_price_micros != null
          ? `（预估费用 ${formatMoney(estimate.unit_price_micros * chosenPurposes.size, estimate.currency)}）`
          : '（按模型中心口径计费）';
        const go = await confirmDanger({
          title: `按主图补全其余 ${chosenPurposes.size} 个${coverMeta.unitWord}`,
          danger: false,
          okText: '确认提交云端生图',
          body: `<p>将提交 <b>${chosenPurposes.size} 条</b>图生图任务到云端模型 <b>${escapeHtml(providerCode)} / ${escapeHtml(modelCode)}</b>${feeTip}。</p>`,
        });
        if (!go || unmounted || !dialog.isConnected || !submitBtn.isConnected || savingAsset) return;
      }

      setSavingAsset(true);
      const oldSubmitText = submitBtn.textContent;
      const oldText = btn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = '准备中…';
      btn.disabled = true;
      btn.textContent = '准备中…';

      let targetAsset = a;
      let navigated = false;
      try {
        // 未刷新本地 ComfyUI 时自动探测一次，确保实例与权重就绪
        if (providerCode === 'comfyui' && (!checkpointData?.ok || (!ccCkptSel?.value && !tvCkptSel?.value))) {
          await syncComfyCheckpoint();
          if (!checkpointData?.ok) await syncComfyCheckpointsOnly({ force: true });
          if (unmounted || !dialog.isConnected) return;
        }
        const chosenInstanceId = providerCode === 'comfyui' && (ccInstSel?.value || tvInstSel?.value)
          ? Number(ccInstSel?.value || tvInstSel?.value)
          : null;
        const chosenCheckpoint = providerCode === 'comfyui'
          ? resolveSmartComfyCheckpoint((ccCkptSel && !ccCkptSel.disabled ? ccCkptSel.value : '') || (tvCkptSel && !tvCkptSel.disabled ? tvCkptSel.value : ''))
          : '';
        const rawLora = providerCode === 'comfyui'
          ? (ccLoraSel ? ccLoraSel.value : (tvLoraSel && !tvLoraSel.disabled ? tvLoraSel.value : ''))
          : '';
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint);

        let coverRefPath = !isNew ? pickCoverPath(a) : '';
        if (isNew) {
          const created = await createNewAsset(payload, btn);
          if (!created) return;
          const fresh = await api.asset(created.id).catch(() => created);
          targetAsset = fresh || created;
          coverRefPath = pickCoverPath(targetAsset);
        }
        if (!coverRefPath) {
          if (dialog.open) dialog.close();
          window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '未找到可用的封面参考图路径，请重新上传后再试。', kind: 'err' } }));
          if (isNew && targetAsset?.id) {
            navigated = true;
            openDetail('assets', targetAsset.id);
          }
          return;
        }

        const coverPurpose = String(targetAsset.image_purposes?.[coverRefPath] || a.image_purposes?.[coverRefPath] || '').trim();
        const allViewSpecs = buildViewSpecs(providerCode, providerCode === 'mflux');
        const skippedPurpose = allViewSpecs.some((s) => s.purpose === coverPurpose) ? coverPurpose : coverMeta.primaryPurpose;
        const followSpecs = allViewSpecs.filter((s) => s.purpose !== skippedPurpose && chosenPurposes.has(s.purpose));

        btn.textContent = '提交中…';
        submitBtn.textContent = '提交中…';
        const steps = followSpecs.map((sp) => ({
              purpose: sp.purpose,
              label: sp.label,
              image_prompt: sp.prompt,
              execution_mode: execMode,
              provider_code: providerCode,
              model_code: modelCode,
              ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
              params: (() => {
                const next = {
                  ...tplParams,
                  ...sp.params,
                  image: coverRefPath,
                  ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
                };
                if (providerCode === 'comfyui') {
                  if (chosenLora) {
                    next.lora = chosenLora;
                    next.lora_strength = 0.55;
                  } else {
                    delete next.lora;
                    delete next.lora_strength;
                  }
                }
                return next;
              })(),
              estimate,
              user_confirmed_cloud: execMode === 'cloud',
        }));
        await enqueueTurnaround(projectId, targetAsset.id, null, steps);
        if (dialog.open) dialog.close();
        window.dispatchEvent(new CustomEvent('app:toast', {
            detail: {
              text: `已按主图提交其余 ${steps.length} 个${coverMeta.unitWord}，完成后将自动填入对应槽位`,
              kind: 'ok',
            },
          }));
        if (!unmounted) {
          navigated = true;
          openDetail('assets', targetAsset.id);
        }
      } catch (err) {
        if (dialog.open) dialog.close();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `补全视角异常：${err?.message || err || '未知错误'}`, kind: 'err' },
        }));
        if (isNew && targetAsset?.id && !unmounted) {
          navigated = true;
          openDetail('assets', targetAsset.id);
        }
      } finally {
        setSavingAsset(false);
        if (!navigated && btn.isConnected) {
          btn.disabled = false;
          btn.textContent = oldText;
        }
        if (submitBtn.isConnected) {
          submitBtn.disabled = false;
          submitBtn.textContent = oldSubmitText;
        }
      }
    });
  });

  const durableWatches = [...root.querySelectorAll('[data-ad-durable-watch]')];
  if (durableWatches.length && projectId && store.can('job:read')) {
    let steps = Array.isArray(cache.steps) ? cache.steps : [];
    let stepsError = cache.stepsError || '';
    const variantNames = new Map((cache.variants || []).map((variant) => [variant.id, variant.name]));
    const labels = {
      waiting: '待提交', blocked: '等待首图重试', pending_import: '待入槽', imported: '已入槽', failed: '待处理',
      superseded: '已有更新的参考图',
    };
    const settledStep = (step) => ['imported', 'failed', 'blocked', 'superseded'].includes(step.status);
    const paintDurableSteps = () => {
      rememberTurnaroundJobLabels(steps.map((step) => ({ jobId: step.job_id, label: step.label })));
      const renderStepRow = (step, hasVariant) => {
        const vName = hasVariant && variantNames.has(step.variant_id) ? variantNames.get(step.variant_id) : '';
        const title = vName && vName !== step.label ? `${vName} · ${step.label}` : step.label;
        return `<div>${escapeHtml(title)} · ${escapeHtml(jobLabel(step.status, labels[step.status]))}
        ${step.error ? ` · ${escapeHtml(step.error)}` : ''}
        ${step.retryable && saveBtn && store.can('job:submit')
          ? `<button type="button" class="btn xs" data-retry-asset-step="${step.id}">重试这一步</button>`
          : (step.status === 'failed' && step.job_id
            ? `<button type="button" class="btn xs" data-asset-step-job="${step.job_id}">处理作业 #${step.job_id}</button>` : '')}
      </div>`;
      };
      for (const box of durableWatches) {
        const hasVariant = box.dataset.adDurableWatch === 'variant';
        const matching = steps.filter((step) => Boolean(step.variant_id) === hasVariant);
        const batchIds = [];
        for (const step of matching) {
          if (!batchIds.includes(step.batch_id)) batchIds.push(step.batch_id);
        }
        const activeBatchIds = batchIds.filter((bid) => matching.some(
          (step) => step.batch_id === bid && !['imported', 'superseded'].includes(step.status),
        ));
        const primaryBatchId = activeBatchIds[0] ?? null;
        const primarySteps = primaryBatchId == null ? [] : matching.filter((step) => step.batch_id === primaryBatchId);
        const olderActiveBatchIds = activeBatchIds.slice(1);
        const shown = primarySteps;
        box.hidden = !shown.length && !stepsError;
        box.classList.toggle('bad', Boolean(stepsError) || shown.some((step) => step.status === 'failed'));
        box.classList.toggle('info', !box.classList.contains('bad'));
        const warning = stepsError ? `<div role="status">后台进度读取失败：${escapeHtml(stepsError)}</div>` : '';
        const olderHtml = olderActiveBatchIds.length
          ? `<details style="margin-top:6px"><summary class="t-dim" style="cursor:pointer">另有 ${olderActiveBatchIds.length} 个旧批次正在后台收尾</summary>${olderActiveBatchIds.map((bid) => {
            const oldSteps = matching.filter((step) => step.batch_id === bid);
            return `<div style="margin-top:4px"><span class="t-dim">旧批次 #${bid}（已入槽 ${oldSteps.filter((step) => step.status === 'imported').length}/${oldSteps.length}）</span>${oldSteps.map((step) => renderStepRow(step, hasVariant)).join('')}</div>`;
          }).join('')}</details>`
          : '';
        const progress = shown.length ? `
          <b>${hasVariant ? '形态图' : '设定图'}后台进度（已入槽 ${shown.filter((step) => step.status === 'imported').length}/${shown.length}）</b>
          ${shown.map((step) => renderStepRow(step, hasVariant)).join('')}${olderHtml}` : '';
        box.innerHTML = warning + progress;
      }
    };
    for (const box of durableWatches) {
      box.addEventListener('click', async (event) => {
        const job = event.target.closest('[data-asset-step-job]');
        if (job) {
          gotoEntry({ module: 'generate', job_id: Number(job.dataset.assetStepJob) });
          return;
        }
        const btn = event.target.closest('[data-retry-asset-step]');
        if (!btn) return;
        const ok = await run('重试生成步骤',
          () => api.retryAssetGenerationStep(projectId, a.id, Number(btn.dataset.retryAssetStep)), { btn });
        if (ok && !unmounted) refresh();
      });
    }
    paintDurableSteps();
    if (stepsError || steps.some((step) => !settledStep(step))) {
      void (async () => {
        while (!unmounted && myMountToken === activeDetailMountToken && root.isConnected) {
          await new Promise((resolve) => setTimeout(resolve, 2200));
          if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected) return;
          if (document.hidden) continue;
          let next;
          try { next = await api.assetGenerationSteps(projectId, a.id); } catch { continue; }
          if (unmounted || !Array.isArray(next)) return;
          const imported = new Set(steps.filter((step) => step.status === 'imported').map((step) => step.id));
          if (next.some((step) => step.status === 'imported' && !imported.has(step.id))) {
            refresh();
            return;
          }
          if (stepsError || JSON.stringify(steps) !== JSON.stringify(next)) {
            steps = next;
            cache.steps = next;
            stepsError = '';
            paintDurableSteps();
          }
          if (steps.every(settledStep)) return;
        }
      })();
    }
  }

  // 兼容升级前仍保存在本机的批次，新批次由服务端推进。
  if (pendingTurnaroundJobs.some((j) => j.imported)) {
    saveTurnaroundPending(pendingTurnaroundJobs.filter((j) => !j.imported));
  }
  const activeWatchJobs = !isNew && projectId
    ? pendingTurnaroundJobs.filter((j) => j.assetId === a.id && !j.imported)
    : [];
  if (activeWatchJobs.length) {
    const terminal = new Set(['failed', 'cancelled', 'needs_attention']);
    const importing = new Set();
    const currentJobs = () => activeWatchJobs.filter((item) => pendingTurnaroundJobs.includes(item));
    const importSlot = async (item) => {
      if (importing.has(item) || importingTurnaroundJobIds.has(item.jobId) || item.imported || !pendingTurnaroundJobs.includes(item)) return false;
      importing.add(item);
      importingTurnaroundJobIds.add(item.jobId);
      try {
        const imported = await api.assetImportImage(a.id, {
          job_id: item.jobId,
          ...(item.variantId ? { variant_id: item.variantId } : {}),
          replace_purpose: item.purpose,
        });
        if (!imported?.path) throw new Error('未返回导入路径');
        const followups = item.followupSpecs || [];
        const submitted = [];
        let firstError = '';
        for (const [index, spec] of followups.entries()) {
          try {
            const job = await api.assetGenerationSubmit(projectId, {
              operation: 'asset_image',
              target_asset_id: a.id,
              image_prompt: spec.prompt,
              execution_mode: spec.execution_mode,
              provider_code: spec.provider_code,
              model_code: spec.model_code,
              ...(spec.engine_instance_id ? { engine_instance_id: spec.engine_instance_id } : {}),
              params: { ...spec.params, image: imported.path },
              estimate: spec.estimate || null,
              user_confirmed_cloud: spec.execution_mode === 'cloud',
              idempotency_key: `ad-tv-fu-${item.jobId}-${index}`,
            });
            submitted.push({
              assetId: a.id, jobId: job.job_id, purpose: spec.purpose, label: spec.label,
              status: job.status || 'queued', imported: false, importError: '', error: '',
            });
          } catch (err) {
            firstError ||= err?.message || '提交失败';
          }
        }
        if (submitted.length) trackTurnaroundJobs(submitted);
        if (firstError) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `接力生图已提交 ${submitted.length}/${followups.length} 条：${firstError}`, kind: 'err' },
          }));
        }
        item.imported = true;
        item.importError = '';
        return true;
      } catch (err) {
        item.importError = err?.message || '入槽失败';
        return false;
      } finally {
        importing.delete(item);
        importingTurnaroundJobIds.delete(item.jobId);
      }
    };

    const bars = [
      { element: root.querySelector('[data-ad-base-watch]'), variant: false, title: '设定图进度' },
      { element: root.querySelector('[data-ad-variant-watch]'), variant: true, title: '形态生图进度' },
    ];
    const paintWatchBars = () => {
      for (const { element, variant, title } of bars) {
        if (!element?.isConnected) continue;
        const jobs = currentJobs().filter((j) => Boolean(j.variantId) === variant
          && (!j.dismissed || j.importError || (terminal.has(j.status) && !j.imported)));
        element.hidden = jobs.length === 0;
        if (!jobs.length) continue;
        const errors = jobs.filter((j) => j.importError || terminal.has(j.status));
        const retryable = jobs.filter((j) => j.importError && !importing.has(j));
        const done = jobs.filter((j) => j.imported).length;
        const summary = jobs.map((j) => {
          const status = j.imported ? '已入槽' : (j.importError || j.error || (
            j.status === 'succeeded' ? '待入槽' : publicStatus(j.status)));
          return `${j.label} ${status}`;
        }).join(' · ');
        element.className = `bar ${errors.length ? 'bad' : 'info'} ad-tv-watch`;
        element.innerHTML = `${title}（已入槽 ${done}/${jobs.length}）：${escapeHtml(summary)}
          ${retryable.length ? '<button type="button" class="btn xs" data-retry-watch>重试补入槽</button>' : ''}
          <a href="#generate/0">去生成中心查看</a>
          <button type="button" class="btn xs ghost" data-dismiss-watch title="关闭此进度提示">×</button>`;
        element.querySelector('[data-dismiss-watch]').addEventListener('click', () => {
          const failed = new Set(errors);
          for (const job of jobs) job.dismissed = true;
          saveTurnaroundPending(pendingTurnaroundJobs.filter((j) => !failed.has(j)));
          paintWatchBars();
        });
        element.querySelector('[data-retry-watch]')?.addEventListener('click', async (event) => {
          event.currentTarget.disabled = true;
          let importedAny = false;
          for (const item of retryable) {
            if (await importSlot(item)) importedAny = true;
          }
          saveTurnaroundPending(pendingTurnaroundJobs);
          if (importedAny && root.isConnected) refresh();
          else paintWatchBars();
        });
      }
    };
    paintWatchBars();
    void (async () => {
      for (let round = 0; round < 180 && !unmounted && myMountToken === activeDetailMountToken && root.isConnected; round += 1) {
        let changed = false;
        let importedAny = false;
        for (const item of currentJobs()) {
          if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected) return;
          if (item.imported || item.importError || (round > 0 && terminal.has(item.status))) continue;
          if (item.status !== 'succeeded') {
            let gen;
            try { gen = await api.assetGeneration(projectId, item.jobId); } catch { continue; }
            if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected) return;
            if (!pendingTurnaroundJobs.includes(item)) continue;
            if (gen.superseded_by_job_id && gen.superseded_by_job_id !== item.jobId) {
              item.jobId = gen.superseded_by_job_id;
              item.status = 'queued';
              item.error = '';
              changed = true;
              continue;
            }
            const error = terminal.has(gen.status) ? (gen.error_message || publicStatus(gen.status)) : '';
            changed ||= item.status !== gen.status || item.error !== error;
            item.status = gen.status;
            item.error = error;
          }
          if (item.status === 'succeeded') {
            if (await importSlot(item)) importedAny = true;
            if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected) return;
            changed = true;
          }
        }
        if (changed) saveTurnaroundPending(pendingTurnaroundJobs);
        if (importedAny && !unmounted && myMountToken === activeDetailMountToken && root.isConnected) {
          refresh();
          return;
        }
        if (changed) paintWatchBars();
        if (currentJobs().every((j) => j.imported || j.importError || terminal.has(j.status))) return;
        await new Promise((r) => setTimeout(r, 2500));
      }
    })();
  }

  // 进行中的最近生成记录自动轮询刷新（含后台批次刚创建、尚未由 Worker 派单出 job_id 的窗口期），2.5s 检查一次直到全部终态
  const hasActiveSteps = () => (cache.steps || []).some((s) => !['imported', 'failed', 'blocked', 'superseded'].includes(s.status));
  if (!isNew && projectId && gensFoldEl && ((cache.gens || []).some((j) => ACTIVE_GEN_STATUSES.has(j.status)) || hasActiveSteps())) {
    const buildGensSig = (gens) => `${(gens || []).map((j) => `${j.job_id}:${j.status}:${j.superseded_by_job_id || ''}`).join(',')}|${(cache.steps || []).map((s) => `${s.id}:${s.status}:${s.job_id || ''}`).join(',')}`;
    let prevSig = buildGensSig(cache.gens);
    void (async () => {
      for (let round = 0; round < 180 && !unmounted && myMountToken === activeDetailMountToken && root.isConnected; round += 1) {
        await new Promise((r) => setTimeout(r, 2500));
        if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected) return;
        if (document.hidden) continue;
        let nextGens;
        try {
          nextGens = await api.assetGenerations(projectId, a.id);
        } catch {
          continue;
        }
        if (unmounted || myMountToken !== activeDetailMountToken || !root.isConnected || !Array.isArray(nextGens)) return;
        const nextSig = buildGensSig(nextGens);
        if (nextSig !== prevSig) {
          prevSig = nextSig;
          cache.gens = nextGens;
          const oldWasOpen = Boolean(gensFoldEl.querySelector('[data-ad-old-gens]')?.open);
          gensFoldEl.innerHTML = renderRecentGensMarkup(nextGens, a.id, cache.steps);
          if (oldWasOpen) {
            const innerOld = gensFoldEl.querySelector('[data-ad-old-gens]');
            if (innerOld) innerOld.open = true;
          }
          if (gensCountEl) gensCountEl.textContent = formatRecentGensCount(nextGens.length, a.id, cache.steps);
          const usageTabCnt = root.querySelector('[data-ad-tab="usage"] .ad-sec-cnt');
          if (usageTabCnt) {
            usageTabCnt.textContent = String(nextGens.length + countUnsubmittedSteps(a.id, cache.steps) + (cache.shots || []).length);
          }
        }
        if (!nextGens.some((j) => ACTIVE_GEN_STATUSES.has(j.status)) && !hasActiveSteps()) return;
      }
    })();
  }

  const aiBtn = root.querySelector('#ad-ai-refine');
  const aiTranslateBtn = root.querySelector('#ad-ai-translate');
  const aiStatus = root.querySelector('#ad-ai-status');
  const aiUndo = root.querySelector('#ad-ai-undo');
  let prevPromptBeforeAi = null;
  aiUndo?.addEventListener('click', () => {
    const promptEl = root.querySelector('#ad-prompt');
    if (promptEl && prevPromptBeforeAi !== null) {
      promptEl.value = prevPromptBeforeAi;
      promptEl.focus();
      onBasicFieldsChanged();
      prevPromptBeforeAi = null;
      aiUndo.hidden = true;
      if (aiStatus) aiStatus.textContent = '已还原为润色前的关键词';
    }
  });
  aiTranslateBtn?.addEventListener('click', async () => {
    const zh = root.querySelector('#ad-prompt')?.value.trim() || '';
    if (!zh) {
      if (aiStatus) aiStatus.textContent = '请先填写中文一致性提示词，再翻译为英文。';
      root.querySelector('#ad-prompt')?.focus();
      return;
    }
    aiTranslateBtn.disabled = true;
    const prevText = aiTranslateBtn.textContent;
    aiTranslateBtn.textContent = '翻译中…';
    if (aiStatus) aiStatus.textContent = '正在翻译提炼为 FLUX 英文短语…';
    try {
      const en = await translateCurrentPrompt(zh, currentKind());
      if (!aiTranslateBtn.isConnected) return;
      if (aiStatus) {
        aiStatus.textContent = root.querySelector('#ad-prompt').value.trim() !== zh
          ? '中文设定已变化，可按当前内容重新翻译。'
          : (en ? '翻译已返回，请核对英文生图提示词后保存。' : '翻译结果为空，请检查文本模型配置。');
      }
    } finally {
      if (aiTranslateBtn.isConnected) {
        aiTranslateBtn.disabled = false;
        aiTranslateBtn.textContent = prevText;
      }
    }
  });
  aiBtn?.addEventListener('click', async () => {
    const promptEl = root.querySelector('#ad-prompt');
    const name = root.querySelector('#ad-name')?.value.trim() || '';
    const summary = root.querySelector('#ad-summary')?.value.trim() || '';
    const draftPrompt = promptEl?.value.trim() || '';
    if (!name && !summary && !draftPrompt) {
      if (aiStatus) aiStatus.textContent = '请先填写名称或几个关键词再试';
      promptEl?.focus();
      return;
    }
    aiBtn.disabled = true;
    if (aiStatus) aiStatus.textContent = '正在检查可用文本模型…';
    try {
      const options = await api.providerOptions({ includeUnregistered: true });
      if (!aiBtn.isConnected) return;
      const textOpts = (options || []).filter((o) => o.capability === 'text');
      const modelSel = root.querySelector('#ad-ai-model');
      const picked = modelSel?.value ? modelSel.value.split('|') : null;
      const chosen = picked && picked.length === 3
        ? textOpts.find((o) => o.backend === picked[0] && o.provider === picked[1] && o.model === picked[2])
        : null;
      if (picked && !chosen) {
        if (aiStatus) aiStatus.textContent = '所选文本模型已不可用，请重新选择。';
        return;
      }
      const healthy = textOpts.filter((o) => o.health_state === 'ok');
      const pool = healthy.length ? healthy : textOpts;
      const slot = chosen || pool.find((o) => o.backend === 'local') || pool[0];
      if (!slot) {
        if (aiStatus) aiStatus.textContent = '暂无可用文本模型，请先到「模型中心」配置文本槽位';
        return;
      }
      if (slot.backend === 'cloud' && slot.provider !== 'chatgpt') {
        const go = await confirmDanger({
          title: '使用云端文本模型完善提示词',
          danger: false,
          okText: '确认提交',
          body: `<p>当前将使用云端文本模型 <b>${escapeHtml(slot.adapter_label || slot.provider)} / ${escapeHtml(slot.model)}</b> 扩写提示词，可能产生少量云端调用费用。</p>`,
        });
        if (!go || !aiBtn.isConnected) {
          if (aiStatus) aiStatus.textContent = '';
          return;
        }
      }
      const kind = root.querySelector('#ad-kind')?.value || 'character';
      const operation = kind === 'scene' ? 'scene_setting' : kind === 'prop' ? 'prop_setting' : 'character_profile';
      if (slot.provider === 'chatgpt') {
        if (aiStatus) aiStatus.textContent = `正在使用 ChatGPT 套餐 / ${slot.model} 扩写…`;
        const out = await api.assetRefinePrompt(store.currentId, {
          kind,
          name,
          summary,
          draft_prompt: draftPrompt,
          instruction: '根据已有关键词、名称与简介，扩写并润色为可直接用于生图的一致性提示词，突出跨镜头固定不变的外形、配色、材质与特征细节，不要包含一次性动作。',
          execution_mode: slot.backend,
          provider_code: slot.provider,
          model_code: slot.model,
        });
        if (!aiBtn.isConnected) return;
        if (out?.prompt && promptEl) {
          recordFormSnapshot('扩写前');
          prevPromptBeforeAi = promptEl.value;
          promptEl.value = out.prompt.slice(0, 1000);
          if (out.image_prompt_en) setPromptEn(out.image_prompt_en.slice(0, 3000), promptEl.value.trim());
          promptEl.focus();
          onBasicFieldsChanged();
          recordFormSnapshot('AI扩写');
          if (aiUndo) aiUndo.hidden = false;
          if (aiStatus) aiStatus.textContent = `已由 ${out.provider} / ${out.model} 完善，请核对后点右上角「${isNew ? '保存并创建' : '保存'}」`;
        }
        return;
      }
      if (aiStatus) aiStatus.textContent = `正在提交给 ${slot.adapter_label || slot.provider} / ${slot.model}…`;
      const submitted = await api.assetGenerationSubmit(store.currentId, {
        operation,
        target_asset_id: isNew ? null : Number(id),
        text_mode: 'expand',
        target_field: 'consistency_prompt',
        instruction: '根据已有关键词、名称与简介，扩写并润色为可直接用于生图的一致性提示词，突出跨镜头固定不变的外形、配色、材质与特征细节，不要包含一次性动作。',
        draft_name: name,
        draft_summary: summary,
        draft_consistency_prompt: draftPrompt,
        execution_mode: slot.backend,
        provider_code: slot.provider,
        model_code: slot.model,
        user_confirmed_cloud: slot.backend === 'cloud',
        idempotency_key: `ad-refine-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      });
      if (!aiBtn.isConnected) return;
      if (aiStatus) aiStatus.textContent = `排队/生成中（作业 #${submitted.job_id}）…`;
      for (let i = 0; i < 60; i += 1) {
        await new Promise((r) => setTimeout(r, 1200));
        if (!aiBtn.isConnected) return;
        const res = await api.assetGeneration(store.currentId, submitted.job_id);
        if (!aiBtn.isConnected) return;
        if (res.status === 'succeeded') {
          const raw = String(res.fields?.consistency_prompt || res.raw || '').trim();
          const cleaned = raw
            .replace(/^```[\w-]*\n([\s\S]*?)\n```$/m, '$1')
            .replace(/^#{1,6}\s*一致性提示词[^\n]*\n+/m, '')
            .trim();
          if (!cleaned) {
            if (aiStatus) aiStatus.textContent = res.note || '生成完成但结果为空，可调整关键词重试';
            return;
          }
          if (promptEl) {
            recordFormSnapshot('扩写前');
            prevPromptBeforeAi = promptEl.value;
            promptEl.value = cleaned.slice(0, 1000);
            const refinedEn = String(res.fields?.image_prompt_en || '').trim();
            const promptEnEl = root.querySelector('#ad-prompt-en');
            if (promptEnEl && refinedEn) {
              setPromptEn(refinedEn.slice(0, 3000), promptEl.value.trim());
            } else if (promptEnEl && store.currentId) {
              void translateCurrentPrompt(promptEl.value.trim(), currentKind());
            }
            promptEl.focus();
            onBasicFieldsChanged();
            recordFormSnapshot('AI扩写');
          }
          if (aiUndo) aiUndo.hidden = false;
          if (aiStatus) aiStatus.textContent = `已直接填入提示词框（${slot.model}），核对后请点右上角「${isNew ? '保存并创建' : '保存'}」`;
          return;
        }
        if (!['pending', 'queued', 'running'].includes(res.status)) {
          if (aiStatus) aiStatus.textContent = res.error_message || res.note || `生成未成功（${res.status_label || res.status}）`;
          return;
        }
      }
      if (aiStatus) aiStatus.textContent = '生成耗时较长，可稍后在「生成中心」查看进度';
    } catch (err) {
      if (aiStatus && aiBtn.isConnected) aiStatus.textContent = `完善失败：${err.message || err}`;
    } finally {
      if (aiBtn.isConnected) aiBtn.disabled = false;
    }
  });

  const bindDimBadges = (scopeEl) => {
    const canEdit = isNew ? store.can('asset:write') : (store.can('asset:write') && (a.project_id !== null || store.isManager));
    const curKind = root.querySelector('#ad-kind')?.value || a.kind;
    const slotMap = new Map(slotsForKind(curKind).map((s) => [s.key, s]));
    scopeEl.querySelectorAll('.ad-img img').forEach((img) => {
      const fill = () => {
        if (img.naturalWidth <= 0 || img.naturalHeight <= 0) return;
        const fig = img.closest('.ad-img');
        const b = img.parentElement?.querySelector('[data-dim-badge]');
        const msgEl = fig?.querySelector('[data-check-msg]');
        const slot = img.dataset.slotKey ? slotMap.get(img.dataset.slotKey) || null : null;
        const check = evaluateReferenceImage(img.naturalWidth, img.naturalHeight, slot);
        if (b) {
          const icon = check.level === 'bad' ? '✕ ' : (check.level === 'warn' ? '⚠ ' : '✓ ');
          b.textContent = `${icon}${img.naturalWidth}×${img.naturalHeight}`;
          b.classList.remove('is-ok', 'is-warn', 'is-bad');
          b.classList.add(`is-${check.level}`);
          b.title = check.reasons.length ? check.reasons.join('；') : '符合参考图规格要求';
          b.hidden = false;
        }
        if (fig) {
          fig.classList.toggle('is-check-warn', check.level === 'warn');
          fig.classList.toggle('is-check-bad', check.level === 'bad');
        }
        if (msgEl) {
          if (check.reasons.length) {
            const text = (check.level === 'bad' ? '✕ ' : '⚠ ') + check.reasons.join(' · ');
            const canFix = !isNew && canEdit && check.ratioMismatch && slot && img.dataset.refPath;
            const canUpscale = !isNew && canEdit && check.lowRes && img.dataset.refPath;
            msgEl.innerHTML = `<span>${escapeHtml(text)}</span>${canUpscale
              ? ' <button type="button" class="btn xs ad-fix-btn" data-upscale-ref title="调用已启用的 ComfyUI 节点做 4x 动漫超分并替换原图">✨ AI 超分提清</button>' : ''}${canFix
              ? ' <button type="button" class="btn xs ad-fix-btn" data-fix-ref>✨ 修正比例</button>' : ''}`;
            msgEl.classList.remove('is-warn', 'is-bad');
            msgEl.classList.add(`is-${check.level}`);
            msgEl.hidden = false;
            const upscaleBtn = msgEl.querySelector('[data-upscale-ref]');
            if (upscaleBtn) {
              upscaleBtn.addEventListener('click', async () => {
                const oldPath = img.dataset.refPath;
                if (!oldPath) return;
                let res = null;
                const ok = await run('AI 动漫超分提清', async () => {
                  res = await api.upscaleAssetImage(id, { path: oldPath });
                }, { btn: upscaleBtn });
                if (ok) {
                  const dimTip = res?.width && res?.height ? `（${res.width}×${res.height}）` : '';
                  window.dispatchEvent(new CustomEvent('app:toast', {
                    detail: { text: `已通过 ComfyUI 超分提清并替换原图${dimTip}`, kind: 'ok' },
                  }));
                  refresh();
                }
              });
            }
            const fixBtn = msgEl.querySelector('[data-fix-ref]');
            if (fixBtn) {
              fixBtn.addEventListener('click', async () => {
                const oldPath = img.dataset.refPath;
                if (!oldPath) return;
                let fixedFile = null;
                try {
                  fixedFile = await askFixReferenceImage(`/files/${oldPath}`, slot);
                } catch (err) {
                  window.dispatchEvent(new CustomEvent('app:toast', {
                    detail: { text: `无法读取参考图：${err?.message || err}`, kind: 'bad' },
                  }));
                  return;
                }
                if (!fixedFile) return;
                const wasCover = oldPath === (a.ref_images || [])[0];
                const prevSet = new Set(a.ref_images || []);
                const ok = await run('修正参考图比例', async () => {
                  const updated = await api.uploadAssetImage(id, fixedFile);
                  const newPath = (updated?.ref_images || []).find((p) => !prevSet.has(p))
                    || (updated?.ref_images || [])[(updated?.ref_images?.length || 1) - 1]
                    || '';
                  if (!newPath) throw new Error('上传修正图后未拿到新路径');
                  await api.setAssetImagePurpose(id, { path: newPath, variant_id: null, purpose: slot.key });
                  if (wasCover) {
                    await api.setAssetCover(id, newPath);
                  }
                  await api.deleteAssetImage(id, oldPath);
                }, { btn: fixBtn });
                if (ok) refresh();
              });
            }
          } else {
            msgEl.hidden = true;
          }
        }
      };
      if (img.complete) fill();
      else img.addEventListener('load', fill, { once: true });
    });
  };
  bindDimBadges(root);

  const uploadOneFile = async (file, slot = null, triggerEl = null, purpose = slot?.key) => {
    const prepared = await prepareSlotUpload(file, slot);
    if (!prepared) return;
    if (isNew) {
      if (slot) {
        const existingIdx = pendingImages.findIndex((p) => p.slotKey === slot.key);
        if (existingIdx >= 0) {
          const [old] = pendingImages.splice(existingIdx, 1);
          if (old?.url) URL.revokeObjectURL(old.url);
        }
      }
      const entry = { file: prepared.file, url: URL.createObjectURL(prepared.file), slotKey: slot?.key || null };
      if (slot?.isCover) pendingImages.unshift(entry);
      else pendingImages.push(entry);
      paintPending();
      return;
    }
    const prevSet = new Set(a.ref_images || []);
    let uploadedPath = '';
    const ok = await run('上传', async () => {
      const updated = await api.uploadAssetImage(id, prepared.file);
      uploadedPath = (updated?.ref_images || []).find((p) => !prevSet.has(p))
        || (updated?.ref_images || [])[(updated?.ref_images?.length || 1) - 1]
        || '';
      if (uploadedPath && purpose) {
        await api.setAssetImagePurpose(id, { path: uploadedPath, variant_id: null, purpose });
      }
      if (uploadedPath && slot?.isCover && (a.ref_images || []).length > 0) {
        await api.setAssetCover(id, uploadedPath);
      }
    }, { btn: triggerEl });
    if (ok) refresh();
  };

  const paintPending = () => {
    const slotsHost = root.querySelector('[data-ad-slots]');
    const host = root.querySelector('[data-ad-imgs]');
    if (!host || !slotsHost) return;
    const cntBadge = root.querySelector('[data-ad-tab="refs"] .ad-sec-cnt');
    if (cntBadge) cntBadge.textContent = String(pendingImages.length);
    const completeBtn = root.querySelector('[data-complete-from-cover]');
    if (completeBtn) completeBtn.hidden = pendingImages.length === 0;
    const curKind = root.querySelector('#ad-kind')?.value || a.kind;
    const slots = slotsForKind(curKind);
    const validSlotKeys = new Set(slots.map((s) => s.key));
    const byKey = new Map();
    const extra = [];
    pendingImages.forEach((item, idx) => {
      if (item.slotKey && validSlotKeys.has(item.slotKey) && !byKey.has(item.slotKey)) {
        byKey.set(item.slotKey, { item, idx });
      } else {
        if (item.slotKey && !validSlotKeys.has(item.slotKey)) item.slotKey = '';
        extra.push({ item, idx });
      }
    });

    const pendingCard = ({ item, idx }, slotMeta = null) => `
      <figure class="ad-img${idx === 0 ? ' cover' : ''}">
        ${slotMeta ? `<div class="ad-slot-bar"><b class="ad-slot-title">${escapeHtml(slotMeta.label)}</b><span class="ad-slot-ratio">${escapeHtml(slotMeta.spec)}</span></div>` : ''}
        <div class="ad-img-wrap">
          <img src="${escapeHtml(item.url)}" alt="${escapeHtml(item.file.name)}"${slotMeta ? ` data-slot-key="${escapeHtml(slotMeta.key)}"` : ''}>
          <span class="ad-dim-badge" data-dim-badge hidden></span>
        </div>
        <div class="ad-check-msg" data-check-msg hidden></div>
        <figcaption>
          ${idx === 0 ? '<span class="chip blue">预选封面</span>' : `<span class="t-dim">图 ${idx + 1}</span>`}
          <button type="button" class="btn xs danger" data-rm-pending="${idx}">移除</button>
        </figcaption>
      </figure>`;

    slotsHost.innerHTML = slots.map((s) => {
      const hit = byKey.get(s.key);
      if (hit) return pendingCard(hit, s);
      return `<div class="ad-slot-empty">
        <div class="ad-slot-bar">
          <b class="ad-slot-title">${escapeHtml(s.label)}</b>
          <span class="ad-slot-ratio">${escapeHtml(s.spec)}</span>
        </div>
        <div class="ad-slot-drop">
          <p class="ad-slot-hint">${escapeHtml(s.hint)}</p>
          <label class="btn xs primary ad-slot-upload">预选到此槽
            <input type="file" data-slot-upload="${escapeHtml(s.key)}" accept="image/png,image/jpeg,image/webp" hidden>
          </label>
        </div>
      </div>`;
    }).join('');

    host.innerHTML = extra.length
      ? extra.map((entry) => pendingCard(entry, null)).join('')
      : '';

    const container = root.querySelector('[data-ad-slots]')?.parentElement;
    if (container) bindDimBadges(container);

    slotsHost.querySelectorAll('[data-slot-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        const slot = slots.find((s) => s.key === inp.dataset.slotUpload) || null;
        await uploadOneFile(f, slot, inp);
      });
    });

    container?.querySelectorAll('[data-rm-pending]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const i = Number(btn.dataset.rmPending);
        const [removed] = pendingImages.splice(i, 1);
        if (removed?.url) URL.revokeObjectURL(removed.url);
        paintPending();
      });
    });
  };

  if (isNew) {
    paintPending();
    root.querySelector('#ad-kind')?.addEventListener('change', paintPending);
  } else {
    root.querySelectorAll('[data-slot-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        const slot = slotsForKind(a.kind).find((s) => s.key === inp.dataset.slotUpload) || null;
        await uploadOneFile(f, slot, inp);
      });
    });
  }

  // 注意选择器：这个 input 是 id="ad-upload"（藏在 label 里），
  // 老列表页用的是 data-upload，抄过来会绑到一个不存在的节点上、上传静默失效
  root.querySelector('#ad-upload')?.addEventListener('change', async (e) => {
    const files = [...(e.target.files || [])];
    e.target.value = '';
    if (!files.length) return;
    if (isNew) {
      for (const file of files) {
        await uploadOneFile(file, null, e.target);
      }
      return;
    }
    await uploadOneFile(files[0], null, e.target);
  });

  root.querySelector('[data-ad-gap-upload]')?.addEventListener('change', async (event) => {
    const input = event.target;
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    const { purpose } = input.dataset;
    const variantId = Number(input.dataset.variant);
    const trigger = input.closest('label');
    if (!variantId) {
      await uploadOneFile(file, null, trigger, purpose);
      return;
    }
    const ok = await run('上传用途参考图', async () => {
      const updated = await api.uploadVariantImage(variantId, file);
      const path = updated.ref_images.at(-1);
      await api.setAssetImagePurpose(id, { path, variant_id: variantId, purpose });
    }, { btn: trigger });
    if (ok) refresh();
  });

  root.querySelectorAll('[data-cover]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const ok = await run('设为封面', () => api.setAssetCover(id, btn.dataset.cover));
      if (ok) refresh();
    });
  });

  root.querySelectorAll('[data-rm-img]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const ok = await run('删除这张图', () => api.deleteAssetImage(id, btn.dataset.rmImg));
      if (ok) refresh();
    });
  });

  const delModal = root.querySelector('#ad-del-modal');
  const delOk = root.querySelector('#ad-del-ok');
  const closeDel = () => { delModal.hidden = true; delOk.disabled = false; };
  root.querySelector('#ad-del')?.addEventListener('click', () => { delModal.hidden = false; });
  root.querySelector('#ad-del-cancel')?.addEventListener('click', closeDel);
  delModal?.addEventListener('click', (e) => { if (e.target === delModal) closeDel(); });
  // Escape 走 util 的那一个实现：绑在 delModal 上只有"焦点已经 Tab 进弹窗"
  // 才收得到 keydown，而打开这个确认框时焦点还留在外面那张卡片上。
  if (delModal) bindModalDismiss(delModal, closeDel);
  delOk?.addEventListener('click', async () => {
    // 按钮交给 run 管进行中态：点下去会显示「删除资产中…」并禁用，
    // 结束（成功或失败）自动还原。原来这里只在失败分支手动放开，
    // 成功分支靠 closeDel() 把弹窗整个移除——看起来没问题，但一旦
    // closeDel 之后还有别的路径回到这个按钮，它就会停在禁用态。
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
    if (saveBtn) {
      if (promptHistoryDetails) {
        promptHistoryDetails.removeEventListener('toggle', syncHistoryDismiss);
        unbindHistoryDismiss();
      }
      window.removeEventListener('beforeunload', onBeforeUnload);
      setEditSession(null);
    }
  };
}
