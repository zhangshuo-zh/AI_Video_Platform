import { modelSpec } from './model-submission.js';
import { escapeHtml } from './util.js';

const STORAGE_PREFIX = 'anim_model_choice_';
const BAD_HEALTH = new Set(['missing', 'unconfigured', 'unregistered']);

export function readRememberedModel(key) {
  if (!key) return '';
  try {
    return window.localStorage.getItem(`${STORAGE_PREFIX}${key}`) || '';
  } catch {
    return '';
  }
}

export function saveRememberedModel(key, val) {
  if (!key || !val) return;
  try {
    window.localStorage.setItem(`${STORAGE_PREFIX}${key}`, val);
  } catch { /* ignore storage restrictions */ }
}

/**
 * 从可用槽位清单里按「引擎 (backend|provider)」去重聚合，方便两级联动控件复用。
 */
export function supportsRefImage(opt) {
  if (opt?.provider === 'mock') return true; // 内置测试假适配器兼作图生图流程验收
  const models = Array.isArray(opt?.models) ? opt.models : [];
  if (!models.length) return true;
  const matched = modelSpec(opt);
  if (!matched) return false;
  const params = Array.isArray(matched.params) ? matched.params : [];
  if (!params.length) return true;
  return params.some((p) => p?.name === 'image');
}

export function uniqueEnginesFromOptions(options = []) {
  const map = new Map();
  for (const o of options) {
    const backend = o.backend || 'local';
    const provider = o.provider || '';
    const key = `${backend}|${provider}`;
    const existing = map.get(key);
    const healthy = !BAD_HEALTH.has(o.health_state);
    const hasRef = supportsRefImage(o);
    if (!existing) {
      map.set(key, {
        key,
        backend,
        provider,
        label: o.adapter_label || provider,
        count: 1,
        hasHealthy: healthy,
        hasRefImage: hasRef,
      });
    } else {
      existing.count += 1;
      if (healthy) existing.hasHealthy = true;
      if (hasRef) existing.hasRefImage = true;
    }
  }
  return [...map.values()];
}

function pickPreferredOption(list, preferredValue = '', requireRefImage = false) {
  if (!list.length) return null;
  const pool = requireRefImage ? list.filter(supportsRefImage) : list;
  if (!pool.length) return null;
  if (preferredValue) {
    const exact = pool.find((o) => `${o.backend}|${o.provider}|${o.model}` === preferredValue);
    if (exact) return exact;
  }
  return pool.find((o) => o.backend === 'local' && !BAD_HEALTH.has(o.health_state)
      && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || pool.find((o) => !BAD_HEALTH.has(o.health_state)
      && (o.health_state === 'ok' || o.validation_state === 'ok'))
    || pool.find((o) => !BAD_HEALTH.has(o.health_state))
    || pool[0];
}

/**
 * 把单个 `backend|provider|model` <select> 升级成「选引擎 -> 选模型」两级联动控件。
 * 原 <select> 的 value、change 事件与表单读取逻辑保持不变，业务代码零改动。
 */
export function attachEngineFilter(modelSel, options = [], cfg = {}) {
  if (!modelSel || !Array.isArray(options) || !options.length) return null;
  if (modelSel.dataset.empAttached === '1') return null;
  modelSel.dataset.empAttached = '1';

  const {
    storageKey = '',
    healthLabel = {},
    engineAriaLabel = '选择引擎',
    wrapClass = '',
    requireRefImage = false,
    emptyOptionLabel = '',
    emptyModelLabel = '同主引擎',
  } = cfg;

  const remembered = emptyOptionLabel ? '' : readRememberedModel(storageKey);
  const initialOption = emptyOptionLabel && !modelSel.value
    ? null
    : (pickPreferredOption(options, remembered, requireRefImage)
      || pickPreferredOption(options, modelSel.value, requireRefImage));
  const initialVal = initialOption
    ? `${initialOption.backend}|${initialOption.provider}|${initialOption.model}`
    : modelSel.value;

  const engines = uniqueEnginesFromOptions(options);
  const localEngines = engines.filter((e) => e.backend === 'local');
  const cloudEngines = engines.filter((e) => e.backend === 'cloud');

  const shortEngineLabel = (raw) => String(raw || '')
    .replace(/（[^）]*）/g, '')
    .replace(/\([^)]*\)/g, '')
    .trim();

  const engineOptMarkup = (e) => {
    const tag = e.backend === 'cloud' ? '云端' : '本地';
    const name = shortEngineLabel(e.label) || e.provider;
    if (requireRefImage && !e.hasRefImage) {
      return `<option value="${escapeHtml(e.key)}" disabled>${tag} · ${escapeHtml(name)}（不支持参考图）</option>`;
    }
    const suffix = e.hasHealthy ? ` (${e.count})` : ` (${e.count}·不可用)`;
    return `<option value="${escapeHtml(e.key)}">${tag} · ${escapeHtml(name)}${escapeHtml(suffix)}</option>`;
  };

  const engineSel = document.createElement('select');
  const baseCls = modelSel.classList.contains('sm') ? 'ctl sm' : 'ctl';
  engineSel.className = `${baseCls} emp-engine`;
  engineSel.setAttribute('aria-label', engineAriaLabel);
  engineSel.innerHTML = [
    emptyOptionLabel ? `<option value="">${escapeHtml(emptyOptionLabel)}</option>` : '',
    localEngines.length ? `<optgroup label="本地引擎">${localEngines.map(engineOptMarkup).join('')}</optgroup>` : '',
    cloudEngines.length ? `<optgroup label="云端引擎">${cloudEngines.map(engineOptMarkup).join('')}</optgroup>` : '',
  ].join('');

  const initialEngineKey = initialOption
    ? `${initialOption.backend}|${initialOption.provider}`
    : (emptyOptionLabel ? '' : (engines[0]?.key || ''));
  engineSel.value = initialEngineKey;

  const wrap = document.createElement('span');
  wrap.className = `emp-pair${wrapClass ? ` ${wrapClass}` : ''}`;
  const parent = modelSel.parentNode;
  if (!parent) return null;
  parent.insertBefore(wrap, modelSel);
  wrap.appendChild(engineSel);
  wrap.appendChild(modelSel);

  const syncModels = (targetVal = '', dispatchChange = false) => {
    const engineKey = engineSel.value;
    if (emptyOptionLabel && !engineKey) {
      modelSel.innerHTML = `<option value="">${escapeHtml(emptyModelLabel)}</option>`;
      modelSel.value = '';
      modelSel.disabled = true;
      if (dispatchChange) {
        modelSel.dispatchEvent(new Event('change', { bubbles: true }));
      }
      return;
    }
    modelSel.disabled = false;
    const filtered = options.filter((o) => `${o.backend}|${o.provider}` === engineKey);
    const chosen = pickPreferredOption(filtered, targetVal || readRememberedModel(storageKey), requireRefImage);
    const chosenVal = chosen ? `${chosen.backend}|${chosen.provider}|${chosen.model}` : '';
    modelSel.innerHTML = filtered.map((o) => {
      const val = `${o.backend}|${o.provider}|${o.model}`;
      const noRef = requireRefImage && !supportsRefImage(o);
      const isBad = BAD_HEALTH.has(o.health_state);
      const warn = isBad
        ? (o.backend === 'local' && o.provider === 'ollama'
          ? '（本机管理员可尝试自动启动）'
          : `（${healthLabel[o.health_state] || '不可用'}）`)
        : (o.validation_state === 'ok' ? '（已验证）' : '');
      const refSuffix = noRef ? '（不支持参考图）' : '';
      return `<option value="${escapeHtml(val)}"${val === chosenVal ? ' selected' : ''}${noRef ? ' disabled' : ''}>${escapeHtml(o.model)}${escapeHtml(warn)}${refSuffix}</option>`;
    }).join('');
    if (chosenVal) modelSel.value = chosenVal;
    else if (requireRefImage) modelSel.value = '';
    if (dispatchChange) {
      modelSel.dispatchEvent(new Event('change', { bubbles: true }));
    }
  };

  syncModels(initialVal, false);

  engineSel.addEventListener('change', () => {
    syncModels('', true);
  });

  modelSel.addEventListener('change', () => {
    if (storageKey && modelSel.value) saveRememberedModel(storageKey, modelSel.value);
  });

  return { engineSel, modelSel, wrap };
}
