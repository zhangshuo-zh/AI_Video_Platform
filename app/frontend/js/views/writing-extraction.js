import { localPosition } from '../workspace/preparation.js';
import { tabDraft } from '../studio/drafts.js';
import { extractionImportHtml, bindExtractionImport } from '../extraction-import.js';
import { shotImportHtml, bindShotImport } from './writing-shot-import.js';
import { sameSource, shotBoard, bindShotBoard, orderedShots, importedShotsTarget, openImportedShots } from './script-shots.js';
import { getSub } from '../navstate.js';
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
import { candidateTone } from './extract-review.js';

// 文本抽取（W13）。和 AI 改写分开：抽取的产物是候选，不是一份新正文，
// 因此它有自己的弹窗、自己的轮询与自己的"确认入库"动作。
let ex = null;
let exOptionsSeq = 0;
const EX_POLL_MS = 2000;

function bindExtraction(root, docId, save) {
  const exModal = root.querySelector('#ex-modal');
  if (exModal) {
    const script = getSub('writing') === 1;
    const openEx = async (runId = null) => {
      if (!exModal.hidden || !exModal.isConnected || docId !== editor.draftFor || !store.can('doc:write')) return;
      // 抽取以落盘版本为准。保存出错或保存期间继续输入时，不进入旧版的抽取流程。
      if (editor.dirty) {
        const agreed = await confirmDanger({
          title: '保存正文后抽取',
          body: '将当前改动保存为新版本，再从该版本抽取候选。确认后仍需选择是否提交模型。',
          danger: false, okText: '保存并继续',
        });
        if (!agreed || !exModal.isConnected || !(await save()) || editor.dirty) return;
      }
      if (!exModal.isConnected || !exModal.hidden || docId !== editor.draftFor) return;
      closeEx();
      const title = root.querySelector('#doc-editor-title');
      const doc = { id: docId, kind: script ? 'script' : 'novel', title: title.textContent, episode_id: Number(title.dataset.docEp) || null,
        base_version: editor.draftVersion };
      ex = {
        docId, doc, script, modal: exModal, pid: store.currentId, options: null, run: null,
        area: root.querySelector('#doc-text'),
        items: [], assets: [], target: null, refreshSeq: 0, deciding: 0, omitted: new Set(),
        kind: 'character', error: '', busy: false,
        instruction: '', confirm: false, force: false, timer: null,
        selectedProvider: '', selectedModel: '', availableModels: [], loadingModel: false,
      };
      root.querySelector('#ex-body').inert = root.querySelector('#ex-actions').inert = false;
      exModal.hidden = false;
      mountExisting(root, ex, runId);
      paintEx(root);
      if (!runId) await loadExOptions(root);
    };
    const trigger = root.querySelector('#doc-extract');
    trigger?.addEventListener('click', () => openEx());
    if (script) trigger?.addEventListener('script:shots', e => {
      const id = e.detail?.runId;
      if (Number.isSafeInteger(id) && id > 0 && !editor.dirty) void openEx(id);
    });
    exModal.addEventListener('click', (e) => { if (e.target === exModal) closeEx(); });
    bindModalDismiss(exModal, closeEx);
    return () => { if (ex?.modal === exModal) closeEx(true); };
  }
}

function closeEx(dispose) {
  if (ex?.writing && dispose !== true) return;
  if (ex?.timer) clearTimeout(ex.timer);
  const modal = ex?.modal;
  if (ex?.script && ex.run && dispose !== true && isCurrent(ex)) {
    ex.area?.dispatchEvent(new Event('writing-extraction-changed'));
  }
  ex = null;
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
  state.materials ??= Promise.all([store.can('asset:read') ? api.assets(state.pid) : [], api.episodes(state.pid)]).catch(err => {
    state.materials = null;
    throw err;
  });
  return state.materials;
}

// 历史和已有拆解入口不依赖模型报价。报价迟到也不能重画正在填写的导入表单。
function mountExisting(root, state, runId) {
  const host = root.querySelector('#ex-existing');
  host.inert = false;
  host.innerHTML = `<button class="btn sm" id="ex-resume" hidden></button>${extractionImportHtml()}
    <span class="modal-err" role="status" data-existing-error></span>`;
  const resume = host.querySelector('#ex-resume');
  const error = host.querySelector('[data-existing-error]');
  const same = run => sameSource(state, run);
  const show = async run => {
    if (!isCurrent(state) || state.run || state.busy) return;
    if (!same(run) || !['pending', 'done'].includes(run.status)) {
      error.textContent = '批次或正文版本已变化，请刷新文档后再查看。';
      return;
    }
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
  // 稿件面板带回的是批次编号，直接复查该批，不重新取价，也不退回到另一个批次。
  if (runId) {
    host.inert = state.opening = true;
    api.extractRun(runId).then(run => {
      if (run.id !== runId) throw new Error('批次已变化，请刷新文档。');
      return show(run);
    }).catch(err => { error.textContent = err.message; }).finally(() => {
      if (!isCurrent(state)) return;
      state.opening = host.inert = false;
      if (state.run) return;
      paintEx(root);
      loadExOptions(root);
    });
    return;
  }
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
  if (state.script && !sameSource(state, run)) {
    state.run = { ...run, stale: true };
    paintEx(root);
    return;
  }
  const items = run.status === 'pending' ? [] : await api.extractItems(run.id);
  if (!isCurrent(state)) return;
  // 与文本提取工作区使用同一份标签页草稿。快捷操作只提交原候选，不可越过未保存的校对。
  state.hasDraft = id => Boolean(tabDraft('extract-item', state.pid, run.id, id).read());
  Object.assign(state, { run, items, page: 0, force: false, loadingModel: false, error: '', omitted: new Set(),
    importedEpisode: null, importNote: '', receipt: null, includeAssets: new Set(), includeDialogue: false,
    kind: state.script && items.some(i => i.kind === 'shot') ? 'shot' :
      items.find(row => row.status === 'pending')?.kind || 'character' });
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

/** 模型切换保留指令及明细展开状态。供应商或报价变化后重新确认本次计费。 */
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
  if (!ex?.options || ex.loadingModel || ex.busy) return;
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
    if (ex !== target || target.run || exOptionsSeq !== seq) return;
    // 只替换报价与模型清单；instruction / force 仍留在原表单和 ex 状态中。
    target.options = options;
    target.confirm = root.querySelector('#ex-confirm').checked = false;
    target.selectedProvider = options.provider || provider;
    target.selectedModel = options.model || model;
    const incoming = Array.isArray(options.available_models) ? options.available_models : [];
    target.availableModels = incoming.length ? incoming : target.availableModels;
    target.loadingModel = false;
    syncExModelView(root, { repaintModels: true });
  } catch (err) {
    if (ex !== target || target.run || exOptionsSeq !== seq) return;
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
  const review = ex.script && ex.run?.status === 'done' && !ex.run.stale;
  ex.modal.classList.toggle('script-review', review);
  if (ex.script) ex.modal.querySelector('.modal-head').textContent = review
    ? `校对候选 · ${ex.doc.title}` : '提取分镜与资产';
  if (ex.opening && !ex.run) {
    body.innerHTML = '<p role="status">正在核对剧本版本与候选…</p>';
    actions.innerHTML = '<button class="btn" id="ex-close">取消</button>';
    actions.querySelector('#ex-close').onclick = closeEx;
    return;
  }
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
        <span>${ex.script ? '先校对镜头和原文，再选择分集导入。资产与台词可选。' : '抽取角色／场景／道具／镜头，候选确认后才入库。'}</span>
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
                placeholder="${ex.script ? '例如：按场次拆镜，标出景别、运镜和对白' : '例如：只抽这一章出场的人物；镜头按段落切'}">${escapeHtml(ex.instruction)}</textarea>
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
  if (run.stale) {
    body.innerHTML = `<div class="bar bad">文档已变化，这批候选的证据已失配。请刷新文档，再从新版提取。</div>`;
    actions.innerHTML = '<button class="btn" id="ex-close">关闭</button>';
    actions.querySelector('#ex-close').onclick = closeEx;
    return;
  }
  if (run.status === 'pending') {
    body.innerHTML = `
      <p class="modal-meta">作业 <b>#${run.job_id}</b> 已入队；模型跑完后候选才会出现。</p>
      <div class="ai-status"><span class="chip blue">${escapeHtml(run.status_label)}</span>
        <span class="t-dim">${ex.error ? '状态读取中断，可手动重试' : '每 2 秒看一次状态'}</span></div>
      ${err}`;
    actions.innerHTML = '<button class="btn" id="ex-close">收起</button>' +
      (ex.error ? '<button class="btn primary" id="ex-read-run">重新读取</button>' : '');
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-read-run')?.addEventListener('click', () => {
      ex.error = '';
      paintEx(root);
      pollEx(root);
    });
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
      if (!ex.options) loadExOptions(root);
    });
    return;
  }

  const board = ex.script && ex.kind === 'shot';
  const imported = importedShotsTarget(run, ex.receipt, ex.doc);
  const kinds = ex.script ? ['shot', 'character', 'scene', 'prop'] : ['character', 'scene', 'prop', 'shot'];
  // 资产类型译名从 enums.js 取；`shot` 不是资产类型（只是这一屏的分组维度），留本地。
  const labels = { ...ASSET_KIND_LABELS, shot: '镜头' };
  const group = ex.items.filter((i) => i.kind === ex.kind);
  const list = board ? orderedShots(group) : group;
  const tabs = kinds.map((k) => {
    const n = ex.items.filter((i) => i.kind === k).length;
    return `<button type="button" class="chip ${k === ex.kind ? 'blue' : 'plain'}"
              aria-pressed="${k === ex.kind}" data-ex-kind="${k}" ${k === 'shot' && ex.deciding ? 'disabled' : ''}>${labels[k]} ${n}</button>`;
  }).join('');
  const pendingShots = ex.kind === 'shot' && !ex.blocked ? list.filter(i =>
    i.status === 'pending' && (!board || i.evidence?.quote?.trim())) : [];
  const pageSize = 100;
  const pages = ex.kind === 'shot' ? 1 : Math.max(1, Math.ceil(list.length / pageSize));
  const page = ex.page = Math.min(ex.page || 0, pages - 1);
  const visible = pages === 1 ? list : list.slice(page * pageSize, (page + 1) * pageSize);
  const cards = board ? shotBoard(ex, list, shotImportHtml(ex, pendingShots)) :
    `<div class="ex-list">${visible.map(exCard).join('') || '<p class="hint u-text-left">这一类没有候选。</p>'}</div>`;
  const exportBtn = ex.kind === 'shot' && list.length
    ? `<a class="btn sm" target="_blank" rel="noopener"
          href="/api/extract/runs/${run.id}/shots.md">导出 Markdown</a>` : '';
  const importShotsBtn = ex.kind === 'shot' && pendingShots.length
    ? `<button type="button" class="btn primary sm" id="ex-import-shots">导入选中镜头 (${pendingShots.length})</button>` : '';
  const dedupedBanner = run.deduped && run.model_code === 'local-json'
    ? '<div class="bar ok">这份拆解已载入过，保留上次的入库进度。</div>'
    : run.deduped
    ? `<div class="bar ok row u-between u-wrap u-gap-8">
        <span>已命中 24 小时内同正文、同模型、同额外要求的抽取缓存（未重复计费）。</span>
        <button type="button" class="btn xs" id="ex-force-rerun">忽略缓存重新抽取</button>
      </div>` : '';
  body.innerHTML = `
    ${ex.blocked ? '' : dedupedBanner}
    ${ex.blocked ? '' : `<div class="row u-between u-wrap u-gap-8">
      <div class="ai-ops" id="ex-kinds">${tabs}</div>
      <span id="ex-counts" class="t-desc" role="status">${escapeHtml(candidateCounts(ex.items.length, run.counts))}</span>
    </div>`}
    ${run.note ? `<p class="modal-meta">${escapeHtml(run.note)}</p>` : ''}
    ${ex.importNote ? `<p class="bar ok" id="ex-import-note" role="status">${escapeHtml(ex.importNote)}</p>` : ''}
    ${err}
    ${board ? '' : shotImportHtml(ex, pendingShots)}
    ${pages > 1 ? `<div class="row u-gap-6">
      <button type="button" class="btn xs" id="ex-prev" ${page ? '' : 'disabled'}>上一页</button>
      <span>${page + 1} / ${pages}</span>
      <button type="button" class="btn xs" id="ex-next" ${page + 1 < pages ? '' : 'disabled'}>下一页</button>
    </div>` : ''}
    ${ex.blocked ? '' : cards}`;
  actions.innerHTML = `
    <button class="btn" id="ex-close">关闭</button>${exportBtn}
    ${store.can('asset:read') ? `<button type="button" class="btn sm" id="ex-goto-assets">去资产中心</button>
      <button type="button" class="btn sm ${board ? '' : 'primary'}" id="ex-check-batch">校对这批资产</button>` : ''}
    ${imported ? '<button type="button" class="btn sm" id="ex-goto-shots">定位新增分镜</button>' : ''}
    ${importShotsBtn}`;
  body.querySelector('#ex-prev')?.addEventListener('click', () => { ex.page--; paintEx(root); });
  body.querySelector('#ex-next')?.addEventListener('click', () => { ex.page++; paintEx(root); });
  ex.refreshPicker = ex.kind === 'shot' ? null : bindMergePicker(body.querySelector('.ex-list'), ex.assets, ex.kind);
  actions.querySelector('#ex-goto-shots')?.addEventListener('click', () => {
    openImportedShots(imported, closeEx);
  });
  body.querySelector('#ex-force-rerun')?.addEventListener('click', () => {
    ex.run = null;
    ex.items = [];
    ex.force = true;
    ex.confirm = false;
    ex.error = '';
    paintEx(root);
  });
  body.querySelectorAll('[data-ex-kind]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (ex.kind === btn.dataset.exKind || ex.importing || ex.blocked) return;
      ex.page = 0;
      ex.kind = btn.dataset.exKind;
      paintEx(root);
    });
  });
  actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
  actions.querySelector('#ex-check-batch')?.addEventListener('click', () => {
    gotoEntry({ module: 'assets', sub: 2, project_id: ex.pid, onEnter: () => {
      localPosition('extractDesk').fromRun = run.id;
      closeEx();
    }});
  });
  actions.querySelector('#ex-goto-assets')?.addEventListener('click', () => {
    gotoEntry({ module: 'assets', sub: 0, project_id: ex.pid, onEnter: closeEx });
  });
  const state = ex;
  if (board) bindShotBoard(body, state, closeEx);
  bindShotImport(root, state, () => isCurrent(state), () => paintEx(root));
  if (state.kind !== 'shot') bindExCards(root);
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
  const pendingAsset = item.kind !== 'shot' && item.status === 'pending';
  const drafted = pendingAsset && ex.hasDraft(item.id);
  const targets = !pendingAsset || drafted || !evidence.quote?.trim() || ex.run.stale || !store.can('asset:write') ? '' : `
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
        <span class="chip ${candidateTone(item.status)}">${escapeHtml(item.status_label || '状态未知')}</span>
      </div>
      <div class="ex-fields">${fields}</div>
      ${evidence.quote ? `<blockquote class="ex-quote">${escapeHtml(evidence.quote)}
        <span class="t-desc">原文 ${evidence.start}–${evidence.end}</span></blockquote>` : ''}
      <div class="row u-gap-6 u-wrap u-mt-8">
        ${drafted ? '<span class="hint">有校对草稿，请点「校对这批资产」继续。</span>' : targets}
        ${pendingAsset && !drafted && store.can('doc:write')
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
    if (state.hasDraft(id)) {
      card.outerHTML = exCard(state.items.find(row => row.id === id));
      return;
    }
    const target = card.querySelector('[data-ex-target]');
    if (btn.hasAttribute('data-ex-merge') && !target.value) {
      target.click();
      return;
    }
    const current = () => state === ex && list.isConnected;
    card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    // 允许并行校对不同资产。镜头要等全部回执落定，避免迟到的资产刷新重画导入表单。
    state.deciding++;
    root.querySelector('[data-ex-kind=shot]').disabled = true;
    try {
      let decision;
      if (btn.hasAttribute('data-ex-merge')) {
        const chosen = state.assets.find(a => a.id === Number(target.value));
        if (!chosen) throw Error('请重新选择目标资产。');
        decision = await api.extractMerge(id, chosen.id, chosen.version);
      } else if (btn.hasAttribute('data-ex-accept')) decision = await api.extractAccept(id, { skip_existing:true });
      else await api.extractReject(id, '人工驳回');
      if (state !== ex || state.run?.id !== runId) return;
      // 先吸收本次写回的版本和别名，再刷新候选。并行请求只允许最后一份刷新替换列表，
      // 但每个成功回执都必须生效，否则下次合并会误用上一版资产。
      const asset = decision?.asset;
      if (asset) {
        const index = state.assets.findIndex(a => a.id === asset.id);
        if (index < 0) state.assets.push(asset);
        else state.assets[index] = asset;
        state.refreshPicker?.();
      }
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
    } finally {
      state.deciding--;
      const shots = root.querySelector('[data-ex-kind=shot]');
      if (isCurrent(state) && shots) shots.disabled = state.deciding > 0;
    }
  });
}

async function submitEx(root) {
  if (!ex || ex.busy || ex.loadingModel) return;
  if (!ex.options || ex.options.health_state !== 'ok') {
    ex.error = '文本模型现在不可用，请选择其他模型。'; paintEx(root); return;
  }
  const o = ex.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !ex.confirm) {
    ex.error = '先勾选“我确认这次按供应商计费”'; paintEx(root); return;
  }
  const state = ex;
  ex.busy = true;
  ex.error = '';
  const submit = root.querySelector('#ex-start');
  submit.disabled = true;
  submit.setAttribute('aria-busy', 'true');
  try {
    // 报价与提取之间可能跨过一次保存。剧本页提交前重新读版本，避免按另一稿生成。
    if (state.script) {
      const source = await api.docContent(state.docId);
      if (!isCurrent(state)) return;
      if (o.version !== source.version || source.version !== state.doc.base_version ||
          o.doc_id !== state.docId || o.episode_id !== state.doc.episode_id || editor.dirty) {
        throw new Error('剧本版本或分集已更新，请刷新后重新提取。');
      }
      if (!isLocal && !state.confirm) throw new Error('请重新确认本次计费。');
    }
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
    submit.removeAttribute('aria-busy');
    submit.disabled = false;
  }
}

function pollEx(root) {
  if (!ex) return;
  const state = ex;
  ex.timer = setTimeout(async () => {
    if (!isCurrent(state)) return;
    try {
      const run = await api.extractRun(state.run.id);
      if (isCurrent(state)) await displayRun(root, state, run);
    } catch (err) {
      if (!isCurrent(state)) return;
      state.error = err.message;
      paintEx(root);
    }
  }, EX_POLL_MS);
}

export { bindExtraction };
