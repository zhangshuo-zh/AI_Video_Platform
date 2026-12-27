/** 项目中心的范围与入口。只索引本页可见字段，筛选不会切换当前项目。 */
import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { canVisit } from '../router.js';

const normalize = value => (value || '').normalize('NFKC').toLowerCase().trim();
const route = (module, label, attrs = {}) => canVisit(module)
  ? `<button type="button" data-pc-link="${esc(JSON.stringify({ module, ...attrs }))}">${label}</button>` : '';

export function projectIndex(projects) {
  const entries = new Map(projects.map(p => [p.id, {
    text: normalize([p.name, p.owner_name, p.description, ...p.tags].join('\n')),
    tags: new Set(p.tags),
    pending: p.costs?.some(c => c.pending > 0),
  }]));
  return (query, tag, pending) => {
    const terms = normalize(query).split(/\s+/).filter(Boolean);
    return id => {
      const entry = entries.get(id);
      return entry && (!pending || entry.pending) && (!tag || entry.tags.has(tag))
        && terms.every(t => /^#\d+$/.test(t) ? Number(t.slice(1)) === id : entry.text.includes(t));
    };
  };
}

export function continueProject(p, writing) {
  if (!p) return '';
  const ep = store.currentEpisode;
  return `<div class="pc-current" data-pc-for="${p.id}">
    <button type="button" data-pc-locate title="定位当前项目 · ${esc(p.name)}">
      <svg aria-hidden="true"><use href="#ic-board"/></svg><span>当前项目</span><b>${esc(p.name)}</b>
      ${ep ? `<span>第 ${ep.seq} 集</span>` : ''}<span class="pc-locate-label">定位 ↓</span>
    </button>
    <div class="pc-routes">${route('production','项目工作台 ↗',{ param: 'all' })}
      ${store.can('job:read') ? route('generate','生成队列 ↗',{ projectJobs: true }) : ''}${writing}</div>
  </div>`;
}

export function rowActions(p, manage) {
  const archived = p.status === 'archived';
  return `<div class="pc-routes" data-pc-for="${p.id}" role="group" aria-label="${esc(p.name)} · #${p.id}">
    ${archived ? (manage ? '<button data-pc-restore>恢复在产</button>' : '<span>已归档</span>') :
      route('production','工作台 ↗',{ param: 'all' }) + (store.can('job:read') ? route('generate','队列 ↗',{ projectJobs: true }) : '')}
    ${manage ? '<button data-pc-members>成员</button>' : ''}
  </div>`;
}

export function directoryTools(pendingCount) {
  return `<div class="pc-narrow">
    <button class="btn sm" data-pc-expand aria-expanded="false">筛选</button>
    <label data-pc-stage><select class="ctl sm" id="pc-phase" aria-label="项目目标版签字进度">
      <option value="">全部进度</option><option value="empty">待建集</option>
      <option value="making">制作中</option><option value="partial">部分已签</option>
      <option value="done">全部已签</option><option value="missing">进度未读</option>
    </select></label>
    <button class="btn sm" id="pc-filter" aria-pressed="false" disabled>只看异常</button>
    <button class="btn sm" id="pc-retry" hidden></button>
    <button class="btn sm" id="pc-pending" aria-pressed="false" ${pendingCount ? '' : 'disabled'}>费用待对账 ${pendingCount}</button>
    <button class="btn sm" data-pc-reset>清除筛选</button>
  </div>`;
}

export function phaseOf(card) {
  if (!card.episodes) return 'empty';
  if (card.delivered === card.episodes) return 'done';
  return card.delivered > 0 ? 'partial' : 'making';
}

// 按当前可见卡片实际排布移动。只在按键时量首行，筛选、缩放或转屏后不沿用旧列数。
export function projectNeighbor(rows, row, key) {
  if (key === 'Home') return rows[0];
  if (key === 'End') return rows.at(-1);
  const i = rows.indexOf(row);
  if (i < 0) return;
  const grid = row.closest('.prep-projects-grid');
  const split = grid ? rows.findIndex(item => item.offsetTop !== rows[0].offsetTop) : 1;
  const columns = split < 0 ? rows.length : split;
  if (key === 'ArrowLeft') return i % columns ? rows[i - 1] : null;
  if (key === 'ArrowRight') return (i + 1) % columns ? rows[i + 1] : null;
  if (key === 'ArrowUp') return rows[i - columns];
  // 最后一排不足一行时落到最近的一张，已经在末排则不横跳。
  if (key === 'ArrowDown' && i - i % columns + columns < rows.length) {
    return rows[Math.min(i + columns, rows.length - 1)];
  }
}
