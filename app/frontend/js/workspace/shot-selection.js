import { observeSearch, retainVisible, scopeHint } from '../ui/collection.js';
import { confirmDanger, escapeHtml as esc } from '../util.js';
import { localPosition } from './preparation.js';

export function shotSearch(grid, editable) {
  const state = localPosition('editShots');
  return `<div class="prep-line prep-shot-find">
    <input id="prep-query" class="ctl sm" type="search" placeholder="镜号、画面、运镜或提示词"
      aria-label="查找本集分镜" value="${esc(state.query || '')}">
    <span id="prep-results" role="status"></span>
    <button class="btn sm" type="button" data-query-clear>清除</button>
    ${editable && grid ? '<label><input type="checkbox" id="shot-pick-all"> 全选可见镜头</label>' : ''}
    ${editable ? '<span class="hint">' + scopeHint + '</span>' : ''}
  </div>`;
}

export function bindShotSearch(root, shots, selected, sync) {
  const input = root.querySelector('#prep-query');
  if (!input) return;
  const state = localPosition('editShots');
  const rows = [...root.querySelectorAll('[data-shot-list] [data-sid]')];
  const terms = new Map(shots.map(s => [s.id, [String(s.seq).padStart(3, '0'), s.summary, s.shot_size, s.camera_move, s.prompt].join(' ').toLowerCase()]));
  const filter = value => {
    state.query = value;
    const term = value.trim().toLowerCase();
    const ids = new Set();
    for (const row of rows) {
      const id = Number(row.dataset.sid);
      row.hidden = !terms.get(id)?.includes(term);
      if (!row.hidden) ids.add(id);
      const grip = row.querySelector('[data-shot-grip]');
      if (grip) grip.disabled = !!term;
    }
    const dropped = retainVisible(selected, ids);
    root.querySelector('#prep-results').textContent = `${ids.size} / ${rows.length} 镜`
      + (dropped.length ? ` · 已取消 ${dropped.length} 镜` : '')
      + (term ? ' · 清除筛选后可调序' : '');
    sync();
  };
  const update = observeSearch(input, filter);
  root.querySelector('[data-query-clear]').onclick = () => { input.value = ''; update({}); input.focus(); };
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

export function batchPreview(label, plan) {
  const change = plan.filter(p => p.fields);
  const reason = label.includes('资产') ? '已经绑定' : label.includes('提示词') ? '提示词无新增内容' : '风格未改变';
  return confirmDanger({
    title: label + ' · 核对范围', danger: false, okText: change.length ? '应用到 ' + change.length + ' 镜' : '知道了',
    body: `<p>选中 ${plan.length} 镜，更新 ${change.length} 镜，跳过 ${plan.length - change.length} 镜。</p>
      <ol class="prep-impact" data-shot-plan>${plan.map(({ shot, fields }) => `<li>第 ${shot.seq} 镜 · ${esc(shot.summary)}
        <strong>${fields ? esc(fields.style || (fields.asset_ids ? '追加绑定' : '更新提示词')) : '跳过 · ' + reason}</strong>
        </li>`).join('')}</ol>`,
  }).then(ok => ok && change.length > 0);
}
