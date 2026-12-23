/** 文件时间 → 全集混音位置。不能把其他版本或剪点外的时间附会到当前时间线。 */
export function episodePosition(shot, choice, fileMs) {
  const binding=shot?.binding;
  if (!binding || !choice?.version || choice.jobId!==binding.job_id ||
      choice.version!==binding.version || choice.index!==binding.index) return null;
  const relative = fileMs-shot.trim_in_ms;
  if (!Number.isFinite(relative) || relative<0 || relative>=shot.duration_ms) return null;
  return shot.start_ms+relative;
}
