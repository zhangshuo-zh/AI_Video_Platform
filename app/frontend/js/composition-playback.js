import { bindPlayback, bindRangeMark, restorePosition, seekMedia, shotWindow } from './media-playback.js';
import { playbackBlocks } from './timeline-media.js';
import { escapeHtml } from './util.js';

export function renderSummary(report, forecast = false) {
  if (!report) return '';
  if (report.mode === 'full') return `<p class="hint" data-render-mode="full">${forecast ? "预计" : ""}全量合成 · ${escapeHtml(report.reason)}</p>`;
  if (report.mode !== 'incremental') return '';
  const audio = { copy: '沿用原音轨', mix: '重新混音', none: '无音轨' }[report.audio] || '';
  return `<div class="cut-row" data-render-mode="incremental">
    <span class="chip green">${forecast ? "预计" : ""}增量合成</span>
    <span class="hint">沿用 v${Number(report.base_version)} 的 ${report.reused.length} 镜 · ${audio}</span>
    ${report.encoded.length ? `<span>重新编码 ${report.encoded.length} 镜</span>` : ''}
    ${forecast ? report.encoded.map(n => '第 ' + Number(n) + ' 镜').join('、') : report.encoded.map(n => `<button type="button" class="btn xs" data-render-shot="${Number(n)}">第 ${Number(n)} 镜</button>`).join('')}
  </div>`;
}

export function previewControls(shots, report) {
  if (!shots?.length) return '';
  return `${renderSummary(report)}<div class="cut-row cp-preview">
    <label>定位 <select class="ctl sm" data-cp-shot>${shots.map((s, i) =>
      `<option value="${i}">第 ${escapeHtml(String(s.seq))} 镜</option>`).join('')}</select></label>
    <button class="btn sm" data-cp-one>播放本镜</button>
    <button class="btn sm" data-cp-neighbors ${shots.length === 1 ? 'disabled' : ''}>连看前后镜</button>
    <button class="btn sm" data-cp-mark>设为起点</button>
    <button class="btn sm" data-cp-replay hidden>重播标记</button>
    <span class="hint" data-cp-range role="status"></span>
    <span class="hint" data-cp-message role="status"></span>
  </div>`;
}

export const episodeScope = d => `composition/${d.project_id}/${d.episode_id}`;

export function bindPreview(host, d, position, signal) {
  const q = selector => host.querySelector(selector);
  const video = q('.cp-video');
  const select = q('[data-cp-shot]');
  if (!video || !select) return;
  const blocks = playbackBlocks(d);
  const message = q('[data-cp-message]');
  const controls = bindPlayback([video], signal, text => { message.textContent = text; });
  restorePosition(video, position, episodeScope(d), d.id, signal);

  // 片尾可能恰好是下一镜起点。区间播放期间锁定复查目标，方便重复播放同一个切点。
  let windowRange = null;
  const release = () => {
    windowRange = null;
    message.textContent = '';
  };
  video.addEventListener('seeking', () => {
    if (!windowRange) return;
    const ms = video.currentTime * 1000;
    if (Math.abs(ms - windowRange.start) > 1 && Math.abs(ms - windowRange.end) > 1) release();
  }, { signal });
  video.addEventListener('play', () => {
    if (windowRange && video.currentTime * 1000 >= windowRange.end - 1) release();
  }, { signal });

  const playhead = q('.cp-playhead');
  const lane = q('.cp-track-lane');
  const update = () => {
    const ms = video.currentTime * 1000;
    const ratio = Math.min(1, ms / Math.max(1, d.total_duration_ms || blocks.at(-1).end));
    playhead.style.left = `${lane.offsetLeft + ratio * lane.offsetWidth}px`;
    playhead.hidden = false;
    // 叠化区两镜同时可见，定位采用已开始的后一镜。
    const index = windowRange?.index ?? Math.max(0, blocks.findLastIndex(block => block.start <= ms + .5));
    if (index !== select.selectedIndex) select.selectedIndex = index;
  };
  video.addEventListener('loadedmetadata', update, { signal });
  video.addEventListener('timeupdate', update, { signal });
  const monitor = new ResizeObserver(() => {
    if (playhead.isConnected) update();
    else monitor.disconnect();
  });
  monitor.observe(playhead.parentElement);
  signal.addEventListener('abort', () => monitor.disconnect(), { once: true });

  select.onchange = () => {
    video.pause();
    release();
    seekMedia(video, blocks[select.selectedIndex].start / 1000, signal);
  };
  host.querySelectorAll('[data-render-shot]').forEach(button => {
    button.onclick = () => {
      const index = blocks.findIndex(item => item.shot.seq === Number(button.dataset.renderShot));
      if (index < 0) return;
      select.selectedIndex = index;
      select.dispatchEvent(new Event('change'));
    };
  });
  const playWindow = context => {
    const part = shotWindow(blocks, select.selectedIndex, context);
    if (!part.length) return;
    const from = part[0], to = part.at(-1);
    windowRange = { index: select.selectedIndex, start: from.start, end: to.end };
    message.textContent = `第 ${from.shot.seq}${from === to ? '' : '–' + to.shot.seq} 镜 · ${from.start / 1000}–${to.end / 1000}s`;
    controls.play(video, from.start / 1000, to.end / 1000);
  };
  q('[data-cp-one]').onclick = () => playWindow(false);
  q('[data-cp-neighbors]').onclick = () => playWindow(true);
  const replay = q('[data-cp-replay]');
  bindRangeMark(q('[data-cp-mark]'), q('[data-cp-range]'), video, (start, end) => {
    replay.hidden = false;
    replay.textContent = `重播 ${start}–${end}s`;
    replay.onclick = () => {
      release();
      controls.play(video, Number(start), Number(end));
    };
    return true;
  });
  host.querySelectorAll('[data-seek-ms]').forEach(button => button.addEventListener('click', () => {
    release();
    controls.play(video, Number(button.dataset.seekMs) / 1000);
  }));
}
