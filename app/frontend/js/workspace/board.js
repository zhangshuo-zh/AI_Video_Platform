import { mediaThumb, modeSwitch, bindModes, observeSearch } from '../ui/collection.js';
import { api } from '../api.js';
import { escapeHtml as esc } from '../util.js';
import { frameUrl } from '../ui/media-stage.js';

const seq = row => String(row.seq).padStart(2, '0');
export function thumbnail(row) {
  const preview = row.job_summary?.preview;
  const url = frameUrl(row.first_frame_image || row.last_frame_image, true);
  if (url) return mediaThumb(url, '');
  if (preview?.capability === 'image') return mediaThumb(api.jobArtifactUrl(preview.job_id, preview.index), '');
  // 列表不同时解码整集视频。
  return `<span class="ws-placeholder">${preview ? '视频' : '分镜'} ${seq(row)}</span>`;
}

// 镜头墙和创作中心从同一批分镜摘要提供候选信息，此处不请求视频。
export function indexShots(board, rows) {
  board.frames = new Map(rows.map(row => [row.id, row.first_frame_image || row.last_frame_image]));
  board.previews = new Map(rows.filter(row => !row.source_stale && row.job_summary?.preview?.capability === 'video')
    .map(row => [row.id, row.job_summary.preview]));
}

export function boardHtml(rows, board) {
  const current = rows.find(row => row.id === board.selected);
  return `<div class="ws-board">
    <div class="ws-toolbar">
      <label>查找分镜 <input type="search" placeholder="镜号、画面或运镜" data-query value="${esc(board.query)}"></label>
      <span data-count role="status"></span>
      <button type="button" data-clear>清除筛选</button>
      <span class="ws-grow"></span>
      ${modeSwitch(!!board.list, '分镜')}
    </div>
    <div class="ws-scroll">
      <div class="ws-grid">${rows.map(row => `<button type="button" class="ws-card" data-shot="${row.id}"
        aria-label="打开第 ${row.seq} 镜 · ${esc(row.summary)}" ${current === row ? 'aria-current="true"' : ''}>
        <span class="ws-thumb">${thumbnail(row)}<b>${seq(row)}</b><small>${row.duration.toFixed(2)} s</small></span>
        <span class="ws-caption"><strong>${esc(row.summary || '未填写画面')}</strong>
          <span>${esc([row.shot_size, row.camera_move, frameUrl(row.first_frame_image || row.last_frame_image) && '参考帧'].filter(Boolean).join(' · ') || '待补设定')}</span></span>
        <span class="ws-tag" data-ready="${!!row.job_summary?.preview && !row.source_stale}">${row.source_stale ? '源已变' : row.job_summary?.preview ? '有产物' : row.first_frame_image || row.last_frame_image ? '有参考' : '分镜'}</span>
      </button>`).join('')}</div>
      <div class="ws-empty" hidden>没有符合条件的镜头，请清除筛选或返回分镜脚本。</div>
    </div>
  </div>`;
}

export function mountBoard(host, rows, board, signal) {
  const q = s => host.querySelector(s);
  const search = q('[data-query]');
  const scroller = q('.ws-scroll');
  const cards = [...host.querySelectorAll('[data-shot]')];
  const filter = () => {
    board.query = search.value;
    const term = board.query.trim().toLowerCase();
    let count = 0;
    rows.forEach((r, i) => {
      cards[i].hidden = ![seq(r), r.summary, r.shot_size, r.camera_move, r.prompt].join(' ').toLowerCase().includes(term);
      if (!cards[i].hidden) count++;
    });
    q('[data-count]').textContent = `${count} / ${rows.length} 镜`;
    q('.ws-empty').hidden = count > 0;
  };
  bindModes(host, !!board.list, list => {
    board.list = list;
    q('.ws-grid').classList.toggle('ws-list', list);
  });
  const update = observeSearch(search, filter);
  q('[data-clear]').onclick = () => { search.value = ''; update({}); search.focus(); };
  filter();
  scroller.scrollTop = board.scroll;
  const selected = q('[aria-current="true"]');
  if (board.selected && !selected) {
    q('[data-count]').textContent += ' · 原镜头已移除';
    search.focus({ preventScroll: true });
  } else if (selected && !selected.hidden && board.focus) selected.focus({ preventScroll: true });
  signal.addEventListener('abort', () => { board.scroll = scroller.scrollTop; }, { once: true });
}
