import { tabDraft, textDraft, draftNotice } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { episodeTarget, episodeTargetHtml, bindEpisodeTarget, resolveEpisode } from './writing-episode-target.js';
import { readUtf8File } from '../text-file.js';
import { submitTextJob } from '../submission.js';
import { charCount, SHARED_DOC_PRESETS, TAB_KIND, isAiTerminal } from './writing-shared.js';
import { escapeHtml, run, bindModalDismiss } from '../util.js';
import { runAiSummaryExtract, cancelSummary } from './writing-summary.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { clearEditor } from './writing-state.js';
import { modelGridHtml, syncModelGrid } from './writing-model-picker.js';
import { documentPriceHtml } from './writing-pricing.js';
import { paintAssetPicker, paintReferencePicker } from './writing-context-picker.js';
import { publicStatus } from '../validation.js';
import { closeAi } from './writing-rewrite.js';
import { gotoEntry } from '../goto.js';
import { rememberAdaptation, versionLabel } from './novel-script.js';

// 项目级 AI 起草（分集右侧「+」）。和文档内改写分开：起草提交前不创建文档，
// 结果只进结构化预览，确认保存才落盘。jobId 一旦拿到就只认它。
let ndDraft = null;
let ndDraftOptionsSeq = 0;
const ND_POLL_MS = 1500;

// AI 起草的结构池／结局库：单选、可选，再点一次取消（留空交给 AI 自由发挥）。
const ND_STRUCTURES = [
  '危机爆发型（经典正剧）',
  '内部连锁翻车局（雪球乌龙）',
  '离巢外出 / 反客为主局',
  '倒叙悬念拼图局',
  '双线鸡同鸭讲错位局',
  '极限倒计时救场局',
  '规则漏洞 / 反向内卷局',
  '日常微缩生活流（冷幽默）',
];
const ND_ENDINGS = [
  '歪打正着但净赚有限',
  '虚惊一场劫后余生',
  '体面躺平型搞砸',
  '错位得失（面子/里子反差）',
  '留白“暗雷”尾声',
  '主线跑偏意外开花',
  '西西弗斯式回到原点',
];

function openCreatedDocument(created, tab, project, reset, adaptation) {
  gotoEntry({ module: 'writing', sub: tab, project_id: project, episode_id: created.episode_id,
    param: created.id, onEnter: () => {
      reset();
      if (adaptation) rememberAdaptation(adaptation.source, created.id);
    } });
}

function bindNewDocument(root, tab, resetEditor, signal) {
  /* ---------- 新建（弹窗）：分集默认 AI 起草，切换可导入外部稿件；共用直接手动新建 ---------- */
  const modal = root.querySelector('#nd-modal');
  if (modal) {
    const boxEl = modal.querySelector('.modal-box');
    const headEl = root.querySelector('#nd-head');
    const titleEl = root.querySelector('#nd-title');
    const titlePresetsEl = root.querySelector('#nd-title-presets');
    const summaryRowEl = root.querySelector('#nd-summary-row');
    const summaryEl = root.querySelector('#nd-summary');
    const summaryAiBtn = root.querySelector('#nd-summary-ai-btn');
    const bodyEl = root.querySelector('#nd-body');
    const bodyCountEl = root.querySelector('#nd-body-count');
    const fileBtn = root.querySelector('#nd-file-btn');
    const fileInput = root.querySelector('#nd-file-input');
    const manualErrorEl = root.querySelector('#nd-manual-error');
    const saveBtn = root.querySelector('#nd-save');
    const modeTabsEl = root.querySelector('#nd-mode-tabs');
    const manualPane = root.querySelector('#nd-pane-manual');
    const aiPane = root.querySelector('#nd-pane-ai');
    const BODY_PLACEHOLDER_MANUAL = '可以先空着，建好再写';
    const BODY_PLACEHOLDER_IMPORT = '请粘贴外部小说／剧本正文，或点击右上角导入 .txt / .md 文件';
    const project = store.currentId;
    const targetField = root.querySelector('#nd-target');
    let newDocTargetEpId = null;
    let adaptation = null;
    let target = null;
    let reader = null;
    let drafts;
    modal.addEventListener('draft-close', () => { drafts?.close(); drafts = null; adaptation = null; });
    let saving = false;
    const active = () => !modal.hidden && modal.isConnected && project === store.currentId;
    function paintTarget() {
      targetField.hidden = !target;
      targetField.innerHTML = target ? episodeTargetHtml('nd', target, { shared: true }) : '';
      if (target) bindEpisodeTarget(targetField, target);
    }
    function abortRead() {
      reader?.abort();
      reader = null;
      bodyEl.readOnly = false;
      saveBtn.disabled = false;
    }

    const setManualError = (text) => {
      if (manualErrorEl) manualErrorEl.textContent = text || '';
    };
    const updateBodyCount = () => {
      if (!bodyCountEl || !bodyEl) return;
      bodyCountEl.textContent = `${charCount(bodyEl.value).toLocaleString('en-US')} 字`;
    };
    const syncManualPane = () => {
      const importing = Boolean(target) || newDocTargetEpId != null;
      if (summaryRowEl) summaryRowEl.hidden = !importing;
      if (fileBtn) fileBtn.hidden = false;
      if (bodyEl) {
        bodyEl.classList.toggle('is-import', importing);
        bodyEl.rows = importing ? 12 : 5;
        bodyEl.setAttribute('aria-required', String(importing));
        bodyEl.labels?.[0]?.classList.toggle('field-required', importing);
        bodyEl.placeholder = importing ? BODY_PLACEHOLDER_IMPORT : BODY_PLACEHOLDER_MANUAL;
      }
      if (saveBtn) saveBtn.textContent = adaptation ? '保存为本集剧本' : importing ? '导入并保存' : '建这份文档';
      if (bodyEl && adaptation) bodyEl.placeholder = '在这里写入或导入剧本。保存后，可与原章同屏对照。';
    };

    const close = () => {
      if (saving) return;
      abortRead();
      closeNewDraft(root);
    };

    const setMode = (mode, { focusTitle = false } = {}) => {
      const isAi = mode === 'ai';
      const isEpisode = newDocTargetEpId != null;
      // 分集新建的两个 Tab 都保持宽模式，切换时宽度不跳；全项目共用保持紧凑宽度。
      boxEl?.classList.toggle('wide', isAi || isEpisode || Boolean(target));
      syncManualPane();
      if (manualPane) manualPane.hidden = isAi;
      if (aiPane) aiPane.hidden = !isAi;
      modeTabsEl?.querySelectorAll('[data-nd-mode]').forEach((btn) => {
        const on = btn.dataset.ndMode === mode;
        btn.classList.toggle('on', on);
        btn.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      if (ndDraft) ndDraft.mode = mode;
      if (isAi) {
        cancelSummary(summaryEl);
        paintNdAi(root);
        if (ndDraft && !ndDraft.setupStarted) {
          ndDraft.setupStarted = true;
          startNdDraftSetup(root);
        }
      } else if (focusTitle) {
        titleEl.focus();
      }
    };

    const renderTitlePresets = () => {
      titlePresetsEl.innerHTML = SHARED_DOC_PRESETS.map((t) => `
        <button type="button" class="btn xs nd-title-preset-btn"
                data-nd-title-preset="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('');
      titlePresetsEl.querySelectorAll('[data-nd-title-preset]').forEach((btn) => {
        btn.addEventListener('click', () => {
          titleEl.value = btn.dataset.ndTitlePreset || '';
          titleEl.dispatchEvent(new Event('input', { bubbles: true }));
          titleEl.focus();
        });
      });
    };

    const openNewDoc = (presetEpId, groupLabel, importing = false, link = null) => {
      abortRead();
      cancelSummary(summaryEl);
      adaptation = link;
      const source = link?.source;
      newDocTargetEpId = presetEpId;
      target = importing ? episodeTarget(store.episodes) : null;
      paintTarget();
      headEl.textContent = importing ? `导入${tab === 1 ? '剧本' : '小说'}原稿`
        : groupLabel ? `新建文档 · ${groupLabel}` : '新建文档';
      headEl.classList.toggle('novel-script-heading', !!source);
      if (source) {
        headEl.textContent = `改编剧本 · ${groupLabel}`;
        const origin = document.createElement('small');
        origin.textContent = `${source.title} · ${versionLabel(source)}`;
        headEl.append(origin);
      }
      root.querySelector('#nd-tab-manual').textContent = source ? '手写 / 导入' : '导入外部稿件';
      titleEl.value = source ? Array.from(source.title).slice(0, 72).join('') + ' · 剧本' : '';
      delete titleEl.dataset.fileTitle; bodyEl.value = '';
      if (summaryEl) summaryEl.value = '';
      if (fileInput) fileInput.value = '';
      setManualError('');
      updateBodyCount();
      titlePresetsEl.hidden = importing || newDocTargetEpId != null;
      if (!titlePresetsEl.hidden) renderTitlePresets();
      if (ndDraft?.timer) clearTimeout(ndDraft.timer);
      ndDraft = null;
      ndDraftOptionsSeq += 1;
      const canAi = newDocTargetEpId != null;
      if (modeTabsEl) modeTabsEl.hidden = !canAi;
      syncManualPane();
      drafts?.dispose();
      drafts = textDraft({
        box: source ? tabDraft('adapt-script', project, presetEpId, source.id)
          : tabDraft('new-document', project, tab, presetEpId ?? null, importing),
        fields: [titleEl, bodyEl, summaryEl], host: manualPane.querySelector('.modal-body'),
        restored: updateBodyCount, signal,
      });
      modal.hidden = false;
      if (canAi) {
        initNdDraft(root, newDocTargetEpId, source ? 'script' : TAB_KIND[tab], link);
        setMode(source ? 'manual' : 'ai');
      } else {
        setMode('manual', { focusTitle: !importing });
        if (importing) fileBtn.focus();
      }
    };

    modal.addEventListener('start-script', ({ detail }) => {
      if (modal.hidden && detail.source.project === project && detail.source.target === store.currentEpisodeId
          && store.can('doc:write')) openNewDoc(detail.source.target, detail.label, false, detail);
    });

    bodyEl?.addEventListener('input', () => {
      if (manualErrorEl?.textContent) setManualError('');
      updateBodyCount();
    });
    summaryEl?.addEventListener('input', () => {
      if (manualErrorEl?.textContent) setManualError('');
    });
    summaryAiBtn?.addEventListener('click', () => {
      runAiSummaryExtract({
        btn: summaryAiBtn,
        targetInput: summaryEl,
        getTitle: () => titleEl?.value || '',
        getContent: () => bodyEl?.value || '',
      });
    });
    fileBtn?.addEventListener('click', () => fileInput?.click());
    fileInput?.addEventListener('change', async () => {
      const file = fileInput.files && fileInput.files[0];
      if (!file) { fileInput.value = ''; return; }
      fileInput.value = '';
      abortRead();
      const current = reader = new AbortController();
      bodyEl.readOnly = saveBtn.disabled = true;
      try {
        if (!/\.(txt|md)$/i.test(file.name)) throw new Error('请选择 .txt 或 .md 文件。');
        if (!file.size) throw new Error('文件为空，请重新选择。');
        const text = await readUtf8File(file, current.signal);
        if (reader !== current || !active()) return;
        if (!text.trim() || text.includes('\0')) throw new Error('未找到有效的正文内容。');
        bodyEl.value = text;
        updateBodyCount();
        setManualError('');
        if (!titleEl.value.trim() || titleEl.value === titleEl.dataset.fileTitle) {
          titleEl.value = String(file.name).replace(/\.(txt|md)$/i, '').trim().slice(0, 80);
          titleEl.dataset.fileTitle = titleEl.value;
        }
        drafts?.save();
        if (target) {
          const input = targetField.querySelector('input');
          input.placeholder = titleEl.value.slice(0, 60) || '默认使用文档标题';
        }
      } catch (err) {
        if (reader === current && active()) setManualError(err.message + (bodyEl.value ? '原正文已保留。' : ''));
      } finally {
        if (reader === current) {
          reader = null;
          bodyEl.readOnly = saveBtn.disabled = false;
        }
      }
    });
    root.querySelector('#doc-import')?.addEventListener('click', () => openNewDoc(null, '', true));
    titleEl.addEventListener('input', () => {
      if (target) targetField.querySelector('input').placeholder = titleEl.value.trim().slice(0, 60) || '默认使用文档标题';
    });

    // 分组右侧的「+」与空态里的「＋ 新建」都走这里：记录目标分组后直接开新建文档弹窗
    root.querySelectorAll('[data-tree-ep-add]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const raw = btn.dataset.treeEpAdd;
        const epId = raw != null && raw !== '' && Number.isFinite(Number(raw)) ? Number(raw) : null;
        openNewDoc(epId, btn.dataset.epLabel);
      });
    });

    modeTabsEl?.querySelectorAll('[data-nd-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.dataset.ndMode;
        if (mode === 'ai' && newDocTargetEpId == null) return;
        setMode(mode, { focusTitle: mode === 'manual' });
      });
    });

    const create = async () => {
      const title = titleEl.value.trim();
      if (!title) return fieldError(titleEl, '请填写文档标题。', manualErrorEl);
      if (reader || saving || !active()) return;
      const importing = Boolean(target) || newDocTargetEpId != null;
      const content = bodyEl.value;
      if (importing && !content.trim()) {
        const msg = '请先贴入或导入正文内容';
        return fieldError(bodyEl, msg, manualErrorEl);
      }
      setManualError('');
      const summary = importing ? String(summaryEl?.value || '').trim() : '';
      const link = adaptation;
      let created = null;
      saving = true;
      manualPane.querySelector('.modal-body').inert = true;
      modeTabsEl.inert = true;
      const ok = await run(target ? '导入' : '新建', async () => {
        const episodeId = target
          ? await resolveEpisode(target, title, active, paintTarget)
          : newDocTargetEpId;
        if (link) await link.verify();
        if (!active() || adaptation !== link) return;
        created = await api.createDocument(project, {
          episode_id: episodeId,
          kind: link ? 'script' : TAB_KIND[tab],
          title,
          content,
          summary,
        });
      }, { btn: saveBtn });
      saving = false;
      manualPane.querySelector('.modal-body').inert = false;
      modeTabsEl.inert = false;
      if (!ok || !created?.id) return;
      drafts?.clear();
      drafts = null;
      if (!active()) return;
      close();
      openCreatedDocument(created, link ? 1 : tab, project, resetEditor, link);
    };
    saveBtn?.addEventListener('click', create);
    root.querySelector('#nd-cancel')?.addEventListener('click', close);
    modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
    bindModalDismiss(modal, close);
  }
}

/* =======================================================================
   项目级 AI 起草（分集右侧「+」的新建弹窗 · AI 起草模式）
   两幕：配置（要求/结构/结局/上下文/模型/计价）→ 提交后轮询 → 结构化预览与保存。
   ======================================================================= */

function closeNewDraft(root) {
  if (ndDraft?.timer) clearTimeout(ndDraft.timer);
  ndDraft = null;
  ndDraftOptionsSeq += 1;
  const scope = root && typeof root.querySelector === 'function' ? root : document;
  const modal = scope.querySelector('#nd-modal');
  if (modal) {
    modal.dispatchEvent(new Event('draft-close'));
    cancelSummary(modal.querySelector('#nd-summary'));
    modal.hidden = true;
    const box = modal.querySelector('.modal-box');
    if (box) box.classList.remove('wide');
  }
}

function initNdDraft(root, episodeId, kind, adaptation) {
  const box = adaptation ? tabDraft('adapt-instruction', store.currentId, episodeId, adaptation.source.id)
    : tabDraft('instruction', store.currentId, episodeId, kind);
  const saved = box.read();
  const instruction = typeof saved === 'string' ? saved : '';
  if (instruction) draftNotice('已恢复本集创意要求，请重新核对模型和费用。', 'ok');
  ndDraft = {
    box,
    pid: store.currentId,
    episodeId,
    kind,
    mode: 'ai',
    adaptation,
    instruction: instruction || (adaptation ? '将参考原文《' + adaptation.source.title + '》改编为本集剧本，保留主要人物、场景和关键情节。' : ''),
    structure: '',
    ending: '',
    assetIds: [],
    availableAssets: [],
    assetsLoaded: false,
    assetsTouched: false,
    refDocIds: adaptation ? [adaptation.source.id] : [],
    refDocs: [],
    refDocsLoaded: false,
    refDocsTouched: false,
    provider: null,
    model: null,
    availableModels: [],
    loadingModel: false,
    options: null,
    priceError: '',
    error: '',
    jobId: null,
    preview: null,
    previewForm: null,
    busy: false,
    timer: null,
  };
}

async function startNdDraftSetup(root) {
  const target = ndDraft;
  if (!target || !target.pid) return;
  try {
    const docs = await api.documents(target.pid);
    if (ndDraft !== target) return;
    target.refDocs = Array.isArray(docs) ? docs : [];
  } catch {
    if (ndDraft !== target) return;
    target.refDocs = [];
  }
  target.refDocsLoaded = true;
  if (!target.refDocsTouched && !(target.refDocIds || []).length) {
    // 打开时默认预选前 2 篇全项目共用文档（如系列圣经 + 写作规范）
    const shared = target.refDocs.filter((d) => d.episode_id == null).slice(0, 2);
    target.refDocIds = shared.map((d) => d.id);
  }
  paintNdRefDocs(root);
  if (ndDraft === target) loadNdOptions(root);
}

function ndModelGridHtml() {
  return modelGridHtml('nd', ndDraft);
}

function syncNdModelView(root, { repaintModels = false } = {}) {
  if (!ndDraft) return;
  syncModelGrid(root, 'nd', ndDraft.loadingModel, ndDraft,
    repaintModels ? ndModelGridHtml() : undefined);
  const loading = root.querySelector('#nd-model-loading');
  if (loading) loading.textContent = ndDraft.loadingModel ? '正在更新模型与报价…' : '';
  const priceBox = root.querySelector('#nd-price');
  if (priceBox) priceBox.classList.toggle('is-loading', ndDraft.loadingModel);
  const priceLabel = root.querySelector('#nd-price-label');
  if (priceLabel) priceLabel.textContent = ndDraft.options?.execution_mode === 'local' ? '运行方式与健康' : '费用预估';
  const confirmWrap = root.querySelector('#nd-confirm-wrap');
  if (confirmWrap) {
    confirmWrap.hidden = !ndDraft.options || ndDraft.options.execution_mode === 'local';
  }
  const btn = root.querySelector('#nd-draft-submit');
  if (btn) {
    btn.disabled = ndDraft.busy || ndDraft.loadingModel
      || !ndDraft.options || ndDraft.options.health_state !== 'ok';
  }
}

function selectNdModel(root, provider, model) {
  if (!ndDraft || ndDraft.loadingModel || ndDraft.busy) return;
  if (ndDraft.options && provider === ndDraft.provider && model === ndDraft.model) return;
  ndDraft.provider = provider;
  ndDraft.model = model;
  ndDraft.loadingModel = true;
  ndDraft.error = '';
  syncNdModelView(root, { repaintModels: true });
  loadNdOptions(root);
}

function ndPriceHtml(o, detailsOpen) {
  return documentPriceHtml(o, 'nd', detailsOpen);
}

function paintNdAi(root) {
  const pane = root.querySelector('#nd-pane-ai');
  if (!pane || !ndDraft) return;
  if (ndDraft.jobId) {
    paintNdPreview(root);
    return;
  }
  const target = ndDraft;
  const structureChips = ND_STRUCTURES.map((s) => {
    const on = target.structure === s;
    return `<button type="button" class="nd-pick-chip${on ? ' on' : ''}" data-nd-structure="${escapeHtml(s)}"
              aria-pressed="${on ? 'true' : 'false'}">${escapeHtml(s)}</button>`;
  }).join('');
  const endingChips = ND_ENDINGS.map((s) => {
    const on = target.ending === s;
    return `<button type="button" class="nd-pick-chip${on ? ' on' : ''}" data-nd-ending="${escapeHtml(s)}"
              aria-pressed="${on ? 'true' : 'false'}">${escapeHtml(s)}</button>`;
  }).join('');
  const priceHtml = target.options
    ? ndPriceHtml(target.options)
    : (target.loadingModel
        ? '<span class="t-dim">正在取计价…</span>'
        : (target.priceError
            ? `<span class="t-bad">${escapeHtml(target.priceError)}</span>`
            : '<span class="t-dim">正在取计价…</span>'));
  pane.innerHTML = `
    <div class="modal-body">
      <p class="modal-meta u-m-0">${target.adaptation ? '已锁定原章作为参考，最多取开头 6000 字。' : '按本集要求与所选结构／结局起一份新稿。'}先生成预览，<b>确认保存前不会新增文档</b>。</p>

      <label class="modal-label" for="nd-instruction">创意 / 本集要求（可选）</label>
      <textarea id="nd-instruction" class="ctl" rows="3" maxlength="2000"
                placeholder="可写本集危机、当下热点、要出场的外部角色、必须推进的主线等">${escapeHtml(target.instruction)}</textarea>

      <div class="nd-pick-block">
        <span class="modal-label">结构池（可选，再次点击可取消，留空由 AI 自由发挥）</span>
        <div class="nd-pick-list" id="nd-structure-list">${structureChips}</div>
      </div>
      <div class="nd-pick-block">
        <span class="modal-label">结局库（可选，再次点击可取消，留空由 AI 自由发挥）</span>
        <div class="nd-pick-list" id="nd-ending-list">${endingChips}</div>
      </div>

      <div class="ai-ctx-box" id="nd-ctx-box">
        <div class="ai-ctx-head">
          <span>上下文注入</span>
          <span class="t-dim" id="nd-ctx-summary">未附加</span>
        </div>
        <div class="ai-ctx-row">
          <div class="ai-ctx-row-head">
            <span class="ai-ctx-sublabel">资产设定</span>
            <div class="ai-ctx-head-right" id="nd-asset-head-right"></div>
          </div>
          <div id="nd-ctx-assets"></div>
        </div>
        <div class="ai-ctx-row">
          <div class="ai-ctx-row-head">
            <span class="ai-ctx-sublabel">参考文档（最多 2 篇）</span>
          </div>
          <div id="nd-ref-docs"></div>
        </div>
      </div>

      <div class="ai-price-head ex-model-heading">
        <span class="modal-label">模型选型</span>
        <span class="t-dim ex-model-loading" id="nd-model-loading"></span>
      </div>
      <div class="ex-model-grid ai-model-grid" id="nd-model-grid" aria-label="AI 起草模型"
           aria-busy="false">${ndModelGridHtml()}</div>
      <div class="ai-price-head">
        <span class="modal-label" id="nd-price-label">费用预估</span>
      </div>
      <div id="nd-price" class="ai-price-compact">${priceHtml}</div>
      <p class="modal-err" id="nd-error">${escapeHtml(target.error)}</p>
    </div>
    <div class="modal-actions">
      <div class="ai-actions-bar">
        <label class="ai-confirm-inline" id="nd-confirm-wrap" hidden>
          <input type="checkbox" id="nd-confirm">
          <span>我确认这次按供应商计费（云端调用）</span>
        </label>
        <div class="ai-actions-btns">
          <button class="btn" id="nd-ai-cancel">取消</button>
          <button class="btn primary" id="nd-draft-submit" disabled>开始起草</button>
        </div>
      </div>
    </div>`;

  pane.querySelector('#nd-instruction')?.addEventListener('input', (e) => {
    if (ndDraft !== target) return;
    target.instruction = e.target.value;
    target.box.write(target.instruction || null);
  });
  pane.querySelectorAll('[data-nd-structure]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (ndDraft !== target) return;
      const val = btn.dataset.ndStructure || '';
      target.structure = target.structure === val ? '' : val;
      pane.querySelectorAll('[data-nd-structure]').forEach((b) => {
        const on = (b.dataset.ndStructure || '') === target.structure;
        b.classList.toggle('on', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    });
  });
  pane.querySelectorAll('[data-nd-ending]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (ndDraft !== target) return;
      const val = btn.dataset.ndEnding || '';
      target.ending = target.ending === val ? '' : val;
      pane.querySelectorAll('[data-nd-ending]').forEach((b) => {
        const on = (b.dataset.ndEnding || '') === target.ending;
        b.classList.toggle('on', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    });
  });
  pane.querySelector('#nd-model-grid')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-nd-model-card]');
    if (!btn) return;
    selectNdModel(root, btn.dataset.ndProvider, btn.dataset.ndModel);
  });
  pane.querySelector('#nd-ai-cancel')?.addEventListener('click', () => closeNewDraft(root));
  pane.querySelector('#nd-draft-submit')?.addEventListener('click', () => submitNdDraft(root));

  paintNdAssets(root);
  paintNdRefDocs(root);
  updateNdCtxSummary(root);
  syncNdModelView(root);
}

function paintNdAssets(root) {
  paintAssetPicker(root, 'nd', ndDraft, () => {
    paintNdAssets(root);
    updateNdCtxSummary(root);
    loadNdOptions(root);
  });
}

function paintNdRefDocs(root) {
  paintReferencePicker(root, 'nd', ndDraft, () => {
    paintNdRefDocs(root);
    updateNdCtxSummary(root);
    loadNdOptions(root);
  });
  if (ndDraft?.adaptation) {
    const item = root.querySelector(`[data-nd-ref-doc="${ndDraft.adaptation.source.id}"]`);
    if (item) item.disabled = true;
  }
}

function updateNdCtxSummary(root, optionsData = null) {
  const el = root.querySelector('#nd-ctx-summary');
  if (!el || !ndDraft) return;
  const parts = [];
  const assetCount = (ndDraft.assetIds || []).length;
  if (assetCount > 0) parts.push(`资产 ${assetCount} 项`);
  const refN = (ndDraft.refDocIds || []).length;
  if (refN > 0) parts.push(`${refN} 篇参考`);
  const ctxChars = Number(optionsData?.context_chars ?? ndDraft.options?.context_chars ?? 0);
  const suffix = ctxChars > 0 ? `（约 +${ctxChars.toLocaleString()} 字）` : '';
  el.textContent = `${parts.length ? parts.join(' + ') : '未附加'}${suffix}`;
}

async function loadNdOptions(root) {
  if (!ndDraft) return;
  const target = ndDraft;
  const box = root.querySelector('#nd-price');
  if (!box) return;
  const seq = ++ndDraftOptionsSeq;
  target.loadingModel = true;
  target.priceError = '';
  syncNdModelView(root);
  // 已有报价时原地保持占位，避免清空成一行「正在取计价…」导致弹窗闪烁
  if (!box.querySelector('.ai-price-summary')) {
    box.innerHTML = '<span class="t-dim">正在取计价…</span>';
  }
  try {
    const data = await api.projectDraftOptions(target.pid, {
      episode_id: target.episodeId,
      kind: target.kind,
      include_assets: (target.assetIds || []).length > 0,
      asset_filter: true,
      asset_ids: [...(target.assetIds || [])],
      ref_doc_ids: [...(target.refDocIds || [])],
      provider: target.provider,
      model: target.model,
    });
    if (ndDraft !== target || ndDraftOptionsSeq !== seq || !box.isConnected) return;
    target.options = data;
    target.priceError = '';
    target.provider = data.provider;
    target.model = data.model;
    target.availableModels = Array.isArray(data.available_models) ? data.available_models : [];
    target.loadingModel = false;
    if (!target.assetsLoaded) {
      target.availableAssets = Array.isArray(data.available_assets) ? data.available_assets : [];
      target.assetsLoaded = true;
    }
    paintNdAssets(root);
    const wasOpen = Boolean(box.querySelector('details.ai-price-details')?.open);
    box.innerHTML = ndPriceHtml(data, wasOpen);
    updateNdCtxSummary(root, data);
    syncNdModelView(root, { repaintModels: true });
  } catch (err) {
    if (ndDraft !== target || ndDraftOptionsSeq !== seq || !box.isConnected) return;
    target.options = null;
    target.loadingModel = false;
    target.priceError = `取不到计价：${err.message}`;
    if (!target.assetsLoaded) {
      target.availableAssets = [];
      target.assetsLoaded = true;
      paintNdAssets(root);
    }
    box.innerHTML = `<span class="t-bad">${escapeHtml(target.priceError)}</span>`;
    updateNdCtxSummary(root);
    syncNdModelView(root);
  }
}

async function submitNdDraft(root) {
  if (!ndDraft || ndDraft.busy || ndDraft.loadingModel) return;
  const target = ndDraft;
  const errEl = root.querySelector('#nd-error');
  const setErr = (text) => { if (errEl) errEl.textContent = text; };
  if (!target.options) { setErr('计价还没取到，稍等一下再提交'); return; }
  if (target.options.health_state !== 'ok') {
    setErr(`文本 provider 现在不可用：${target.options.health_detail}`);
    return;
  }
  const o = target.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !root.querySelector('#nd-confirm')?.checked) {
    setErr('先勾选"确认按供应商计费"，再开始起草');
    return;
  }
  target.busy = true;
  target.error = '';
  const btn = root.querySelector('#nd-draft-submit');
  if (btn) { btn.disabled = true; btn.textContent = '正在提交…'; }
  try {
    if (target.adaptation) {
      await target.adaptation.verify();
      if (ndDraft !== target || target.mode !== 'ai') return;
      if (target.options !== o || target.loadingModel) throw new Error('选项已变化，请核对后重新提交。');
      if (!target.refDocIds.includes(target.adaptation.source.id)) throw new Error('原章未选中，请重新发起改编。');
    }
    const job = await submitTextJob(target, api.projectDraftSubmit, target.pid, {
      episode_id: target.episodeId,
      kind: target.kind,
      instruction: target.instruction || '',
      structure_mode: target.structure || '',
      ending_mode: target.ending || '',
      include_assets: (target.assetIds || []).length > 0,
      asset_ids: [...(target.assetIds || [])],
      ref_doc_ids: [...(target.refDocIds || [])],
      provider: target.provider,
      model: target.model,
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity,
        unit: o.unit,
        unit_price_micros: o.unit_price_micros,
        currency: o.currency,
        source: o.source,
      },
      user_confirmed_cloud: !isLocal,
    });
    if (ndDraft !== target) return;
    target.box.write(null);
    target.jobId = job.job_id;
    target.preview = { ...job, ready: false, note: job.note || '作业已排队，生成完成后会自动展示结构化预览。' };
    target.previewForm = null;
    target.busy = false;
    paintNdPreview(root);
    pollNdDraft(root, job.job_id);
  } catch (err) {
    if (ndDraft !== target) return;
    target.error = err.message;
    setErr(err.message);
  } finally {
    if (ndDraft === target) {
      target.busy = false;
      if (!target.jobId) {
        const again = root.querySelector('#nd-draft-submit');
        if (again) again.textContent = '开始起草';
        syncNdModelView(root);
      }
    }
  }
}

async function pollNdDraft(root, jobId) {
  if (!ndDraft || ndDraft.jobId !== jobId) return;
  const target = ndDraft;
  const modal = root.querySelector('#nd-modal');
  if (!modal || !modal.isConnected) { closeNewDraft(root); return; }
  try {
    const data = await api.projectDraftJob(target.pid, jobId);
    if (ndDraft !== target || target.jobId !== jobId) return;
    const wasReady = Boolean(target.preview?.ready);
    target.preview = data;
    if (data.ready && (!wasReady || !target.previewForm)) {
      target.previewForm = {
        title: data.title || '',
        summary: data.summary || '',
        content: data.content || '',
        outro: data.outro || '',
      };
    }
    target.error = '';
    paintNdPreview(root);
    if (!isAiTerminal(data.status)) {
      target.timer = setTimeout(() => pollNdDraft(root, jobId), ND_POLL_MS);
    }
  } catch (err) {
    if (ndDraft !== target || target.jobId !== jobId) return;
    target.error = `查不到作业状态：${err.message}`;
    paintNdPreview(root);
  }
}

function resetNdDraftPreview(root) {
  if (!ndDraft) return;
  if (ndDraft.timer) clearTimeout(ndDraft.timer);
  ndDraft.timer = null;
  ndDraft.jobId = null;
  ndDraft.preview = null;
  ndDraft.previewForm = null;
  ndDraft.error = '';
  ndDraft.busy = false;
  paintNdAi(root);
}

function paintNdPreview(root) {
  const pane = root.querySelector('#nd-pane-ai');
  if (!pane || !ndDraft) return;
  const p = ndDraft.preview || {};
  const jobId = ndDraft.jobId;
  const done = Boolean(p.ready);
  const terminal = isAiTerminal(p.status || 'queued');
  if (!done) {
    const tone = p.status === 'succeeded' ? 'green'
      : p.status === 'failed' || p.status === 'cancelled' ? 'red' : 'blue';
    pane.innerHTML = `
      <div class="modal-body">
        <div class="ai-status">
          <span class="chip ${tone}" title="${escapeHtml(p.status_label || p.status || '')}">${escapeHtml(publicStatus(p.status || 'queued'))}</span>
          <span class="t-dim">作业 #${escapeHtml(String(jobId ?? ''))} · ${terminal ? escapeHtml(p.status_label || '') : '正在起草，界面每 1.5 秒问一次'}</span>
        </div>
        ${p.note ? `<p class="modal-meta u-m-0">${escapeHtml(p.note)}</p>` : ''}
        ${p.error_message ? `<p class="modal-err">${escapeHtml(p.error_message)}</p>` : ''}
        ${ndDraft.error ? `<p class="modal-err">${escapeHtml(ndDraft.error)}</p>` : ''}
        <p class="modal-meta u-m-0">生成完成后会在这里展示主标题、故事简介、正文与文末引子；确认保存前不会写入本集。</p>
      </div>
      <div class="modal-actions">
        <div class="nd-draft-actions">
          ${terminal || ndDraft.error ? '<button class="btn" id="nd-draft-again">返回重拟</button>' : ''}
          <div class="ai-actions-btns">
            <button class="btn" id="nd-draft-cancel">取消</button>
          </div>
        </div>
      </div>`;
    pane.querySelector('#nd-draft-cancel')?.addEventListener('click', () => closeNewDraft(root));
    pane.querySelector('#nd-draft-again')?.addEventListener('click', () => resetNdDraftPreview(root));
    return;
  }
  const form = ndDraft.previewForm || {
    title: p.title || '',
    summary: p.summary || '',
    content: p.content || '',
    outro: p.outro || '',
  };
  ndDraft.previewForm = form;
  const alts = Array.isArray(p.alt_titles)
    ? p.alt_titles.map((t) => String(t || '').trim()).filter(Boolean)
    : [];
  const altsHtml = alts.length ? `
    <div class="nd-pick-block">
      <span class="modal-label">备选标题（点一下填入主标题）</span>
      <div class="nd-pick-list">
        ${alts.map((t) => `<button type="button" class="nd-pick-chip" data-nd-alt-title="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('')}
      </div>
    </div>` : '';
  pane.innerHTML = `
    <div class="modal-body">
      <div class="nd-draft-preview">
        <p class="modal-meta u-m-0">${escapeHtml(p.note || '预览已生成，确认保存后才会写入本集文档。')}</p>
        <div class="ai-status">
          <span class="chip green">${escapeHtml(p.status_label || '预览就绪')}</span>
          <span class="t-dim">作业 #${escapeHtml(String(jobId ?? ''))}</span>
        </div>
        ${altsHtml}
        <div class="form-grid nd-draft-fields">
          <label for="nd-draft-title">主标题</label>
          <input id="nd-draft-title" class="ctl" maxlength="80" autocomplete="off"
                 value="${escapeHtml(form.title)}" placeholder="给这份稿子起个标题">
          <label for="nd-draft-summary" class="top">故事简介</label>
          <textarea id="nd-draft-summary" class="ctl" rows="2" maxlength="1000"
                    placeholder="故事简介（可留空）">${escapeHtml(form.summary)}</textarea>
          <label for="nd-draft-content" class="top">故事正文</label>
          <textarea id="nd-draft-content" class="ctl nd-draft-content" rows="12" spellcheck="false"
                    placeholder="纯净故事正文">${escapeHtml(form.content)}</textarea>
          <label for="nd-draft-outro">文末引子</label>
          <input id="nd-draft-outro" class="ctl" maxlength="500"
                 value="${escapeHtml(form.outro)}" placeholder="文末引子 / 结尾钩子（可留空）">
        </div>
        <p class="modal-err" id="nd-draft-error">${escapeHtml(ndDraft.error || '')}</p>
      </div>
    </div>
    <div class="modal-actions">
      <div class="nd-draft-actions">
        <button class="btn" id="nd-draft-again">返回重拟</button>
        <div class="ai-actions-btns">
          <button class="btn" id="nd-draft-cancel">取消</button>
          <button class="btn primary" id="nd-draft-save">确认保存进本集</button>
        </div>
      </div>
    </div>`;

  const titleInput = pane.querySelector('#nd-draft-title');
  const summaryInput = pane.querySelector('#nd-draft-summary');
  const contentInput = pane.querySelector('#nd-draft-content');
  const outroInput = pane.querySelector('#nd-draft-outro');
  pane.querySelectorAll('[data-nd-alt-title]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (!ndDraft || ndDraft.previewForm !== form) return;
      const t = btn.dataset.ndAltTitle || '';
      form.title = t;
      if (titleInput) titleInput.value = t;
      pane.querySelectorAll('[data-nd-alt-title]').forEach((b) => {
        b.classList.toggle('on', (b.dataset.ndAltTitle || '') === t);
      });
    });
  });
  titleInput?.addEventListener('input', (e) => {
    if (ndDraft && ndDraft.previewForm === form) form.title = e.target.value;
  });
  summaryInput?.addEventListener('input', (e) => {
    if (ndDraft && ndDraft.previewForm === form) form.summary = e.target.value;
  });
  contentInput?.addEventListener('input', (e) => {
    if (ndDraft && ndDraft.previewForm === form) form.content = e.target.value;
  });
  outroInput?.addEventListener('input', (e) => {
    if (ndDraft && ndDraft.previewForm === form) form.outro = e.target.value;
  });
  pane.querySelector('#nd-draft-again')?.addEventListener('click', () => resetNdDraftPreview(root));
  pane.querySelector('#nd-draft-cancel')?.addEventListener('click', () => closeNewDraft(root));
  pane.querySelector('#nd-draft-save')?.addEventListener('click', () => saveNdDraftDocument(root));
}

async function saveNdDraftDocument(root) {
  if (!ndDraft || ndDraft.busy) return;
  const target = ndDraft;
  const form = target.previewForm;
  if (!form) return;
  const errEl = root.querySelector('#nd-draft-error');
  const setErr = (text) => { if (errEl) errEl.textContent = text || ''; };
  const title = String(form.title || '').trim();
  if (!title) {
    setErr('请先填写主标题');
    root.querySelector('#nd-draft-title')?.focus();
    return;
  }
  target.busy = true;
  const btn = root.querySelector('#nd-draft-save');
  if (btn) { btn.disabled = true; btn.textContent = '正在保存…'; }
  setErr('');
  try {
    if (target.adaptation) await target.adaptation.verify();
    if (ndDraft !== target || store.currentId !== target.pid) return;
    const created = await api.createDocument(target.pid, {
      episode_id: target.episodeId,
      kind: target.kind,
      title,
      summary: String(form.summary || '').trim(),
      outro: String(form.outro || '').trim(),
      content: String(form.content || ''),
    });
    if (!created || created.id == null) throw new Error('后端没有返回新文档 id');
    if (ndDraft !== target) return;
    closeNewDraft(root);
    openCreatedDocument(created, target.kind === 'script' ? 1 : 0, target.pid,
      () => { clearEditor(); closeAi(); }, target.adaptation);
  } catch (err) {
    if (ndDraft !== target) return;
    target.busy = false;
    setErr(err.message || '保存失败');
    if (btn) { btn.disabled = false; btn.textContent = '确认保存进本集'; }
  }
}

export { closeNewDraft, bindNewDocument };
