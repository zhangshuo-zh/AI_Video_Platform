/** 入口只交接一次定位信息，资产列表和分集准备无需先下载详情编辑器。 */
let newKind = 'character';
let section = null;
let gap = null;

export function setNewAssetKind(kind) {
  newKind = ['character', 'scene', 'prop'].includes(kind) ? kind : 'character';
}

export function setAssetDetailSection(value) {
  section = value;
  gap = null;
}

export function setAssetGapTarget(assetId, purpose, variantId) {
  setAssetDetailSection(variantId ? 'profile' : 'refs');
  gap = { assetId, purpose, variantId };
}

export function takeAssetEntry(id) {
  const matches = !gap || gap.assetId === id;
  const entry = { kind: newKind, section: matches ? section : null, gap: matches ? gap : null };
  section = null;
  gap = null;
  return entry;
}
