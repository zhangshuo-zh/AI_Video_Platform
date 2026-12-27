/** 创作页与目录共用分集上下文。未选集时不猜一份其他集的稿件。 */
import { sectionTabs } from '../ui/section-tabs.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { localPosition, preparation } from './preparation.js';
import { observeSearch } from '../ui/collection.js';

export function pickManuscript(docs, kind, requested) {
  const target = docs.find(d => d.id === Number(requested));
  if (target) return target;
  const episode = store.currentEpisodeId;
  const saved = localPosition('manuscripts')[kind];
  const candidates = docs.filter(d => d.episode_id == null || d.episode_id === episode);
  return candidates.find(d => d.id === saved)
    || candidates.find(d => d.episode_id === episode && episode != null)
    || (!episode || docs.every(d => d.episode_id == null)
      ? candidates.find(d => d.episode_id == null) : undefined)
    || (!episode ? docs[0] : undefined);
}

export function writingPath(tab, { shared, empty, episodeTools = '' } = {}) {
  if (!preparation()) return '';
  const current = store.currentEpisode;
  const label = ep => '第 ' + ep.seq + ' 集 · ' + ep.title;
  const episodes = store.episodes;
  const toggle = tab === 2 ? 'shot-ref-toggle' : 'doc-ref-toggle';
  const tools = ['对照剧本', '对照原稿', '对照剧本'];
  return `<div class="wr-path" data-fluid-picks>
    ${sectionTabs('创作步骤', ['小说原文','剧本改编','分镜脚本'], tab)}
    ${episodes.length > 1 || (!current && episodes.length) ?
      `<select class="ctl sm" data-writing-episode aria-label="创作分集">
        ${!current ? '<option value="">选择分集</option>' : ''}
        ${episodes.map(ep => `<option value="${ep.id}" ${current?.id === ep.id ? 'selected' : ''}>${esc(label(ep))}</option>`).join('')}
      </select>` : current ? `<strong title="${esc(label(current))}">${esc(label(current))}</strong>` : ''}
    ${shared ? '<span class="chip plain">全项目共用稿</span>' : ''}
    ${shared && empty && current && store.can('doc:write') ?
      `<button type="button" class="btn sm" data-create-here>新建本集${tab ? '剧本' : '小说'}</button>` : ''}
    ${episodeTools}
    ${tab === 2 && !current ? '' : `<div class="wr-tools">
      <button type="button" class="btn sm" id="${toggle}" aria-controls="ref-drawer-panel" aria-expanded="false">${tools[tab]}</button>
      ${store.can('asset:read') ? '<button type="button" class="btn sm" data-open-library aria-controls="ref-drawer-panel" aria-expanded="false">参考图库</button>' : ''}
    </div>`}
  </div>`;
}

export const manuscriptSearch = `<div class="wr-search">
  <input type="search" class="ctl sm" data-manuscript-search placeholder="查找分集或稿件" aria-label="查找分集或稿件">
  <span class="hint" role="status" hidden>没有匹配的分集或稿件</span></div>`;

export function mountWritingPath(root) {
  const page = root.querySelector('.wr-path');
  if (!page) return;
  const choice = page.querySelector('[data-writing-episode]');
  choice?.addEventListener('change', () => {
    const id = Number(choice.value);
    // 在未保存确认和上下文写回完成之前，选框仍显示实际打开的集。
    choice.value = String(store.currentEpisodeId ?? '');
    if (id && id !== store.currentEpisodeId) void store.selectEpisode(id);
  });
  root.querySelector('[data-create-here]')?.addEventListener('click', () => {
    root.querySelector(`[data-tree-ep-add="${store.currentEpisodeId ?? ''}"]`)?.click();
  });
  const search = root.querySelector('[data-manuscript-search]');
  if (!search || search.closest('.np-view')) return;
  const groups = [...root.querySelectorAll('[data-drop-ep]')];
  const active = root.querySelector('.doc-tree-row.on');
  const selected = groups.find(g => g.dataset.dropEp === String(store.currentEpisodeId));
  selected?.classList.add('wr-current');
  const tree = search.closest('.tree');
  const row = active || selected;
  if (row && row.getBoundingClientRect().bottom > tree.getBoundingClientRect().bottom) {
    tree.scrollTop += row.getBoundingClientRect().top - tree.getBoundingClientRect().top - 120;
  }
  observeSearch(search, value => {
    const term = value.trim().toLowerCase();
    for (const group of groups) {
      const all = group.querySelector('.doc-group-title').textContent.toLowerCase().includes(term);
      const rows = [...group.querySelectorAll('[data-doc]')];
      for (const el of rows) el.hidden = !all && !el.dataset.docTitle.toLowerCase().includes(term);
      group.hidden = !all && !rows.some(el => !el.hidden);
    }
    search.nextElementSibling.hidden = groups.some(g => !g.hidden);
  });
}

export function bindRowKeys(row) {
  row.tabIndex = 0;
  row.addEventListener('keydown', e => {
    if (e.target !== row || !['Enter',' '].includes(e.key)) return;
    e.preventDefault();
    row.click();
  });
}
