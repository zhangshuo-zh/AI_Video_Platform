import { reconcileSelection } from '../ui/settings-selection.js';
import { setEditSession } from '../edit-session.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { confirmDanger, bindRetryButtons, errorBox, stamp, escapeHtml, run } from '../util.js';

/**
 * 系统设置 · 角色管理（v0.111 从「用户与角色」那一页拆出来）。
 *
 * 为什么拆：原来一页里同时摆着「用户」「新建用户」「角色权限」三张卡，
 * 而这两件事的操作者常常不是同一个人、也不是同一种动作——
 * 加人是偶尔一次，调角色权限是"这个岗位该给哪些权限点"的一次长时间判断，
 * 中间要来回对照矩阵。挤在一页时，往下滚到矩阵，上面那张用户表就看不见了，
 * 而"这个角色现在挂在谁身上"恰恰是调权限时最想同时看到的东西。
 *
 * 拆完的分工：用户管理只管人（建、停用、改角色、重置口令、删）；
 * 这一页只管角色（角色概览、权限点矩阵）。两页共用同一份角色表，
 * 但**写入口仍然各自只有一个**：改人的角色在那一页保存，改角色的权限在这里保存。
 */


function groupPermissions(perms) {
  const groups = [];
  perms.forEach((p) => {
    let g = groups.find((x) => x.name === p.group_name);
    if (!g) groups.push(g = { name: p.group_name, items: [] });
    g.items.push(p);
  });
  return groups;
}

export default {
  async render({ signal } = {}) {
    if (!store.can('user:read')) {
      return `<div class="card"><div class="empty">
        <div class="empty-t">没有权限</div><p>查看角色与权限点需要 user:read。</p>
      </div></div>`;
    }

    let users = [];
    let roles = [];
    let perms = [];
    try {
      [users, roles, perms] = await Promise.all([api.users({ signal }), api.roles({ signal }), api.permissions({ signal })]);
    } catch (err) {
      return `<div class="card">${errorBox('角色', err)}</div>`;
    }

    const canWrite = store.can('user:write');
    const members = (code) => users.filter((u) => (u.roles || []).includes(code));

    const recent = users.filter(u => u.last_login_at)
      .sort((a, b) => new Date(b.last_login_at) - new Date(a.last_login_at)).slice(0, 12);
    const overview = roles.map((r) => {
      const who = members(r.code);
      return `<tr>
        <td class="t-strong">${escapeHtml(r.name)}
          <span class="t-dim mono"> ${escapeHtml(r.code)}</span></td>
        <td class="c" data-count-for="${r.id}" data-field="权限点">${(r.permissions || []).length}</td>
        <td class="c" data-field="在用账号">${who.length
          ? `${who.length} 个` : '<span class="t-dim">没人用</span>'}</td>
        <td class="t-dim" data-field="成员">${who.length
            ? `<details><summary>${who.slice(0, 2).map(u => escapeHtml(u.display_name || u.username)).join('、')}${who.length > 2 ? '…' : ''}</summary>
            ${who.map(u => `<div>${escapeHtml(u.display_name)} · ${escapeHtml(u.username)}${u.is_active ? '' : '（停用）'}</div>`).join('')}</details>`
            : '—'}</td>
        <td>${r.code === 'admin'
          ? '<span class="chip blue">内置，不可改</span>'
          : (canWrite ? '<span class="t-dim">可改</span>' : '<span class="t-dim">只读</span>')}</td>
        <td class="r">${canWrite && r.code !== 'admin'
          ? `<button class="btn sm" data-jump-matrix="${r.id}">去改权限</button>` : ''}</td>
      </tr>`;
    }).join('');

    const matrix = groupPermissions(perms).map((g) => `
      <tr class="grp-row"><td colspan="${roles.length + 1}">${escapeHtml(g.name)}</td></tr>
      ${g.items.map((p) => `
        <tr data-ss-permission="${escapeHtml(g.name + ' ' + p.name + ' ' + p.code)}">
          <td>${escapeHtml(p.name)}<span class="t-dim mono"> ${escapeHtml(p.code)}</span></td>
          ${roles.map((r) => `
            <td><label class="perm-toggle"><input type="checkbox" aria-label="${escapeHtml(r.name)} · ${escapeHtml(p.name)}" data-role="${r.id}" data-perm="${escapeHtml(p.code)}"
                       ${r.permissions.includes(p.code) ? 'checked' : ''}
                       ${r.code === 'admin' || !canWrite ? 'disabled' : ''}></label></td>`).join('')}
        </tr>`).join('')}`).join('');

    return `<div class="ss-roles">
      <div class="card">
        <div class="card-head"><h2>角色概览</h2>
          <span class="sub">${roles.length} 个角色 · 按当前可见成员统计</span></div>
        <div class="table-wrap">
          <table data-ops="compact" class="ops-roles" aria-label="角色概览">
          <thead><tr>
            <th>角色</th><th class="c">权限点</th><th class="c">在用账号</th>
            <th>成员</th><th>编辑权限</th><th class="r"></th>
          </tr></thead>
          <tbody>${overview}</tbody>
          </table>
        </div>
        <div class="card-body" style="border-top:1px solid var(--line)">
          <p class="note flush" >内置管理员（admin）拥有全部权限，由系统固定。</p>
        </div>
      </div>

      <div class="card mt-card"  id="perm-matrix-card">
        <div class="card-head"><h2>角色权限矩阵</h2>
          <span class="sub">${perms.length} 个权限点 · ${canWrite ? '每个角色单独保存' : '只读'}</span></div>
        <div class="ss-tools">
          <input type="search" class="ctl" data-ss-perms aria-label="搜索权限" placeholder="搜索权限名称、分组或代码">
          ${canWrite ? '<button class="btn sm" aria-pressed="false" data-ss-diff>只看改动</button>' : ''}
          ${canWrite ? '<button class="btn sm" data-ss-reveal hidden>查看全部改动</button>' : ''}
          <span role="status" data-ss-found></span>
        </div>
        <div class="ss-deltas" role="status">${canWrite ? roles.filter(r => r.code !== 'admin').map(r =>
          `<p class="ss-message ss-warn" data-ss-conflict="${r.id}" hidden></p>
          <div data-ss-delta="${r.id}" hidden><strong>${escapeHtml(r.name)} · ${members(r.code).length} 个可见账号</strong>
          <span></span><button class="btn sm" data-ss-undo="${r.id}">撤销本列</button></div>`).join('') : ''}</div>
        <div class="table-wrap">
          <table class="perm-matrix" aria-label="角色权限矩阵">
          <thead><tr>
          <th scope="col">权限点</th>
          ${roles.map((r) => `<th data-ss-col="${r.id}" scope="col">
          <span>${escapeHtml(r.name)}</span>
          ${r.code === 'admin' ? '<span class="t-dim">只读</span>'
          : (canWrite ? `<small role="status" id="role-state-${r.id}">未改动</small>
            <button class="btn sm" aria-label="保存${escapeHtml(r.name)}权限" aria-describedby="role-state-${r.id}" data-save-role="${r.id}">保存</button>` : '')}
          </th>`).join('')}
          </tr></thead>
          <tbody>${matrix}</tbody>
          </table>
        </div>
        <div class="card-body" style="border-top:1px solid var(--line)">
          <p class="note flush" >${canWrite ? '修改后请点击对应角色上方的「保存」。离开本页前请确认所有修改都已保存。' : '当前账号可以查看权限。'}</p>
        </div>
      </div>

      <div class="card mt-card" >
        <div class="card-head"><h2>最近登录</h2>
          <span class="sub">其余账号请到用户管理查看</span></div>
        <div class="table-wrap">
          <table data-ops="compact" class="ops-recent" aria-label="最近登录">
          <thead><tr><th>用户名</th><th>显示名</th><th>角色</th><th>最后登录</th></tr></thead>
          <tbody>${!recent.length ? '<tr><td colspan="4">还没有可见的登录记录</td></tr>' : recent.map((u) => `<tr>
            <td class="mono">${escapeHtml(u.username)}</td>
            <td>${escapeHtml(u.display_name)}</td>
            <td>${(u.roles || []).map((c) => `<span class="chip plain">${escapeHtml(c)}</span>`).join(' ') || '—'}</td>
            <td class="t-dim mono" data-field="最后登录">${stamp(u.last_login_at) || '—'}</td>
          </tr>`).join('')}</tbody>
          </table>
        </div>
      </div></div>`;
  },

  mount(root, signal) {
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    bindRetryButtons(root, refresh);
    const matrix = root.querySelector('.perm-matrix');
    if (!matrix) return;
    const owner = store.user;
    const active = () => matrix.isConnected && store.user === owner && store.can('user:write');

    const fields = [...matrix.querySelectorAll('input[data-perm]')];
    const changed = input => input.checked !== input.defaultChecked;
    const busy = () => !!matrix.querySelector('[data-save-role][aria-busy]');
    const query = root.querySelector('[data-ss-perms]');
    const diff = root.querySelector('[data-ss-diff]');
    const reveal = root.querySelector('[data-ss-reveal]');
    const columns = [...matrix.querySelectorAll('[data-save-role]')].map(button => ({
      state: button.closest('th').querySelector('small'),
      boxes: fields.filter(input => input.dataset.role === button.dataset.saveRole),
    }));
    const rows = [...matrix.tBodies[0].rows];
    function filter() {
      const term = query.value.trim().toLowerCase();
      const onlyChanges = diff?.getAttribute('aria-pressed') === 'true';
      let group;
      let count = 0;
      for (const row of rows) {
        if (row.classList.contains('grp-row')) {
          group = row;
          group.hidden = true;
          continue;
        }
        row.hidden = !row.dataset.ssPermission.toLowerCase().includes(term)
          || (onlyChanges && ![...row.querySelectorAll('input')].some(changed));
        if (!row.hidden) { count++; group.hidden = false; }
      }
      root.querySelector('[data-ss-found]').textContent = count ? `${count} 项` : '无匹配项';
      let excluded = 0;
      for (const { state, boxes } of columns) {
        const pending = boxes.filter(changed);
        const hidden = pending.filter(input => input.closest('tr').hidden).length;
        state.textContent = pending.length ? `${pending.length} 项待存` + (hidden ? ` · 筛选外 ${hidden} 项` : '') : '未改动';
        excluded += hidden;
      }
      if (reveal) {
        reveal.hidden = !excluded;
        reveal.textContent = `查看全部改动（筛选外 ${excluded} 项）`;
      }
    }
    if (reveal) reveal.onclick = () => {
      query.value = '';
      diff.setAttribute('aria-pressed', 'true');
      filter();
      diff.focus({ preventScroll: true });
    };
    query.oninput = filter;
    if (diff) diff.onclick = () => {
      diff.setAttribute('aria-pressed', String(diff.getAttribute('aria-pressed') !== 'true'));
      filter();
    };
    filter();
    setEditSession({
      dirty: () => active() && (busy() || fields.some(changed)),
      matches: () => false,
      confirmDiscard: () => busy() ? Promise.resolve(false) : confirmDanger({
        scope: matrix, title: '还有权限未保存', body: '离开会放弃本页尚未保存的权限改动。', okText: '放弃并离开',
      }),
      discard: () => fields.forEach(input => { input.checked = input.defaultChecked; }),
    }, signal);

    // 单列保存只更新这一列的基线。整页重绘会同时丢掉其它列的未保存选择。
    root.querySelectorAll('[data-save-role]').forEach(btn => {
      const roleId = Number(btn.dataset.saveRole);
      const inputs = [...matrix.querySelectorAll(`input[data-role="${roleId}"]`)];
      const delta = root.querySelector(`[data-ss-delta="${roleId}"]`);
      const notice = root.querySelector(`[data-ss-conflict="${roleId}"]`);
      const undo = delta.querySelector('button');
      const update = () => {
        let changes = 0;
        inputs.forEach(input => {
          const changed = input.checked !== input.defaultChecked;
          input.closest('td').classList.toggle('ops-modified', changed);
          if (changed) changes++;
        });
        btn.classList.toggle('primary', changes > 0);
        delta.hidden = changes === 0;
        delta.querySelector('span').textContent = inputs.filter(changed)
          .map(i => (i.checked ? '＋' : '−') + i.closest('tr').cells[0].firstChild.textContent).join('　');
        undo.disabled = btn.disabled;
        filter();
        if (!btn.disabled) btn.textContent = '保存';
      };
      undo.onclick = () => {
        if (!active() || btn.disabled) return;
        inputs.forEach(input => { input.checked = input.defaultChecked; });
        notice.hidden = true;
        update();
        btn.focus();
      };
      inputs.forEach(input => input.addEventListener('change', update));
      btn.addEventListener('click', async () => {
        if (!active() || btn.disabled) return;
        const submitted = new Set(inputs.filter(input => input.checked).map(input => input.dataset.perm));
        const expected = inputs.filter(input => input.defaultChecked).map(input => input.dataset.perm);
        undo.disabled = true;
        let saved;
        let conflict = false;
        const ok = await run('保存', async () => {
          try {
            saved = await api.setRolePermissions(roleId, [...submitted], expected);
          } catch (err) {
            if (err.status !== 409 || !active()) throw err;
            conflict = true;
            saved = (await api.roles({ signal })).find(row => row.id === roleId);
          }
          if (saved?.id !== roleId || !Array.isArray(saved.permissions)) throw new Error('角色回执不匹配，请刷新核对');
        }, { btn });
        if (!active()) return;
        if (!ok) { update(); return; }
        if (conflict) {
          reconcileSelection(inputs, 'perm', saved.permissions, notice);
          root.querySelector(`[data-count-for="${roleId}"]`).textContent = saved.permissions.length;
          update();
          notice.scrollIntoView({ block: 'nearest' });
          return;
        }
        notice.hidden = true;
        const permissions = new Set(saved.permissions);
        inputs.forEach(input => {
          // 请求返回前用户可能继续修改，保留最新勾选。
          const checked = input.checked;
          input.defaultChecked = permissions.has(input.dataset.perm);
          input.checked = checked === submitted.has(input.dataset.perm) ? input.defaultChecked : checked;
        });
        root.querySelector(`[data-count-for="${roleId}"]`).textContent = permissions.size;
        update();
        if (!btn.classList.contains('primary')) btn.textContent = '已保存';
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '角色权限已保存', kind: 'ok' } }));
      });
    });

    // 「去改权限」只做一件事：滚到那一列。不新开弹窗、不复制一份状态——
    // 矩阵就是唯一的那份，复制出来就会有两套勾选互相打架。
    root.querySelectorAll('[data-jump-matrix]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const card = root.querySelector('#perm-matrix-card');
        if (!card) return;
        query.value = '';
        diff?.setAttribute('aria-pressed', 'false');
        filter();
        card.scrollIntoView({ block: 'start' });
        window.scrollBy(0, -70);
        const roleId = Number(btn.dataset.jumpMatrix);
        matrix.querySelectorAll('td, th').forEach(cell => cell.classList.toggle('ss-focus',
          Number(cell.dataset.ssCol || cell.querySelector('input')?.dataset.role) === roleId));
        card.querySelector(`input[data-role="${roleId}"]`)?.focus();
      });
    });
  },
};
