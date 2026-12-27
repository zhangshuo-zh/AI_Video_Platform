import { mountLooks, openStudioJob } from './asset-looks.js';
import { watchUnload } from '../edit-session.js';
import { tabDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { parameterLabel } from '../ui/generation-jumps.js';
import { candidatesHtml } from './asset-candidates.js';
import { mountPicks } from './asset-picks.js';
import { mountStudioVariants } from './asset-studio-variants.js';
import { preparation } from '../workspace/preparation.js';
import { studioReferences, mountStudioReferences } from '../workspace/asset-inspector.js';
import { canChangeAsset } from './asset-readiness.js';
import { openAssetGallery, openReferenceImage, referenceActions, bindReferenceActions } from './asset-reference-actions.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import {
  allComfyLoras, checkpointOptionsMarkup, instanceOptionsMarkup, loadComfyCheckpoints,
  loadComfyInstances, loraOptionsMarkup, rememberCheckpoint, rememberInstanceId,
  rememberLora, rememberedCheckpoint, rememberedInstanceId, rememberedLora,
  resolveComfyAutoLora,
} from '../comfyui.js';
import { bindRetryButtons, bindSubChips, confirmDanger, escapeHtml, run, subChipRow } from '../util.js';
import { catalogQuote, estimateMicros, modelSpec, paramHint, paramIssue, paramValue, quoteMoney, takeCloudQuote } from '../model-submission.js';
import { uniqueEnginesFromOptions } from '../engine-model-picker.js';
import { JOB_ACTIVE, jobTone, publicStatus, validationText } from '../validation.js';
import { ASSET_KIND_LABELS, unitLabel } from '../enums.js';
import { WS_LABELS, setWsIndex, takeStudioTarget, workerChip, wsIndex } from './asset-workspaces.js';

/**
 * 资产创作工作区：文字设定 → 图像候选 → 存进资产。
 *
 * 三类资产共用这一条流程，差别只有"文字设定要填哪几格"和"形态叫什么名"。
 * 分成三个页面就会把轨道选择、云端确认、轮询、导入这四件事写三遍——
 * 而它们恰恰是最容易走偏的部分。
 *
 * 五条纪律：
 * 1. **模型与计价只从 `providers/available` 来**。页面不写死供应商、模型名、
 *    参数范围或单价；那一档没登记价格，云端就明说"没登记计价，不能提交"，
 *    不让人勾了确认之后才发现钱花不出去也结不了账。
 * 2. **生成结果先进草稿，不直接写库**。回稿填进表单之后必须人点「保存」才落库——
 *    模型说什么就改什么，等于让模型成为资产的第二个写入方。
 * 3. **状态以服务端为准，页面不演进度**。排队／运行／成功／失败／待核对都读作业；
 *    轮询绑在本视图的节点上，切走就停，不绑在常驻的 `#view-root` 上。
 * 4. **健康与验证是两件事，都用原词显示**。`health_state` 回答"环境齐不齐"，
 *    `validation_state` 回答"凭什么认为真能产出"——只报前者会把"从没跑过"
 *    的槽位摆成"可以用"，那是本轮任务书 §5.3 明令禁止的那种冒充。
 * 5. **轮询只改该改的那几格**（v0.99）。整页重绘会把人正在敲的那一格连光标一起
 *    换掉：上一轮靠"值不丢"挡住了数据事故，但打断输入本身就算断点。
 *    值不丢是底线，不打断是这一条。
 */

// 资产类型的中文名统一从 `enums.js` 取（2026-11-10 裁决：统一为「角色」）。
// 原来这张本地表写「人物」，而 `assets.js`／`writing.js`／`asset-detail.js`
// 写「角色」、服务端 `ASSET_KINDS` 也是「角色」——同一个 character 在两屏两个名字。
const KIND_LABEL = ASSET_KIND_LABELS;
const OPERATION = {
  character: 'character_profile', scene: 'scene_setting', prop: 'prop_setting',
};
const VARIANT_TYPE = { character: 'outfit', scene: 'scene_view', prop: 'prop_form' };
const VARIANT_LABEL = { outfit: '服饰', scene_view: '视角', prop_form: '形态', other: '备选方案' };
// 一个类型可选的形态种类：主类型＋通用备选。与服务层 VARIANT_TYPES_BY_KIND 同一套，
// 这里只是把不该出现的选项藏起来，真正的门在服务端（选错回 422 并列出可选项）。
const VARIANT_CHOICES = {
  character: ['outfit', 'other'], scene: ['scene_view', 'other'], prop: ['prop_form', 'other'],
};

// 文字设定要填的格子。scene/prop 的"说明"就是 asset.summary——
// 不再另建一列，那等于给同一个字段两个家。
const TEXT_FIELDS = {
  character: [
    ['biography', '履历', 3, '成长背景、教育或职业经历、关键人生事件'],
    ['personality', '性格', 3, '性格核心、优缺点、行为习惯、动机与价值观'],
    ['growth_arc', '成长过程', 3, '起点、关键转折、主要冲突、阶段变化与终点'],
  ],
  scene: [['summary', '场景说明', 3, '空间结构、建筑与地形、时间与天气、光线与材质']],
  prop: [['summary', '道具说明', 3, '轮廓、比例、材质、颜色、磨损与关键识别特征']],
};
// "文字设定提示词"这一格只有人物有；场景与道具的说明本身就当提示词素材用
const HAS_TEXT_PROMPT = { character: true, scene: false, prop: false };

// 任务模式与 `asset_studio.TEXT_MODES` 一一对应。**语义在服务端**：
// 这里只负责显示选项与把选中的 code 交出去，"这一次要模型写哪几段"由
// `sections_for` 按库里的实际内容算——页面自己算就会和服务端算出两个结果。
const TEXT_MODES = [
  ['full', '生成完整设定', '把这几段一次写齐'],
  ['fill_missing', '只补空着的字段', '已有内容一个字不动'],
  ['polish', '优化已有设定', '只收紧文字，不新增设定'],
  ['expand', '扩写指定字段', '只动你挑的那一段'],
  ['from_source', '依据原文片段写设定', '只照给的原文写，不编'],
];
// 「扩写哪一段」的可选项，取自各操作的 OUTPUT_SPEC 段落（与服务端同序）。
const EXPAND_FIELDS = {
  character: ['biography', 'personality', 'growth_arc', 'consistency_prompt'],
  scene: ['summary', 'consistency_prompt'],
  prop: ['summary', 'consistency_prompt'],
};
const FIELD_LABEL = {
  biography: '履历', personality: '性格', growth_arc: '成长过程',
  summary: '说明', consistency_prompt: '一致性提示词', text_prompt: '文字设定提示词',
};

/* 模块级草稿：切页回来还在同一个目标上，也保住没保存的文字。
   换项目就作废——旧项目里的资产 id 到新项目里是另一条东西。 */
let draft = null;
let draftProjectId = null;
let draftUser = null;
const textKeys = ['assetName','consistency','textPrompt','textInstruction','sourceExcerpt',
  'imagePrompt','ttsVoice','ttsRate','ttsMood'];
function studioSnapshot(d) {
  return { fields: { ...d.fields }, kind: d.kind, ...Object.fromEntries(textKeys.map(k => [k, d[k]])) };
}
function restoreStudio(d, pid) {
  if (d.dirty || d.recovered || (d.targetId && d.loadedAsset !== d.targetId)) return;
  const saved = tabDraft('studio', pid, d.targetId).read();
  if (!saved || !Object.hasOwn(TEXT_FIELDS, saved.kind) || (d.targetId && saved.kind !== d.kind)
      || !saved.fields || typeof saved.baseVersion !== 'string' || typeof saved.baseProfileVersion !== 'string') return;
  d.recovered = true;
  const changed = d.baseVersion !== saved.baseVersion || d.baseProfileVersion !== saved.baseProfileVersion;
  d.kind = saved.kind;
  for (const key of textKeys) {
    if (typeof saved[key] === 'string' || (key === 'ttsRate' && Number.isFinite(saved[key]))) d[key] = saved[key];
  }
  for (const [key] of TEXT_FIELDS[d.kind]) {
    if (typeof saved.fields[key] === 'string') d.fields[key] = saved.fields[key];
  }
  d.baseVersion = saved.baseVersion;
  d.baseProfileVersion = saved.baseProfileVersion;
  d.dirty = true;
  d.notice = changed ? '已恢复草稿，库内版本有变化，请先对照再保存。' : '已恢复本标签页的文字草稿，尚未保存到库里。';
}
let reqSeq = 0;          // 渲染与轮询的序号：迟到的响应不许盖新页面
let pollTimer = null;
let pollController;
// 回前台补一拍用的闭包（与 generate.js 同一套纪律）。挂 document 的监听
// 不随视图回收——#view-root 换页时它仍在 body 里，isConnected 挡不住，
// 所以必须记住这一次挂的那个函数，下次 startPoll 先解掉上一份。
let visHandler = null;
let lastOptions = [];    // 本次渲染拿到的槽位清单，提交时用它查单价

function newDraft(kind = 'character') {
  return {
    targetId: 0, kind, loadedAsset: 0, baseReference: null,
    fields: Object.fromEntries(TEXT_FIELDS[kind].map(([k]) => [k, ''])),
    textPrompt: '', consistency: '', assetName: '',
    ttsVoice: '', ttsRate: 1.0, ttsMood: '',
    textTrack: 'local', textProvider: '', textModel: '', textInstruction: '',
    textMode: 'full', textTargetField: '', sourceExcerpt: '', textParams: {},
    imageTrack: 'local', imageProvider: '', imageModel: '',
    imagePrompt: '', imageVariantId: 0, imageParams: {}, imageProfileId: null,
    textJob: null, imageJob: null,
    preview: null, candidates: null, jobMeta: null, imageHistory: null, variants: [],
    sections: [], reused: false, editing: null,
    notice: '', conflict: '', error: '', dirty: false,
    // 两把弱版本令牌：一把对资产、一把对人物档案（服务端各算各的，
    // 合成一把的话"先存资产再存档案"会自己撞自己）
    baseVersion: '', baseProfileVersion: '', busyText: false, busyImage: false,
  };
}

function ensureDraft() {
  if (draftUser !== store.user?.id || draftProjectId !== store.currentId || !draft) {
    draftUser = store.user?.id;
    draft = newDraft();
    draftProjectId = store.currentId;
  }
  return draft;
}

/** 换类型：保留轨道选择与草稿文字，清掉不属于这个类型的字段。 */
function reKind(kind) {
  const old = draft || newDraft(kind);
  const next = newDraft(kind);
  next.textTrack = old.textTrack;
  next.imageTrack = old.imageTrack;
  if (old.targetId === 0) {
    next.assetName = old.assetName;
    next.consistency = old.consistency;
    next.imagePrompt = old.imagePrompt;
    next.textInstruction = old.textInstruction;
  }
  draft = next;
}

/* ---------- 槽位、能力与价格 ---------- */

function optionsFor(capability, backend) {
  return lastOptions
    .filter((o) => o.capability === capability && o.backend === backend)
    .map((o) => ({
      provider: o.provider, model: o.model, adapterLabel: o.adapter_label,
      label: `${o.adapter_label} · ${o.model}`,
      state: o.health_state, detail: o.health_detail, models: o.models || [],
      validation: o.validation_state || 'never', validationAt: o.validation_at || '',
    }));
}

function chosenOption(which, d) {
  const capability = which === 'text' ? 'text' : 'image';
  return optionsFor(capability, d[`${which}Track`])
    .find((o) => o.provider === d[`${which}Provider`] && o.model === d[`${which}Model`]) || null;
}

function costPanel(which, d) {
  if (d[`${which}Track`] !== 'cloud') return '';
  const quote = catalogQuote(modelSpec(chosenOption(which, d)), paramsFor(which, d), which === 'image' ? 'image' : null);
  if (!quote) return '<p class="t-desc">当前规格没有唯一适用的清单价，请选择有报价的模型或调整参数。</p>';
  const { estimate: e, price } = quote;
  const unit = escapeHtml(unitLabel(e.unit));
  return `<p class="t-dim">单价 ${quoteMoney(e.unit_price_micros, e.currency)} / ${unit}
    · ${e.quantity} ${unit} · 预估 ${quoteMoney(estimateMicros(e), e.currency)}
    <br>${escapeHtml(price.label || '')} · ${escapeHtml(e.source)}${price.note ? ' · ' + escapeHtml(price.note) : ''}</p>
    <label class="chk"><input type="checkbox" data-cloud-confirm="${which}">
    <span>确认本次${which === 'text' ? '文字设定' : '图像生成'}按云端报价计费</span></label>`;
}

/** 只带清单登记过的参数；没填的与空字符串都不发，让服务端按默认走。 */
function paramsFor(which, d) {
  const out = {};
  Object.entries(d[`${which}Params`] || {}).forEach(([k, v]) => {
    if (v === '' || v === null || v === undefined) return;
    out[k] = v;
  });
  return out;
}

// 在飞的判定以前在这里另列了一份：['pending','queued','starting','running']。
// 两个问题：`pending` 不是 job.status 的取值（0015 的 CHECK 只有八个值，
// 没有它），多写一条没人发现；而 **cancel_requested 漏了**——一条"取消中"的作业
// 还在进程里跑，这一页却当它已经结束：轮询停掉、按钮放开，人接着提第二条，
// 服务端回一句"这一槽位还有作业在跑"，看起来像是平台在刁难人。
// 收敛到 validation.js 的 JOB_ACTIVE（＝后端 queued + JOB_RUNNING 的口径）。
const inflight = (job) => Boolean(job && JOB_ACTIVE.includes(job.status));

/**
 * 这一轨有没有选到**具体某一档**。没选到就不能提交。
 *
 * 2026-11-04 真浏览器实测踩到的：页面以前无条件把 `execution_mode` 发出去，
 * 供应商与模型却是空的，服务端按"三件要么都不传、要么一起给"回一句 422——
 * 那句话是内部载荷规则，不是人能照着做的下一步；而轨道面板明明写着
 * "配好之前提交钮是灰的"。现在这颗钮真的会灰，理由由面板那句"还没选槽位"给。
 */
const invalidImageTarget = d => d.variantsUnavailable ||
  (d.imageVariantId && !d.variants.some(v => v.id === d.imageVariantId));
const slotMissing = (d, which) => !d[`${which}Provider`] || !d[`${which}Model`]
  || (which === 'image' && invalidImageTarget(d));

/* ---------- 片段 ---------- */

function jobChip(label, job) {
  if (!job || !store.can('job:read')) return '';
  // 配色走 validation.js 的唯一那份（原来这里第五份，还多认了一个
  // 不存在的 pending、少认了 cancel_requested）
  // 对外只显示五档（§12.3）；细粒度原词留在 title 里，不用换页也能看见
  return `<button type="button" data-studio-job="${job.job_id}" class="chip ${jobTone(job.status)}"  title="作业 #${job.job_id}｜${escapeHtml(
    job.status_label || job.status)}｜状态与成本在生成中心">
    ${escapeHtml(label)}·${escapeHtml(publicStatus(job.status))} · #${job.job_id} ↗</button>`;
}

/** 顶部那条"这一页现在能不能干活"。数据全是接口回的，一个数字都不写死。 */
function statusBar() {
  // worker 那一格用 asset-workspaces.js 的公共写法：资产库与这一页必须说同一句话
  const bits = [workerChip()];
  const text = optionsFor('text', 'local').length + optionsFor('text', 'cloud').length;
  const image = optionsFor('image', 'local').length + optionsFor('image', 'cloud').length;
  bits.push(`<span class="t-dim">可用槽位：文本 ${text} · 图像 ${image}`
    + `${text && image ? '' : '（缺哪一类就配哪一轨，页面不替你猜）'}</span>`);
  return `<div class="as-status">${bits.join(' ')}</div>`;
}

function trackPanel(d, which) {
  const capability = which === 'text' ? 'text' : 'image';
  const list = optionsFor(capability, d[`${which}Track`]);
  const engines = uniqueEnginesFromOptions(list.map((o) => ({
    ...o, backend: d[`${which}Track`], adapter_label: o.adapterLabel, health_state: o.state,
  })));
  const activeProvider = engines.some((e) => e.provider === d[`${which}Provider`])
    ? d[`${which}Provider`]
    : (engines.find((e) => e.hasHealthy)?.provider || engines[0]?.provider || '');
  const filteredList = activeProvider ? list.filter((o) => o.provider === activeProvider) : list;
  const chosen = chosenOption(which, d);
  const title = capability === 'text' ? '文本模型' : '图像模型';
  const engineOpts = engines.map((e) => {
    const mark = e.hasHealthy ? `（${e.count}）` : `（${e.count} · 不可用）`;
    return `<option value="${escapeHtml(e.provider)}"${e.provider === activeProvider ? ' selected' : ''}>${escapeHtml(e.label)}${escapeHtml(mark)}</option>`;
  }).join('');
  const opts = filteredList.map((o) => {
    const mark = o.state === 'ok' ? '' : `（${o.state === 'unconfigured' ? '未配置'
      : o.state === 'unregistered' ? '未登记适配器' : o.state === 'missing' ? '缺条件' : o.state}）`;
    // 健康 ok 但只是"环境齐"，验证徽章必须同屏显示：只看前者会把
    // 从没跑过的槽位摆成"可以用"，那正是任务书 §5.3 禁止的冒充。
    const val = `〔${validationText(o.validation)}〕`;
    return `<option value="${escapeHtml(o.provider)}|${escapeHtml(o.model)}"
      ${o.state === 'ok' ? '' : 'disabled'}
      ${o.provider === d[`${which}Provider`] && o.model === d[`${which}Model`] ? 'selected' : ''}
      >${escapeHtml(o.model)}${escapeHtml(val)}${mark}</option>`;
  }).join('');
  const hint = list.length === 0
    ? `<p class="t-desc">${d[`${which}Track`] === 'cloud' ? '云端' : '本地'}这一轨暂无${title}，请到「模型中心」配置。</p>`
    : `<p class="t-dim" title="${d[`${which}Track`] === 'cloud'
        ? '云端：提交前展示清单登记的单价，并需勾选计费确认。'
        : '本地：不计云端费用；运行时缺条件会被明确拒绝，不会自动转云端。'}">${d[`${which}Track`] === 'cloud'
        ? '云端计费 · 提交前核对单价'
        : '本地执行 · 不计云端费用'}</p>`;
  const why = chosen
    ? `<p class="t-dim">状态：<span class="chip ${chosen.state === 'ok' ? 'green' : 'amber'}">${escapeHtml(chosen.state)}</span> · ${escapeHtml(validationText(chosen.validation))}${chosen.validationAt ? `（${escapeHtml(chosen.validationAt)}）` : ''}</p>`
    : (list.length ? '<p class="t-dim">请选择可用模型槽位。</p>' : '');
  return `
    <div class="as-track">
      <div class="as-actions" style="gap:6px">
        <button type="button" class="chip ${d[`${which}Track`] === 'local' ? 'blue' : 'plain'}"
                data-track="${which}|local">本地</button>
        <button type="button" class="chip ${d[`${which}Track`] === 'cloud' ? 'blue' : 'plain'}"
                data-track="${which}|cloud">云端</button>
        <span class="t-dim">${title}轨道</span>
      </div>
      <div class="emp-pair emp-pair-grow">
        <select class="ctl emp-engine" data-engine-slot="${which}" aria-label="${title}引擎" ${engines.length ? '' : 'disabled'}>
          ${engines.length ? engineOpts : '<option value="">无可用引擎</option>'}
        </select>
        <select class="ctl" aria-label="${which === 'text' ? '文本模型' : '生图模型'}" data-slot="${which}" ${filteredList.length ? '' : 'disabled'}>
          <option value="">${filteredList.length ? '选择模型' : '这一轨没有槽位'}</option>${opts}
        </select>
      </div>
      ${hint}${why}
      <div data-quote="${which}">${costPanel(which, d)}</div>
    </div>`;
}

function previewPanel(d) {
  const p = d.preview || {};
  const rows = Object.entries(p.fields || {}).map(([k, v]) => `
    <label class="top">${escapeHtml(FIELD_LABEL[k] || k)}</label>
    <textarea class="ctl" rows="2" readonly>${escapeHtml(v)}</textarea>`).join('');
  return `
    <div class="card inner as-preview">
      <div class="card-head"><h3>模型给的回稿</h3>
        <span class="sub">${p.can_fill ? '填进表单后自己核对，保存才落库' : '没有可填的段落'}</span></div>
      <div class="card-body">
        ${p.text_mode_label
          ? `<p class="t-dim">这一条是按「${escapeHtml(p.text_mode_label)}」跑的。</p>` : ''}
        ${rows ? `<div class="form-grid">${rows}</div>` : ''}
        ${!Object.keys(p.fields || {}).length && p.raw
          ? `<p class="t-desc">原文：${escapeHtml(p.raw.slice(0, 400))}</p>` : ''}
        <p class="note">${escapeHtml(p.note || '')}</p>
        <div class="as-actions">
          <button class="btn" data-fill-preview ${p.can_fill ? '' : 'disabled'}>填进表单</button>
          <button class="btn ghost" data-drop-preview>丢掉这份回稿</button>
        </div>
      </div>
    </div>`;
}

/** 这一段只有文字面板用：模式选择＋模式要吃的那份额外输入。 */
function modePanel(d) {
  const mode = d.textMode;
  const options = TEXT_MODES.map(([code, label]) => `<option value="${code}"
    ${code === mode ? 'selected' : ''}>${escapeHtml(label)}</option>`).join('');
  const hint = (TEXT_MODES.find(([code]) => code === mode) || [])[2] || '';
  const expand = mode === 'expand' ? `
    <label for="as-target-field">扩写哪一段</label>
    <select id="as-target-field" class="ctl" data-k="textTargetField">
      ${EXPAND_FIELDS[d.kind].map((f) => `<option value="${f}"
        ${f === d.textTargetField ? 'selected' : ''}>${escapeHtml(FIELD_LABEL[f])}</option>`).join('')}
    </select>` : '';
  const excerpt = mode === 'from_source' ? `
    <label class="top" for="as-excerpt">原文片段</label>
    <textarea id="as-excerpt" class="ctl" rows="4" data-k="sourceExcerpt"
      placeholder="贴一段正文。模型只照这段写；它没有的会被标成「建议」，不会变成设定事实"
      >${escapeHtml(d.sourceExcerpt)}</textarea>
    <span class="pf-label"></span>
    <p class="pf-hint">这是"给这一条资产补设定"，不是整篇抽取：整篇抽取归创作中心，
      那边有逐字证据与候选分诊（本轮边界）。</p>` : '';
  const sections = d.sections.length ? `
    <span class="pf-label"></span>
    <p class="t-dim">上一次提交实际请求了这几段：${escapeHtml(d.sections.join('／'))}
      ${d.reused ? '（命中已有作业，没有重复排队）' : ''}</p>` : '';
  return `
    <div class="form-grid" style="margin-top:8px">
      <label for="as-mode">这次做什么</label>
      <select id="as-mode" class="ctl" data-mode>${options}</select>
      <span class="pf-label"></span>
      <p class="pf-hint">${escapeHtml(hint)}。空着的与已有的怎么算，由服务端按库里的内容判，
        页面只负责把你选的那一句交出去。</p>
      ${expand}${excerpt}${sections}
    </div>`;
}

function textPanel(d) {
  const fields = TEXT_FIELDS[d.kind].map(([key, label, rows, ph]) => `
    <label class="top" for="as-f-${key}">${label}</label>
    <textarea id="as-f-${key}" class="ctl" rows="${rows}" data-field="${key}"
              placeholder="${escapeHtml(ph)}">${escapeHtml(d.fields[key] || '')}</textarea>`).join('');
  const promptField = HAS_TEXT_PROMPT[d.kind] ? `
    <label class="top" for="as-text-prompt">文字设定提示词</label>
    <textarea id="as-text-prompt" class="ctl" rows="2" data-k="textPrompt"
              placeholder="让模型怎么写这份设定；它与下面的视觉一致性提示词是两回事"
      >${escapeHtml(d.textPrompt)}</textarea>
    <span class="pf-label top">专属配音</span>
    <div class="as-voice-box">
      <div class="as-voice-grid">
        <label class="as-voice-field">声线／音色标签
          <input id="as-tts-voice" class="ctl sm" data-k="ttsVoice" maxlength="80"
                 placeholder="如：清冷少女音／zh-CN-Xiaoxiao" value="${escapeHtml(d.ttsVoice || '')}">
        </label>
        <label class="as-voice-field">语速倍率（0.5 至 2，留空为 1）
          <input id="as-tts-rate" class="ctl sm" type="number" min="0.5" max="2.0" step="any" inputmode="decimal" placeholder="1"
                 data-k="ttsRate" value="${escapeHtml(String(d.ttsRate ?? 1.0))}">
        </label>
        <label class="as-voice-field">情绪／造声描述
          <input id="as-tts-mood" class="ctl sm" data-k="ttsMood" maxlength="200"
                 placeholder="如：沉稳低语、带轻微嘲弄" value="${escapeHtml(d.ttsMood || '')}">
        </label>
      </div>
      <p class="hint u-m-0 u-text-left">音频中心按角色音色批量配音时自动注入 VoxCPM2 语速与造声提示。</p>
    </div>` : '';
  const busy = inflight(d.textJob) || d.busyText;
  const blocked = busy || slotMissing(d, 'text');
  return `
    <div class="card">
      <div class="card-head"><h2>文字设定</h2>
        <span class="sub">手写或采用模型回稿，保存后写入资产库</span>
        <span id="as-jobchip-text">${jobChip('文字', d.textJob)}</span></div>
      <div class="card-body">
        <div class="form-grid">
          ${fields}${promptField}
          <label class="top" for="as-consistency">一致性提示词</label>
          <textarea id="as-consistency" class="ctl" rows="3" data-k="consistency"
                    placeholder="跨镜头必须长一样的细节">${escapeHtml(d.consistency)}</textarea>
          <p class="pf-hint">这一条是喂给图像模型的稳定描述。生成文字设定时会带上它，
            但两份内容各存各的——改履历不该顺手改掉定妆图的依据。</p>
          <label for="as-instruction">本次要求</label>
          <input id="as-instruction" class="ctl" data-k="textInstruction"
                 placeholder="例如：写得克制一点，别加超能力" value="${escapeHtml(d.textInstruction)}">
        </div>
        <div class="as-actions as-manuscript">
          <button type="button" class="btn primary" data-save-text>保存这份设定</button>
          <button type="button" class="btn ghost" data-clear-draft>清空草稿</button>
        </div>
        ${modePanel(d)}
        ${trackPanel(d, 'text')}
        ${paramRows(d, 'text')}
        <div id="as-preview-slot">${d.preview ? previewPanel(d) : ''}</div>
        <div class="as-actions" style="margin-top:10px">
          <button class="btn primary" id="as-gen-text" data-gen-text ${blocked ? 'disabled' : ''}>
            ${busy ? '排队中…' : '生成文字设定'}</button>
          <button class="btn" id="as-again-text" data-gen-text
                  ${blocked ? 'disabled' : ''}
                  title="同样输入再跑一批：带一个新的幂等键，所以是真的第二条作业">换一批</button>
        </div>
      </div>
    </div>`;
}

/** 参数只从清单来：这一档登记了什么就摆什么，页面不自己造旋钮。
    文字与图像两条轨共用这一段——文本档同样有登记参数（温度、上限…），
    只给图像做等于把清单的一半丢掉。
    本轮按 §5.2 收进「高级参数」：默认折叠，选中档位的关键价与验证状态留在外面。 */
function paramRows(d, which) {
  const option = chosenOption(which, d);
  if (!option) return '';
  const params = modelSpec(option)?.params || [];
  if (!params.length) {
    return '<p class="t-desc">这一档没有登记可调参数；提交时只带提示词。</p>';
  }
  const store_ = d[`${which}Params`] || {};
  const cells = params.map((p) => {
    const val = store_[p.name] ?? p.default ?? '';
    const id = escapeHtml(`as-p-${which}-${p.name}`);
    const label = escapeHtml(parameterLabel(p.name));
    const key = `${which}|${p.name}`;
    if (p.choices && p.choices.length) {
      return `<label for="${id}">${label}</label>
        <select id="${id}" class="ctl" data-param="${escapeHtml(key)}">
          ${p.choices.map((c) => `<option value="${escapeHtml(String(c))}"
            ${String(c) === String(val) ? 'selected' : ''}>${escapeHtml(String(c))}</option>`).join('')}
        </select>`;
    }
    if (p.type === 'bool') {
      return `<span class="pf-label">${label}</span>
        <label class="chk"><input type="checkbox" aria-label="${label}" data-param="${escapeHtml(key)}"
          ${val ? 'checked' : ''}><span>${escapeHtml([paramHint(p), p.note].filter(Boolean).join('。'))}</span></label>`;
    }
    const required = p.type === 'image' && p.required !== false;
    const numeric = p.type === 'int' || p.type === 'float';
    const hint = paramHint(p);
    const limits = ['min', 'max'].filter(k => p[k] != null)
      .map(k => `${k}="${escapeHtml(String(p[k]))}"`).join(' ');
    if (p.type === 'str') {
      // 字符串参数给 textarea：单行 input 装不下换行，而"写进结果文件的文本"
      // 这类参数靠的正是一行一个标记的换行。数字与布尔仍按原样给控件。
      return `<label for="${id}">${label}</label>
        <textarea id="${id}" class="ctl" rows="3" data-param="${escapeHtml(key)}"
                  placeholder="${escapeHtml(p.note || '')}">${escapeHtml(String(val))}</textarea>`;
    }
    return `<label for="${id}"${required ? ' class="field-required"' : ''}>${label}</label>
      <div><input id="${id}" class="ctl"
             type="${numeric ? 'number' : 'text'}" ${required ? 'aria-required="true"' : ''}
             ${numeric ? `step="${p.type === 'int' ? 1 : 'any'}" ${limits}` : ''}
             ${hint ? `aria-describedby="${id}-hint"` : ''}
             data-param="${escapeHtml(key)}" value="${escapeHtml(String(val))}"
             placeholder="${escapeHtml(p.note || '')}">
        ${hint ? `<small id="${id}-hint" class="field-guidance">${escapeHtml(hint)}</small>` : ''}</div>`;
  }).join('');
  return `<details class="as-advanced">
    <summary>高级参数（这一档登记的 ${params.length} 项）</summary>
    <div class="form-grid as-params">${cells}</div>
  </details>`;
}

function imagePanel(d) {
  const option = chosenOption('image', d);
  const refs = modelSpec(option)?.image_inputs || [];
  const refNote = !option ? ''
    : (refs.length
      ? `<p class="t-desc">这一档登记了参考图输入参数（${escapeHtml(refs.join('／'))}）。`
        + '把基础参考图当作条件图喂进去要在那条作业里显式给路径，本页只负责把提示词与归属记准。</p>'
      : '<p class="t-desc">这一档的清单里没有参考图输入参数，所以人物基础图不会被当作条件图喂进去；'
        + '一致性只能靠下面这段文字。平台不会把"选了一张图"说成"已经应用了参考图"。</p>');
  const busy = inflight(d.imageJob) || d.busyImage;
  const variantOpts = d.variants.length || invalidImageTarget(d) ? `
    <div class="form-grid" style="margin-top:8px">
      <label for="as-img-variant">为哪个形态生成</label>
      <select id="as-img-variant" class="ctl" data-img-variant ${d.variantsUnavailable ? 'disabled' : ''}>
        ${invalidImageTarget(d) ? '<option value="" selected disabled>请重新确认生成目标</option>' : ''}
        <option value="0"${!d.variantsUnavailable && d.imageVariantId === 0 ? ' selected' : ''}>基础设定</option>
        ${d.variants.map((v) => `<option value="${v.id}"
          ${v.id === d.imageVariantId ? 'selected' : ''}>${escapeHtml(v.name)}（${escapeHtml(v.variant_type_label)}）</option>`).join('')}
      </select>
      ${d.imageVariantId ? `
        <span class="pf-label"></span>
        <p class="pf-hint">生成记录会标注目标形态。挑选时请核对存入位置，避免把不同服饰的图混在一起。</p>` : ''}
    </div>` : '';
  return `
    <div class="card">
      <div class="card-head"><h2>生成设置</h2>
        <button type="button" class="btn sm" data-open-picks>查看候选</button>
        <span id="as-jobchip-image">${jobChip('图像', d.imageJob)}</span></div>
      <div class="card-body">
        ${variantOpts}
        <div class="form-grid">
          <label class="top field-required" for="as-img-prompt">图像提示词</label>
          <textarea id="as-img-prompt" aria-required="true" class="ctl" rows="4" data-k="imagePrompt"
                    placeholder="默认继承一致性提示词，可以单独改">${escapeHtml(d.imagePrompt)}</textarea>
        </div>
        <div class="as-actions" style="margin-top:6px">
          <button class="btn xs" data-sync-consistency>从一致性提示词同步</button>
          <button class="btn xs" data-compose-variant ${d.imageVariantId ? '' : 'disabled'}
                  title="身份锚点＋一致性＋这个形态的描述，拼成一段可以改的文字">按形态拼好</button>
          <span class="t-dim">参数按所选档位登记的给，页面不自己造</span>
        </div>
        ${refNote}
        ${trackPanel(d, 'image')}
        <div class="form-grid" style="margin-top:8px">
          <label for="as-img-template">工作流模板</label>
          <select id="as-img-template" class="ctl"><option value="">默认参数（不套模板）</option></select>
        </div>
        ${d.imageProvider === 'comfyui' ? `
          <div class="form-grid" style="margin-top:8px">
            <label id="as-comfy-inst-label" for="as-comfy-instance" hidden>节点实例</label>
            <select id="as-comfy-instance" class="ctl" hidden></select>
            <label for="as-comfy-checkpoint">Checkpoint</label>
            <select id="as-comfy-checkpoint" class="ctl"><option value="">自动匹配（加载中…）</option></select>
            <label for="as-comfy-lora">风格 LoRA</label>
            <select id="as-comfy-lora" class="ctl">${loraOptionsMarkup(null, d.imageParams?.lora ?? (rememberedLora() || 'auto'))}</select>
          </div>` : ''}
        ${paramRows(d, 'image')}
        <div class="as-actions" style="margin-top:10px">
          <button class="btn primary" id="as-gen-image" data-gen-image
                  ${busy || slotMissing(d, 'image') ? 'disabled' : ''}>
            ${busy ? '排队中…' : '生成图像候选'}</button>
          <button class="btn" id="as-again-image" data-gen-image
                  ${busy || slotMissing(d, 'image') ? 'disabled' : ''}
                  title="同样输入再跑一批：带一个新的幂等键">换一批</button>
        </div>
      </div>
    </div>`;
}

function variantPanel(d) {
  if (d.variantsUnavailable) return '<div class="card empty">档案读取失败，请重试后再编辑形态。<button class="btn" data-read-forms>重新读取</button></div>';
  const canEdit = !!d.baseReference && canChangeAsset(d.baseReference);
  const canUse = Boolean(store.currentEpisodeId && store.can('job:submit'));
  const [example, variations] = {
    outfit: ['雨夜外套', '服装、时期或状态'],
    scene_view: ['庭院俯瞰', '机位或光照'],
    prop_form: ['展开形态', '外观或使用状态'],
  }[VARIANT_TYPE[d.kind]];
  const rows = d.variants.map((v, idx) => {
    return `
    <div class="as-variant" data-variant="${v.id}">
      <div class="as-variant-head">
        <b>${escapeHtml(v.name)}</b>
        <span class="chip plain">${escapeHtml(v.variant_type_label)}</span>
        <span class="t-dim">${v.image_count} 图${v.source_job_id ? ` · 关联作业 #${v.source_job_id}` : ''}<span data-variant-draft role="status" hidden></span></span>
        <button type="button" class="btn xs" data-show-form="${v.id}">查看视角</button>
        ${canEdit ? `<label class="btn xs">上传图<input type="file" accept="image/png,image/jpeg,image/webp" data-upload-variant="${v.id}" hidden></label>
        <button class="btn xs" data-edit-variant="${v.id}" aria-expanded="false" aria-controls="as-variant-editor-${v.id}">改名与提示词</button>
        <button class="btn xs ghost" data-move-variant="${v.id}" data-dir="-1"
                ${idx === 0 ? 'disabled' : ''} aria-label="${escapeHtml(v.name)} 往前排" title="往前排">↑</button>
        <button class="btn xs ghost" data-move-variant="${v.id}" data-dir="1"
                ${idx === d.variants.length - 1 ? 'disabled' : ''} aria-label="${escapeHtml(v.name)} 往后排" title="往后排">↓</button>
        <button class="btn xs danger" data-del-variant="${v.id}">删除</button>` : ''}
      </div>
      ${canEdit ? `<div id="as-variant-editor-${v.id}" data-variant-editor hidden></div>` : ''}
      ${v.ref_images.length ? `<div class="ad-imgs">${v.ref_images.map((p) => `
        <figure class="ad-img"><img loading="lazy" decoding="async" src="${escapeHtml(`/files/${p}?thumb=true`)}" alt="${escapeHtml(v.name)} 的图"
          data-preview-img="${escapeHtml(`/files/${p}`)}">
          ${canEdit ? `<figcaption><button class="btn xs danger" data-vid="${escapeHtml(v.id)}" data-path="${escapeHtml(p)}">删这张</button></figcaption>` : ''}
          ${referenceActions(p, v.image_purposes?.[p], canEdit, canUse)}
        </figure>`).join('')}</div>`
        : '<p class="t-desc">这个形态还没有图。生成候选后在图下面选「形态：这个名字」再存入。</p>'}
    </div>`;
  }).join('');
  return `
    <div class="card">
      <div class="card-head"><h2>${escapeHtml(VARIANT_LABEL[VARIANT_TYPE[d.kind]] || '形态')}列表</h2>
        <span class="sub">服饰／视角／形态的图跟着形态走，不混进基础参考图</span></div>
      <div class="card-body">
        <p class="note">同一${escapeHtml(KIND_LABEL[d.kind])}的不同${variations}可分别建形态。只写差异，参考图分开存。</p>
        ${d.targetId > 0 ? `
          ${canEdit ? `<div class="as-actions">
            <input id="as-new-variant" aria-label="新形态名称" aria-required="true" class="ctl" maxlength="60" placeholder="新形态名称（必填），如${example}"
                   style="max-width:220px">
            <select id="as-new-variant-type" aria-label="形态类型" class="ctl" style="max-width:150px">
              ${VARIANT_CHOICES[d.kind].map((t) => `<option value="${t}"
                ${t === VARIANT_TYPE[d.kind] ? 'selected' : ''}>${escapeHtml(VARIANT_LABEL[t])}</option>`).join('')}
            </select>
            <button class="btn" data-add-variant>新建形态</button>
            <span class="t-dim" data-variant-draft role="status" hidden></span>
          </div>` : '<p class="t-desc">当前资产只可查看。</p>'}` : '<p class="t-desc">先保存成资产，才能给它建形态。</p>'}
        ${rows || '<p class="t-dim">还没有形态。</p>'}
      </div>
    </div>`;
}

function draftStatus(d) {
  return d.dirty ? '有未保存修改' : d.targetId ? '库内资产' : '新草稿';
}

function targetPanel(d, list) {
  const opts = list.map((a) => `<option value="${a.id}"
    ${a.id === d.targetId ? 'selected' : ''}>${escapeHtml(a.name)}（${escapeHtml(a.kind_label)}）</option>`).join('');
  return `
    <div class="card as-target-card">
      <div class="card-body">
        <div class="as-actions" role="group" aria-label="新草稿类型">
          <span class="as-kind-label">新建草稿</span>
          ${Object.entries(KIND_LABEL).map(([k, label]) => `
            <button type="button" class="chip ${d.kind === k ? 'blue' : 'plain'}"
                    aria-pressed="${d.kind === k}" data-kind="${k}">${label}</button>`).join('')}
        </div>
        <div class="form-grid">
          <label for="as-target">目标资产</label>
          <select id="as-target" class="ctl" data-target>
            <option value="0"${d.targetId === 0 ? ' selected' : ''}>新${
              escapeHtml(KIND_LABEL[d.kind])}（草稿）</option>
            ${opts}
          </select>
          ${d.targetId === 0 ? `
            <label for="as-draft-name">名称（保存时必填）</label>
            <input id="as-draft-name" aria-required="true" class="ctl" data-k="assetName"
                   placeholder="例如 掌灯人" value="${escapeHtml(d.assetName)}">` : ''}
        </div>
      </div>
    </div>`;
}

/** 顶部那一横条提示：冲突、通知、错误三选一，轮询只动这里。 */
function noticeHtml(d) {
  if (d.conflict) {
    return `<div class="bar bad">${escapeHtml(d.conflict)}
      <button class="btn xs ghost" data-dismiss-conflict>知道了</button></div>`;
  }
  if (d.error) return `<div class="bar bad">${escapeHtml(d.error)}</div>`;
  if (d.notice) return `<div class="bar">${escapeHtml(d.notice)}</div>`;
  return '';
}

/* ---------- 局部重绘 ---------- */

/**
 * 只更新"会变的那几格"，不整页重绘（纪律 5）。
 * 每格都是本视图自己渲染出来的节点，改不到人正在敲的那一格。
 */
function patchStatus(root, d) {
  const put = (sel, html) => {
    const el = root.querySelector(sel);
    if (el) el.innerHTML = html;
  };
  put('#as-notice', noticeHtml(d));
  put('#as-jobchip-text', jobChip('文字', d.textJob));
  put('#as-jobchip-image', jobChip('图像', d.imageJob));
  put('#as-preview-slot', d.preview ? previewPanel(d) : '');
  root.querySelector('#as-cands')?.updatePicks?.();
  // 每一项是 [钮, 哪一轨, 作业, 忙]：判"能不能点"要同时看**这一轨选到档没有**——
  // 只 busy 会把"没选槽位"这种情况放开，点下去吃的是服务端那句载荷规则 422（见 slotMissing）
  for (const [id, which, job, busy] of [
    ['#as-gen-text', 'text', d.textJob, d.busyText],
    ['#as-again-text', 'text', d.textJob, d.busyText],
    ['#as-gen-image', 'image', d.imageJob, d.busyImage],
    ['#as-again-image', 'image', d.imageJob, d.busyImage]]) {
    const el = root.querySelector(id);
    if (!el) continue;
    el.disabled = inflight(job) || busy || slotMissing(d, which);
  }
  bindLive(root, d);
}

/* ---------- 视图 ---------- */

let activeStudioTab = 'text';
const escShort = t => escapeHtml(({text:'设定',looks:t.label.slice(0,2),image:'生图',picks:'挑选'})[t.key] || t.label);

export default {
  async render() {
    const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div><p>资产创作按项目组织。</p></div></div></section>`;
    }
    let d = ensureDraft();
    // 详情页/分诊页交棒过来的"要改哪一条"：只认一次，且只认同项目
    const handed = takeStudioTarget(project.id);
    if (handed && handed.assetId !== d.targetId) {
      const next = newDraft(d.kind);
      next.textTrack = d.textTrack;
      next.imageTrack = d.imageTrack;
      next.textMode = d.textMode;
      next.targetId = handed.assetId;
      draft = d = next;
    }
    if (handed && Object.hasOwn(handed, 'lookForm')) {
      d.lookForm = handed.lookForm;
      d.lookPath = null;
      d.nextFocus = null;
    }
    if (handed?.variantId && d.editing !== handed.variantId) d.editing = null;
    d.focusVariant = handed?.variantId || d.nextFocus;
    d.nextFocus = null;
    if (d.focusVariant) activeStudioTab = 'variants';
    else if (['looks','picks','text','image','variants'].includes(handed?.tab)) activeStudioTab = handed.tab;
    else if (handed || !d.targetId && !d.loaded && !d.dirty) activeStudioTab = 'text';
    d.loaded = true;
    const wanted = ++reqSeq;
    let list = [];
    let err = '';
    try {
      // 目标清单**不按类型过滤**：下拉里出现的是"这个项目建设者与造型的全部资产"，
      // 选中谁就把 d.kind 跟到谁（下面 asset 分支里那一行）。
      // 以前这里按当前类型筛，于是"从下拉里挑另一类的资产"这条路是断的：
      // 选项里根本没有它，选中值被浏览器吞成空 → 安静地跳回草稿，
      // 人以为界面卡住了，其实是自己把自己切走了。
      [list, lastOptions] = await Promise.all([
        api.assets(project.id), api.providerOptions()]);
    } catch (e) {
      err = e.message || String(e);
    }
    if (wanted !== reqSeq) return '<section class="view on"></section>';
    if (err) {
      return `<section class="view on" data-studio-requested="${Number(d.targetId)}">
        <div class="page-head"><h1>资产创作</h1>
          <div class="right">${subChipRow(WS_LABELS, wsIndex())}</div></div>
        ${statusBar()}
        <div class="card"><div class="empty err" role="status">
          <div class="empty-t">暂时读不到资产创作数据</div><p>${escapeHtml(err)}</p>
          <p><button class="btn" data-retry>重试</button></p></div></div></section>`;
    }

    const asset = d.targetId > 0 ? list.find((a) => a.id === d.targetId) : null;
    if (asset) {
      d.kind = asset.kind;
      d.assetName = asset.name;
      d.baseReference = asset;
      if (!d.dirty) d.baseVersion = asset.version || '';
      // 表单里的字只在这一条资产"第一次被读进来"时从服务端灌一次。
      // 每次刷新都重灌＝把人刚敲进去、还没保存的内容擦掉（上一轮验收里
      // 「填进表单」之后一格都不剩就是这个原因）。
      const hydrate = d.loadedAsset !== asset.id && !d.dirty;
      if (hydrate) {
        d.consistency = asset.consistency_prompt || '';
        d.fields.summary = asset.summary || '';
        if (!d.imagePrompt) d.imagePrompt = asset.consistency_prompt || '';
      }
      try {
        const [profile, variants] = await Promise.all([
          d.kind === 'character' ? api.assetProfile(asset.id) : Promise.resolve(null),
          api.assetVariants(asset.id)]);
        if (wanted !== reqSeq) return '<section class="view on"></section>';
        if (!d.dirty) d.baseProfileVersion = (profile && profile.version) || '';
        if (hydrate && profile) {
          d.fields.biography = profile.biography;
          d.fields.personality = profile.personality;
          d.fields.growth_arc = profile.growth_arc;
          d.textPrompt = profile.text_prompt;
          d.ttsVoice = profile.tts_voice || '';
          d.ttsRate = profile.tts_rate ?? 1.0;
          d.ttsMood = profile.tts_mood || '';
        }
        // 形态是服务端的清单，不是人正在敲的文字——它跟着刷新才对
        d.variants = variants;
        if (d.variantsUnavailable) d.notice = '';
        d.variantsUnavailable = false;
        if (invalidImageTarget(d)) d.notice = '此前的目标形态已移除，请在生成设置中重新确认目标。';
        if (handed?.variantId && !d.imageJob && variants.some((v) => v.id === handed.variantId)) {
          d.imageVariantId = handed.variantId;
        }
        d.loadedAsset = asset.id;
      } catch (e) {
        if (wanted !== reqSeq) return '<section class="view on"></section>';
        d.variants = [];
        d.variantsUnavailable = true;
        d.notice = `这条资产的档案读不出来：${e.message || e}`;
      }
      // 刷新或切走再回来，"我刚生成的那批"不该消失：状态一律从作业表读，
      // 页面只挑出属于这条资产、每种能力最新的那一条。
      if (store.can('job:read')) {
        try {
          const recent = await api.assetGenerations(project.id, asset.id);
          if (wanted !== reqSeq) return '<section class="view on"></section>';
          const mine = recent.filter((j) => j.target_asset_id === asset.id);
          if (!d.textJob) d.textJob = mine.find((j) => j.operation !== 'asset_image') || null;
          d.imageHistory = mine.filter((j) => j.operation === 'asset_image');
          // 保留正在轮询的作业与正在审选的批次；返回时也能看到其他入口刚完成的新批次。
          if (!inflight(d.imageJob) && d.imageHistory.length) d.imageJob = d.imageHistory[0];
        } catch (e) {
          d.notice = `最近的生成记录读不到：${e.message || e}`;
        }
      }
      for (const [which, job] of [['text', d.textJob], ['image', d.imageJob]]) {
        if (!store.can('job:read') || !job || job.status !== 'succeeded') continue;
        try {
          if (which === 'text') {
            if (!d.preview) d.preview = await api.assetGeneration(project.id, job.job_id);
          } else if (!d.candidates) {
            const [items, meta] = await Promise.all([
              api.jobArtifacts(job.job_id), api.job(job.job_id).catch(() => null)]);
            if (wanted !== reqSeq) return '<section class="view on"></section>';
            d.candidates = { job_id: job.job_id, variant_id: job.target_variant_id, items };
            d.jobMeta = meta;
          }
        } catch (e) {
          d.error = `${which === 'text' ? '回稿' : '候选'}读不到：${e.message || e}`;
        }
        if (wanted !== reqSeq) return '<section class="view on"></section>';
      }
    }

    if (d.targetId && !asset) {
      return `<section class="view on"><div class="card empty"><h2>目标资产已不可用</h2>
        <p>请确认项目与查看权限，或回到资产总览重新选择。</p><button class="btn" data-studio-reset>返回资产总览</button></div></section>`;
    }
    restoreStudio(d, project.id);
    const studioTabs = [
      { key: 'text', label: '文字设定' },
      { key: 'looks', label: d.kind === 'character' ? '定妆视角' : '参考视角' },
      { key: 'image', label: '生成设置' },
      { key: 'picks', label: '挑选候选', count: store.can('job:read') ? (d.candidates?.items || []).length : null },
      { key: 'variants', label: VARIANT_LABEL[VARIANT_TYPE[d.kind]] || '形态列表', count: (d.variants || []).length },
    ];

    return `
    <section class="view on creation-room${preparation() ? '' : ' lib-studio'}">
      <div class="page-head">
        <h1>资产创作</h1>
        <div class="right">${subChipRow(WS_LABELS, wsIndex())}</div>
        <p>${escapeHtml(projectLabel(project, store.projects))} · 设定、定妆与选图</p>
      </div>
      ${statusBar()}
      <div id="as-notice">${noticeHtml(d)}</div>
      ${targetPanel(d, list)}
      ${preparation() ? studioReferences(asset) : ''}
      <div class="as-chapter">
        <div class="as-context"><strong data-as-name>${escapeHtml(d.assetName.trim() || '未命名' + KIND_LABEL[d.kind])}</strong>
          <span role="status" data-as-state data-dirty="${d.dirty}">${draftStatus(d)}</span></div>
        <div class="ad-sec-tabs" role="tablist" aria-label="资产创作板块切换">
          ${studioTabs.map((t) => `<button type="button" class="ad-sec-tab${activeStudioTab === t.key ? ' on' : ''}" role="tab" aria-selected="${activeStudioTab === t.key ? 'true' : 'false'}" data-as-tab="${t.key}" aria-label="${escapeHtml(t.label)}"><span class="as-full">${escapeHtml(t.label)}</span><span class="as-short">${escShort(t)}</span>${typeof t.count === 'number' ? ` <span class="ad-sec-cnt">${t.count}</span>` : ''}</button>`).join('')}
        </div>
      </div>
      <div data-as-panel="text"${activeStudioTab === 'text' ? '' : ' hidden'}>${textPanel(d)}</div>
      <div data-as-panel="image"${activeStudioTab === 'image' ? '' : ' hidden'}>${imagePanel(d)}</div>
      <div data-as-panel="looks"${activeStudioTab === 'looks' ? '' : ' hidden'}><div class="card" data-look-wall></div></div>
      <div data-as-panel="picks"${activeStudioTab === 'picks' ? '' : ' hidden'}>
        <div id="as-cands">${candidatesHtml(d)}</div>
        <div class="as-actions"><button class="btn" data-new-batch>调整生成设置</button>
        <button class="btn ghost" data-drop-cands>收起这一屏候选</button></div>
      </div>
      <div data-as-panel="variants"${activeStudioTab === 'variants' ? '' : ' hidden'}>${variantPanel(d)}</div>
    </section>`;
  },

  mount(root, signal) {
    const reset = root.querySelector('[data-studio-reset]');
    if (reset) {
      reset.onclick = () => { draft = null; setWsIndex(0); };
      return;
    }
    mountStudioReferences(root, signal);
    const project = store.current;
    if (!project) return;
    const d = ensureDraft();
    let box = tabDraft('studio', project.id, d.targetId);
    const remember = () => {
      if (d.dirty && draft === d) box.write({ ...studioSnapshot(d),
        baseVersion: d.baseVersion, baseProfileVersion: d.baseProfileVersion });
    };
    signal?.addEventListener('abort', remember, { once: true });
    watchUnload(() => d.dirty || d.saving, signal);
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    const clearImageProfile = () => {
      d.imageProfileId = null;
    };
    // 判活问的是"本视图自己渲染出来的那一格还在不在"，不是 body 里有没有 root
    const alive = (sel) => !signal.aborted && draft === d && Boolean(root.querySelector(sel));

    stopPoll();
    const studioSteps = [...root.querySelectorAll('[data-as-tab]')];
    studioSteps.forEach((btn, index) => {
      btn.addEventListener('keydown', event => {
        const next = { ArrowLeft:index - 1, ArrowRight:index + 1, Home:0, End:studioSteps.length - 1 }[event.key];
        if (!Number.isInteger(next) || event.altKey || event.metaKey || event.ctrlKey) return;
        event.preventDefault();
        const target = studioSteps[(next + studioSteps.length) % studioSteps.length];
        target.focus();
        target.click();
      });
      btn.addEventListener('click', () => {
        activeStudioTab = btn.dataset.asTab || 'text';
        studioSteps.forEach((b) => {
          const on = b.dataset.asTab === activeStudioTab;
          b.classList.toggle('on', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        root.querySelectorAll('[data-as-panel]').forEach((panel) => {
          panel.hidden = panel.dataset.asPanel !== activeStudioTab;
        });
        if (activeStudioTab === 'looks') root.querySelector('[data-look-wall]')?.show?.();
        const chapter = root.querySelector('.as-chapter');
        if (chapter.getBoundingClientRect().bottom > innerHeight * .5) chapter.scrollIntoView({block:'start'});
      });
    });
    const switchTab = name => {
      const tab = studioSteps.find(b => b.dataset.asTab === name);
      if (!tab) return;
      tab.click();
      tab.focus({preventScroll:true});
      tab.scrollIntoView({block:'nearest'});
    };
    mountLooks(root, d, signal, switchTab);
    root.querySelector('.creation-room')?.addEventListener('click', e => {
      const btn = e.target.closest('button');
      if (!btn || signal.aborted || store.switchingProject) return;
      if (btn.hasAttribute('data-open-picks')) switchTab('picks');
      if (btn.hasAttribute('data-new-batch')) switchTab('image');
      if (btn.dataset.studioJob) {
        d.returnTab = activeStudioTab;
        openStudioJob(d, Number(btn.dataset.studioJob));
      }
      if (btn.dataset.showForm) {
        d.lookForm = Number(btn.dataset.showForm);
        d.lookPath = null;
        switchTab('looks');
      }
    });
    bindRetryButtons(root, refresh);
    // 页头那一排工作区 chip 必须在这里绑：≤860px 时侧栏二级导航整块隐藏，
    // 而这三个工作区各有各的页头——以前只有「资产库」自己画了切换器，
    // 人从资产库切进「资产创作」之后，窄屏上就再也回不去了（2026-11-04 实测）。
    bindSubChips(root, setWsIndex);
    // 「知道了」不在这里绑：那颗钮在 #as-notice 里，而 #as-notice 每 tick 被重画一次，
    // 绑在 mount 就等于"作业在飞时关不掉"。它住在 bindLive() 里（见那个函数末尾）。

    root.querySelectorAll('[data-kind]').forEach((el) => {
      el.addEventListener('click', async () => {
        const next = el.dataset.kind;
        if (!d.targetId && next === d.kind) return;
        if (d.dirty && !await confirmDanger({
          title:'新建' + KIND_LABEL[next] + '草稿', okText:'继续新建',
          body:'切换草稿会清除当前未保存的专属字段。需要保留时，请先保存这份设定。',
        })) return;
        if (!el.isConnected || draft !== d) return;
        box.write(null);
        reKind(next);
        refresh();
      });
    });
    root.querySelectorAll('[data-track]').forEach((el) => {
      el.addEventListener('click', () => {
        const [which, backend] = el.dataset.track.split('|');
        d[`${which}Track`] = backend;
        d[`${which}Provider`] = '';
        d[`${which}Model`] = '';
        d[`${which}Params`] = {};
        if (which === 'image') clearImageProfile();
        refresh();
      });
    });
    root.querySelector('[data-target]')?.addEventListener('change', async (e) => {
      const id = Number(e.target.value);
      if (id === d.targetId) return;
      // 切换目标前先问一句（任务书 §4.3）。为什么"问"而不是"存"：未保存的字
      // 只住在这份模块级草稿里，换目标必然把它换掉——那是设计，不是丢数据；
      // 但人必须知道自己放弃了什么，否则下一次他只会看到"咦，没了"。
      if (d.dirty) {
        const go = await confirmDanger({
          title: '换目标资产', danger: false, okText: '还是要换',
          body: '这一页还有<span class="t-strong">没保存的修改</span>。换目标后这些字会被丢掉'
              + '（不会写进任何资产）；要保住它，先点「保存这份设定」，'
              + '或先把文字复制到别处。',
        });
        if (!go) { e.target.value = String(d.targetId); return; }
      }
      // 上一目标的文字**不带过去**。留着就会出"把甲的履历存进乙"那种事故：
      // 档案读失败时服务端那份盖不掉它，界面显示的是甲、保存写的是乙。
      // 轨道与任务模式是"怎么干"而不是"内容"，留下合理。
      const next = newDraft(d.kind);
      next.textTrack = d.textTrack;
      next.imageTrack = d.imageTrack;
      next.textMode = d.textMode;
      next.targetId = id;
      box.write(null);
      draft = next;
      activeStudioTab = id ? 'looks' : 'text';
      refresh();
    });
    root.querySelectorAll('[data-engine-slot]').forEach((el) => {
      el.addEventListener('change', () => {
        const which = el.dataset.engineSlot;
        const capability = which === 'text' ? 'text' : 'image';
        const provider = el.value;
        const list = optionsFor(capability, d[`${which}Track`]).filter((o) => o.provider === provider);
        const best = list.find((o) => o.state === 'ok' && o.validation === 'ok')
          || list.find((o) => o.state === 'ok')
          || list[0];
        d[`${which}Provider`] = provider;
        d[`${which}Model`] = best?.model || '';
        d[`${which}Params`] = {};
        if (which === 'image') clearImageProfile();
        refresh();
      });
    });
    root.querySelectorAll('select[data-slot]').forEach((el) => {
      el.addEventListener('change', () => {
        const which = el.dataset.slot;
        const [provider, model] = (el.value || '|').split('|');
        d[`${which}Provider`] = provider;
        d[`${which}Model`] = model;
        d[`${which}Params`] = {};
        if (which === 'image') clearImageProfile();
        refresh();
      });
    });
    const markDirty = () => {
      const already = d.dirty;
      d.dirty = true;
      remember();
      if (already) return;
      const status = root.querySelector('[data-as-state]');
      status.dataset.dirty = 'true';
      status.textContent = draftStatus(d);
    };
    root.querySelectorAll('[data-field]').forEach((el) => {
      el.addEventListener('input', () => { d.fields[el.dataset.field] = el.value; markDirty(); });
    });
    root.querySelectorAll('[data-k]').forEach((el) => {
      const key = el.dataset.k;
      const write = () => {
        d[key] = el.value;
        markDirty();
        if (key === 'assetName') root.querySelector('[data-as-name]').textContent = d.assetName.trim() || '未命名' + KIND_LABEL[d.kind];
        // 形态提示词与一致性提示词都会进"按形态拼好"那句话；改了就把上一次的
        // 幂等键作废由服务端重算（键派生自最终提示词，不在这里拼）。
      };
      el.addEventListener('input', write);
      // select（扩写哪一段）不走 input 事件里的 textTargetField 分支时也一样要记
      if (key === 'textTargetField') el.addEventListener('change', write);
    });
    root.querySelector('[data-mode]')?.addEventListener('change', (e) => {
      d.textMode = e.target.value;
      // 换模式时把上一次的模式回显清掉：留着会让人以为"这几段还是刚才那次要的"
      d.sections = [];
      refresh();
    });
    root.querySelector('[data-img-variant]')?.addEventListener('change', (e) => {
      d.imageVariantId = Number(e.target.value) || 0;
      refresh();
    });
    root.querySelectorAll('[data-param]').forEach(el => {
      const [which, name] = el.dataset.param.split('|');
      const spec = modelSpec(chosenOption(which, d));
      const type = spec?.params?.find(p => p.name === name)?.type;
      const changed = () => {
        (d[`${which}Params`] ||= {})[name] = paramValue(el, type);
        const panel = root.querySelector(`[data-quote="${which}"]`);
        if (panel) panel.innerHTML = costPanel(which, d);
      };
      el.addEventListener('input', changed);
      el.addEventListener('change', changed);
    });
    const imgTplSel = root.querySelector('#as-img-template');
    if (imgTplSel) {
      void (async () => {
        try {
          const list = await api.generationProfiles(project.id);
          if (!imgTplSel.isConnected) return;
          const imgList = (Array.isArray(list) ? list : []).filter((p) => p.capability === 'image');
          imgTplSel.innerHTML = '<option value="">默认参数（不套模板）</option>'
            + imgList.map((p) => `<option value="${p.id}"${String(d.imageProfileId || '') === String(p.id) ? ' selected' : ''}>${escapeHtml(p.name)}</option>`).join('');
          imgTplSel.addEventListener('change', () => {
            const picked = imgList.find((p) => String(p.id) === imgTplSel.value);
            if (picked?.provider_code && picked.model_code) {
              const slots = lastOptions.filter((o) => o.capability === 'image'
                && (!picked.execution_mode || o.backend === picked.execution_mode)
                && o.provider === picked.provider_code && o.model === picked.model_code);
              const slot = slots.find((o) => o.backend === 'local') || slots[0];
              if (!slot) {
                d.notice = '模板绑定的图像槽位当前不可用，请先恢复该槽位。';
                refresh();
                return;
              }
              d.imageTrack = slot.backend;
              d.imageProvider = slot.provider;
              d.imageModel = slot.model;
            }
            clearImageProfile();
            d.imageProfileId = picked?.id ?? null;
            d.imageParams = { ...picked?.params };
            d.notice = '';
            refresh();
          });
        } catch { /* ignore template load failure */ }
      })();
    }
    if (d.imageProvider === 'comfyui') {
      const instLabel = root.querySelector('#as-comfy-inst-label');
      const instSel = root.querySelector('#as-comfy-instance');
      const ckptSel = root.querySelector('#as-comfy-checkpoint');
      const loraSel = root.querySelector('#as-comfy-lora');
      let latestComfyData = null;
      let checkpointRequest = 0;
      const syncStudioLoraParam = () => {
        if (!loraSel) return;
        const resolved = resolveComfyAutoLora(loraSel.value, {
          kind: d.target?.kind || 'character',
          artStyle: store.current?.art_style || '2d',
          checkpoint: ckptSel?.value || d.imageParams?.checkpoint || '',
          installedLoras: allComfyLoras(latestComfyData),
          lorasProbed: Boolean(latestComfyData?.ok && latestComfyData?.loras_probed),
        });
        if (resolved) {
          (d.imageParams ||= {}).lora = resolved;
        } else if (d.imageParams && 'lora' in d.imageParams) {
          delete d.imageParams.lora;
        }
      };
      const syncStudioCheckpoints = async () => {
        if (!ckptSel) return;
        const request = ++checkpointRequest;
        const instId = d.imageInstanceId || (instSel?.value ? Number(instSel.value) : null);
        const data = await loadComfyCheckpoints({ instanceId: instId });
        if (!ckptSel.isConnected || request !== checkpointRequest) return;
        latestComfyData = data;
        const picked = d.imageParams?.checkpoint ?? rememberedCheckpoint();
        ckptSel.innerHTML = checkpointOptionsMarkup(data, picked);
        if (picked) (d.imageParams ||= {}).checkpoint = ckptSel.value;
        if (loraSel) {
          const pickedLora = loraSel.dataset.touched === '1'
            ? loraSel.value
            : (d.imageParams?.lora ?? rememberedLora() ?? 'auto');
          loraSel.innerHTML = loraOptionsMarkup(data, pickedLora);
          syncStudioLoraParam();
        }
      };
      void (async () => {
        const instances = await loadComfyInstances();
        if (!ckptSel?.isConnected) return;
        if (instSel && instLabel) {
          instSel.innerHTML = instanceOptionsMarkup(instances, d.imageInstanceId || rememberedInstanceId());
          const multi = instances.length > 1;
          instSel.hidden = !multi;
          instLabel.hidden = !multi;
          d.imageInstanceId = instSel.value ? Number(instSel.value) : (instances[0]?.id || 0);
        }
        await syncStudioCheckpoints();
      })();
      instSel?.addEventListener('change', () => {
        d.imageInstanceId = Number(instSel.value) || 0;
        rememberInstanceId(instSel.value);
        void syncStudioCheckpoints();
      });
      ckptSel?.addEventListener('change', () => {
        (d.imageParams ||= {}).checkpoint = ckptSel.value;
        rememberCheckpoint(ckptSel.value);
        syncStudioLoraParam();
        const advInput = root.querySelector('[data-param="image|checkpoint"]');
        if (advInput) advInput.value = ckptSel.value;
      });
      loraSel?.addEventListener('change', () => {
        loraSel.dataset.touched = '1';
        rememberLora(loraSel.value);
        syncStudioLoraParam();
      });
    }
    root.querySelector('[data-sync-consistency]')?.addEventListener('click', () => {
      d.imagePrompt = d.consistency;
      d.dirty = true;
      refresh();
    });
    root.querySelector('[data-compose-variant]')?.addEventListener('click', () => {
      const v = d.variants.find((x) => x.id === d.imageVariantId);
      if (!v) return;
      // §6.3 那三样拼在**明面上**：拼完就是提示词框里的文字，人可以接着改。
      // 服务端不背地里再拼一遍——那会让人提交的东西和看到的东西不是同一份。
      d.imagePrompt = [
        d.assetName ? `身份锚点：${d.assetName}` : '',
        d.consistency ? `外形一致性：${d.consistency}` : '',
        `形态：${v.name}${v.prompt ? `——${v.prompt}` : ''}`,
      ].filter(Boolean).join('；');
      d.dirty = true;
      refresh();
    });
    root.querySelector('[data-clear-draft]')?.addEventListener('click', async () => {
      if (d.saving || (d.dirty && !(await confirmDanger({
        title: '清空草稿？', body: '尚未保存的文字会被删除，库内资产保持不变。', okText: '清空草稿',
      }))) || draft !== d || signal?.aborted) return;
      box.write(null);
      draft = newDraft(d.kind);
      refresh();
    });
    root.querySelector('[data-drop-cands]')?.addEventListener('click', () => {
      // 只是这一屏不显示。产物在生成中心、那条作业还在，不删任何东西。
      d.candidates = null;
      d.jobMeta = null;
      patchStatus(root,d);
    });

    /* ---------- 提交生成 ---------- */
    const submit = async (which, body) => {
      if (signal.aborted || draft !== d || d[which === 'text' ? 'busyText' : 'busyImage']) return;
      if (which === 'image' && invalidImageTarget(d)) {
        d.notice = '请先确认生成目标，或到形态页重新读取档案。';
        return patchStatus(root, d);
      }
      const spec = modelSpec(chosenOption(which, d));
      const problem = paramIssue(spec, body.params);
      if (problem) {
        const input = [...root.querySelectorAll('[data-param]')]
          .find(el => el.dataset.param === `${which}|${problem.name}`);
        if (input) return fieldError(input, problem.message);
        d.notice = problem.message;
        patchStatus(root, d);
        return;
      }
      if (body.execution_mode === 'cloud') {
        const quote = catalogQuote(spec, body.params, which === 'image' ? 'image' : null);
        const check = root.querySelector(`[data-cloud-confirm="${which}"]`);
        const accepted = takeCloudQuote(check, quote?.estimate);
        if (!accepted) {
          d.notice = quote ? '请先确认本次云端费用。' : '这组参数没有适用的清单价格，请核对模型。';
          patchStatus(root, d);
          return;
        }
        Object.assign(body, accepted);
      }
      d[which === 'text' ? 'busyText' : 'busyImage'] = true;
      patchStatus(root, d);
      let out = null;
      const ok = await run(which === 'text' ? '生成文字设定' : '生成图像候选',
        () => api.assetGenerationSubmit(project.id, body).then((row) => { out = row; }));
      d[which === 'text' ? 'busyText' : 'busyImage'] = false;
      if (signal.aborted || draft !== d || store.currentId !== project.id) return;
      if (!ok || !out) { patchStatus(root, d); return; }
      const job = { job_id: out.job_id, target_variant_id:body.target_variant_id, status: out.status, status_label: out.status_label,
                    operation: out.operation };
      if (which === 'text') {
        d.textJob = job; d.preview = null;
        d.sections = out.sections || []; d.reused = !!out.reused;
      } else {
        d.imageJob = job; d.candidates = null; d.jobMeta = null;
        d.reused = !!out.reused;
      }
      d.notice = out.reused
        ? `这次的内容和已在队列里的作业 #${out.job_id} 完全一样，平台没有重复排队。`
            + '要再来一批请点「换一批」或改提示词。'
        : `已排进队列：作业 #${out.job_id}（${publicStatus(out.status)}）`;
      refresh();      // 新作业要换的不只是状态：幂等回显与按钮文案也跟着变
    };

    const textBody = (nonce) => {
      const mode = d.textMode;
      const head = {
        operation: OPERATION[d.kind],
        target_asset_id: d.targetId > 0 ? d.targetId : null,
        text_mode: mode,
        target_field: mode === 'expand' ? d.textTargetField : '',
        source_excerpt: mode === 'from_source' ? d.sourceExcerpt : '',
        instruction: [d.textPrompt, d.textInstruction].filter(Boolean).join('；'),
        draft_name: d.targetId > 0 ? '' : d.assetName,
        draft_summary: d.targetId > 0 ? '' : (d.fields.summary || ''),
        draft_consistency_prompt: d.targetId > 0 ? '' : d.consistency,
        execution_mode: d.textTrack, provider_code: d.textProvider,
        model_code: d.textModel, params: paramsFor('text', d),
      };
      if (nonce) head.idempotency_key = nonce;
      return head;
    };
    // 「生成」与「换一批」是两件事：前者把幂等交给服务端按内容派（手滑双击只有一条作业），
    // 后者显式给一个新键——同一句话再跑一批是人的决定，不该由页面替他做，
    // 也不该因为键一样就被挡回去。
    root.querySelectorAll('[data-gen-text]').forEach((btn) => {
      btn.addEventListener('click', () => submit('text', textBody(
        btn.id === 'as-again-text' ? againKey('t') : null)));
    });

    const imageBody = (nonce) => {
      const body = {
        operation: 'asset_image',
        target_asset_id: d.targetId > 0 ? d.targetId : null,
        target_variant_id: d.imageVariantId || null,
        image_prompt: d.imagePrompt,
        execution_mode: d.imageTrack, provider_code: d.imageProvider,
        model_code: d.imageModel,
        ...(d.imageProvider === 'comfyui' && d.imageInstanceId > 0 ? { engine_instance_id: d.imageInstanceId } : {}),
        params: paramsFor('image', d),
      };
      if (nonce) body.idempotency_key = nonce;
      return body;
    };
    root.querySelectorAll('[data-gen-image]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!d.imagePrompt.trim()) {
          return fieldError(root.querySelector('#as-img-prompt'), '请填写图像提示词，也可以先同步一致性提示词再修改。');
        }
        submit('image', imageBody(btn.id === 'as-again-image' ? againKey('i') : null));
      });
    });

    /* ---------- 保存：显式两步，模型不写库 ---------- */
    root.querySelector('[data-save-text]')?.addEventListener('click', async event => {
      if (d.saving || draft !== d) return;
      if (!d.targetId && !d.assetName.trim()) {
        return fieldError(root.querySelector('#as-draft-name'), '请先填写草稿名称，再保存设定。');
      }
      const rate = root.querySelector('#as-tts-rate');
      const ttsRate = rate?.value ? rate.valueAsNumber : 1;
      if (d.kind === 'character' && (rate?.validity.badInput || !(ttsRate >= 0.5 && ttsRate <= 2))) {
        return fieldError(rate, '语速倍率请填 0.5 至 2 的数值，留空使用 1。');
      }
      const button = event.currentTarget;
      const submitted = studioSnapshot(d);
      d.saving = true;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      try {
        const id = await ensureAsset(d, project.id);
        if (!id || draft !== d) return;
        if (!d.loadedAsset) {
          d.loadedAsset = id;
          box.write(null);
          box = tabDraft('studio', project.id, id);
          remember();
        }
        const body = { kind: submitted.kind, name: submitted.assetName || '未命名',
                       summary: submitted.fields.summary || '',
                       consistency_prompt: submitted.consistency, aliases: [], tags: [],
                       scope: 'project', seen_version: d.baseVersion };
        // 409 是"别人也改了"，不是"操作失败"：用页面里的一条横条说清哪一份没保存，
        // 而不是弹一句就完事（任务书 §12 要的那种回答）。
        const stale = (err) => {
          if (!err || err.status !== 409) return false;
          d.conflict = err.message;
          refresh();
          return true;
        };
        let saved;
        try {
          saved = await api.updateAsset(id, body);
        } catch (err) {
          if (stale(err)) return;
          // 不弹 alert：这个仓库里"话要说在页面上"是一条硬纪律（test_infra 钉着），
          // 而且 alert 一响，人正敲的那一格的焦点就没了。
          d.error = `基本信息没存上：${err.message}`;
          refresh();
          return;
        }
        d.baseVersion = saved.version || '';
        if (submitted.kind === 'character') {
          // 基本信息与档案是两次写：一次失败不会把另一次半路留下，
          // 但界面必须说清"哪一步成了哪一步没成"，不能只报一句"保存失败"。
          // 两把令牌各管各的：档案的令牌不含资产时间，所以前面那次 PUT 资产
          // 不会把这次 PUT 档案判成冲突（服务端 `profile_version` 写了这条理由）。
          let profile = null;
          try {
            profile = await api.saveAssetProfile(id, {
              biography: submitted.fields.biography || '', personality: submitted.fields.personality || '',
              growth_arc: submitted.fields.growth_arc || '', text_prompt: submitted.textPrompt || '',
              tts_voice: submitted.ttsVoice || '',
              tts_rate: ttsRate,
              tts_mood: submitted.ttsMood || '',
              seen_version: d.baseProfileVersion });
          } catch (err) {
            if (stale(err)) return;
            d.notice = `基本信息已存好，人物档案没存上：${err.message}`;
            refresh();
            return;
          }
          if (profile) d.baseProfileVersion = profile.version || '';
        }
        d.dirty = JSON.stringify(studioSnapshot(d)) !== JSON.stringify(submitted);
        if (!d.dirty) box.write(null);
        d.notice = d.dirty ? '已保存提交时的内容，后续修改尚未保存。' : '已保存到库里。';
        refresh();
      } finally {
        d.saving = false;
        button.disabled = false;
        button.removeAttribute('aria-busy');
        remember();
      }
    });

    /* ---------- 形态 ---------- */
    root.querySelector('[data-read-forms]')?.addEventListener('click', refresh);
    if (!d.variantsUnavailable) mountStudioVariants(root, d, { signal, refresh, current: () => draft === d });
    root.querySelectorAll('.as-variant[data-variant]').forEach((panel) => {
      const variantId = Number(panel.dataset.variant);
      const variant = d.variants.find((item) => item.id === variantId);
      if (d.baseReference && variant) {
        bindReferenceActions(panel, d.baseReference, variant);
        panel.querySelectorAll('[data-preview-img]').forEach(img => {
          img.dataset.bound = '1';
          img.addEventListener('click', () => openAssetGallery(d.baseReference, d.variants,
            variantId, img.dataset.previewImg, signal) || openReferenceImage(img.dataset.previewImg, img.alt));
        });
      }
      if (variantId === d.focusVariant) {
        panel.tabIndex = -1;
        panel.focus();
        panel.scrollIntoView({ block: 'center' });
      }
    });
    mountPicks(root, d, signal, () => {
      const job = d.jobMeta;
      if (!job || inflight(d.imageJob) || d.busyImage) return;
      const slot = optionsFor('image', job.execution_mode).find((option) =>
        option.provider === job.provider_code && option.model === job.model_code);
      if (d.candidates.variant_id && !d.variants.some((item) => item.id === d.candidates.variant_id)) {
        d.notice = '原作业的目标形态已不可用，请先确认要续跑的形态。';
      } else if (!slot) {
        d.notice = '原作业的图像模型当前不可选择，请先恢复该槽位。';
      } else {
        d.imageTrack = job.execution_mode;
        d.imageProvider = job.provider_code;
        d.imageModel = job.model_code;
        d.imageVariantId = d.candidates.variant_id || 0;
        d.imagePrompt = job.prompt_snapshot;
        d.imageParams = { ...job.params };
        d.imageProfileId = null;
        d.dirty = true;
        activeStudioTab = 'image';
        d.notice = '已填回该候选所属作业的参数和提示词，可调整后点「换一批」。';
      }
      refresh();
    });
    bindLive(root, d);
    if (store.can('job:read')) startPoll(d, project.id, () => patchStatus(root, d), alive);
    return stopPoll;
  },
};

// 轮询只替换回稿面板；形态动作对同一节点只绑定一次。候选事件由 mountPicks 委托。
function bindLive(root, d) {
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  root.querySelectorAll('[data-vid][data-path]').forEach((btn) => {
    if (btn.dataset.bound) return;          // 同上：形态卡不在 patch 的槽里，节点不换
    btn.dataset.bound = '1';
    btn.addEventListener('click', async () => {
      // 原来这里读的是 `data-rm-vimg` 里用 `|` 拼起来的 `vid|path` 再 split。
      // 复合字段的毛病是路径里**只要出现一个 `|`** 就被切成两段——路径来自后端
      // 生成的 UUID 文件名，眼下不含 `|`，但这等于「靠上游不变量维持正确性」；
      // 而且 `|` 不是任何规范里的分隔符，读代码的人得先去查生成端才知道能切。
      // 拆成两个属性后，split 这一步连同它的隐含契约一起没了。
      const vid = btn.dataset.vid;
      const path = btn.dataset.path;
      if (!(await confirmDanger({
        title: '删掉这张形态图',
        body: `路径 ${escapeHtml(path)} 会从这个形态的清单里摘掉，盘上那份文件也一起删。`
            + '形态本身与它的其他图不动。',
        okText: '删这张',
      }))) return;
      const ok = await run('删这张图', () => api.deleteAssetVariantImage(Number(vid), path));
      if (ok) refresh();
    });
  });
  root.querySelectorAll('[data-upload-variant]').forEach((inp) => {
    if (inp.dataset.bound) return;
    inp.dataset.bound = '1';
    inp.addEventListener('change', async () => {
      const picked = inp.files?.[0];
      if (!picked) return;
      const vid = Number(inp.dataset.uploadVariant);
      const ok = await run('上传形态图', () => api.uploadVariantImage(vid, picked));
      inp.value = '';
      if (ok) refresh();
    });
  });
  // 回稿面板是轮询写进来的，所以它的两颗按钮也只能在这里绑（见函数上面那段）
  const dropBtn = root.querySelector('[data-drop-preview]');
  if (dropBtn && !dropBtn.dataset.bound) {
    dropBtn.dataset.bound = '1';
    dropBtn.addEventListener('click', () => { d.preview = null; refresh(); });
  }
  const fillBtn = root.querySelector('[data-fill-preview]');
  if (fillBtn && !fillBtn.dataset.bound) {
    fillBtn.dataset.bound = '1';
    fillBtn.addEventListener('click', () => {
      const f = (d.preview && d.preview.fields) || {};
      Object.entries(f).forEach(([k, v]) => {
        if (!v) return;
        if (k === 'consistency_prompt') d.consistency = v;
        else if (k in d.fields) d.fields[k] = v;
      });
      d.preview = null;
      d.dirty = true;
      d.notice = '回稿已填进表单，还没保存。核对完点「保存这份设定」。';
      refresh();
    });
  }
  // 冲突横条住在 #as-notice 里，每 tick 被 put() 重画一次——所以它的关闭钮也只能
  // 在这里绑。绑在 mount() 里等于"有作业在飞时冲突条关不掉"（本轮修的第二条）。
  const dismissBtn = root.querySelector('[data-dismiss-conflict]');
  if (dismissBtn && !dismissBtn.dataset.bound) {
    dismissBtn.dataset.bound = '1';
    dismissBtn.addEventListener('click', () => { d.conflict = ''; refresh(); });
  }
}

/** 「换一批」用的显式新键：只在这一次点击有效，内容由服务端照原样记着。 */
function againKey(which) {
  const rand = (window.crypto && window.crypto.getRandomValues)
    ? (() => { const a = new Uint8Array(6); window.crypto.getRandomValues(a);
        return Array.from(a).map((b) => b.toString(16).padStart(2, '0')).join(''); })()
    : String(Math.floor(Math.random() * 1e12));
  return `asset-again-${which}-${Date.now().toString(36)}-${rand}`.slice(0, 120);
}

/* ---------- 轮询与草稿保存 ---------- */

function stopPoll() {
  pollController?.abort();
  pollController = undefined;
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  // 计时器与 visibilitychange 是一对：只清计时器会留下一个拿着旧 patch/alive
  // 闭包的监听，每次切标签页都白跑一遍（切十个来回叠十份）。
  if (visHandler) { document.removeEventListener('visibilitychange', visHandler); visHandler = null; }
}

/**
 * 轮询在飞的作业。判活问的是本视图自己渲染出来的 `#as-cands` 还在不在——
 * 切走之后 innerHTML 被整个换掉，那一格就没了，计时器立刻停。
 * 生成中心那台节拍器当年就是拿 `document.body.contains(root)` 判活，
 * 而 root 是常驻的 `#view-root`，于是切走之后它还在每 3 秒往不存在的节点上写内容。
 *
 * 拿到结果之后只调 `patch()`（局部重绘），不派 app:refresh：
 * 整页重绘会连人正在敲的那一格一起换掉——值靠模块级草稿是保住了，光标和输入焦点保不住。
 */
function startPoll(d, projectId, patch, alive) {
  const inflightNow = () => [d.textJob, d.imageJob].filter((j) => inflight(j));
  if (!inflightNow().length) return;
  stopPoll();
  const controller = new AbortController();
  pollController = controller;
  const options = { signal: controller.signal };
  // 一轮轮询做的事抽成函数：计时器与"回前台补一拍"共用同一份，
  // 免得两条路径的判活/竞态判据慢慢长歪。
  let failures = 0;
  let retryAt = 0;
  let pollError = '';
  const readJobs = async () => {
    if (options.signal.aborted) return;
    if (!alive('#as-cands')) { stopPoll(); return; }
    const wanted = reqSeq;
    let changed = false;
    for (const j of inflightNow()) {
      let next = null;
      try {
        next = await api.assetGeneration(projectId, j.job_id, options);
      } catch (e) {
        if (options.signal.aborted || wanted !== reqSeq || !alive('#as-cands')) return;
        failures++;
        retryAt = performance.now() + Math.min(24_000, 3000 * 2 ** failures);
        pollError = `作业状态读不到了：${e.message || e}。稍后自动重试。`;
        d.error = pollError;
        patch();
        return;
      }
      if (options.signal.aborted || wanted !== reqSeq || !alive('#as-cands')) return;   // 已经切走／切目标
      if (j.status === next.status && j.status_label === next.status_label && inflight(next)) continue;
      changed = true;
      j.status = next.status;
      j.status_label = next.status_label;
      if (next.status === 'succeeded') {
        if (String(d.notice || '').startsWith('已排进队列')) d.notice = '';
        // 历史作业与本页新提交的作业共用两条轨道，按轮询来源分派回执。
        if (j === d.textJob) d.preview = next;
        else {
          try {
            const [items, meta] = await Promise.all([
              api.jobArtifacts(j.job_id, options), api.job(j.job_id, options).catch(() => null)]);
            if (options.signal.aborted || wanted !== reqSeq || !alive('#as-cands')) return;
            d.imageHistory = [{...j,...next}, ...(d.imageHistory || []).filter((job) => job.job_id !== j.job_id)];
            if (d.candidates && d.candidates.job_id !== j.job_id) {
              d.notice = `批次 #${j.job_id} 已完成。正在查看的批次不变，可在「挑选候选」切换。`;
            } else {
              d.candidates = { job_id: j.job_id, variant_id: next.target_variant_id, items };
              d.jobMeta = meta;
            }
            d.error = '';
          } catch (e) {
            if (options.signal.aborted || wanted !== reqSeq || !alive('#as-cands')) return;
            d.error = `候选读不到：${e.message || e}`;
          }
        }
      } else if (['failed', 'cancelled', 'needs_attention'].includes(next.status)) {
        if (String(d.notice || '').startsWith('已排进队列')) d.notice = '';
        d.error = next.error_message || `作业${publicStatus(next.status)}`;
      }
    }
    failures = 0;
    retryAt = 0;
    if (pollError && d.error === pollError) {
      d.error = '';
      changed = true;
    }
    pollError = '';
    if (!changed) return;
    patch();
    if (!inflightNow().length) stopPoll();
  };
  let reading = false;
  const tick = async (foreground = false) => {
    if (reading || options.signal.aborted || document.hidden) return;
    if (!foreground && performance.now() < retryAt) return;
    reading = true;
    try {
      await readJobs();
    } finally {
      reading = false;
    }
  };

  pollTimer = setInterval(() => {
    // 后台标签页不发请求（2026-11-11 审计）。全站 5 处轮询里这里是唯一漏掉的
    // 一处：generate.js:2076 / monitor.js:664 / notifications.js:201 /
    // app.js:797 都有这道早退，只有资产工坊照跑。真浏览器实测：把标签页挤到
    // 后台后 3 秒内，本写法心跳 3 次、monitor 写法 0 次。
    // 判活放在 hidden 之前没有意义（隐藏时连判活都不必做），但**顺序上先判
    // hidden 再判活**会让切走后的计时器多活一轮；这里保持先判活（tick 内第一
    // 行），再判 hidden。
    if (!alive('#as-cands')) { stopPoll(); return; }
    if (document.hidden) return;
    tick();
  }, 3000);

  // 回到前台补一拍：光跳过不够——人切回来时看到的是**离开那一刻**的作业状态，
  // 而本地视频可能早跑完了。补这一下才让"回来看到的就是现在"。
  // visibilitychange 只在 document 上派发、不冒泡到普通元素，所以只能挂
  // document；成对解绑见 stopPoll（test_视图里的_window_监听必须成对解绑）。
  if (visHandler) document.removeEventListener('visibilitychange', visHandler);
  visHandler = () => {
    if (!alive('#as-cands') || document.hidden) return;
    tick(true);
  };
  document.addEventListener('visibilitychange', visHandler);
}

/**
 * 草稿保存成资产，返回资产 id（失败返回 0）。
 * 名称查重由服务端判（同范围同类型唯一），这里不自动改名——
 * 悄悄改完再回一句"已保存"，人拿到的就不是他打的那个名字。
 */
async function ensureAsset(d, projectId) {
  if (d.targetId > 0) return d.targetId;
  const name = d.assetName.trim();
  let created = null;
  const ok = await run('登记资产', () => api.createAsset(projectId, {
    kind: d.kind, name, summary: d.fields.summary || '',
    consistency_prompt: d.consistency, aliases: [], tags: [], scope: 'project',
  }).then((row) => { created = row; }));
  if (!ok || !created) return 0;
  d.targetId = created.id;
  d.baseVersion = created.version || '';
  return created.id;
}
