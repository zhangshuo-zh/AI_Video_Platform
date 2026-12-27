import { gotoEntry } from '../goto.js';
import { submitTextJob } from '../submission.js';
import { editor, clearEditor } from './writing-state.js';
import { confirmDanger, bindModalDismiss, escapeHtml } from '../util.js';
import { modelGridHtml, syncModelGrid } from './writing-model-picker.js';
import { AI_OPS, AI_PRESETS, renderPresetRowHtml, loadCustomPresets, bindPresetRow } from './writing-presets.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { isAiTerminal } from './writing-shared.js';
import { paintAssetPicker, paintReferencePicker } from './writing-context-picker.js';
import { documentPriceHtml } from './writing-pricing.js';
import { rememberAdaptation } from './novel-script.js';
import { publicStatus } from '../validation.js';
import {
  scriptContext, rewriteScope, chooseScope, writeMode, writeLabel, scriptPresets,
  showScriptScope, markScriptReference, scriptReceipt, checkScriptReference,
} from './script-ai.js';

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

// textarea 按 UTF-16 定位，后端按 Unicode 码点。重复语句不能靠正文检索兜底。
const points = (text) => Array.from(text).length;
const sameView = (owner) => owner && !owner.signal?.aborted && owner.modal.isConnected
  && owner.ta.isConnected && editor.draftFor === owner.docId && owner.project === store.currentId
  && owner.user === store.user?.id && !store.switchingProject;
const active = (owner) => owner === ai && sameView(owner);
const unchanged = (owner) => !editor.dirty && editor.draftVersion === owner.version
  && owner.ta.value === owner.source;

function bindRewrite(root, ta, docId, save, signal) {
  const modal = root.querySelector('#ai-modal');
  if (!modal) return;
  const view = { docId, ta, modal, signal, project: store.currentId, user: store.user?.id };
  let opening = false;
  const openAi = async (event) => {
    if (opening || ai?.busy || !sameView(view)) return;
    const source = ta.value;
    if (!source.trim()) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '请先写一点正文，或从分集旁的「+」进入 AI 起草。', kind: 'info' },
      }));
      return;
    }
    const offset = ta.selectionStart;
    const selected = source.slice(offset, ta.selectionEnd);
    opening = true;
    try {
      if (editor.dirty) {
        const ok = await confirmDanger({
          title: '保存正文后继续？',
          body: 'AI 将读取保存后的内容。保存会提交当前修改，回稿仍需你确认后才能写入。',
          okText: '保存并继续', danger: false, scope: ta, returnFocus: event.currentTarget,
        });
        if (!ok || !sameView(view) || ta.value !== source || !(await save())) return;
      }
      if (!sameView(view) || editor.dirty || ta.value !== source) return;
      const start = points(source.slice(0, offset));
      const selection = { start, end: start + points(selected), text: selected };
      const script = ta.closest('.sp-view') ? scriptContext(root, source, offset, selection) : null;
      const scope = selected.trim() ? 'selection' : 'document';
      const heading = root.querySelector('#doc-editor-title');
      const docTitle = heading?.textContent?.trim() || '未命名';
      closeAi();
      ai = {
        ...view, source, version: editor.draftVersion,
        docTitle, episode: Number(heading?.dataset.docEp) || null,
        scriptTitle: `${docTitle}${script ? '（改编稿）' : '（剧本）'}`.slice(0, 80),
        operation: 'polish',
        scope, preferredScope: scope,
        ...selection, script,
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
        options: null,
        error: '',
        jobId: null, preview: null, timer: null, busy: false,
      };
      modal.hidden = false;
      paintAiForm(root);
      loadAiRefDocs(root);
    } finally {
      opening = false;
    }
  };
  root.querySelector('#doc-ai')?.addEventListener('click', openAi, { signal });
  const dismiss = () => { if (ai?.modal === modal && !ai.busy) closeAi(); };
  modal.addEventListener('click', (e) => {
    if (e.target === modal) dismiss();
  }, { signal });
  bindModalDismiss(modal, dismiss);
  signal?.addEventListener('abort', () => {
    if (ai?.modal === modal) closeAi();
  }, { once: true });
}

function closeAi() {
  if (!ai) return;
  clearTimeout(ai.timer);
  ai.modal.hidden = true;
  ai.modal.querySelector('#ai-body').replaceChildren();
  ai.modal.querySelector('#ai-actions').replaceChildren();
  ai = null;
}

function aiScope(state) {
  return state.scope === 'selection'
    ? { scope: state.scope, start: state.start, end: state.end, selection_text: state.text }
    : { scope: state.scope, start: 0, end: 0, selection_text: '' };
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
  const estimate = root.querySelector('#script-ai-estimate');
  if (estimate) {
    // 手机端报价和确认可能分处两屏，沿用报价栏已格式化的金额，更新中不沿用旧价。
    const cost = !ai.loadingModel && ai.options?.execution_mode !== 'local'
      && priceBox?.querySelector('.ai-price-cost b')?.textContent;
    estimate.textContent = cost ? '预计 ' + cost : '';
  }
  const btn = root.querySelector('#ai-submit');
  const waitingRefs = ai.operation === 'continue' && !ai.refDocsLoaded && !ai.refDocsError;
  const ready = !waitingRefs && !ai.loadingModel && !ai.busy && ai.options?.health_state === 'ok';
  const consent = root.querySelector('#ai-confirm');
  if (consent) consent.disabled = !ready;
  if (btn) btn.disabled = !ready || (ai.options.execution_mode !== 'local' && !consent?.checked);
  const refresh = root.querySelector('#ai-refresh');
  if (refresh) refresh.disabled = ai.busy || ai.loadingModel;
}

function selectAiModel(root, provider, model) {
  if (!ai || ai.busy || ai.loadingModel) return;
  if (ai.options && provider === ai.provider && model === ai.model) return;
  ai.provider = provider;
  ai.model = model;
  loadAiOptions(root);
}

/** 弹窗第一幕：操作、范围、附加要求、计价与确认。 */
function paintAiForm(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  if (!body || !actions || !ai) return;
  root.querySelector('#ai-head').textContent = ai.script ? 'AI 改编' : 'AI 改写';
  body.inert = false;
  body.scrollTop = 0;
  body.innerHTML = `
    <div class="rewrite-grid">
    <section class="rewrite-main">
    <div class="rewrite-caption">
      <strong>${escapeHtml(ai.docTitle)}</strong><span>先预览，确认后才写入</span>
    </div>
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
        <button type="button" class="chip plain" data-ai-scope="document">${ai.script ? '整篇剧本' : '整篇'}</button>
        ${ai.script?.scene ? '<button type="button" class="chip plain" data-ai-scope="scene">光标所在场</button>' : ''}
        <button type="button" class="chip plain" data-ai-scope="selection"
                ${ai.text.trim() ? '' : 'disabled title="先在正文里选中一段"'}>选中段落</button>
      </div>
    </div>
    <div class="rewrite-source">
      ${ai.script ? '<strong id="script-ai-write" role="status"></strong>' : ''}
      <details id="ai-source-detail" ${ai.scope === 'selection' ? 'open' : ''}>
        <summary id="ai-source-label"></summary>
        <div id="ai-source" tabindex="0"></div>
      </details>
      <p class="modal-meta ai-scope-note" id="ai-scope-note"></p>
    </div>

    <label class="modal-label" for="ai-instruction">附加要求（可选，最多 2000 字）</label>
    <div id="ai-presets-wrap"></div>
    <textarea id="ai-instruction" class="ctl" rows="2" maxlength="2000"
              placeholder="${ai.script ? '例如，保留场号和人物称呼，用一个动作代替最后的旁白。' : '例如：保留第一人称；对白更口语；不要新增人物'}">${escapeHtml(ai.instruction)}</textarea>

    </section>
    <section class="rewrite-side">
    <div class="ai-ctx-box" id="ai-ctx-box">
      <div class="ai-ctx-head">
        <strong>创作参考</strong>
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
      <button type="button" class="ai-ctx-link-btn" id="ai-refresh">重新获取</button>
    </div>
    <div id="ai-price" class="ai-price-compact"><span class="t-dim">正在取计价…</span></div>
    </section>
    </div>`;
  actions.innerHTML = `
    <div class="modal-err" id="ai-error" role="alert"></div>
    <div class="ai-actions-bar">
      <label class="ai-confirm-inline" id="ai-confirm-wrap">
        <input type="checkbox" id="ai-confirm">
        ${ai.script ? '<span>确认云端按供应商计费 <strong id="script-ai-estimate"></strong></span>'
          : '<span>我确认本次云端调用按供应商计费</span>'}
      </label>
      <div class="ai-actions-btns">
        <button class="btn" id="ai-cancel">取消</button>
        <button class="btn primary" id="ai-submit" disabled>提交并预览</button>
      </div>
    </div>`;

  body.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (ai.operation === btn.dataset.aiOp) return;
      ai.operation = btn.dataset.aiOp;
      const before = ai.scope;
      ai.scope = AI_OPS[ai.operation].scope === 'document' ? 'document' : ai.preferredScope;
      if (ai.script && before !== ai.scope) body.querySelector('#ai-source-detail').open = ai.scope === 'selection';
      if (syncAutoReference()) paintAiRefDocs(root);
      ai.options = null;
      syncAiForm(root);
      paintAiAssets(root);
      loadAiOptions(root);
    });
  });
  body.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.disabled || btn.dataset.aiScope === rewriteScope(ai)) return;
      chooseScope(ai, btn.dataset.aiScope);
      if (ai.script) body.querySelector('#ai-source-detail').open = ai.scope === 'selection';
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
    setInstruction(root, e.target.value);
  });
  body.querySelector('#ai-inc-default-affixes')?.addEventListener('change', (e) => {
    if (!ai) return;
    ai.includeDefaultAffixes = e.target.checked;
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
  body.querySelector('#ai-refresh').addEventListener('click', () => loadAiOptions(root));
  actions.querySelector('#ai-confirm').addEventListener('change', () => syncAiModelView(root));
  actions.querySelector('#ai-cancel')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-submit')?.addEventListener('click', () => submitAi(root));
  syncAiForm(root);
  paintAiAssets(root);
  paintAiRefDocs(root);
  updateAiCtxSummary(root);
  loadAiOptions(root);
}

// 目录回包和点击续写先后顺序不固定。已手选过的参考不再自动改动。
function syncAutoReference() {
  if (ai.script || ai.refDocsTouched || !ai.refDocsLoaded) return false;
  const shared = ai.operation === 'continue' && ai.refDocs.find((d) => d.episode_id == null);
  if (shared?.id === ai.refDocIds[0]) return false;
  ai.refDocIds = shared ? [shared.id] : [];
  return true;
}

async function loadAiRefDocs(root) {
  if (!ai || !store.currentId) return;
  const owner = ai;
  const activeDocId = ai.docId;
  ai.refDocsError = false;
  paintAiRefDocs(root);
  syncAiModelView(root);
  try {
    const docs = await api.documents(store.currentId);
    if (!active(owner) || ai.jobId) return;
    const curDoc = docs.find((d) => d.id === activeDocId);
    const curEpSeq = curDoc?.episode_seq ?? null;
    const rankDoc = (d) => {
      if (ai.script?.reference?.id === d.id) return [-2, 0, d.id];
      if (ai.script && d.kind === 'novel' && d.episode_id === ai.episode) return [-1, 0, d.id];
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
    const changed = !ai.busy && syncAutoReference();
    paintAiRefDocs(root);
    if (changed) loadAiOptions(root);
    else syncAiModelView(root);
  } catch {
    if (!active(owner) || ai.jobId) return;
    ai.refDocsError = true;
    paintAiRefDocs(root);
    syncAiModelView(root);
  }
}

// 公共选择器会重绘列表。勾选后和新报价到达时都留在原位置。
function keepPickerPosition(wrap) {
  const scroll = wrap.querySelector('.ai-ref-list')?.scrollTop;
  const selected = wrap.contains(document.activeElement) ? document.activeElement : null;
  const attr = selected?.hasAttribute('data-ai-asset') ? 'data-ai-asset' : 'data-ai-ref-doc';
  const id = Number(selected?.getAttribute(attr));
  return () => {
    const list = wrap.querySelector('.ai-ref-list');
    if (list && scroll) list.scrollTop = scroll;
    if (id) list?.querySelector(`[${attr}="${id}"]`)?.focus({ preventScroll: true });
  };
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
  const restore = keepPickerPosition(wrap);
  paintAssetPicker(root, 'ai', ai, () => {
    paintAiAssets(root);
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
  const all = root.querySelector('[data-ai-assets-all]');
  if (all && ai.availableAssets.length > 50) {
    all.textContent = '最多 50 项';
    all.disabled = true;
    if (ai.assetIds.length >= 50) {
      wrap.querySelectorAll('[data-ai-asset]:not(:checked)').forEach((item) => {
        item.disabled = true;
        item.closest('label').classList.add('disabled');
      });
    }
  }
  restore();
}

function paintAiRefDocs(root) {
  if (ai.refDocsError) {
    const wrap = root.querySelector('#ai-ref-docs');
    wrap.innerHTML = '<button type="button" class="ai-ctx-link-btn">参考文档加载失败，点击重试</button>';
    wrap.querySelector('button').addEventListener('click', () => loadAiRefDocs(root));
    return;
  }
  const restore = keepPickerPosition(root.querySelector('#ai-ref-docs'));
  paintReferencePicker(root, 'ai', ai, () => {
    paintAiRefDocs(root);
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
  if (ai.script) markScriptReference(root, ai);
  restore();
}

function setInstruction(root, value) {
  if (!ai || ai.instruction === value) return;
  ai.instruction = value;
  if (ai.script && root.querySelector('#ai-confirm')?.checked) {
    root.querySelector('#ai-confirm').checked = false;
    syncAiModelView(root);
  }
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
    btn.setAttribute('aria-pressed', btn.dataset.aiOp === ai.operation);
    btn.className = `chip ${btn.dataset.aiOp === ai.operation ? 'blue' : 'plain'}`;
  });
  root.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    const on = btn.dataset.aiScope === rewriteScope(ai);
    btn.setAttribute('aria-pressed', on);
    btn.className = `chip ${on ? 'blue' : 'plain'}`;
    if (btn.dataset.aiScope === 'scene') btn.disabled = locked;
    if (btn.dataset.aiScope === 'selection') btn.disabled = locked || !(ai.script?.selection.text ?? ai.text).trim();
  });
  const selected = ai.scope === 'selection';
  const source = selected ? ai.text : ai.source;
  root.querySelector('#ai-source').textContent = source;
  if (ai.script) {
    showScriptScope(root, ai);
  } else {
    const range = selected ? `选段 · 第 ${ai.start + 1}–${ai.end} 字` : '整篇';
    root.querySelector('#ai-source-label').textContent = `查看原文 · ${range}（${points(source)} 字）`;
    root.querySelector('#ai-scope-note').textContent = locked ? `续写使用全文，${info.hint}`
      : (!ai.text.trim() ? '可先在正文里选中一段。' : '') + info.hint;
  }
  const presetWrap = root.querySelector('#ai-presets-wrap');
  const instTa = root.querySelector('#ai-instruction');
  if (presetWrap && instTa) {
    const presets = AI_PRESETS[ai.operation] || [];
    const priority = ai.script && scriptPresets[ai.operation];
    presetWrap.innerHTML = renderPresetRowHtml(priority || presets, loadCustomPresets('ai'),
      instTa.value, priority ? presets : []);
    bindPresetRow(presetWrap, instTa, {
      scopeKey: 'ai',
      onUpdate: (v) => setInstruction(root, v),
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
  root.querySelector('#ai-confirm').checked = false;
  root.querySelector('#ai-error').textContent = '';
  syncAiModelView(root);
  // 已有报价时原地保持占位，避免清空成一行「正在取计价…」导致弹窗先塌陷再撑开闪烁
  if (!box.querySelector('.ai-price-summary')) {
    box.innerHTML = '<span class="t-dim">正在取计价…</span>';
  }
  try {
    const data = await api.docAiOptions(targetAi.docId, {
      operation: targetAi.operation, ...aiScope(targetAi),
      asset_filter: true,
      asset_ids: [...(targetAi.assetIds || [])],
      include_assets: targetAi.operation === 'prompt' && Boolean(targetAi.includeDefaultAffixes),
      ref_doc_ids: targetAi.refDocIds || [],
      provider: targetAi.provider,
      model: targetAi.model,
    });
    // 期间切了文档或换了操作/上下文：旧请求的成功响应不能污染新弹窗或新报价
    if (!active(targetAi) || aiOptionsSeq !== seq || !box.isConnected) return;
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
          (a) => a.is_linked || (a.name && targetAi.source.includes(a.name)),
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
    if (!active(targetAi) || aiOptionsSeq !== seq || !box.isConnected) return;
    targetAi.options = null;
    targetAi.loadingModel = false;
    if (!targetAi.assetsLoaded) {
      root.querySelector('#ai-ctx-assets').textContent = '暂时无法读取资产，请重新获取报价。';
    }
    box.innerHTML = `<span class="t-bad">${escapeHtml('暂时无法获取报价。' + err.message)}</span>`;
    root.querySelector('#ai-error').textContent = '报价不可用，请在费用栏重新获取。';
    updateAiCtxSummary(root);
    syncAiModelView(root);
  }
}

function aiPriceHtml(o, detailsOpen) {
  return documentPriceHtml(o, 'ai', detailsOpen);
}

function lockActions(root, busy) {
  root.querySelector('#ai-body').inert = busy;
  root.querySelectorAll('#ai-actions button, #ai-confirm').forEach((button) => {
    button.disabled = busy || button.hasAttribute('data-write-blocked');
  });
}

async function verifyManuscripts(owner) {
  const [current, doc] = await Promise.all([
    api.docContent(owner.docId),
    owner.script || owner.operation === 'scriptify' ? api.document(owner.docId) : null,
    checkScriptReference(owner),
  ]);
  if (doc && (doc.project_id !== owner.project || doc.episode_id !== owner.episode || doc.id !== owner.docId
      || (owner.script && doc.kind !== 'script'))) {
    throw new Error('原稿归属已变化，请重新打开文稿。');
  }
  return { current, doc };
}

async function submitAi(root) {
  if (!active(ai) || ai.busy || ai.loadingModel || ai.jobId) return;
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
  const btn = root.querySelector('#ai-submit');
  ai.busy = true;
  lockActions(root, true);
  btn.textContent = '正在核对正文…';
  setErr('');
  try {
    // 报价只包含字数，不携带版本。发起付费调用前再次核对编辑器与服务端。
    const { current, doc } = await verifyManuscripts(owner);
    if (!active(owner)) return;
    if (!unchanged(owner) || current.version !== owner.version) {
      setErr('正文已变化，本次没有提交。请关闭窗口，核对最新版本后重新选择。');
      return;
    }
    btn.textContent = '正在提交…';
    const job = await submitTextJob(owner, api.docAiSubmit, owner.docId, {
      operation: owner.operation,
      instruction: owner.instruction,
      ...aiScope(owner),
      asset_ids: [...owner.assetIds],
      include_assets: owner.operation === 'prompt' && Boolean(owner.includeDefaultAffixes)
        && (o.default_affix_count || 0) > 0,
      ref_doc_ids: [...owner.refDocIds],
      ...(owner.provider && owner.model ? { provider: owner.provider, model: owner.model } : {}),
      // 云端：数量与单价来自服务端刚才那份报价；本地：不计费
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity, unit: o.unit,
        unit_price_micros: o.unit_price_micros, currency: o.currency,
        source: o.source,
      },
      user_confirmed_cloud: !isLocal,
    });
    if (!active(owner)) return;
    ai.jobId = job.job_id;
    ai.adaptation = doc?.kind === 'novel' && doc.episode_id && job.base_version === owner.version ? {
      id: doc.id, project: doc.project_id, episode: doc.episode_id, target: doc.episode_id,
      version: owner.version, title: doc.title,
    } : null;
    ai.rangeConflict = (owner.scope === 'selection'
      && (job.selection_start !== owner.start || job.selection_end !== owner.end))
      || (owner.script && job.apply_mode !== writeMode(owner));
    ai.preview = { ...job, can_apply: false, conflict: false, diff: '', content: '',
      note: '已收到任务编号，查看进度不会重复提交。' };
    paintAiPreview(root);
    pollAi(root, owner);
  } catch (err) {
    if (active(owner)) setErr(err.message);
  } finally {
    owner.busy = false;
    if (active(owner)) {
      lockActions(root, false);
      if (!owner.jobId) {
        btn.textContent = '提交并预览';
        root.querySelector('#ai-confirm').checked = false;
        syncAiModelView(root);
      }
    }
  }
}

// 回稿只显示生成片段。最终写回范围与逐行差异均以后端返回为准。
function resultHtml(state, p) {
  const selected = state.scope === 'selection';
  const before = selected ? state.text : state.source;
  const appended = p.apply_mode === 'append';
  return `
    <div id="ai-compare" class="rewrite-grid">
      <section>
        <h3>${state.script ? '改编前' : selected ? '原选段' : '原文'} · ${points(before)} 字</h3>
        <div class="rewrite-copy" tabindex="0">${escapeHtml(before)}</div>
      </section>
      <section>
        <h3>${appended ? '新增段落' : 'AI 回稿'} · ${points(p.content)} 字</h3>
        <div class="rewrite-copy" tabindex="0">${escapeHtml(p.content)}</div>
      </section>
    </div>
    ${p.diff ? `<details class="rewrite-diff">
      <summary>逐行对照 · 写入后共 ${Number(p.applied_chars)} 字</summary>
      <pre class="diff ai" id="ai-diff" tabindex="0">${escapeHtml(p.diff)}</pre>
    </details>` : ''}`;
}

function paintAiPreview(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  const head = root.querySelector('#ai-head');
  if (!body || !actions || !ai) return;
  const owner = ai;
  const p = ai.preview;
  const done = p.status === 'succeeded';
  const terminal = isAiTerminal(p.status);
  const canCopy = done && Boolean(p.content);
  const canSaveScript = canCopy && ai.operation === 'scriptify' && !(ai.script && p.conflict);
  const isPromptOp = canCopy && ai.operation === 'prompt';
  const preferCopy = canSaveScript || isPromptOp;
  const action = ai.script ? writeLabel(ai) : p.apply_mode === 'append' ? '追加到文末'
    : p.apply_mode === 'replace_selection' ? '替换选段' : '替换全文';
  const advice = canSaveScript ? '另存为新剧本可保留原稿。'
    : isPromptOp ? '建议复制提示词，保留原稿。' : '确认写入会生成一次版本提交。';
  head.textContent = `AI ${AI_OPS[ai.operation].label} · 任务 #${ai.jobId}`;
  const tone = done ? 'green' : terminal ? 'red' : 'blue';
  body.innerHTML = `
    <div class="ai-status" role="status">
      <span class="chip ${tone}">${escapeHtml(publicStatus(p.status || 'queued'))}</span>
      <strong>${escapeHtml(ai.docTitle)}</strong>
      <span>${terminal ? '尚未写入' : ai.error ? '进度查询已暂停' : '自动更新进度，关闭不会取消任务'}</span>
    </div>
    ${p.error_message ? `<p class="modal-err">${escapeHtml(p.error_message)}</p>` : ''}
    ${ai.script && canCopy && p.can_apply && !p.conflict ? scriptReceipt(ai) : ''}
    ${p.note && (!p.can_apply || !done) ? `<p class="modal-meta">${escapeHtml(p.note)}</p>` : ''}
    ${canCopy && !(ai.script && p.conflict) ? `<p class="modal-meta">${advice}</p>` : ''}
    ${canCopy ? resultHtml(ai, p) : ''}
    ${canSaveScript ? `
      <label class="modal-label" for="ai-script-title">新剧本标题（沿用原文所属分集）</label>
      <input id="ai-script-title" class="ctl" maxlength="80" value="${escapeHtml(ai.scriptTitle)}"
             placeholder="例如 第一章（剧本）">` : ''}`;
  body.scrollTop = 0;
  if (p.apply_mode === 'append') {
    const before = body.querySelector('.rewrite-copy');
    if (before) before.scrollTop = before.scrollHeight;
  }
  actions.innerHTML = `
    <div class="modal-err" id="ai-error" role="alert">${escapeHtml(ai.error)}</div>
    <button class="btn" id="ai-close">关闭</button>
    ${terminal ? '<button class="btn" id="ai-again">调整要求</button>' : ''}
    ${!terminal && ai.error ? '<button class="btn primary" id="ai-poll-retry">重新查询进度</button>' : ''}
    ${canCopy ? `<button class="btn ${isPromptOp ? 'primary' : ''}" id="ai-copy-result">复制结果</button>` : ''}
    ${done && p.can_apply && !p.conflict ? `<button class="btn ${preferCopy ? '' : 'primary'}" id="ai-apply">${action}并提交</button>` : ''}
    ${canSaveScript ? '<button class="btn primary" id="ai-save-script">另存为新剧本</button>' : ''}`;
  body.querySelector('#ai-script-title')?.addEventListener('input', (e) => {
    owner.scriptTitle = e.target.value;
  });
  actions.querySelector('#ai-close').addEventListener('click', closeAi);
  actions.querySelector('#ai-poll-retry')?.addEventListener('click', (e) => {
    e.currentTarget.disabled = true;
    e.currentTarget.textContent = '正在查询…';
    pollAi(root, owner);
  });
  actions.querySelector('#ai-copy-result')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(p.content);
      if (active(owner)) window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '已将 AI 结果复制到剪贴板', kind: 'ok' },
      }));
    } catch {
      if (active(owner) && owner.preview === p) {
        actions.querySelector('#ai-error').textContent = '浏览器禁止访问剪贴板，请手动在预览区复制。';
      }
    }
  });
  actions.querySelector('#ai-again')?.addEventListener('click', () => {
    if (!active(owner)) return;
    ai.jobId = null; ai.preview = null; ai.error = '';
    paintAiForm(root);
    if (!ai.refDocsLoaded) loadAiRefDocs(root);
  });
  actions.querySelector('#ai-save-script')?.addEventListener('click', () => applyAi(root, true));
  actions.querySelector('#ai-apply')?.addEventListener('click', () => applyAi(root, false));
}

async function pollAi(root, owner) {
  if (!active(owner) || !owner.jobId) return;
  const { docId, jobId } = owner;
  try {
    const data = await api.docAiJob(docId, jobId);
    if (!active(owner) || owner.jobId !== jobId) return;
    if (data.job_id !== jobId || data.operation !== owner.operation
      || data.apply_mode !== owner.preview.apply_mode) {
      throw new Error('任务编号或操作不符，请重新查询。');
    }
    if (data.status === 'succeeded' && (owner.rangeConflict || !unchanged(owner)
      || data.base_version !== owner.version || data.current_version !== owner.version)) {
      data.conflict = true;
      data.can_apply = false;
      data.diff = '';
      data.note = owner.script ? '剧本版本、选段或写入方式不符。请先复制回稿，再核对剧本。'
        : '原文版本或选段已变化，已停用写回。请关闭窗口核对原稿。';
    }
    const terminal = isAiTerminal(data.status);
    const repaint = terminal || owner.error || owner.preview.status !== data.status;
    owner.error = '';
    owner.preview = data;
    if (repaint) paintAiPreview(root);
    if (!terminal) owner.timer = setTimeout(() => pollAi(root, owner), AI_POLL_MS);
  } catch (err) {
    if (!active(owner) || owner.jobId !== jobId) return;
    owner.error = `暂时查不到任务状态。${err.message} 重新查询不会再次提交。`;
    paintAiPreview(root);
  }
}

async function applyAi(root, asScript) {
  if (!active(ai) || ai.busy || !ai.jobId || ai.preview?.status !== 'succeeded') return;
  if (asScript ? ai.operation !== 'scriptify' || (ai.script && ai.preview.conflict)
    : !ai.preview.can_apply || ai.preview.conflict) return;
  const owner = ai;
  const btn = root.querySelector(asScript ? '#ai-save-script' : '#ai-apply');
  const error = root.querySelector('#ai-error');
  const label = btn.textContent;
  if (!unchanged(owner)) {
    error.textContent = '正在编辑的正文已变化，请先核对当前稿件。';
    return;
  }
  owner.busy = true;
  error.textContent = '';
  lockActions(root, true);
  btn.textContent = asScript ? '正在创建剧本…' : '正在写入…';
  let disable = false;
  try {
    if (owner.script) {
      try {
        const { current: content } = await verifyManuscripts(owner);
        if (!active(owner)) return;
        if (!unchanged(owner) || content.version !== owner.version) {
          error.textContent = '剧本正文已变化，未写入。请先复制回稿，再核对最新剧本。';
          return;
        }
      } catch (err) {
        if (active(owner)) error.textContent = '核对版本失败，未写入。' + err.message;
        return;
      }
    }
    const out = await api.docAiApply(owner.docId, owner.jobId, asScript ? {
      mode: 'save_as_script', title: owner.scriptTitle.trim(),
    } : undefined);
    // 旧窗口的写入完成后，不能清空另一个章节（或仍在修改的本章）草稿。
    if (!active(owner)) return;
    if (!unchanged(owner)) {
      disable = true;
      error.textContent = '服务端已保存，当前编辑内容另有变化。请先保留草稿，再核对最新版本。';
      return;
    }
    if (asScript) {
      const newId = out.created_doc_id || out.id;
      const newTitle = out.created_doc_title || owner.scriptTitle || '新剧本';
      closeAi();
      gotoEntry({ module: 'writing', sub: 1, param: newId, project_id: owner.project, onEnter: () => {
        clearEditor();
        if (owner.adaptation && !owner.rangeConflict) rememberAdaptation(owner.adaptation, newId);
        editor.notice = `AI 剧本化已另存为新剧本《${newTitle}》，原文档保持不变`;
      } });
      return;
    }
    editor.draft = null; editor.draftFor = null; editor.draftVersion = null;
    editor.serverCopy = null; editor.dirty = false; editor.lockWarn = '';
    const short = (out.git_commit || '').slice(0, 8);
    editor.notice = `AI ${out.operation_label || '改写'}已应用并提交${short ? `（${short}）` : ''}`;
    closeAi();
    window.dispatchEvent(new CustomEvent('app:refresh'));
  } catch (err) {
    if (!active(owner)) return;
    if (err.status === 423) {
      error.textContent = `${err.message}。等对方保存或锁过期，再试一次。`;
    } else if (!asScript && err.status === 409) {
      disable = true;
      error.textContent = `${err.message}。请关闭窗口核对最新原文。`;
    } else if (!err.status || err.status >= 500) {
      disable = true;
      error.textContent = '尚未确认写入结果。请先复制回稿，再查看最新稿件，避免重复写入。';
    } else {
      error.textContent = err.message;
    }
  } finally {
    owner.busy = false;
    if (active(owner)) {
      lockActions(root, false);
      btn.textContent = label;
      if (disable) {
        btn.dataset.writeBlocked = '1';
        btn.disabled = true;
      }
    }
  }
}

export { closeAi, bindRewrite };
