/** 输入为毫秒。同轨碰撞时排到下一行，区间右端不计入重叠。 */
export function trackLayout(total) {
  const pct = ms => `${Math.max(0, Math.min(100, ms / Math.max(1, total) * 100)).toFixed(3)}%`;
  return {
    pct,
    place: (start, duration) => `left:${pct(start)};width:${pct(Math.min(duration, total - start))}`,
    lanes(clips) {
      const lanes = [];
      for (const clip of [...clips].sort((a,b) => a.start_ms - b.start_ms)) {
        if (clip.start_ms >= total || !(clip.duration_ms > 0)) continue;
        const row = lanes.find(items => {
          const last = items.at(-1);
          return last.start_ms + last.duration_ms <= clip.start_ms;
        });
        if (row) row.push(clip);
        else lanes.push([clip]);
      }
      return lanes;
    }
  };
}

export function timeLabel(ms) {
  const t = Math.max(0, Math.round(ms / 10));
  return `${Math.floor(t/6000)}:${String(Math.floor(t/100)%60).padStart(2,'0')}.${String(t%100).padStart(2,'0')}`;
}
