/** 本地匹配只产生导入建议。保持文件身份独立于列表排序和用户调整后的镜号。 */
import { parseShotFilename } from './shot-filename.js';
import { requestKey } from './request-key.js';

export function mediaEntries(files, episodeSeq, start = 0) {
  const videos = [];
  for (const file of files) {
    if (!/\.mp4$/i.test(file.name)) continue;
    const path = file.webkitRelativePath || file.name;
    const { seq, reason, foreign } = parseShotFilename(path, episodeSeq);
    videos.push({ id: start + videos.length, file, path, seq, reason, foreign,
      key: requestKey('shot-batch'), choice: null, preview: null, invalid: '', failure: '', unknown: false, result: null });
  }
  return videos;
}

// 与审核中心 media.duration 同口径，分镜秒数是计划片长。粗剪出点另行检查。
function warningsFor(shot, duration) {
  const warnings = [];
  const ms = Math.round(duration * 1000);
  const planned = shot.duration * 1000;
  if (planned > 0 && Math.abs(ms - planned) > planned * 0.25) warnings.push('时长差超过 25%');
  if (shot.trim_in_ms >= ms || shot.trim_out_ms > ms) warnings.push('粗剪超出片长');
  if (shot.job_summary?.by_capability?.video?.total) warnings.push('已有视频作业');
  if (!shot.job_summary) warnings.push('已有版本未核实');
  return warnings;
}

export function planMedia(shots, entries) {
  const targets = new Map(shots.map(s => [s.seq, s]));
  const counts = new Map();
  const done = new Set();
  const uncertain = new Set();
  for (const entry of entries) {
    if (!targets.has(entry.seq) || entry.foreign || !entry.preview) continue;
    counts.set(entry.seq, (counts.get(entry.seq) || 0) + 1);
    if (entry.result) done.add(entry.seq);
    if (entry.unknown) uncertain.add(entry.seq);
  }
  let duplicates = 0;
  for (const n of counts.values()) if (n > 1) duplicates++;
  const missing = shots.filter(s => !counts.has(s.seq));
  const rows = entries.map(entry => {
    const shot = entry.foreign ? null : targets.get(entry.seq);
    let block = entry.invalid || (entry.foreign ? entry.reason : '');
    if (!block && !shot) block = entry.seq ? `本集没有第 ${entry.seq} 镜` : entry.reason || '请指定镜号';
    if (!block && done.has(entry.seq) && !entry.result) block = '本批该镜已完成';
    if (!block && uncertain.has(entry.seq) && !entry.unknown) block = '请先核实同镜上传结果';
    const available = !!(shot && !block && entry.preview && !entry.result);
    const warnings = available ? warningsFor(shot, entry.preview.duration) : [];
    if (available && counts.get(entry.seq) > 1) warnings.unshift('重号 · 选一条');
    const selected = available && (entry.choice ?? !warnings.length);
    return { entry, shot, block, available, warnings, selected };
  }).sort((a, b) => (a.shot?.seq ?? Infinity) - (b.shot?.seq ?? Infinity) ||
    a.entry.path.localeCompare(b.entry.path, 'zh-CN', { numeric: true }));
  const selected = rows.filter(row => row.selected);
  const issues = rows.filter(r => !done.has(r.entry.seq) && (r.entry.failure || r.block || r.warnings.length));
  return { rows, missing, duplicates, selected, issues, done };
}

export function changeTarget(entry, seq) {
  if (entry.result || entry.unknown || entry.foreign || entry.invalid || entry.seq === seq) return;
  entry.seq = seq;
  entry.reason = '';
  entry.choice = null;
  entry.failure = '';
  entry.key = requestKey('shot-batch');
}

export function pickMedia(entries, chosen, checked) {
  // 不同版本互斥，不为没有明确选择的重号文件猜测先后。
  if (checked) {
    for (const other of entries) {
      if (other.seq === chosen.seq && other !== chosen && !other.result) other.choice = false;
    }
  }
  chosen.choice = checked;
}
