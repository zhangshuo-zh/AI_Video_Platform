/** 单镜预览和目录扫描共用浏览器本地解码。实际编码、时长与画面完整性由服务端复核。 */
import { captureOnSeek, releaseMedia } from './video-frames.js';

export function mediaKind(file) {
  const type = file?.type?.toLowerCase();
  if (type && type !== 'application/octet-stream') {
    if (type === 'video/mp4') return 'video';
    return ['image/png', 'image/jpeg', 'image/webp'].includes(type) ? 'image' : null;
  }
  if (/\.mp4$/i.test(file?.name)) return 'video';
  return /\.(png|jpe?g|webp)$/i.test(file?.name) ? 'image' : null;
}

const cancelled = () => new DOMException('已取消素材预览', 'AbortError');

/** 传入 host 时保留播放器直至取消，否则只提取一张中间帧，立即释放原件。 */
export function previewMedia(file, signal, { host, ready, fail }) {
  if (signal?.aborted) return fail(cancelled());
  const kind = mediaKind(file);
  const video = kind === 'video';
  if (!host && !video) return fail(new Error('请选择 MP4 镜头视频。'));
  if (!kind) return fail(new Error('文件格式不支持，请重新选择。'));
  const limit = video ? 128 : 20;
  if (!file.size) return fail(new Error('文件是空的，请重新选择。'));
  if (file.size > limit * 1024 ** 2) return fail(new Error(`文件过大，最大 ${limit} MiB。`));

  const media = document.createElement(video ? 'video' : 'img');
  let url, stopCapture;
  const timer = setTimeout(() => failed('读取画面超时，请检查文件后重试。'), 15000);
  function release() {
    clearTimeout(timer);
    stopCapture?.();
    signal?.removeEventListener('abort', abort);
    releaseMedia(media);
    if (url) URL.revokeObjectURL(url);
  }
  function abort() {
    release();
    fail(cancelled());
  }
  function failed(message) {
    release();
    fail(new Error(message));
  }
  function loaded() {
    const width = video ? media.videoWidth : media.naturalWidth;
    const height = video ? media.videoHeight : media.naturalHeight;
    if (!width || !height || width * height > 8192 ** 2) return failed('画面尺寸无效或超过 6710 万像素。');
    const duration = video ? media.duration : null;
    if (video && (!Number.isFinite(duration) || duration < 0.1 || duration > 120)) {
      return failed('请选择有画面且时长在 0.1 至 120 秒的 MP4。');
    }
    if (host) {
      clearTimeout(timer);
      ready({ kind, width, height, duration });
      return;
    }
    const unreadable = () => failed('无法读取视频缩略图，请检查文件后重试。');
    stopCapture = captureOnSeek(media, 240, 144, canvas => {
      let thumbnail;
      try { thumbnail = canvas.toDataURL('image/jpeg', 0.82); }
      catch { return unreadable(); }
      release();
      ready({ width, height, duration, thumbnail });
    }, unreadable);
    try { media.currentTime = duration / 2; }
    catch { failed('无法定位视频中间帧，请检查文件后重试。'); }
  }

  signal?.addEventListener('abort', abort, { once: true });
  media.onerror = () => failed(video
    ? '无法预览，请确认文件完整、视频使用 H.264 编码。'
    : '无法预览，请检查图片是否完整。');
  if (video) {
    media.controls = Boolean(host);
    media.muted = !host;
    media.playsInline = true;
    media.preload = 'auto';
    if (host) media.onloadeddata = loaded;
    else media.onloadedmetadata = loaded;
  } else {
    media.alt = '关键帧预览';
    media.onload = loaded;
  }
  host?.replaceChildren(media);
  try {
    url = URL.createObjectURL(file);
    media.src = url;
  } catch { failed('无法打开本地文件，请重新选择。'); }
}

export async function videoThumbnail(file, signal) {
  return new Promise((ready, fail) => previewMedia(file, signal, { ready, fail }));
}
