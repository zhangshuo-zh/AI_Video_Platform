import { planAssetViews } from './asset-view-plan.js';
import { slotsForKind } from './asset-reference-slots.js';
import { store } from '../store.js';
import { api } from '../api.js';
import {
  allComfyLoras, allComfyModels, checkpointOptionsMarkup,
  instanceOptionsMarkup, isLoraCompatibleWithCheckpoint, loadComfyCheckpoints,
  loadComfyInstances, loraOptionsMarkup, pickRecommendedComfyCheckpoint,
  rememberCheckpoint, rememberInstanceId, rememberLora,
  rememberedCheckpoint, rememberedInstanceId, rememberedLora,
  resolveComfyAutoLora,
} from '../comfyui.js';
import { escapeHtml, formatMoney } from '../util.js';
import { attachEngineFilter } from '../engine-model-picker.js';
import { HEALTH_LABEL } from '../validation.js';
import { ASSET_KIND_LABELS } from '../enums.js';

export function resolveAutoLora(rawLora, kind, artStyle, checkpoint, data) {
  return resolveComfyAutoLora(rawLora, {
    kind, artStyle, checkpoint, installedLoras: allComfyLoras(data),
    lorasProbed: Boolean(data?.ok && data?.loras_probed),
  });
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

export function renderDialogComfyFields(prefix, initInstHtml, initCkptHtml, initLoraVal) {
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

export const PROP_GENERATION_MODES = [
  ['quad', '道具基础设定集（3 张）'],
  ['with-state', '道具设定集＋使用状态（4 张）'],
  ['single', '仅正面全貌（1 张）'],
];

export const CONCEPT_BY_KIND = {
  character: { title: '角色人设', term: '人设', theme: '例如：白发剑客、异色瞳' },
  scene: { title: '场景设定', term: '场景设定', theme: '例如：雨夜旧码头、青铜钟庭院' },
  prop: { title: '道具设定', term: '道具设定', theme: '例如：齿轮怀表、星纹罗盘' },
};

export function renderCharacterTools(data, isNew, hidden) {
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
              <option value="quad">四格设定集（正面定妆、面部特写、侧面90°、背面180°）</option>
              <option value="single">仅正面定妆（1 张）</option>`}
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

// 每次挂载有独立的实例、权重探测与模板请求状态。
export function bindAssetModels({ root, cache, a, isNew, imageCard, saveTvBtn, currentKind, form }) {
  const tvModeSel = root.querySelector('#ad-tv-mode');
  const { buildAssetPayload } = form;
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
    const preferred = models.find((name) => /qwen[-_]?image/i.test(name))
      || models.find((name) => /z[-_]image[-_]bf16\.safetensors$/i.test(name)) || '';
    leadCkptSel.innerHTML = checkpointOptionsMarkup(data, previous || preferred, getComfyRecommendContext());
    if (previous && models.includes(previous)) leadCkptSel.value = previous;
    else if (preferred) leadCkptSel.value = preferred;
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
    if (!saveTvBtn || form.saving) return;
    const k = currentKind();
    const kLabel = ASSET_KIND_LABELS[k] || '角色';
    const singleLabel = k === 'scene' ? '全景定调' : (k === 'prop' ? '正面全貌' : '正面定妆');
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
  const buildTurnaroundPlan = (payload) => planAssetViews(payload, {
    root, a, tvModelSel, tvModeSel, tvCkptSel, tvLoraSel, tvInstSel, tvTplSel,
    leadSel, leadGroup, leadCkptSel, leadLoraSel, leadInstanceId, leadCheckpointData,
    checkpointData, cachedImgProfiles, resolveSmartComfyCheckpoint, estimateForImage,
  });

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
  tvPreview?.addEventListener('toggle', renderTvPreview);
  root.querySelector('#ad-tv-settings')?.addEventListener('change', renderTvPreview);
  if (imageCard && !imageCard.hidden) void syncComfyCheckpoint();

  return {
    tvInstSel, tvCkptSel, tvLoraSel, tvTplSel, renderTvPreview, buildTurnaroundPlan,
    isComfySelected, syncComfyCheckpoint, syncComfyCheckpointsOnly,
    renderDialogComfyFields, mountDialogComfyController, estimateForImage,
    resolveSmartComfyCheckpoint, resolveAutoLora,
    get checkpointData() { return checkpointData; },
  };
}
