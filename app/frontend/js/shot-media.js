/** 本地成品只建立一个可审核的镜头版本，仍由原审核入口签字。 */
import { api } from './api.js';
import { bindModalDismiss, escapeHtml } from './util.js';
import { previewMedia } from './media-preview.js';
import { requestKey } from './request-key.js';

export function importedMediaLabel(job) {
  const imported = job?.provider === 'local-import';
  if (!imported && job?.provider !== 'ffmpeg') return '';
  try {
    const { filename, segment } = JSON.parse(job.params);
    if (segment) return `局部返工 · #${segment.source_job_id} · 第 ${segment.start_frame + 1}–${segment.end_frame} 帧`;
    if (!imported) return '';
    return filename ? `本地导入 · ${filename}` : '本地导入';
  } catch { return imported ? '本地导入' : ''; }
}

export function shotMediaDialog(setting) {
  return `<div id="sw-media-modal" class="modal" hidden>
    <div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="sw-media-title">
      <div class="modal-head neutral" id="sw-media-title">导入素材 · 第 ${setting.seq} 镜</div>
      <div class="modal-body">
        <p class="modal-meta">${escapeHtml(setting.summary)}</p>
        <label class="sw-media-chooser">
          <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
            <path d="M10 13V3m0 0 4 4m-4-4L6 7M3 13v3a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-3"/>
          </svg>
          <span>选择文件或拖到此处</span>
          <input id="sw-media-file" aria-label="选择关键帧或镜头视频" type="file"
            accept="image/png,image/jpeg,image/webp,video/mp4">
        </label>
        <p class="hint">关键帧 PNG、JPEG、WebP，最大 20 MiB。镜头视频 MP4（H.264），最大 128 MiB，0.1 至 120 秒。</p>
        <div id="sw-media-preview"></div>
        <p id="sw-media-info" role="status" class="hint"></p>
        <p class="hint" id="sw-media-audio" hidden>成片可保留原声并跟随剪点。自动模式会将已有独立对白的镜头原声静音。</p>
        <p class="modal-err" id="sw-media-error" role="alert"></p>
        <p class="hint">新增一个待审版本，保留旧版和签字。导入不会调用模型或产生费用。</p>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-close>取消</button>
        <button type="button" class="btn primary" id="sw-media-submit" disabled>导入并送审</button>
      </div>
    </div>
  </div>`;
}

export function bindShotMedia(root, d, signal, selectVersion) {
  const modal = root.querySelector('#sw-media-modal');
  if (!modal) return;
  const input = modal.querySelector('#sw-media-file');
  const preview = modal.querySelector('#sw-media-preview');
  const info = modal.querySelector('#sw-media-info');
  const audioHint = modal.querySelector('#sw-media-audio');
  const chooser = modal.querySelector('.sw-media-chooser span');
  const error = modal.querySelector('#sw-media-error');
  const submit = modal.querySelector('#sw-media-submit');
  const cancel = modal.querySelector('[data-close]');
  let controller, file, key, busy = false;

  function clear() {
    controller?.abort();
    controller = file = key = null;
    info.textContent = error.textContent = '';
    chooser.textContent = '选择文件或拖到此处';
    audioHint.hidden = true;
    submit.disabled = true;
  }
  function close() {
    if (busy) return;
    clear();
    input.value = '';
    modal.hidden = true;
  }
  signal.addEventListener('abort', clear, { once: true });
  root.querySelector('#sw-import-media').onclick = () => {
    root.querySelectorAll('video').forEach(player => player.pause());
    modal.hidden = false;
  };
  bindModalDismiss(modal, close);
  cancel.onclick = close;

  function choose(files) {
    if (busy || signal.aborted) return;
    clear();
    if (!files.length) return;
    if (files.length !== 1) {
      error.textContent = '一次只能导入一个版本，请选择一张图或一段视频。';
      return;
    }
    const item = files[0];
    controller = new AbortController();
    info.textContent = '正在读取画面…';
    previewMedia(item, controller.signal, {
      host: preview,
      ready({ kind, width, height, duration }) {
        const video = kind === 'video';
        const time = video ? ` · ${duration.toFixed(2)} 秒（分镜 ${d.setting.duration} 秒）` : '';
        info.textContent = `${item.name} · ${video ? '镜头视频' : '关键帧'} · ${width} × ${height}${time}`;
        audioHint.hidden = !video;
        chooser.textContent = '更换文件或重新拖入';
        file = item;
        key = requestKey('shot-media');
        submit.disabled = false;
      },
      fail(err) {
        if (err.name === 'AbortError') return;
        clear();
        error.textContent = err.message;
      },
    });
  }
  input.onchange = () => {
    choose(input.files);
    input.value = '';  // 允许修正原文件后原名重选。
  };
  modal.ondragover = event => { event.preventDefault(); };
  modal.ondrop = event => { event.preventDefault(); choose(event.dataTransfer.files); };

  submit.onclick = async () => {
    if (!file || busy) return;
    busy = input.disabled = cancel.disabled = submit.disabled = true;
    submit.textContent = '正在校验并导入…';
    error.textContent = '';
    try {
      const result = await api.importShotMedia(d.shot_id, d.setting.revision, file, key);
      if (signal.aborted || !modal.isConnected) return;
      clear();
      modal.hidden = true;
      selectVersion(result.job_id);
    } catch (e) {
      if (!signal.aborted && modal.isConnected) error.textContent = e.message;
    } finally {
      busy = input.disabled = cancel.disabled = false;
      submit.disabled = !file;
      submit.textContent = '导入并送审';
    }
  };
}
