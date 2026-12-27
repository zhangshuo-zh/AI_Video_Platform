import { visualArea, watchVisualArea } from './ui/visual-area.js';

// 先给操作按钮让位。两侧都不够高时，用较宽裕的一侧并允许菜单内部滚动。
function place(button, menu, area) {
  const r = button.getBoundingClientRect();
  const edge = 8, gap = 4;
  const right = Math.min(area.right, document.documentElement.clientWidth) - edge;
  const left = area.left + edge, top = area.top + edge, bottom = area.bottom - edge;
  const below = bottom - r.bottom - gap;
  const above = r.top - top - gap;
  menu.style.maxWidth = `${Math.max(0, right - left)}px`;
  menu.style.maxHeight = `${Math.max(0, bottom - top)}px`;
  const up = menu.offsetHeight > below && above > below;
  const room = up ? above : below;
  // 极矮的可见区至少保留一个可点的选项。
  menu.style.maxHeight = `${Math.min(bottom - top, Math.max(room, 56))}px`;
  const y = up ? r.top - gap - menu.offsetHeight : r.bottom + gap;
  menu.style.top = `${Math.max(top, Math.min(y, bottom - menu.offsetHeight))}px`;
  menu.style.left = `${Math.max(left, Math.min(r.right, right) - menu.offsetWidth)}px`;
}

/** 每个列表只挂一个行菜单。采用项目中心的 .row-menu，避免被滚动表格与卡片裁切。 */
export function bindRowMenu(list, menu, { trigger, items, choose, signal }) {
  let owner, stopWatching;

  function close(restore = false) {
    if (!owner) return;
    const button = owner;
    owner = null;
    stopWatching?.();
    stopWatching = null;
    button.setAttribute('aria-expanded', 'false');
    menu.hidden = true;
    menu.replaceChildren();
    if (restore && button.isConnected) button.focus({ preventScroll: true });
  }

  const enabled = () => [...menu.querySelectorAll('[role="menuitem"]:enabled')];

  function open(button, last = false) {
    if (owner === button) return close(true);
    close();
    const html = items(button);
    if (!html) return;
    owner = button;
    button.setAttribute('aria-expanded', 'true');
    menu.setAttribute('aria-label', button.getAttribute('aria-label'));
    menu.innerHTML = html;
    menu.hidden = false;
    place(button, menu, visualArea());
    stopWatching = watchVisualArea(area => {
      if (!button.isConnected || !button.getClientRects().length) return close();
      place(button, menu, area);
    }, signal);
    menu.scrollTop = last ? menu.scrollHeight : 0;
    enabled().at(last ? -1 : 0)?.focus({ preventScroll: true });
  }

  list.addEventListener('click', (e) => {
    const button = e.target.closest(trigger);
    if (button) open(button);
  }, { signal });
  list.addEventListener('keydown', (e) => {
    const button = e.target.closest(trigger);
    if (!button || e.defaultPrevented || e.altKey || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    open(button, e.key === 'ArrowUp');
  }, { signal });

  menu.addEventListener('keydown', (e) => {
    // 长按打开菜单的按键时，不让重复事件继续触发第一项。
    if (e.repeat && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      return;
    }
    if (e.key === 'Tab') return close(true);
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      return close(true);
    }
    const controls = enabled();
    const idx = controls.indexOf(document.activeElement);
    const next = { ArrowUp: idx - 1, ArrowDown: idx + 1, Home: 0, End: controls.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    controls[(next + controls.length) % controls.length]?.focus();
  }, { signal });

  menu.addEventListener('click', (e) => {
    const item = e.target.closest('[role="menuitem"]:enabled');
    if (!item || !owner) return;
    const button = owner;
    close(true);
    choose(item, button);
  }, { signal });

  function dismiss(e) {
    if (owner && !menu.contains(e.target) && !owner.contains(e.target)) close();
  }
  document.addEventListener('pointerdown', dismiss, { signal });
  document.addEventListener('focusin', dismiss, { signal });
  window.addEventListener('resize', () => close(true), { signal });
  window.addEventListener('scroll', (e) => {
    if (owner && e.target !== window.visualViewport && !menu.contains(e.target)) close(true);
  }, { capture: true, signal });
  signal.addEventListener('abort', () => close(), { once: true });
}
