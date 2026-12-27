/** 相邻切点与资产再次出镜共用一组镜头。分镜取实际裁剪区间，成片只取当版时间线。 */
import { timelineBlocks } from './timeline-media.js';

export function storyboardShots(shots) {
  return shots.map(s => {
    const preview = s.job_summary?.preview;
    return { id: s.id, seq: s.seq, summary: s.summary, assets: s.continuity_assets,
      startMs: s.trim_in_ms, endMs: s.trim_out_ms, transition: s.transition,
      duration: s.duration, revision: s.revision, artifactVersion: preview?.artifact_version,
      stale: s.source_stale, jobId: preview?.job_id, mediaIndex: preview?.index,
      image: preview?.capability === 'image', missing: !preview };
  });
}

export function compositionShots(comp) {
  const blocks = timelineBlocks(comp.timeline.shots);
  return blocks.map(({ shot: s, start, end }, i) => {
    // 叠化段属于两镜，取纯画面时跳过。成片已按入出点裁完，不能再裁一次。
    const fade = s.transition === 'fade_black' ? Math.min(350, Math.round((end - start) / 4)) : 0;
    const startMs = Math.max(start + fade, blocks[i - 1]?.end ?? start);
    const until = Math.min(end - fade, blocks[i + 1]?.start ?? end);
    return { id: s.shot_id, seq: s.seq, summary: s.summary, assets: s.continuity_assets,
      startMs, endMs: i + 1 === blocks.length && !fade ? 0 : until,
      missing: !s.duration_ms || startMs >= until, transition: s.transition,
      jobId: s.video?.job_id, still: s.video?.media_kind === 'image', sourceMedia: s.video };
  });
}

const variants = a => (a.variants || []).map(v => v.id).sort((a, b) => a - b).join(',');
export const formLabel = a => a.variants?.map(v => v.name).join('、') || '未指定形态';

/** 只比较相邻出镜，不做全集镜头两两组合。资产 ID 决定身份，同名资产保持独立。 */
export function planContinuity(shots) {
  const pairs = new Map(), tracks = new Map(), cuts = [];
  function pair(i, j) {
    const left = shots[i], right = shots[j];
    const key = left.id + '-' + right.id;
    if (!pairs.has(key)) {
      const reasons = [];
      for (const s of [left, right]) {
        if (s.missing) reasons.push(`第 ${s.seq} 镜缺少可用画面`);
        if (s.stale) reasons.push(`第 ${s.seq} 镜来源已变`);
      }
      pairs.set(key, { key, left, right, i, j, gap: j - i - 1, reasons, shared: [] });
    }
    return pairs.get(key);
  }
  for (let j = 1; j < shots.length; j++) cuts.push(pair(j - 1, j));
  let complete = true;
  shots.forEach((shot, index) => {
    if (!Array.isArray(shot.assets)) { complete = false; return; }
    const seen = new Set();
    for (const asset of shot.assets) {
      if (seen.has(asset.id)) continue;
      seen.add(asset.id);
      if (!tracks.has(asset.id)) tracks.set(asset.id, { asset, pairs: [] });
      const track = tracks.get(asset.id);
      if (track.last) {
        const { index: previous, ref } = track.last;
        const link = pair(previous, index);
        link.shared.push(asset);
        if (variants(ref) !== variants(asset)) {
          link.reasons.push(`${asset.name}形态变化 · ${formLabel(ref)} → ${formLabel(asset)}`);
        }
        if (link.gap) link.reasons.push(`${asset.name}再次出镜 · 相隔 ${link.gap} 镜`);
        track.pairs.push(link);
      }
      track.last = { index, ref: asset };
    }
  });
  const recurring = [...tracks.values()].filter(t => t.pairs.length);
  const attention = [...pairs.values()].filter(p => p.reasons.length)
    .sort((a, b) => a.i - b.i || a.j - b.j);
  return { cuts, attention, recurring, complete };
}
