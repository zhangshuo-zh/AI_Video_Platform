/** 项目中心和最近项目使用同一份在产、集数与进度字段。 */
import { escapeHtml as esc } from '../util.js';

import { mediaThumb } from '../ui/collection.js';
import { frameUrl } from '../ui/media-stage.js';

export function projectMark(p) {
  const url = frameUrl(p.cover?.path, true);
  return `<span aria-hidden="true" class="prep-mark" data-tone="${p.id % 4}">
    <span>${esc(Array.from(p.name.trim())[0] || '项')}</span>${mediaThumb(url, '')}</span>`;
}

// 从读取列表到图片解码之间原图仍可能被删除。保留首字，避免出现破图。
export function bindProjectArt(root, signal) {
  const finish = img => {
    if (!img.matches?.('.prep-mark img') || !img.complete) return;
    if (!img.naturalWidth) {
      img.remove();
    } else if (img.naturalWidth < img.naturalHeight * 1.45) {
      // 竖版人物图不能按宽横幅居中裁脸。背景沿用同一份已鉴权缩略图。
      const mark = img.parentElement;
      mark.classList.add('pc-portrait');
      mark.style.setProperty('--pc-art', `url("${img.src}")`);
    }
  };
  for (const event of ['load', 'error']) {
    root.addEventListener(event, e => finish(e.target), { capture: true, signal });
  }
  root.querySelectorAll('.prep-mark img').forEach(finish);
}

export function archiveImpact(rows, currentId) {
  return `<ul class="prep-impact">${rows.map(p => `<li>${esc(p.name)} · ${p.episode_count} 集 · ${p.shot_count} 镜 · ${p.asset_count} 项资产
    ${p.id === currentId ? ' · 当前项目将切换' : ''}${p.status === 'archived' ? ' · 已归档' : ''}</li>`).join('')}</ul>`;
}
