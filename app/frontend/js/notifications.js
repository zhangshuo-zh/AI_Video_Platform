import { countText } from './job-money.js';
/* 顶栏通知铃铛（0049）：
 *
 * 需求原话是「worker 停止、掉线影响任务运行，被影响的项目所属的用户和协作者
 * 可以收到消息提醒，点击跳转至相关页面进行处理」。这里只做三件事：
 * 拉未读、画列表、点了就跳——**判定谁该收在服务端**（`notifications.inbox`），
 * 前端不认识"项目成员"这件事，也就不可能算错。
 *
 * 两条纪律：
 *
 * 1. **未读数以接口为准，不在前端自己数**。列表可能被 limit 截断，
 *    前端 filter 一遍就漏数；而且"已读"是按人记的，前端没有那份状态。
 *
 * 2. **点开不自动全标记已读**。人点开看一眼发现与自己无关，就该保留未读
 *    （否则下次真出事先被自己划掉了）。要清得显式点「全部已读」。
 */
import { store } from './store.js';
import { canVisit } from './router.js';
import { api } from './api.js';
import { escapeHtml } from './util.js';
import { gotoEntry } from './goto.js';
import { MODULES } from './modules.js';

const POLL_MS = 20000;      // 20 秒一轮，与 worker 心跳同量级；不追实时
// 面板一次取多少条。后端 Query(30, ge=1, le=100) 的上限就是 100，取满它——
// 原来不传 limit 只拿 30 条，第 31 条起在界面上无法到达（无翻页、无加载更多）。
const LIMIT = 100;
let timer = null;
let items = [];
let session = null;
let latest = 0;

// 同一标签页重登录也必须让上次请求失效。其他标签只收刷新信号，不共享正文或已读数。
function active(context) {
  return !!context && session === context && context.uid === store.user?.id;
}
// 挂在 document 上的三个监听。它们不随任何节点回收，必须记住引用成对解绑：
// visibilitychange 只在 document 上派发（不冒泡到元素），点外面与 Esc 也
// 只能挂 document。会话过期后不再 mount，靠 stopNotifications 一起收。
let visHandler = null;
let awayHandler = null;
let escHandler = null;
let keyNavHandler = null;
// 回前台补一拍要用的那两个节点：用的就是 mount 那一次的，不重新查 DOM。

/** 通知落到哪一页。
 *
 *  三个约定（2026-11-10 自查时改的，原来那条跳转**丢了子页**）：
 *
 *  1. `link_page` 与 `modules.js` 的 id 一致（服务端只存页面 id，不存 URL——
 *     端口与域名会变，路径不会）。
 *  2. `link_params.sub` 是**子页名**（人读的），而路由里的子页是**下标**：
 *     `#models/3` 是进程验证，历史通知可能仍写运行监控。名字→下标要在这里换一次，因为 `MODULES`
 *     是前端才知道的东西，服务端不该存数字（它一改顺序就全错）。
 */
function navigate(item) {
  const page = item.link_page || 'overview';
  const { sub, job_id, project_id, episode_id, shot_id, asset_id } = item.link_params || {};
  if (!canVisit(page)) return;
  const entry = MODULES.find(m => m.id === page);
  const index = entry?.subs.findIndex(label => label === sub || entry.subAliases?.[label]?.includes(sub));
  gotoEntry({ module: page, sub: index >= 0 ? index : undefined, job_id, project_id,
    episode_id, shot_id, asset_id, switchProject: project_id != null });
}

/** 画面板。
 *
 *  unread 由调用方从服务端字段传进来，不在这里数（文件头第 1 条纪律）。
 *  2026-11-11 审计实测：原来这里写的是 items.filter(x => !x.read).length，
 *  而 items 被 limit 截断——造 45 条未读，服务端 unread=45 / items=30，
 *  页脚就显示"30 条未读"，「全部已读」的启用判据也跟着少算。注释写对了、
 *  代码没跟上，正是这条纪律要防的情形。
 */
function render(menu, dot, unread, counts) {
  const summary = counts && (counts.result_attention || counts.pending_cloud || counts.unpriced)
    ? `<div class="bell-trunc" data-notice-costs>可见作业 · ${escapeHtml(countText(counts))}</div>` : '';
  if (dot) dot.hidden = unread === 0;
  paintUnreadTone(unread);

  if (!items.length) {
    menu.innerHTML = summary + '<div class="bell-empty" role="menuitem" tabindex="-1" aria-disabled="true">没有通知</div>';
    return;
  }
  // 截断提示的判据是「未读有没有全在列表里」，不是 unread > items.length：
  // 列表按 id 倒序取最近 N 条，已读的那些也占名额。最新 100 条里若 90 条已读、
  // 10 条未读，而真实未读 45，那时 45 > 100 为假、却仍有 35 条未读看不见。
  // 这里数 items 是为了判断要不要提示；角标与页脚的数字仍然只用服务端的
  // unread——两者不是一回事，别把这一行当成"又在前端自己数未读"。
  const shownUnread = items.filter((x) => !x.read).length;
  const truncated = shownUnread < unread;
  const rows = items.map((item) => `
    <button role="menuitem" class="bell-item ${item.read ? '' : 'unread'}" data-id="${item.id}">
      <div class="bt">
        <span class="chip ${item.level === 'bad' ? 'red'
                          : (item.level === 'warn' ? 'amber' : 'plain')}">${escapeHtml(item.kind_label || item.kind)}</span>
        <b>${escapeHtml(item.title)}</b>
      </div>
      ${item.body ? `<div class="bd">${escapeHtml(item.body)}</div>` : ''}
      <div class="bm">${escapeHtml(String(item.created_at || '').slice(0, 16))}
        ${item.read ? '' : ' · 未读'}</div>
    </button>`).join('');

  menu.innerHTML = `${summary}${rows}
    ${truncated ? `<div class="bell-trunc">未读共 ${unread} 条，这里只列出最近 ${items.length} 条。
      「全部已读」仍会清掉全部未读（含没列出来的）。</div>` : ''}
    <div class="bell-foot">
      <span class="hint">${unread} 条未读</span>
      <button role="menuitem" class="btn xs" id="bell-read-all" ${unread ? '' : 'disabled'}>全部已读</button>
    </div>`;
}

function unavailable(context, dot, menu, err) {
  const changed = err?.status === 409;
  const when = context.lastSuccess ? '上次同步于 ' + context.lastSuccess : '尚未成功同步';
  const message = changed ? '登录账号已切换，请刷新页面。' : '通知同步失败。' + when;
  items = [];
  dot.hidden = true;
  paintUnreadTone(0);
  context.btn.title = message;
  context.btn.classList.add('is-stale');
  context.btn.setAttribute('aria-label', message);
  menu.innerHTML = `<div class="bell-empty"><div role="status">${escapeHtml(message)}</div>
    <button class="btn xs bell-retry" role="menuitem">重新同步</button></div>`;
}

async function refresh(dot, menu) {
  const context = session;
  if (!active(context)) return false;
  const ticket = ++latest;
  try {
    // 收起时只拉未读。打开时以接口返回的总数为准，最多展示最近 100 条。
    const payload = await api.notifications(!menu, menu ? LIMIT : undefined, context.uid);
    if (!active(context) || ticket !== latest) return false;
    const unread = payload?.unread;
    if (!Number.isSafeInteger(unread) || unread < 0 || !Array.isArray(payload?.items)) throw Error('通知响应不完整');
    context.lastSuccess = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    context.btn.title = '通知';
    context.btn.classList.remove('is-stale');
    context.btn.setAttribute('aria-label', `通知，${unread} 条未读`);
    if (menu) {
      const focus = menu.contains(document.activeElement) ? document.activeElement : null;
      const scroll = menu.scrollTop;
      items = payload.items;
      render(menu, dot, unread, payload.job_counts);
      if (focus && !menu.hidden) {
        const old = menuItems().find(el => focus.dataset.id ? el.dataset.id === focus.dataset.id :
          focus.id && el.id === focus.id);
        (old || menuItems()[0])?.focus({ preventScroll: true });
      }
      menu.scrollTop = scroll;
    } else {
      dot.hidden = unread === 0;
      paintUnreadTone(unread);
    }
  } catch (err) {
    if (!active(context) || ticket !== latest) return false;
    const focused = menu?.contains(document.activeElement);
    unavailable(context, dot, context.menu, err);
    if (focused) menuItems()[0]?.focus();
  }
  return true;
}

/** 有未读时给铃铛换个色（`.has-unread`）。只改颜色不改尺寸——
 *  那一栏左右都有间距，宽度一变会跳。 */
function paintUnreadTone(unread) {
  const btn = document.getElementById('bell-btn');
  if (btn) btn.classList.toggle('has-unread', unread > 0);
}


/** 收起菜单并同步 aria。三处调用（点外面、Esc、点条目）共用一份，
 *  免得漏掉 `aria-expanded` 让读屏软件以为它还开着。 */
function closeMenu() {
  const btn = document.getElementById('bell-btn');
  const menu = document.getElementById('bell-menu');
  if (menu) menu.hidden = true;
  if (btn) btn.setAttribute('aria-expanded', 'false');
}


/** 菜单里可以被方向键走过的那些项。已禁用的不算（「全部已读」在 0 条未读时
 *  是 disabled，焦点停在它上面按回车什么也不会发生，等于死角）。 */
function menuItems() {
  const menu = document.getElementById('bell-menu');
  if (!menu) return [];
  return Array.from(menu.querySelectorAll('[role="menuitem"]'))
    .filter((el) => !el.disabled);
}




export function mountNotifications() {
  const btn = document.getElementById('bell-btn');
  const menu = document.getElementById('bell-menu');
  const dot = document.getElementById('bell-dot');
  if (!btn || !menu || !dot) { stopNotifications(); return; }

  // 先收掉上一轮（2026-11-11 F-05 修的一个真缺陷：这行原来在函数末尾，
  // 那时 stopNotifications 只清计时器、没有副作用；现在它连 document 监听
  // 也一起解绑，留在末尾就会把**刚挂上的**方向键与 Esc 当场摘掉——实测
  // 菜单能点开、焦点也进去了，但方向键和 Esc 全无反应。收尾要放在开头。
  stopNotifications();

  if (!store.user?.id) return;
  const context = session = { uid: store.user.id, btn, menu, dot, lastSuccess: '', channel: null, saving: false };
  try {
    context.channel = new BroadcastChannel('fastvideo-inbox');
    context.channel.onmessage = ({ data }) => {
      if (data === 'invalidate' && active(context) && !document.hidden) refresh(dot, menu.hidden ? null : menu);
    };
  } catch { /* 不支持广播时沿用轮询与前台刷新。 */ }
  refresh(dot, null);

  // 节点级委托只挂一次。会话过期后重新登录会再调一次 mountNotifications，
  // 而铃铛这两个节点一直在 body 里、不随视图回收：不判一次就会叠两份 click，
  // 一次点击开→关，看上去像铃铛坏了。要重挂的只有轮询与 document 监听。
  if (!btn.__bellBound) {
    btn.__bellBound = true;
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const current = session;
      if (!active(current)) return;
      if (!menu.hidden) { closeMenu(); return; }
      items = [];
      menu.innerHTML = '<div class="bell-empty" role="status">正在同步通知…</div>';
      menu.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      if (await refresh(dot, menu) && !menu.hidden && active(current)) menuItems()[0]?.focus();
    });

    menu.addEventListener('click', async (e) => {
      const current = session;
      if (!active(current) || current.saving || menu.hidden) return;
      if (e.target.closest('.bell-retry')) {
        await refresh(dot, menu);
        return;
      }
      const readAll = e.target.closest('#bell-read-all');
      const row = e.target.closest('.bell-item');
      const item = row && items.find(x => x.id === Number(row.dataset.id));
      if (!readAll && !item) return;
      current.saving = true;
      try {
        if (readAll || !item.read) {
          await api.markNotificationsRead(readAll ? [] : [item.id], current.uid);
          if (!active(current)) return;
          current.channel?.postMessage('invalidate');
        }
        closeMenu();
        btn.focus();
        if (item) navigate(item);
        refresh(dot, null);
      } catch (err) {
        if (!active(current)) return;
        ++latest;
        unavailable(current, dot, menu, err);
        if (!menu.hidden) menuItems()[0]?.focus();
      } finally {
        current.saving = false;
      }
    });
  }

  // 点外面收起（与顶栏其它菜单同一套行为）
  awayHandler = (e) => {
    if (!menu.hidden && !menu.contains(e.target) && !btn.contains(e.target)) {
      closeMenu();
    }
  };
  document.addEventListener('click', awayHandler);

  // **Esc 关闭**（2026-11-10 自查补的）：顶栏的项目菜单、集菜单、用户菜单
  // 三个都支持 Esc（见 app.js 的 closeProjMenu/closeEpMenu 与 bindUserMenu），
  // 只有这一处漏了——键盘用户点开之后没有退路。同一套外壳就该有同一套行为。
  escHandler = (e) => {
    if (e.key === 'Escape' && !menu.hidden) {
      closeMenu();
      btn.focus();          // 焦点还给铃铛，否则会掉到 body 上
    }
  };
  document.addEventListener('keydown', escHandler);
  // 方向键在菜单里移动焦点（2026-11-11 审计 F-05）：菜单声明了 role=menu、
  // 里面也有 menuitem 了，但原来只有 Esc——键盘用户打开之后只能靠 Tab
  // 一个个挪，与顶栏另外三个菜单的行为不一致（项目菜单支持 ArrowUp/Down/Enter）。
  // 这里补齐同一套：上下循环、Home/End 到两端、Enter 交给按钮自己点。
  keyNavHandler = (e) => {
    if (menu.hidden) return;
    const rows = menuItems();
    if (!rows.length) return;
    const at = rows.indexOf(document.activeElement);
    if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      rows[e.key === 'Home' ? 0 : rows.length - 1].focus();
      return;
    }
    const step = e.key === 'ArrowDown' ? 1 : (e.key === 'ArrowUp' ? -1 : 0);
    if (!step) return;
    e.preventDefault();
    const next = at < 0 ? (step > 0 ? 0 : rows.length - 1)
      : (at + step + rows.length) % rows.length;
    rows[next].focus();
  };
  document.addEventListener('keydown', keyNavHandler);

  // 轮询：卸载时由调用方 stopNotifications 清掉，避免切页后还在跑
  let polling = false;
  const poll = async () => {
    if (polling) return;
    polling = true;
    try {
      await refresh(dot, menu.hidden ? null : menu);
    } finally {
      polling = false;
    }
  };
  timer = setInterval(() => {
    // 后台标签页不发（2026-11-10 审计，与 monitor.js／app.js 同一纪律）。
    // 原来这条轮询不看 document.hidden：人在别的标签页干活时它照跑，
    // 而屏幕上没有"让人知道"的对象。
    if (document.hidden) return;
    poll();
  }, POLL_MS);

  // 回前台补一拍（2026-11-11 审计 F-04）：只跳过不够——人在别的标签页待了
  // 十分钟，切回来看到的还是十分钟前那个角标，而这十分钟里 worker 可能
  // 已经掉线了。补这一下才让"回来看到的就是现在"，不额外加轮询。
  visHandler = () => {
    if (document.hidden) return;
    poll();
  };
  document.addEventListener('visibilitychange', visHandler);
}

/** 收掉这一套：计时器 + 三个 document 监听。
 *
 *  为什么要收监听而不只是计时器：会话过期走的是 app:unauthorized →
 *  登录闸门，**不重新加载页面**（app.js:769）。只停计时器的话，过期之后
 *  每一次点外面、每一次按 Esc 都还在跑旧闭包；而重新登录会再 mount 一次，
 *  于是同一件事叠两份回调。 */
export function stopNotifications() {
  if (session) {
    session.channel?.close();
    session.menu.replaceChildren();
    session.btn.title = '通知';
    session.btn.setAttribute('aria-label', '通知');
    session.btn.classList.remove('has-unread', 'is-stale');
    session.dot.hidden = true;
  }
  closeMenu();
  session = null;
  ++latest;
  items = [];
  if (keyNavHandler) { document.removeEventListener('keydown', keyNavHandler); keyNavHandler = null; }
  if (timer) { clearInterval(timer); timer = null; }
  if (visHandler) { document.removeEventListener('visibilitychange', visHandler); visHandler = null; }
  if (awayHandler) { document.removeEventListener('click', awayHandler); awayHandler = null; }
  if (escHandler) { document.removeEventListener('keydown', escHandler); escHandler = null; }
}
