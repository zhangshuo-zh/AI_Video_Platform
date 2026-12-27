import { followsField, revealField, visualArea, watchVisualArea } from './visual-area.js';

/** 在列表中循环定位已勾选的行。只移动焦点，绝不代替用户勾选或提交。 */
export function selectionTools(target, label) {
  return `<button type="button" class="btn sm selection-jump" aria-label="依次定位已选项">定位</button>
    <button type="button" class="btn sm selection-toggle" aria-controls="${target}" aria-expanded="false">${label}</button>`;
}

export function bindSelectionTools(bar, list, boxes, signal) {
  if (!bar || !list) return;
  const toggle = bar.querySelector('.selection-toggle');
  const jump = bar.querySelector('.selection-jump');
  const fields = bar.querySelector('.selection-fields');
  let stopWatching;
  const reset = () => {
    bar.classList.remove('selection-short');
    bar.style.removeProperty('--selection-top');
    bar.style.removeProperty('--selection-space');
  };
  const close = () => {
    stopWatching?.();
    stopWatching = null;
    reset();
    toggle.setAttribute('aria-expanded', 'false');
  };

  // 地址栏和键盘可能只改变可见区域。优先在栏内滚动，避免把用户拉回清单开头。
  const fit = (area, prior) => {
    const opening = !prior;
    if (area.scale !== 1 || !toggle.offsetHeight) return reset();
    const top = Math.max(52, area.top);
    const space = Math.max(0, area.bottom - top);
    // 放不下按钮行与一个输入框时，合为一层滚动，避免两层相互截获滑动。
    bar.classList.toggle('selection-short', space < 110);
    bar.style.setProperty('--selection-top', top + 'px');
    bar.style.setProperty('--selection-space', space + 'px');
    const active = document.activeElement;
    // 尚未吸顶时，键盘可能把整栏遮住。仅在展开或输入被新升起的键盘遮住时移页面。
    const blocked = prior?.scale === 1 && area.height < prior.height && fields.contains(active)
      && followsField(active, prior, area) && active.getBoundingClientRect().bottom > area.bottom;
    if (opening || blocked) {
      const over = bar.getBoundingClientRect().bottom - area.bottom;
      if (over > 0) window.scrollBy({ top: over, behavior: 'instant' });
    }
    if (!fields.contains(active)) return;
    for (const box of [fields, bar]) {
      if (box.scrollHeight > box.clientHeight) revealField(active, area, { scroller: box });
    }
  };
  let cursor;
  toggle.addEventListener('click', () => {
    if (toggle.getAttribute('aria-expanded') === 'true') return close();
    toggle.setAttribute('aria-expanded', 'true');
    fit(visualArea());
    stopWatching = watchVisualArea(fit, signal);
  });
  bar.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.defaultPrevented || toggle.getAttribute('aria-expanded') !== 'true') return;
    event.preventDefault();
    close();
    toggle.focus({preventScroll: true});
  });
  list.addEventListener('change', event => {
    if (event.target.matches(boxes)) {
      cursor = event.target;
      close();
    }
  });
  jump.addEventListener('click', () => {
    const items = [...list.querySelectorAll(boxes)].filter(box => box.checked && !box.disabled && !box.closest('[hidden]'));
    if (!items.length) return;
    close();
    cursor = items[(items.indexOf(cursor) + 1) % items.length];
    cursor.focus({preventScroll: true});
    cursor.scrollIntoView({block: 'center', inline: 'nearest'});
  });
  return close;
}
