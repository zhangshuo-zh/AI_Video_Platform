/** One shared gate for navigation and context changes. Views own their save operation. */
import { bindModalDismiss } from './util.js';
let session = null;
let pending = null;
export function setEditSession(value, signal) {
  session = value;
  signal?.addEventListener('abort', () => { if (session === value) session = null; }, {once:true});
}
export function resumeEditSession() {
  session?.resume?.();
}
export function hasUnsavedEdits() {
  return !!session?.dirty();
}
// 弹窗可以叠在主编辑器上，不能用它替换主编辑会话。路由卸载和弹窗关闭均释放检查。
const transient = new Set();
export function watchUnload(check, signal) {
  const stop = () => {
    transient.delete(check);
    signal?.removeEventListener('abort', stop);
  };
  if (!signal?.aborted) {
    transient.add(check);
    signal?.addEventListener('abort', stop, { once: true });
  }
  return stop;
}
export function resetUnloadChecks() {
  transient.clear();
}
window.addEventListener('beforeunload', event => {
  if (!hasUnsavedEdits() && ![...transient].some(check => check())) return;
  event.preventDefault();
  event.returnValue = '';
});
export function guardEdit(target) {
  if (!hasUnsavedEdits() || session.matches(target)) return Promise.resolve(true);
  if (pending) return pending.then(ok => ok && guardEdit(target));
  const active = session;
  if (active.confirmDiscard) {
    pending = active.confirmDiscard().then((ok) => {
      if (session === active) {
        if (ok) active.discard();
        else active.cancel?.();
      }
      return ok;
    }).finally(() => { pending = null; });
    return pending;
  }
  pending = new Promise((resolve) => {
    const host = document.createElement('div');
    host.className = 'modal';
    host.innerHTML = `<div class="modal-box"><div class="modal-head neutral">文档尚未保存</div><div class="modal-body"><p>离开前如何处理当前改动？</p><p role="status" data-edit-error></p></div><div class="modal-actions"><button class="btn" data-cancel>取消</button><button class="btn" data-discard>丢弃</button><button class="btn primary" data-save>保存后离开</button></div></div>`;
    if (active.keep && !target.logout) {
      const keep = document.createElement('button');
      keep.className = 'btn';
      keep.textContent = '暂存并离开';
      keep.dataset.keep = '';
      keep.onclick = () => {
        if (busy || session !== active) return;
        if (active.keep()) done(true);
        else host.querySelector('[data-edit-error]').textContent = '暂存未完成，请等待保存结束或复制内容后重试。';
      };
      host.querySelector('[data-save]').before(keep);
    }
    document.body.append(host);
    const done = (ok) => {
      host.remove();
      // 模态观察器在本轮微任务解除背景 inert，此前 focus() 会被浏览器忽略。
      if (!ok) queueMicrotask(() => { if (session === active) active.cancel?.(); });
      resolve(ok);
    };
    let busy = false;
    const cancel = () => { if (!busy) done(false); };
    host.querySelector('[data-cancel]').onclick = cancel;
    host.querySelector('[data-discard]').onclick = () => {
      if (busy || session !== active || active.busy?.()) {
        host.querySelector('[data-edit-error]').textContent = '保存中，请稍后再试。';
        return;
      }
      active.discard();
      done(true);
    };
    host.querySelector('[data-save]').onclick = async () => {
      if (busy || session !== active) return;
      busy = true;
      host.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      try {
        await active.save();
        if (session === active && !active.dirty()) { done(true); return; }
        host.querySelector('[data-edit-error]').textContent = '文档尚未全部保存，请重试或取消。';
      } catch (err) { host.querySelector('[data-edit-error]').textContent = err.message; }
      busy = false;
      host.querySelectorAll('button').forEach((b) => { b.disabled = false; });
    };
    bindModalDismiss(host, cancel);
    host.querySelector('[data-cancel]').focus();
  }).finally(() => { pending = null; });
  return pending;
}
