/** 分镜表与故事板共用同一份按镜摘要，展开历史时才读队列页。 */
import { api } from '../api.js';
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

export function shotJobThumbnail(shot, fallbackRef) {
  const preview = shot.job_summary?.preview;
  if (preview) {
    const src = api.jobArtifactUrl(preview.job_id, preview.index);
    return preview.capability === 'video'
      ? `<video preload="metadata" src="${src}" aria-label="第 ${shot.seq} 镜"></video>`
      : `<img src="${src}" loading="lazy" alt="第 ${shot.seq} 镜">`;
  }
  if (fallbackRef) return `<img src="/files/${encodeURI(fallbackRef)}" loading="lazy" alt="第 ${shot.seq} 镜参考图">`;
  return `<div class="sb-card-empty">第 ${shot.seq} 镜 · 暂无预览</div>`;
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
