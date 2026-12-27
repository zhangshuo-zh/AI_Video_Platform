import { tabDraft, draftNotice, offerDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { englishPromptState } from './asset-view-plan.js';
import { setEditSession } from '../edit-session.js';
import { confirmDanger, escapeHtml } from '../util.js';


const BASIC_FIELDS = '#ad-kind, #ad-name, #ad-tags, #ad-aliases, #ad-summary, #ad-global, [data-attr-key], #ad-prompt, #ad-prompt-en, #ad-prompt-en-source, #ad-prop-length, #ad-prop-width, #ad-prop-thickness, #ad-prop-estimated';

const PROMPT_HISTORY_LIMIT = 8;
const split = (v) => v.split(/[,，]/).map((x) => x.trim()).filter(Boolean);

export const ATTR_FIELDS_BY_KIND = {
  character: [
    { key: 'vibe_render', label: '画风质感与体态', placeholder: '例：电影级 UE5 3D 国漫 CG 渲染，清冷克制' },
    { key: 'body_age', label: '年龄段与体型', placeholder: '例：成年女性，约 7.5 头身清瘦修长' },
    { key: 'face_shape', label: '脸型与骨相', placeholder: '例：东亚清雅美型骨相，鹅蛋脸，下颌收敛' },
    { key: 'eyes_makeup', label: '眉眼与眼妆', placeholder: '例：眼型狭长微垂，淡霜灰蓝瞳，眼尾淡绯' },
    { key: 'hair_style', label: '发型与发色', placeholder: '例：银灰近白长发，中分垂顺及腰，额前碎发' },
    { key: 'hair_accessory', label: '发饰与头饰', placeholder: '例：头顶素银小莲冠，白绢松系' },
    { key: 'outfit', label: '主服饰与材质', placeholder: '例：月白窄袖道袍，外罩半透霜青长披' },
    { key: 'accessories', label: '随身配饰与器物', placeholder: '例：左腰青铜小丹炉，右腰素鞘长剑' },
  ],
  scene: [
    { key: 'vibe_render', label: '画风质感与氛围', placeholder: '例：赛璐璐线稿，幽静而空旷' },
    { key: 'space_layout', label: '空间结构与构图', placeholder: '例：石阶从前景通向中庭，回廊沿两侧延伸' },
    { key: 'architecture', label: '建筑风格与时期', placeholder: '例：明代木构院落，歇山顶与斗拱' },
    { key: 'lighting_weather', label: '光照与天气时段', placeholder: '例：薄雾清晨，东侧斜光穿过回廊' },
    { key: 'palette_material', label: '主色调与材质', placeholder: '例：灰青石板与栗色木梁，铜件带锈绿' },
    { key: 'focal_landmarks', label: '核心地标与陈设', placeholder: '例：中庭中央立一口青铜钟，左侧摆两只石灯' },
  ],
  prop: [
    { key: 'vibe_render', label: '画风质感与风格', placeholder: '例：半写实厚涂，复古机械风' },
    { key: 'shape_scale', label: '造型轮廓与尺寸比例', placeholder: '例：掌心大小的扁圆表壳，短柄约占全长三分之一' },
    { key: 'material_craft', label: '主体材质与工艺', placeholder: '例：冲压黄铜外壳，玻璃镜面嵌入铜框' },
    { key: 'color_finish', label: '配色与表面质感', placeholder: '例：暗金配墨绿，主体拉丝，边缘抛光' },
    { key: 'wear_detail', label: '岁月痕迹与特殊纹样', placeholder: '例：边缘有细划痕，背面蚀刻三圈同心纹' },
    { key: 'functional_parts', label: '结构细节与部件', placeholder: '例：顶部有滚花旋钮，右侧铰链连接翻盖' },
  ],
};

const CONSISTENCY_SUFFIX_BY_KIND = {
  character: '正面、侧面、背面比例一致。',
  scene: '不同镜头下空间布局、光照与核心地标保持一致。',
  prop: '不同视角下道具比例、材质与部件位置保持一致。',
};

function readPromptHistory(assetId) {
  try {
    const items = JSON.parse(window.localStorage.getItem(`fv.prompt_history.${assetId}`) || '[]');
    if (!Array.isArray(items)) return [];
    const history = [];
    for (const item of items) {
      if (typeof item?.prompt !== 'string' || typeof item.savedAt !== 'string'
        || !Number.isFinite(Date.parse(item.savedAt))) continue;
      const { prompt, savedAt, attrs, summary, source } = item;
      const snapshot = { prompt, savedAt };
      if (attrs && typeof attrs === 'object' && !Array.isArray(attrs)) {
        snapshot.attrs = Object.fromEntries(Object.entries(attrs).filter(([, value]) => typeof value === 'string'));
      }
      if (typeof summary === 'string') snapshot.summary = summary;
      if (typeof source === 'string') snapshot.source = source;
      history.push(snapshot);
      if (history.length === PROMPT_HISTORY_LIMIT) break;
    }
    return history;
  } catch {
    return [];
  }
}

function savePromptSnapshot(assetId, prompt, { attrs = null, summary = null, source = '' } = {}) {
  const history = readPromptHistory(assetId);
  const normAttrs = attrs && typeof attrs === 'object' ? attrs : null;
  const samePrompt = history[0]?.prompt === prompt;
  const sameAttrs = JSON.stringify(history[0]?.attrs || null) === JSON.stringify(normAttrs);
  if (samePrompt && sameAttrs) return history;
  const snapshot = {
    prompt,
    ...(normAttrs ? { attrs: normAttrs } : {}),
    ...(typeof summary === 'string' ? { summary } : {}),
    ...(source ? { source } : {}),
    savedAt: new Date().toISOString(),
  };
  const updated = [snapshot, ...history.slice(0, PROMPT_HISTORY_LIMIT - 1)];
  try {
    window.localStorage.setItem(`fv.prompt_history.${assetId}`, JSON.stringify(updated));
    return updated;
  } catch {
    return history;
  }
}

// 草稿跨同一资产的重绘保留。监听器和保存快照只属于本次挂载。
export function bindAssetForm({
  root, id, a, projectId, isNew, kindSel, saveBtn, saveTvBtn, imageCard,
  cache, activeTab, renderTvPreview, hasPendingImages,
}) {
  let savedAssetId = id;
  const boxFor = assetId => tabDraft('asset-fields', projectId, assetId);
  let box = boxFor(id);
  const fieldKey = (el) => el.dataset.attrKey || el.id;
  const basicFields = saveBtn ? [...root.querySelectorAll(BASIC_FIELDS)] : [];
  const readBasicFields = () => new Map(basicFields.map((el) => [fieldKey(el),
    el.type === 'checkbox' ? el.checked : el.value]));
  let savedFields = readBasicFields();
  const savedDraft = saveBtn && box.read();
  const keys = basicFields.map(fieldKey).filter(k => savedDraft?.values && Object.hasOwn(savedDraft.values, k)
    && typeof savedDraft.values[k] === typeof savedFields.get(k));
  let offer;
  const restore = () => {
    for (const el of basicFields) {
      const key = fieldKey(el);
      if (!keys.includes(key)) continue;
      if (el.type === 'checkbox') el.checked = savedDraft.values[key];
      else el.value = savedDraft.values[key];
    }
    const attrsCard = root.querySelector('#ad-attrs-card');
    if (kindSel && attrsCard) attrsCard.hidden = false;
  };
  if (keys.some(key => savedFields.get(key) !== savedDraft.values[key])) {
    if (keys.every(key => savedFields.get(key) === savedDraft.base?.[key] || savedFields.get(key) === savedDraft.values[key])) {
      restore();
      draftNotice('已恢复资产文字草稿。待上传的图片请重新核对。', 'ok');
    } else {
      offer = offerDraft(root.querySelector('[data-ad-panel="basic"]'), () => {
        restore();
        onBasicFieldsChanged();
      }, () => { box.write(null); }, '资产已更新。恢复会替换表单中相应字段，请先核对。');
    }
  }
  let dirty = false;
  const onBeforeUnload = (event) => {
    event.preventDefault();
    event.returnValue = '';
  };
  const setDirty = (value) => {
    if (dirty === value) return;
    dirty = value;
    saveBtn?.classList.toggle('is-dirty', value);
    syncTopSave();
    if (value) {
      saveBtn?.setAttribute('aria-description', '有未保存的变更');
      window.addEventListener('beforeunload', onBeforeUnload);
    } else {
      saveBtn?.removeAttribute('aria-description');
      window.removeEventListener('beforeunload', onBeforeUnload);
    }
  };
  const syncBasicDirty = () => {
    if (!saveBtn?.isConnected) return;
    const values = readBasicFields();
    for (const [key, value] of values) {
      if (value === savedFields.get(key)) values.delete(key);
    }
    if (values.size) offer?.remove();
    if (!offer?.isConnected || values.size) box.write(values.size ? {
      values: Object.fromEntries(values), base: Object.fromEntries([...values.keys()].map(k => [k, savedFields.get(k)])),
    } : null);
    setDirty(values.size > 0 || Boolean(hasPendingImages?.()));
  };
  const discardBasicDraft = () => {
    box.write(null);
    setDirty(false);
  };
  const promptHistoryDetails = root.querySelector('#ad-prompt-history');
  const promptHistoryList = promptHistoryDetails?.querySelector('.ad-prompt-history-list');
  let renderedPromptHistory = [];
  const renderPromptHistoryList = (history) => {
    if (!promptHistoryList || isNew) return;
    renderedPromptHistory = history ?? readPromptHistory(id);
    // 越新的越靠近底部按钮，点开即可就近选择
    promptHistoryList.innerHTML = renderedPromptHistory.map((item, index) => {
      const time = new Date(item.savedAt).toLocaleString('zh-CN', { hour12: false });
      const snippet = item.prompt.length > 72 ? `${item.prompt.slice(0, 72)}…` : item.prompt;
      const srcTag = item.source ? ` · ${item.source}` : '';
      return `<button type="button" class="ad-prompt-history-item" data-restore-history="${index}">
        <span class="t-dim t-meta">${escapeHtml(time)}${escapeHtml(srcTag)}${index === 0 ? ' · 最新' : ''}</span>
        <span>${escapeHtml(snippet || '（空提示词）')}</span>
      </button>`;
    }).reverse().join('');
  };
  promptHistoryList?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-restore-history]');
    if (!btn) return;
    const idx = Number(btn.dataset.restoreHistory);
    const item = renderedPromptHistory[idx];
    const promptEl = root.querySelector('#ad-prompt');
    if (!item || !promptEl) return;
    promptEl.value = item.prompt;
    if (item.attrs) fillAppearanceAttrs(item.attrs);
    const summaryEl = root.querySelector('#ad-summary');
    if (summaryEl && typeof item.summary === 'string') {
      summaryEl.value = item.summary;
    }
    onBasicFieldsChanged();
    if (promptHistoryDetails) promptHistoryDetails.open = false;
  });
  const closeHistoryOnOutside = (event) => {
    if (promptHistoryDetails.open && !promptHistoryDetails.contains(event.target)) {
      promptHistoryDetails.open = false;
    }
  };
  const closeHistoryOnEscape = (event) => {
    if (event.key === 'Escape' && promptHistoryDetails.open) promptHistoryDetails.open = false;
  };
  const unbindHistoryDismiss = () => {
    document.removeEventListener('pointerdown', closeHistoryOnOutside);
    document.removeEventListener('keydown', closeHistoryOnEscape);
  };
  const syncHistoryDismiss = () => {
    if (promptHistoryDetails.open) {
      document.addEventListener('pointerdown', closeHistoryOnOutside);
      document.addEventListener('keydown', closeHistoryOnEscape);
    } else {
      unbindHistoryDismiss();
    }
  };
  promptHistoryDetails?.addEventListener('toggle', syncHistoryDismiss);
  const recordFormSnapshot = (source = '', assetId = savedAssetId || id) => {
    if (!assetId || assetId === 'new') return;
    const promptVal = root.querySelector('#ad-prompt')?.value.trim() || '';
    const attrsVal = collectAppearanceAttrs();
    if (!promptVal && !Object.keys(attrsVal).length) return;
    const summaryVal = root.querySelector('#ad-summary')?.value.trim() || '';
    const history = savePromptSnapshot(assetId, promptVal, {
      attrs: attrsVal,
      summary: summaryVal,
      source,
    });
    renderPromptHistoryList(history);
  };
  renderPromptHistoryList();
  const finishAssetSave = (assetId, payload, submittedFields) => {
    savedAssetId = assetId;
    savedFields = submittedFields || readBasicFields();
    box.write(null);
    box = boxFor(assetId);
    syncBasicDirty();
    const history = savePromptSnapshot(assetId, payload?.consistency_prompt || '', {
      attrs: payload?.appearance_attrs || collectAppearanceAttrs(),
      summary: payload?.summary ?? (root.querySelector('#ad-summary')?.value.trim() || ''),
      source: '已保存',
    });
    renderPromptHistoryList(history);
  };
  if (saveBtn) {
    setEditSession({
      dirty: () => dirty || savingAsset,
      matches: (target) => target.project === projectId
        && (!target.view || (target.view === 'assets' && (target.asset === id || target.asset === savedAssetId))),
      confirmDiscard: () => savingAsset ? Promise.resolve(false) : confirmDanger({
        title: '基本信息尚未保存',
        body: '离开此页会丢失尚未保存的变更。',
        okText: '放弃变更并离开',
      }),
      discard: discardBasicDraft,
    });
    syncBasicDirty();
  }

  let savingAsset = false;
  const setSavingAsset = (busy) => {
    savingAsset = busy;
    for (const button of [saveBtn, saveTvBtn]) {
      if (button) button.disabled = busy || (button === saveTvBtn && !cache.imageOptions?.length);
    }
  };
  function syncTopSave() {
    if (isNew && saveBtn) {
      saveBtn.hidden = !dirty && activeTab() === 'basic' && imageCard?.hidden === false;
      if (!saveBtn.hasAttribute('aria-busy')) {
        saveBtn.textContent = imageCard ? '仅保存' : '保存并创建';
      }
    }
  }

  const collectAppearanceAttrs = () => {
    const out = {};
    root.querySelectorAll('[data-attr-key]').forEach((el) => {
      const val = el.value.trim();
      if (val) out[el.dataset.attrKey] = val;
    });
    return out;
  };
  const fillAppearanceAttrs = (attrs) => {
    const safe = attrs && typeof attrs === 'object' ? attrs : {};
    root.querySelectorAll('[data-attr-key]').forEach((el) => {
      el.value = safe[el.dataset.attrKey] || '';
    });
  };
  const composePromptFromAttrs = () => {
    const curKind = root.querySelector('#ad-kind')?.value || a.kind || 'character';
    const fields = ATTR_FIELDS_BY_KIND[curKind] || ATTR_FIELDS_BY_KIND.character;
    const suffix = CONSISTENCY_SUFFIX_BY_KIND[curKind] || CONSISTENCY_SUFFIX_BY_KIND.character;
    const attrs = collectAppearanceAttrs();
    const parts = fields.map(({ key }) => attrs[key]).filter(Boolean);
    if (!parts.length) return '';
    return `${parts.join('；')}；${suffix}`.slice(0, 1000);
  };

  const buildAssetPayload = ({ validate = true } = {}) => {
    const nameEl = root.querySelector('#ad-name');
    const name = nameEl.value.trim();
    if (!name && validate) { fieldError(nameEl, '请填写资产名称。'); return null; }
    const globalEl = root.querySelector('#ad-global');
    const kind = root.querySelector('#ad-kind').value;
    const readDim = (sel) => {
      const raw = root.querySelector(sel)?.value;
      if (raw === '' || raw == null) return undefined;
      const n = Number(raw);
      return Number.isFinite(n) && n > 0 ? n : undefined;
    };
    const propDimensions = kind === 'prop' ? {
      ...(readDim('#ad-prop-length') !== undefined ? { length_mm: readDim('#ad-prop-length') } : {}),
      ...(readDim('#ad-prop-width') !== undefined ? { width_mm: readDim('#ad-prop-width') } : {}),
      ...(readDim('#ad-prop-thickness') !== undefined ? { thickness_mm: readDim('#ad-prop-thickness') } : {}),
      is_estimated: Boolean(root.querySelector('#ad-prop-estimated')?.checked),
    } : undefined;
    return {
      kind,
      name,
      summary: root.querySelector('#ad-summary').value.trim(),
      consistency_prompt: root.querySelector('#ad-prompt').value.trim(),
      consistency_prompt_en: root.querySelector('#ad-prompt-en')?.value.trim() || '',
      consistency_prompt_en_source: JSON.parse(root.querySelector('#ad-prompt-en-source')?.value || 'null'),
      tags: split(root.querySelector('#ad-tags').value),
      aliases: split(root.querySelector('#ad-aliases').value),
      appearance_attrs: collectAppearanceAttrs(),
      ...(propDimensions !== undefined ? { prop_dimensions: propDimensions } : {}),
      scope: globalEl?.checked ? 'global' : 'project',
    };
  };

  const promptEnField = root.querySelector('#ad-prompt-en');
  const promptEnSource = root.querySelector('#ad-prompt-en-source');
  const promptEnStatus = root.querySelector('#ad-prompt-en-status');
  const keepPromptEn = root.querySelector('#ad-keep-prompt-en');
  const setPromptEn = (english, source) => {
    if (!promptEnField || !promptEnSource) return;
    promptEnField.value = english;
    promptEnSource.value = JSON.stringify(source);
  };
  const paintPromptEnStatus = () => {
    if (!promptEnStatus) return;
    const state = englishPromptState(buildAssetPayload({ validate: false }));
    promptEnStatus.textContent = {
      empty: '本地生图时可自动翻译当前中文。',
      manual: '当前英文稿由用户独立维护。',
      current: '当前英文稿与中文来源一致。',
      stale: '英文稿来源待核对。本地生图会使用当前中文或它的新译稿。',
    }[state];
    if (keepPromptEn) keepPromptEn.hidden = state !== 'stale';
  };
  promptEnField?.addEventListener('input', () => {
    if (promptEnSource) promptEnSource.value = JSON.stringify(promptEnField.value.trim() ? '' : null);
  });
  keepPromptEn?.addEventListener('click', () => {
    setPromptEn(promptEnField.value, '');
    onBasicFieldsChanged();
  });
  paintPromptEnStatus();

  function onBasicFieldsChanged() {
    syncBasicDirty();
    paintPromptEnStatus();
    renderTvPreview();
  }
  const onFieldEdit = (event) => {
    if (event.target.matches(BASIC_FIELDS)) onBasicFieldsChanged();
  };
  root.querySelector('[data-ad-panel="basic"]')?.addEventListener('input', onFieldEdit);
  root.querySelector('[data-ad-panel="basic"]')?.addEventListener('change', onFieldEdit);

  function dispose() {
    if (saveBtn) {
      if (promptHistoryDetails) {
        promptHistoryDetails.removeEventListener('toggle', syncHistoryDismiss);
        unbindHistoryDismiss();
      }
      window.removeEventListener('beforeunload', onBeforeUnload);
      setEditSession(null);
    }
  }

  return {
    get dirty() { return dirty; },
    get saving() { return savingAsset; },
    set saving(value) { savingAsset = value; },
    dispose, readBasicFields, discardBasicDraft, recordFormSnapshot, finishAssetSave,
    setSavingAsset, syncTopSave, collectAppearanceAttrs, fillAppearanceAttrs,
    composePromptFromAttrs, buildAssetPayload, promptEnField, promptEnSource,
    setPromptEn, onBasicFieldsChanged,
  };
}
