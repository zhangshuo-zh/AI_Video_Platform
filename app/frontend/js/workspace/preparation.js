/** 桌面准备与生成模块共用试点开关。范围变化时回收来源状态，不存正文或 DOM。 */
import { store } from '../store.js';
import { getParam, getSub } from '../navstate.js';

const pages = new Set(['overview', 'projects', 'production', 'assets', 'writing', 'knowledge', 'shot', 'generate', 'pipeline', 'audio', 'review', 'composition', 'delivery', 'models']);
let paused = false;
let scope;
const positions = new Map();

export const preparation = () => store.pilotEnabled('desktop_preparation') && !!store.user?.id && !paused;
export const preparationScope = () => [store.user?.id, store.currentId, store.currentEpisodeId, store.contextGeneration].join('/');

export function resetPreparation() {
  paused = false;
  positions.clear();
  scope = null;
}

export function localPosition(name) {
  const key = preparationScope();
  if (scope !== key) {
    positions.clear();
    scope = key;
  }
  if (!positions.has(name)) positions.set(name, {});
  return positions.get(name);
}

export function mountPreparation(root, id, options, refresh) {
  const page = root.querySelector('.view:not(.ws)');
  // 只记录已经到达的制作模块，不保存草稿、对象或作业参数。切换账号、项目或集会丢弃。
  if (preparation() && store.currentId && store.currentEpisodeId && pages.has(id) && !['overview', 'projects', 'models', 'shot'].includes(id)) {
    localPosition('home-resume').last = { id, sub: getSub(id) };
  }
  const origin = options.evidenceOrigin;
  const source = localPosition('origin');
  if (options.backToEvidence || origin || id !== source.value?.destination || !page) source.value = null;
  if (!page || !pages.has(id)) return;
  if (id === 'overview' && store.pilotEnabled('desktop_preparation')) {
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'btn sm';
    toggle.dataset.prepToggle = '';
    toggle.textContent = paused ? '试用创作准备' : '切回原版布局';
    toggle.addEventListener('click', () => {
      paused = !paused;
      positions.clear();
      store.contextGeneration++;
      refresh();
    });
    page.querySelector('.page-head .right')?.append(toggle);
  }
  if (preparation()) {
    if (id !== 'shot') page.classList.add('prep-page');
    page.dataset.prep = id;
  } else {
    // 经典布局仅开放从文本提取到原文的往返，不开启试点工具或切换布局。
    const ref = origin || source.value;
    if (ref?.id !== 'assets' || ref.sub !== 2 || ref.destination !== 'writing') return;
  }
  // 明确前往另一集的文稿或镜头时，只在目标集、账号和项目都对上后恢复来源。
  if (origin && (origin.scope === preparationScope() ||
      (origin.episode != null && origin.episode === store.currentEpisodeId &&
       origin.project === store.currentId && origin.user === store.user?.id))) {
    source.value = { ...origin, scope: preparationScope() };
  }
  const from = source.value;
  if (!from) return;
  if (id === from.destination && getParam(id) === from.object && (from.tab === undefined || getSub(id) === from.tab)) {
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'btn sm prep-back';
    back.textContent = '← 返回' + from.title;
    back.onclick = () => {
      if (from.scope === preparationScope()) refresh(from);
    };
    (page.querySelector('.page-head') || page).prepend(back);
  } else source.value = null;
}
