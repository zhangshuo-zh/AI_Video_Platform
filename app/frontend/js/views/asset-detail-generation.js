import { imageQuoteControl, quoteImages } from './asset-image-quote.js';
import { imageCharges, summarizeCharges } from '../model-submission.js';
import { confirmTemplate, coverSteps, renderTemplateEstimate, templateFields } from './generation-steps.js';
import { buildPropUseStatePrompt } from './asset-view-plan.js';
import { pendingImages } from './asset-detail-references.js';
import { referenceDialog, viewChoices, viewSource } from './asset-reference-actions.js';
import { PROP_USE_STATE_SLOT } from './asset-reference-slots.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { allComfyLoras, resolveComfyAutoLora } from '../comfyui.js';
import { confirmDanger, escapeHtml, run } from '../util.js';
import { attachEngineFilter, supportsRefImage } from '../engine-model-picker.js';
import { HEALTH_LABEL } from '../validation.js';
import { openDetail } from '../router.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import {
  EXPRESSION_PRESETS, PROP_FOLLOWUP_PROMPTS, SCENE_FOLLOWUP_PROMPTS,
  buildCharacterBackPrompt, buildCharacterCloseupPrompt, buildCharacterSidePrompt,
} from '../asset-slots.js';

const COMPLETE_COVER_META = {
  character: {
    primaryPurpose: '封面定妆',
    newBtnText: '✨ 保存并按正视图补全3视角',
    hasPrimaryBtnText: '✨ 按正面定妆照补全3视角',
    fallbackBtnText: '✨ 按当前主图补全3视角',
    title: '优先以「正面定妆照（全身）」作为参考图，生成其余 3 个视角（侧面90°、背面180°、面部特写）',
    emptyErr: '请先在第 1 格「封面定妆」导入一张正视图。',
    newEmptyErr: '请先预选一张正视图作为封面。',
    modalNewTitle: '创建角色并补全其余 3 个视角',
    modalEditTitle: '以参考图补全其余 3 个视角',
    otherLabels: '侧面90°、背面180°、面部特写',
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
export function completeCoverMeta(kind) {
  return COMPLETE_COVER_META[kind] || COMPLETE_COVER_META.character;
}

export function supportsViewTemplate(opt) {
  return opt.provider !== 'mock' && opt.models?.some(model => model.code === opt.model) && supportsRefImage(opt);
}

// 生成入口共享模型状态，排队和页面跳转仍由详情页提供。
export function bindAssetGenerationDialogs({
  root, cache, a, isNew, projectId, saveTvBtn, tvStatus, currentKind, form, models,
  createNewAsset, enqueueTurnaround, isUnmounted, setNotice, keepDrawOpen,
}) {
  const { buildAssetPayload, readBasicFields, setSavingAsset, finishAssetSave } = form;
  const {
    buildTurnaroundPlan, isComfySelected, syncComfyCheckpoint, syncComfyCheckpointsOnly,
    tvInstSel, tvCkptSel, tvLoraSel, tvTplSel, renderDialogComfyFields, mountDialogComfyController,
    estimateForImage, resolveSmartComfyCheckpoint, resolveAutoLora,
  } = models;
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
          `3. 第 3 张【侧面 90° 全身图】（竖版 3:4 宽高比，高分辨率 ≥768×1024 像素）：同一角色严格 90° 纯侧面全身站姿，朝向右侧，清晰展现侧颜轮廓、发髻与服饰侧面剪裁，干净纯白背景，无文字。`,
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
  saveTvBtn?.addEventListener('click', async () => {
    if (form.saving) return;
    const payload = buildAssetPayload();
    if (!payload) return;
    const submittedFields = readBasicFields();
    setSavingAsset(true);
    try {
      if (isComfySelected()) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '正在连接 ComfyUI 并核验权重…', kind: 'info' },
        }));
        await syncComfyCheckpointsOnly({ force: true, notify: true });
        if (isUnmounted() || !saveTvBtn.isConnected) return;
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
      const kLabel = ASSET_KIND_LABELS[currentKind()] || '角色';
      const singleLabel = currentKind() === 'scene' ? '全景定调' : (currentKind() === 'prop' ? '正面全貌' : '正面定妆');
      const charges = imageCharges([...submitSpecs, ...followupSpecs]);
      if (charges.length) {
        if (charges.some(c => !c.estimate)) {
          if (tvStatus) tvStatus.textContent = '当前设定集缺少适用的云端清单价，请检查所选模型和参数。';
          return;
        }
        const desc = isHybrid
          ? `首图将提交至 <b>${escapeHtml(lead.provider_code)} / ${escapeHtml(lead.model_code)}</b>，完成后自动由 <b>${escapeHtml(main.provider_code)} / ${escapeHtml(main.model_code)}</b> 接力生成其余 ${followupSpecs.length} 张视角图。`
          : `将提交 <b>${jobCount} 条</b>生图任务到云端模型 <b>${escapeHtml(main.provider_code)} / ${escapeHtml(main.model_code)}</b>（按模型中心口径计费）。`;
        const go = await confirmDanger({
          title: isNew
            ? (isSet ? `创建${kLabel}并提交设定集生成` : `创建${kLabel}并提交云端${singleLabel}生成`)
            : (isSet ? `更新${kLabel}并重新提交设定集生成` : `更新${kLabel}并重新提交云端${singleLabel}生成`),
          danger: false,
          okText: isNew ? '确认创建并生图' : '确认保存并生图',
          body: `<p>将先${isNew ? '创建' : '保存'}${kLabel}「<b>${escapeHtml(payload.name)}</b>」。${desc}</p><p style="white-space:pre-line">${escapeHtml(summarizeCharges(charges))}</p>`,
        });
        if (!go || isUnmounted() || !saveTvBtn.isConnected) return;
      }
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `正在${isNew ? '创建' : '保存'}${kLabel}并提交 ${jobCount} 条生图任务…`, kind: 'info' },
      }));
      let targetAsset = null;
      if (isNew) {
        targetAsset = await createNewAsset(payload, saveTvBtn, submittedFields);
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
      keepDrawOpen(created.id);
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
        setNotice(null);
        const actionVerb = isNew ? '创建' : '更新';
        const msg = followupSpecs.length
          ? `已${actionVerb}${kLabel}「${payload.name}」，正在生成第 1 张基础图，完成后将自动生成其余 ${followupSpecs.length} 张`
          : `已${actionVerb}${kLabel}「${payload.name}」并提交 ${submittedList.length} 张设定图，完成后将自动填入对应槽位`;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: msg, kind: 'ok' },
        }));
      } else {
        const errMsg = `${kLabel}「${payload.name}」已保存，但设定图任务提交失败：${firstErr?.message || firstErr || '未知错误'}`;
        setNotice({ assetId: created.id, kind: 'bad', text: errMsg });
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: errMsg, kind: 'err' },
        }));
      }
      if (!isUnmounted() && saveTvBtn.isConnected) openDetail('assets', created.id);
    } finally {
      setSavingAsset(false);
    }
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
        <span style="display:block;font-size:var(--ui-size-aux);color:var(--ink-2);margin-bottom:6px">选择要生成的表情（已默认全选，可取消勾选以节省费用）</span>
        <div style="display:flex;flex-wrap:wrap;gap:8px 14px">${exprChecksHtml}</div>
      </div>
      <div style="display:grid;gap:6px">
        <span style="font-size:var(--ui-size-aux);color:var(--ink-2)">表情差分提示词（随上方勾选实时更新，可直接复制给 GPT 等外部生图）</span>
        <textarea class="ctl" rows="5" readonly data-expr-prompt-preview></textarea>
        <div class="row" style="justify-content:flex-start">
          <button class="btn sm" type="button" data-expr-copy><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-copy"/></svg>复制提示词</button>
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
    const exprQuote = imageQuoteControl(submitBtn, estEl, modelSel, estimateForImage,
      () => selectedExprs().map(() => ({ width: 1024, height: 1024, image: refPath })), '请至少勾选 1 种表情。');
    const updateEstimate = () => {
      const pickedExprs = selectedExprs();
      const count = pickedExprs.length;
      if (promptPreviewEl) {
        promptPreviewEl.value = count ? buildExprCopyPrompt(pickedExprs, variant) : '';
      }
      if (copyBtn) copyBtn.disabled = !count;
      exprQuote.update();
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
      const estimates = exprQuote.take();
      if (!estimates) return;
      const [estimate] = estimates;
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
        installedLoras: allComfyLoras(models.checkpointData),
        lorasProbed: Boolean(models.checkpointData?.ok && models.checkpointData?.loras_probed),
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
        setNotice(null);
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
          exprQuote.update();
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

  const openCoverDialog = async (ev) => {
    const isTemplate = ev.currentTarget.hasAttribute('data-step-template');
    const fillGaps = ev.currentTarget.hasAttribute('data-fill-gaps');
    if (form.saving) return;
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
    const imgOpts = (cache.imageOptions || []).filter(opt => !isTemplate || supportsViewTemplate(opt));
    const tvSel = root.querySelector('#ad-tv-model');
    const rawPick = (!isTemplate && tvSel?.value) || (imgOpts[0]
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
    const projectStyle = store.current?.art_style || '2d';
    const genreKey = store.current?.genre_style || 'anime_fantasy';
    const wantsYouth = genreKey === 'cute_comedy' || /(幼年|童年|萝莉|正太|Q版|chibi)/i.test(coreText);
    const isFemale = /(女性|女子|女修|少女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(coreText)
      && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(coreText);
    const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(coreText);
    const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
    const genderPronoun = isMale ? 'his' : (isFemale ? 'her' : 'their');
    const negGender = isMale ? ', 1girl, female, woman, girl, breasts, skirt, lipstick' : (isFemale ? ', 1boy, male, man, beard' : '');
    const isAncient = genreKey === 'xianxia' || genreKey === 'guofeng_wuxia';
    const negModernFootwear = isAncient
      ? ', striped socks, socks, stockings, modern shoes, leather shoes, oxfords, sneakers, sandals, flip-flops, bare feet, cropped pants, shorts, capri pants, exposed ankles, modern clothing'
      : '';
    const ancientLowerEn = isAncient
      ? ', wearing floor-length flowing traditional Chinese hanfu robes extending down to the ankles and traditional Chinese cloth boots matching the upper outfit'
      : '';
    const sceneNegCommon = 'lowres, bad anatomy, worst quality, low quality, jpeg artifacts, watermark, text, people, character, person, human, crowd, split screen, collage, grid';
    const propNegCommon = 'lowres, bad anatomy, worst quality, low quality, jpeg artifacts, watermark, text, person, character, hands, fingers, holding, human';
    const tplOpt = (!isTemplate && tvTplSel?.value && cache.imageTemplates?.length)
      ? cache.imageTemplates.find((t) => String(t.id) === String(tvTplSel.value)) : null;
    const tplParams = (tplOpt && typeof tplOpt.params === 'object' && tplOpt.params) ? tplOpt.params : {};

    const buildViewSpecs = (ck, useMflux, style = projectStyle) => {
      const isNon2D = style === '25d' || style === '3d';
      const negAntiChibi = isNon2D && !wantsYouth ? ', chibi, loli, shota, child, 2d, cel-shaded, lineart' : '';
      const negCommon = `lowres, bad anatomy, bad hands, worst quality, low quality, jpeg artifacts, watermark, text${negAntiChibi}${negGender}${negModernFootwear}`;
      const negSingle = `${negCommon}, multiple views, character sheet, grid, collage, high angle, top-down view`;
      const negBackOnly = `${negSingle}, face, eyes, nose, mouth, smile, looking at viewer, over shoulder, profile, side view, palms facing viewer`;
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
          purpose: '侧面90°', label: '侧面90°',
          prompt: buildCharacterSidePrompt(genderWord, ancientLowerEn),
          params: useMflux ? { width: 576, height: 768 } : { width: 768, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: negSingle } : {}) },
        },
        {
          purpose: '背面180°', label: '背面180°',
          prompt: buildCharacterBackPrompt(genderWord, ancientLowerEn),
          params: useMflux ? { width: 576, height: 768 } : { width: 768, height: 1024, ...(ck === 'comfyui' ? { negative_prompt: negBackOnly } : {}) },
        },
        {
          purpose: '面部特写', label: '面部特写',
          prompt: buildCharacterCloseupPrompt(genderWord, true),
          params: useMflux ? { width: 512, height: 512 } : { width: 768, height: 768, ...(ck === 'comfyui' ? { negative_prompt: `${negSingle}, full body` } : {}) },
        },
      ];
    };

    const previewSpecs = buildViewSpecs('', false);
    const preCoverPurpose = isNew
      ? String(pendingImages.find((it) => it.slotKey === coverMeta.primaryPurpose)?.slotKey || pendingImages[0]?.slotKey || '').trim()
      : String(a.image_purposes?.[preCheckPath] || '').trim();
    const preSkippedPurpose = previewSpecs.some((s) => s.purpose === preCoverPurpose) ? preCoverPurpose : coverMeta.primaryPurpose;
    const preFollowSpecs = previewSpecs.filter((s) => s.purpose !== preSkippedPurpose
      && (!isTemplate || ['侧面90°', '背面180°'].includes(s.purpose)));

    const optHtml = imgOpts.length
      ? imgOpts.map((o) => {
        const val = `${o.backend}|${o.provider}|${o.model}`;
        const tag = o.backend === 'cloud' ? '云端' : '本地';
        const noRef = !supportsRefImage(o);
        return `<option value="${escapeHtml(val)}"${val === rawPick && !noRef ? ' selected' : ''}${noRef ? ' disabled' : ''}>${tag} · ${escapeHtml(o.adapter_label || o.provider)} / ${escapeHtml(o.model)}${noRef ? '（不支持参考图）' : ''}</option>`;
      }).join('')
      : `<option value="${escapeHtml(rawPick)}" selected>${escapeHtml(rawPick.replace(/\|/g, ' / '))}</option>`;
    const checksHtml = viewChoices(isNew ? null : a, preFollowSpecs, {
      variant:false, fillGaps, optional:PROP_USE_STATE_SLOT.key,
    });
    const initInstHtml = tvInstSel?.innerHTML || '<option value="">默认启用实例</option>';
    const initCkptHtml = tvCkptSel?.innerHTML || '<option value="">自动匹配（探测中…）</option>';
    const initLoraVal = (tvLoraSel?.value === '__unused__' ? tvLoraSel?.dataset.lastComfyValue : tvLoraSel?.value) ?? 'auto';
    const advanced = `<label style="display:grid;gap:5px">生图模型 <select class="ctl" data-cc-model>${optHtml}</select></label>
      ${renderDialogComfyFields('cc', initInstHtml, initCkptHtml, isTemplate ? 'auto' : initLoraVal)}`;
    const refIndex = a.ref_images.indexOf(preCheckPath);
    const refLabel = isNew ? '预选的第 1 张图' : [
      a.image_purposes?.[preCheckPath] || '当前主图',
      refIndex >= 0 ? `第 ${refIndex + 1} 张` : '',
    ].filter(Boolean).join(' · ');
    const dialog = isTemplate
      ? referenceDialog('定妆照补侧背面', templateFields(a, preCheckPath, projectStyle, checksHtml, advanced))
      : referenceDialog(isNew ? coverMeta.modalNewTitle : coverMeta.modalEditTitle, `
      ${viewSource(preCheckPath, refLabel, '提交前请核对视角和模型费用。勾选已有图会重新生成该用途。')}
      ${advanced}
      <div>
        <span style="display:block;font-size:var(--ui-size-aux);color:var(--ink-2);margin-bottom:6px">选择要补全的视角</span>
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
        storageKey: isTemplate ? '' : 'asset_detail_image',
        healthLabel: HEALTH_LABEL,
        engineAriaLabel: '按主图补全生图引擎',
        requireRefImage: true,
      });
      const rawOpt = imgOpts.find((o) => `${o.backend}|${o.provider}|${o.model}` === rawPick);
      if (!isTemplate && rawPick && (!rawOpt || supportsRefImage(rawOpt)) && [...modelSel.options].some((o) => o.value === rawPick && !o.disabled)) {
        modelSel.value = rawPick;
      }
    }
    const {
      instSel: ccInstSel, ckptSel: ccCkptSel, loraSel: ccLoraSel, syncComfy: syncDialogComfy,
    } = mountDialogComfyController(dialog, 'cc', modelSel, { syncTv: !isTemplate, isolated: isTemplate });

    const estEl = dialog.querySelector('[data-cc-estimate]');
    const submitBtn = dialog.querySelector('[data-cc-submit]');
    dialog.querySelector('[data-step-budget]')?.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        submitBtn?.click();
      }
    });
    const selectedPurposes = () => {
      const checked = new Set(
        [...dialog.querySelectorAll('[data-cc-purpose]:checked')].map((el) => el.dataset.ccPurpose),
      );
      return preFollowSpecs.filter((sp) => checked.has(sp.purpose)).map((sp) => sp.purpose);
    };
    function coverQuote(purposes) {
      const params = preFollowSpecs.filter(s => purposes.has(s.purpose))
        .map(s => ({ ...tplParams, ...s.params, image: preCheckPath }));
      return quoteImages(modelSel.value, params, estimateForImage);
    }
    const updateEstimate = () => {
      const count = selectedPurposes().length;
      const selOptEl = modelSel?.selectedOptions?.[0];
      const [mode, prov, mod] = (modelSel?.value || '').split('|');
      syncDialogComfy();
      estEl.classList.remove('bad');
      if (!modelSel?.value || selOptEl?.disabled) {
        estEl.textContent = '当前所选模型不支持传入参考图，请改选支持参考图的引擎（如 ComfyUI / 云端模型）。';
        submitBtn.disabled = true;
        return;
      }
      if (!count) {
        estEl.textContent = `请至少勾选 1 个${coverMeta.unitWord}。`;
        submitBtn.disabled = true;
        return;
      }
      const { estimates, label, missing } = coverQuote(new Set(selectedPurposes()));
      submitBtn.disabled = !isTemplate && missing;
      estEl.style.whiteSpace = 'pre-line';
      estEl.textContent = isTemplate ? renderTemplateEstimate(dialog, mode, prov, mod, estimates) : label;
    };
    modelSel?.addEventListener('change', updateEstimate);
    dialog.querySelectorAll('[data-cc-purpose]').forEach((cb) => cb.addEventListener('change', updateEstimate));
    dialog.querySelector('[data-step-budget]')?.addEventListener('input', updateEstimate);
    updateEstimate();
    dialog.querySelector('[data-cc-cancel]')?.addEventListener('click', () => dialog.close());

    submitBtn?.addEventListener('click', async () => {
      if (form.saving) return;
      const picked = (modelSel?.value || '').split('|');
      const chosenPurposes = new Set(selectedPurposes());
      if (picked.length !== 3 || !chosenPurposes.size) return;
      const [execMode, providerCode, modelCode] = picked;
      const quote = coverQuote(chosenPurposes);
      if (!isTemplate && execMode === 'cloud') {
        if (quote.missing) { updateEstimate(); return; }
        const go = await confirmDanger({
          title: `按主图补全其余 ${chosenPurposes.size} 个${coverMeta.unitWord}`,
          danger: false,
          okText: '确认提交云端生图',
          body: `<p style="white-space:pre-line">${escapeHtml(quote.label)}</p>`,
        });
        if (!go || isUnmounted() || !dialog.isConnected || !submitBtn.isConnected || form.saving) return;
      }

      setSavingAsset(true);
      const oldSubmitText = submitBtn.textContent;
      const oldText = btn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = '准备中…';
      btn.disabled = true;
      btn.textContent = '准备中…';

      const current = () => !isUnmounted() && dialog.isConnected && dialog.open && store.currentId === projectId;
      const tvStyle = dialog.querySelector('[data-step-style]')?.value || projectStyle;
      const fields = dialog.querySelectorAll('.generation-steps input, .generation-steps select:not(:disabled)');
      if (isTemplate) fields.forEach((field) => { field.disabled = true; });
      let targetAsset = a;
      let navigated = false;
      try {
        // 未刷新本地 ComfyUI 时自动探测一次，确保实例与权重就绪
        if (!isTemplate && providerCode === 'comfyui' && (!models.checkpointData?.ok || (!ccCkptSel?.value && !tvCkptSel?.value))) {
          await syncComfyCheckpoint();
          if (!models.checkpointData?.ok) await syncComfyCheckpointsOnly({ force: true });
          if (isUnmounted() || !dialog.isConnected) return;
        }
        const instance = ccInstSel?.value || (!isTemplate && tvInstSel?.value);
        const chosenInstanceId = providerCode === 'comfyui' && instance ? Number(instance) : null;
        const pickedCheckpoint = (ccCkptSel && !ccCkptSel.disabled ? ccCkptSel.value : '')
          || (tvCkptSel && !tvCkptSel.disabled ? tvCkptSel.value : '');
        const chosenCheckpoint = providerCode !== 'comfyui' ? ''
          : (isTemplate ? (ccCkptSel?.value || '') : resolveSmartComfyCheckpoint(pickedCheckpoint));
        const rawLora = providerCode === 'comfyui'
          ? (ccLoraSel ? ccLoraSel.value : (tvLoraSel && !tvLoraSel.disabled ? tvLoraSel.value : ''))
          : '';
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint, models.checkpointData);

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
        const allViewSpecs = buildViewSpecs(providerCode, providerCode === 'mflux', tvStyle);
        const skippedPurpose = allViewSpecs.some((s) => s.purpose === coverPurpose) ? coverPurpose : coverMeta.primaryPurpose;
        const followSpecs = allViewSpecs.filter((s) => s.purpose !== skippedPurpose && chosenPurposes.has(s.purpose));

        const steps = coverSteps(followSpecs, {
          kind: curKind, mode: execMode, provider: providerCode, model: modelCode,
          instance: chosenInstanceId, checkpoint: chosenCheckpoint, lora: chosenLora,
          params: tplParams, image: coverRefPath,
        });
        if (!isTemplate && execMode === 'cloud') {
          for (const step of steps) {
            step.estimate = estimateForImage(execMode, providerCode, modelCode, step.params);
          }
          if (JSON.stringify(steps.map(s => s.estimate)) !== JSON.stringify(quote.estimates)) {
            throw new Error('视角或报价已变化，请重新核对费用。');
          }
        }
        const intent = isTemplate
          ? await confirmTemplate(dialog, projectId, targetAsset, steps, tvStyle, current) : null;
        if (isTemplate && (!intent || !current())) return;
        btn.textContent = '提交中…';
        submitBtn.textContent = '提交中…';
        await enqueueTurnaround(projectId, targetAsset.id, null, steps, intent);
        if (dialog.open) dialog.close();
        window.dispatchEvent(new CustomEvent('app:toast', {
            detail: {
              text: `已按主图提交其余 ${steps.length} 个${coverMeta.unitWord}，完成后将自动填入对应槽位`,
              kind: 'ok',
            },
          }));
        if (!isUnmounted()) {
          navigated = true;
          openDetail('assets', targetAsset.id);
        }
      } catch (err) {
        if (isTemplate && current()) {
          estEl.textContent = err?.message || '预览或提交失败，请重新核对输入';
          estEl.classList.add('bad');
          return;
        }
        if (dialog.open) dialog.close();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `补全视角异常：${err?.message || err || '未知错误'}`, kind: 'err' },
        }));
        if (isNew && targetAsset?.id && !isUnmounted()) {
          navigated = true;
          openDetail('assets', targetAsset.id);
        }
      } finally {
        if (isTemplate) fields.forEach((field) => { field.disabled = false; });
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
  };
  root.querySelector('[data-complete-from-cover]')?.addEventListener('click', openCoverDialog);
  root.querySelector('[data-step-template]')?.addEventListener('click', openCoverDialog);
}
