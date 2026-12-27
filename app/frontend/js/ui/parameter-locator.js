import { fitDialogArea, followsField, revealField, visualArea, watchVisualArea } from './visual-area.js';

// 目录只定位现有控件，不复制密码、路径值或另建一份草稿。
// 原卡片会在保存、扫描和重试后整块替换，定位时按当下的参数名重新取行。
const groups = {
  paths: { label: '本地运行时路径', selector: '#mc-runtime-paths', attr: 'data-rp' },
  secrets: { label: '供应商密钥', selector: '#mc-secret-values', attr: 'data-sv' },
  gc: { label: '废片清理预览', selector: '#mc-gc-cleaner' },
};

export function mountParameterLocator(root, signal) {
  const host = root.querySelector('.ops-settings');
  if (!host?.querySelector('.mt-card')) return;
  const nav = document.createElement('nav');
  nav.className = 'parameter-locator';
  nav.setAttribute('aria-label', '快速定位参数');
  nav.innerHTML = `
    <span>定位</span>
    <button type="button" data-locate="paths">路径</button>
    <button type="button" data-locate="secrets">密钥</button>
    <button type="button" data-locate="gc">清理预览</button>
    <button type="button" data-locate="drafts" hidden></button>`;
  const dialog = document.createElement('dialog');
  dialog.className = 'asset-reference-dialog parameter-index';
  dialog.setAttribute('aria-labelledby', 'parameter-title');
  dialog.innerHTML = `<header><h2 id="parameter-title"></h2>
    <button class="btn" type="button" data-close>关闭</button></header>
    <div class="parameter-options"></div>`;
  host.querySelector('.page-head').after(nav, dialog);

  const find = group => host.querySelector(group.selector)
    || host.querySelector(`[data-retry-section="${group.label}"]`);
  const draft = row => {
    const input = row.querySelector('[data-rp-input]');
    return input && input.value !== input.defaultValue;
  };
  const drafts = () => [...host.querySelectorAll('[data-rp]')].filter(draft);
  const syncCards = () => {
    for (const [key, group] of Object.entries(groups)) {
      const button = nav.querySelector(`[data-locate="${key}"]`);
      const card = find(group);
      button.hidden = !card;
      if (group.attr && card?.querySelector(`[${group.attr}]`)) button.setAttribute('aria-haspopup', 'dialog');
      else button.removeAttribute('aria-haspopup');
    }
  };
  const syncDrafts = () => {
    const count = drafts().length;
    const button = nav.querySelector('[data-locate="drafts"]');
    button.hidden = !count;
    if (button.textContent === `未保存 ${count}`) return;
    button.textContent = `未保存 ${count}`;
    button.setAttribute('aria-label', `定位下一项未保存路径，共 ${count} 项`);
  };
  // 键盘压缩可见视口、连续保存的通知堆叠时，将输入和本行操作一起留在可见区。
  const reveal = input => {
    if (!input || !nav.offsetHeight) return;
    const toasts = document.querySelector('.toast-host:not(:empty)');
    revealField(input, visualArea(), {
      header: nav.getBoundingClientRect().bottom, footer: toasts?.getBoundingClientRect().top,
    });
  };
  const jump = (target, edit = false) => {
    if (!target) return;
    const input = target.matches('[data-rp]') && target.querySelector('[data-rp-input]');
    const field = edit && input;
    if (!field) target.tabIndex = -1;
    (field || target).focus({ preventScroll: true });
    target.scrollIntoView({ block: 'start', inline: 'nearest' });
    reveal(input);
  };
  let lastDraft;
  nav.addEventListener('click', event => {
    const key = event.target.closest('[data-locate]')?.dataset.locate;
    if (!key) return;
    if (key === 'drafts') {
      const rows = drafts();
      const next = rows[rows.findIndex(row => row.dataset.rp === lastDraft) + 1] || rows[0];
      lastDraft = next?.dataset.rp;
      return jump(next);
    }
    const group = groups[key];
    const card = find(group);
    const rows = group.attr && card?.querySelectorAll(`[${group.attr}]`);
    if (!rows?.length) return jump(card);
    dialog.querySelector('h2').textContent = group.label;
    const choices = [...rows].map(row => {
      const item = document.createElement('button');
      item.type = 'button';
      const name = row.getAttribute(group.attr);
      item.dataset.parameter = name;
      item.textContent = row.querySelector('b').textContent;
      const state = document.createElement('span');
      const status = row.querySelector('.chip').textContent;
      if (group === groups.secrets) state.textContent = status;
      else if (!row.querySelector('[data-rp-input]')) state.textContent = '环境变量优先';
      else state.textContent = draft(row) ? '继续编辑' : `编辑 · ${status}`;
      item.append(state);
      item.onclick = () => {
        dialog.close();
        const latest = find(group);
        jump(latest?.querySelector(`[${group.attr}="${CSS.escape(name)}"]`) || latest, true);
      };
      return item;
    });
    dialog.querySelector('.parameter-options').replaceChildren(...choices);
    dialog.showModal();
  });
  dialog.addEventListener('click', event => {
    if (event.target === dialog || event.target.closest('[data-close]')) dialog.close();
  });
  const sync = () => { syncCards(); syncDrafts(); };
  const changes = new MutationObserver(sync);
  changes.observe(host, { childList: true });
  host.addEventListener('input', event => {
    if (event.target.matches('[data-rp-input]')) syncDrafts();
  }, { signal });
  const align = (area, previous) => {
    fitDialogArea(host, area);
    const current = document.activeElement;
    if (!host.contains(current)) return;
    if (current.matches('[data-rp-input]') && followsField(current, previous, area)) reveal(current);
    if (current.matches('[data-sv-input]')) {
      revealField(current, area, { scroller: current.closest('dialog'), actions: current.nextElementSibling });
    }
  };
  watchVisualArea(align, signal);
  align(visualArea());
  signal.addEventListener('abort', () => changes.disconnect(), { once: true });
  sync();
}
