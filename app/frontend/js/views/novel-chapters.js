import { store } from '../store.js';
import { observeSearch } from '../ui/collection.js';

// 标题和状态筛选仅影响目录。上下篇按完整分集顺序走，跳过共用稿和空集。
export function mountChapters(root) {
  const tree = root.querySelector('#doc-directory');
  if (!tree) return;
  const search = tree.querySelector('[data-manuscript-search]');
  const stage = tree.querySelector('[data-np-stage]');
  const groups = [...tree.querySelectorAll('[data-drop-ep]')].map(el => ({
    el, title: el.querySelector('.doc-group-title').textContent.toLowerCase(),
    toggle: el.querySelector('.np-group'), rows: [...el.querySelectorAll('[data-doc]')],
    here: el.dataset.dropEp === String(store.currentEpisodeId),
  }));
  const filter = () => {
    const term = search.value.trim().toLowerCase();
    const key = stage.value;
    let found = false;
    for (const { el, title, rows, here } of groups) {
      const inScope = key === 'here' ? here : key !== 'shared' || !el.dataset.dropEp;
      const all = title.includes(term);
      const anyStage = !key || key === 'here' || key === 'shared';
      for (const row of rows) {
        row.hidden = (!all && !row.dataset.docTitle.toLowerCase().includes(term)) ||
          (!anyStage && row.dataset.stage !== key);
      }
      el.hidden = !inScope || !(rows.some(row => !row.hidden) || (!rows.length && all && anyStage));
      if (!el.hidden) found = true;
      if (term || key) el.querySelector('.np-group')?.setAttribute('aria-expanded', 'true');
    }
    search.nextElementSibling.hidden = found;
  };
  observeSearch(search, filter);
  stage.onchange = filter;
  tree.addEventListener('stage-change', filter);
  for (const { el, here, toggle } of groups) {
    if (here) el.classList.add('np-current');
    if (toggle) toggle.onclick = () => toggle.setAttribute('aria-expanded', String(toggle.getAttribute('aria-expanded') !== 'true'));
  }
  const active = tree.querySelector('.doc-tree-row.on');
  active?.setAttribute('aria-current', 'page');
  function reveal() {
    const row = active || tree.querySelector('.np-current');
    if (!row || !tree.clientHeight) return;
    const top = row.getBoundingClientRect().top - tree.getBoundingClientRect().top;
    if (top < 100 || top + row.offsetHeight > tree.clientHeight) tree.scrollTop += top - 160;
  }
  reveal();
  root.querySelector('[aria-controls="doc-directory"].lib-fold')?.addEventListener('click', reveal);
  root.querySelector('#doc-tree-toggle')?.addEventListener('click', reveal);
  const chapters = groups.filter(g => g.el.dataset.dropEp).flatMap(g => g.rows);
  const at = chapters.indexOf(active);
  for (const btn of root.querySelectorAll('[data-np-step]')) {
    const next = at < 0 ? null : chapters[at + Number(btn.dataset.npStep)];
    btn.disabled = !next;
    if (next) {
      btn.title = btn.textContent + ' · ' + next.dataset.docTitle;
      btn.onclick = () => next.click();
    }
  }
}
