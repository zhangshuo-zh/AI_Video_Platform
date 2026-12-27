import { api } from '../api.js';
import { accountMatches } from '../workspace/project-create.js';
import { store } from '../store.js';
import { bindModalDismiss, cancelModalClose, closeModal, confirmDanger, escapeHtml, run } from '../util.js';

/** 每次打开都持有独立的名单和读取信号，包括关闭后重开同一项目。
 * 关闭只取消读取。已经提交的写操作照常完成，但不能再操作下一次打开的弹窗。 */
export function bindProjectMembers(root, signal, refresh) {
  const memModal = root.querySelector('#mem-modal');
  const memList = root.querySelector('#mem-list');
  const memAdd = root.querySelector('#mem-add');
  const memAddBtn = root.querySelector('#mem-add-btn');
  const transfer = root.querySelector('#mem-transfer');
  const transferBtn = root.querySelector('#mem-transfer-btn');
  const find = root.querySelector('#mem-find');
  const count = root.querySelector('#mem-count');
  const note = root.querySelector('#mem-note');
  let current;

  function invalidate() {
    current?.read.abort();
    current = null;
  }

  function close() {
    invalidate();
    memModal.hidden = true;
  }

  function lock() {
    find.disabled = memAdd.disabled = memAddBtn.disabled = transfer.disabled = transferBtn.disabled = true;
    memList.querySelectorAll('[data-rm-member]').forEach(btn => { btn.disabled = true; });
  }

  function filterMembers() {
    const data = current?.data;
    if (!data || current.busy) return;
    const term = find.value.trim().toLowerCase().replace(/^@/, '');
    const members = data.members.filter(m => accountMatches(m, term));
    const candidates = data.candidates.filter(m => accountMatches(m, term));
    count.textContent = `协作人 ${members.length}/${data.members.length} · 可邀请 ${candidates.length}`;
    memList.innerHTML = members.length
      ? members.map(m => `<div class="mem-row">
          <span>${escapeHtml(m.display_name || m.username)}</span>
          <span class="t-dim mono">@${escapeHtml(m.username)}</span>
          <button class="btn sm" data-rm-member="${m.user_id}" aria-label="移除 ${escapeHtml(m.username)}">移除</button>
        </div>`).join('')
      : `<div class="mem-empty">${term ? '没有匹配的协作人' : '还没有协作人'}</div>`;
    memAdd.innerHTML = candidates.length
      ? candidates.map(c => `<option value="${c.user_id}">${
          escapeHtml(c.display_name || c.username)}（@${escapeHtml(c.username)}）</option>`).join('')
      : `<option value="">${term ? '没有匹配的可邀请账号' : '没有可邀请的账号'}</option>`;
    memAdd.disabled = memAddBtn.disabled = !candidates.length;
  }
  find.addEventListener('input', filterMembers);
  transfer.addEventListener('change', () => {
    transferBtn.disabled = !transfer.value || !current?.data || current.busy;
  });

  function renderMembers(data) {
    const ownerName = store.projects.find((x) => x.id === current.id)?.owner_name || '—';
    root.querySelector('#mem-owner').textContent =
      `${ownerName}${data.owner_id === store.user?.id ? '（你自己）' : ''}`;
    find.disabled = false;
    current.data = data;
    filterMembers();
    const canManage = store.isManager || data.owner_id === store.user?.id;
    const transferRow = root.querySelector('#mem-transfer-row');
    const transferLabel = root.querySelector('#mem-transfer-label');
    const transferHint = root.querySelector('#mem-transfer-hint');
    // 交接对象＝协作人 ＋ 还能邀请进来的人。两份名单都由后端按"启用中、
    // 层级够得着、不是所有人自己"筛过，前端不再自己拼一份用户列表。
    const targets = [...data.members.filter((m) => m.user_id !== data.owner_id),
                     ...data.candidates];
    transferRow.hidden = transferLabel.hidden = !canManage;
    if (canManage) {
      transfer.innerHTML = targets.length
        ? '<option value="">请选择接手人</option>' + targets.map((m) => `<option value="${m.user_id}">${
            escapeHtml(m.display_name || m.username)}（${escapeHtml(m.username)}）</option>`).join('')
        : '<option value="">没有可交接的账号</option>';
      transfer.disabled = !targets.length;
      transferBtn.disabled = true;
      transferHint.textContent = targets.length
        ? '接手人可以是项目外的启用账号。原所有人会成为协作人，项目管理权转给接手人。'
        : '没有可交接的账号：只能交给启用中、且层级不高于你的账号。';
    }
  }

  async function load(session) {
    session.data = null;
    find.value = count.textContent = note.textContent = '';
    memList.textContent = '读取中…';
    root.querySelector('#mem-owner').textContent = '读取中…';
    memAdd.replaceChildren();
    transfer.replaceChildren();
    root.querySelector('#mem-transfer-row').hidden = true;
    root.querySelector('#mem-transfer-label').hidden = true;
    lock();
    try {
      const rows = await api.projectMembers(session.id, { signal: session.read.signal });
      if (session === current) renderMembers(rows);
    } catch (err) {
      if (session !== current) return;
      memList.innerHTML = `<p class="t-bad">${escapeHtml(err.message)}</p><button type="button" class="btn sm">重试读取</button>`;
      memList.querySelector('button').onclick = () => load(session);
    }
  }

  async function change(label, uid, action) {
    const session = current;
    if (!session?.data || session.busy || !uid) return;
    session.busy = true;
    lock();
    let rows;
    const ok = await run(label, async () => { rows = await action(session.id, uid); });
    if (session !== current) return;
    session.busy = false;
    if (ok) {
      const person = [...session.data.members, ...session.data.candidates].find(p => p.user_id === uid);
      note.textContent = `已${label} @${person?.username || uid}`;
      renderMembers(rows);
    }
    else await load(session);
  }

  memAddBtn.addEventListener('click', () => change('添加', Number(memAdd.value), api.addProjectMember));
  memList.addEventListener('click', e => {
    const btn = e.target.closest('[data-rm-member]');
    if (btn) change('移除', Number(btn.dataset.rmMember), api.removeProjectMember);
  });

  transferBtn.addEventListener('click', async () => {
    const session = current;
    const uid = Number(transfer.value);
    if (!uid || !session?.data || session.busy) return;
    const who = transfer.selectedOptions[0]?.textContent?.trim() || '对方';
    const joined = session.data.members.some(m => m.user_id === uid);
    session.busy = true;
    const confirmed = await confirmDanger({
      title: '转移所有权', okText: '确认转移',
      body: `把《${escapeHtml(session.name)}》交给 <b>${escapeHtml(who)}</b>？<br>`
        + (joined ? '' : '对方还没加入这个项目，交接会直接把他变成所有人。<br>')
        + '原所有人将成为协作人。项目的管理权和删除权转给接手人。',
    });
    if (session !== current) return;
    if (!confirmed) { session.busy = false; return; }
    lock();
    const ok = await run('转移', async () => {
      await api.transferProject(session.id, uid);
    });
    if (session !== current) return;
    session.busy = false;
    if (!ok) return load(session);
    close();
    refresh();
  });

  root.querySelector('#mem-close').addEventListener('click', close);
  memModal.addEventListener('click', e => {
    if (e.target !== memModal) return;
    invalidate();
    closeModal(memModal);
  });
  bindModalDismiss(memModal, close);
  signal.addEventListener('abort', close, { once: true });
  return (id, name) => {
    invalidate();
    cancelModalClose(memModal);
    current = { id, name, read: new AbortController() };
    root.querySelector('#mem-proj').textContent = name || '';
    memModal.hidden = false;
    return load(current);
  };
}
