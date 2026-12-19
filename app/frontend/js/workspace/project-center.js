/** 项目卡和表格共用一个摘要。按项目分批加载，失败不显示虚假的零进度。 */
import { api } from '../api.js';
import { canVisit } from '../router.js';
import { gotoEntry } from '../goto.js';
import { escapeHtml as esc } from '../util.js';
import { fraction, progressTrack } from './stage-progress.js';
import { recoveryActions } from './recovery-actions.js';
import { bindProjectArt } from './project-strip.js';
import { bindProjectCover } from './project-cover.js';

const issues = {
  compose: '合成异常', deliver: '交付退回', video: '视频异常',
  audio: '音频异常', parse: '解析异常', assets: '资产受阻',
};

export const issueFilter = `<button class="btn sm" id="pc-filter" aria-pressed="false" disabled>只看异常</button>
  <button class="btn sm" id="pc-retry" hidden></button>`;

function action(entry, cls, body, title) {
  if (!canVisit(entry.module)) return `<span class="${cls}">${body}</span>`;
  return `<button type="button" class="${cls}" data-pc-link="${esc(JSON.stringify(entry))}" title="${esc(title)}">${body}</button>`;
}

function summary(p, card) {
  const stage = param => ({ module: 'production', param });
  const alerts = recoveryActions(card.recovery).map(r =>
    action(r.entry, 'pc-alert', `${r.label} ${r.count}`, '在生成中心查看该组作业'));
  for (const [key, count] of Object.entries(card.issues)) {
    if (count > 0 && issues[key]) alerts.push(action(stage(key), 'pc-alert',
      `${issues[key]} ${count}`, '查看对应阶段'));
  }
  if (p.cover.missing) alerts.push('<span class="pc-alert">原封面不可用</span>');
  const delivered = { done: card.delivered, total: card.episodes };
  const target = p.delivery_mode === 'animatic' ? '动态故事板' : '正式成片';
  const finished = card.episodes > 0 && card.delivered === card.episodes;
  const heading = finished ? '<b>已全部交付</b><span>查看交付 ↗</span>'
    : card.episodes ? `<b>${esc(card.label)}</b><span>${fraction(card, card.focus)} ↗</span>` : '';
  const focus = card.episodes
    ? action(stage(card.focus), 'pc-stage', heading, '查看全项目阶段统计')
    : action({ module: 'writing', sub: 0 }, 'pc-stage', '<b>尚未建集</b><span>去创作中心 ↗</span>', '进入创作中心');
  const progress = card.episodes
    ? action(stage('deliver'), 'pc-delivery',
      `<span>${target}交付</span><b>${fraction(delivered, 'deliver')}</b>
        ${progressTrack(delivered)}`, '查看各集交付')
    : `<span class="pc-empty">${target} · 暂无分集</span>`;
  return { alert: !!alerts.length, html: `${focus}${progress}${alerts.length
    ? `<div class="pc-alerts">${alerts.join('')}</div>` : ''}` };
}

export function bindProjectCards(root, projects, signal, refresh, filter) {
  bindProjectArt(root, signal);
  bindProjectCover(root, projects, signal, refresh);
  const toggle = root.querySelector('#pc-filter');
  if (!toggle) return;
  const retry = root.querySelector('#pc-retry');
  const cells = new Map([...root.querySelectorAll('[data-pc-summary]')].map(el => [Number(el.dataset.pcSummary), el]));
  const active = projects.filter(p => cells.has(p.id));
  const alive = () => !signal.aborted && toggle.isConnected;
  const missing = new Set(active);
  let flagged = 0;
  async function load() {
    toggle.disabled = retry.disabled = true;
    const rows = Array.from(missing);
    for (let i = 0; i < rows.length && alive(); i += 12) {
      const batch = rows.slice(i, i + 12);
      const byId = new Map();
      try {
        const cards = await api.projectCards(batch.map(p => p.id), { signal });
        for (const card of cards) byId.set(card.project_id, card);
      } catch { /* 已完成批次仍可用，缺漏项统一重试 */ }
      if (!alive()) return;
      for (const p of batch) {
        const cell = cells.get(p.id);
        const card = byId.get(p.id);
        if (!card) {
          cell.innerHTML = '<button type="button" class="btn sm" data-pc-retry>进度未读取 · 重试</button>';
          continue;
        }
        const { alert, html } = summary(p, card);
        cell.innerHTML = html;
        cell.closest('tr').dataset.alert = String(alert);
        if (alert) flagged++;
        missing.delete(p);
      }
    }
    if (!alive()) return;
    toggle.textContent = `只看异常 · ${flagged}`;
    toggle.disabled = !flagged;
    retry.hidden = !missing.size;
    retry.disabled = false;
    retry.textContent = `重试未读 ${missing.size}`;
    if (toggle.getAttribute('aria-pressed') === 'true') filter();
  }
  toggle.onclick = () => {
    toggle.setAttribute('aria-pressed', String(toggle.getAttribute('aria-pressed') !== 'true'));
    filter();
  };
  retry.onclick = load;
  root.querySelector('#proj-rows')?.addEventListener('click', event => {
    if (event.target.closest('[data-pc-retry]')) retry.click();
    const link = event.target.closest('[data-pc-link]');
    if (!link || !alive()) return;
    const project_id = Number(link.closest('tr').dataset.id);
    gotoEntry({ ...JSON.parse(link.dataset.pcLink), project_id, switchProject: true });
  });
  load();
}
