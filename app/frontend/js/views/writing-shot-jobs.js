/** 分镜表与故事板共用同一份按镜摘要，展开历史时才读队列页。 */
import { api } from '../api.js';
import { mediaThumb } from '../ui/collection.js';
import { frameUrl } from '../ui/media-url.js';
import { CAPS } from '../enums.js';
import { bindModalDismiss, escapeHtml } from '../util.js';
import { jobTone, publicStatus } from '../validation.js';

export function shotJobStatus(shot, canRead) {
  if (!canRead) return '<span class="chip gray">无权查看作业</span>';
  const summary = shot.job_summary;
  if (summary?.total === 0) return '<span class="chip gray">未提交</span>';
  if (!summary?.latest) return '<span class="chip amber">状态未知</span>';
  const { latest, total, by_capability: groups } = summary;
  const title = Object.entries(groups).map(([kind, row]) =>
    `${CAPS[kind] || kind} ${row.total} 条，最近 #${row.id} ${publicStatus(row.status)}`
  ).join('；');
  return `<span class="chip ${jobTone(latest.status)}" title="${escapeHtml(title)}">${escapeHtml(publicStatus(latest.status))}</span>
    ${shot.source_stale ? '<span class="chip amber" title="请到项目工作台的「本集变更」核对，再决定沿用或返工">源已变</span>' : ''}
    <button type="button" class="btn xs" data-shot-history="${shot.id}" title="查看这镜作业历史"
            aria-label="查看第 ${shot.seq} 镜的 ${total} 条作业历史">${total} 条 · #${latest.id}</button>`;
}

export function shotReference(shot) {
  const first = frameUrl(shot.first_frame_image, true);
  return { url: first || frameUrl(shot.last_frame_image, true), label: first ? '首帧' : '尾帧' };
}

export function shotJobThumbnail(shot, fallbackRef) {
  const preview = shot.job_summary?.preview;
  const title = `第 ${shot.seq} 镜`;
  const src = preview && api.jobArtifactUrl(preview.job_id, preview.index);
  if (src && preview.capability !== 'video') return mediaThumb(src, title);

  // 参考帧与作业产物要明确区分。视频只在点播时挂载，避免整集开几十路解码器。
  const frame = shotReference(shot);
  const cover = frame.url || (fallbackRef ? '/files/' + encodeURI(fallbackRef) + '?thumb=true' : '');
  const label = frame.url ? frame.label + '参考' : '资产参考';
  const poster = cover ? mediaThumb(cover, title + label) + `<span class="lib-frame-label">${label}</span>` : '';
  if (!src) return poster || `<div class="sb-card-empty">${title} · 暂无预览</div>`;
  return `<button type="button" class="lib-play" data-preview-video="${escapeHtml(src)}"
    aria-label="播放${title}的作业样片">${poster}<span class="lib-play-label" role="status">播放样片</span></button>`;
}

export function bindShotPreviews(root) {
  const gallery = root.querySelector('.lib-shots .sb-grid');
  if (!gallery?.querySelector('[data-preview-video]')) return;
  let active;
  function release() {
    if (!active) return;
    const { player, trigger } = active;
    active = null;
    player.pause();
    player.removeAttribute('src');
    player.load();
    player.remove();
    trigger.hidden = false;
  }
  function play(event) {
    const trigger = event.target.closest('[data-preview-video]');
    if (!trigger || trigger.hidden || !gallery.isConnected) return;
    release();
    const player = document.createElement('video');
    player.controls = true;
    player.muted = true;
    player.playsInline = true;
    const label = trigger.querySelector('.lib-play-label');
    label.textContent = '播放样片';
    player.setAttribute('aria-label', trigger.getAttribute('aria-label'));
    active = { player, trigger };
    const fail = () => {
      if (active?.player !== player) return;
      const focused = document.activeElement === player;
      release();
      label.textContent = '加载失败，重试';
      if (focused) trigger.focus({ preventScroll: true });
    };
    player.addEventListener('error', fail, { once: true });
    trigger.hidden = true;
    trigger.after(player);
    player.src = trigger.dataset.previewVideo;
    player.focus({ preventScroll: true });
    player.play().catch(fail);
  }
  const stopHidden = () => {
    if (active?.trigger.closest('[data-sid]')?.hidden) release();
  };
  gallery.addEventListener('shots:filter', stopHidden);
  gallery.addEventListener('click', play);
  return () => {
    gallery.removeEventListener('shots:filter', stopHidden);
    gallery.removeEventListener('click', play);
    release();
  };
}

export const shotJobDialog = `<div class="modal" id="shot-history" hidden aria-labelledby="shot-history-title">
  <div class="modal-box wide">
    <div class="modal-head neutral" id="shot-history-title"></div>
    <div class="modal-body">
      <div class="table-wrap"><table><thead><tr><th>作业</th><th>能力</th><th>状态</th><th>模型</th><th>提交时间</th></tr></thead><tbody></tbody></table></div>
    </div>
    <div class="modal-actions">
      <span role="status" class="t-dim"></span>
      <button type="button" class="btn sm" data-more>加载更早的作业</button>
      <button type="button" class="btn sm" data-close>关闭</button>
    </div>
  </div>
</div>`;

export function bindShotJobHistory(root, episodeId) {
  const modal = root.querySelector('#shot-history');
  if (!modal) return;
  const tbody = modal.querySelector('tbody');
  const more = modal.querySelector('[data-more]');
  const status = modal.querySelector('[role="status"]');
  let request;
  const close = () => {
    request?.abort();
    modal.hidden = true;
  };
  bindModalDismiss(modal, close);
  modal.querySelector('[data-close]').addEventListener('click', close);
  modal.addEventListener('click', (e) => { if (e.target === modal) close(); });

  root.querySelectorAll('[data-shot-history]').forEach((button) => {
    button.addEventListener('click', () => {
      const shotId = Number(button.dataset.shotHistory);
      request?.abort();
      request = new AbortController();
      const { signal } = request;
      let before;
      modal.querySelector('#shot-history-title').textContent = button.getAttribute('aria-label');
      tbody.replaceChildren();
      more.hidden = false;
      modal.hidden = false;
      const loadPage = async () => {
        more.disabled = true;
        status.textContent = '正在读取作业…';
        try {
          const { items, total } = await api.jobs({
            episode_id: episodeId, shot_id: shotId, before_id: before, limit: 20,
          }, { signal });
          if (signal.aborted || !modal.isConnected) return;
          tbody.insertAdjacentHTML('beforeend', items.map((job) =>
            `<tr data-job-id="${job.id}"><td>#${job.id}</td>
              <td>${escapeHtml(job.capability_label)}</td>
              <td><span class="chip ${jobTone(job.status)}">${escapeHtml(job.status_label)}</span></td>
              <td>${escapeHtml(job.model_code)}</td><td>${escapeHtml(job.queued_at)}</td></tr>`
          ).join(''));
          before = items.at(-1)?.id;
          status.textContent = `已显示 ${tbody.rows.length} / ${total} 条`;
          more.hidden = !items.length || tbody.rows.length >= total;
          more.textContent = '加载更早的作业';
        } catch (error) {
          if (signal.aborted || !modal.isConnected) return;
          status.textContent = `历史读取失败，${error.message}`;
          more.textContent = '重试';
        } finally {
          if (!signal.aborted) more.disabled = false;
        }
      };
      more.onclick = loadPage;
      void loadPage();
    });
  });
  return () => request?.abort();
}
