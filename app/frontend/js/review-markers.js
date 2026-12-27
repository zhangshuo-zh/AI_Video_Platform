/** 在当前文件内按时码逐条检查。其他文件、旧清单和原版批注可查阅，但不进入本次定位。 */
import { cueLabel, cueTime } from './ui/review-cues.js';

export const markerTools = `<div class="ri-finder" hidden>
  <select aria-label="筛选问题" class="ctl" data-ri-filter></select>
  <input type="search" class="ctl" aria-label="搜索问题" placeholder="搜索问题" title="可查描述、类别、处理人或 #编号" data-ri-search>
  <div class="ri-jump">
    <button type="button" class="btn xs" data-ri-prev aria-label="上一条本件问题">上一条</button>
    <output aria-label="本件定位进度"></output>
    <button type="button" class="btn xs" data-ri-next aria-label="下一条本件问题">下一条</button>
  </div>
</div>`;

export function matchesIssue(item, query, context = '') {
  if (!query) return true;
  if (/^#\d+$/.test(query)) return `#${item.id}` === query;
  return [item.note, item.assignee || '待指派', item.creator, cueLabel(item), context]
    .some(text => text?.toLowerCase().includes(query));
}

export function bindMarkerTools(panel, { here, locate, clearSelection }) {
  const list = panel.querySelector('.ri-list');
  const tools = panel.querySelector('.ri-finder');
  const filter = tools.querySelector('[data-ri-filter]');
  const search = tools.querySelector('[data-ri-search]');
  const previous = tools.querySelector('[data-ri-prev]');
  const next = tools.querySelector('[data-ri-next]');
  const progress = tools.querySelector('output');
  const meta = panel.closest('.rv-viewer')?.querySelector('.rv-media-meta');
  const locator = document.createElement('div');
  locator.className = 'ri-locator';
  locator.hidden = true;
  locator.innerHTML = `<div><strong></strong><span></span></div>
    <button type="button" class="btn xs" data-ri-earlier>上一条</button>
    <button type="button" class="btn xs" data-ri-later>下一条</button>
    <button type="button" class="btn xs" data-ri-detail>查看详情</button>`;
  meta?.after(locator);
  const earlier = locator.querySelector('[data-ri-earlier]');
  const later = locator.querySelector('[data-ri-later]');
  locator.querySelector('[data-ri-detail]').onclick = () => {
    const target = list.querySelector('.ri-selected');
    if (!target) return;
    target.scrollIntoView({ block: 'center' });
    target.querySelector('[data-ri-locate]')?.focus({ preventScroll: true });
  };
  let rows = [], order = [], fresh, selected;
  const scopes = {
    all: ['全部', () => true],
    active: ['本件待处理', item => here(item) && !item.resolved_at],
    dispatched: ['本件返工中', item => here(item) && item.dispatched && !item.resolved_at],
    done: ['本件已解决', item => here(item) && item.resolved_at],
    other: ['其他件与历史', item => !here(item)],
  };
  function highlight(item) {
    selected = item;
    const index = order.findIndex(r => r.id === item?.id);
    progress.textContent = index >= 0 ? `${index + 1} / ${order.length}` : `本件 ${order.length}`;
    previous.disabled = next.disabled = !order.length || order.length === 1 && index === 0;
    list.querySelector('.ri-selected')?.classList.remove('ri-selected');
    locator.hidden = !item;
    if (!item) return;
    const time = panel.closest('.rv-viewer')?.querySelector('[data-issue-screen] video') ? ` · ${cueTime(item.start_ms)}` : '';
    const state = item.resolved_at ? '已解决' : item.dispatched ? '已派发' : '待处理';
    locator.querySelector('strong').textContent = `#${item.id} · ${cueLabel(item)}${time} · ${state}`;
    locator.querySelector('span').textContent = item.note;
    earlier.disabled = later.disabled = next.disabled;
    const card = list.querySelector(`[data-ri-id="${item.id}"]`);
    card?.classList.add('ri-selected');
    if (card && list.scrollHeight > list.clientHeight)
      list.scrollTop += card.getBoundingClientRect().top - list.getBoundingClientRect().top;
  }
  function apply() {
    const query = search.value.trim().toLowerCase();
    const visible = rows.filter(({ item, card }) => {
      card.hidden = !scopes[filter.value][1](item) || !matchesIssue(item, query);
      return !card.hidden;
    });
    const source = list.querySelector('h4');
    if (source) source.hidden = !visible.some(row => row.source);
    order = fresh ? visible.filter(r => !r.source && here(r.item)).map(r => r.item)
      .sort((a, b) => a.start_ms - b.start_ms || a.id - b.id) : [];
    if (selected && !order.some(r => r.id === selected.id)) clearSelection();
    highlight(selected);
    const empty = list.querySelector('.ri-empty');
    if (empty) empty.hidden = !!visible.length;
  }
  function update(data, current, item) {
    fresh = current;
    const cards = list.querySelectorAll('[data-ri-id]');
    rows = [...data.items, ...data.source].map((item, i) => ({ item, card: cards[i], source: i >= data.items.length }));
    selected = item;
    tools.hidden = !rows.length;
    if (!rows.length) {
      search.value = '';
      order = [];
      highlight(null);
      return;
    }
    const scope = filter.value || 'all';
    filter.replaceChildren();
    for (const [key, [label, include]] of Object.entries(scopes)) {
      const count = rows.filter(row => include(row.item)).length;
      if (key !== 'other' || count || key === scope) filter.add(new Option(`${label} ${count}`, key));
    }
    filter.value = scope;
    list.insertAdjacentHTML('beforeend', '<div class="ri-empty hint">没有匹配的问题 <button type="button" class="btn xs">清除筛选</button></div>');
    list.querySelector('.ri-empty button').onclick = () => { reset(); search.focus(); };
    apply();
  }
  function reset() {
    filter.value = 'all';
    search.value = '';
    apply();
  }
  function select(item) {
    if (item && !order.some(row => row.id === item.id)) reset();
    highlight(item);
  }
  function step(delta) {
    if (!order.length) return;
    const i = order.findIndex(row => row.id === selected?.id);
    locate(order[i < 0 ? (delta > 0 ? 0 : order.length - 1) : (i + delta + order.length) % order.length]);
  }
  previous.onclick = earlier.onclick = () => step(-1);
  next.onclick = later.onclick = () => step(1);
  filter.onchange = search.oninput = () => { list.scrollTop = 0; apply(); };
  return { update, select, reset };
}
