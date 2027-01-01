// 可见范围和 getBoundingClientRect 同用布局视口坐标。软键盘可能只平移这一范围。
export function visualArea() {
  const view = window.visualViewport;
  const width = view?.width || window.innerWidth;
  const height = view?.height || window.innerHeight;
  const top = view?.offsetTop || 0;
  const left = view?.offsetLeft || 0;
  return { top, bottom: top + height, left, right: left + width, width, height, scale: view?.scale || 1 };
}

// Safari 收放工具栏时 resize 与 scroll 可能在同一帧出现。卸载时也取消待执行帧。
export function watchVisualArea(callback, signal) {
  const view = window.visualViewport;
  let frame = null, previous = visualArea();
  function schedule() {
    if (frame !== null) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      const current = visualArea();
      callback(current, previous);
      previous = current;
    });
  }
  function stop() {
    window.removeEventListener('resize', schedule);
    view?.removeEventListener('resize', schedule);
    view?.removeEventListener('scroll', schedule);
    signal?.removeEventListener('abort', stop);
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
  }
  if (signal?.aborted) return stop;
  window.addEventListener('resize', schedule);
  view?.addEventListener('resize', schedule);
  view?.addEventListener('scroll', schedule);
  signal?.addEventListener('abort', stop, { once: true });
  return stop;
}

// 通用弹窗共享一次视口监听。专用编辑器继续使用各自的定位与键盘策略。
export function followOverlayArea() {
  const root = document.documentElement;
  const layout = (area, previous) => {
    const limited = area.scale === 1 && (area.top > 0 || area.height < innerHeight - 1);
    const field = document.activeElement;
    const scroller = field?.closest('.modal-body,.ui-panel-body,.drawer-body,.gate[data-scene]');
    const follow = limited && scroller && !field.closest('#job-modal,.pcost-dialog')
      && field.matches('input,textarea,[contenteditable=true]') && followsField(field, previous, area);
    if (limited) {
      root.style.setProperty('--layer-top', area.top + 'px');
      root.style.setProperty('--layer-bottom', Math.max(0, innerHeight - area.bottom) + 'px');
      root.style.setProperty('--layer-height', area.height + 'px');
    } else {
      root.style.removeProperty('--layer-top');
      root.style.removeProperty('--layer-bottom');
      root.style.removeProperty('--layer-height');
    }
    root.toggleAttribute('data-layer-tight', area.scale === 1 && area.height < 240);
    if (follow) {
      const box = scroller.closest('.modal-box,.bd-form');
      const scrollBox = box && getComputedStyle(box).overflowY === 'auto' ? box : scroller;
      const actions = scroller.querySelector('#gate-submit');
      revealField(field, area, { scroller:scrollBox, actions });
    }
  };
  layout(visualArea());
  return watchVisualArea(layout);
}

// 只在可见区小于布局视口时约束弹层，放大阅读时保留浏览器原生平移。
export function fitDialogArea(host, area) {
  const limited = area.scale === 1 && (area.top > 0 || area.height < innerHeight - 1);
  if (limited) {
    host.style.setProperty('--dialog-top', area.top + 'px');
    host.style.setProperty('--dialog-end', Math.max(0, innerHeight - area.bottom) + 'px');
    host.style.setProperty('--dialog-height', area.height + 'px');
  } else {
    host.style.removeProperty('--dialog-top');
    host.style.removeProperty('--dialog-end');
    host.style.removeProperty('--dialog-height');
  }
  return limited;
}

// 用户已经滑到别处时，不因工具栏回弹强制跳回。横竖屏互换后重新定位。
export function followsField(field, previous, area) {
  if (!previous || previous.width !== area.width) return true;
  const rect = field.getBoundingClientRect();
  return rect.bottom > previous.top && rect.top < previous.bottom;
}

// 只滚动承载输入框的这一层。可见时保持原位置，不在缩放时跟随焦点。
export function revealField(field, area, { scroller = window, header = 0, footer = Infinity, actions } = {}) {
  if (area.scale !== 1 || !field.getClientRects().length) return;
  const bounds = scroller === window ? null : scroller.getBoundingClientRect();
  const top = Math.max(area.top, bounds?.top ?? 0, header) + 6;
  const bottom = Math.min(area.bottom, bounds?.bottom ?? Infinity, footer) - 8;
  const rect = field.getBoundingClientRect();
  if (bottom <= top) return;
  // 能放下就一起露出操作按钮，极短横屏优先保住正在编辑的字段。
  const end = actions?.getBoundingClientRect().bottom ?? rect.bottom;
  const target = end - rect.top <= bottom - top ? end : rect.bottom;
  const dy = rect.top < top ? rect.top - top : Math.max(0, Math.min(target - bottom, rect.top - top));
  if (Math.abs(dy) >= 0.5) scroller.scrollBy({ top: dy, behavior: 'instant' });
}
