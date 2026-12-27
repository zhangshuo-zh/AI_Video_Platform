import { reconcileSelection } from '../ui/settings-selection.js';
import { setEditSession } from '../edit-session.js';
import { fieldError } from '../ui/form-feedback.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { bindRetryButtons, errorBox, stamp, bindModalDismiss, confirmDanger, escapeHtml, run } from '../util.js';
// 页内那一排二级切换器由 system-config.js 统一画与绑：
// 两页共用一个头部，这里再绑一次会让一次点击触发两遍重渲染

/**
 * 系统设置 · 用户管理（v0.111 起「角色权限矩阵」拆去了「角色管理」）。
 * 只管人：新建、停用／启用、改角色、重置口令、删除（含名下项目的处置）。
 * 界面上按权限点收口，真正的拦截在服务端——这里只是别让人白点。
 */


const dataByRender = new WeakMap();
const filters = [
  ['all', '可见账号', () => true],
  ['disabled', '已停用', u => !u.is_active],
  ['reset', '待改密', u => u.must_change_password],
  ['empty', '未分配角色', u => !u.roles.length && !u.is_superuser],
];

function directory(users, roles) {
  return `<div class="ss-filter" role="group" aria-label="按账号状态筛选">
    ${filters.map(([key, name, matches]) => `<button data-ss-filter="${key}" aria-pressed="${key === 'all'}">
      ${name}<strong>${users.filter(matches).length}</strong></button>`).join('')}
    </div>
    <div class="ss-tools">
      <input class="ctl" type="search" aria-label="搜索用户名或显示名" placeholder="搜索用户名或显示名" data-ss-name>
      <select class="ctl" aria-label="按角色筛选" data-ss-role><option value="">全部角色</option>
      ${roles.map(r => `<option value="${escapeHtml(r.code)}">${escapeHtml(r.name)}</option>`).join('')}</select>
      <button class="btn sm" data-ss-clear>重置</button>
    </div>`;
}

function browseUsers(root, users) {
  const rows = [...root.querySelectorAll('[data-ss-user]')];
  const buttons = root.querySelectorAll('[data-ss-filter]');
  const query = root.querySelector('[data-ss-name]');
  const role = root.querySelector('[data-ss-role]');
  const prev = root.querySelector('[data-ss-prev]');
  const next = root.querySelector('[data-ss-next]');
  let filter = 'all';
  let start = 0;
  const size = 8;
  function draw(reset = false) {
    if (reset) start = 0;
    const term = query.value.trim().toLowerCase();
    const match = filters.find(item => item[0] === filter)[2];
    buttons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.ssFilter === filter)));
    let n = 0;
    rows.forEach((row, i) => {
      const user = users[i];
      const found = match(user) && (!role.value || user.roles.includes(role.value))
        && (user.username + ' ' + user.display_name).toLowerCase().includes(term);
      row.hidden = !found || n < start || n >= start + size;
      if (found) n++;
    });
    prev.disabled = !start;
    next.disabled = start + size >= n;
    root.querySelector('[data-ss-range]').textContent = n
      ? `${start + 1}–${Math.min(start + size, n)} / ${n} 个账号` : '没有符合条件的账号，请重置筛选';
  }
  buttons.forEach(b => { b.onclick = () => { filter = b.dataset.ssFilter; draw(true); }; });
  role.onchange = query.oninput = () => draw(true);
  root.querySelector('[data-ss-clear]').onclick = () => {
    role.value = query.value = '';
    filter = 'all';
    draw(true);
    query.focus();
  };
  function turn(offset) {
    start += offset;
    draw();
    root.querySelector('.ss-filter').scrollIntoView({ block: 'start' });
  }
  prev.onclick = () => turn(-size);
  next.onclick = () => turn(size);
  draw();
}

function roleChecks(prefix, roles, selected) {
  return roles.map((r) => `
    <label class="chk">
      <input type="checkbox" data-${prefix}="${escapeHtml(r.code)}"
             ${selected.includes(r.code) ? 'checked' : ''}>
      <span>${escapeHtml(r.name)}</span>
    </label>`).join('');
}

export default {
  async render({ signal } = {}) {
    if (!store.can('user:read')) {
      return `<div class="card"><div class="empty">
        <div class="empty-t">没有权限</div><p>查看用户需要 user:read。</p>
      </div></div>`;
    }

    const owner = store.user;
    let users = [];
    let roles = [];
    try {
      [users, roles] = await Promise.all([api.users({ signal }), api.roles({ signal })]);
    } catch (err) {
      return `<div class="card">${errorBox('用户', err)}</div>`;
    }

    const roleName = (code) => roles.find((r) => r.code === code)?.name || code;
    if (signal?.aborted || store.user !== owner || !store.can('user:read')) return;
    // 渲染与挂载使用不同的信号。仅在同一登录身份下交接一次。
    dataByRender.set(owner, { roles, users });
    const canWrite = store.can('user:write');
    const canAssign = store.can('user:assign');
    const meId = store.user?.id;

    // 超级用户那一行不给任何写按钮：服务端也拦（users.py 的 _guard_target），
    // 这里只是别让人点了才被拒
    const userActions = (u) => {
      if (u.is_superuser) return '<span class="t-dim">受保护，不可改</span>';
      const parts = [];
      if (canAssign && u.id !== meId) {
        parts.push(`<button class="btn sm" data-edit-roles="${u.id}">改角色</button>`);
      }
      if (canWrite) {
        parts.push(`<button class="btn sm" data-reset="${u.id}">重置口令</button>`);
      }
      if (canWrite && u.id !== meId) {
        parts.push(`<button class="btn sm" data-toggle="${u.id}"
                           data-active="${u.is_active ? 1 : 0}">${u.is_active ? '停用' : '启用'}</button>`);
        parts.push(`<button class="btn sm danger" data-del-user="${u.id}">删除</button>`);
      }
      return parts.join(' ');
    };

    const userRows = users.map((u) => `
      <tr data-ss-user="${u.id}" data-roles="${escapeHtml(JSON.stringify(u.roles))}">
        <td class="t-strong mono">${escapeHtml(u.username)}</td>
        <td>${escapeHtml(u.display_name)}</td>
        <td>${u.roles.map((c) => `<span class="chip plain">${escapeHtml(roleName(c))}</span>`).join(' ')
          || '<span class="t-dim">—</span>'}
          ${u.is_superuser ? '<span class="chip blue">超级用户</span>' : ''}</td>
        <td data-field="状态">${u.is_active ? '<span class="ss-dot">正常</span>' : '<b class="t-bad">已停用</b>'}
          ${u.must_change_password ? '<span class="ss-warn">待改密</span>' : ''}</td>
        <td class="t-dim mono" data-field="最后登录">${stamp(u.last_login_at) || '—'}</td>
        <td class="r">${userActions(u)}</td>
      </tr>`).join('');

    return `
      <div class="ss-users ${canWrite ? 'ss-editable' : ''}">
      <div class="card">
        <div class="card-head"><h2>账号名册</h2>
          <span class="sub">仅显示你有权查看的账号</span>
          ${canWrite ? '<button class="btn sm" type="button" data-jump-user aria-controls="nu-username">新建用户</button>' : ''}</div>
        ${directory(users, roles)}
        <div class="table-wrap">
          <table data-ops="compact" class="ops-accounts" aria-label="用户与角色">
          <thead><tr>
          <th>用户名</th><th>显示名</th><th>角色</th><th>状态</th><th>最后登录</th><th class="r"></th>
          </tr></thead>
          <tbody>${userRows}</tbody>
          </table>
        </div>
        <div class="ss-pager"><span role="status" data-ss-range></span>
          <button class="btn sm" data-ss-prev>上一页</button><button class="btn sm" data-ss-next>下一页</button></div>
      </div>

      ${canWrite ? `
      <div class="card ss-new">
        <div class="card-head"><h2>新建用户</h2>
          <span class="sub">首次登录须更改口令</span></div>
        <div class="card-body">
          <div class="form-grid">
            <label for="nu-username" class="field-required">用户名</label>
            <input id="nu-username" aria-required="true" placeholder="2–32 位，可用英文字母、数字、_ . -" autocomplete="off" autocapitalize="none" spellcheck="false">

            <label for="nu-display">显示名</label>
            <input id="nu-display" placeholder="选填，留空使用用户名">

            <label for="nu-pass" class="field-required">初始口令</label>
            <input id="nu-pass" aria-required="true" type="password" placeholder="6 至 64 个字符"
                   autocomplete="new-password">

            ${canAssign ? `<span class="pf-label">角色</span>
            <div class="role-pick">${roleChecks('new-role', roles, ['viewer'])}</div>` : ''}

            <div class="pf-actions">
              <button class="btn" data-ss-reset-user>清空</button>
              <button class="btn primary" id="nu-create">新建</button>
            </div>
          </div>
        </div>
      </div>` : ''}

      </div>
      <div class="modal ui-dialog" id="roles-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">改角色</div>
          <div class="modal-body">
            <p class="t-dim" id="rm-who"></p>
            <div class="row" style="gap:14px;flex-wrap:wrap" id="rm-roles"></div>
            <p role="alert" class="ss-warn" id="rm-conflict" hidden></p>
            <p class="modal-meta" id="rm-impact" role="status"></p>
            <p class="modal-meta">角色权限取并集。修改一个角色的权限，请前往「角色管理」。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="rm-cancel">取消</button>
            <button class="btn primary" id="rm-save">保存</button>
          </div>
        </div>
      </div>

      <div class="modal ui-dialog" id="pw-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">重置口令</div>
          <div class="modal-body">
            <p class="t-dim" id="pw-who"></p>
            <label class="modal-label field-required" for="pw-new">新口令（6 至 64 个字符）</label>
            <input id="pw-new" aria-required="true" class="ctl" type="password" autocomplete="new-password">
            <p class="modal-meta">设完对方下次登录会被要求立刻改掉，现有会话也一并作废。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="pw-cancel">取消</button>
            <button class="btn primary" id="pw-save">保存</button>
          </div>
        </div>
      </div>
      <div class="modal ui-dialog" id="del-user-modal" hidden>
        <div class="modal-box">
          <div class="modal-head">删除用户</div>
          <div class="modal-body">
            <p class="modal-warn">删掉恢复不了，该账号的会话立即失效。</p>
            <p id="du-who" class="t-dim"></p>
            <p class="modal-label">名下的项目怎么处理</p>
            <label class="chk" style="display:flex;margin-bottom:8px">
              <input type="radio" name="du-mode" value="none">
              <span>仅删除账号（名下有项目时自动阻止）</span>
            </label>
            <label class="chk" style="display:flex;margin-bottom:8px">
              <input type="radio" name="du-mode" value="transfer">
              <span>转移给</span>
            </label>
            <select id="du-target" class="ctl" style="width:100%"></select>
            <label class="chk" style="display:flex;margin-top:12px">
              <input type="radio" name="du-mode" value="delete">
              <span>连同名下项目一起删除</span>
            </label>
            <p class="modal-meta">协作关系会移除。连带删除项目无法整体回滚，建议优先移交。</p>
            <label class="modal-label" for="du-confirm">输入要删除的用户名确认</label>
            <input id="du-confirm" class="ctl" autocomplete="off" autocapitalize="none" spellcheck="false">
          </div>
          <div class="modal-actions">
            <button class="btn" id="du-cancel">取消</button>
            <button class="btn danger-solid" id="du-ok" disabled>永久删除</button>
          </div>
        </div>
      </div>`;
  },

  mount(root, signal) {
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    bindRetryButtons(root, refresh);
    // 权限不足、接口失败都只渲染提示卡。已挂载的弹窗只引用自己这次渲染的名单。
    if (!root.querySelector('#roles-modal')) return;
    const { roles, users } = dataByRender.get(store.user);
    dataByRender.delete(store.user);
    browseUsers(root, users);
    const owner = store.user;

    /* ---------- 新建用户 ---------- */
    root.querySelector('[data-jump-user]')?.addEventListener('click', () => {
      const field = root.querySelector('#nu-username');
      field.focus({ preventScroll: true });
      field.scrollIntoView({ block: 'center', inline: 'nearest' });
    });
    const createBtn = root.querySelector('#nu-create');
    const inputs = ['#nu-username','#nu-display','#nu-pass','#pw-new'].map(s => root.querySelector(s)).filter(Boolean);
    const writing = () => !!root.querySelector('#nu-create[aria-busy],#pw-save[aria-busy],#rm-save[aria-busy],#du-ok[aria-busy],[data-toggle][aria-busy]');
    const selections = () => [...root.querySelectorAll('[data-new-role],#roles-modal:not([hidden]) [data-edit-role]')];
    const changed = () => inputs.some(el => !!el.value) || selections().some(el => el.checked !== el.defaultChecked);
    setEditSession({
      dirty: () => owner === store.user && (writing() || changed()),
      matches: () => false,
      confirmDiscard: () => writing() ? Promise.resolve(false) : confirmDanger({
        title: '用户信息尚未保存', body: '离开会清除正在填写的用户信息，口令不会暂存。', okText: '放弃并离开',
      }),
      discard: () => {
        for (const el of inputs) el.value = '';
        for (const el of selections()) el.checked = el.defaultChecked;
      },
    }, signal);
    if (createBtn) {
      // 账号操作成功会重新读取名册。先处理新建表单，避免刷新吞掉口令或留下旧的角色数据。
      root.querySelector('.ops-accounts').addEventListener('click', event => {
        if (!event.target.closest('button') || !(changed() || writing())) return;
        event.stopPropagation();
        window.dispatchEvent(new CustomEvent('app:toast', { detail: {
          text: writing() ? '正在保存，请稍候。' : '请先完成新建用户，或清空新建表单。', kind: 'warn',
        } }));
        root.querySelector('[data-jump-user]').click();
      }, { capture: true });
      root.querySelector('[data-ss-reset-user]').onclick = () => {
        if (writing()) return;
        for (const el of inputs) el.value = '';
        for (const el of selections()) el.checked = el.defaultChecked;
        root.querySelector('#nu-username').focus();
      };
      createBtn.addEventListener('click', async () => {
        const username = root.querySelector('#nu-username').value.trim();
        const display = root.querySelector('#nu-display').value.trim();
        const password = root.querySelector('#nu-pass').value;
        const roleList = root.querySelector('.role-pick');
        const roles = roleList
          ? [...roleList.querySelectorAll('input:checked')].map((el) => el.dataset.newRole)
          : [];
        if (!/^[A-Za-z0-9_.-]{2,32}$/.test(username)) {
          return fieldError(root.querySelector('#nu-username'), '用户名需为 2–32 位，只能使用英文字母、数字、下划线、点和短横线。');
        }
        if ([...display].length > 40) return fieldError(root.querySelector('#nu-display'), '显示名最多 40 个字符。');
        const length = [...password].length;
        if (length < 6 || length > 64) {
          return fieldError(root.querySelector('#nu-pass'), '初始口令需要 6–64 个字符。');
        }
        if (writing()) return;
        const panel = createBtn.closest('.card');
        if (panel) panel.inert = true;
        const ok = await run('新建用户', () => api.createUser({
          username, display_name: display, password, roles,
        }), { btn: createBtn }).finally(() => { if (panel) panel.inert = false; });
        if (!ok || signal?.aborted) return;
        for (const el of inputs) el.value = '';
        for (const el of selections()) el.checked = el.defaultChecked;
        refresh();
      });
      // 新建用户这一栏原来只能点按钮：输入完口令回车没反应，
      // 而它下面每个表单错误都是"聚焦到该填的那一格"，回车提交才成一套
      ['#nu-username', '#nu-display', '#nu-pass'].forEach((sel) => {
        root.querySelector(sel)?.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); createBtn.click(); }
        });
      });
    }

    /* ---------- 停用 / 启用 ---------- */
    root.querySelectorAll('[data-toggle]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.toggle);
        const next = btn.dataset.active !== '1';
        // 停用不是不可逆（还能启用回来），所以按钮用主色而不是红色，
        // 但后果要说清楚：对方会立刻掉线
        if (!next && !(await confirmDanger({
          title: '停用账号', danger: false, okText: '停用',
          body: `停用后账号 <b>${escapeHtml(btn.closest('tr').cells[0].textContent)}</b> 立即退出，重新启用前无法登录。`,
        }))) return;
        if (signal.aborted || owner !== store.user || writing() || changed()) return;
        const ok = await run(next ? '启用' : '停用', () => api.updateUser(id, { is_active: next }), { btn: btn });
        if (!ok || signal.aborted || owner !== store.user) return;
        refresh();
      });
    });

    /* ---------- 改角色 ---------- */
    const rolesModal = root.querySelector('#roles-modal');
    const rmRoles = root.querySelector('#rm-roles');
    let editingUser = null;
    let expectedRoles = [];
    const notice = root.querySelector('#rm-conflict');
    const impact = () => {
      const selected = [...rmRoles.querySelectorAll('input:checked')].map(el => el.dataset.editRole);
      const perms = new Set(roles.filter(r => selected.includes(r.code)).flatMap(r => r.permissions));
      root.querySelector('#rm-impact').textContent = selected.length
        ? `已选 ${selected.length} 个角色，合计 ${perms.size} 个权限点` : '未选择角色，该账号将不再拥有角色权限。';
    };
    rmRoles.onchange = impact;
    const closeRoles = () => {
      if (root.querySelector('#rm-save').disabled) return;
      rolesModal.hidden = true;
      editingUser = null;
      if (!notice.hidden) {
        notice.hidden = true;
        refresh();
      }
    };

    root.querySelectorAll('[data-edit-roles]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const row = btn.closest('tr');
        editingUser = Number(btn.dataset.editRoles);
        root.querySelector('#rm-who').textContent =
          `${row.children[0].textContent.trim()}（${row.children[1].textContent.trim()}）`;
        // 当前角色直接取行上的 data-roles，不再跑一趟接口
        const selected = JSON.parse(row.dataset.roles || '[]');
        rmRoles.innerHTML = roleChecks('edit-role', roles, selected);
        expectedRoles = selected;
        impact();
        rolesModal.hidden = false;
      });
    });

    root.querySelector('#rm-save').addEventListener('click', async () => {
      if (editingUser === null || owner !== store.user || !store.can('user:assign') || writing()) return;
      const roles = [...rmRoles.querySelectorAll('input:checked')].map((el) => el.dataset.editRole);
      const saveBtn = root.querySelector('#rm-save');
      rmRoles.inert = true;
      let conflict = false;
      const ok = await run('保存', async () => {
        try {
          await api.setUserRoles(editingUser, roles, expectedRoles);
        } catch (err) {
          if (err.status !== 409 || signal.aborted || owner !== store.user) throw err;
          conflict = true;
          const latest = (await api.users({ signal })).find(u => u.id === editingUser);
          if (!latest || latest.is_superuser) throw new Error('账号已不可编辑，请关闭弹窗并重新读取。');
          if (signal.aborted || owner !== store.user) return;
          expectedRoles = latest.roles;
          reconcileSelection(rmRoles.querySelectorAll('input'), 'editRole', latest.roles, notice);
          impact();
        }
      }, { btn: saveBtn }).finally(() => { rmRoles.inert = false; });
      if (!ok || conflict || signal.aborted || owner !== store.user) return;
      notice.hidden = true;
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '用户角色已保存', kind: 'ok' } }));
      closeRoles();
      refresh();
    });
    root.querySelector('#rm-cancel').addEventListener('click', closeRoles);
    rolesModal.addEventListener('click', (e) => { if (e.target === rolesModal) closeRoles(); });
    bindModalDismiss(rolesModal, closeRoles);

    /* ---------- 重置口令 ---------- */
    const pwModal = root.querySelector('#pw-modal');
    let pwUser = null;
    const closePw = () => {
      if (root.querySelector('#pw-save').disabled) return;
      root.querySelector('#pw-new').value = '';
      pwModal.hidden = true;
      pwUser = null;
    };

    root.querySelectorAll('[data-reset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const row = btn.closest('tr');
        pwUser = Number(btn.dataset.reset);
        root.querySelector('#pw-who').textContent = row.children[0].textContent.trim();
        root.querySelector('#pw-new').value = '';
        pwModal.hidden = false;
        root.querySelector('#pw-new').focus();
      });
    });

    root.querySelector('#pw-save').addEventListener('click', async () => {
      if (pwUser === null || owner !== store.user || !store.can('user:write') || writing()) return;
      const value = root.querySelector('#pw-new').value;
      if ([...value].length < 6 || [...value].length > 64) {
        return fieldError(root.querySelector('#pw-new'), '新口令需要 6 至 64 个字符。');
      }
      const saveBtn = root.querySelector('#pw-save');
      const ok = await run('重置口令', () => api.resetUserPassword(pwUser, value), { btn: saveBtn });
      if (!ok) return;
      closePw();
      refresh();
    });
    root.querySelector('#pw-cancel').addEventListener('click', closePw);
    // 重置口令只有一个输入框，回车不提交就得手点一下，键盘用户白跑一趟
    root.querySelector('#pw-new').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); root.querySelector('#pw-save').click(); }
    });
    pwModal.addEventListener('click', (e) => { if (e.target === pwModal) closePw(); });
    bindModalDismiss(pwModal, closePw);

    /* ---------- 删除用户 ----------
       名下有项目就必须表态：转移给谁，或者连同项目一起删。
       两个都不给的话服务端直接 422，这里也把"转移"在没候选时禁掉。 */
    const delModal = root.querySelector('#del-user-modal');
    const duTarget = root.querySelector('#du-target');
    const duOk = root.querySelector('#du-ok');
    const duTransfer = root.querySelector('input[name="du-mode"][value="transfer"]');
    const duConfirm = root.querySelector('#du-confirm');
    let delUser = null;
    let username = '';
    const mode = () => delModal.querySelector('[name="du-mode"]:checked')?.value;
    const validate = () => {
      duTarget.disabled = mode() !== 'transfer';
      duOk.disabled = !delUser || !mode() || duConfirm.value !== username
        || (mode() === 'transfer' && !duTarget.value) || duOk.hasAttribute('aria-busy');
      duOk.textContent = mode() === 'delete' ? '永久删除账号及项目' : '永久删除账号';
    };
    delModal.oninput = delModal.onchange = validate;

    const closeDel = () => {
      if (duOk.hasAttribute('aria-busy')) return;
      delModal.hidden = true;
      delUser = null;
      duOk.disabled = true;
      duConfirm.value = '';
    };

    root.querySelectorAll('[data-del-user]').forEach((btn) => {
      btn.addEventListener('click', () => {
        delUser = Number(btn.dataset.delUser);
        const row = btn.closest('tr');
        root.querySelector('#du-who').textContent =
          `账号：${row.children[0].textContent.trim()}`;
        username = row.cells[0].textContent;
        const others = users.filter(u => u.id !== delUser && u.is_active);
        duTarget.innerHTML = `<option value="">${others.length ? '请选择接手人' : '没有可移交的人'}</option>`
          + others.map(u => `<option value="${u.id}">${escapeHtml(u.display_name)}（${escapeHtml(u.username)}）</option>`).join('');
        duTransfer.disabled = !others.length;
        delModal.querySelectorAll('[name="du-mode"]').forEach(el => { el.checked = false; });
        duConfirm.value = '';
        validate();
        delModal.hidden = false;
      });
    });

    duOk.addEventListener('click', async () => {
      validate();
      if (duOk.disabled || owner !== store.user || !store.can('user:write') || writing()) return;
      const payload = mode() === 'delete' ? { delete_projects: true }
        : mode() === 'transfer' ? { transfer_to: Number(duTarget.value) } : {};
      const body = delModal.querySelector('.modal-body');
      body.inert = true;
      const ok = await run('删除', () => api.deleteUser(delUser, payload), { btn: duOk })
        .finally(() => { body.inert = false; validate(); });
      if (!ok) return;
      closeDel();
      refresh();
    });

    root.querySelector('#du-cancel').addEventListener('click', closeDel);
    delModal.addEventListener('click', (e) => { if (e.target === delModal) closeDel(); });
    bindModalDismiss(delModal, closeDel);
  },
};
