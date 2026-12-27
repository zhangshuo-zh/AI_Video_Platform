import { observeSearch, retainVisible, scopeHint } from '../ui/collection.js';
import { JOB_ACTIVE } from '../validation.js';
import { escapeHtml as esc } from '../util.js';
import { localPosition } from './preparation.js';

// 作业按该镜最近一条的状态归类，与镜头行中展示的徽标一致。
function facets(jobs) {
  return [
    ['', '全部镜头', () => true],
    ['prompt', '未填提示词', s => !s.prompt?.trim()],
    ['asset', '未关联资产', s => !s.asset_ids?.length],
    ['frame', '无首尾帧', s => !s.first_frame_image && !s.last_frame_image],
    ...(jobs ? [
      ['idle', '未提交', s => s.job_summary?.total === 0],
      ['active', '排队或执行中', s => JOB_ACTIVE.includes(s.job_summary?.latest?.status)],
      ['failed', '最近失败', s => s.job_summary?.latest?.status === 'failed'],
      ['stale', '源已变', s => s.source_stale],
    ] : []),
  ];
}

export function shotSearch(grid, editable, shots, jobs) {
  const state = localPosition('editShots');
  const options = facets(jobs).map(([key, text, match]) =>
    `<option value="${key}"${key === state.facet ? ' selected' : ''}>${text}${key ? ' · ' + shots.filter(match).length : ''}</option>`);
  return `<div class="prep-line prep-shot-find" data-fluid-picks>
    <input id="prep-query" class="ctl sm" type="search" placeholder="搜索分镜" title="镜号、画面、资产、运镜或提示词"
      aria-label="查找本集分镜" value="${esc(state.query || '')}">
    <select id="shot-filter" class="ctl sm" aria-label="筛选本集镜头">${options.join('')}</select>
    <button class="btn sm" type="button" data-query-clear>清除</button>
    <span id="prep-results" role="status"></span>
    ${editable && grid ? '<label><input type="checkbox" id="shot-pick-all"> 全选可见镜头</label>' : ''}
    ${editable ? `<span class="hint" title="${scopeHint}">${shots.length > 1 ? '点镜号调序 · ' : ''}筛选会取消隐藏项的勾选</span>` : ''}
  </div>`;
}

export function bindShotSearch(root, {shots, assets}, selected, sync) {
  const input = root.querySelector('#prep-query');
  if (!input) return;
  const state = localPosition('editShots');
  const category = root.querySelector('#shot-filter');
  const clear = root.querySelector('[data-query-clear]');
  const list = root.querySelector('[data-shot-list]');
  const rows = [...list.querySelectorAll('[data-sid]')];
  const byAsset = new Map(assets.map(a => [a.id, [a.name, ...(a.aliases || [])].join(' ')]));
  const terms = shots.map(s => [String(s.seq).padStart(3, '0'), s.summary, s.shot_size,
    s.camera_move, s.prompt, s.style, s.negative_prompt, ...Object.values(s.variant_labels || {}),
    ...(s.asset_ids || []).map(id => byAsset.get(id))].join(' ').toLowerCase());
  const matches = new Map(facets(true).map(([key,,match]) => [key, match]));
  function filter(value) {
    state.query = value;
    state.facet = category.value;
    const term = value.trim().toLowerCase();
    const number = /^(?:#|第)?\s*(\d+)\s*镜?$/.exec(term);
    const match = matches.get(state.facet);
    const active = !!(term || state.facet);
    const ids = new Set();
    list.toggleAttribute('data-filtered', active);
    rows.forEach((row, i) => {
      const shot = shots[i];
      row.hidden = !match(shot) || !(number ? shot.seq === Number(number[1]) : terms[i].includes(term));
      if (!row.hidden) ids.add(shot.id);
      const grip = row.querySelector('[data-shot-grip]');
      if (grip) grip.disabled = active;
    });
    const dropped = retainVisible(selected, ids);
    clear.hidden = !active && !!list.closest('.lib-shots');
    if (!list.hasAttribute('aria-busy')) root.querySelector('#shot-order-status').textContent = '';
    root.querySelector('#prep-results').textContent = (ids.size ? `${ids.size} / ${rows.length} 镜` : '没有匹配的镜头')
      + (dropped.length ? ` · 已取消 ${dropped.length} 镜` : '')
      + (active && rows[0]?.querySelector('[data-shot-grip]') ? ' · 清除筛选后可调序' : '');
    list.dispatchEvent(new CustomEvent('shots:filter', { detail: ids }));
    sync();
  }
  const update = observeSearch(input, filter);
  category.onchange = () => filter(input.value);
  clear.onclick = () => {
    category.value = '';
    if (input.value) { input.value = ''; update({}); }
    else filter('');
    input.focus();
  };
  filter(input.value);
  const style = root.querySelector('#shot-batch-style');
  const asset = root.querySelector('#shot-batch-asset');
  if (style && asset) {
    style.value ||= state.style || '';
    if (!asset.value && state.asset) asset.value = state.asset;
    style.oninput = () => { state.style = style.value; };
    asset.onchange = () => { state.asset = asset.value; };
  }
}
