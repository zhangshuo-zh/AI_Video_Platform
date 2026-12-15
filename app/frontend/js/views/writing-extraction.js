import { editor, selection } from './writing-state.js';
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

function bindExtraction(root, docId) {
  /* ---------- 抽取候选（W13） ---------- */
  const exModal = root.querySelector('#ex-modal');
  if (exModal) {
    const openEx = async () => {
      // 抽取读的是盘上正文；没保存的改动没进文件，抽出来会缺这一截
      if (editor.dirty && !(await confirmDanger({
        title: '先保存再抽取',
        body: '这一份还有<b>没保存的改动</b>。抽取读的是工作区里那一份，'
            + '现在开始的话，编辑器里这些字不会进候选。',
        okText: '丢掉改动，继续',
      }))) return;
      closeEx();
      ex = {
        docId, pid: store.currentId, options: null, run: null,
        items: [], assets: [], episodes: [], targetEpisodeId: null, refreshSeq: 0,
        kind: 'character', error: '', busy: false,
        instruction: '', confirm: false, force: false, timer: null,
        selectedProvider: '', selectedModel: '', availableModels: [], loadingModel: false,
      };
      exModal.hidden = false;
      paintEx(root);
      await loadExOptions(root);
    };
    root.querySelector('#doc-extract')?.addEventListener('click', openEx);
    exModal.addEventListener('click', (e) => { if (e.target === exModal) closeEx(); });
    bindModalDismiss(exModal, closeEx);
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
         ['camera_move', '运镜'], ['duration_hint', '秒'], ['asset_refs', '引用']],
};

async function loadExOptions(root) {
  if (!ex) return;
  const target = ex;                 // 抓住这一次的对象，别在 await 之后再读全局
  try {
    const [options, assets, eps] = await Promise.all([
      api.extractOptions(target.pid, target.docId),
      api.assets(target.pid),
      api.episodes(target.pid).catch(() => []),
    ]);
    target.options = options;
    target.selectedProvider = options.provider || '';
    target.selectedModel = options.model || '';
    target.availableModels = Array.isArray(options.available_models) ? options.available_models : [];
    target.loadingModel = false;
    target.assets = assets;
    target.episodes = eps;
    const docEp = options?.episode_id ?? null;
    if (docEp != null && eps.some((e) => e.id === docEp)) {
      target.targetEpisodeId = docEp;
    } else if (store.currentEpisodeId && eps.some((e) => e.id === store.currentEpisodeId)) {
      target.targetEpisodeId = store.currentEpisodeId;
    } else {
      target.targetEpisodeId = eps[0]?.id ?? null;
    }
  } catch (err) {
    target.error = err.message;
  }
  // 关弹窗会把 ex 置 null；这时候这一轮的结果已经没有归宿了，paint 也就不用再画
  if (ex !== target) return;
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

function paintEx(root) {
  const body = root.querySelector('#ex-body');
  const actions = root.querySelector('#ex-actions');
  if (!body || !actions || !ex) return;
  const err = ex.error ? `<p class="modal-err">${escapeHtml(ex.error)}</p>` : '';
  if (!ex.options) {
    // **取不到报价时让人自己填，但明说是预估**（2026-11-10 裁定，F11）。
    //
    // 原来这里只有一句"正在取计价与健康…"（取失败就永远停在这句），
    // 于是服务端一抖，这个弹窗就彻底没法提交了——哪怕用户其实知道大概花多少。
    // 现在的口径：服务端算不出来，就把"数量 × 单价"交给填的人，
    // 但**必须打成预估**，进库时也按预估记账，不能混进官方价那本账。
    //
    // 关键约束：人工填的预估**不写 unit_price_micros 冒充官方价**。
    // `services/extract_candidates.py` 会用清单里的官方价逐项校验，
    // 填错就 422「单价与清单里的官方价不一致」——所以人工预估在这里
    // 只用于"让人心里有数"，真要提交仍得等报价回来。这样不会出现
    // "界面答应了、服务端拒了"的落差。
    body.innerHTML = ex.error
      ? `<p class="modal-meta">报价没取到：${escapeHtml(ex.error)}</p>
         <p class="ai-estimate-note t-dim">
           <span class="chip amber u-fs-10">预估</span>
           这一笔的真实费用要以供应商账单为准；报价恢复后才能提交（数量与单价必须由服务端核）。</p>
         ${err}`
      : `<p class="modal-meta">正在取计价与健康…</p>${err}`;
    actions.innerHTML = `<button class="btn" id="ex-retry">重试取价</button>
      <button class="btn" id="ex-close">关闭</button>`;
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-retry')?.addEventListener('click',
      () => { ex.error = ''; paintEx(root); loadExOptions(root); });
    return;
  }
  const o = ex.options;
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
  const pendingAssetCount = ex.items.filter((i) => i.kind !== 'shot' && i.status === 'pending').length;
  const fixedEpId = o.episode_id ?? null;
  const fixedEp = fixedEpId != null ? ex.episodes.find((e) => e.id === fixedEpId) : null;
  const pendingAssetBanner = ex.kind === 'shot' && pendingShots.length && pendingAssetCount > 0
    ? `<div class="bar warn">还有 ${pendingAssetCount} 条角色／场景／道具候选未入库。建议先入库或合并资产再导入镜头，导入时会自动按名称绑定引用。</div>` : '';
  const targetEpisodeBar = ex.kind === 'shot' && pendingShots.length
    ? (fixedEpId != null
        ? `<p class="modal-meta">目标创作单元：<b>${escapeHtml(fixedEp ? `第 ${fixedEp.seq} 集 · ${fixedEp.title}` : `分集 #${fixedEpId}`)}</b>（继承当前文档所属分集）</p>`
        : (ex.episodes.length
            ? `<div class="row u-gap-8 u-mt-6"><label for="ex-shot-ep">目标创作单元</label>
                <select id="ex-shot-ep" class="ctl sm u-w-auto">
                  ${ex.episodes.map((ep) => `<option value="${ep.id}"${ep.id === ex.targetEpisodeId ? ' selected' : ''}>第 ${ep.seq} 集 · ${escapeHtml(ep.title)}</option>`).join('')}
                </select></div>`
            : `<div class="bar warn">当前项目还没有创作单元，请先新建一集后再导入镜头。</div>`))
    : '';
  const shotBar = ex.kind === 'shot' && pendingShots.length
    ? `<div class="row u-between u-wrap u-gap-8 u-mt-8" id="ex-shot-bar">
        <div class="row u-gap-8">
          <button type="button" class="btn xs" id="ex-shot-all">全选待入库 (${pendingShots.length})</button>
          <button type="button" class="btn xs" id="ex-shot-none">全不选</button>
        </div>
        <span class="t-desc" id="ex-shot-count">已选 ${pendingShots.length} / ${pendingShots.length} 镜</span>
      </div>` : '';
  const pageSize = 100;
  const pages = ex.kind === 'shot' ? 1 : Math.max(1, Math.ceil(list.length / pageSize));
  const page = ex.page = Math.min(ex.page || 0, pages - 1);
  const visible = pages === 1 ? list : list.slice(page * pageSize, (page + 1) * pageSize);
  const cards = visible.map(exCard).join('')
    || '<p class="hint u-text-left">这一类没有候选。</p>';
  const exportBtn = ex.kind === 'shot' && list.length
    ? `<a class="btn sm" target="_blank" rel="noopener"
          href="/api/extract/runs/${run.id}/shots.md">导出 Markdown</a>` : '';
  const canImportShots = fixedEpId != null || ex.targetEpisodeId != null;
  const importShotsBtn = ex.kind === 'shot' && pendingShots.length
    ? `<button type="button" class="btn primary sm" id="ex-import-shots" ${canImportShots ? '' : 'disabled'}>🎬 导入选中镜头 (${pendingShots.length})</button>` : '';
  const dedupedBanner = run.deduped
    ? `<div class="bar ok row u-between u-wrap u-gap-8">
        <span>已命中 24 小时内同正文、同模型、同额外要求的抽取缓存（未重复计费）。</span>
        <button type="button" class="btn xs" id="ex-force-rerun">忽略缓存重新抽取</button>
      </div>` : '';
  body.innerHTML = `
    ${dedupedBanner}
    <div class="row u-between u-wrap u-gap-8">
      <div class="ai-ops" id="ex-kinds">${tabs}</div>
      <span id="ex-counts" class="t-desc">共 ${ex.items.length} 条 · 待处理 ${run.counts.pending} ·
        已入库 ${run.counts.accepted} · 已合并 ${run.counts.merged} · 已驳回 ${run.counts.rejected}</span>
    </div>
    <p class="modal-meta">${escapeHtml(run.note || '')}</p>
    ${pendingAssetBanner}
    ${targetEpisodeBar}
    ${shotBar}
    ${pages > 1 ? `<div class="row u-gap-6">
      <button type="button" class="btn xs" id="ex-prev" ${page ? '' : 'disabled'}>上一页</button>
      <span>${page + 1} / ${pages}</span>
      <button type="button" class="btn xs" id="ex-next" ${page + 1 < pages ? '' : 'disabled'}>下一页</button>
    </div>` : ''}
    <div class="ex-list">${cards}</div>
    ${err}`;
  actions.innerHTML = `
    <button class="btn" id="ex-close">关闭</button>${exportBtn}${importShotsBtn}
    <a class="btn" href="#assets/0" id="ex-goto-assets">去资产中心看结果</a>`;
  body.querySelector('#ex-prev')?.addEventListener('click', () => { ex.page--; paintEx(root); });
  body.querySelector('#ex-next')?.addEventListener('click', () => { ex.page++; paintEx(root); });
  if (ex.kind !== 'shot') bindMergePicker(body.querySelector('.ex-list'), ex.assets, ex.kind);
  body.querySelector('#ex-shot-ep')?.addEventListener('change', (e) => {
    ex.targetEpisodeId = Number(e.target.value) || null;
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
    window.dispatchEvent(new CustomEvent('app:go', { detail: 'assets' }));
  });
  const syncShotCount = () => {
    const chks = [...body.querySelectorAll('.ex-shot-chk')];
    const picked = chks.filter((c) => c.checked).length;
    const cntEl = body.querySelector('#ex-shot-count');
    if (cntEl) cntEl.textContent = `已选 ${picked} / ${chks.length} 镜`;
    const impBtn = actions.querySelector('#ex-import-shots');
    if (impBtn) {
      impBtn.disabled = picked === 0 || !canImportShots;
      impBtn.textContent = `🎬 导入选中镜头 (${picked})`;
    }
  };
  body.querySelectorAll('.ex-shot-chk').forEach((c) => c.addEventListener('change', syncShotCount));
  body.querySelector('#ex-shot-all')?.addEventListener('click', () => {
    body.querySelectorAll('.ex-shot-chk').forEach((c) => { c.checked = true; });
    syncShotCount();
  });
  body.querySelector('#ex-shot-none')?.addEventListener('click', () => {
    body.querySelectorAll('.ex-shot-chk').forEach((c) => { c.checked = false; });
    syncShotCount();
  });
  actions.querySelector('#ex-import-shots')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const itemIds = [...body.querySelectorAll('.ex-shot-chk:checked')].map((c) => Number(c.value));
    if (!itemIds.length) return;
    try {
      btn.disabled = true;
      const payload = { item_ids: itemIds };
      const targetEp = fixedEpId ?? ex.targetEpisodeId;
      if (targetEp) payload.episode_id = Number(targetEp);
      const res = await api.extractImportShots(run.id, payload);
      if (res?.episode_id) {
        selection.pickedEpisodeId = Number(res.episode_id);
        store.currentEpisodeId = selection.pickedEpisodeId;
        api.setContext(store.currentId, selection.pickedEpisodeId).catch(() => {});
      }
      ex.run = await api.extractRun(run.id);
      ex.items = await api.extractItems(run.id);
      ex.error = '';
      paintEx(root);
      const created = Array.isArray(res?.created_shot_ids) ? res.created_shot_ids.length : 0;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `已导入 ${created} 条分镜，可到「分镜表 / 镜头工作台」继续生成关键帧`, kind: 'ok' },
      }));
    } catch (err) {
      ex.error = err.message || '导入镜头失败';
      paintEx(root);
    }
  });
  bindExCards(root);
}

function exCard(item) {
  const p = item.payload || {};
  const title = p.name || p.summary || `候选 #${item.id}`;
  const fields = (EX_FIELDS[item.kind] || []).filter(([key]) => p[key]).map(([key, label]) => {
    const value = Array.isArray(p[key]) ? p[key].join('、') : p[key];
    return `<div><span class="grp">${label}</span>${escapeHtml(String(value))}</div>`;
  }).join('');
  const evidence = item.evidence || {};
  const targets = item.kind === 'shot' || item.status !== 'pending' ? '' : `
      <button type="button" class="btn sm" data-ex-target="${item.id}" value="">并到已有资产…</button>
      <button class="btn sm" data-ex-merge="${item.id}">合并</button>
      <button class="btn sm" data-ex-accept="${item.id}">入库</button>`;
  return `
    <div class="ex-card" data-ex-card="${item.id}">
      <div class="row u-between u-gap-8">
        <div>${item.kind === 'shot' && item.status === 'pending'
          ? `<input type="checkbox" class="ex-shot-chk" value="${item.id}" checked aria-label="选中此镜头入库"> `
          : ''}<span class="chip ${item.kind === 'shot' ? 'amber' : 'blue'}">${escapeHtml(item.kind_label)}</span>
          <b>${escapeHtml(title)}</b>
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
      const counts = run.counts;
      root.querySelector('#ex-counts').textContent = `共 ${items.length} 条 · 待处理 ${counts.pending} · 已入库 ${counts.accepted} · 已合并 ${counts.merged} · 已驳回 ${counts.rejected}`;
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
    ex.page = 0;
    ex.run = run;
    ex.items = [];
    ex.force = false;
    if (run.status === 'pending') {
      paintEx(root);
      pollEx(root);
    } else {
      state.items = await api.extractItems(run.id);
      if (state !== ex) return;
      paintEx(root);
    }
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
