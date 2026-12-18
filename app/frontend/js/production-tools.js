import { lazyModule } from './lazy-module.js';
import { store } from './store.js';
import { run } from './util.js';

const costs = lazyModule(new URL('./production-cost.js', import.meta.url));
const board = lazyModule(new URL('./keyframe-board.js', import.meta.url));

export function productionTools(episodeId, prefix, compositionId) {
  if (!episodeId) return '';
  const button = (tool, label) => `<button type="button" class="btn sm" aria-haspopup="dialog"
    data-production-tool="${tool}" data-episode="${episodeId}" data-version="${compositionId || ''}"
    id="${prefix}-${tool}">${label}</button>`;
  return (prefix === 'pb' && store.can('doc:read') && store.can('doc:write')
    ? button('keyframe-board', '统一关键帧') : '') +
    (store.can('job:read') ? button('production-cost', '制作成本') : '');
}

export function bindProductionTools(root, signal) {
  const project = store.currentId;
  root.querySelectorAll('[data-production-tool]').forEach(btn => {
    btn.addEventListener('click', () => run('打开制作工具', async () => {
      const isBoard = btn.dataset.productionTool === 'keyframe-board';
      const mod = await (isBoard ? board : costs).load();
      if (!btn.isConnected || signal.aborted || store.currentId !== project) return;
      const options = { episodeId: Number(btn.dataset.episode), signal };
      if (isBoard) mod.openKeyframeBoard(root, options);
      else mod.openProductionCost(root, { ...options, compositionId: Number(btn.dataset.version) || null });
    }), { signal });
  });
}
