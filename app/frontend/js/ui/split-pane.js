/** 工作区只保存主动调整的尺寸，窄窗的临时折叠不改变宽窗偏好。 */
const ranges = { left: [84, 360], right: [300, 440] };
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

export function splitter(side) {
  const label = side === 'left' ? '镜头列表' : '检查器';
  return `<div role="separator" class="ws-grip" tabindex="0" aria-label="调整${label}宽度"
    aria-orientation="vertical" data-resize="${side}" title="拖动或用方向键调整，双击复位"></div>`;
}

export function mountPanels(host, user, signal) {
  const layout = host.querySelector('.ws-layout');
  const key = `fv.panels.v1.${user}.${host.dataset.workspace}`;
  const pref = {};
  try {
    const value = JSON.parse(localStorage.getItem(key));
    for (const side of Object.keys(ranges)) {
      if (Number.isFinite(value?.[side])) pref[side] = value[side];
    }
  } catch { /* 存储关闭或损坏时用初始尺寸 */ }
  const save = () => {
    try { localStorage.setItem(key, JSON.stringify(pref)); } catch { /* 本页仍可调 */ }
  };
  const hidden = new Set();
  const hasLeft = !!layout.querySelector('.ws-left');
  const toggle = side => host.querySelector(`[data-panel-toggle="${side}"]`);
  const paint = () => {
    const width = layout.clientWidth;
    const defaults = width < 1310 ? { left: 92, right: 300 }
      : width < 1800 ? { left: 96, right: 320 } : { left: 238, right: 360 };
    let free = width - 560 - 16;
    const right = !hidden.has('right') && free >= 300;
    const left = hasLeft && !hidden.has('left') && width >= 1080 && free >= 84 + (right ? 300 : 0);
    for (const side of ['right', 'left']) {
      const [min, max] = ranges[side];
      const enabled = side === 'left' ? left : right;
      const cap = Math.max(min, Math.min(max, free - (side === 'right' && left ? 84 : 0)));
      const size = clamp(pref[side] ?? defaults[side], min, cap);
      if (enabled) free -= size;
      if (side === 'left') layout.toggleAttribute('data-compact', size < 186);
      layout.style.setProperty('--ws-' + side, size + 'px');
      layout.toggleAttribute('data-hide-' + side, !enabled);
      if (enabled && layout.dataset.drawer === side) delete layout.dataset.drawer;
      const grip = layout.querySelector(`[data-resize="${side}"]`);
      if (grip) {
        grip.setAttribute('aria-valuemin', min);
        grip.setAttribute('aria-valuemax', cap);
        grip.setAttribute('aria-valuenow', size);
      }
      toggle(side)?.setAttribute('aria-expanded', String(enabled || layout.dataset.drawer === side));
    }
  };
  for (const grip of layout.querySelectorAll('[data-resize]')) {
    const side = grip.dataset.resize;
    const factor = side === 'left' ? 1 : -1;
    const value = name => Number(grip.getAttribute('aria-value' + name));
    let drag;
    const set = size => { pref[side] = clamp(size, value('min'), value('max')); paint(); };
    grip.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      drag = { x: e.clientX, size: value('now'), id: e.pointerId };
      grip.setPointerCapture(e.pointerId);
    });
    grip.addEventListener('pointermove', e => {
      if (drag && drag.id === e.pointerId) set(drag.size + factor * (e.clientX - drag.x));
    });
    grip.addEventListener('lostpointercapture', () => { drag = null; save(); });
    grip.addEventListener('dblclick', () => { delete pref[side]; paint(); save(); });
    grip.addEventListener('keydown', e => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      set(value('now') + (e.key === 'ArrowLeft' ? -8 : 8) * factor);
      save();
    });
  }
  const closeDrawer = () => {
    const side = layout.dataset.drawer;
    if (!side) return;
    delete layout.dataset.drawer;
    paint();
    toggle(side)?.focus();
  };
  host.querySelectorAll('[data-panel-toggle]').forEach(button => {
    button.addEventListener('click', () => {
      const side = button.dataset.panelToggle;
      if (layout.dataset.drawer === side) return closeDrawer();
      delete layout.dataset.drawer;
      if (!layout.hasAttribute('data-hide-' + side)) hidden.add(side);
      else {
        hidden.delete(side);
        paint();
        if (layout.hasAttribute('data-hide-' + side)) layout.dataset.drawer = side;
      }
      paint();
    });
  });
  host.querySelector('[data-restore-panels]')?.addEventListener('click', () => {
    delete layout.dataset.drawer;
    hidden.clear();
    for (const side of Object.keys(pref)) delete pref[side];
    paint(); save();
  });
  host.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.isComposing) closeDrawer();
  });
  const observer = new ResizeObserver(paint);
  observer.observe(layout);
  window.addEventListener('resize', paint, { signal });
  signal.addEventListener('abort', () => observer.disconnect(), { once: true });
  paint();
}
