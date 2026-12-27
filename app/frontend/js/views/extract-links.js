import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { localPosition } from '../workspace/preparation.js';
import { canChangeAsset } from './asset-readiness.js';

const position = () => localPosition('extraction-links');
const valid = id => Number.isSafeInteger(id) && id > 0;
const canRead = () => !!store.user?.id && !store.switchingProject && store.can('asset:read') && store.can('doc:read');

// 不按名字猜来源。一次形态回执可以携带精确 ID，历史记录仅指向已保存的资产。
export function openExtracted({ row, run, asset, variantId, studio = false, onReturn }) {
  if (!canRead() || !valid(row?.id) || !valid(run?.id) || !valid(asset?.id)
      || !valid(run.project_id) || run.project_id !== store.currentId || row.run_id !== run.id || row.asset_id !== asset.id
      || !['character', 'scene', 'prop'].includes(row.kind)
      || !['accepted', 'merged'].includes(row.status) || asset.kind !== row.kind
      || (asset.project_id !== null && asset.project_id !== store.currentId)
      || (studio && !canChangeAsset(asset)) || (variantId != null && !valid(variantId))) return false;
  const seat = position();
  const target = studio ? { studioTarget:{assetId:asset.id, tab:'looks', lookForm:variantId || 0} }
    : { sub:0, asset_id:asset.id };
  return gotoEntry({ module:'assets', ...target, onEnter:() => {
    if (position() === seat && canRead()) {
      seat.next = { runId:run.id, itemId:row.id, assetId:asset.id, variantId, studio, onReturn };
    }
  }});
}

// 进场即取走一次性交接。仅当前目标在原地刷新时继承已挂载的返回入口。
export function extractVisit(signal) {
  const seat = position();
  const link = seat.next || seat.active?.link;
  const fresh = !!seat.next || !!seat.active?.retry;
  delete seat.next;
  if (!link || !canRead()) return null;
  const visit = { link, fresh };
  seat.rendering = visit;
  signal?.addEventListener('abort', () => {
    if (seat.rendering === visit) delete seat.rendering;
  }, {once:true});
  return fresh ? link : null;
}

export function mountExtractReturn(root, signal, detailId) {
  const seat = position();
  const visit = seat.rendering;
  delete seat.rendering;
  if (!visit || !canRead()) return;
  const { link, fresh } = visit;
  const target = root.querySelector('#as-target');
  const failedTarget = root.querySelector('[data-studio-requested]')?.dataset.studioRequested;
  const heading = root.querySelector('.page-head');
  const matches = () => link.studio ? !detailId && Number(target?.value ?? failedTarget) === link.assetId : detailId === link.assetId;
  if (!heading || !matches()) return;
  // 第一次读取失败并没有完成定位。仅在目标详情尚未显示时，重试继续定位原形态。
  visit.retry = fresh && !link.studio && !root.querySelector('[data-ad-panel]');
  seat.active = visit;
  signal.addEventListener('abort', () => {
    if (seat.active === visit) delete seat.active;
  }, {once:true});
  const bar = document.createElement('div');
  bar.className = 'extract-return';
  bar.innerHTML = '<button type="button" class="btn sm" data-return-extract>← 返回提取校对</button><span></span>';
  const back = bar.querySelector('button');
  bar.querySelector('span').textContent = `提取批次 #${link.runId} · 候选 #${link.itemId}`;
  back.onclick = () => {
    if (!signal.aborted && canRead() && matches() && seat === position()) {
      gotoEntry({ module:'assets', sub:2, onEnter:() => {
        if (seat === position() && canRead()) link.onReturn?.();
      }});
    }
  };
  heading.after(bar);
  // 同属资产模块，路由会尝试还原旧列表滚动位置。初次打开时显示目标页头。
  if (fresh && (link.studio || !link.variantId || visit.retry)) requestAnimationFrame(() => {
    if (!signal.aborted && bar.isConnected) {
      window.scrollTo({top:0,behavior:'instant'});
      back.focus({preventScroll:true});
    }
  });
}
