// object-fit:contain 以媒体本身的边缘为准，黑边不算入坐标。
export function pictureBox(media) {
  const w = media.videoWidth || media.naturalWidth;
  const h = media.videoHeight || media.naturalHeight;
  const box = media.getBoundingClientRect();
  if (!w || !h || !box.width || !box.height) return null;
  const ratio = Math.min(box.width / w, box.height / h);
  const width = w * ratio, height = h * ratio;
  return { left: box.left + (box.width - width) / 2, top: box.top + (box.height - height) / 2, width, height };
}

/** 目录缩略图和跨镜检查共用画布。只缩小，不放大，不修改播放中的元素。 */
export function frameCanvas(media, maxWidth, maxHeight) {
  const width = media.videoWidth || media.naturalWidth;
  const height = media.videoHeight || media.naturalHeight;
  if (!width || !height || width * height > 8192 ** 2) throw new Error('无法读取画面尺寸。');
  const scale = Math.min(1, maxWidth / width, maxHeight / height);
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext('2d', { alpha: Boolean(media.videoWidth) }).drawImage(media, 0, 0, canvas.width, canvas.height);
  return canvas;
}

/** 先断开事件再撤下源，避免 load() 触发的事件回写已关闭的预览。 */
export function releaseMedia(media) {
  media.onload = media.onloadedmetadata = media.onloadeddata = media.onseeked = media.onerror = null;
  media.pause?.();
  media.removeAttribute('src');
  media.load?.();
  media.remove();
}

function pixels(canvas) {
  return canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
}

/** seeked 后解码器仍可能暂时没有可画的帧。仅重画同一个暂停位置，不向前后借帧。 */
export function captureOnSeek(media, width, height, ready, failed) {
  const delays = [16, 32, 64, 128, 256];
  let stopped = false, timer, retries = 0, black;
  function draw() {
    if (stopped) return;
    if (!media.seeking && media.readyState >= media.HAVE_CURRENT_DATA) {
      let canvas, data;
      try {
        canvas = frameCanvas(media, width, height);
        data = pixels(canvas);
      } catch (e) {
        if (e.name !== 'InvalidStateError') return failed();
      }
      if (data) {
        // 新画布的透明底能区分未绘制与不透明黑场。保留黑场，给暂时画黑的解码器留出恢复时间。
        let painted = false;
        for (let i = 0; i < data.length; i += 4) {
          if (!data[i + 3]) continue;
          painted = true;
          if (data[i] || data[i + 1] || data[i + 2]) return ready(canvas, data);
        }
        if (painted) {
          if (black && retries >= 3) return ready(canvas, data);
          black = { canvas, data };
        }
      }
    }
    // 暂停的离屏视频不一定再送新帧。重试仍受调用方的总超时和取消信号约束。
    if (retries === delays.length) return black ? ready(black.canvas, black.data) : failed();
    timer = setTimeout(draw, delays[retries++]);
  }
  media.onseeked = () => {
    media.onseeked = null;
    draw();
  };
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

function meanLuma(data) {
  // 全帧按 Rec.709 加权。只反映明暗，不能判定场景、角色或道具一致。
  let sum = 0;
  for (let i = 0; i < data.length; i += 4) {
    sum += 0.2126 * data[i] + 0.7152 * data[i + 1] + 0.0722 * data[i + 2];
  }
  return Math.round(sum / (data.length / 4));
}

function sampleFrame(url, video, { signal, startMs = 0, endMs = 0, position = 0.5, atMs }) {
  return new Promise((resolve, reject) => {
    const cancelled = () => new DOMException('已取消画面读取', 'AbortError');
    if (signal?.aborted) return reject(cancelled());
    let source;
    try { source = url && new URL(url, location.href); } catch { /* 统一拒绝无效地址 */ }
    if (!source || source.origin !== location.origin || !['http:', 'https:', 'blob:'].includes(source.protocol)) {
      return reject(new Error('仅支持本站的画面地址。'));
    }
    if (video && (![startMs, endMs, position].every(Number.isFinite) || position < 0 || position > 1 ||
        startMs < 0 || (endMs !== 0 && endMs <= startMs))) {
      return reject(new Error('剪辑区间或取帧位置无效。'));
    }

    const media = document.createElement(video ? 'video' : 'img');
    let durationMs = 0, timeMs = 0, stopCapture;
    const timer = setTimeout(() => fail(new Error('读取画面超时，请重试。')), 15000);
    function clear() {
      clearTimeout(timer);
      stopCapture?.();
      signal?.removeEventListener('abort', abort);
      releaseMedia(media);
    }
    function fail(error) {
      clear();
      reject(error);
    }
    function abort() { fail(cancelled()); }
    function unreadable() { fail(new Error('无法提取该画面，请核对素材。')); }
    function capture(canvas, data) {
      try {
        const luma = meanLuma(data);
        const thumbnail = canvas.toDataURL('image/jpeg', 0.9);
        clear();
        resolve({ thumbnail, timeMs, durationMs, luma });
      } catch { unreadable(); }
    }
    signal?.addEventListener('abort', abort, { once: true });
    media.onerror = () => fail(new Error('无法读取画面，素材可能已失效。'));
    if (video) {
      media.muted = true;
      media.playsInline = true;
      media.preload = 'metadata';
      media.onloadedmetadata = () => {
        durationMs = Math.round(media.duration * 1000);
        const end = endMs || durationMs;
        if (!Number.isFinite(durationMs) || startMs >= end || end > durationMs) {
          return fail(new Error('剪辑区间超出视频时长。'));
        }
        // 避开切点两侧的取整误差，短片段最多向内移四分之一。
        const span = end - startMs;
        const pad = Math.min(80, span / 4);
        if (atMs != null && (!Number.isFinite(atMs) || atMs < startMs || atMs >= end)) {
          return fail(new Error('取帧时间已超出范围。'));
        }
        timeMs = atMs ?? Math.min(end - pad, Math.max(startMs + pad, startMs + span * position));
        stopCapture = captureOnSeek(media, 720, 420, capture, unreadable);
        try { media.currentTime = timeMs / 1000; }
        catch { fail(new Error('无法定位剪辑区间。')); }
      };
    } else media.onload = () => {
      try {
        const canvas = frameCanvas(media, 720, 420);
        capture(canvas, pixels(canvas));
      } catch { unreadable(); }
    };
    try { media.src = source.href; }
    catch { fail(new Error('无法打开画面地址。')); }
  });
}

/** 起止均为媒体绝对毫秒，endMs=0 表示到片尾；position 相对本次选取区间。 */
export function sampleVideoFrame(url, options = {}) {
  return sampleFrame(url, true, options);
}

export function sampleImageFrame(url, options = {}) {
  return sampleFrame(url, false, options);
}
