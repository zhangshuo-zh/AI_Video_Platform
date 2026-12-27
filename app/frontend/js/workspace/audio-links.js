/** 只记当前项目、当前集的一次往返，不把草稿、播放地址或权限写入 URL。 */
import { store } from '../store.js';
import { getParam, getSub } from '../navstate.js';
import { gotoEntry } from '../goto.js';
import { localPosition } from './preparation.js';

export function fromAudio(to, {tab, shot, clip}) {
  const pid = store.currentId, eid = store.currentEpisodeId;
  if (!pid || !eid || store.pendingEpisodeWrite) return;
  gotoEntry({project_id:pid, episode_id:eid, ...to, onEnter() {
    if (store.currentId !== pid || store.currentEpisodeId !== eid) return;
    localPosition('audio').back = {pid, eid, tab, shot, clip, module:to.module, job:to.job_id};
    if (to.module === 'writing') localPosition('editShots').workbenchReturn = shot;
  }});
}

export function mountAudioReturn(root, id, job) {
  const state = localPosition('audio');
  const ref = state.back;
  if (!ref) return;
  if (ref.module !== id || (id === 'shot' && getParam(id) !== ref.shot)
      || (id === 'writing' && getSub(id) !== 2) || (id === 'composition' && getSub(id))) {
    delete state.back;
    return;
  }
  if (!store.can('audio:read') || (id === 'generate' && (!job || job !== ref.job))) return;
  const head = id === 'generate' ? root.querySelector('#gen-drawer-title')?.parentElement
    : root.querySelector('.page-head .right') || root.querySelector('.page-head');
  if (!head || head.querySelector('[data-return-audio]')) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn sm';
  button.dataset.returnAudio = '';
  button.textContent = ref.clip ? '返回音频 #'+ref.clip : '返回音频中心';
  button.onclick = () => {
    if (!button.isConnected || localPosition('audio').back !== ref || store.pendingEpisodeWrite) return;
    gotoEntry({ module:'audio', sub:ref.tab, shot_id:ref.shot, project_id:ref.pid,
      episode_id:ref.eid, onEnter:()=>{state.reveal=ref.clip;} });
  };
  head.append(button);
}
