/** 由 A 驱动第二路媒体。时间以秒计，B = A + offset。只播放共同区间。
 * 在用户手势里同步请求两路播放，避免 WebKit 在异步等待后拒绝有声轨道。
 */
export function linkMedia(a, b, { offset = 0, until = Infinity, signal, onError, onStop } = {}) {
  const events = new AbortController();
  const own = events.signal;
  const muted = [a.muted,b.muted];
  const start = Math.max(0, -offset);
  const end = () => Math.min(until, a.duration || Infinity, (b.duration || Infinity) - offset);
  let raf = 0, ticket = 0, source = 'a', waiting = false;
  const listen = (node, type, fn) => node.addEventListener(type, fn, {signal:own});
  const quiet = () => {
    if (source !== 'a') a.muted = true;
    if (source !== 'b') b.muted = true;
  };
  const hear = name => {
    source = name;
    quiet();
    if (source === 'a') a.muted = false;
    if (source === 'b') b.muted = false;
  };
  const align = (force = false) => {
    const time = Math.max(start, Math.min(end(), a.currentTime)) + offset;
    if (b.readyState && (force || !b.seeking) && Math.abs(time - b.currentTime) > (force ? .002 : .075)) b.currentTime = time;
    if (b.playbackRate !== a.playbackRate) b.playbackRate = a.playbackRate;
  };
  function pause() {
    ticket++;
    cancelAnimationFrame(raf);
    a.pause();
    b.pause();
  }
  function fail() {
    pause();
    onError?.('联播中断，请检查媒体或重新点击联播。');
  }
  function tick() {
    cancelAnimationFrame(raf);
    if (own.aborted || a.paused || waiting) return;
    if (a.currentTime >= end() || a.currentTime < start - .025 || b.ended) {
      pause();
      onStop?.();
      return;
    }
    align();
    raf = requestAnimationFrame(tick);
  }
  function follow() {
    if (own.aborted || waiting || a.paused) return;
    if (end() <= start) return fail();
    if (a.currentTime < start || a.currentTime >= end() - .002) a.currentTime = start;
    align();
    const id = ++ticket;
    b.play().catch(() => { if (!own.aborted && ticket === id && !a.paused) fail(); });
    tick();
  }
  function play() {
    if (!a.paused) return pause();
    if (a.currentTime < start || a.currentTime >= end() - .01) a.currentTime = start;
    waiting = false;
    a.play().catch(() => { if (!own.aborted && a.paused && !b.paused) fail(); });
    follow();
  }
  function dispose() {
    if (own.aborted) return;
    events.abort();
    pause();
    [a.muted,b.muted] = muted;
    signal?.removeEventListener('abort', dispose);
  }
  hear('a');
  listen(a, 'play', follow);
  listen(a, 'pause', () => { if (a.paused) { pause(); align(true); } });
  listen(a, 'waiting', () => { waiting = true; ticket++; b.pause(); });
  listen(a, 'playing', () => { waiting = false; follow(); });
  for (const event of ['seeking','seeked','ratechange']) listen(a, event, () => align(true));
  listen(b, 'loadedmetadata', () => align(true));
  for (const p of [a,b]) {
    listen(p,'volumechange',quiet);
    listen(p,'ended',pause);
    listen(p,'error',fail);
  }
  signal?.addEventListener('abort', dispose, {once:true});
  align(true);
  return { hear, play, pause, dispose };
}
