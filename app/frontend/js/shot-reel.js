/** 批量匹配时已经在浏览器生成了中间帧。只把已回执的本批预览带到连续审片，
 * 标明来源作业，不能用它选择审核版本、判定采用关系或作为签字依据。 */
import { store } from './store.js';

const reels = new WeakMap();

export function rememberReel(projectId, episodeId, shots, entries) {
  if (!store.user || !store.can('job:read') || projectId !== store.currentId || episodeId !== store.currentEpisodeId) return;
  const frames = new Map();
  const index = new Map(shots.map(s => [s.seq, s]));
  let remaining = 1024 * 1024; // data URL 字符数上限。不保留 File、对象 URL 或媒体元素。
  for (const { result, preview, seq } of entries) {
    const shot = index.get(seq);
    const src = preview?.thumbnail;
    if (!shot || !result?.job_id || result.capability !== 'video' || !src?.startsWith('data:image/jpeg;base64,')
        || src.length > remaining) continue;
    remaining -= src.length;
    frames.set(shot.id, { src, seq, summary: shot.summary, job: result.job_id, duration: preview.duration });
    if (frames.size >= 48) break;
  }
  reels.set(store.user, { generation: store.contextGeneration, projectId, episodeId, frames });
}

export function shotReel(d, signal, selectedJob) {
  const user = store.user;
  const reel = reels.get(user);
  if (!reel) return;
  const { frames, projectId, episodeId, generation } = reel;
  if (!store.can('job:read') || store.contextGeneration !== generation || projectId !== d.project_id
      || episodeId !== d.episode_id || d.videos.source_stale) {
    reels.delete(user);
    return;
  }
  // 首次上传由回执锁定来源。进入相应镜头后，以工作台返回的作业为准。
  const frame = frames.get(d.shot_id);
  if (frame && (frame.job !== selectedJob || !d.videos.jobs.some(j => j.job_id === frame.job && j.status === 'succeeded'))) {
    frames.delete(d.shot_id);
  }
  // 路由同步执行旧页卸载和新页挂载，切到另一工作区或退出时立即释放。
  signal.addEventListener('abort', () => queueMicrotask(() => {
    if (reels.get(user) === reel && (!document.querySelector('#view-root > .shot-desk .sd-rail')
        || user !== store.user || store.contextGeneration !== generation)) reels.delete(user);
  }), { once: true });
  return shot => {
    const f = frames.get(shot.id);
    if (f && f.seq === shot.seq && f.summary === shot.summary) return f;
  };
}
