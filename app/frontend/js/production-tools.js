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

// 等导演台和产线返回入口挂载后再收纳。只搬当前页面获准的按钮，切换宽度不重绘待办。
function bindMobileTools(root, signal) {
  const head = root.querySelector('.studio-production .episode-head .right');
  if (!head) return;
  const buttons = [...head.querySelectorAll(':scope > button')];
  const actions = buttons.filter(btn => btn.matches(
    '#pb-refine, #pb-pipeline:not([data-return-pipeline]), #pb-agent-audit, [data-director]'
  ));
  const tools = root.querySelector('.pt-queue .card-head .row');
  tools.id = 'pb-tools';
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'btn sm';
  toggle.id = 'pb-tools-toggle';
  toggle.textContent = '制作工具';
  toggle.setAttribute('aria-controls', tools.id);
  toggle.hidden = true;
  tools.before(toggle);

  function expand(open) {
    tools.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
  }
  const phone = matchMedia('(max-width:600px), (max-width:960px) and (max-height:480px)');
  function layout() {
    const active = document.activeElement;
    const focused = actions.includes(active) || tools.contains(active);
    toggle.hidden = !phone.matches;
    if (phone.matches) tools.prepend(...actions);
    else head.append(...buttons);
    // 对话框关闭后要把焦点交还原按钮，不能在旋转屏幕时藏起它。
    const dialog = root.querySelector('.pcost-dialog, .kb-dialog, .iw-dialog, .r4-board');
    expand(!phone.matches || focused || !!dialog);
    if (focused || buttons.includes(active)) active.focus({ preventScroll: true });
    else if (active === toggle && toggle.hidden) actions[0].focus();
  }
  if (phone.matches) layout();
  phone.addEventListener('change', layout, { signal });
  toggle.addEventListener('click', () => expand(tools.hidden));
  tools.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || toggle.hidden) return;
    expand(false);
    toggle.focus();
  });
}

export function bindProductionTools(root, signal) {
  bindMobileTools(root, signal);
  const project = store.currentId, selected = store.currentEpisodeId;
  const pick = root.querySelector('#pb-episode');
  root.querySelectorAll('[data-production-tool]').forEach(btn => {
    const episodeId = Number(btn.dataset.episode);
    // 项目工作台的旧集在写回期间仍可见。成片中心则按所选版本取集。
    const inQueue = btn.closest('.pt-queue');
    const active = () => btn.isConnected && !signal.aborted && store.currentId === project &&
      (!inQueue || (store.currentEpisodeId === selected && (selected == null || selected === episodeId) &&
        (!pick || Number(pick.value) === episodeId) && !store.pendingEpisodeWrite && !store.switchingProject));
    btn.addEventListener('click', () => run('打开制作工具', async () => {
      if (!active()) return;
      const isBoard = btn.dataset.productionTool === 'keyframe-board';
      const mod = await (isBoard ? board : costs).load();
      if (!active()) return;
      const options = { episodeId, signal };
      if (isBoard) mod.openKeyframeBoard(root, options);
      else mod.openProductionCost(root, { ...options, compositionId: Number(btn.dataset.version) || null });
    }), { signal });
  });
}
