/** 触屏和窄窗口复用已经按权限构建的导航。保持同一份按钮、高亮、事件与路由守卫。 */
export function setupModuleSheet() {
  const trigger = document.getElementById('module-menu');
  const sheet = document.getElementById('module-sheet');
  const nav = document.getElementById('nav');
  const sidebar = document.getElementById('sidebar');
  let source;
  const compact = matchMedia('(max-width: 860px)');
  const restore = () => {
    if (sheet.open) return;
    trigger.setAttribute('aria-expanded', 'false');
    if (sheet.contains(nav)) sidebar.append(nav);
    if (source?.isConnected && !compact.matches) source.focus({ preventScroll:true });
    source = null;
  };
  const close = () => {
    if (sheet.open) sheet.close();
    restore();
  };
  const open = (item) => {
    if (sheet.open || !nav.childElementCount || !document.getElementById('gate').hidden) return;
    source = item;
    sheet.append(nav);
    sheet.showModal();
    trigger.setAttribute('aria-expanded', 'true');
    const current = item?.closest('.nav-group')?.querySelector('.sub') || nav.querySelector('.nav-item.on') || nav.querySelector('.nav-item');
    current?.focus({ preventScroll: true });
    current?.scrollIntoView({ block: 'center' });
  };
  trigger.addEventListener('click', () => open());
  // 方向键仍可直达任一模块的二级页，不依赖悬停或提前切换当前页。
  nav.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight' && !sheet.open && e.target.matches('.nav-group > .nav-item')) {
      e.preventDefault();
      open(e.target);
    }
    if (e.key === 'ArrowLeft' && sheet.open) close();
  });
  sheet.addEventListener('close', restore);
  sheet.addEventListener('cancel', e => {
    e.preventDefault();
    close();
  });
  sheet.addEventListener('click', e => {
    if (e.target.closest('.nav-item,.sub,[data-menu-close]')) close();
    else if (e.target === sheet) {
      const r = sheet.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close();
    }
  }, true);
  compact.addEventListener('change', close);
  window.addEventListener('app:unauthorized', close);
}
