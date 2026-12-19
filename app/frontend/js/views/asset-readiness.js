/** 图册、检查面板和批量清单都以形态为边界。用途是否被分镜要求由后端判定。 */
import { store } from '../store.js';
import { assignReferenceSlots } from './asset-reference-spec.js';

export function groupRequirements(needs) {
  const names = new Map((needs?.variants || []).map(v => [v.id, v.name]));
  const byAsset = new Map();
  for (const row of needs?.missing_purposes || []) {
    if (!byAsset.has(row.asset_id)) byAsset.set(row.asset_id, new Map());
    const items = byAsset.get(row.asset_id);
    const key = (row.variant_id || 0) + '/' + row.purpose_key;
    if (!items.has(key)) items.set(key, {
      ...row, variant_name: row.variant_id ? names.get(row.variant_id) || '#' + row.variant_id : '',
      seqs: [],
    });
    const group = items.get(key);
    if (!group.seqs.includes(row.seq)) group.seqs.push(row.seq);
  }
  return byAsset;
}

export function referenceSet(asset, variant = null) {
  const owner = variant || asset;
  const name = variant?.name || '基础设定';
  const id = variant?.id || 0;
  const { slots, extra } = assignReferenceSlots(asset.kind, owner.ref_images, owner.image_purposes);
  const extras = extra.map((path, index) => ({
    key: owner.image_purposes?.[path] || '', path,
    label: owner.image_purposes?.[path] || '补充图 ' + (index + 1),
  }));
  const images = [...slots.filter(s => s.path), ...extras].map(s => ({
    path: s.path, label: s.label, key: s.key, name, id,
  }));
  return { id, name, slots, extras, images };
}

export function assetReadiness(asset) {
  const base = referenceSet(asset);
  const forms = (asset.library_forms || []).map(v => referenceSet(asset, v));
  const core = base.slots.filter(s => !s.optional);
  const missing = core.filter(s => !s.path);
  const requested = asset.missingPurposes || [];
  // 一张图可同时解决基础缺口和多镜要求，保留所有镜号，不重复列任务。
  const tasks = requested.map(row => ({
    form: row.variant_id || 0, name: row.variant_name || base.name, purpose: row.purpose,
    label: '分镜缺' + (row.variant_name ? row.variant_name + ' · ' : '') + row.purpose,
    seqs: row.seqs,
  }));
  for (const slot of missing) {
    if (!requested.some(r => !r.variant_id && r.purpose_key === slot.key.normalize('NFKC').toLowerCase())) {
      tasks.push({ form: 0, name: base.name, purpose: slot.key, label: '缺' + slot.label });
    }
  }
  const emptyForms = forms.filter(v => !v.images.length);
  for (const form of emptyForms) {
    if (!requested.some(r => r.variant_id === form.id)) {
      tasks.push({ form: form.id, name: form.name, label: form.name + ' · 未配图' });
    }
  }
  const images = [...base.images, ...forms.flatMap(f => f.images)];
  const noPrompt = !asset.consistency_prompt?.trim();
  return {
    base, forms, images, missing, requested, tasks, emptyForms, noPrompt,
    filled: core.length - missing.length, total: core.length,
    useState: base.slots.find(slot => slot.optional)?.path,
    noImg: tasks.length > 0, incomplete: !!tasks.length || noPrompt,
  };
}

export function shotLabel(task) {
  return task.seqs?.length ? '第 ' + task.seqs.join('、') + ' 镜' : '';
}

export function canChangeAsset(asset) {
  return store.can('asset:write') && ((!asset?.is_global && asset?.project_id !== null) || store.isManager);
}

export function removableAssets(items) {
  return items.filter(a => !a.ref_shot_count && canChangeAsset(a));
}
