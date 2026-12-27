/** 放映室的工作区导航。模块权限、二级入口与离页守卫均沿用正式路由。 */
import { api } from './api.js';
import { store } from './store.js';
import { MODULES } from './modules.js';
import { getSub } from './navstate.js';
import { frameUrl } from './ui/media-url.js';

const compact = new Set(['monitor', 'models', 'system-config', 'projects', 'knowledge', 'pipeline', 'delivery']);

function studioDensity(id, sub) {
  return compact.has(id) || (id === 'agents' && sub === 1) ||
    (id === 'review' && sub !== 1) || (id === 'audio' && sub !== 2) ? 'compact' : 'creative';
}

export function takeNav(root, signal, current) {
  const page = root.querySelector('.view.on');
  if (!page) return;
  const subpage = getSub(current) ?? 0;
  page.dataset.studioDensity = studioDensity(current, subpage);
  // 两套可选桌面工作区已有各自工具栏与媒体布局，只共享色板，避免再占一列。
  if (page.matches('.ws,[data-prep]')) return;
  page.classList.add('take');
  const title = page.querySelector(':scope > .page-head h1');
  const icon = MODULES.find(item => item.id === current)?.icon;
  if (title && icon && !title.querySelector('svg')) {
    title.insertAdjacentHTML('afterbegin', `<svg class="cut-icon" aria-hidden="true" width="24" height="24"><use href="#${icon}"/></svg>`);
  }
  const palette = document.getElementById('ws-palette');
  if (palette?.hidden) {
    palette.hidden = false;
    signal.addEventListener('abort', () => { palette.hidden = true; }, { once: true });
  }
}

// 使用现有分镜读取权限。长集不为导航取整集，参考图不能代替作业产物。
// 请求与页面共用 signal，返回时核对用户、项目、集与具体镜头，不跨页面缓存。
export async function references(host, signal, episode, count, apply) {
  const user=store.user, project=store.currentId, generation=store.contextGeneration;
  if (!episode || !count || count>96 || episode!==store.currentEpisodeId || !store.can('doc:read')) return;
  host.dataset.framesPending='';
  try {
    const list=await api.shots(episode,{signal});
    if (signal.aborted || !host.isConnected || store.user!==user || store.currentId!==project ||
        generation!==store.contextGeneration || store.currentEpisodeId!==episode || !store.can('doc:read')) return;
    const map=new Map();
    for (const s of list) {
      const url=frameUrl(s.first_frame_image,true);
      if (url) map.set(s.id,{url, summary:s.summary, seq:s.seq});
    }
    apply(map);
  } catch (err) {
    if (!signal.aborted) console.warn('本集参考帧暂不可用，保留文字导航。');
  } finally { delete host.dataset.framesPending; }
}

export function takeFrame(parent, ref, label) {
  const img = document.createElement('img');
  img.alt=label;
  img.decoding='async';
  img.loading='lazy';
  img.addEventListener('error',()=>img.remove(),{once:true});
  img.src=ref.url;
  parent.prepend(img);
}
