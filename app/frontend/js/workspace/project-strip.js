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

/** 上方已展示当前项目。沿用工作台返回的最近打开顺序，未打开过的项目排在末尾。 */
export function recentProjects(projects, currentId) {
  const recent = projects.filter(p => p.id !== currentId).slice(0, 4);
  if (!recent.length) return '';
  return `<section class="prep-recent"><div class="prep-line"><h2>最近项目</h2>
    <button class="btn sm" data-go="projects">全部项目 →</button></div>
    <div class="prep-strip">${recent.map(p => `<button type="button" data-recent="${p.id}" title="${esc(p.name)}">
      ${projectMark(p)}<span><b>${esc(p.name)}</b>
      <small>${p.episode_count ? '文稿定稿 ' + p.episode_done + ' / ' + p.episode_count + ' 集' : '暂无分集'} · ${p.shot_count} 镜</small></span>
      <span aria-hidden="true">→</span></button>`).join('')}</div></section>`;
}

export function archiveImpact(rows, currentId) {
  return `<ul class="prep-impact">${rows.map(p => `<li>${esc(p.name)} · ${p.episode_count} 集 · ${p.shot_count} 镜 · ${p.asset_count} 项资产
    ${p.id === currentId ? ' · 当前项目将切换' : ''}${p.status === 'archived' ? ' · 已归档' : ''}</li>`).join('')}</ul>`;
}
