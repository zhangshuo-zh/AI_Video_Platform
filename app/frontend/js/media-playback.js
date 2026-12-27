/** 定位及标记用秒。剪点和成片快照保留毫秒，只在播放器边界换算。 */
const pending = new WeakMap();
const cancelRange = new WeakMap();

export function seekMedia(player, time, signal) {
  if (!player || !Number.isFinite(time) || signal?.aborted) return;
  cancelRange.get(player)?.();
  const old = pending.get(player);
  if (old) player.removeEventListener('loadedmetadata', old);
  const apply = () => {
    pending.delete(player);
    const limit = Number.isFinite(player.duration) ? player.duration : Infinity;
    player.currentTime = Math.max(0, Math.min(time, limit));
  };
  if (player.readyState) apply();
  else {
    pending.set(player, apply);
    player.addEventListener('loadedmetadata', apply, { once: true, signal });
  }
}

// 仅显式切换同一镜/集的版本时传递，不能把旧片的问题区间或播放状态带过去。
export function versionPosition(player, scope, version) {
  return player && version ? { scope, version, time: player.currentTime } : null;
}

export function restorePosition(player, position, scope, version, signal) {
  if (position && position.scope === scope && position.version === version) {
    seekMedia(player, position.time, signal);
  }
}

export function shotWindow(items, index, context) {
  if (index < 0 || index >= items.length) return [];
  return context ? items.slice(Math.max(0, index - 1), index + 2) : [items[index]];
}

export function bindRangeMark(button, status, player, onMark) {
  if (!button || !player) return;
  const label = button.textContent;
  let start = null;
  button.addEventListener('click', () => {
    const time = player.currentTime.toFixed(2);
    if (start === null) {
      start = time;
      button.textContent = '标记区间';
      status.textContent = `起点 ${time}s`;
    } else if (Number(time) <= Number(start)) {
      status.textContent = `起点 ${start}s · 请将播放头移到起点之后`;
    } else if (onMark(start, time)) {
      start = null;
      button.textContent = label;
      status.textContent = '';
    }
  });
}

/** 互斥播放。用逐帧检查补足 timeupdate 的间隔，暂停、换片和离开页面均释放回调。 */
export function bindPlayback(players, signal, report) {
  const pool = players.filter(Boolean);
  let active = null;
  let frame = 0;
  // 只有区间计时器和媒体自然结束可以报告完成。人工暂停、重新定位、换片、拒播均为中断。
  function clear(completed = false) {
    const notify = active?.onFinish;
    if (active) cancelRange.delete(active.player);
    active = null;
    cancelAnimationFrame(frame);
    frame = 0;
    if (notify) queueMicrotask(() => notify(completed));
  }
  function check() {
    if (!active) return;
    const { player, end } = active;
    if (player.seeking || player.currentTime < end) return;
    if (active.onFinish && player.paused && !player.ended) return clear();
    clear(true);
    player.pause();
    seekMedia(player, end, signal);
  }
  function tick() {
    frame = 0;
    check();
    if (active && !active.player.paused) frame = requestAnimationFrame(tick);
  }
  for (const player of pool) {
    player.addEventListener('timeupdate', check, { signal });
    player.addEventListener('seeking', () => {
      if (active?.player === player && (player.currentTime < active.start - .001 || player.currentTime > active.end + .001)) clear();
    }, { signal });
    player.addEventListener('play', () => {
      for (const other of pool) if (other !== player) other.pause();
      if (active?.player !== player) clear();
      else if (!frame) frame = requestAnimationFrame(tick);
    }, { signal });
    player.addEventListener('pause', () => {
      // 上一区间的 pause 可能晚于下一段的 play() 到达。
      if (active?.onFinish && active.player === player && player.paused && !player.ended) clear();
    }, { signal });
    player.addEventListener('ended', () => {
      if (active?.player === player && player.ended) clear(player.currentTime >= active.end - .001);
    }, { signal });
  }
  signal.addEventListener('abort', () => {
    clear();
    for (const player of pool) player.pause();
  }, { once: true });
  function play(player, start, end = null, onFinish = null) {
    if (signal.aborted) return;
    if (!player || player.error || !Number.isFinite(start)) return report('当前没有可播放的视频');
    clear();
    for (const other of pool) if (other !== player) other.pause();
    seekMedia(player, start, signal);
    if (Number.isFinite(end) && end > start) {
      active = { player, start, end, onFinish };
      cancelRange.set(player, clear);
      frame = requestAnimationFrame(tick);
    }
    const range = active;
    player.play().catch(error => {
      if (onFinish && active !== range) return;
      if (onFinish) clear();
      if (error.name !== 'AbortError' && !signal.aborted && player.isConnected) report('无法自动播放，请点击视频播放器的播放按钮');
    });
    if (onFinish) return () => { if (active === range) clear(); };
  }
  return { play, clear };
}
