/** 两个作业抽屉共用。清单下标是下载地址的一部分，缺件也占位。 */
import { api } from './api.js';
import { escapeHtml, fmtBytes } from './util.js';

export async function readJobArtifacts(id, options) {
  try {
    const data = await api.jobArtifacts(id, options);
    const items = Array.isArray(data) ? data : data?.items;
    if (!Array.isArray(items) || items.some(a => typeof a?.path !== 'string' || typeof a.exists !== 'boolean')) {
      throw new Error('产物清单格式异常');
    }
    return { items };
  } catch (err) {
    return { error: err?.message || '请求失败' };
  }
}

export function artifactKind(path) {
  const ext = path.split('.').pop().toLowerCase();
  if (/^(mp4|webm|mov|m4v)$/.test(ext)) return 'video';
  if (/^(png|jpg|jpeg|webp|gif|avif)$/.test(ext)) return 'image';
  if (/^(mp3|wav|m4a|flac|ogg|aac|opus)$/.test(ext)) return 'audio';
  return 'file';
}

function artifactItem(id, item, index) {
  const name = escapeHtml(item.path.split('/').pop() || item.path);
  if (!item.exists) {
    return `<div class="artifact-item"><span class="artifact"><span>${name}</span><i>文件已清理或丢失</i></span></div>`;
  }
  const url = escapeHtml(api.jobArtifactUrl(id, index));
  const kind = artifactKind(item.path);
  let preview = '';
  if (kind === 'video') {
    preview = `<video class="artifact-video" controls preload="metadata" src="${url}"></video>`;
  } else if (kind === 'image') {
    preview = `<img class="artifact-image" src="${url}" alt="${name}" loading="lazy">`;
  } else if (kind === 'audio') {
    preview = `<audio class="artifact-audio" controls preload="metadata" src="${url}"></audio>`;
  }
  return `<div class="artifact-item">
    <a class="artifact" href="${url}" target="_blank" rel="noopener">
      <span>${name}</span><i>${fmtBytes(item.size)}</i>
    </a>${preview}
  </div>`;
}

export function artifactSection(id, { items, error }) {
  const body = error
    ? `<div role="status"><p class="bar bad">产物读取失败：${escapeHtml(error)}</p>
        <button type="button" class="btn" data-artifacts-retry>重试读取产物</button></div>`
    : items.map((a, i) => artifactItem(id, a, i)).join('') || '<p class="hint">还没有产物。</p>';
  return `<section data-artifacts="${id}">
    <h3 class="drawer-h">产物${error ? '' : '（' + items.length + '）'}</h3>
    <div class="artifact-list">${body}</div></section>`;
}

export function bindArtifactRetry(host, currentId) {
  host?.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-artifacts-retry]');
    if (!button) return;
    const section = button.closest('[data-artifacts]');
    const id = Number(section.dataset.artifacts);
    button.disabled = true;
    button.textContent = '正在读取…';
    const result = await readJobArtifacts(id);
    if (section.isConnected && id === currentId()) section.outerHTML = artifactSection(id, result);
  });
}
