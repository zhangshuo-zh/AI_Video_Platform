/**
 * 有序列表与画廊共用手柄。拖到哪一项就占据它的位置，保存成功前不挪动 DOM。
 * 只接管手柄，普通行点击、文本选择、复选框和触屏滚动仍由浏览器处理。
 */
export function bindListReorder(list, { row, handle, canMove, move, signal }) {
  const rows = [...list.querySelectorAll(row)];
  let drag = null;
  let skipClick = false;
  let scrollFrame;

  const mark = (target) => {
    if (drag.target === target) return;
    if (drag.target) delete drag.target.dataset.insert;
    drag.target = target;
    if (target) target.dataset.insert = rows.indexOf(target) < rows.indexOf(drag.source) ? 'before' : 'after';
  };

  const hitTest = () => {
    const target = document.elementFromPoint(drag.x, drag.y)?.closest(row);
    mark(target && target !== drag.source && rows.includes(target) ? target : null);
  };

  const scroll = () => {
    if (!drag?.active) return;
    const dy = drag.y < 64 ? -10 : drag.y > innerHeight - 48 ? 10 : 0;
    if (!dy) return;
    const before = scrollY;
    window.scrollBy({ top: dy, behavior: 'instant' });
    if (before !== scrollY) {
      hitTest();
      scrollFrame = requestAnimationFrame(scroll);
    }
  };

  const cancel = () => {
    if (!drag) return;
    cancelAnimationFrame(scrollFrame);
    mark(null);
    delete drag.source.dataset.moving;
    delete list.dataset.dragging;
    if (drag.button.hasPointerCapture(drag.id)) drag.button.releasePointerCapture(drag.id);
    drag = null;
  };

  list.addEventListener('pointerdown', (e) => {
    if (e.isPrimary) skipClick = false;
    const button = e.target.closest(handle);
    if (!button || e.button !== 0 || !e.isPrimary || drag || !canMove()) return;
    button.focus({ preventScroll: true });
    button.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, button, source: button.closest(row), startX: e.clientX, startY: e.clientY };
  }, { signal });

  // 卡片跨列悬浮的位移可能让浏览器提前交回指针。仍按同一指针的按键状态追踪，
  // 只有在列表的有效目标上主动松手才提交。切窗、系统取消和离页直接清理。
  window.addEventListener('pointermove', (e) => {
    if (e.pointerId !== drag?.id) return;
    if (!(e.buttons & 1)) return cancel();
    if (!drag.active) {
      if (Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) < 7) return;
      drag.active = true;
      skipClick = true;
      drag.source.dataset.moving = 'true';
      list.dataset.dragging = 'true';
    }
    drag.x = e.clientX;
    drag.y = e.clientY;
    hitTest();
    cancelAnimationFrame(scrollFrame);
    scrollFrame = requestAnimationFrame(scroll);
  }, { signal });

  window.addEventListener('pointerup', (e) => {
    if (e.pointerId !== drag?.id) return;
    if (drag.active) {
      drag.x = e.clientX;
      drag.y = e.clientY;
      hitTest();
    }
    const { source, target, button } = drag;
    cancel();
    if (target && canMove()) move(source, target, button);
  }, { signal });

  // 释放指针后浏览器会再派一次 click。禁止这次 click 打开菜单或误点其他操作。
  list.addEventListener('click', (e) => {
    if (skipClick && e.detail) {
      e.preventDefault();
      e.stopImmediatePropagation();
      skipClick = false;
    }
  }, { capture: true, signal });
  window.addEventListener('pointercancel', (e) => { if (e.pointerId === drag?.id) cancel(); }, { signal });
  window.addEventListener('blur', cancel, { signal });
  signal.addEventListener('abort', cancel, { once: true });

  list.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drag) {
      e.preventDefault();
      skipClick = true;
      cancel();
      return;
    }
    const button = e.target.closest(handle);
    if (!button || !e.altKey || e.ctrlKey || e.metaKey || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    if (e.repeat || drag || !canMove()) return;
    const source = button.closest(row);
    const target = rows[rows.indexOf(source) + (e.key === 'ArrowUp' ? -1 : 1)];
    if (target) move(source, target, button);
  }, { signal });
}
