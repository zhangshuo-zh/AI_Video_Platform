/** 制作和审片使用同一个播放器。源时间以秒计，只有确认过版本才恢复位置。 */
import { mountSeekDialog } from './seek-dialog.js';
import { api } from '../api.js';
import { seekMedia } from '../media-playback.js';
import { composingKey, escapeHtml } from '../util.js';

export { frameUrl } from './media-url.js';

function clock(sec) {
  const ticks = Math.round(sec * 100);
  return [String(Math.floor(ticks / 6000)).padStart(2, '0'), (ticks % 6000 / 100).toFixed(2).padStart(5, '0')].join(':');
}

export function stageHtml(choice, reference, title) {
  const url = api.jobArtifactUrl(choice.jobId, choice.index);
  return `<div class="ws-stage" tabindex="0" aria-label="单镜预览，空格播放或暂停，C 对比">
    <div class="ws-screen">
      <video preload="auto" playsinline aria-label="${escapeHtml(title)}" data-source="${escapeHtml(url)}"></video>
      ${reference ? `<div class="ws-wipe" hidden><img data-original="${reference}" alt="参考帧"><b>加载参考帧…</b></div>` : ''}
      <div class="ws-message" role="status">载入画面…</div>
    </div>
    <div class="ws-transport">
      <button type="button" data-play aria-label="播放" disabled><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-play"/></svg></button>
      <button type="button" data-clock title="输入秒数精确定位" aria-label="定位到单镜时间" disabled>00:00.00</button>
      <input type="range" min="0" max="0" step="0.001" value="0" aria-label="单镜播放位置" data-time disabled>
      <span data-length>--:--</span>
      <button type="button" data-volume aria-pressed="false">静音</button>
      ${reference ? '<button type="button" data-compare aria-pressed="false">对比</button>' : ''}
      <button type="button" data-focus aria-pressed="false">专注</button>
    </div>
    ${reference ? '<label class="ws-division" hidden>参考帧<input type="range" aria-label="参考图分界线" min="0" max="100" value="50">当前产物</label>' : ''}
  </div>`;
}

// 只有刚通过新页面校验、属于同一次工作区的同一选件对象可接力。
// 暂停后在同一个同步渲染中移交 DOM，离开镜头或校验失败仍完整卸载。
const owners = new WeakMap();

export function takePlayer(root, board, position) {
  const video = root.querySelector('.ws-stage video');
  const owner = owners.get(video);
  if (!owner || owner.board !== board || owner.position !== position || video.readyState < 2
      || video.error || video.seeking || video.ended || !owner.ready()
      || video.getAttribute('src') !== api.jobArtifactUrl(position.jobId, position.index)) return null;
  video.pause();
  position.time = video.currentTime;
  owners.delete(video);
  return video;
}

export function mountStage(host, position, signal, board, previous) {
  const stage = host.querySelector('.ws-stage');
  if (!stage) return;
  const q = s => stage.querySelector(s);
  const slot = q('video');
  const player = previous || slot;
  if (previous) {
    previous.setAttribute('aria-label', slot.getAttribute('aria-label'));
    slot.replaceWith(previous);
  } else player.src = slot.dataset.source;
  const play = q('[data-play]');
  const time = q('[data-time]');
  const compare = q('[data-compare]');
  const focus = q('[data-focus]');
  const wipe = q('.ws-wipe');
  const message = q('.ws-message');
  // Safari 在 loadedmetadata 后仍可能暂时报 0。首帧就位前不允许反写上页的位置。
  const resume = position.time;
  let settled = false;
  let retried = false;
  owners.set(player, { board, position, ready: () => settled });
  const update = () => {
    if (!settled || player.readyState < 1) return;
    position.time = player.currentTime;
    time.value = position.time;
    q('[data-clock]').textContent = clock(position.time);
  };
  const ready = () => {
    if (!Number.isFinite(player.duration) || player.readyState < 2 || player.seeking) return;
    if (!settled && Math.abs(player.currentTime - Math.min(resume, player.duration)) > .02) {
      if (!retried) {
        retried = true;
        seekMedia(player, resume, signal);
      } else {
        message.textContent = '未能恢复原播放位置，请返回工作台核对。';
      }
      return;
    }
    settled = true;
    play.disabled = time.disabled = q('[data-clock]').disabled = false;
    time.max = player.duration;
    q('[data-length]').textContent = clock(player.duration);
    message.hidden = true;
    update();
  };
  const error = () => {
    message.hidden = false;
    message.textContent = '此版本无法播放，请重试或另选版本。';
    play.disabled = time.disabled = q('[data-clock]').disabled = true;
  };
  const toggle = () => {
    if (play.disabled) return;
    if (player.paused) player.play().catch(e => { if (!signal.aborted && e.name !== 'AbortError') error(); });
    else player.pause();
  };
  const bounds = () => {
    const box = player.getBoundingClientRect();
    if (!player.videoWidth || !player.videoHeight) return null;
    const scale = Math.min(box.width / player.videoWidth, box.height / player.videoHeight);
    const w = player.videoWidth * scale, h = player.videoHeight * scale;
    return { w, h, x: box.left + (box.width - w) / 2, y: box.top + (box.height - h) / 2 };
  };
  q('.ws-screen').addEventListener('click', e => {
    const area = bounds();
    if (!area || e.clientX < area.x || e.clientY < area.y
      || e.clientX >= area.x + area.w || e.clientY >= area.y + area.h) return;
    stage.focus({ preventScroll: true });
    toggle();
  });
  if (wipe) {
    const divider = q('.ws-division');
    const setSplit = () => {
      const area = bounds();
      if (!area) return;
      wipe.style.width = area.w + 'px';
      wipe.style.height = area.h + 'px';
      wipe.style.setProperty('--ws-cut', divider.querySelector('input').value + '%');
    };
    const ro = new ResizeObserver(setSplit);
    ro.observe(player);
    signal.addEventListener('abort', () => ro.disconnect(), { once: true });
    player.addEventListener('loadedmetadata', setSplit, { signal });
    const image = wipe.querySelector('img');
    const unavailable = () => {
      compare.disabled = true;
      compare.setAttribute('aria-pressed', 'false');
      compare.textContent = '参考图不可用';
      wipe.hidden = divider.hidden = true;
    };
    image.addEventListener('error', unavailable, { signal });
    image.addEventListener('load', () => { wipe.querySelector('b').textContent = '参考帧'; }, { signal });
    compare.addEventListener('click', () => {
      // 初次进镜只请求检查器缩略图，主动划像才载入全尺寸参考帧。
      if (!image.hasAttribute('src')) image.src = image.dataset.original;
      wipe.hidden = divider.hidden = !wipe.hidden;
      compare.setAttribute('aria-pressed', String(!wipe.hidden));
      setSplit();
    });
    divider.addEventListener('input', setSplit);
  }
  play.addEventListener('click', toggle);
  for (const event of ['play', 'pause', 'ended']) player.addEventListener(event, () => {
    play.querySelector('use').setAttribute('href', player.paused ? '#ic-play' : '#ic-pause');
    play.setAttribute('aria-label', player.paused ? '播放' : '暂停');
  }, { signal });
  const volume = q('[data-volume]');
  volume.setAttribute('aria-pressed', String(player.muted));
  volume.addEventListener('click', () => {
    player.muted = !player.muted;
    volume.setAttribute('aria-pressed', String(player.muted));
  });
  focus.addEventListener('click', () => {
    const on = host.toggleAttribute('data-focus-mode');
    focus.setAttribute('aria-pressed', String(on));
    focus.textContent = on ? '退出专注' : '专注';
  });
  stage.addEventListener('keydown', e => {
    if (composingKey(e) || e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
    if (e.key === 'Escape' && host.hasAttribute('data-focus-mode')) { focus.click(); return; }
    if (e.target !== stage) return;
    if (e.key === ' ') toggle();
    else if (e.key.toLowerCase() === 'c') compare?.click();
    else if (e.key.toLowerCase() === 'f') focus.click();
    else return;
    e.preventDefault();
  });
  const seek = seconds => { seekMedia(player, seconds, signal); update(); };
  time.addEventListener('input', () => seek(time.valueAsNumber));
  mountSeekDialog(host, q('[data-clock]'), player, seek);
  if (!previous && resume > 0) seekMedia(player, resume, signal);
  player.addEventListener('loadeddata', ready, { signal });
  player.addEventListener('canplay', ready, { signal });
  player.addEventListener('timeupdate', update, { signal });
  player.addEventListener('seeked', ready, { signal });
  player.addEventListener('error', error, { signal });
  if (player.readyState >= 1) ready();
  if (player.error) error();
  signal.addEventListener('abort', () => {
    if (!owners.delete(player)) return;
    update();
    player.pause();
    player.removeAttribute('src');
    player.load();
  }, { once: true });
}
