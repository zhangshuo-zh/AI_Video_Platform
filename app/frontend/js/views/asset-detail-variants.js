import { buildPropUseStatePrompt } from './asset-view-plan.js';
import { deleteNamedVariant } from './asset-variant-delete.js';
import { referenceDialog } from './asset-reference-actions.js';
import { PROP_USE_STATE_SLOT } from './asset-reference-slots.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { confirmDanger, escapeHtml, formatMoney, run } from '../util.js';
import { attachEngineFilter } from '../engine-model-picker.js';
import { HEALTH_LABEL } from '../validation.js';
import { openDetail } from '../router.js';
import { PROP_FOLLOWUP_PROMPTS, buildCharacterBackPrompt, buildCharacterCloseupPrompt, buildCharacterSidePrompt, characterComfySize } from '../asset-slots.js';

const SCENE_VARIANT_DESCRIPTION_INSTRUCTION = [
  '把【形态名称】和【变化描述草稿】整理成60～180字中文参考图编辑指令。开头先写必须画出的变化，逐项保留用户点名的要素。',
  '用“点燃”“新增”“加深”等动作写清变化对象、画面位置和可见结果。描述火光时，写出画内可见的火源或火焰、位置和颜色，再写它照亮的物体或表面。明确要求画外光源时，写清入光方向和受光范围。',
  '要求变更机位或景别时，明确新的机位、高低和朝向。只改光照、天气或战损状态时，沿用底图机位和构图。',
  '最后简述要保留的固定建筑、地形、地标和画风，保留原场景空间关系，避免复述整份基础设定。输出一段可直接生图的文本。',
].join('');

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

export function bindAssetVariants({
  root, cache, a, projectId, currentKind, refresh, setAssetDetailSection, clearNotice,
  pendingJobs, saveTurnaroundPending, enqueueTurnaround, generation,
}) {
  const {
    tvInstSel, tvCkptSel, tvLoraSel, renderDialogComfyFields, mountDialogComfyController,
    estimateForImage, resolveSmartComfyCheckpoint, resolveAutoLora,
  } = generation;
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
      setAssetDetailSection('profile');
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
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint, generation.checkpointData);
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
              ...characterComfySize(curKind, chosenCheckpoint, '封面定妆'),
              ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
              ...(chosenLora ? { lora: chosenLora, lora_strength: 0.55 } : {}),
            },
            estimate,
            user_confirmed_cloud: execMode === 'cloud',
          }]);
          dialog.close();
          clearNotice();
          setAssetDetailSection('profile');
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
      const pendingTurnaroundJobs = pendingJobs();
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
        setAssetDetailSection('profile');
        refresh();
      }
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
              key: 'side', purpose: '侧面90°', label: '侧面90°（单人纯侧）', width: 768, height: 1024,
              prompt: buildCharacterSidePrompt(genderWord),
            },
            {
              key: 'back', purpose: '背面180°', label: '背面180°（单人背面）', width: 768, height: 1024,
              prompt: buildCharacterBackPrompt(genderWord),
            },
            {
              key: 'closeup', purpose: '面部特写', label: '面部特写', width: 1024, height: 1024,
              prompt: buildCharacterCloseupPrompt(genderWord, true),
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
        const chosenLora = resolveAutoLora(rawLora, curKind, tvStyle, chosenCheckpoint, generation.checkpointData);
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
                ...characterComfySize(curKind, chosenCheckpoint, sp.purpose),
                ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
                ...(chosenLora ? { lora: chosenLora, lora_strength: 0.55 } : {}),
              },
              estimate,
              user_confirmed_cloud: execMode === 'cloud',
          }));
          await enqueueTurnaround(projectId, a.id, v.id, steps);
          dialog.close();
          clearNotice();
          setAssetDetailSection('profile');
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
}
