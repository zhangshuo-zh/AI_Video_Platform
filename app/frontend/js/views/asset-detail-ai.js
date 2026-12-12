import { ATTR_FIELDS_BY_KIND } from './asset-detail-form.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { confirmDanger, escapeHtml } from '../util.js';
import { ASSET_KIND_LABELS } from '../enums.js';

import { CONCEPT_BY_KIND } from './asset-detail-models.js';

// AI 回稿只写表单草稿，由表单模块管理快照和保存。
export function bindAssetAiEditor({ root, id, a, isNew, kindSel, currentKind, form }) {
  const {
    collectAppearanceAttrs, fillAppearanceAttrs, composePromptFromAttrs, recordFormSnapshot,
    promptEnField, promptEnSource, setPromptEn, onBasicFieldsChanged,
  } = form;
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
      const propDims = randKind === 'prop' ? (out.prop_dimensions || {}) : {};
      const lenEl = root.querySelector('#ad-prop-length');
      const widEl = root.querySelector('#ad-prop-width');
      const thkEl = root.querySelector('#ad-prop-thickness');
      const estEl = root.querySelector('#ad-prop-estimated');
      if (lenEl) lenEl.value = propDims.length_mm ?? '';
      if (widEl) widEl.value = propDims.width_mm ?? '';
      if (thkEl) thkEl.value = propDims.thickness_mm ?? '';
      if (estEl) estEl.checked = Boolean(propDims.is_estimated);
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

  return {
    updateConcept(concept) {
      if (randThemeInput) randThemeInput.placeholder = concept.theme;
      if (randBtn && !randAbort) randBtn.textContent = `随机生成${concept.term}`;
    },
    dispose() { randAbort?.abort(); },
  };
}
