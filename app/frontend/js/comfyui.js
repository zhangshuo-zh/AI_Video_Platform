import { api } from './api.js';
import { escapeHtml } from './util.js';

const CKPT_STORAGE_KEY = 'avp.comfyui.checkpoint';
const LORA_STORAGE_KEY = 'avp.comfyui.lora';
const INST_STORAGE_KEY = 'avp.comfyui.instance_id';
const INST_CACHE_KEY = 'avp.comfyui.cache.instances';
const CKPT_CACHE_PREFIX = 'avp.comfyui.cache.ckpt.';
const CACHE_TTL_MS = 120_000;
const STALE_TTL_MS = 1_800_000;

const ckptCache = new Map();
const ckptInflight = new Map();
let instCache = null;
let instCachedAt = 0;
let instInflight = null;

function readJsonCache(key) {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || typeof parsed.at !== 'number') return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeJsonCache(key, data) {
  try {
    window.localStorage.setItem(key, JSON.stringify({ at: Date.now(), data }));
  } catch { /* ignore storage restrictions */ }
}

function readStorage(key) {
  try {
    return window.localStorage.getItem(key) || '';
  } catch {
    return '';
  }
}

function writeStorage(key, value) {
  try {
    const val = String(value || '').trim();
    if (val) window.localStorage.setItem(key, val);
    else window.localStorage.removeItem(key);
  } catch { /* ignore storage restrictions */ }
}

export function rememberedCheckpoint() {
  const val = readStorage(CKPT_STORAGE_KEY);
  if (val === 'comfyui' || val === '__unused__') {
    writeStorage(CKPT_STORAGE_KEY, '');
    return '';
  }
  return val;
}

export function rememberCheckpoint(name) {
  const val = String(name || '').trim();
  if (val === 'comfyui' || val === '__unused__') return;
  writeStorage(CKPT_STORAGE_KEY, val);
}

export function rememberedLora() {
  const val = readStorage(LORA_STORAGE_KEY);
  if (!val || val === '__unused__') return null;
  if (val === '__none__') return '';
  return val;
}

export function rememberLora(name) {
  const val = String(name ?? '').trim();
  if (val === '__unused__') return;
  writeStorage(LORA_STORAGE_KEY, val === '' ? '__none__' : val);
}

export function rememberedInstanceId() {
  return readStorage(INST_STORAGE_KEY);
}

export function rememberInstanceId(id) {
  writeStorage(INST_STORAGE_KEY, id);
}

export async function loadComfyInstances({ force = false } = {}) {
  const now = Date.now();
  if (!instCache) {
    const stored = readJsonCache(INST_CACHE_KEY);
    if (stored && Array.isArray(stored.data) && now - stored.at < STALE_TTL_MS) {
      instCache = stored.data;
      instCachedAt = stored.at;
    }
  }
  const fetchFresh = () => {
    if (instInflight) return instInflight;
    instInflight = api.comfyuiInstances()
      .then((rows) => {
        instCache = Array.isArray(rows) ? rows : [];
        instCachedAt = Date.now();
        writeJsonCache(INST_CACHE_KEY, instCache);
        return instCache;
      })
      .catch(() => instCache || [])
      .finally(() => {
        instInflight = null;
      });
    return instInflight;
  };
  if (!force && instCache) {
    if (now - instCachedAt < CACHE_TTL_MS) return instCache;
    if (now - instCachedAt < STALE_TTL_MS) {
      void fetchFresh();
      return instCache;
    }
  }
  return fetchFresh();
}

export async function loadComfyCheckpoints({ instanceId = null, force = false } = {}) {
  const key = instanceId ? String(instanceId) : '';
  const now = Date.now();
  let hit = ckptCache.get(key);
  if (!hit) {
    const stored = readJsonCache(`${CKPT_CACHE_PREFIX}${key || 'default'}`);
    if (stored && stored.data && stored.data.ok && now - stored.at < STALE_TTL_MS) {
      hit = { at: stored.at, data: stored.data };
      ckptCache.set(key, hit);
    }
  }
  const fetchFresh = () => {
    if (ckptInflight.has(key)) return ckptInflight.get(key);
    const req = api.comfyuiCheckpoints(instanceId || null)
      .then((res) => {
        const data = {
          ok: Boolean(res?.ok),
          endpoint: res?.endpoint || '',
          display_name: res?.display_name || '',
          checkpoints: Array.isArray(res?.checkpoints) ? res.checkpoints : [],
          unets: Array.isArray(res?.unets) ? res.unets : [],
          loras: Array.isArray(res?.loras) ? res.loras : [],
          loras_probed: Boolean(res?.loras_probed),
          recommended: res?.recommended || '',
          recommended_unet: res?.recommended_unet || '',
          error: res?.error || '',
        };
        ckptCache.set(key, { at: Date.now(), data });
        if (data.ok) writeJsonCache(`${CKPT_CACHE_PREFIX}${key || 'default'}`, data);
        return data;
      })
      .catch((err) => ({
        ok: false,
        endpoint: '',
        display_name: '',
        checkpoints: [],
        unets: [],
        loras: [],
        loras_probed: false,
        recommended: '',
        recommended_unet: '',
        error: err?.message || '查询 ComfyUI 模型列表失败',
      }))
      .finally(() => {
        ckptInflight.delete(key);
      });
    ckptInflight.set(key, req);
    return req;
  };
  if (!force && hit) {
    if (now - hit.at < CACHE_TTL_MS) return hit.data;
    if (hit.data?.ok && now - hit.at < STALE_TTL_MS) {
      void fetchFresh();
      return hit.data;
    }
  }
  return fetchFresh();
}

export function instanceOptionsMarkup(instances, selectedId = '') {
  const rows = Array.isArray(instances) ? instances : [];
  if (!rows.length) {
    return '<option value="">无启用中的 ComfyUI 实例</option>';
  }
  const picked = String(selectedId || '');
  const hasMatch = picked && rows.some((r) => String(r.id) === picked);
  return rows.map((r, idx) => {
    const isSel = hasMatch ? String(r.id) === picked : idx === 0;
    const label = r.display_name ? `${r.display_name} (${r.endpoint})` : r.endpoint;
    return `<option value="${escapeHtml(String(r.id))}"${isSel ? ' selected' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
}

const KONTEXT_MODEL = 'flux1-dev-kontext_fp8_scaled.safetensors';

export function allComfyModels(data) {
  const ckpts = Array.isArray(data?.checkpoints) ? data.checkpoints : [];
  const unets = Array.isArray(data?.unets) ? data.unets : [];
  return [...new Set([...ckpts, ...unets])];
}

export function pickRecommendedComfyCheckpoint(data, { artStyle = '2d', sourceCheckpoint = '' } = {}) {
  const list = allComfyModels(data);
  if (!list.length) return data?.recommended || data?.recommended_unet || '';
  const src = String(sourceCheckpoint || '').trim();
  if (src && list.includes(src)) return src;
  const style = String(artStyle || '2d').toLowerCase();
  const isAnime = /2d|anime|cel|comic|manga|ghibli|ink|guoman/.test(style);
  const prefs = isAnime
    ? [
      /flux[-_.]?3[-_.]?(?:image[-_.]?)?klein/i,
      /qwen[_-]?image[_-]?2\.1[_-]?turbo/i,
      /qwen[_-]?image[_-]?2\.1/i,
      /flux[-_.]?2[-_.]?klein[-_.]?4b/i,
      /flux[-_.]?2[-_.]?klein/i,
      /kontext/i,
      /animagine/i,
      /illustrious|noobai/i,
    ]
    : [
      /flux[-_.]?3[-_.]?(?:image[-_.]?)?klein/i,
      /qwen[_-]?image[_-]?2\.1[_-]?turbo/i,
      /qwen[_-]?image[_-]?2\.1/i,
      /flux[-_.]?2[-_.]?klein[-_.]?4b/i,
      /flux[-_.]?2[-_.]?klein/i,
      /kontext/i,
      /flux1[-_.]?dev/i,
    ];
  for (const re of prefs) {
    const hit = list.find((name) => re.test(name));
    if (hit) return hit;
  }
  return data?.recommended_unet || data?.recommended || list[0] || '';
}

export function checkpointOptionsMarkup(data, selected = '', context = {}) {
  const picked = (selected || '').trim();
  const list = allComfyModels(data);
  if (picked && !list.includes(picked)) {
    list.unshift(picked);
  }
  const smartRec = pickRecommendedComfyCheckpoint(data, context);
  const src = String(context?.sourceCheckpoint || '').trim();
  const matchedSource = Boolean(src && smartRec === src);
  const autoLabel = smartRec
    ? (matchedSource ? `自动匹配（沿用设定图：${smartRec}）` : `自动匹配（推荐：${smartRec}）`)
    : (data?.ok === false ? '自动匹配（节点离线，按默认）' : '自动匹配（按节点默认）');
  const head = `<option value=""${picked === '' ? ' selected' : ''}>${escapeHtml(autoLabel)}</option>`;
  const rows = list.map((name) => (
    `<option value="${escapeHtml(name)}"${name === picked ? ' selected' : ''}>${escapeHtml(name)}</option>`
  )).join('');
  const kontextOpt = !list.includes(KONTEXT_MODEL)
    ? `<option value="${KONTEXT_MODEL}"${picked === KONTEXT_MODEL ? ' selected' : ''}>${KONTEXT_MODEL}（L4 FLUX Kontext 一致性模式）</option>`
    : '';
  return head + rows + kontextOpt;
}

const KNOWN_LORA_LABELS = {
  'f2k_4B_consist_20260314.safetensors': 'Klein 4B 一致性编辑（f2k_4B_consist）',
  'FLUX-dev-lora-live_3D.safetensors': 'Live-3D 国漫精致 CG（仅 FLUX.1）',
  'Flux_1_Dev_LoRA_AestheticAnime.safetensors': 'AestheticAnime 精致立绘（仅 FLUX.1）',
};

export function allComfyLoras(data) {
  return Array.isArray(data?.loras) ? [...new Set(data.loras.filter(Boolean))] : [];
}

export function loraOptionsMarkup(data, selected = 'auto', { allowAuto = true } = {}) {
  const picked = String(selected ?? (allowAuto ? 'auto' : '')).trim();
  const list = allComfyLoras(data);
  const probed = Boolean(data?.ok && data?.loras_probed);
  const autoOpt = allowAuto
    ? `<option value="auto"${picked === 'auto' ? ' selected' : ''}>自动匹配（按底模智能适配）</option>`
    : '';
  const noneOpt = `<option value=""${picked === '' ? ' selected' : ''}>不使用 LoRA（裸底模）</option>`;
  const rows = list.map((name) => {
    const label = KNOWN_LORA_LABELS[name] || name;
    return `<option value="${escapeHtml(name)}"${name === picked ? ' selected' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
  const fallbackNames = probed ? [] : Object.keys(KNOWN_LORA_LABELS);
  const fallbackRows = fallbackNames.map((name) => {
    const label = `${KNOWN_LORA_LABELS[name]}（未核验）`;
    return `<option value="${escapeHtml(name)}"${name === picked ? ' selected' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
  const extra = picked && (picked !== 'auto' || !allowAuto) && !list.includes(picked) && !fallbackNames.includes(picked)
    ? `<option value="${escapeHtml(picked)}" selected>${escapeHtml(picked === 'auto' ? '自动匹配（旧配置）' : `${picked}（未核验）`)}</option>`
    : '';
  return allowAuto
    ? (autoOpt + rows + fallbackRows + extra + noneOpt)
    : (noneOpt + rows + fallbackRows + extra);
}

export function isLoraCompatibleWithCheckpoint(loraName, checkpoint) {
  const lora = String(loraName || '').trim();
  if (!lora || lora === 'auto' || lora === '__unused__') return true;
  const ckpt = String(checkpoint || '').trim();
  if (!ckpt) return true;
  if (/f2k[_-]?4b/i.test(lora)) {
    return /flux[-_.]?2[-_.]?klein/i.test(ckpt) && !/base/i.test(ckpt);
  }
  if (/flux[-_.]?1?[-_.]?dev[-_.]?lora|AestheticAnime/i.test(lora)) {
    return /flux/i.test(ckpt) && !/flux[-_.]?[23]|qwen|animagine|illustrious|noobai/i.test(ckpt);
  }
  return true;
}

export function resolveComfyAutoLora(rawLora, {
  kind = '',
  artStyle = '2d',
  checkpoint = '',
  installedLoras = null,
  lorasProbed = false,
} = {}) {
  if (!rawLora || rawLora === '__unused__') return '';
  const ckpt = String(checkpoint || '').trim();
  if (rawLora !== 'auto') {
    return isLoraCompatibleWithCheckpoint(rawLora, ckpt) ? rawLora : '';
  }
  if (/qwen[-_]?image|flux[-_.]?3/i.test(ckpt)) return '';
  let candidate = '';
  if (/flux[-_.]?2[-_.]?klein/i.test(ckpt)) {
    candidate = /base/i.test(ckpt) ? '' : 'f2k_4B_consist_20260314.safetensors';
  } else if (kind === 'character') {
    candidate = artStyle === '3d'
      ? 'FLUX-dev-lora-live_3D.safetensors'
      : 'Flux_1_Dev_LoRA_AestheticAnime.safetensors';
  }
  if (!candidate) return '';
  if (lorasProbed && Array.isArray(installedLoras) && !installedLoras.includes(candidate)) {
    return '';
  }
  return candidate;
}
