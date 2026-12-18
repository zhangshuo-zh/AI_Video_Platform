/** 分镜表与故事板画廊共用同一套可见操作、调序、复制与删除。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { announce, confirmDanger, escapeHtml, run } from '../util.js';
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
    <button type="button" class="btn sm" data-shot-wb="${id}">工作台</button>
    ${canSubmit ? `<button type="button" class="btn sm" data-gen-shot="${id}">生成</button>` : ''}
    ${canWrite ? `<button type="button" class="btn sm" id="shot-more-${id}" data-shot-more="${id}" ${popup}
      title="更多操作" aria-label="第 ${shot.seq} 镜更多操作">•••</button>` : ''}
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
        anchor?.focus({ preventScroll: true });
        anchor?.scrollIntoView({ block: 'nearest' });
      }
    } finally {
      list.removeAttribute('aria-busy');
    }
  }

  const move = (source, target, button) => {
    if (!available() || !target || source === target) return;
    const from = rows.indexOf(source);
    const to = rows.indexOf(target);
    if (from < 0 || to < 0) return;
    const next = [...ids];
    next.splice(to, 0, ...next.splice(from, 1));
    return save(button, '调整镜序', () => api.reorderShots(episodeId, next, ids),
      `已将第 ${shots[from].seq} 镜移至第 ${to + 1} 镜`);
  };

  bindListReorder(list, { row: '[data-sid]', handle: '[data-shot-grip]', canMove: available, move, signal });
  bindRowMenu(list, menu, {
    trigger: '[data-shot-more], [data-shot-grip]', signal,
    items(button) {
      if (!available()) return '';
      const index = rows.indexOf(button.closest('[data-sid]'));
      const id = ids[index];
      const order = rows.length > 1 ? `
        <button type="button" role="menuitem" data-move-shot="${id}" data-dir="up" ${index ? '' : 'disabled'}>上移一镜</button>
        <button type="button" role="menuitem" data-move-shot="${id}" data-dir="down" ${index === rows.length - 1 ? 'disabled' : ''}>下移一镜</button>` : '';
      if (button.hasAttribute('data-shot-grip')) return order;
      return `<button type="button" role="menuitem" data-dup-shot="${id}">复制到下一镜</button>
        ${order}
        <button type="button" role="menuitem" data-del-shot="${id}" class="danger">删除镜头</button>`;
    },
    async choose(item, button) {
      if (!available()) return;
      const row = button.closest('[data-sid]');
      const index = rows.indexOf(row);
      const shot = shots[index];
      if (item.dataset.dir) return move(row, rows[index + (item.dataset.dir === 'up' ? -1 : 1)], button);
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
