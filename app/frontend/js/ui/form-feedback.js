/** 校验由各业务按自己的字段规则完成。这里只负责提示、定位和清理。 */
const active = new WeakMap();
let serial = 0;

function scopeOf(field) {
  return field.closest('.modal,dialog,.drawer') || field.closest('form,.view,main') || field.ownerDocument;
}

export function clearFieldError(scope) {
  active.get(scope)?.clear();
}

// 轮询整体替换表单时，在同一组新控件上恢复标记，不主动滚动或抢走焦点。
export function restoreFieldError(container) {
  const state = active.get(scopeOf(container));
  if (!state?.field.id || (state.field.isConnected && state.summary?.isConnected)) return;
  const find = el => el?.id && container.querySelector('#' + CSS.escape(el.id));
  const input = find(state.field);
  if (input) fieldError(input, state.message, find(state.summary), [], false);
}

/** summary 保留既有提交区的错误出口。额外的关联输入（如入点和出点）也能解除提示。 */
export function fieldError(field, message, summary, related = [], moveFocus = true) {
  if (!field) {
    if (summary) { summary.textContent = message; summary.hidden = false; }
    return;
  }
  const scope = scopeOf(field);
  clearFieldError(scope);
  for (let p = field.parentElement; p && p !== scope; p = p.parentElement) {
    if (p.matches('details')) p.open = true;
  }
  const wrap = field.closest('.fv-pick');
  const control = wrap?.querySelector('.fv-pick-btn') || field;
  const host = wrap || field;
  const anchor = host.closest('.row,.cost-confirm,.season-eps,.emp-pair,.as-actions') || host;
  const wasHidden = summary?.hidden;
  if (summary) {
    summary.hidden = false;
    summary.textContent = message;
  }
  // 长表单的总提示可能远在几屏之外。就近补一行，不打散原有两列网格。
  const rect = control.getBoundingClientRect();
  const box = summary?.id && summary.getBoundingClientRect();
  const near = box?.height && box.top - rect.bottom < 116 && rect.top - box.bottom < 96 &&
    box.left - rect.right < 48 && rect.left - box.right < 48;
  const note = near ? summary : document.createElement('span');
  if (!near) {
    note.className = 'field-issue';
    note.id = `form-issue-${++serial}`;
    note.textContent = message;
    note.setAttribute('role', 'alert');
    anchor.after(note);
  }
  const targets = [...new Set([field, control])];
  const old = targets.map(el => el.getAttribute('aria-invalid'));
  const described = targets.map(el => (el.getAttribute('aria-describedby') || '').split(/\s+/).includes(note.id));
  for (const el of targets) {
    el.setAttribute('aria-invalid', 'true');
    const ids = new Set((el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
    ids.add(note.id);
    el.setAttribute('aria-describedby', [...ids].join(' '));
  }
  const listeners = new AbortController();
  const clear = () => {
    listeners.abort();
    active.delete(scope);
    targets.forEach((el, i) => {
      if (old[i] == null) el.removeAttribute('aria-invalid');
      else el.setAttribute('aria-invalid', old[i]);
      if (!described[i]) {
        const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(id => id && id !== note.id);
        if (ids.length) el.setAttribute('aria-describedby', ids.join(' '));
        else el.removeAttribute('aria-describedby');
      }
    });
    if (!near) note.remove();
    if (summary?.textContent === message) {
      summary.textContent = '';
      if (wasHidden) summary.hidden = true;
    }
  };
  active.set(scope, {clear, field, message, summary});
  for (const el of [field, ...related]) {
    el?.addEventListener('input', clear, { signal: listeners.signal });
    el?.addEventListener('change', clear, { signal: listeners.signal });
  }
  // 提交期间某些弹窗临时 inert，等待调用方 finally 恢复后再定位。
  const reveal = () => {
    if (listeners.signal.aborted || !control.isConnected || control.closest('[hidden],[inert]')) return;
    const target = control.disabled ? note : control;
    if (control.disabled) note.tabIndex = -1;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
  };
  if (!moveFocus) return;
  if (control.closest('[inert]')) queueMicrotask(reveal);
  else reveal();
}
