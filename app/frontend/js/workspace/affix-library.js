/** 检索只影响当前清单。生成中心和创作助手都按整个项目读取默认词缀。 */
import { escapeHtml as esc } from '../util.js';
import { localPosition, preparation } from './preparation.js';

export function affixTools(list, categories) {
  if (!list.length && !preparation()) return '';
  const defaults = list.filter(a => a.is_default);
  return `<div class="kn-search">
      <input type="search" class="ctl" data-affix-query aria-label="搜索画风词缀" placeholder="查名称、正向或负向提示词">
      <label class="kn-check"><input type="checkbox" data-affix-defaults>仅看默认</label>
      <button class="btn sm ghost" type="button" data-affix-reset>重置</button>
    </div>
    <div class="kn-filter-row" data-categories role="group" aria-label="按词缀分类筛选">
      <button class="btn sm" data-cat="">全部</button>
      ${Object.entries(categories).map(([key,label]) => `<button class="btn sm" data-cat="${key}">${label}</button>`).join('')}
    </div>
    <div class="kn-affix-total"><span role="status" data-affix-count></span>
      ${defaults.length ? `<details><summary>项目默认词缀 · ${defaults.length}</summary>
        <div data-affix-preview>${defaults.map(a => `<p><b>${esc(a.name)}</b> ${esc([a.positive, a.negative && '负向 ' + a.negative].filter(Boolean).join(' / '))}</p>`).join('')}</div>
      </details>` : '<span>项目未设默认词缀</span>'}
    </div>`;
}

export function bindAffixTools(root, list) {
  const find = sel => root.querySelector(sel);
  const query = find('[data-affix-query]');
  if (!query) return;
  const state = localPosition('affixes');
  const defaults = find('[data-affix-defaults]');
  const categories = [...root.querySelectorAll('[data-cat]')];
  const cards = [...root.querySelectorAll('[data-affix-card]')];
  const terms = list.map(a => [a.name, a.positive, a.negative].join(' ').toLowerCase());
  query.value = state.term || '';
  defaults.checked = !!state.defaults;
  find('[data-affix-jump]')?.addEventListener('click', () => {
    query.scrollIntoView({ block: 'start' });
    query.focus({ preventScroll: true });
  });
  function paint() {
    state.term = query.value;
    state.defaults = defaults.checked;
    const term = state.term.trim().toLowerCase();
    let count = 0;
    for (const [i, a] of list.entries()) {
      const shown = (!state.category || a.category === state.category)
        && (!state.defaults || a.is_default) && terms[i].includes(term);
      cards[i].hidden = !shown;
      if (shown) count++;
    }
    for (const b of categories) b.setAttribute('aria-pressed', String(b.dataset.cat === (state.category || '')));
    find('[data-affix-count]').textContent = !list.length ? '共 0 条'
      : count ? `显示 ${count} / ${list.length} 条` : '没有匹配的词缀，请重置筛选';
  }
  query.oninput = defaults.onchange = paint;
  for (const b of categories) b.onclick = () => { state.category = b.dataset.cat; paint(); };
  find('[data-affix-reset]').onclick = () => {
    query.value = state.category = '';
    defaults.checked = false;
    paint();
    query.focus({ preventScroll: true });
  };
  paint();
}
