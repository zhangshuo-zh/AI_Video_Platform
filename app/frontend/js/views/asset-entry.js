/** 入口只交接一次定位信息，资产列表和分集准备无需先下载详情编辑器。 */
let newKind = 'character';
let section = null;
let gap = null;
let form = null;
let plan = null;

export function setNewAssetKind(kind) {
  newKind = ['character', 'scene', 'prop'].includes(kind) ? kind : 'character';
}

export function setAssetDetailSection(value) {
  plan = null;
  section = value;
  form = null;
  gap = null;
}

export function setAssetGapTarget(assetId, purpose, variantId) {
  setAssetDetailSection(variantId ? 'profile' : 'refs');
  gap = { assetId, purpose, variantId };
}

export function setAssetFormTarget(assetId, formId) {
  setAssetDetailSection('profile');
  form = { assetId, formId };
}

// 详情会重新取数。按用途挑选和按首图回退都依赖图片顺序，不能只比对图数。
export function viewPlanSource(asset, variant) {
  const owner = variant?.ref_images.length ? variant : asset;
  return JSON.stringify([
    asset.project_id, asset.kind, asset.name, variant?.id, variant?.name, variant?.prompt,
    owner === asset ? asset.cover_path || asset.ref_images[0] : null,
    owner.ref_images.map(path => [path, owner.image_purposes?.[path] || '']),
  ]);
}

// 只允许打开核对配置的弹窗，不能直接进入提交路径。
export function setAssetViewPlan(asset, variant, projectId) {
  if (variant) setAssetFormTarget(asset.id, variant.id);
  else setAssetDetailSection('refs');
  plan = {
    assetId: asset.id, formId: variant?.id, hasImages: Boolean(variant?.ref_images.length),
    projectId, source: viewPlanSource(asset, variant),
  };
}

// 配置弹窗只属于这次跳转。读取失败或中途离开后，重试仍可定位原分区，但不再自动弹出。
export function takeAssetViewPlan(id) {
  const pending = plan;
  plan = null;
  if (pending && pending.assetId !== id) setAssetDetailSection(null);
  return pending?.assetId === id ? pending : null;
}

export function takeAssetEntry(id) {
  const matches = (!gap || gap.assetId === id) && (!form || form.assetId === id);
  const entry = { kind: newKind, section: matches ? section : null, gap: matches ? gap : null,
    formId: matches ? form?.formId : null };
  setAssetDetailSection(null);
  return entry;
}
