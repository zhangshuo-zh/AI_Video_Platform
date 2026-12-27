/** 分镜表与故事板画廊共用同一套可见操作、调序、复制与删除。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { bindModalDismiss, openModal, announce, confirmDanger, escapeHtml, run } from '../util.js';
import { refreshView } from '../router.js';
import { bindRowMenu } from '../row-menu.js';
import { bindListReorder } from '../list-reorder.js';

const popup = 'aria-haspopup="menu" aria-expanded="false" aria-controls="shot-list-menu"';

export function shotNumber(shot, sortable) {
  const seq = String(shot.seq).padStart(3, '0');
  if (!sortable) return seq;
  return `<button type="button" id="shot-sort-${shot.id}" class="shot-grip" data-shot-grip="${shot.id}"
    ${popup} aria-label="调整第 ${shot.seq} 镜的顺序" aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
    title="拖动或点击调序，也可按 Alt + ↑ / ↓"><span aria-hidden="true"></span>${seq}</button>`;
}

export function shotActions(shot, canWrite, canSubmit) {
  const id = shot.id;
  return `<div class="shot-actions" role="group" aria-label="第 ${shot.seq} 镜操作">
    ${canWrite ? `<button type="button" class="btn sm" data-edit-shot="${id}">编辑</button>` : ''}
    <button type="button" class="btn sm" data-shot-wb="${id}">镜头工作台</button>
    ${canSubmit ? `<button type="button" class="btn sm" data-gen-shot="${id}">生成</button>` : ''}
    ${canWrite ? `<button type="button" class="btn sm" id="shot-more-${id}" data-shot-more="${id}" ${popup}
      title="更多操作" aria-label="第 ${shot.seq} 镜更多操作"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-more"/></svg></button>` : ''}
  </div>`;
}

export function bindShotActions(root, { episodeId, shots }) {
  const list = root.querySelector('[data-shot-list]');
  const menu = root.querySelector('#shot-list-menu');
  if (!list || !menu) return;
  const controller = new AbortController();
  const { signal } = controller;
  const rows = [...list.querySelectorAll('[data-sid]')];
  const ids = shots.map((shot) => shot.id);
  const status = root.querySelector('#shot-order-status');
  const active = () => !signal.aborted && store.currentEpisodeId === episodeId && store.can('doc:write');
  const available = () => active() && !list.hasAttribute('aria-busy');

  const sortable = () => available() && !list.hasAttribute('data-filtered');

  async function save(button, label, write, success, focusId = button.id) {
    if (!available()) return;
    list.setAttribute('aria-busy', 'true');
    status.textContent = `${label}中…`;
    let conflict = false;
    try {
      const ok = await run(label, async () => {
        try { await write(); }
        catch (err) {
          conflict = err.status === 409;
          throw err;
        }
      });
      if (!active()) return;
      if (!ok && !conflict) {
        status.textContent = `${label}未确认，请刷新核对后重试。`;
        button.focus({ preventScroll: true });
        return;
      }
      // 保留原行和选择到写入完成。发生镜序冲突也重读本集，绝不在新顺序上自动重放。
      const message = conflict ? '镜序已变化，请核对最新顺序后重试。' : success;
      const restore = document.activeElement === button;
      await refreshView();
      if (store.currentEpisodeId !== episodeId) return;
      const result = root.querySelector('#shot-order-status');
      if (!result) return;
      result.textContent = message;
      announce(message);
      if (restore) {
        const anchor = root.querySelector(`#${focusId}`) || root.querySelector('#shot-new');
        anchor?.dispatchEvent(new CustomEvent('shots:locate', { bubbles:true }));
        anchor?.focus({ preventScroll: true });
        anchor?.scrollIntoView({ block: 'nearest' });
      }
    } finally {
      list.removeAttribute('aria-busy');
    }
  }

  const move = (source, target, button) => {
    if (!sortable() || !target || source === target) return;
    const from = rows.indexOf(source);
    const to = rows.indexOf(target);
    if (from < 0 || to < 0) return;
    const next = [...ids];
    next.splice(to, 0, ...next.splice(from, 1));
    return save(button, '调整镜序', () => api.reorderShots(episodeId, next, ids),
      `已将第 ${shots[from].seq} 镜移至第 ${to + 1} 镜`);
  };

  function destination(index, button) {
    const modal = document.createElement('div');
    modal.className = 'modal sb-destination';
    modal.hidden = true;
    modal.setAttribute('aria-labelledby', 'sb-move-title');
    modal.innerHTML = `<div class="modal-box">
      <div class="modal-head neutral" id="sb-move-title">移动第 ${shots[index].seq} 镜</div>
      <div class="modal-body">
        <p>${escapeHtml(shots[index].summary)}</p>
        <label for="sb-move-number">新镜号 · 1 到 ${rows.length}</label>
        <input id="sb-move-number" class="ctl" type="number" inputmode="numeric" required min="1"
          max="${rows.length}" step="1" value="${index + 1}" aria-describedby="sb-move-preview">
        <div id="sb-move-preview" role="status"></div>
      </div>
      <div class="modal-actions"><button type="button" class="btn" data-cancel>取消</button>
        <button type="button" class="btn primary" data-apply>确认移动</button></div>
    </div>`;
    menu.after(modal);
    const field = modal.querySelector('input');
    const confirm = modal.querySelector('[data-apply]');
    const preview = modal.querySelector('[role=status]');
    const rest = shots.filter((_, i) => i !== index);
    const close = () => { modal.hidden = true; modal.remove(); };
    const update = () => {
      const to = field.valueAsNumber - 1;
      const valid = field.validity.valid && Number.isInteger(to);
      confirm.disabled = !valid || to === index;
      preview.textContent = !valid ? `请输入 1 到 ${rows.length} 的整数` : to === index ? '请选择新的位置' :
        [rest[to-1] ? '上一镜 · ' + rest[to-1].summary : '移至最前',
          rest[to] ? '下一镜 · ' + rest[to].summary : '移至最后'].join('\n');
      return to;
    };
    bindModalDismiss(modal, close);
    modal.querySelector('[data-cancel]').onclick = close;
    field.oninput = update;
    field.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) confirm.click(); };
    confirm.onclick = () => {
      const to = update();
      if (confirm.disabled) return;
      close();
      button.focus({ preventScroll: true });
      move(rows[index], rows[to], button);
    };
    update();
    openModal(modal, field, button);
    field.select();
  }

  bindListReorder(list, { row: '[data-sid]', handle: '[data-shot-grip]', canMove: sortable, move, signal });
  bindRowMenu(list, menu, {
    trigger: '[data-shot-more], [data-shot-grip]', signal,
    items(button) {
      if (!available()) return '';
      const index = rows.indexOf(button.closest('[data-sid]'));
      const id = ids[index];
      const order = rows.length > 1 && sortable() ? `
        <button type="button" role="menuitem" data-move-shot="${id}" data-dir="up" ${index ? '' : 'disabled'}>上移一镜</button>
        <button type="button" role="menuitem" data-move-shot="${id}" data-dir="down" ${index === rows.length - 1 ? 'disabled' : ''}>下移一镜</button>` : '';
      if (button.hasAttribute('data-shot-grip')) return order && order +
        '<button type="button" role="menuitem" data-shift-to>移到指定镜号…</button>';
      return `<button type="button" role="menuitem" data-dup-shot="${id}">复制到下一镜</button>
        ${store.can('audio:read') ? `<button type="button" role="menuitem" data-shot-audio="${id}">本镜配音</button>` : ''}
        ${order}
        <button type="button" role="menuitem" data-del-shot="${id}" class="danger">删除镜头</button>`;
    },
    async choose(item, button) {
      if (!available()) return;
      const row = button.closest('[data-sid]');
      const index = rows.indexOf(row);
      const shot = shots[index];
      if (item.hasAttribute('data-shift-to') && sortable()) return destination(index, button);
      if (item.dataset.dir) return move(row, rows[index + (item.dataset.dir === 'up' ? -1 : 1)], button);
      if (item.dataset.shotAudio && store.can('audio:read') && !store.pendingEpisodeWrite) {
        return gotoEntry({ module:'audio', sub:0, project_id:store.currentId, episode_id:episodeId, shot_id:shot.id });
      }
      if (item.dataset.dupShot) {
        return save(button, '复制镜头', () => api.duplicateShot(shot.id), '已复制到下一镜');
      }
      if (item.dataset.delShot && await confirmDanger({
        title: `删除第 ${shot.seq} 镜`,
        body: `将删除「${escapeHtml(shot.summary.slice(0, 70))}」的内容、提示词与引用。`,
        okText: '删除',
      })) {
        const next = ids[index + 1] ?? ids[index - 1];
        return save(button, '删除镜头', () => api.deleteShot(shot.id), '已删除镜头', `shot-more-${next}`);
      }
    },
  });
  return () => controller.abort();
}
