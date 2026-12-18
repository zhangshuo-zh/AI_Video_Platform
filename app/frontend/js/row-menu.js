/** 每个列表只挂一个行菜单。采用项目中心的 .row-menu，避免被滚动表格与卡片裁切。 */
export function bindRowMenu(list, menu, { trigger, items, choose, signal }) {
  let owner;

  function close(restore = false) {
    if (!owner) return;
    const button = owner;
    owner = null;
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
    const r = button.getBoundingClientRect();
    const edge = 8;
    menu.style.maxHeight = `${innerHeight - 2 * edge}px`;
    menu.style.left = `${Math.max(edge, Math.min(r.right - menu.offsetWidth, innerWidth - edge - menu.offsetWidth))}px`;
    const y = r.bottom + edge + menu.offsetHeight <= innerHeight - edge
      ? r.bottom + edge : r.top - edge - menu.offsetHeight;
    menu.style.top = `${Math.max(edge, Math.min(y, innerHeight - edge - menu.offsetHeight))}px`;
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
    if (owner && e.target !== menu) close(true);
  }, { capture: true, signal });
  signal.addEventListener('abort', () => close(), { once: true });
}
