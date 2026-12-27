import { api } from '../api.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { canVisit } from '../router.js';
import { escapeHtml as esc, duration } from '../util.js';
import { artifactKind, readJobArtifacts } from '../job-artifacts.js';
import { seekMedia } from '../media-playback.js';
import { localPosition } from './preparation.js';
import { jobCostCell } from '../job-money.js';
import { reusableParams } from '../episode-work.js';
import { RUNNING_STATUS } from '../job-alerts.js';
import { statusChip } from '../views/generate-job-display.js';
import { artifactPreview, showArtifactComparison } from '../ui/artifact-comparison.js';

export const inFlight = 'queued,' + RUNNING_STATUS;
const scopes = [['','全部'], [inFlight,'排队与执行'], ['recovery-failed','当前失败'],
  ['needs_attention','待核对'], ['succeeded','已完成'], ['recovery-history','历史失败']];

export function jobLocation(j) {
  const part = (id, seq, unit) => id ? seq == null ? `${unit} ID ${id}` : `第 ${seq} ${unit}` : '';
  return [part(j.episode_id,j.episode_seq,'集'),part(j.shot_id,j.shot_seq,'镜')].filter(Boolean).join(' · ');
}

export function queueTabs() {
  return `<nav class="wr-tabs gd-tabs" aria-label="生成队列">${scopes.map(([k,name]) =>
    `<button type="button" data-queue-scope="${k}">${name}</button>`).join('')}</nav>`;
}

const describe = j => `#${j.id} · ${esc(jobLocation(j) || '独立作业')}<small>${esc(j.model_code)} · ${duration(j.elapsed_ms)}</small>${jobCostCell(j)}`;

// 只使用同一份回执中的文件与版本。无审核权限时，用已有的只读镜头接口。
async function inspectFiles(row, opts) {
  if (row.shot_id && row.status === 'succeeded' && ['image','video'].includes(row.capability) && canVisit('shot')) {
    try {
      const review = store.can('review:read');
      const result = review ? await api.jobReview(row.id, opts) : await api.shotWorkbench(row.shot_id, row.id, opts);
      if (result.project_id === row.project_id && result.episode_id === row.episode_id && result.shot_id === row.shot_id) {
        const job = review ? result : [...result.videos.jobs, ...result.keyframes.jobs].find(item => item.job_id === row.id);
        const version = review ? job.base_version : job?.artifact_version;
        if (job?.job_id === row.id && job.capability === row.capability && version && Array.isArray(job.artifacts)) {
          return { items: job.artifacts, version };
        }
      }
    } catch (err) {
      if (opts.signal.aborted) throw err;
    }
  }
  return readJobArtifacts(row.id, opts);
}

export function bindGenerationDesk(root, signal, { openDrawer, openJobModal, projectName }) {
  const aside = root.querySelector('[data-job-inspector]');
  if (!aside) return;
  const status = root.querySelector('#gen-status');
  const position = localPosition('generationDesk');
  let resume = position.resume;
  delete position.resume;
  const tabs = root.querySelector('.gd-tabs');
  tabs.onclick = e => {
    const btn = e.target.closest('[data-queue-scope]');
    if (!btn) return;
    status.value = btn.dataset.queueScope;
    status.dispatchEvent(new Event('change', { bubbles:true }));
  };
  let rows = [], current, pinned, request, scope, last;
  const clear = () => { request?.abort(); pinned = current = last = null; aside.replaceChildren(); };
  signal.addEventListener('abort', clear, { once:true });

  function paint() {
    const { job:j, items, error, index } = current;
    const files = items.map((f,i) => ({...f,i})).filter(f => f.exists);
    const usable = j.status === 'succeeded' && j.project_id && index >= 0;
    const pair = usable && pinned && pinned.job.project_id === j.project_id && pinned.job.capability === j.capability
      && (pinned.job.id !== j.id || pinned.index !== index);
    const project = store.projects.find(p => p.id === j.project_id && p.status !== 'archived');
    const selected = selectedMedia();
    const unverified = selected && !selected.artifact_version;
    const other = pinned && pinned.job.id !== j.id;
    aside.innerHTML = `<header><strong>作业 #${j.id}</strong>${statusChip(j.status,j.status_label)}</header>
      <div class="gd-sub">${esc([projectName(j.project_id),jobLocation(j)].filter(Boolean).join(' · '))}</div>
      ${files.length ? `<div class="ac-media">${artifactPreview(current)}</div>
        ${files.length > 1 ? `<select class="ctl" aria-label="切换产物" data-gd-artifact>${files.map(f =>
          `<option value="${f.i}" ${f.i === index ? 'selected' : ''}>${esc(f.path.split('/').pop())}</option>`).join('')}</select>` : ''}`
        : error ? '<button class="btn sm" data-gd-reload>产物读取失败 · 重试</button>'
        : `<p class="gd-notice">${esc(j.status === 'needs_attention' ? '先核对原单，避免重复扣费。' : j.error_message || (items.length ? '文件已清理或丢失' : '暂未生成产物'))}</p>`}
      ${usable || pinned ? `<div class="gd-actions">
        ${pinned ? `<button class="btn sm" data-gd-clear>取消基准 #${pinned.job.id}</button>` : ''}
        ${pair ? `<button class="btn primary sm" data-gd-compare>对比 A / B</button>`
          : usable && !pinned ? '<button class="btn sm" data-gd-pin>设为对比基准 A</button>' : ''}
        ${pinned && !pair ? `<small>${other ? '仅可比较同项目、同能力的有效结果。' : '从队列选另一条结果，或切换产物。'}</small>` : ''}
      </div>` : ''}
      <dl><dt>模型</dt><dd>${esc(j.provider_code)} / ${esc(j.model_code)}</dd>
        <dt>耗时</dt><dd>${duration(j.elapsed_ms)}</dd><dt>费用</dt><dd>${jobCostCell(j)}</dd></dl>
      <details open><summary>提示词</summary><p>${esc(j.prompt_snapshot || '无提示词')}</p></details>
      <details><summary>参数快照</summary><pre>${esc(JSON.stringify(j.params || {},null,2))}</pre></details>
      <div class="gd-actions"><button class="btn sm" data-gd-detail>作业详情</button>
        ${project && j.shot_id && canVisit('shot') ? unverified
          ? '<span class="gd-notice">暂时无法核对产物版本。</span><button class="btn sm" data-gd-reload>重读后再回镜头</button>'
          : `<button class="btn sm" data-gd-shot>回到镜头${files.length > 1 && selected ? ' · 第 ' + (index + 1) + ' 件' : ''} ↗</button>` : ''}
        ${project && store.can('job:submit') && j.status === 'succeeded' && j.provider_code !== 'local-import'
          ? '<button class="btn sm primary" data-gd-copy>复用参数</button>' : ''}</div>`;
  }
  function selectedMedia() {
    const { job, items, index, version } = current;
    const file = items[index];
    if (job.status !== 'succeeded' || !['image','video'].includes(job.capability)
        || !file?.exists || file.size <= 0 || artifactKind(file.path) !== job.capability) return null;
    return { job_id:job.id, media_kind:job.capability, artifact_index:index, artifact_version:version,
      path:file.path, bytes:file.size };
  }
  aside.onchange = e => {
    if (e.target.matches('[data-gd-artifact]')) { current.index = Number(e.target.value); paint(); }
  };
  aside.onclick = e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.hasAttribute('data-gd-reload')) { last = null; inspect(Number(aside.dataset.id)); return; }
    const j = current.job;
    if (btn.hasAttribute('data-gd-pin')) { pinned = { ...current }; paint(); }
    if (btn.hasAttribute('data-gd-clear')) { pinned = null; paint(); }
    if (btn.hasAttribute('data-gd-compare')) {
      aside.querySelectorAll('video,audio').forEach(c => c.pause());
      showArtifactComparison(root, signal, pinned, current, describe);
    }
    if (btn.hasAttribute('data-gd-detail')) openDrawer(j.id);
    if (btn.hasAttribute('data-gd-shot')) {
      const media = selectedMedia();
      if (media && !media.artifact_version) return;
      gotoEntry({ module:'shot', switchProject:true, project_id:j.project_id, episode_id:j.episode_id,
        shot_id:j.shot_id, job_id:j.id, sourceMedia:media,
        generationOrigin:{ projectId:j.project_id, episodeId:j.episode_id, shotId:j.shot_id, jobId:j.id,
          media, time:aside.querySelector('.ac-media video')?.currentTime } });
    }
    if (btn.hasAttribute('data-gd-copy')) {
      const params = reusableParams(j.params);
      openJobModal({ projectId:j.project_id, episodeId:j.episode_id, shotId:j.shot_id, capability:j.capability,
        prompt:j.prompt_snapshot, params, template:{ ...j, params }, copied:j.id });
    }
  };

  async function inspect(id, previous) {
    const row = rows.find(r => r.id === id);
    if (!row) return;
    aside.dataset.id = id;
    root.querySelectorAll('[data-inspect-job]').forEach(b => {
      const selected = Number(b.dataset.inspectJob) === id;
      b.setAttribute('aria-pressed', selected);
      b.closest('tr').classList.toggle('gd-current', selected);
    });
    const key = JSON.stringify([id,row.status,row.actual_cost_micros,row.billable_status,row.error_message]);
    if (key === last) return;
    last = key;
    request?.abort();
    request = new AbortController();
    const opts = { signal:request.signal };
    current = null;
    aside.textContent = `正在读取作业 #${id}…`;
    try {
      const [job, result] = await Promise.all([api.job(id,opts), inspectFiles(row,opts)]);
      if (opts.signal.aborted || signal.aborted) return;
      const items = result.items || [];
      let index = items.findIndex(i => i.exists && artifactKind(i.path) !== 'file');
      if (index < 0) index = items.findIndex(i => i.exists);
      const media = previous?.media;
      if (media) {
        index = media.artifact_index;
        const item = items[index];
        if (job.project_id !== previous.projectId || job.episode_id !== previous.episodeId || job.shot_id !== previous.shotId
            || !item?.exists || (media.path != null && item.path !== media.path)
            || (media.bytes != null && item.size !== media.bytes) || result.version !== media.artifact_version) {
          aside.innerHTML = '<p role="alert">原产物已变化或暂时不可读，未切换到其他文件。</p><button class="btn sm" data-gd-reload>重新读取本作业</button>';
          return;
        }
      }
      current = { job, items, index, version:result.version, error:result.error };
      paint();
      if (previous) {
        seekMedia(aside.querySelector('.ac-media video'), previous.time, signal);
        aside.querySelector('[data-gd-shot]')?.focus();
      }
    } catch {
      if (!opts.signal.aborted) aside.innerHTML = '<button class="btn" data-gd-reload>详情读取失败 · 重试</button>';
    }
  }
  return { inspect, sync(list, state) {
    if (scope !== state.projectId) { clear(); scope = state.projectId; }
    rows = list;
    tabs.querySelectorAll('button').forEach(btn => {
      if (btn.dataset.queueScope === state.status) btn.setAttribute('aria-current','page');
      else btn.removeAttribute('aria-current');
    });
    if (resume && !state.error) {
      const previous = resume;
      resume = null;
      if (rows.some(row => row.id === previous.jobId)) {
        inspect(previous.jobId, previous);
        return;
      }
      openDrawer(previous.jobId);
    }
    if (!rows.length) {
      request?.abort(); current = last = null;
      aside.textContent = '当前筛选下没有可查看的作业。';
    } else inspect(rows.find(r => r.id === Number(aside.dataset.id))?.id ?? rows[0].id);
  }};
}
