/** 选择仅对相同镜头、作业、版本和产物下标有效。首次选中后不跟随队列变化。 */
import { api } from '../api.js';
import { matchesVideoChoice, mediaFiles, reviewSelection, videoArtifactIndex } from '../review-media.js';
import { escapeHtml as esc } from '../util.js';

export function videoVersions(shot) {
  return shot.videos.jobs.filter(j => j.status === 'succeeded' && j.artifact_version).flatMap(job =>
    mediaFiles(job).filter(f => f.available).map(f => ({
      jobId: job.job_id, version: job.artifact_version, index: f.index, time: 0,
      formal: shot.preview.formal_video?.job_id === job.job_id && videoArtifactIndex(shot.preview.formal_video) === f.index,
      preferred: videoArtifactIndex(job) === f.index,
    })));
}

export function sameFile(a, b) {
  return a && b && a.jobId === b.jobId && a.version === b.version && a.index === b.index;
}

// 仅从墙或分镜脚本明确选择新镜头时，和工作台查询并行读取这一条候选。
// 脱离文档的播放器永不播放。工作台核对后才能挂载，取消或不一致立即卸载。
export function preparePreview(preview, signal) {
  if (!preview?.artifact_version || preview.capability !== 'video' || signal.aborted
      || navigator.connection?.saveData || document.hidden) return;
  const candidate = { jobId:preview.job_id, index:preview.index, version:preview.artifact_version };
  const video = document.createElement('video');
  video.playsInline = true;
  video.preload = 'auto';
  video.src = api.jobArtifactUrl(candidate.jobId, candidate.index);
  const discard = () => {
    video.removeAttribute('src');
    video.load();
  };
  signal.addEventListener('abort', discard, {once:true});
  return choice => {
    signal.removeEventListener('abort', discard);
    if (!signal.aborted && !video.error && sameFile(candidate, choice)) return video;
    discard();
    return null;
  };
}

export async function readReview(entry, signal) {
  const choice = entry.choice;
  const review = await api.jobReview(choice.jobId, { signal });
  const target = reviewSelection(review, choice);
  if (!review.reviewable || review.project_id !== entry.project || review.episode_id !== entry.episode || review.shot_id !== entry.shot
      || !matchesVideoChoice(target, choice)) {
    throw new Error('审核文件已变更或失效，请回到镜头工作台重新核对。');
  }
  return target;
}

export function fileMenu(versions, choice) {
  return `<h2>视频版本</h2><div class="ws-versions">${versions.map((v, i) => `<button type="button"
    data-version="${i}" aria-pressed="${!!sameFile(v, choice)}">
    <strong>作业 #${v.jobId}</strong><span>${v.formal ? '正式 · ' : ''}第 ${v.index + 1} 件</span>
    <code>${esc(v.version)}</code></button>`).join('') || '<p>暂时没有可播放的视频。</p>'}</div>`;
}

export function reviewHistory(review) {
  const decision = { approved: '通过', returned: '退回', rejected: '驳回' };
  const signs = review.current.filter(s => !s.anchor?.startsWith('artifact:') || s.anchor === 'artifact:' + review.media_index);
  return `<h2>审核记录</h2>
    ${review.block_reason || review.reason ? `<p class="ws-warn">${esc(review.block_reason || review.reason)}</p>` : ''}
    ${signs.map(s => `<p><b>${esc(decision[s.decision] || '待核对')}</b> · ${esc(s.anchor || '整份产物')}<br>
      ${esc(s.note || '无附加意见')}</p>`).join('') || '<p>当前文件还没有签字记录。</p>'}
    <p class="ws-hint">此处只读。核对文件和意见后，可进入完整审核页处理。</p>`;
}
