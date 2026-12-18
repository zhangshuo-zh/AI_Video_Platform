import { extractionImportHtml, bindExtractionImport } from '../extraction-import.js';
import { shotImportHtml, bindShotImport } from './writing-shot-import.js';
import { episodeTarget } from './writing-episode-target.js';
import { gotoEntry } from '../goto.js';
import { editor } from './writing-state.js';
import { confirmDanger, bindModalDismiss, escapeHtml } from '../util.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { modelGridHtml, syncModelGrid } from './writing-model-picker.js';
import { extractionPriceHtml } from './writing-pricing.js';
import { renderPresetRowHtml, EX_PRESETS, loadCustomPresets, bindPresetRow } from './writing-presets.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { bindMergePicker } from './writing-merge.js';

// 文本抽取（W13）。和 AI 改写分开：抽取的产物是候选，不是一份新正文，
// 因此它有自己的弹窗、自己的轮询与自己的"确认入库"动作。
let ex = null;
let exOptionsSeq = 0;
const EX_POLL_MS = 2000;

function bindExtraction(root, docId, save) {
  const exModal = root.querySelector('#ex-modal');
  if (exModal) {
    const openEx = async () => {
      // 抽取以落盘版本为准。保存出错或保存期间继续输入时，不进入旧版的抽取流程。
      if (editor.dirty) {
        const agreed = await confirmDanger({
          title: '保存正文后抽取',
          body: '将当前改动保存为新版本，再从该版本抽取候选。确认后仍需选择是否提交模型。',
          danger: false, okText: '保存并继续',
        });
        if (!agreed || !exModal.isConnected || !(await save()) || editor.dirty) return;
      }
      if (!exModal.isConnected) return;
      closeEx();
      const title = root.querySelector('#doc-editor-title');
      const doc = { id: docId, title: title.textContent, episode_id: Number(title.dataset.docEp) || null,
        base_version: editor.draftVersion };
      ex = {
        docId, doc, modal: exModal, pid: store.currentId, options: null, run: null,
        items: [], assets: [], target: null, refreshSeq: 0, omitted: new Set(),
        kind: 'character', error: '', busy: false,
        instruction: '', confirm: false, force: false, timer: null,
        selectedProvider: '', selectedModel: '', availableModels: [], loadingModel: false,
      };
      exModal.hidden = false;
      mountExisting(root, ex);
      paintEx(root);
      await loadExOptions(root);
    };
    root.querySelector('#doc-extract')?.addEventListener('click', openEx);
    exModal.addEventListener('click', (e) => { if (e.target === exModal) closeEx(); });
    bindModalDismiss(exModal, closeEx);
    return () => { if (ex?.modal === exModal) closeEx(); };
  }
}

function closeEx() {
  if (ex?.timer) clearTimeout(ex.timer);
  ex = null;
  const modal = document.getElementById('ex-modal');
  if (modal) modal.hidden = true;
}

const EX_FIELDS = {
  character: [['role', '定位'], ['appearance', '外形'], ['personality', '性格'],
              ['suggested_prompt', '建议提示词']],
  scene: [['time_of_day', '时间'], ['weather', '天气'], ['description', '描述'],
          ['suggested_prompt', '建议提示词']],
  prop: [['description', '描述'], ['suggested_prompt', '建议提示词']],
  shot: [['scene', '场景'], ['summary', '内容'], ['shot_size', '景别'],
         ['camera_move', '运镜'], ['duration_hint', '秒'], ['asset_refs', '引用'], ['dialogue', '对白']],
};

function isCurrent(state) {
  return ex === state && state.modal.isConnected && state.pid === store.currentId;
}

// 抽取报价、恢复历史和载入 JSON 共用本次弹窗的查询，重试允许重新获取失败的数据。
function loadMaterials(state) {
  state.materials ??= Promise.all([api.assets(state.pid), api.episodes(state.pid)]).catch(err => {
    state.materials = null;
    throw err;
  });
  return state.materials;
}

// 历史和已有拆解入口不依赖模型报价。报价迟到也不能重画正在填写的导入表单。
function mountExisting(root, state) {
  const host = root.querySelector('#ex-existing');
  host.inert = false;
  host.innerHTML = `<button class="btn sm" id="ex-resume" hidden></button>${extractionImportHtml()}
    <span class="modal-err" role="status" data-existing-error></span>`;
  const resume = host.querySelector('#ex-resume');
  const error = host.querySelector('[data-existing-error]');
  const same = run => run.project_id === state.pid && run.doc_id === state.docId
    && !run.stale && run.base_version === state.doc.base_version && run.current_version === run.base_version;
  const show = async run => {
    if (!isCurrent(state) || state.run || state.busy) return;
    if (!same(run)) { error.textContent = '正文版本已变化，请刷新文档后再查看。'; return; }
    state.busy = true;
    host.inert = true;
    error.textContent = '';
    try {
      // 报价即使未就绪也可以查看候选、入库和导入镜头。
      const [assets, episodes] = await loadMaterials(state);
      if (!isCurrent(state)) return;
      state.assets = assets;
      state.target = episodeTarget(episodes, state.doc.title);
      await displayRun(root, state, run);
    } catch (err) {
      if (isCurrent(state)) error.textContent = err.message;
    } finally {
      if (isCurrent(state)) host.inert = false;
      state.busy = false;
    }
  };
  bindExtractionImport(host, state.doc, show);
  resume.setAttribute('aria-busy', 'true');
  api.extractRuns(state.pid, state.docId).then(runs => {
    if (!isCurrent(state)) return;
    const recent = runs.find(run => same(run)
      && (run.status === 'pending' || (run.status === 'done' && run.counts?.pending)));
    if (!recent) return;
    resume.hidden = false;
    resume.textContent = '继续上次抽取 · ' + (recent.status === 'pending' ? '进行中' : `${recent.counts.pending} 条待处理`);
    resume.onclick = async () => {
      if (state.busy) return;
      resume.disabled = true;
      try { await show(await api.extractRun(recent.id)); }
      catch (err) { error.textContent = err.message; }
      finally { resume.disabled = false; }
    };
  }).catch(() => { if (isCurrent(state)) error.textContent = '历史暂时不可用，可重新打开抽取。'; })
    .finally(() => resume.removeAttribute('aria-busy'));
}

async function displayRun(root, state, run) {
  const items = run.status === 'pending' ? [] : await api.extractItems(run.id);
  if (!isCurrent(state)) return;
  Object.assign(state, { run, items, page: 0, force: false, error: '', omitted: new Set(),
    importedEpisode: null, importNote: '', includeAssets: new Set(),
    kind: items.find(row => row.status === 'pending')?.kind || 'character' });
  paintEx(root);
  if (run.status === 'pending') pollEx(root);
}

async function loadExOptions(root) {
  if (!ex) return;
  const target = ex;
  try {
    const [options, [assets, eps]] = await Promise.all([
      api.extractOptions(target.pid, target.docId),
      loadMaterials(target),
    ]);
    if (!isCurrent(target) || target.run) return;
    target.options = options;
    target.selectedProvider = options.provider || '';
    target.selectedModel = options.model || '';
    target.availableModels = Array.isArray(options.available_models) ? options.available_models : [];
    target.loadingModel = false;
    target.assets = assets;
    target.target = episodeTarget(eps, target.doc.title);
  } catch (err) {
    if (!isCurrent(target) || target.run) return;
    target.error = err.message;
  }
  paintEx(root);
}

function exSelectedModel() {
  return ex.loadingModel ? { provider: ex.selectedProvider, model: ex.selectedModel } : ex.options;
}

function exModelGridHtml() {
  if (!ex?.options) return '';
  return modelGridHtml('ex', ex, exSelectedModel());
}

function exPriceHtml(o, detailsOpen) {
  return extractionPriceHtml(o, ex?.availableModels, detailsOpen);
}

/** 模型切换只动网格、报价与操作栏，保留指令、勾选状态及明细展开状态。 */
function syncExModelView(root, { repaintModels = false } = {}) {
  if (!ex?.options || ex.run) return;
  const o = ex.options;
  syncModelGrid(root, 'ex', ex.loadingModel, exSelectedModel(),
    repaintModels ? exModelGridHtml() : undefined);
  const loading = root.querySelector('#ex-model-loading');
  if (loading) loading.textContent = ex.loadingModel ? '正在获取模型报价…' : '';
  const priceBox = root.querySelector('#ex-price');
  if (priceBox) {
    const wasOpen = Boolean(priceBox.querySelector('details.ai-price-details')?.open);
    priceBox.classList.toggle('is-loading', ex.loadingModel);
    priceBox.innerHTML = exPriceHtml(o, wasOpen);
  }
  const confirmWrap = root.querySelector('#ex-confirm-wrap');
  if (confirmWrap) confirmWrap.hidden = o.execution_mode === 'local';
  const start = root.querySelector('#ex-start');
  if (start) start.disabled = ex.loadingModel || o.health_state !== 'ok';
  const errEl = root.querySelector('#ex-error');
  if (errEl) errEl.textContent = ex.error || '';
}

async function selectExModel(root, provider, model) {
  if (!ex?.options || ex.loadingModel) return;
  const target = ex;
  if (provider === target.options.provider && model === target.options.model) return;
  const previous = { provider: target.options.provider, model: target.options.model };
  target.selectedProvider = provider;
  target.selectedModel = model;
  target.loadingModel = true;
  target.error = '';
  syncExModelView(root);
  const seq = ++exOptionsSeq;
  try {
    const options = await api.extractOptions(store.currentId, target.docId, { provider, model });
    if (ex !== target || exOptionsSeq !== seq) return;
    // 只替换报价与模型清单；instruction / force 仍留在原表单和 ex 状态中。
    target.options = options;
    target.selectedProvider = options.provider || provider;
    target.selectedModel = options.model || model;
    const incoming = Array.isArray(options.available_models) ? options.available_models : [];
    target.availableModels = incoming.length ? incoming : target.availableModels;
    target.loadingModel = false;
    syncExModelView(root, { repaintModels: true });
  } catch (err) {
    if (ex !== target || exOptionsSeq !== seq) return;
    target.selectedProvider = previous.provider;
    target.selectedModel = previous.model;
    target.loadingModel = false;
    target.error = `模型报价没取到：${err.message}`;
    syncExModelView(root);
  }
}

function candidateCounts(total, counts) {
  return [
    `共 ${total} 条`, `待处理 ${counts.pending}`,
    counts.accepted && `已入库 ${counts.accepted}`,
    counts.merged && `已合并 ${counts.merged}`,
    counts.rejected && `已驳回 ${counts.rejected}`,
  ].filter(Boolean).join(' · ');
}

function paintEx(root) {
  const body = root.querySelector('#ex-body');
  const actions = root.querySelector('#ex-actions');
  if (!body || !actions || !ex) return;
  const err = ex.error ? `<p class="modal-err">${escapeHtml(ex.error)}</p>` : '';
  root.querySelector('#ex-existing').hidden = Boolean(ex.run);
  if (!ex.options && !ex.run) {
    body.innerHTML = ex.error
      ? `<p class="modal-meta">AI 抽取暂时不可用，仍可载入已有拆解。</p>${err}`
      : '<p class="modal-meta">正在读取模型与报价…</p>';
    actions.innerHTML = `<button class="btn" id="ex-retry">重试取价</button>
      <button class="btn" id="ex-close">关闭</button>`;
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-retry')?.addEventListener('click',
      () => { ex.error = ''; paintEx(root); loadExOptions(root); });
    return;
  }
  const o = ex.options || ex.doc;
  if (!ex.run) {
    const isLocal = o.execution_mode === 'local';
    body.innerHTML = `
      <p class="modal-meta ex-form-intro">
        <span>抽取角色／场景／道具／镜头，候选确认后才入库。</span>
        <span class="ex-doc-compact">《${escapeHtml(o.doc_title)}》 · ${o.chars} 字</span>
      </p>
      <div class="ai-price-head ex-model-heading">
        <span class="modal-label">选择本次抽取模型</span>
        <span class="t-dim ex-model-loading" id="ex-model-loading"></span>
      </div>
      <div class="ex-model-grid" id="ex-model-grid" aria-label="本次抽取模型"
           aria-busy="false">${exModelGridHtml()}</div>
      <div id="ex-price" class="ai-price-compact ex-price-compact">${exPriceHtml(o)}</div>
      <label class="modal-label" for="ex-instruction">额外要求（可不填，最多 2000 字）</label>
      <div id="ex-presets-wrap">${renderPresetRowHtml(EX_PRESETS, loadCustomPresets('extract'), ex.instruction)}</div>
      <textarea id="ex-instruction" class="ctl" rows="2" maxlength="2000"
                placeholder="例如：只抽这一章出场的人物；镜头按段落切">${escapeHtml(ex.instruction)}</textarea>
      ${ex.force ? `<label class="ai-confirm">
        <input type="checkbox" id="ex-force" checked>
        <span>忽略 24 小时缓存，强制重新抽取</span>
      </label>` : ''}
      <p class="modal-err" id="ex-error">${escapeHtml(ex.error)}</p>`;
    actions.innerHTML = `
      <div class="ai-actions-bar">
        <label class="ai-confirm-inline" id="ex-confirm-wrap" ${isLocal ? 'hidden' : ''}>
          <input type="checkbox" id="ex-confirm" ${ex.confirm ? 'checked' : ''}>
          <span>我确认这次按供应商计费（同正文与要求 24 小时内不重复扣费）</span>
        </label>
        <div class="ai-actions-btns">
          <button class="btn" id="ex-close">取消</button>
          <button class="btn primary" id="ex-start"
                  ${ex.loadingModel || o.health_state !== 'ok' ? 'disabled' : ''}>开始抽取</button>
        </div>
      </div>`;
    const exTa = body.querySelector('#ex-instruction');
    const syncExPresets = () => {
      const wrap = body.querySelector('#ex-presets-wrap');
      if (!wrap || !exTa) return;
      wrap.innerHTML = renderPresetRowHtml(EX_PRESETS, loadCustomPresets('extract'), ex.instruction);
      bindPresetRow(wrap, exTa, {
        scopeKey: 'extract',
        onUpdate: (v) => { if (ex) ex.instruction = v; },
        rerender: syncExPresets,
      });
    };
    syncExPresets();
    body.querySelector('#ex-model-grid')?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-ex-model-card]');
      if (!btn) return;
      selectExModel(root, btn.dataset.exProvider, btn.dataset.exModel);
    });
    exTa?.addEventListener('input', (e) => {
      ex.instruction = e.target.value;
    });
    actions.querySelector('#ex-confirm')?.addEventListener('change', (e) => {
      ex.confirm = e.target.checked;
    });
    body.querySelector('#ex-force')?.addEventListener('change', (e) => {
      ex.force = e.target.checked;
    });
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-start')?.addEventListener('click', () => submitEx(root));
    return;
  }

  const run = ex.run;
  if (run.status === 'pending') {
    body.innerHTML = `
      <p class="modal-meta">作业 <b>#${run.job_id}</b> 已入队；模型跑完后候选才会出现。</p>
      <div class="ai-status"><span class="chip blue">${escapeHtml(run.status_label)}</span>
        <span class="t-dim">每 2 秒看一次状态</span></div>
      ${err}`;
    actions.innerHTML = '<button class="btn" id="ex-close">收起</button>';
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    return;
  }
  if (run.status === 'failed' || run.status === 'parse_failed') {
    body.innerHTML = `
      <div class="bar bad">${escapeHtml(run.note || run.error_message || '这次抽取没有成功')}</div>
      <p class="modal-meta">原文与资产都没有被改。可以调整要求后重跑一次。</p>${err}`;
    actions.innerHTML = `
      <button class="btn" id="ex-close">关闭</button>
      <button class="btn primary" id="ex-again">重新抽取</button>`;
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-again')?.addEventListener('click', () => {
      ex.run = null; ex.items = []; ex.error = ''; paintEx(root);
    });
    return;
  }

  if (run.stale) {
    // 原文在抽取之后改过：证据偏移对的是旧版，不能拿它入库
    body.innerHTML = `<div class="bar bad">文档在抽取之后被改过，这批候选的证据已失配；
      只能看，不能入库。需要就重新抽一次。</div>`;
    actions.innerHTML = '<button class="btn" id="ex-close">关闭</button>';
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    return;
  }

  const kinds = ['character', 'scene', 'prop', 'shot'];
  // 资产类型译名从 enums.js 取；`shot` 不是资产类型（只是这一屏的分组维度），留本地。
  const labels = { ...ASSET_KIND_LABELS, shot: '镜头' };
  const list = ex.items.filter((i) => i.kind === ex.kind);
  const tabs = kinds.map((k) => {
    const n = ex.items.filter((i) => i.kind === k).length;
    return `<button type="button" class="chip ${k === ex.kind ? 'blue' : 'plain'}"
              data-ex-kind="${k}">${labels[k]} ${n}</button>`;
  }).join('');
  const pendingShots = ex.kind === 'shot' ? list.filter((i) => i.status === 'pending') : [];
  const pageSize = 100;
  const pages = ex.kind === 'shot' ? 1 : Math.max(1, Math.ceil(list.length / pageSize));
  const page = ex.page = Math.min(ex.page || 0, pages - 1);
  const visible = pages === 1 ? list : list.slice(page * pageSize, (page + 1) * pageSize);
  const cards = visible.map(exCard).join('')
    || '<p class="hint u-text-left">这一类没有候选。</p>';
  const exportBtn = ex.kind === 'shot' && list.length
    ? `<a class="btn sm" target="_blank" rel="noopener"
          href="/api/extract/runs/${run.id}/shots.md">导出 Markdown</a>` : '';
  const importShotsBtn = ex.kind === 'shot' && pendingShots.length
    ? `<button type="button" class="btn primary sm" id="ex-import-shots">🎬 导入选中镜头 (${pendingShots.length})</button>` : '';
  const dedupedBanner = run.deduped && run.model_code === 'local-json'
    ? '<div class="bar ok">这份拆解已载入过，保留上次的入库进度。</div>'
    : run.deduped
    ? `<div class="bar ok row u-between u-wrap u-gap-8">
        <span>已命中 24 小时内同正文、同模型、同额外要求的抽取缓存（未重复计费）。</span>
        <button type="button" class="btn xs" id="ex-force-rerun">忽略缓存重新抽取</button>
      </div>` : '';
  body.innerHTML = `
    ${dedupedBanner}
    <div class="row u-between u-wrap u-gap-8">
      <div class="ai-ops" id="ex-kinds">${tabs}</div>
      <span id="ex-counts" class="t-desc" role="status">${escapeHtml(candidateCounts(ex.items.length, run.counts))}</span>
    </div>
    <p class="modal-meta">${escapeHtml(run.note || '')}</p>
    ${ex.importNote ? `<p class="bar ok" id="ex-import-note" role="status">${escapeHtml(ex.importNote)}</p>` : ''}
    ${err}
    ${shotImportHtml(ex, pendingShots)}
    ${pages > 1 ? `<div class="row u-gap-6">
      <button type="button" class="btn xs" id="ex-prev" ${page ? '' : 'disabled'}>上一页</button>
      <span>${page + 1} / ${pages}</span>
      <button type="button" class="btn xs" id="ex-next" ${page + 1 < pages ? '' : 'disabled'}>下一页</button>
    </div>` : ''}
    <div class="ex-list">${cards}</div>`;
  actions.innerHTML = `
    <button class="btn" id="ex-close">关闭</button>${exportBtn}${importShotsBtn}
    ${ex.importedEpisode ? '<button type="button" class="btn primary sm" id="ex-goto-shots">查看已导入分镜</button>' : ''}
    <button type="button" class="btn sm" id="ex-goto-assets">去资产中心</button>`;
  body.querySelector('#ex-prev')?.addEventListener('click', () => { ex.page--; paintEx(root); });
  body.querySelector('#ex-next')?.addEventListener('click', () => { ex.page++; paintEx(root); });
  if (ex.kind !== 'shot') bindMergePicker(body.querySelector('.ex-list'), ex.assets, ex.kind);
  actions.querySelector('#ex-goto-shots')?.addEventListener('click', () => {
    gotoEntry({ module: 'writing', sub: 2, episode_id: ex.importedEpisode, project_id: ex.pid, onEnter: closeEx });
  });
  body.querySelector('#ex-force-rerun')?.addEventListener('click', () => {
    ex.run = null;
    ex.items = [];
    ex.force = true;
    ex.error = '';
    paintEx(root);
  });
  body.querySelectorAll('[data-ex-kind]').forEach((btn) => {
    btn.addEventListener('click', () => { ex.page = 0; ex.kind = btn.dataset.exKind; paintEx(root); });
  });
  actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
  actions.querySelector('#ex-goto-assets')?.addEventListener('click', () => {
    closeEx();
    gotoEntry({ module: 'assets' });
  });
  const state = ex;
  bindShotImport(root, state, () => isCurrent(state), () => paintEx(root));
  bindExCards(root);
}

function exCard(item) {
  const p = item.payload || {};
  const title = p.name || p.summary || `候选 #${item.id}`;
  const fields = (EX_FIELDS[item.kind] || []).map(([key, label]) => {
    const value = Array.isArray(p[key]) ? p[key].join('、') : p[key];
    if (!value) return '';
    return `<div><span class="grp">${label}</span>${escapeHtml(String(value))}</div>`;
  }).join('');
  const selectable = item.kind === 'shot' && item.status === 'pending';
  const evidence = item.evidence || {};
  const targets = item.kind === 'shot' || item.status !== 'pending' || !store.can('asset:write') ? '' : `
      <button type="button" class="btn sm" data-ex-target="${item.id}" value="">并到已有资产…</button>
      <button class="btn sm" data-ex-merge="${item.id}">合并</button>
      <button class="btn sm" data-ex-accept="${item.id}">入库</button>`;
  return `
    <div class="ex-card" data-ex-card="${item.id}">
      <div class="row u-between u-gap-8">
        <div>${selectable
          ? `<label class="ex-shot-title"><input type="checkbox" class="ex-shot-chk" value="${item.id}" ${ex.omitted.has(item.id) ? '' : 'checked'}> `
          : ''}<span class="chip ${item.kind === 'shot' ? 'amber' : 'blue'}">${escapeHtml(item.kind_label)}</span>
          <b>${escapeHtml(title)}</b>${selectable ? '</label>' : ''}
          ${item.confidence != null ? `<span class="t-desc">把握 ${item.confidence}</span>` : ''}</div>
        <span class="chip ${item.status === 'pending' ? 'gray' : 'green'}">${escapeHtml(item.status_label)}</span>
      </div>
      <div class="ex-fields">${fields}</div>
      ${evidence.quote ? `<blockquote class="ex-quote">${escapeHtml(evidence.quote)}
        <span class="t-desc">原文 ${evidence.start}–${evidence.end}</span></blockquote>` : ''}
      <div class="row u-gap-6 u-wrap u-mt-8">
        ${item.status === 'pending' ? targets : ''}
        ${item.status === 'pending' && item.kind !== 'shot'
          ? `<button class="btn sm danger" data-ex-reject="${item.id}">驳回</button>` : ''}
      </div>
    </div>`;
}

function bindExCards(root) {
  const state = ex;
  const list = root.querySelector('.ex-list');
  const runId = state.run.id;
  list.addEventListener('click', async (event) => {
    const btn = event.target.closest('[data-ex-accept],[data-ex-merge],[data-ex-reject]');
    if (!btn || btn.disabled || state !== ex) return;
    const card = btn.closest('[data-ex-card]');
    const id = Number(card.dataset.exCard);
    const target = card.querySelector('[data-ex-target]');
    if (btn.hasAttribute('data-ex-merge') && !target.value) {
      target.click();
      return;
    }
    const current = () => state === ex && list.isConnected;
    card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    try {
      if (btn.hasAttribute('data-ex-merge')) await api.extractMerge(id, Number(target.value));
      else if (btn.hasAttribute('data-ex-accept')) await api.extractAccept(id);
      else await api.extractReject(id, '人工驳回');
      if (state !== ex || state.run?.id !== runId) return;
      const ticket = ++state.refreshSeq;
      const [run, items] = await Promise.all([api.extractRun(state.run.id), api.extractItems(state.run.id)]);
      if (state !== ex || state.run?.id !== runId || ticket !== state.refreshSeq) return;
      const previous = state.items;
      const canPatch = current() && !run.stale && !state.error && run.status === state.run.status
        && run.note === state.run.note && items.length === previous.length
        && items.every((item, i) => item.id === previous[i].id && item.kind === previous[i].kind);
      Object.assign(state, { run, items, error: '' });
      if (!canPatch) { paintEx(root); return; }
      root.querySelector('#ex-counts').textContent = candidateCounts(items.length, run.counts);
      const byId = new Map(items.map((item, i) => [item.id, i]));
      for (const el of list.querySelectorAll('[data-ex-card]')) {
        const i = byId.get(Number(el.dataset.exCard));
        if (JSON.stringify(previous[i]) !== JSON.stringify(items[i])) el.outerHTML = exCard(items[i]);
      }
    } catch (err) {
      if (state === ex && state.run?.id === runId) { state.error = err.message; paintEx(root); }
    }
  });
}

async function submitEx(root) {
  if (!ex || ex.busy || ex.loadingModel) return;
  if (!ex.options || ex.options.health_state !== 'ok') {
    ex.error = '文本 provider 现在不可用'; paintEx(root); return;
  }
  const o = ex.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !ex.confirm) {
    ex.error = '先勾选“我确认这次按供应商计费”'; paintEx(root); return;
  }
  const state = ex;
  ex.busy = true;
  ex.error = '';
  try {
    const run = await api.extractSubmit(ex.pid, {
      project_id: ex.pid, doc_id: ex.docId, instruction: ex.instruction,
      provider: o.provider, model: o.model,
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity, unit: o.unit,
        unit_price_micros: o.unit_price_micros,
        currency: o.currency, source: o.source,
      },
      user_confirmed_cloud: !isLocal,
      force: Boolean(ex.force),
    });
    if (state !== ex) return;
    await displayRun(root, state, run);
  } catch (err) {
    if (state !== ex) return;
    ex.error = err.message;
    paintEx(root);
  } finally {
    state.busy = false;
  }
}

function pollEx(root) {
  if (!ex) return;
  const state = ex;
  ex.timer = setTimeout(async () => {
    if (state !== ex) return;
    // 弹窗还活着吗？离开创作中心（换页会重画 #view-root）或点了关闭之后，
    // #ex-body 就不在页面里了——这时候必须自己停：原来只有 closeEx 会 clearTimeout，
    // 而它只在人按"关闭"时才跑，于是抽取跑到一半去别的页看一眼再回来，
    // 后台那条链还每隔几秒打一次 /api/extract/runs/{id}，谁也看不见它在打。
    if (!ex || !ex.run || !root.querySelector('#ex-body')) { ex = null; return; }
    try {
      state.run = await api.extractRun(ex.run.id);
      if (state !== ex) return;
      if (!root.querySelector('#ex-body')) { ex = null; return; }   // 等的时候被切走了
      if (ex.run.status === 'pending') { paintEx(root); pollEx(root); return; }
      state.items = await api.extractItems(ex.run.id);
    } catch (err) { state.error = err.message; }
    if (state !== ex) return;
    if (!root.querySelector('#ex-body')) { ex = null; return; }
    paintEx(root);
  }, EX_POLL_MS);
}

export { bindExtraction };
