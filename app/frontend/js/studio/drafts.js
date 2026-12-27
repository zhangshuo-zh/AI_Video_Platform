/** 未提交内容只在当前标签页保存。复用工作区的账号隔离、过期和退出清理。 */
import { confirmDanger } from '../util.js';
import { watchUnload } from '../edit-session.js';
import { shelf } from './memory.js';
import { store } from '../store.js';

export function tabDraft(kind, ...ids) {
  const uid = store.user?.id;
  const box = shelf('draft-' + kind, [uid, ...ids], { tab: true });
  let warned = false;
  return {
    read: () => uid === store.user?.id ? box.read() : null,
    write(value) {
      if (!uid || uid !== store.user?.id) return false;
      const ok = box.write(value);
      if (value && !ok && !warned) draftNotice('浏览器暂存不可用，刷新前请复制或保存内容。');
      warned = !ok;
      return ok;
    },
  };
}

export function draftNotice(text, kind = 'warn') {
  window.dispatchEvent(new CustomEvent('app:toast', { detail: { text, kind } }));
}

// 窗口回到前台时不从存储反写 DOM。恢复和删除都由当前表单的按钮触发。
export function offerDraft(host, resume, discard, message = '本标签页有未提交的草稿。') {
  if (!host) return;
  const line = document.createElement('div');
  line.className = 'draft-offer';
  const label = document.createElement('span');
  label.textContent = message;
  line.append(label);
  for (const [title, action, name] of [['恢复草稿', resume, 'resume'], ['删除草稿', discard, 'drop']]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn xs';
    button.dataset.draftAction = name;
    button.textContent = title;
    button.onclick = async () => {
      if (name === 'drop' && !(await confirmDanger({
        title: '删除本标签页的草稿？', body: '未提交的这份内容将无法恢复。已保存的数据不受影响。',
        okText: '删除草稿', returnFocus: button,
      }))) return;
      if (line.isConnected && action() !== false) line.remove();
    };
    line.append(button);
  }
  host.prepend(line);
  return line;
}

// 仅绑定调用方逐项列出的文字输入。复选、文件、密钥、费用确认与隐藏字段不参与。
export function textDraft({ box, fields, host, restored, signal }) {
  const inputs = fields.filter(el => el && (el.matches('textarea') ||
    (el.tagName === 'INPUT' && ['text', 'number'].includes(el.type))));
  const key = el => el.id || el.name;
  const read = () => Object.fromEntries(inputs.map(el => [key(el), el.value]));
  const initial = read();
  const controller = new AbortController();
  let stored = false;
  let warn = false;
  let offer;
  const save = () => {
    const values = read();
    const changed = inputs.some(el => values[key(el)] !== initial[key(el)]);
    offer?.remove();
    stored = changed;
    const persisted = box.write(changed ? values : null);
    warn = changed && !persisted;
  };
  const saved = box.read();
  if (saved && inputs.some(el => typeof saved[key(el)] === 'string' && saved[key(el)] !== initial[key(el)])) {
    offer = offerDraft(host, () => {
      for (const el of inputs) {
        if (typeof saved[key(el)] === 'string') el.value = saved[key(el)];
      }
      restored?.();
      save();
      inputs[0]?.focus();
    }, () => { box.write(null); }, '本标签页有未提交的文字，请核对选项后再保存。');
  }
  const opts = { signal: controller.signal };
  watchUnload(() => stored && host?.isConnected, controller.signal);
  for (const el of inputs) el.addEventListener('input', save, opts);
  const dispose = () => {
    controller.abort();
    offer?.remove();
    signal?.removeEventListener('abort', dispose);
  };
  signal?.addEventListener('abort', dispose, { once: true });
  return {
    save,
    close() {
      if (stored && !warn) draftNotice('文字已暂存，重新打开此表单可恢复。', 'ok');
      dispose();
    },
    clear() { dispose(); box.write(null); },
    dispose,
  };
}
