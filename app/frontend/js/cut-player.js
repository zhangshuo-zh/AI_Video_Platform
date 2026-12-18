import { seekMedia } from './media-playback.js';
// 毫秒剪点是非破坏性编辑。0 是跟随片尾，播放时才换成媒体实际时长。
export function clipSeconds(ms) { return (ms / 1000).toFixed(3).replace(/\.?0+$/, '') + ' 秒'; }

export function boundedTrim(which, value, start, end, total) {
  const stop = Math.min(end || total, total);
  if (which === 'in') return Math.max(0, Math.min(stop - 100, value));
  const next = Math.max(start + 100, value);
  return next >= total ? 0 : next;
}

export function clipSource(job, index) {
  return { job_id: job.job_id, artifact_version: job.artifact_version, artifact_index: index, review_id: job.review_id };
}

export function clipControls() {
  return `<div class="cut-edit">
    <div class="cut-row">
      <strong data-cut-title></strong>
      <span class="mono" data-cut-time></span>
      <button class="btn xs" data-cut-reset>用完整片段</button>
    </div>
    <div class="cut-rail">
      <div data-cut-window></div>
      <input type="range" min="0" step="1" data-cut-in aria-label="片段入点，毫秒">
      <input type="range" min="0" step="1" data-cut-out aria-label="片段出点，毫秒">
    </div>
    <div class="cut-row">
      <button class="btn sm" data-cut-play>试播剪辑段</button>
      <button class="btn sm" data-cut-context>连播前后镜</button>
      <span class="hint">按原片切点直切预览，转场和混音以成片为准</span>
    </div>
    <div data-cut-sequence hidden>
      <div class="cut-row"><strong data-cut-now></strong><button class="btn xs" data-cut-stop>回到对比</button></div>
      <div data-cut-screen></div>
    </div>
  </div>`;
}

// 前后镜只使用实际可合成的工作版。预载相邻素材，逐片检查入出点。
export function sequencePlayer(host, onStatus, signal) {
  const panel = host.querySelector('[data-cut-sequence]');
  const screen = host.querySelector('[data-cut-screen]');
  const label = host.querySelector('[data-cut-now]');
  let epoch = 0;
  let frame;
  function stop() {
    ++epoch;
    cancelAnimationFrame(frame);
    for (const v of screen.children) { v.pause(); v.removeAttribute('src'); v.load(); }
    screen.replaceChildren();
    panel.hidden = true;
  }
  signal.addEventListener('abort', stop, { once: true });
  host.querySelector('[data-cut-stop]').onclick = stop;

  async function play(load, rate) {
    stop();
    const run = epoch;
    try {
      const clips = await load();
      if (run !== epoch || signal.aborted) return;
      const videos = clips.map(clip => {
        const video = document.createElement('video');
        video.playsInline = video.muted = video.hidden = true;
        video.preload = 'auto';
        video.src = clip.url;
        video.addEventListener('loadedmetadata', () => {
          if (run === epoch) seekMedia(video, clip.start / 1000, signal);
        }, { once: true });
        screen.append(video);
        return video;
      });
      panel.hidden = false;
      panel.scrollIntoView({ block: 'nearest' });
      let index = 0;
      function next() {
        if (run !== epoch) return;
        const v = videos[index];
        if (!v) { stop(); onStatus('已播完，候选仍停在原位置'); return; }
        const item = clips[index];
        label.textContent = item.title;
        v.hidden = false;
        v.playbackRate = rate;
        const tick = () => {
          if (run !== epoch) return;
          if (v.error) { stop(); onStatus('素材读取失败，请检查源文件'); return; }
          if (v.ended || (item.end && v.currentTime * 1000 >= item.end)) {
            v.pause();
            v.hidden = true;
            index++;
            next();
          } else frame = requestAnimationFrame(tick);
        };
        v.play().then(tick).catch(() => {
          if (run === epoch) { stop(); onStatus('无法播放，请检查视频与剪点'); }
        });
      }
      next();
    } catch (err) {
      if (run === epoch) { stop(); onStatus(err.message); }
    }
  }
  return { play, stop };
}
