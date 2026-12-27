import { api } from '../api.js';
import { store } from '../store.js';
import { confirmDanger, escapeHtml as esc, fmtBytes } from '../util.js';

const permitted = () => store.can('system:config');
const denied = title => `<div class="card"><div class="empty"><div class="empty-t">${title}需要系统配置权限</div></div></div>`;
const labels = { full: '完整备份', database: '仅数据库', unknown: '缺少清单' };
const pageSize = 8;
const pager = `<div class="ss-pager"><span data-ss-range role="status"></span>
  <button class="btn sm" data-ss-prev disabled>上一页</button>
  <button class="btn sm" data-ss-next disabled>下一页</button></div>`;

function restoreGuide(item, report) {
  const { counts, schema_version: version, current_version: live } = report;
  const heading = `<h3 class="ss-dot">${item.kind === 'full' ? '完整备份' : '数据库'}校验通过</h3>
    <p>${esc(report.verified_at)} · 备份版本 ${version} / 当前 ${live}</p>`;
  if (item.kind !== 'full') {
    return heading + '<p>仅核对数据库摘要、完整性和外键。此快照不含素材、工作区或任务文件，不能用来整站恢复。</p>';
  }
  const dir = esc((item.safety ? 'data/' : 'data/backups/') + item.name);
  return heading + `<p>文件 ${counts.files} · 工作区 ${counts.workspace} · 任务 ${counts.jobs}</p>
    <p>${report.format_version === 2
      ? '已逐文件核对路径与 SHA-256。请另查备份前已缺失的历史引用。'
      : '本次仅核对目录文件数，未验证素材内容。请用新版命令行复核。'}</p>
    ${version === live ? `<details data-ss-plan><summary>查看离线恢复步骤</summary>
    <ol><li>先在隔离环境试恢复。正式恢复会覆盖当前数据，先确认队列空闲，另存现状并停掉 API 和 Worker。</li>
    <li>在 app/backend 下核对备份目录。自定义数据库位置时，请按实际位置替换 data/。</li>
    <li>重新校验 <code>.venv/bin/python backup.py verify ${dir}</code></li>
    <li>确认无误后，人工执行 <code>.venv/bin/python backup.py restore ${dir} --yes</code></li>
    <li>保留恢复前安全副本，复核项目和素材后再按原配置启动服务。</li></ol></details>`
    : '<p class="ss-warn">版本不同，请在匹配版本的隔离环境试恢复并验证迁移。</p>'}`;
}

export const backupPanel = {
  render() {
    if (!permitted()) return denied('备份恢复');
    return `<div class="ss-backups">
      <section class="card">
        <div class="card-head"><h2>本机备份</h2><span class="sub">按目录修改时间排序</span>
          <button class="btn sm" data-ss-refresh>刷新</button>
          <button class="btn sm primary" data-ss-create disabled>创建数据库快照</button></div>
        <div class="ss-stats"></div>
        <div class="ss-tools"><input class="ctl" type="search" data-ss-query placeholder="搜索备份名称" aria-label="搜索备份名称">
          <select class="ctl" aria-label="备份类型" data-ss-kind><option value="">全部类型</option>
          ${Object.entries(labels).map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select></div>
        <div class="ss-message" role="status" data-ss-message></div>
        <div class="ss-list" data-ss-list></div>${pager}
      </section>
      <aside class="card ss-guide">
        <div class="card-head"><h2>恢复前检查</h2><span class="sub">仅离线恢复</span></div>
        <div class="card-body">
          <div data-ss-result tabindex="-1" role="status">选择一份备份，先校验数据库与清单。校验不会覆盖现有数据。</div>
          <button class="btn sm" type="button" data-ss-return hidden>返回刚才的备份</button>
          <hr><h3>哪种备份适合我？</h3>
          <p><b>仅数据库</b>　记录账号、配置与项目数据。修改设置前可在线创建。</p>
          <p><b>完整备份</b>　含素材、稿件和作业。新版另含待导入文件、未应用稿件和本地模型配置。环境密钥及外部模型需单独保管。</p>
          <details><summary>如何制作完整备份</summary>
            <p>暂停写入并确认磁盘空间充足，在 app/backend 下执行</p>
            <code>.venv/bin/python backup.py create</code>
            <p>完成后刷新备份列表，校验通过再异地留存。</p></details>
        </div>
      </aside>
    </div>`;
  },
  mount(root, signal) {
    const panel = root.querySelector('.ss-backups');
    if (!panel) return;
    const owner = store.user;
    const active = () => !signal.aborted && owner === store.user && permitted() && panel.isConnected;
    const q = selector => panel.querySelector(selector);
    const query = q('[data-ss-query]');
    const kind = q('[data-ss-kind]');
    const message = q('[data-ss-message]');
    const result = q('[data-ss-result]');
    const initial = result.textContent;
    const back = q('[data-ss-return]');
    back.onclick = () => {
      const target = list.querySelector('.ss-selected [data-ss-verify]');
      if (!target || !active()) return;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: 'center' });
    };
    const create = q('[data-ss-create]');
    const refresh = q('[data-ss-refresh]');
    const list = q('[data-ss-list]');
    const prev = q('[data-ss-prev]');
    const next = q('[data-ss-next]');
    let data;
    let offset = 0;
    let busy = false;
    let confirming = false;
    let selected = '';
    function draw() {
      const term = query.value.trim().toLowerCase();
      const rows = (data?.items || []).filter(r => (!kind.value || kind.value === r.kind) && r.name.toLowerCase().includes(term));
      list.innerHTML = rows.slice(offset, offset + pageSize).map(item =>
        `<article data-ss-item="${esc(item.id)}" class="${item.id === selected ? 'ss-selected' : ''}">
          <div><strong>${esc(item.name)}</strong><small>${esc(item.modified)} · 数据库 ${fmtBytes(item.db_bytes)}</small></div>
          <span class="chip ${item.kind === 'full' ? 'green' : 'plain'}">${item.safety ? '安全副本' : labels[item.kind]}</span>
          <button class="btn sm" aria-label="校验 ${esc(item.name)}" data-ss-verify="${esc(item.id)}"
          ${item.can_verify ? '' : 'disabled'}>${item.can_verify ? '校验' : '不可校验'}</button>
        </article>`).join('') || (data ? `<p class="ss-blank">${data.items.length ? '没有匹配的备份，请调整筛选。' : '还没有本机备份。可先创建数据库快照。'}</p>` : '');
      q('[data-ss-range]').textContent = rows.length ? `${offset + 1}–${Math.min(offset + pageSize, rows.length)} / ${rows.length} 份` : '';
      prev.disabled = !offset;
      next.disabled = offset + pageSize >= rows.length;
      create.disabled = !data || busy;
    }
    function lock(value) {
      busy = value;
      panel.setAttribute('aria-busy', String(value));
      panel.querySelectorAll('button,input,select').forEach(el => { el.disabled = value; });
      if (!value) draw();
    }
    function clearResult() {
      selected = '';
      back.hidden = true;
      result.textContent = initial;
    }
    function reset() {
      offset = 0;
      clearResult();
      draw();
    }
    query.oninput = kind.onchange = reset;
    function turn(step) {
      offset += step;
      clearResult();
      draw();
      query.scrollIntoView({ block: 'nearest' });
    }
    prev.onclick = () => turn(-pageSize);
    next.onclick = () => turn(pageSize);
    async function load(make = false) {
      if (!active() || busy || confirming) return;
      if (make) {
        // 同一事件轮内，确认框关闭后到请求开始前也不能再打开第二个确认框。
        confirming = true;
        try {
          const confirmed = await confirmDanger({
            scope: panel, title: '创建本机数据库快照', danger: false, okText: '创建快照',
            body: `当前数据库约 ${fmtBytes(data.live_bytes)}。快照含账号和配置，保存在本机，请妥善保管。不会复制项目素材。`,
          });
          if (!confirmed) return;
        } finally {
          confirming = false;
        }
      }
      if (!active() || busy) return;
      lock(true);
      message.textContent = make ? '正在复制并检查数据库…' : '正在读取备份…';
      clearResult();
      let created;
      try {
        if (make) created = await api.createDatabaseSnapshot();
        if (!active()) return;
        const latest = await api.settingsBackups({ signal });
        if (!active()) return;
        data = latest;
        offset = 0;
        if (created) {
          query.value = kind.value = '';
          selected = created.id;
        }
        const count = key => data.items.filter(r => r.kind === key).length;
        q('.ss-stats').innerHTML = [['完整备份', count('full')], ['仅数据库', count('database')],
          ['当前数据库', fmtBytes(data.live_bytes)], ['磁盘可用', fmtBytes(data.free_bytes)]].map(([label, value]) =>
          `<div>${label}<strong>${value}</strong></div>`).join('');
        message.textContent = (created ? '已创建并检查数据库快照 ' + created.id.slice(6) : '')
          + (data.skipped ? ` 有 ${data.skipped} 个目录无法读取。` : '');
      } catch (error) {
        if (!active()) return;
        data = null;
        q('.ss-stats').replaceChildren();
        message.textContent = (created ? '快照已创建，列表读取失败。' : make ? '请先刷新核对结果，避免重复创建。' : '请点击刷新重试。') + error.message;
      } finally {
        if (active()) lock(false);
      }
    }
    list.onclick = async event => {
      const id = event.target.closest('[data-ss-verify]')?.dataset.ssVerify;
      const item = data?.items.find(r => r.id === id);
      if (!item?.can_verify || busy || !active()) return;
      selected = id;
      lock(true);
      list.querySelectorAll('[data-ss-item]').forEach(el => el.classList.toggle('ss-selected', el.dataset.ssItem === id));
      message.textContent = '正在校验 ' + item.name;
      result.textContent = message.textContent;
      const name = `<b>${esc(item.name)}</b>`;
      try {
        const report = await api.verifyBackup(id);
        if (!active()) return;
        if (report.id !== id || report.kind !== item.kind) throw new Error('备份已变化，请刷新后重试。');
        result.innerHTML = name + restoreGuide(item, report);
      } catch (error) {
        if (!active()) return;
        result.innerHTML = name + `<p class="t-bad">${esc(error.message)}</p>`;
      } finally {
        if (active()) {
          message.textContent = '';
          lock(false);
          back.hidden = false;
          result.focus({ preventScroll: true });
          result.scrollIntoView({ block: 'nearest' });
        }
      }
    };
    create.onclick = () => load(true);
    refresh.onclick = () => load();
    load();
  },
};

const categories = { user: '账号', role: '角色', path: '路径', secret: '密钥', snapshot: '备份',
  gc: '清理', model: '模型', worker: 'Worker' };

export const operationsPanel = {
  render() {
    if (!permitted()) return denied('操作日志');
    return `<section class="card ss-history">
      <div class="card-head"><h2>操作日志</h2><span class="sub">按写入顺序，最新在前</span>
        <button class="btn sm" data-ss-refresh>刷新</button></div>
      <div class="ss-tools">
        <div class="ss-sources" role="group" aria-label="日志来源">
          <button class="btn sm" data-ss-source="settings" aria-pressed="true">系统设置</button>
          <button class="btn sm" data-ss-source="config" aria-pressed="false">模型与 Worker</button>
        </div>
        <input class="ctl" data-ss-query type="search" placeholder="在本页搜索操作、对象或操作人" aria-label="搜索本页日志">
        <select class="ctl" data-ss-kind aria-label="按类型筛选本页"></select>
      </div>
      <nav class="ss-config-links" aria-label="配置来源" hidden>
        <button class="btn sm" data-settings-to="policies">查看调用策略</button>
        <button class="btn sm" data-settings-to="workers">Worker 与并发</button>
      </nav>
      <div class="ss-message" role="status" data-ss-message></div>
      <div data-ss-list class="ss-list"></div>${pager}
    </section>`;
  },
  mount(root, signal) {
    const host = root.querySelector('.ss-history');
    if (!host) return;
    const owner = store.user;
    const active = () => !signal.aborted && host.isConnected && owner === store.user && permitted();
    const q = s => host.querySelector(s);
    const query = q('[data-ss-query]');
    const kind = q('[data-ss-kind]');
    const message = q('[data-ss-message]');
    const list = q('[data-ss-list]');
    const prev = q('[data-ss-prev]');
    const next = q('[data-ss-next]');
    const refresh = q('[data-ss-refresh]');
    let source = host.dataset.ssLog || 'settings';
    let page;
    let stack = [null];
    let request = 0;
    const names = new Map();
    const roles = new Map();
    function draw() {
      if (!page || !active()) return;
      const term = query.value.trim().toLowerCase();
      const rows = page.items.map(row => {
        const label = categories[row.category];
        const actor = page.members_visible ? names.get(row.actor) || (row.actor ? '账号 #' + row.actor : '未记录') : '受限';
        const target = row.category === 'user' ? names.get(+row.target) || '账号 #' + row.target
          : row.category === 'role' ? roles.get(+row.target) || '角色 #' + row.target
          : row.category === 'gc' ? '请求检查 ' + row.target + ' 项' : row.target;
        if ((kind.value && kind.value !== row.category)
            || ![label, row.label, actor, target, row.created_at].join(' ').toLowerCase().includes(term)) return '';
        return `<article data-ss-event="${row.id}"><time>${esc(row.created_at)}</time>
          <span class="chip plain">${label}</span>
          <strong class="${row.action === 'snapshot_invalid' ? 't-bad' : ''}">${esc(row.label)}</strong>
          <span>${esc(target)}</span><small>操作人　${esc(actor)}</small></article>`;
      }).filter(Boolean);
      list.innerHTML = rows.join('') || `<p class="ss-blank">${page.items.length
        ? '本页无匹配记录。可更换筛选条件或翻页。' : '暂时没有可见的操作记录。'}</p>`;
      q('[data-ss-range]').textContent = `第 ${stack.length} 页 · 显示 ${rows.length} / ${page.items.length} 条`;
    }
    async function load(nextSource, path = [null]) {
      if (!active()) return;
      const seq = ++request;
      if (source !== nextSource) {
        query.value = '';
        kind.replaceChildren(new Option('全部类型', ''));
        source = nextSource;
      }
      kind.disabled = refresh.disabled = true;
      refresh.textContent = '读取中…';
      q('.ss-config-links').hidden = source !== 'config';
      for (const el of host.querySelectorAll('[data-ss-source]')) {
        el.setAttribute('aria-pressed', String(el.dataset.ssSource === source));
      }
      list.replaceChildren();
      q('[data-ss-range]').textContent = '';
      prev.disabled = next.disabled = true;
      page = null;
      message.textContent = '正在读取操作记录…';
      try {
        const result = await api.settingsOperations(source, path.at(-1), { signal });
        if (!active() || seq !== request) return;
        stack = path;
        page = result;
        const filter = kind.value;
        kind.innerHTML = '<option value="">全部类型</option>' + Object.entries(categories)
          .filter(([key]) => (source === 'config') === ['worker', 'model'].includes(key)
            && (result.members_visible || !['user', 'role'].includes(key)))
          .map(([key, label]) => `<option value="${key}">${label}</option>`).join('');
        kind.value = [...kind.options].some(option => option.value === filter) ? filter : '';
        kind.disabled = false;
        refresh.textContent = '刷新';
        message.textContent = source === 'settings'
          ? '从本次升级起记录设置变更与备份校验。口令、密钥和路径值不展示。'
          : '沿用配置变更记录。仅显示对象和动作，不展示参数内容。';
        prev.disabled = stack.length <= 1;
        next.disabled = !page.next_before_id;
        draw();
      } catch (err) {
        if (!active() || seq !== request) return;
        refresh.textContent = '重试第 ' + path.length + ' 页';
        message.textContent = '读取失败，点击「' + refresh.textContent + '」继续。' + err.message;
        stack = path;
      } finally {
        if (active() && seq === request) refresh.disabled = false;
      }
    }
    host.querySelectorAll('[data-ss-source]').forEach(el => {
      el.onclick = () => load(el.dataset.ssSource);
    });
    kind.onchange = query.oninput = draw;
    function turn(path) {
      query.scrollIntoView({ block: 'nearest' });
      load(source, path);
    }
    prev.onclick = () => turn(stack.slice(0, -1));
    next.onclick = () => turn([...stack, page.next_before_id]);
    // 成功后刷新查看最新记录，失败后保留这次翻页的游标链。
    refresh.onclick = () => load(source, page ? [null] : stack);
    load(source);
    // 仅补充有权查看的当前名称。历史已移除的账号保留编号，名称读取失败仍能浏览日志。
    if (store.can('user:read')) {
      Promise.allSettled([api.users({ signal }), api.roles({ signal })]).then(([users, groups]) => {
        if (!active() || !store.can('user:read')) return;
        for (const u of users.value || []) names.set(u.id, `${u.username} #${u.id}`);
        for (const r of groups.value || []) roles.set(r.id, `${r.name} #${r.id}`);
        draw();
      });
    }
  },
};
