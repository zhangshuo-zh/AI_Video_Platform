import { escapeHtml as esc } from '../util.js';

export function room(parent, label, signal, className = '') {
  if (signal?.aborted || !parent?.isConnected || document.querySelector('dialog[open],.modal:not([hidden])')) return;
  const dialog = document.createElement('dialog');
  const controller = new AbortController();
  dialog.className = 'room4 ' + className;
  dialog.setAttribute('aria-label', label);
  dialog.innerHTML = `<header><h2>${esc(label)}</h2><button type="button" class="btn sm" autofocus>关闭</button></header><div class="r4-body"></div>`;
  parent.append(dialog);
  const close = () => {
    if (controller.signal.aborted) return;
    controller.abort();
    signal?.removeEventListener('abort', close);
    dialog.querySelectorAll('video').forEach(v => { v.pause(); v.removeAttribute('src'); v.load(); });
    if (dialog.open) dialog.close();
    dialog.remove();
  };
  dialog.querySelector('button').onclick = close;
  dialog.addEventListener('close', close);
  signal?.addEventListener('abort', close, { once:true });
  window.addEventListener('app:unauthorized', close, { once:true, signal:controller.signal });
  dialog.showModal();
  return { dialog, body: dialog.lastElementChild, close, signal:controller.signal };
}

export function isTyping(e) {
  return e.defaultPrevented || e.isComposing || e.keyCode === 229 || e.repeat ||
    e.metaKey || e.ctrlKey || e.altKey || e.target.isContentEditable ||
    e.target.closest('input,textarea,select,audio,video,[role=slider],[role=menu],[role=tablist],[role=combobox]') ||
    (e.code === 'Space' && e.target.closest('button,summary,a,[role=button]'));
}

export function moveFrame(v, direction, fps) {
  if (!v?.readyState || !Number.isFinite(v.duration) || !(fps > 0)) return;
  v.pause();
  v.currentTime = Math.max(0, Math.min(v.duration, (Math.floor(v.currentTime * fps + .001) + direction + .01) / fps));
}
