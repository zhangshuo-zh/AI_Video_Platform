/** 逐镜以冻结快照为准。预演也会混用已审视频，不能按整集用途给镜头上色。 */
export function timelineMedia(video) {
  const kind = video?.media_kind;
  const review = video?.review || video?.verdict;
  if (review === 'returned' || review === 'rejected') {
    return { label: review === 'returned' ? '已退回' : '已驳回', tone: 'red', track: 'rejected' };
  }
  if (kind === 'image' || (!kind && review === 'animatic')) {
    return { label: '预演静帧', tone: 'amber', track: 'animatic' };
  }
  if ((!kind || kind === 'video') && review === 'approved') {
    return { label: '已审', tone: 'green', track: 'video' };
  }
  return { label: '审核待确认', tone: 'gray', track: 'unknown' };
}

export function compositionPurpose(item) {
  return (item.params?.mode || item.timeline?.mode) === 'animatic' ? '动态故事板预演' : '正式成片';
}

/** 直切素材每镜取整到毫秒，会让播放器落在上一镜末帧。
 * 仅当各镜和成片实长均与输出帧率吻合时，按累计帧数定位。标注与音轨仍使用冻结时间。
 */
export function playbackBlocks(d) {
  const blocks = timelineBlocks(d.timeline.shots);
  const fps = d.params?.fps;
  if (!Number.isInteger(fps) || fps <= 0 || !d.duration_ms || !d.render) return blocks;
  let frame = 0;
  const aligned = [];
  for (const block of blocks) {
    const { shot, dur } = block;
    const frames = Math.round(dur * fps / 1000);
    if (shot.transition !== 'cut' || shot.video?.media_kind !== 'video' ||
        Math.abs(frames * 1000 / fps - dur) > 1) return blocks;
    const start = Math.ceil(frame * 1000 / fps);
    frame += frames;
    const end = Math.ceil(frame * 1000 / fps);
    aligned.push({ shot, start, dur: end - start, end });
  }
  return Math.abs(frame * 1000 / fps - d.duration_ms) <= 1 ? aligned : blocks;
}

/** 优先使用冻结的起点。旧时间线按 composition.timeline 的叠化时长回推。 */
export function timelineBlocks(shots) {
  let cursor = 0, previous = 0;
  return shots.map(shot => {
    const dur = Math.max(100, Number(shot.duration_ms) || 1000);
    const overlap = shot.transition === 'crossfade'
      ? Math.min(300, Math.floor(previous / 4), Math.floor(dur / 4)) : 0;
    const start = shot.start_ms ?? Math.max(0, cursor - (overlap >= 80 ? overlap : 0));
    cursor = start + dur;
    previous = dur;
    return { shot, start, dur, end: cursor };
  });
}
