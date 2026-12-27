/**
 * 夜间主题的自绘下拉。
 *
 * 为什么需要这一层：macOS 上 `<select>` 展开的选项列表由系统菜单绘制，
 * `color-scheme: dark`（app.css 的 `[data-theme=night]`）只改控件本身，
 * 改不到那一层——系统外观切成深色也一样，实测仍是浅灰菜单。
 *
 * 做法：只在夜间把原生 select 藏起来，用「按钮 + 深色浮层」代替；
 * 选值仍写回原生 `<select>` 并派发 `change`，所以各视图既有的
 * `onchange`／`fillPicks` 一行都不用改。白天继续用原生控件。
 */
import { composingKey, escapeHtml } from './util.js';
import { visualArea, watchVisualArea } from './ui/visual-area.js';

const MARK = 'fvPick';
let active = null;
let nextListId = 0;
const controls = new WeakMap();

function closeActive() {
  if (!active) return;
  active.stopWatching();
  active.list.hidden = true;
  active.btn.setAttribute('aria-expanded', 'false');
  active.btn.removeAttribute('aria-activedescendant');
  active = null;
}

/**
 * 自绘下拉的键盘操作。抽成一个函数，四处（项目/集/命令面板/本控件）共用——
 * 原来只有鼠标与 Escape：方向键不动、Home/End 不动、Enter 不选，键盘用户
 * 打开浮层之后只能再 Escape 回去，等于这个控件对他不可用。
 *
 * 约定（与原生 <select> 和 ARIA listbox 一致）：
 *   ↓/↑        在可选项之间移动（跳过 disabled），到头不循环；
 *   Home/End   第一项／最后一项；
 *   Enter/空格  选当前高亮项并关闭；
 *   Escape     关闭并不选（调用方已经处理，这里不重复）；
 *   Tab        关闭（焦点照常走，不拦）。
 *
 * `items` 是本次可见的选项数组，`index` 是当前高亮下标，`onMove(i)` / `onPick(i)`
 * 由调用方实现——这个助手只负责「按了哪个键该干什么」，不碰 DOM 结构。
 * 返回 true 表示这个键已被消费，调用方不必再处理。
 */
export function listboxKeys(e, items, index, onMove, onPick) {
  const n = items.length;
  if (!n) return false;
  // nextEnabled：从 start 起朝 dir 找下一个可选项，不循环（到头返回 -1）
  const nextEnabled = (start, dir) => {
    for (let i = start; i >= 0 && i < n; i += dir) {
      if (!items[i].disabled) return i;
    }
    return -1;
  };
  switch (e.key) {
    case 'ArrowDown': {
      const i = nextEnabled(index < 0 ? 0 : index + 1, 1);
      if (i >= 0) onMove(i);
      return true;
    }
    case 'ArrowUp': {
      const i = nextEnabled(index < 0 ? n - 1 : index - 1, -1);
      if (i >= 0) onMove(i);
      return true;
    }
    case 'Home': {
      const i = nextEnabled(0, 1);
      if (i >= 0) onMove(i);
      return true;
    }
    case 'End': {
      const i = nextEnabled(n - 1, -1);
      if (i >= 0) onMove(i);
      return true;
    }
    case 'Enter':
    case ' ': {
      if (index >= 0 && !items[index].disabled) onPick(index);
      return true;
    }
    case 'Tab':
      return false;   // 让焦点照常走，浮层由调用方的 closeActive 收
    default:
      return false;
  }
}

// 只滚菜单。scrollIntoView 还可能卷动后方的页面或弹窗，导致触发按钮移位。
function revealOption(list, option, center = false) {
  if (!option) return;
  const item = option.getBoundingClientRect();
  const box = list.getBoundingClientRect();
  const top = box.top + list.clientTop;
  if (center && item.height <= list.clientHeight) {
    list.scrollTop += item.top - top - (list.clientHeight - item.height) / 2;
  } else if (item.top < top || item.height > list.clientHeight) list.scrollTop += item.top - top;
  else if (item.bottom > top + list.clientHeight) list.scrollTop += item.bottom - top - list.clientHeight;
}

function placeList(area, opening = false) {
  if (!active) return;
  const { btn, list } = active;
  const r = btn.getBoundingClientRect();
  if (!btn.isConnected || (!opening && (r.top >= area.bottom || r.bottom <= area.top ||
    r.left >= area.right || r.right <= area.left))) return closeActive();
  const option = list.querySelector('.hi');
  const item = option?.getBoundingClientRect();
  const old = list.getBoundingClientRect();
  // 用户在菜单内翻找时，不因工具栏变化把他强行拉回原先的选项。
  const follow = opening || (item && item.top >= old.top && item.bottom <= old.bottom);
  const scroll = list.scrollTop;
  const gutter = 8;
  const available = Math.max(0, area.width - 2 * gutter);
  const minW = Math.min(Math.round(r.width), available);
  list.style.minWidth = `${minW}px`;
  list.style.width = 'max-content';
  list.style.maxWidth = `${Math.max(minW, Math.min(440, available))}px`;
  list.style.maxHeight = '';
  const size = list.getBoundingClientRect();
  list.style.left = `${Math.max(area.left + gutter, Math.min(r.left, area.right - gutter - size.width))}px`;
  const below = area.bottom - r.bottom - gutter - 4;
  const above = r.top - area.top - gutter - 4;
  // 原方向不够三行且换边能多放一行才翻转，防止地址栏动画让菜单来回跳。
  const row = list.firstElementChild?.offsetHeight || 0;
  const current = active.up ? above : below;
  if (opening || current < row + 2 * gutter ||
      (current < Math.min(size.height, row * 3) && Math.abs(above - below) >= row)) {
    active.up = size.height > below && above > below;
  }
  const room = Math.max(active.up ? above : below, row + 2 * gutter);
  const height = Math.max(0, Math.min(size.height, room, area.height - 2 * gutter));
  const y = active.up ? r.top - height - 4 : r.bottom + 4;
  list.style.maxHeight = `${height}px`;
  list.style.top = `${Math.max(area.top + gutter, Math.min(y, area.bottom - gutter - height))}px`;
  list.scrollTop = scroll;
  if (follow) revealOption(list, option, opening);
}

// 页面或父容器滚动时收起，菜单内部滚动和可见视口平移单独处理。
document.addEventListener('click', (e) => {
  if (!active) return;
  if (active.wrap.contains(e.target) || active.list.contains(e.target)) return;
  closeActive();
}, true);
window.addEventListener('scroll', (e) => {
  if (active && e.target !== window.visualViewport &&
      (!(e.target instanceof Node) || !active.list.contains(e.target))) closeActive();
}, true);

export function enhanceSelect(sel) {
  if (!sel || sel.dataset[MARK]) return;
  sel.dataset[MARK] = '1';

  const wrap = document.createElement('span');
  wrap.className = 'fv-pick';
  // **宽高都照抄原生 `<select>`**，别让外壳按内容自由伸缩。
  //
  // 两处都会让布局跳一下，合起来就是切项目时「列表先一个大小、后又变一个」：
  //   宽度——`.fv-pick` 是 `width:100%`，在 flex 容器里按内容撑开；原生控件
  //         多半带固定宽度（项目中心排序下拉 `.proj-sort{width:112px}`），
  //         实测整块从 318 缩到 296；
  //   高度——原生靠浏览器默认行高约 31px，自绘按钮 `padding:8px 10px` 约 38px，
  //         卡片头从 56 涨到 63，下面整块跟着下移 7px。
  // 量出来写进 inline-style，替换前后就一致了。
  // 可变宽面板在分栏或旋转后重新分配空间，不能冻结初次测到的像素宽。
  const flexible = !!sel.closest('.ui-dialog,[data-fluid-picks]');
  const cs = getComputedStyle(sel);
  if (!flexible && cs.width && cs.width !== 'auto') {
    wrap.style.width = cs.width;
    wrap.style.flex = sel.style.flex || 'none';
  }
  // macOS 原生 <select> 默认高度约 21px，直接照抄会把自绘按钮压扁裁字，故设 32px 下限。
  const rawH = cs.height && cs.height !== 'auto' ? parseFloat(cs.height) : NaN;
  const selHeight = !flexible && Number.isFinite(rawH) && rawH > 0 ? `${Math.max(rawH, 32)}px` : '';
  if (selHeight) wrap.style.height = selHeight;
  if (cs.minWidth && cs.minWidth !== '0px') wrap.style.minWidth = cs.minWidth;
  if (cs.maxWidth && cs.maxWidth !== 'none') wrap.style.maxWidth = cs.maxWidth;
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'fv-pick-btn';
  btn.setAttribute('role', 'combobox');
  btn.setAttribute('aria-haspopup', 'listbox');
  btn.setAttribute('aria-expanded', 'false');
  // 高度与原生控件一致：外壳定了高，按钮填满它（box-sizing:border-box 见 CSS）。
  if (selHeight) btn.style.height = selHeight;
  wrap.appendChild(btn);

  const list = document.createElement('div');
  list.className = flexible ? 'fv-pick-list ui-options' : 'fv-pick-list';
  list.id = `fv-pick-list-${++nextListId}`;
  btn.setAttribute('aria-controls', list.id);
  list.setAttribute('role', 'listbox');
  list.hidden = true;
  // 挂载到所属 dialog（若在原生 top-layer 弹窗内）或 body，避免被 showModal() 遮罩压在下方或受 transform 影响
  const host = sel.closest('dialog') || document.body;
  host.appendChild(list);

  const paint = () => {
    // 高亮项要用 id 被 aria-activedescendant 指认（键盘移动时读屏要念出来）；
    // aria-selected 只标「已选中的值」，aria-activedescendant 标「复选框中此刻
    // 停在哪一项」，两者不是一个概念，不能互相顶替。
    const hi = active && active.sel === sel ? active.index : -1;
    list.innerHTML = [...sel.options]
      .map((o, i) => ({ o, i }))
      .filter(({ o }) => !o.hidden)
      .map(({ o, i }) => {
        const isSel = o.selected && !o.disabled;
        const isHi = i === hi && !o.disabled;
        return (
          `<button type="button" role="option" tabindex="-1" id="${list.id}-opt-${i}" class="fv-pick-opt${isSel ? ' on' : ''}${isHi ? ' hi' : ''}"`
          + ` data-i="${i}"${o.disabled ? ' disabled' : ''}`
          + `${isSel ? ' aria-selected="true"' : ''}`
          + `${isHi ? ' aria-current="true"' : ''}`
          + ` title="${escapeHtml(o.textContent || '')}">${escapeHtml(o.textContent)}</button>`
        );
      }).join('') || '<span class="fv-pick-none">没有可选项</span>';
  };

  const sync = () => {
    const opt = sel.options[sel.selectedIndex];
    btn.textContent = opt ? opt.textContent : '';
    if (opt?.textContent) btn.title = opt.textContent;
    else btn.removeAttribute('title');
    btn.disabled = sel.disabled;
    const associated = sel.labels?.[0];
    const label = sel.getAttribute('aria-label') || (associated?.contains(sel)
      ? [...associated.childNodes].filter(node => node !== wrap).map(node => node.textContent).join(' ').trim()
      : associated?.textContent.trim());
    if (label) btn.setAttribute('aria-label', label + (sel.getAttribute('aria-required') === 'true' ? '（必填）' : ''));
    else btn.removeAttribute('aria-label');
    btn.classList.toggle('is-blank', !sel.value);
    // 有些表单按分支隐藏原生 select（编辑时切成手填），外壳必须跟着藏。
    wrap.hidden = sel.hidden;
    if (active?.sel === sel) {
      if (sel.disabled || sel.hidden || !sel.isConnected) { closeActive(); return; }
      const current = sel.options[active.index];
      if (!current || current.hidden || current.disabled) {
        active.index = [...sel.options].findIndex(o => !o.hidden && !o.disabled);
      }
      paint();
      if (active.index < 0) btn.removeAttribute('aria-activedescendant');
      else btn.setAttribute('aria-activedescendant', `${list.id}-opt-${active.index}`);
      placeList(visualArea());
    }
  };

  const open = () => {
    if (!sel.isConnected) { closeActive(); list.remove(); return; }
    if (sel.disabled) return;
    if (active && active.sel === sel) { closeActive(); return; }
    closeActive();
    let initIndex = sel.selectedIndex;
    if (initIndex < 0 || sel.options[initIndex]?.hidden || sel.options[initIndex]?.disabled) {
      initIndex = [...sel.options].findIndex((o) => !o.hidden && !o.disabled);
    }
    active = { sel, btn, list, wrap, index: initIndex, stopWatching: watchVisualArea(area => placeList(area)) };
    paint();
    if (initIndex >= 0) btn.setAttribute('aria-activedescendant', `${list.id}-opt-${initIndex}`);
    list.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    placeList(visualArea(), true);
  };

  function choose(index) {
    closeActive();
    sel.selectedIndex = index;
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    sync();
    btn.focus({ preventScroll: true });
  }
  btn.addEventListener('click', open);
  list.addEventListener('click', (e) => {
    const hit = e.target.closest('.fv-pick-opt');
    if (!hit || hit.disabled) return;
    choose(Number(hit.dataset.i));
  });
  btn.addEventListener('keydown', (e) => {
    if (composingKey(e)) return;
    if (active?.sel !== sel) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        open();
      }
      return;
    }
    if (e.key === 'Tab') { closeActive(); return; }
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeActive();
      return;
    }
    const visibleOpts = [...sel.options].filter(o => !o.hidden);
    const visibleIndex = visibleOpts.indexOf(sel.options[active.index]);
    const handled = listboxKeys(e, visibleOpts, visibleIndex,
      idx => {
        // 键盘移动只改变高亮，真实选中项和列表内容均未改变。
        const previous = list.querySelector('.hi');
        previous?.classList.remove('hi');
        previous?.removeAttribute('aria-current');
        active.index = visibleOpts[idx].index;
        const next = list.querySelector(`[data-i="${active.index}"]`);
        if (!next) return;
        next.classList.add('hi');
        next.setAttribute('aria-current', 'true');
        btn.setAttribute('aria-activedescendant', next.id);
        revealOption(list, next);
      },
      idx => choose(visibleOpts[idx].index));
    if (handled) e.preventDefault();
  });

  // options 重建、值被程序化改写、禁用/隐藏切换都要让按钮跟上。
  //
  // **光靠 MutationObserver 不够**（2026-11-07 修）：`sel.value = x` 改的是
  // **属性（property）**，不是 HTML 特性（attribute），MutationObserver 一条
  // 都不报。于是所有"程序化设值"的下拉按钮都停在旧文字上——生成中心的
  // `refreshModeSelect()`／`refreshTemplateSelect()`／`applyProfile()`、
  // 模型中心的筛选与编辑态预填，全是这个写法。夜间主题下表现为
  // "控件里写着 A、程序却按 B 在跑"，比显示错了更糟：人会以为自己没选中。
  //
  // 所以再补两条：
  //   ① 劫持这个 select 实例的 `value`／`selectedIndex` 访问器，写进去就叫一声 sync；
  //   ② 视图那一侧仍可 dispatchEvent('change') 通知业务逻辑，两件事互不替代
  //      （change 是"值变了请处理"，这里是"按钮的字要重画"）。
  // 劫持在实例上而不是 `HTMLSelectElement.prototype`：后者会动到全站每一个
  // select，包括没被增强过的，收益是零、风险是全站。
  const syncAccessor = (prop) => {
    const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, prop);
    if (!desc || !desc.set) return;
    Object.defineProperty(sel, prop, {
      configurable: true,
      enumerable: true,
      get() { return desc.get.call(this); },
      set(v) {
        desc.set.call(this, v);
        // 原生 setter 对**不合法的值**是"忽略"（不是抛错、也不是清零）：
        // 那样按钮该显示的是当前真实那一项，sync() 读 selectedIndex 正好对上。
        sync();
      },
    });
  };
  syncAccessor('value');
  syncAccessor('selectedIndex');

  const observer = new MutationObserver(sync);
  controls.set(sel, { observer, wrap, list });
  observer.observe(sel, {
    childList: true, subtree: true, attributes: true,
    attributeFilter: ['selected', 'disabled', 'hidden', 'label', 'aria-label'],
  });
  sync();
}

export function applyPicks(root = document) {
  // 新表单在日间也要能换行显示长选项，其他页面仍保留日间的原生选择器。
  const scope = document.documentElement.dataset.theme === 'night' ? '' : '.ui-dialog ';
  root.querySelectorAll(scope + 'select.ctl:not([data-fv-pick])').forEach(enhanceSelect);
}

function restoreSelect(sel) {
  const control = controls.get(sel);
  if (!control) return;
  const { observer, wrap, list } = control;
  if (active?.sel === sel) closeActive();
  observer.disconnect();
  controls.delete(sel);
  list.remove();
  if (sel.parentNode === wrap) wrap.replaceWith(sel);
  else wrap.remove();
  delete sel.value;
  delete sel.selectedIndex;
  delete sel.dataset[MARK];
}

export function restorePicks(root = document) {
  closeActive();
  root.querySelectorAll('[data-fv-pick]').forEach(sel => {
    if (!sel.closest('.ui-dialog')) restoreSelect(sel);
  });
}

// 浮层位于 body 或 dialog，按钮随视图移除时它不会自动消失。
// 同一批变更中移动的控件按最终位置处理，避免误拆路由当帧已增强的 select。
export function watchPicks() {
  function collect(node, selector, found) {
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    if (node.matches(selector)) found.add(node);
    if (node.childElementCount) node.querySelectorAll(selector).forEach(el => found.add(el));
  }
  new MutationObserver(records => {
    const removed = new Set();
    const added = new Set();
    for (const record of records) {
      for (const node of record.removedNodes) collect(node, 'select[data-fv-pick]', removed);
      for (const node of record.addedNodes) collect(node, 'select.ctl', added);
    }
    for (const sel of removed) {
      const control = controls.get(sel);
      if (!control) continue;
      if (sel.parentNode !== control.wrap) restoreSelect(sel);
      else if (!sel.isConnected) {
        if (active?.sel === sel) closeActive();
        control.list.remove();
      }
    }
    const night = document.documentElement.dataset.theme === 'night';
    for (const sel of added) {
      if (!sel.isConnected) continue;
      const control = controls.get(sel);
      if (!night && !sel.closest('.ui-dialog')) {
        if (control) restoreSelect(sel);
      } else if (!control) enhanceSelect(sel);
      else {
        const host = sel.closest('dialog') || document.body;
        if (control.list.parentNode !== host) host.appendChild(control.list);
      }
    }
  }).observe(document.body, { childList: true, subtree: true });
}
