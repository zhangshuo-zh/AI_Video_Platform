/** 审核页按需打开同镜候选。切换版本始终携带原清单件号和版本。 */
import { api } from './api.js';
import { gotoEntry } from './goto.js';
import { navigationCheckpoint } from './router.js';
import { store } from './store.js';
import { candidates, openWall } from './studio/wall.js';

const permitted = () => store.can('project:read') && store.can('review:read') && store.can('job:read');
export function reviewWallButton(target) {
  if (!target?.reviewable || target.capability !== 'video' || !target.shot_id || !target.episode_id || !permitted()) return '';
  return `<span class="review-wall-entry">
    <button type="button" class="btn sm" data-review-wall aria-haspopup="dialog">
      <svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-film"/></svg>同镜选片墙</button>
    <span data-wall-status role="status"></span></span>`;
}

export function bindReviewWall(detail, target, {signal, current, busy}) {
  const button = detail.querySelector('[data-review-wall]');
  if (!button) return;
  const status = detail.querySelector('[data-wall-status]');
  const valid = () => !signal.aborted && button.isConnected && current() && permitted()
    && !store.pendingEpisodeWrite && store.currentId === target.project_id;
  function blocked() {
    if (!busy()) return false;
    status.textContent = '请先完成当前批注或等待保存。';
    return true;
  }
  button.addEventListener('click', async () => {
    if (button.disabled || !valid() || blocked()) return;
    const generation = store.contextGeneration;
    const sameView = navigationCheckpoint();
    const active = () => valid() && generation === store.contextGeneration && sameView();
    button.disabled = true;
    button.setAttribute('aria-busy','true');
    status.textContent = '正在读取同镜视频…';
    try {
      const d = await api.shotWorkbench(target.shot_id, target.job_id, {signal});
      status.textContent = '';
      if (!active() || blocked()) return;
      const clips = candidates(d);
      const origin = clips.find(({choice:c}) => c.jobId === target.job_id && c.version === target.base_version
        && (target.media_index == null || c.index === target.media_index));
      if (!origin || d.project_id !== target.project_id || d.episode_id !== target.episode_id || d.shot_id !== target.shot_id) {
        status.textContent = '当前文件或镜头已变化，请重新打开该作业核对。';
        return;
      }
      const player = detail.querySelector('[data-issue-screen] video');
      const selected = target.media_index != null ? origin : null;
      const time = selected && player ? player.currentTime : 0;
      const choose = (clip, compare, at) => {
        if (!active() || blocked()) return;
        const {jobId} = clip.choice;
        const reviewReturn = {origin:'wall', fromDesktop:true, jobId, projectId:d.project_id,
          episode:d.episode_id, shot:d.shot_id, artifactChoice:{...clip.choice, time:at}};
        gotoEntry({
          ...(compare ? {module:'shot', sub:0, focus:'cut', strictChoice:true, shot_id:d.shot_id}
            : {module:'review', sub:1}),
          project_id:d.project_id, episode_id:d.episode_id, job_id:jobId, reviewReturn,
        });
      };
      detail.querySelectorAll('video').forEach(v => v.pause());
      const base = detail.querySelector('[data-rv-fps]');
      const fps = Number(base?.value || base?.dataset.base) || 24;
      const fpsBasis = base?.dataset.basis || 'default';
      openWall(detail, d, [origin, ...clips.filter(c => c !== origin)], signal, choose, fps, {selected, time, fpsBasis});
    } catch {
      status.textContent = active() ? '读取同镜视频失败，请再点一次重试。' : '';
    } finally {
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  }, {signal});
}
