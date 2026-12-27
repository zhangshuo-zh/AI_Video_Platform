// api.js 用的是**命名导出** `export const api = {...}`（不是默认导出，
// 也不是纯命名空间）。写成 `import * as api` 会拿到 `{ api: {...}, toJson... }`，
// 于是 `api.runtimePaths` 是 undefined——页面报 "api.runtimePaths is not a
// function" 并显示"这一页没有渲染出来"。2026-11-11 搬家时连踩两次这个坑
// （先写命名空间、再猜默认导出），真浏览器一眼可见，但 js_load_check 只验
// "模块能加载"，验不到这个；所以本页的验收必须留在浏览器脚本里。
import { setEditSession, watchUnload } from '../edit-session.js';
import { fieldError } from '../ui/form-feedback.js';
import { api } from '../api.js';
import { alertNotify } from './models/shared.js';
import { store } from '../store.js';
import { mountGc } from './models/storage-gc.js';
import { confirmDanger, escapeHtml, errorBox, bindRetryButtons } from '../util.js';

// 运行时设置只属于这次挂载。请求失败时保留同页其它卡片，不复用旧账号的数据。
function activeCard(card) {
  const session = store.user;
  return () => card.isConnected && session === store.user && store.can('system:config');
}

function unavailable(label, err) {
  return `<section class="card mt-card" data-retry-section="${escapeHtml(label)}">${errorBox(label, err)}</section>`;
}

/* ================= 供应商密钥（0052 密文存储，2026-11-11） =================
 * 管理员在页面上配密钥，值以 AES-256-GCM 密文落库，KEK 只在环境变量里。
 *
 * 三条前端纪律（明文只许存在一次，就在那个 input 里）：
 *   1. **保存成功后立刻清空输入框**。不回填、不缓存、不写 localStorage。
 *   2. **页面永远不显示明文**，只显示指纹（sha256 前 8 位）与长度。
 *   3. 环境变量优先时明说"库里的值不生效"——否则人会以为保存失败了。
 *
 * 为什么做成"点开一行才出现输入框"而不是每行常驻 input：常驻会让整页
 * 的 DOM 里躺着 8 个 type=password 的框，浏览器密码管理器会来抢着保存，
 * 而且截屏/投屏时更容易露。点开才渲染，关闭即销毁。
 */
export function secretValuesCard(data) {
  const items = data.items || [];
  if (!items.length) return '';
  const ready = data.kek_ready;

  const rows = items.map((it) => {
    const tone = !it.present ? 'gray' : it.source === 'env' ? 'blue' : 'green';
    const srcText = !it.present ? '未配置'
      : it.source === 'env' ? '来自环境变量'
        : '来自页面保存';
    return `<tr data-sv="${escapeHtml(it.env_name)}" data-present="${!!it.present}" data-source="${escapeHtml(it.source)}">
      <td><b>${escapeHtml(it.env_name)}</b></td>
      <td data-field="指纹">${it.present
        ? `<code class="u-fs-11">${escapeHtml(it.preview || '')}</code>
           <div class="t-desc u-fs-11">${it.length} 字符</div>`
        : '<span class="t-dim">—</span>'}</td>
      <td><span class="chip ${tone}">${escapeHtml(srcText)}</span></td>
      <td><div class="sv-acts-cell">
        <button class="btn xs" aria-label="${it.present ? '更换' : '设置'} ${escapeHtml(it.env_name)}" data-sv-edit="${escapeHtml(it.env_name)}">${it.present ? '更换' : '设置'}</button>
        ${it.source === 'db'
          ? `<button class="btn xs ghost" data-sv-del="${escapeHtml(it.env_name)}">删除</button>` : ''}
      </div></td>
    </tr>`;
  }).join('');

  return `<div class="card mt-card" id="mc-secret-values" data-ready="${!!ready}" data-kek-env="${escapeHtml(data.kek_env || '')}">
    <div class="card-head">
      <h2>供应商密钥</h2>
      <span class="sub">密钥密文存库，主密钥只在环境变量</span>
    </div>
    <div class="card-body">
      ${ready ? '' : `<p class="t-bad u-mt-0">
        <b>没有配置 ${escapeHtml(data.kek_env)}，现在不能保存密钥。</b><br>
        没有主密钥就无法加密，平台不会以明文存储，所以这里先禁用。
        生成方法：<code>python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"</code>
        然后把结果写进环境变量并重启 API。</p>`}
      <p class="hint u-mt-0">
        <b>保存后下一次执行作业生效</b>（已在队列里排队的也按新值），不用重启。
        已在跑的那一单不受影响。<br>
        <b>环境变量优先</b>：同一把密钥若进程环境里也有值，以环境为准，这里存的密文不生效。
      </p>
      <div class="table-wrap"><table class="table" data-ops="compact">
        <thead><tr><th>变量</th><th>指纹</th><th>当前生效</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
    </div>
  </div>`;
}

/** 挂载密钥卡：设置 / 保存 / 删除 / 取消，全部 root 委托。 */
export function mountSecretValues(root, bindRetries, signal) {
  const card = root.querySelector('#mc-secret-values');
  if (!card || card.__svBound) return;
  card.__svBound = true;

  const active = activeCard(card);
  const repaint = async () => {
    let data;
    try {
      data = await api.secretValues();
    } catch (error) {
      if (!active()) return;
      card.outerHTML = unavailable('供应商密钥', error);
      bindRetries();
      return;
    }
    if (!active()) return;
    card.outerHTML = secretValuesCard(data);
    mountSecretValues(root, bindRetries, signal);
  };

  const openSecretModal = (envName, row) => {
    const data = { kek_ready: card.dataset.ready === 'true', kek_env: card.dataset.kekEnv };
    const item = { present: row.dataset.present === 'true', source: row.dataset.source };
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dlg = document.createElement('dialog');
    dlg.className = 'asset-reference-dialog sv-dialog';
    const envTip = item?.source === 'env'
      ? `<p class="hint">当前正使用进程环境变量中的 <code>${escapeHtml(envName)}</code>（环境优先）；此处保存的密文会留作库内备用。</p>`
      : '<p class="hint">保存后以下一次执行作业生效（密文采用 AES-256-GCM 落库，页面永不回显明文）。</p>';
    const kekTip = data.kek_ready ? ''
      : `<p class="t-bad">未配置环境变量 <code>${escapeHtml(data.kek_env || 'PLATFORM_SECRET_KEK')}</code>，当前无法加密保存。</p>`;
    dlg.innerHTML = `<form class="stack" method="dialog">
      <h2>${item?.present ? '更换' : '设置'}供应商密钥 · <code>${escapeHtml(envName)}</code></h2>
      ${kekTip}${envTip}
      <input class="ctl sv-modal-input" aria-required="true" type="password" autocomplete="new-password"
             aria-label="${escapeHtml(envName)} 新密钥" data-sv-input="${escapeHtml(envName)}"
             placeholder="粘贴新密钥（必填，保存后立即清空）"${data.kek_ready ? '' : ' disabled'}>
      <div class="row sv-dialog-acts">
        <button class="btn" type="button" data-act="cancel">取消</button>
        <button class="btn primary" type="submit" data-act="save"${data.kek_ready ? '' : ' disabled'}>保存密文</button>
      </div>
    </form>`;
    const input = dlg.querySelector('[data-sv-input]');
    const saveBtn = dlg.querySelector('[data-act="save"]');
    const stop = watchUnload(() => dlg.isConnected && !!input?.value, signal);
    let saving = false;
    const close = () => {
      if (saving) return;
      stop();
      if (input) input.value = '';
      dlg.close();
      dlg.remove();
      if (opener?.isConnected) opener.focus({ preventScroll: true });
    };
    dlg.addEventListener('click', (ev) => { if (ev.target === dlg) close(); });
    dlg.addEventListener('cancel', (ev) => { ev.preventDefault(); close(); });
    dlg.querySelector('[data-act="cancel"]').addEventListener('click', close);
    dlg.querySelector('form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (!active() || saveBtn.disabled || !data.kek_ready) return;
      const value = input ? input.value.trim() : '';
      if (!value) {
        return fieldError(input, '请粘贴新密钥。');
      }
      saving = true;
      input.readOnly = saveBtn.disabled = true;
      try {
        await api.saveSecretValue(envName, value);
        saving = false;
        // **明文只在这里存在一次**：保存成功立刻清空并关闭销毁。
        if (input) input.value = '';
        if (!active()) return;
        close();
        alertNotify(`已保存 ${envName}（密文）。下一单生效。`);
        try { await repaint(); } catch { alertNotify('密钥已保存，列表暂时无法刷新。', 'err'); }
      } catch (err) {
        if (!active()) return;
        saving = input.readOnly = saveBtn.disabled = false;
        alertNotify(`保存失败：${err.message}`, 'err');
      }
    });
    // 原生 dialog 仍进入浏览器顶层，宿主卸载时输入框随之销毁。
    card.append(dlg);
    dlg.showModal();
    if (data.kek_ready) input?.focus();
  };

  card.addEventListener('click', async (e) => {
    const edit = e.target.closest('[data-sv-edit]');
    const del = e.target.closest('[data-sv-del]');

    if (edit) {
      if (active()) openSecretModal(edit.dataset.svEdit, edit.closest('[data-sv]'));
      return;
    }

    if (del) {
      const name = del.dataset.svDel;
      if (!(await confirmDanger({
        title: '删除这把密钥？',
        body: `将删除库里保存的 <code>${escapeHtml(name)}</code> 密文。`
              + '删除后如果环境变量里也没有，相应能力就无法调用。',
        okText: '删除',
      }))) return;
      if (!active()) return;
      del.disabled = true;
      try {
        await api.deleteSecretValue(name);
        if (!active()) return;
        alertNotify(`已删除库里保存的 ${name}。`);
        await repaint();
      } catch (err) {
        if (!active()) return;
        del.disabled = false;
        alertNotify(`删除失败：${err.message}`, 'err');
      }
    }
  });
}

export function runtimePathsCard(data) {
  const items = data.items || [];
  if (!items.length) return '';

  const STATE_TONE = { ok: 'green', missing: 'red', unknown: 'gray' };
  const STATE_TEXT = { ok: '可用', missing: '路径不在', unknown: '未配置' };

  const rows = items.map((it) => {
    const locked = it.locked;
    const pending = it.saved_value && it.saved_value !== it.effective;
    const tone = STATE_TONE[it.state] || 'gray';
    const shown = it.effective || '（未配置）';
    return `<tr data-rp="${escapeHtml(it.env_name)}" data-state="${escapeHtml(it.state)}" data-locked="${!!locked}">
      <td><b>${escapeHtml(it.label)}</b>
        <div class="t-dim u-fs-11">${escapeHtml(it.env_name)}</div>
        ${it.hint ? `<div class="t-desc">${escapeHtml(it.hint)}</div>` : ''}</td>
      <td data-field="当前生效值"><code class="u-fs-11">${escapeHtml(shown)}</code>
        <div class="t-desc u-fs-11">${
          it.source === 'env' ? '来自环境变量（页面改不动）'
            : it.source === 'web' ? '来自这里保存的值'
              : '跟随内置默认'}</div>
        ${it.detail && it.state !== 'ok'
          ? `<div class="t-dim u-fs-11">${escapeHtml(it.detail)}</div>` : ''}</td>
      <td><span class="chip ${tone}">${STATE_TEXT[it.state] || it.state}</span></td>
      <td>${locked
        ? '<span class="chip gray">环境变量优先 · 只读</span>'
        : `<span class="ops-write-path">可编辑 · 下一单生效</span>
           <input class="ctl sm" aria-label="${escapeHtml(it.label)} 路径" data-rp-input="${escapeHtml(it.env_name)}"
                  value="${escapeHtml(it.saved_value || '')}"
                  placeholder="/绝对路径，留空保存即清除">
           <button class="btn xs" data-rp-save="${escapeHtml(it.env_name)}">保存</button>
           ${it.saved_value ? `<button class="btn xs ghost" data-rp-clear="${escapeHtml(it.env_name)}">清除</button>` : ''}`}
        ${pending ? '<div class="t-desc u-fs-11">已保存；与当前生效值不同，说明环境变量里另有一份（环境优先）</div>' : ''}
      </td>
    </tr>`;
  }).join('');

  return `<div class="card mt-card" id="mc-runtime-paths">
    <div class="card-head">
      <h2>本地运行时路径</h2>
      <span class="sub">可编辑 ${items.filter(it => !it.locked).length} · 环境只读 ${items.filter(it => it.locked).length}</span>
      <button class="btn sm" data-settings-to="workers">Worker 与并发</button>
    </div>
    <div class="card-body">
      <p class="hint u-mt-0">
        <b>保存后下一次执行作业生效</b>（已在队列里排队的也按新值），不用重启。
        已在跑的那一单不受影响。<br>
        留空保存会清除该项的页面配置。标有「环境变量优先」的路径只能在环境中修改。
      </p>
      <div class="table-wrap"><table class="table" data-ops="compact">
        <thead><tr><th>参数</th><th>当前生效值</th><th>状态</th><th>在这里改</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      ${data.note ? `<p class="t-desc u-mb-0">${escapeHtml(data.note)}</p>` : ''}
    </div>
  </div>`;
}

/** 挂载：保存 / 清除两件事，都用 root 委托（本仓做法，见 345910b 那条守卫）。 */
export function mountRuntimePaths(root) {
  const card = root.querySelector('#mc-runtime-paths');
  if (!card || card.__rpBound) return;
  card.__rpBound = true;
  const active = activeCard(card);
  card.addEventListener('click', async (e) => {
    const saveBtn = e.target.closest('[data-rp-save]');
    const clearBtn = e.target.closest('[data-rp-clear]');
    if (!saveBtn && !clearBtn) return;
    const envName = (saveBtn || clearBtn).dataset.rpSave || (saveBtn || clearBtn).dataset.rpClear;
    const input = card.querySelector(`[data-rp-input="${envName}"]`);
    const path = clearBtn ? '' : (input ? input.value.trim() : '');
    if (!active() || card.hasAttribute('aria-busy')) return;
    card.setAttribute('aria-busy', 'true');
    const actions = card.querySelectorAll('[data-rp-save], [data-rp-clear]');
    actions.forEach(action => { action.disabled = true; });
    const submitted = input?.value;
    try {
      const data = await api.saveRuntimePath(envName, path);
      if (!active()) return;
      // 接口返回整张卡。保留其它行的草稿，以及请求中对当前行追加的输入。
      const drafts = new Map();
      for (const field of card.querySelectorAll('[data-rp-input]')) {
        if (field === input ? field.value !== submitted : field.value !== field.defaultValue) {
          drafts.set(field.dataset.rpInput, field.value);
        }
      }
      card.outerHTML = runtimePathsCard(data);
      for (const field of root.querySelectorAll('[data-rp-input]')) {
        if (drafts.has(field.dataset.rpInput)) field.value = drafts.get(field.dataset.rpInput);
      }
      mountRuntimePaths(root);
      alertNotify(path ? `已保存 ${envName}，下一单即生效。`
        : `已清除 ${envName} 的页面配置。`);
    } catch (err) {
      if (!active()) return;
      card.removeAttribute('aria-busy');
      actions.forEach(action => { action.disabled = false; });
      alertNotify(`保存失败：${err.message}`, 'err');
    }
  }, { once: false });
}

// 读取和挂载之间仅保留当前页面的预览，重试仍由单卡入口处理。
const previews=new WeakMap();
const cleaner={
  label:'废片清理预览',
  read:signal=>api.systemGcPreview(undefined,{signal}),
  render(data,signal){
    if(!signal?.aborted)previews.set(store.user,data);
    return '<div id="mc-gc-cleaner" class="card mt-card sg-gc"></div>';
  },
  mount(root,bind,signal){
    const host=root.querySelector('#mc-gc-cleaner');
    if(host)mountGc(host,signal,{initial:previews.get(store.user),global:true});
    previews.delete(store.user);
  },
};
const panels = [
  { label: '本地运行时路径', read: signal => api.runtimePaths({ signal }), render: runtimePathsCard, mount: mountRuntimePaths },
  { label: '供应商密钥', read: signal => api.secretValues({ signal }), render: secretValuesCard, mount: mountSecretValues },
  cleaner,
];

async function readPanel(panel, signal) {
  try {
    const data = await panel.read(signal);
    return panel.render(data,signal);
  } catch (error) {
    return unavailable(panel.label, error);
  }
}

export default {
  async render({ signal } = {}) {
    if (!store.can('system:config')) {
      return '<div class="card"><div class="empty"><div class="empty-t">参数管理需要系统配置权限</div></div></div>';
    }
    const owner = store.user;
    const cards = await Promise.all(panels.map(panel => readPanel(panel, signal)));
    if (signal?.aborted || owner !== store.user || !store.can('system:config')) return;
    return `<nav class="ss-services" aria-label="参数概览">
      <button data-ss-locate="paths"><strong>运行路径</strong><span></span></button>
      <button data-ss-locate="secrets"><strong>供应商密钥</strong><span></span></button>
      <button data-ss-locate="gc"><strong>废片清理</strong><span>查看清理预览</span></button>
      <button data-ss-locate="drafts" hidden><strong>未保存</strong><span></span></button>
    </nav>` + cards.join('');
  },

  mount(root, signal) {
    const host = root.querySelector('.ops-settings');
    const active = activeCard(host);
    // 同一次挂载复用同一回调。补绑新错误卡时，已有按钮不重复注册。
    const bindRetries = () => bindRetryButtons(root, refresh);
    const refresh = async event => {
      const btn = event.currentTarget;
      const card = btn?.closest('[data-retry-section]');
      if (!card || !host.contains(card) || !active() || signal?.aborted || btn.disabled) return;
      const panel = panels.find(item => item.label === card.dataset.retrySection);
      if (!panel) return;
      btn.disabled = true;
      const html = await readPanel(panel, signal);
      if (!active() || signal?.aborted || !card.isConnected) return;
      card.outerHTML = html;
      panel.mount(root, bindRetries, signal);
      bindRetries();
    };
    panels.forEach(panel => panel.mount(root, bindRetries, signal));
    bindRetries();
    const nav = host.querySelector('.ss-services');
    if (!nav) return;
    const drafts = () => [...host.querySelectorAll('[data-rp-input]')].filter(f => f.value !== f.defaultValue);
    const busy = () => host.querySelector('#mc-runtime-paths[aria-busy]');
    setEditSession({
      dirty: () => active() && !!(busy() || drafts().length),
      matches: () => false,
      confirmDiscard: () => busy() ? Promise.resolve(false) : confirmDanger({
        scope: host, title: '运行路径尚未保存', body: `还有 ${drafts().length} 项路径改动，离开后将丢失。`, okText: '放弃并离开',
      }),
      discard: () => drafts().forEach(f => { f.value = f.defaultValue; }),
    }, signal);
    // 宽屏和触控目录共用定位逻辑；单卡保存或重试替换节点后重新统计。
    const button = key => nav.querySelector(`[data-ss-locate="${key}"]`);
    const count = sel => host.querySelectorAll(sel).length;
    const sync = () => {
      const paths = count('[data-rp]');
      const secrets = count('[data-sv]');
      button('paths').lastElementChild.textContent = paths
        ? `${count('[data-state=ok][data-rp]')} / ${paths} 可用 · ${count('[data-state=missing][data-rp]')} 项缺失` : '查看加载状态';
      button('secrets').lastElementChild.textContent = secrets
        ? `${count('[data-sv][data-present=true]')} / ${secrets} 已配置 · ${count('[data-sv][data-source=env]')} 项环境优先` : '查看加载状态';
      button('drafts').hidden = !drafts().length;
      button('drafts').lastElementChild.textContent = `定位下一项 · 共 ${drafts().length} 项`;
    };
    nav.onclick = event => {
      const key = event.target.closest('button')?.dataset.ssLocate;
      if (key) host.querySelector(`[data-locate="${key}"]`)?.click();
    };
    host.addEventListener('input', e => { if (e.target.matches('[data-rp-input]')) sync(); }, { signal });
    const observer = new MutationObserver(sync);
    observer.observe(host, { childList: true });
    signal.addEventListener('abort', () => observer.disconnect(), { once: true });
    sync();
  },
};
