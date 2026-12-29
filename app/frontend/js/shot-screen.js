/** 单镜审片控件。始终使用审核目标的同一播放器，原生播放、区间意见、画面标记可共存。 */
import { seekMedia } from './media-playback.js';

const icon = d => `<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none"
  stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="${d}"/></svg>`;
function clock(seconds) {
  const ms = Math.round((seconds || 0) * 1000);
  const two = n => String(n).padStart(2, '0');
  return two(Math.floor(ms / 60000)) + ':' + two(Math.floor(ms / 1000) % 60) + '.' + String(ms % 1000).padStart(3, '0');
}

export function bindScreen(target, signal) {
  const video = target?.querySelector('.sw-review-preview video');
  if (!video) return;
  const bar = document.createElement('div');
  bar.className = 'sc-deck';
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', '审核视频精看');
  bar.innerHTML = `
    <div class="sc-clock"><span class="sc-now">--:--.---</span><span class="sc-duration"></span></div>
    <div class="sc-steps">
      <button type="button" data-jog="-1" aria-label="暂停并后退 0.1 秒" title="暂停并后退 0.1 秒">
        ${icon('M5 5v14M19 5 9 12l10 7Z')}0.1s</button>
      <button type="button" data-half aria-label="半速播放" aria-pressed="false" title="切换半速或正常速度">
        ${icon('M3 18a10 10 0 1 1 18 0M12 14l5-6')}0.5×</button>
      <button type="button" data-jog="1" aria-label="暂停并前进 0.1 秒" title="暂停并前进 0.1 秒">
        0.1s${icon('M19 5v14M5 5l10 7-10 7Z')}</button>
    </div>
    <span class="sc-dimensions"></span>
    <button type="button" data-theater aria-label="大画面" title="切换大画面布局" aria-pressed="false" aria-controls="sw-review-target">
      ${icon('M3 5h18v14H3zM7 15h10')}<span>大画面</span></button>`;
  // 不放入画面标注区域，避免点击被记录为画面问题。
  const preview = video.closest('.sw-review-preview');
  preview.after(bar);
  const now = bar.querySelector('.sc-now');
  const duration = bar.querySelector('.sc-duration');
  const resolution = bar.querySelector('.sc-dimensions');
  const half = bar.querySelector('[data-half]');
  const theater = bar.querySelector('[data-theater]');
  const updateClock = () => { now.textContent = video.error || !video.readyState ? '--:--.---' : clock(video.currentTime); };
  const updateRate = () => half.setAttribute('aria-pressed', String(video.playbackRate === .5));
  function sync() {
    const available = video.readyState >= 1 && Number.isFinite(video.duration) && video.duration > 0 && !video.error;
    for (const el of bar.querySelectorAll('button')) el.disabled = !available && el !== theater;
    duration.textContent = available ? ' / ' + clock(video.duration) : '';
    resolution.textContent = available && video.videoWidth ? video.videoWidth + ' × ' + video.videoHeight : '';
    updateRate();
    updateClock();
  }
  for (const key of ['loadedmetadata', 'durationchange', 'emptied', 'error', 'resize']) video.addEventListener(key, sync, { signal });
  for (const key of ['timeupdate', 'seeked', 'pause']) video.addEventListener(key, updateClock, { signal });
  video.addEventListener('ratechange', updateRate, { signal });
  sync();
  for (const jog of bar.querySelectorAll('[data-jog]')) jog.addEventListener('click', () => {
    video.pause();
    seekMedia(video, video.currentTime + Number(jog.dataset.jog) / 10, signal);
    updateClock();
  }, { signal });
  half.addEventListener('click', () => {
    video.playbackRate = video.playbackRate === .5 ? 1 : .5;
    updateRate();
  }, { signal });
  theater.addEventListener('click', () => {
    const active = target.classList.toggle('sc-wide');
    theater.setAttribute('aria-pressed', String(active));
    theater.querySelector('span').textContent = active ? '还原布局' : '大画面';
    preview.scrollIntoView({ block: active ? 'start' : 'nearest' });
  }, { signal });
}

// 只定位清单，完整进度、必看标志和能否通过都沿用服务端。只读、空清单或读取失败时不显示。
export function locateUnchecked(host, checklist) {
  if (!host) return;
  const title = host.querySelector('.sd-check-title strong');
  const pending = checklist?.human?.findIndex(h => h.required && checklist.missing?.includes(h.code));
  const row = host.querySelector('#sd-human')?.children[pending];
  const mobile = host.closest('.shot-desk')?.querySelector('.sd-check-jump');
  if (mobile) {
    mobile.textContent = row ? '定位未看 ↓' : '核对 ↓';
    mobile.classList.toggle('primary', !!row);
  }
  if (!title || !row?.querySelector('[data-check]')) return;
  row.classList.add('sc-pending');
  row.tabIndex = -1;
  const jump = document.createElement('button');
  jump.className = 'sc-find';
  jump.type = 'button';
  jump.innerHTML = icon('M6 12h12M12 6v12M4 8V4h4m8 0h4v4m0 8v4h-4M8 20H4v-4') + '<span>定位未看</span>';
  jump.title = '定位首项未看的必看项';
  jump.setAttribute('aria-controls', 'sd-human');
  jump.addEventListener('click', () => {
    row.focus({ preventScroll: true });
    row.scrollIntoView({ block: 'nearest' });
  });
  title.after(jump);
  jump.prepend(title);
  jump.setAttribute('aria-label', title.textContent + '，定位首项未看');
}
