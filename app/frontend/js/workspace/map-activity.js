/** 制作记录是提交历史，保留重试前的原单。不会把旧失败计入紧急异常。 */
import { api } from '../api.js';
import { projectLabel } from '../project-label.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { statusChip } from '../views/generate-job-display.js';
import { jobLocation } from './generation-desk.js';
import { localPosition } from './preparation.js';

const limit = 20;
const pad = n => String(n).padStart(2, '0');
// 作业入队时间是服务端本地墙钟，直接比对显示的日历日期，避免 UTC 截日。
export function calendarDay(now) {
  return [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join('-');
}

export function recentActivity(day) {
  return `<section class="card map-history" data-map-day="${day}" tabindex="-1">
    <div class="prep-line"><h2>最近制作记录</h2>
      <button class="btn sm" data-map-today aria-pressed="false">今日提交</button>
      <button class="btn sm" data-go="generate">生成中心 ↗</button></div>
    <div class="map-records" aria-live="polite"></div>
    <small>按提交顺序 · 最近 ${limit} 单中的在产项目，含历史重试</small>
  </section>`;
}

function record(job, project, day) {
  const entry = { module: 'generate', job_id: job.id, project_id: project.id,
    switchProject: true, projectJobs: true, episode_id: job.episode_id };
  const at = job.queued_at || '';
  const date = at.slice(0, 10);
  const time = date === day ? at.slice(11, 16) : date.slice(5).replace('-', '/');
  const location = jobLocation(job);
  const name = projectLabel(project, store.projects);
  const title = [name, location, job.capability_label, '#' + job.id, at].filter(Boolean).join(' · ');
  const state = job.superseded_by_job_id
    ? `<span class="chip gray" title="后续作业 #${job.superseded_by_job_id}">已重试</span>`
    : statusChip(job.status, job.status_label);
  return `<button type="button" data-map-job="${job.id}" data-map-link="${esc(JSON.stringify(entry))}" title="${esc(title)}">
    <time title="${esc(at)}">${esc(time || '—')}</time>
    <span class="map-record-project"><b>${esc(name)}</b>${location ? ' · ' + esc(location) : ''}</span>
    <span class="map-record-id">${esc(job.capability_label)} <b>#${job.id}</b></span>${state}
  </button>`;
}

export function bindActivity(root, projects, signal, active) {
  const panel = root.querySelector('.map-history');
  if (!panel) return;
  const day = panel.dataset.mapDay;
  const toggle = panel.querySelector('[data-map-today]');
  const list = panel.querySelector('.map-records');
  const saved = localPosition('module-map');
  toggle.setAttribute('aria-pressed', String(!!saved.today));
  const byId = new Map(projects.map(p => [p.id, p]));
  let jobs = [];
  function paint() {
    const today = toggle.getAttribute('aria-pressed') === 'true';
    const visible = today ? jobs.filter(j => j.queued_at?.slice(0, 10) === day) : jobs;
    list.innerHTML = visible.length ? visible.map(j => record(j, byId.get(j.project_id), day)).join('')
      : `<p class="map-empty">最近 ${limit} 单中没有${today ? '今天提交的' : ''}在产项目记录</p>`;
    list.scrollTop = 0;
  }
  toggle.onclick = () => {
    saved.today = !saved.today;
    toggle.setAttribute('aria-pressed', String(saved.today));
    paint();
  };
  async function load() {
    toggle.disabled = true;
    list.innerHTML = '<p class="map-empty">正在读取制作记录…</p>';
    try {
      const { items } = await api.jobs({ limit }, { signal });
      if (!active()) return;
      jobs = items.filter(j => byId.has(j.project_id));
      toggle.disabled = false;
      paint();
    } catch {
      if (!active()) return;
      list.innerHTML = '<p class="map-empty">制作记录未读取 <button class="btn sm" data-map-retry-jobs>重试</button></p>';
      list.querySelector('button').onclick = load;
    }
  }
  return load();
}
