/** 仅在已落地的同一集导航链保留来源。返回时重读工作台，不保存队列快照或表单。 */
import { store } from './store.js';

let trail;
const destinations = new Set(['writing', 'assets', 'shot', 'generate', 'audio', 'review', 'composition', 'delivery']);

export function mountTaskTrail(root, id, options, back) {
  const episode = store.currentEpisode;
  const scope = `${store.user?.id}:${store.currentId}:${episode?.id}`;
  if (!episode || !destinations.has(id) || options.fromHash || scope !== trail?.scope) trail = null;
  if (episode && options.taskOrigin && options.project === store.currentId && options.episode === episode.id) {
    trail = { scope, title: options.taskOrigin, tab: options.productionTab };
  }
  const page = root.querySelector('.view');
  if (!trail || !page || page.querySelector('#sw-next-task')) return;
  const nav = document.createElement('nav');
  nav.className = 'pt-trail';
  nav.setAttribute('aria-label', '制作待办来源');
  const button = document.createElement('button');
  button.className = 'btn sm';
  button.type = 'button';
  button.textContent = trail.tab && trail.tab !== 'tasks' ? '‹ 返回项目工作台' : '‹ 返回制作待办';
  button.onclick = () => {
    if (nav.isConnected && scope === trail?.scope && episode.id === store.currentEpisodeId
        && episode.project_id === store.currentId) back(episode.project_id, episode.id, trail.tab);
  };
  nav.append(button, `第 ${episode.seq} 集 · 来自${trail.title}`);
  page.prepend(nav);
}
