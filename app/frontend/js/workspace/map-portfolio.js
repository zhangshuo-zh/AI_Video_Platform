/** 一行一个在产项目。目标版签字按集数汇总，文稿定稿和镜头完成度不能混进分子。 */
import { projectLabel } from '../project-label.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { projectMark } from './project-strip.js';
import { issues, readProjectCards } from './project-cards.js';
import { fraction, progressTrack } from './stage-progress.js';

const stage = (pid, param) => esc(JSON.stringify({ module: 'production', project_id: pid, switchProject: true, param }));

export function portfolio(projects, current) {
  if (!projects.length) return '';
  return `<section class="card prep-recent map-portfolio" tabindex="-1">
    <div class="prep-line"><h2>跨项目进度</h2>
      <button type="button" class="btn sm" data-map-missing hidden></button>
      <button type="button" class="btn sm" data-go="projects">项目中心 ↗</button></div>
    <div class="map-slate">${projects.map(p => {
      const here = p.id === current;
      const title = `${projectLabel(p, store.projects)} · 文稿定稿 ${p.episode_done} / ${p.episode_count} 集 · ${p.shot_count} 镜 · 打开工作台`;
      return `<div data-map-row="${p.id}">
        <button class="map-name" ${here ? `data-map-link="${stage(p.id, 'all')}"` : `data-recent="${p.id}"`} title="${esc(title)}">
          ${projectMark(p)}<b>${esc(projectLabel(p, store.projects))}</b>${here ? '<small>当前</small>' : ''}</button>
        <div class="map-cell"><small>正在读取进度…</small></div></div>`;
    }).join('')}</div>
    <small data-map-totals role="status">按最近打开排列 · 正在核对各项目签字</small>
  </section>`;
}

function details(p, card) {
  const delivery = { done: card.delivered, total: card.episodes };
  const kind = p.delivery_mode === 'animatic' ? '故事板' : '成片';
  const issue = issues[card.focus] && card.issues?.[card.focus] > 0 ? issues[card.focus] : '';
  const done = card.episodes && card.delivered === card.episodes;
  const label = issue || (done ? '全部已签' : card.label);
  const verb = { compose: '合成', deliver: '已签', video: '可用', audio: '就绪', parse: '处置', assets: '就绪' };
  const prefix = issue && card.total ? verb[card.focus] + ' ' : '';
  const progress = card.focus && !done ? prefix + fraction(card, card.focus) : '';
  return `<button class="map-delivered" data-map-link="${stage(p.id, 'deliver')}" title="${esc(projectLabel(p, store.projects))} · 查看各集目标版签字">
      <span>${kind}已签 <b>${fraction(delivery, 'deliver')}</b></span>${progressTrack(delivery)}</button>
    <button class="map-focus${issue ? ' has-issue' : ''}" data-map-link="${stage(p.id, card.focus || 'all')}"
      title="${esc(projectLabel(p, store.projects))} · ${esc(label)}${progress ? ' · ' + progress : ''}">
      <span>${esc(label)} ↗</span>${progress ? `<small>${progress}</small>` : ''}</button>`;
}

export function bindPortfolio(root, projects, signal, active, applyRecovery) {
  const retry = root.querySelector('[data-map-missing]');
  if (!retry) return;
  const total = root.querySelector('[data-map-totals]');
  const cells = new Map([...root.querySelectorAll('[data-map-row]')].map(el => [Number(el.dataset.mapRow), el.querySelector('.map-cell')]));
  const missing = new Set(projects);
  let delivered = 0;
  let episodes = 0;
  async function load() {
    if (!active() || retry.disabled) return;
    retry.disabled = true;
    retry.hidden = true;
    total.textContent = '正在核对各项目签字…';
    await readProjectCards([...missing], signal, active, (batch, byId, finished) => {
      for (const p of batch) {
        const card = byId.get(p.id);
        const cell = cells.get(p.id);
        if (!card || (store.can('job:read') && !card.recovery)) {
          cell.innerHTML = '<small>进度未读取</small>';
          continue;
        }
        cell.innerHTML = details(p, card);
        delivered += card.delivered;
        episodes += card.episodes;
        missing.delete(p);
      }
      applyRecovery(byId, finished);
    });
    if (!active()) return;
    const scope = missing.size ? `仅读取 ${projects.length - missing.size} / ${projects.length} 个项目` : '全部在产项目';
    total.textContent = scope + (missing.size === projects.length ? ' · 签字进度未知' : ` · 目标版已签 ${delivered} / ${episodes} 集`)
      + (projects.length > 4 ? ' · 列表可滚动' : '');
    retry.hidden = !missing.size;
    retry.disabled = false;
    retry.textContent = `重试未读 ${missing.size}`;
    root.querySelector('[data-map-delivered]').textContent = missing.size ? `${missing.size} 项未读` : `目标版已签 ${delivered} / ${episodes} 集`;
  }
  retry.onclick = load;
  return load();
}
