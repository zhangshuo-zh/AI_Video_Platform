import { submitTextJob } from '../submission.js';
import { editor, selection } from './writing-state.js';
import { confirmDanger, bindModalDismiss, escapeHtml } from '../util.js';
import { modelGridHtml, syncModelGrid } from './writing-model-picker.js';
import { AI_OPS, AI_PRESETS, renderPresetRowHtml, loadCustomPresets, bindPresetRow } from './writing-presets.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { charCount, isAiTerminal } from './writing-shared.js';
import { paintAssetPicker, paintReferencePicker } from './writing-context-picker.js';
import { documentPriceHtml } from './writing-pricing.js';
import { publicStatus } from '../validation.js';
import { setSub } from '../navstate.js';
import { openDetail } from '../router.js';

/**
 * AI 操作（W11）。一次操作只活在一个 `ai` 对象里：
 *
 * - 打开弹窗时就把选区抄下来（`start/end/text`）。弹窗盖住正文之后，
 *   人不能再改选区，偏移必须固定在这份快照上，否则预览与写回会错位。
 * - `jobId` 一旦拿到就只认它：轮询、预览、应用都带着同一个号，
 *   页面重绘不会把"正在跑的那一条"弄丢。
 * - 关弹窗一定清定时器。留着的话，人已经走了，后台还在每 1.5 秒打一次接口。
 */
let ai = null;
let aiOptionsSeq = 0;
const AI_POLL_MS = 1500;

/**
 * AI 弹窗的外壳。里面的内容分两幕：先填要求与确认计价，提交后原地换成
 * 预览（diff + 应用）。为什么不另开一个弹窗：换窗会让人以为"刚才那一步
 * 已经写进去了"，而实际上正文此刻一个字都没动。
 */

function bindRewrite(root, ta, docId) {
  /* ---------- AI 改写（W11） ---------- */
  const aiModal = root.querySelector('#ai-modal');
  if (aiModal) {
    const openAi = async () => {
      if (!String(ta.value || '').trim()) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: {
            text: '当前正文还是空的：请点左侧分集右侧的「+」，用「AI 起草」生成本集初稿',
            kind: 'info',
          },
        }));
        return;
      }
      // 有没保存的改动先问一句：AI 以**盘上**正文为基准，
      // 直接提交再应用，编辑器里那些字会被覆盖，而后端从来没收到过它们。
      if (editor.dirty && !(await confirmDanger({
        title: '先保存再做 AI',
        body: '这一份还有<b>没保存的改动</b>。AI 读的是工作区里那一份；'
            + '直接开始的话，应用结果时这些改动会被覆盖。',
        okText: '丢掉改动，继续',
      }))) return;
      const start = ta.selectionStart ?? 0;
      const end = ta.selectionEnd ?? 0;
      const selected = ta.value.slice(start, end);
      const docTitle = root.querySelector('.card-head h2')?.textContent?.trim() || '未命名';
      const epAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
      const currentEpId = epAttr ? Number(epAttr) : null;
      closeAi();
      ai = {
        docId,
        docTitle,
        scriptTitle: `${docTitle}（剧本）`.slice(0, 80),
        operation: 'polish',
        scope: selected.trim() ? 'selection' : 'document',
        start, end, text: selected,
        instruction: '',
        assetIds: [],
        availableAssets: [],
        assetsLoaded: false,
        assetsTouched: false,
        includeDefaultAffixes: true,
        provider: null,
        model: null,
        availableModels: [],
        loadingModel: false,
        refDocIds: [],
        refDocs: [],
        refDocsLoaded: false,
        refDocsTouched: false,
        currentEpId,
        options: null,
        error: '',
        jobId: null, preview: null, timer: null, busy: false,
      };
      aiModal.hidden = false;
      paintAiForm(root);
      loadAiRefDocs(root);
    };
    root.querySelector('#doc-ai')?.addEventListener('click', openAi);
    aiModal.addEventListener('click', (e) => {
      if (e.target === aiModal) closeAi();
    });
    bindModalDismiss(aiModal, closeAi);
  }
}

function closeAi() {
  if (ai?.timer) clearTimeout(ai.timer);
  ai = null;
  const modal = document.getElementById('ai-modal');
  if (modal) modal.hidden = true;
}

function aiModelGridHtml() {
  return modelGridHtml('ai', ai);
}

/** 选型只更新卡片、报价状态和操作栏，不重画指令与上下文表单。 */
function syncAiModelView(root, { repaintModels = false } = {}) {
  if (!ai) return;
  syncModelGrid(root, 'ai', ai.loadingModel, ai,
    repaintModels ? aiModelGridHtml() : undefined);
  const loading = root.querySelector('#ai-model-loading');
  if (loading) loading.textContent = ai.loadingModel ? '正在更新模型与报价…' : '';
  const priceBox = root.querySelector('#ai-price');
  if (priceBox) priceBox.classList.toggle('is-loading', ai.loadingModel);
  const priceLabel = root.querySelector('#ai-price-label');
  if (priceLabel) priceLabel.textContent = ai.options?.execution_mode === 'local' ? '运行方式与健康' : '费用预估';
  const confirmWrap = root.querySelector('#ai-confirm-wrap');
  if (confirmWrap) confirmWrap.hidden = ai.options?.execution_mode === 'local';
  const btn = root.querySelector('#ai-submit');
  if (btn) btn.disabled = ai.loadingModel || !ai.options || ai.options.health_state !== 'ok';
}

function selectAiModel(root, provider, model) {
  if (!ai || ai.loadingModel) return;
  if (ai.options && provider === ai.provider && model === ai.model) return;
  ai.provider = provider;
  ai.model = model;
  ai.loadingModel = true;
  ai.error = '';
  syncAiModelView(root);
  loadAiOptions(root);
}

/** 弹窗第一幕：操作、范围、附加要求、计价与确认。 */
function paintAiForm(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  if (!body || !actions || !ai) return;
  body.innerHTML = `
    <p class="modal-meta u-m-0">提交后先预览 diff，<b>确认前正文不变</b>；应用后写入工作区并生成 Git 提交。</p>

    <div class="ai-form-row">
      <span class="modal-label">操作</span>
      <div class="ai-ops" id="ai-ops">
        ${Object.entries(AI_OPS).map(([key, info]) => `
          <button type="button" class="chip ${key === ai.operation ? 'blue' : 'plain'}"
                  data-ai-op="${key}">${info.label}</button>`).join('')}
      </div>
    </div>

    <div class="ai-form-row">
      <span class="modal-label">处理范围</span>
      <div class="ai-ops" id="ai-scopes">
        <button type="button" class="chip plain" data-ai-scope="document">整篇</button>
        <button type="button" class="chip plain" data-ai-scope="selection"
                ${ai.text.trim() ? '' : 'disabled title="先在正文里选中一段"'}>选中段落</button>
      </div>
    </div>
    <p class="modal-meta ai-scope-note" id="ai-scope-note"></p>

    <label class="modal-label" for="ai-instruction">附加要求（可选，最多 2000 字）</label>
    <div id="ai-presets-wrap"></div>
    <textarea id="ai-instruction" class="ctl" rows="2" maxlength="2000"
              placeholder="例如：保留第一人称；对白更口语；不要新增人物">${escapeHtml(ai.instruction)}</textarea>

    <div class="ai-ctx-box" id="ai-ctx-box">
      <div class="ai-ctx-head">
        <span>上下文注入</span>
        <span class="t-dim" id="ai-ctx-summary">未附加</span>
      </div>
      <div class="ai-ctx-row">
        <div class="ai-ctx-row-head">
          <span class="ai-ctx-sublabel">资产设定</span>
          <div class="ai-ctx-head-right" id="ai-asset-head-right"></div>
        </div>
        <div id="ai-ctx-assets"></div>
        <label class="ai-ctx-affix-toggle" id="ai-ctx-affix-wrap" hidden>
          <input type="checkbox" id="ai-inc-default-affixes">
          <span id="ai-ctx-affix-label"></span>
        </label>
      </div>
      <div class="ai-ctx-row">
        <div class="ai-ctx-row-head">
          <span class="ai-ctx-sublabel">参考文档（最多 2 篇）</span>
        </div>
        <div id="ai-ref-docs"></div>
      </div>
    </div>

    <div class="ai-price-head ex-model-heading">
      <span class="modal-label">模型选型</span>
      <span class="t-dim ex-model-loading" id="ai-model-loading"></span>
    </div>
    <div class="ex-model-grid ai-model-grid" id="ai-model-grid" aria-label="AI 改写模型"
         aria-busy="false">${aiModelGridHtml()}</div>
    <div class="ai-price-head">
      <span class="modal-label" id="ai-price-label">费用预估</span>
    </div>
    <div id="ai-price" class="ai-price-compact"><span class="t-dim">正在取计价…</span></div>
    <p class="modal-err" id="ai-error">${escapeHtml(ai.error)}</p>`;
  actions.innerHTML = `
    <div class="ai-actions-bar">
      <label class="ai-confirm-inline" id="ai-confirm-wrap">
        <input type="checkbox" id="ai-confirm">
        <span>我确认这次按供应商计费（云端调用）</span>
      </label>
      <div class="ai-actions-btns">
        <button class="btn" id="ai-cancel">取消</button>
        <button class="btn primary" id="ai-submit" disabled>提交并预览</button>
      </div>
    </div>`;

  body.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.addEventListener('click', () => {
      ai.operation = btn.dataset.aiOp;
      if (AI_OPS[ai.operation].scope === 'document') ai.scope = 'document';
      ai.options = null;
      syncAiForm(root);
      paintAiAssets(root);
      loadAiOptions(root);
    });
  });
  body.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.disabled) return;
      ai.scope = btn.dataset.aiScope;
      ai.options = null;
      syncAiForm(root);
      loadAiOptions(root);
    });
  });
  body.querySelector('#ai-model-grid')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ai-model-card]');
    if (!btn) return;
    selectAiModel(root, btn.dataset.aiProvider, btn.dataset.aiModel);
  });
  body.querySelector('#ai-instruction')?.addEventListener('input', (e) => {
    ai.instruction = e.target.value;
  });
  body.querySelector('#ai-inc-default-affixes')?.addEventListener('change', (e) => {
    if (!ai) return;
    ai.includeDefaultAffixes = e.target.checked;
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
  actions.querySelector('#ai-cancel')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-submit')?.addEventListener('click', () => submitAi(root));
  syncAiForm(root);
  paintAiAssets(root);
  paintAiRefDocs(root);
  updateAiCtxSummary(root);
  loadAiOptions(root);
}

async function loadAiRefDocs(root) {
  if (!ai || !store.currentId) return;
  const activeDocId = ai.docId;
  try {
    const docs = await api.documents(store.currentId);
    if (!ai || ai.docId !== activeDocId) return;
    const curDoc = docs.find((d) => d.id === activeDocId);
    const curEpSeq = curDoc?.episode_seq ?? null;
    const rankDoc = (d) => {
      if (d.episode_id == null) return [0, 0, d.id];
      if (curEpSeq != null && d.episode_seq != null && d.episode_seq < curEpSeq) {
        return [1, -(d.episode_seq || 0), d.id];
      }
      return [2, d.episode_seq || 0, d.id];
    };
    ai.refDocs = docs
      .filter((d) => d.id !== activeDocId)
      .sort((a, b) => {
        const ra = rankDoc(a);
        const rb = rankDoc(b);
        return ra[0] - rb[0] || ra[1] - rb[1] || ra[2] - rb[2];
      });
    ai.refDocsLoaded = true;
    const shouldAutoPick = !ai.refDocsTouched
      && (!ai.refDocIds || ai.refDocIds.length === 0)
      && (ai.operation === 'continue' || charCount(editor.draft ?? '') === 0);
    const sharedDoc = shouldAutoPick ? ai.refDocs.find((d) => d.episode_id == null) : null;
    if (sharedDoc) {
      // 空白稿、起草与续写先带一份全项目总纲；人一旦手动改过，就不再替人选择。
      ai.refDocIds = [sharedDoc.id];
      ai.options = null;
      paintAiRefDocs(root);
      updateAiCtxSummary(root);
      loadAiOptions(root);
      return;
    }
    paintAiRefDocs(root);
  } catch {
    if (!ai || ai.docId !== activeDocId) return;
    ai.refDocs = [];
    ai.refDocsLoaded = true;
    paintAiRefDocs(root);
  }
}

function paintAiAssets(root) {
  const wrap = root.querySelector('#ai-ctx-assets');
  if (!wrap || !ai) return;

  const defaultAffixCount = Number(ai.options?.default_affix_count || 0);
  const showAffixes = ai.operation === 'prompt' && defaultAffixCount > 0;
  const affixWrap = root.querySelector('#ai-ctx-affix-wrap');
  if (affixWrap) {
    affixWrap.hidden = !showAffixes;
    const checkbox = affixWrap.querySelector('#ai-inc-default-affixes');
    if (checkbox) checkbox.checked = Boolean(ai.includeDefaultAffixes);
    const label = affixWrap.querySelector('#ai-ctx-affix-label');
    if (label) label.textContent = `带入项目默认画风词缀（${defaultAffixCount} 项）`;
  }
  paintAssetPicker(root, 'ai', ai, () => {
    paintAiAssets(root);
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
}

function paintAiRefDocs(root) {
  paintReferencePicker(root, 'ai', ai, () => {
    paintAiRefDocs(root);
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
}

function updateAiCtxSummary(root, optionsData = null) {
  const el = root.querySelector('#ai-ctx-summary');
  if (!el || !ai) return;
  const parts = [];
  const assetCount = (ai.assetIds || []).length;
  if (assetCount > 0) parts.push(`资产 ${assetCount} 项`);
  const defaultAffixCount = Number(
    optionsData?.default_affix_count ?? ai.options?.default_affix_count ?? 0,
  );
  if (ai.operation === 'prompt' && ai.includeDefaultAffixes && defaultAffixCount > 0) {
    parts.push('默认画风');
  }
  const refN = (ai.refDocIds || []).length;
  if (refN > 0) parts.push(`${refN} 篇参考`);
  const ctxChars = Number(optionsData?.context_chars ?? ai.options?.context_chars ?? 0);
  const suffix = ctxChars > 0 ? `（约 +${ctxChars.toLocaleString()} 字）` : '';
  el.textContent = `${parts.length ? parts.join(' + ') : '未附加'}${suffix}`;
}

/** 只改选中态与提示，不重画输入框——重画会把刚写的附加要求洗掉。 */
function syncAiForm(root) {
  if (!ai) return;
  const info = AI_OPS[ai.operation];
  const locked = info.scope === 'document';
  root.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.className = `chip ${btn.dataset.aiOp === ai.operation ? 'blue' : 'plain'}`;
  });
  root.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    const on = btn.dataset.aiScope === ai.scope;
    btn.className = `chip ${on ? 'blue' : 'plain'}`;
    if (btn.dataset.aiScope === 'selection') btn.disabled = locked || !ai.text.trim();
  });
  const note = root.querySelector('#ai-scope-note');
  if (note) {
    const docChars = charCount(editor.draft ?? '');
    note.classList.remove('is-warn');
    note.textContent = locked
      ? `${info.label}固定处理整篇：${info.hint}`
      : (ai.scope === 'selection'
          ? `只处理选中的 ${charCount(ai.text)} 字：${info.hint}`
          : `处理整篇 ${docChars} 字：${info.hint}`);
  }
  const presetWrap = root.querySelector('#ai-presets-wrap');
  const instTa = root.querySelector('#ai-instruction');
  if (presetWrap && instTa) {
    const presets = AI_PRESETS[ai.operation] || [];
    presetWrap.innerHTML = renderPresetRowHtml(presets, loadCustomPresets('ai'), instTa.value);
    bindPresetRow(presetWrap, instTa, {
      scopeKey: 'ai',
      onUpdate: (v) => { if (ai) ai.instruction = v; },
      rerender: () => syncAiForm(root),
    });
  }
}

async function loadAiOptions(root) {
  if (!ai) return;
  const box = root.querySelector('#ai-price');
  if (!box) return;
  const targetAi = ai;
  const seq = ++aiOptionsSeq;
  targetAi.loadingModel = true;
  syncAiModelView(root);
  // 已有报价时原地保持占位，避免清空成一行「正在取计价…」导致弹窗先塌陷再撑开闪烁
  if (!box.querySelector('.ai-price-summary')) {
    box.innerHTML = '<span class="t-dim">正在取计价…</span>';
  }
  try {
    const data = await api.docAiOptions(targetAi.docId, {
      operation: targetAi.operation, scope: targetAi.scope,
      start: targetAi.start, end: targetAi.end, selection_text: targetAi.text,
      asset_filter: true,
      asset_ids: [...(targetAi.assetIds || [])],
      include_assets: targetAi.operation === 'prompt' && Boolean(targetAi.includeDefaultAffixes),
      ref_doc_ids: targetAi.refDocIds || [],
      provider: targetAi.provider,
      model: targetAi.model,
    });
    // 期间切了文档或换了操作/上下文：旧请求的成功响应不能污染新弹窗或新报价
    if (ai !== targetAi || aiOptionsSeq !== seq || !box.isConnected) return;
    targetAi.options = data;
    targetAi.provider = data.provider;
    targetAi.model = data.model;
    targetAi.availableModels = Array.isArray(data.available_models) ? data.available_models : [];
    targetAi.loadingModel = false;
    let shouldReloadForAssets = false;
    if (!targetAi.assetsLoaded) {
      targetAi.availableAssets = Array.isArray(data.available_assets) ? data.available_assets : [];
      targetAi.assetsLoaded = true;
      if (!targetAi.assetsTouched && targetAi.availableAssets.length > 0) {
        const matched = targetAi.availableAssets.filter(
          (a) => a.is_linked || (a.name && (editor.draft || '').includes(a.name)),
        );
        if (matched.length >= 1) {
          targetAi.assetIds = matched.slice(0, 50).map((a) => a.id);
        } else if (targetAi.availableAssets.length <= 8
                   && ['draft', 'continue', 'script'].includes(targetAi.operation)) {
          targetAi.assetIds = targetAi.availableAssets.map((a) => a.id);
        }
        shouldReloadForAssets = targetAi.assetIds.length > 0;
      }
    }
    paintAiAssets(root);
    const wasOpen = Boolean(box.querySelector('details.ai-price-details')?.open);
    box.innerHTML = aiPriceHtml(data, wasOpen);
    updateAiCtxSummary(root, data);
    syncAiModelView(root, { repaintModels: true });
    if (shouldReloadForAssets) loadAiOptions(root);
  } catch (err) {
    if (ai !== targetAi || aiOptionsSeq !== seq || !box.isConnected) return;
    targetAi.options = null;
    targetAi.loadingModel = false;
    if (!targetAi.assetsLoaded) {
      targetAi.availableAssets = [];
      targetAi.assetsLoaded = true;
      paintAiAssets(root);
    }
    box.innerHTML = `<span class="t-bad">${escapeHtml('取不到计价：' + err.message)}</span>`;
    updateAiCtxSummary(root);
    syncAiModelView(root);
  }
}

function aiPriceHtml(o, detailsOpen) {
  return documentPriceHtml(o, 'ai', detailsOpen);
}

async function submitAi(root) {
  if (!ai || ai.busy || ai.loadingModel) return;
  const errEl = root.querySelector('#ai-error');
  const setErr = (text) => { if (errEl) errEl.textContent = text; };
  if (!ai.options) { setErr('计价还没取到，稍等一下再提交'); return; }
  if (ai.options.health_state !== 'ok') {
    setErr(`文本 provider 现在不可用：${ai.options.health_detail}`);
    return;
  }
  const o = ai.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !root.querySelector('#ai-confirm')?.checked) {
    setErr('先勾选"确认按供应商计费"，再提交');
    return;
  }
  const owner = ai;
  ai.busy = true;
  const btn = root.querySelector('#ai-submit');
  if (btn) btn.disabled = true;
  setErr('');
  try {
    const job = await submitTextJob(owner, api.docAiSubmit, owner.docId, {
      operation: ai.operation,
      instruction: ai.instruction,
      scope: ai.scope,
      start: ai.start,
      end: ai.end,
      selection_text: ai.text,
      asset_ids: [...(ai.assetIds || [])],
      include_assets: ai.operation === 'prompt' && Boolean(ai.includeDefaultAffixes)
        && (ai.options?.default_affix_count || 0) > 0,
      ref_doc_ids: [...(ai.refDocIds || [])],
      ...(ai.provider && ai.model ? { provider: ai.provider, model: ai.model } : {}),
      // 云端：数量与单价来自服务端刚才那份报价；本地：不计费
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity, unit: o.unit,
        unit_price_micros: o.unit_price_micros, currency: o.currency,
        source: o.source,
      },
      user_confirmed_cloud: !isLocal,
    });
    if (owner !== ai || !root.isConnected) return;
    ai.jobId = job.job_id;
    ai.preview = { ...job, can_apply: false, conflict: false, diff: '', content: '',
                   note: '作业已排队，原文现在一个字都没变。' };
    paintAiPreview(root);
    pollAi(root, ai.docId, job.job_id);
  } catch (err) {
    if (owner === ai) setErr(err.message);
  } finally {
    owner.busy = false;
    if (owner === ai && btn) btn.disabled = false;
  }
}

/** 第二幕：作业状态与 diff。轮询期间每一拍都重画这一块。 */
function paintAiPreview(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  const head = root.querySelector('#ai-head');
  if (!body || !actions || !ai) return;
  const p = ai.preview || {};
  const done = p.status === 'succeeded';
  const terminal = isAiTerminal(p.status);
  const op = p.operation || ai.operation;
  const canSaveScript = done && op === 'scriptify' && Boolean(p.content);
  const isPromptOp = done && op === 'prompt' && Boolean(p.content);
  const canCopy = done && Boolean(p.content);
  const preferCopy = canSaveScript || isPromptOp;
  if (head) head.textContent = `AI ${p.operation_label || AI_OPS[ai.operation]?.label || '改写'} · 作业 #${ai.jobId}`;

  const tone = p.status === 'succeeded' ? 'green'
    : p.status === 'failed' || p.status === 'cancelled' ? 'red' : 'blue';
  body.innerHTML = `
    <p class="modal-meta">结果先放在这里对照，<b>还没有写进正文</b>。
      ${canSaveScript
        ? '剧本化推荐点击「另存为新剧本」，保留小说原稿不覆盖。'
        : (isPromptOp
            ? '提炼出的镜头提示词建议点击「复制结果」使用，避免误覆盖原文。'
            : '应用后写工作区并生成一次 Git 提交；失败时原文保持不动。')}</p>
    <div class="ai-status">
      <span class="chip ${tone}" title="${escapeHtml(p.status_label || p.status || '')}">${escapeHtml(publicStatus(p.status || 'queued'))}</span>
      ${p.base_version ? `<span class="t-dim">基线 ${escapeHtml(String(p.base_version).slice(0, 18))}…</span>` : ''}
      ${!terminal ? '<span class="t-dim">worker 正在跑，界面每 1.5 秒问一次</span>' : ''}
    </div>
    ${p.note ? `<p class="modal-meta">${escapeHtml(p.note)}</p>` : ''}
    ${p.error_message ? `<p class="modal-err">${escapeHtml(p.error_message)}</p>` : ''}
    ${ai.error ? `<p class="modal-err">${escapeHtml(ai.error)}</p>` : ''}
    ${p.diff ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.diff)}</pre>`
      : (canSaveScript || isPromptOp ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.content)}</pre>` : '')}
    ${done && p.can_apply ? `<p class="modal-meta">应用后约 ${p.applied_chars} 字
      （AI 结果 ${p.result_chars} 字，盘上原文 ${p.base_chars} 字）。</p>` : ''}
    ${canSaveScript ? `
      <label class="modal-label" for="ai-script-title">新剧本标题（自动继承当前分集）</label>
      <input id="ai-script-title" class="ctl" maxlength="80" value="${escapeHtml(ai.scriptTitle || '')}"
             placeholder="例如 第一章（剧本）">` : ''}`;

  actions.innerHTML = `
    <button class="btn" id="ai-close">关闭</button>
    ${terminal ? '<button class="btn" id="ai-again">改一下再试</button>' : ''}
    ${canCopy ? `<button class="btn ${isPromptOp ? 'primary' : ''}" id="ai-copy-result">复制结果</button>` : ''}
    ${canSaveScript ? '<button class="btn primary" id="ai-save-script">另存为新剧本</button>' : ''}
    ${done && p.can_apply ? `<button class="btn ${preferCopy ? '' : 'primary'}" id="ai-apply">${preferCopy ? '覆盖原文档' : '应用并提交'}</button>` : ''}`;
  body.querySelector('#ai-script-title')?.addEventListener('input', (e) => {
    if (ai) ai.scriptTitle = e.target.value;
  });
  actions.querySelector('#ai-close')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-copy-result')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(p.content);
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '已将 AI 结果复制到剪贴板', kind: 'ok' },
      }));
    } catch {
      ai.error = '浏览器禁止访问剪贴板，请手动在预览区复制';
      paintAiPreview(root);
    }
  });
  actions.querySelector('#ai-again')?.addEventListener('click', () => {
    if (!ai) return;
    ai.jobId = null; ai.preview = null; ai.error = '';
    if (root.querySelector('#ai-head')) root.querySelector('#ai-head').textContent = 'AI 改写';
    paintAiForm(root);
  });
  actions.querySelector('#ai-save-script')?.addEventListener('click', () => saveAiAsScript(root));
  actions.querySelector('#ai-apply')?.addEventListener('click', () => applyAi(root));
}

async function pollAi(root, docId, jobId) {
  if (!ai || ai.jobId !== jobId) return;
  // 人已经切到别的页：这一块 DOM 不在页面上了，继续轮询只会白打接口。
  // 判活要问弹窗自己还挂不挂着——`root` 是共用的 `#view-root`，换页时它一直
  // 待在 `document.body` 里，原来那句 `contains(root)` 永远为真，等于没判。
  const modal = root.querySelector('#ai-modal');
  if (!modal || !modal.isConnected) { closeAi(); return; }
  try {
    const data = await api.docAiJob(docId, jobId);
    if (!ai || ai.jobId !== jobId) return;
    ai.preview = data;
    paintAiPreview(root);
    if (!isAiTerminal(data.status)) {
      ai.timer = setTimeout(() => pollAi(root, docId, jobId), AI_POLL_MS);
    }
  } catch (err) {
    if (!ai || ai.jobId !== jobId) return;
    ai.error = `查不到作业状态：${err.message}`;
    paintAiPreview(root);
  }
}

async function saveAiAsScript(root) {
  if (!ai || ai.busy || !ai.jobId) return;
  ai.busy = true;
  ai.error = '';
  const btn = root.querySelector('#ai-save-script');
  if (btn) { btn.disabled = true; btn.textContent = '正在创建剧本…'; }
  try {
    const out = await api.docAiApply(ai.docId, ai.jobId, {
      mode: 'save_as_script',
      title: (ai.scriptTitle || '').trim(),
    });
    editor.draft = null; editor.draftFor = null; editor.draftVersion = null;
    editor.serverCopy = null; editor.dirty = false; editor.lockWarn = '';
    const newId = out.created_doc_id || out.id;
    const newTitle = out.created_doc_title || ai.scriptTitle || '新剧本';
    selection.pickedDocId = newId;
    editor.notice = `AI 剧本化已另存为新剧本《${newTitle}》，原文档保持不变`;
    closeAi();
    setSub('writing', 1);
    openDetail('writing', newId);
  } catch (err) {
    ai.busy = false;
    ai.error = err.message;
    paintAiPreview(root);
  }
}

async function applyAi(root) {
  if (!ai || ai.busy || !ai.jobId) return;
  ai.busy = true;
  ai.error = '';
  const btn = root.querySelector('#ai-apply');
  if (btn) { btn.disabled = true; btn.textContent = '正在写回…'; }
  try {
    const out = await api.docAiApply(ai.docId, ai.jobId);
    const label = out.operation_label || '改写';
    // 不自己拼"应用后的正文"：让下一次 render 重新读盘。
    // 把三件缓存清空就够了——服务端那份才是唯一的真相。
    editor.draft = null; editor.draftFor = null; editor.draftVersion = null;
    editor.serverCopy = null; editor.dirty = false; editor.lockWarn = '';
    const short = (out.git_commit || '').slice(0, 8);
    editor.notice = `AI ${label}已应用并提交${short ? `（${short}）` : ''}`;
    closeAi();
    window.dispatchEvent(new CustomEvent('app:refresh'));
  } catch (err) {
    ai.busy = false;
    ai.error = err.status === 423
      ? `${err.message}。等对方保存或锁过期，再点一次应用。`
      : err.status === 409
        ? `${err.message}。原文没有动，重新跑一次更稳。`
        : err.message;
    paintAiPreview(root);
  }
}

export { closeAi, bindRewrite };
