/**
 * 应用入口：侧栏、命令面板、项目选择器、启动流程。
 * 页面内容全部由 router + views 负责，这里只管壳。
 */
import { clearFieldError, fieldError } from './ui/form-feedback.js';
import { preparation } from './workspace/preparation.js';
import { followOverlayArea } from './ui/visual-area.js';
import { setupModuleSheet } from './ui/module-sheet.js';
import { mountHelpTips } from './help-tips.js';
import { guardEdit, resetUnloadChecks } from './edit-session.js';
import { clearTemporary, hasTemporaryDrafts } from './studio/memory.js';
import { commandSearch } from './studio/search.js';
import { projectLabel } from './project-label.js';
import { applyPreferences, preferences, rememberAction } from './studio/preferences.js';
import { MODULES, subIcon } from './modules.js';
import { store } from './store.js';
import { api } from './api.js';
import { gotoEntry } from './goto.js';
import { canVisit as allowed, renderView as goView, refreshView, refreshForCurrentMount, suspendSession, resumeSession } from './router.js';
import { escapeHtml, announce, setInert, confirmDanger } from './util.js';
import { applyPicks, restorePicks, watchPicks } from './pick.js';
import { mountNotifications, stopNotifications } from './notifications.js';
import { setupRightQueueDock } from './right-dock.js';

/* ---------------- worker 状态条 ---------------- */

// 顶栏只显示后端已确认的状态。详情按需读取。
let workerSpoken = null;      // 上一次播报过的 worker/队列口径
let workerOnlineSpoken = null;

function paintWorker() {
  const w = store.confirmedWorker;
  const dot = document.getElementById('worker-dot');
  const label = document.getElementById('worker-label');
  const queue = document.getElementById('queue-label');
  const status = document.getElementById('worker-status');
  const trigger = document.getElementById('queue-toggle');
  const q = w?.queue;
  const known = !!w;
  const online = known && w.online;
  const alerts = known ? w.alerts?.length || 0 : 0;
  label.textContent = !known ? '状态待更新' : alerts ? `${alerts} 条告警` : online ? 'Worker 在线' : 'Worker 离线';
  status.title = `平台监控 · ${store.workerError || label.textContent}`;
  status.setAttribute('aria-label', status.title);
  dot.className = 'dot ' + (alerts ? 'warning' : online ? 'live' : 'idle');
  const counted = known && Number.isFinite(q?.queued) && Number.isFinite(q?.running);
  const total = counted ? q.queued + q.running : null;
  const summary = counted ? `运行 ${q.running} · 等待 ${q.queued}` : '状态待更新';
  queue.textContent = counted ? (total > 99 ? '99+' : total) : '—';
  trigger.title = `队列 · ${summary}`;
  trigger.setAttribute('aria-label', trigger.title);
  trigger.dataset.busy = String(total > 0);
  if (!counted) return;
  const spoken = label.textContent + '|' + summary;
  if (workerSpoken !== null && workerSpoken !== spoken) {
    announce(label.textContent + '，' + summary, online !== workerOnlineSpoken);
  }
  workerSpoken = spoken;
  workerOnlineSpoken = online;
}

/* ---------------- 侧栏 ---------------- */

function buildNav() {
  const nav = document.getElementById('nav');
  // 没权限的模块连入口都不给（真正的拦截在服务端，这里只是别让人白点）
  const visible = MODULES.filter((m) => !m.hidden && allowed(m));
  // 0037 分组：任务书 §11 要的是"按我在做什么"找入口，不是按模块名列表。
  // 展示顺序按工作流排列，模块 id 与二级页下标不变。
  // 深链 #assets/1/a57 这类地址照旧有效（为导航调整而删页面是任务书明确禁止的）。
  const groups = [];
  visible.forEach((m) => {
    const key = m.group || (m.utility ? '__utility' : '__plain');
    let bucket = groups.find((g) => g.key === key);
    if (!bucket) { bucket = { key, label: m.group_label || '', items: [] }; groups.push(bucket); }
    bucket.items.push(m);
  });
  nav.innerHTML = groups.map((g) => {
    const body = g.items.map((m) => {
      // 真 <button>：Tab 能停、Enter／空格直接触发（浏览器自带，不用另写激活逻辑）。
      // 原来是 <div> 且只监听 click——键盘用户整条侧栏一个入口都进不去，
      // 读屏也只把它当成一段普通文字。
      const item = `<button type="button" class="nav-item" data-v="${m.id}" title="${escapeHtml(m.label)}" data-short="${escapeHtml(m.short || m.label.slice(0, 2))}" data-label="${escapeHtml(m.label)}" aria-label="${escapeHtml(m.label)}"><span class="nav-ico" aria-hidden="true"><svg><use href="#${m.icon}"/></svg></span><span class="nav-lbl">${m.label}</span></button>`;
      if (!m.subs.length) return item;
      const subs = m.subs
        .map((s, i) => `<button type="button" class="sub${i === 0 ? ' on' : ''}"><span class="sub-ico" aria-hidden="true"><svg><use href="#${subIcon(m.id, s)}"/></svg></span>${s}</button>`).join('');
      // 内层那圈 `.nav-sub-in` 是动效的必需品：`grid-template-rows:0fr` 要压的是
      // 一个可以缩到 0 的行，padding/gap 必须住在内层，否则那条内边距撑着一个
      // "0 高度"的容器，缩回时收不干净（app.css 的 .nav-sub 注释写了为什么不用 display 切换）
      return `<div class="nav-group${m.utility ? ' utility' : ''}">${item}`
        + `<div class="nav-sub"><div class="nav-sub-in">${subs}</div></div></div>`;
    }).join('');
    if (!g.label) return body;
    return `<div class="nav-section"><div class="nav-section-t">${g.label}</div>${body}</div>`;
  }).join('');
}

function goHashView(event) {
  if (event && event.newURL !== location.href) return;
  const fallback = !preparation() && store.current && store.can('project:read') ? 'production' : 'overview';
  const [rawView, rawSub, deep] = (location.hash.replace('#', '') || fallback).split('/');
  const entry = MODULES.find((m) => m.id === rawView);
  const view = (entry && !allowed(entry)) ? 'overview' : rawView;
  const rawDeep = view === 'shot' && !deep && /^a[1-9]\d*$/.test(rawSub) ? rawSub : deep;
  const options = { param: undefined, fromHash: true, previousURL: event?.oldURL, requestedURL: event?.newURL };
  if (view === 'production') {
    options.param = !deep && rawSub || undefined;
    return goView(view, options);
  }
  if (view === rawView && rawSub !== undefined && rawSub !== '') options.sub = Number(rawSub);
  // 文档与作业的数字编号可能相同，文档地址只在审核的文档页接受。
  const reviewDoc = view === 'review' && rawSub === '0' && /^adoc-([1-9]\d*)$/.exec(deep || '');
  if (reviewDoc && Number.isSafeInteger(Number(reviewDoc[1]))) {
    options.param = 'doc-' + reviewDoc[1];
  }
  if (view === rawView && ((/^a[1-9]\d*$/.test(rawDeep || '') && Number.isSafeInteger(Number(rawDeep.slice(1)))) || (view === 'assets' && rawDeep === 'anew'))) {
    options.param = rawDeep === 'anew' ? 'new' : Number(rawDeep.slice(1));
  }
  return goView(view, options);
}

function bindNav() {
  const nav = document.getElementById('nav');
  const activate = (sub, item) => {
    if (sub) {
      // 认容器而不是认 parentElement：动效给二级项加了一层 .nav-sub-in 外壳，
      // 用 closest 就与"这层壳今天有几层"解耦，加壳、去壳都不用回来改这里
      const group = sub.closest('.nav-sub');
      const index = [...group.querySelectorAll('.sub')].indexOf(sub);
      const viewId = sub.closest('.nav-group').querySelector('.nav-item').dataset.v;
      // 编辑取消时保留当前页签和详情。路由落地后再同步高亮。
      gotoEntry({ module: viewId, sub: index });
      return;
    }
    if (item) gotoEntry({ module: item.dataset.v });
  };
  nav.addEventListener('click', (e) => {
    activate(e.target.closest('.sub'), e.target.closest('.nav-item'));
  });
  // 方向键在导航项之间移动焦点（与顶栏菜单、通知菜单同一套键盘行为）。
  // 列表只收"此刻真能聚焦"的那些：收起的二级项在 CSS 里是 visibility:hidden
  // （紧凑模式全部、展开时非当前模块的那几组），浏览器本来就不会把焦点
  // 给它们，方向键也不该撞进去。Home／End 到两端，到头不循环。
  // Tab 照常，不拦——方向键只是给"不想一路 Tab"的人抄的近路。
  nav.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp'
        && e.key !== 'Home' && e.key !== 'End') return;
    const entries = [...nav.querySelectorAll('.nav-item, .nav-sub .sub')]
      .filter((el) => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
    const at = entries.indexOf(document.activeElement);
    if (at < 0) return;
    const next = e.key === 'Home' ? 0
      : e.key === 'End' ? entries.length - 1
        : e.key === 'ArrowDown' ? at + 1 : at - 1;
    if (next < 0 || next >= entries.length) return;
    e.preventDefault();
    entries[next].focus();
  });
}

/* ---------------- 顶栏项目切换（自绘菜单） ----------------
 * 不用原生 <select>：Safari 没有以代码打开下拉列表的 API，只能 focus，
 * 于是"点文字→出下拉→再点一次才展开"要两下，比原来还慢。自绘菜单一下即开。
 * 菜单每次打开现渲染，所以新建/删除项目后不会拿到陈旧列表。
 */

const TICK = '<svg viewBox="0 0 12 12" width="11" height="11" fill="none" stroke="currentColor"'
  + ' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2.4 6.4 4.9 8.9 9.6 3.4"/></svg>';

let pmIndex = -1;   // 菜单里当前高亮的那一行，和"已选中的项目"是两件事

function pmItems() {
  return [...document.getElementById('proj-menu').querySelectorAll('.pm-item')];
}

function openProjMenu() {
  // 只列在产的：归档了还挂在"当前项目"下拉里，归档就白做了
  const list = store.activeProjects;
  if (!list.length) return;
  const menu = document.getElementById('proj-menu');
  const projects = store.projects.slice();
  menu.innerHTML = list.map((p) => `
    <div class="pm-item" role="option" data-id="${p.id}"
         aria-selected="${p.id === store.currentId}">
      <span class="pm-tick">${p.id === store.currentId ? TICK : ''}</span>
      <span class="pm-name" title="${escapeHtml(p.name)} · #${p.id}">${escapeHtml(projectLabel(p, projects))}</span>
      <span class="pm-meta">${p.episode_count} 集 · ${p.shot_count} 镜 · ${p.asset_count} 资产</span>
    </div>`).join('');
  const items = pmItems();
  pmIndex = Math.max(0, items.findIndex((el) => el.dataset.id === String(store.currentId)));
  items[pmIndex]?.classList.add('on');
  menu.hidden = false;
  document.getElementById('proj-pick').setAttribute('aria-expanded', 'true');
  document.getElementById('proj-pick').classList.add('open');
  items[pmIndex]?.scrollIntoView({ block:'nearest' });
}

function closeProjMenu(returnFocus) {
  const menu = document.getElementById('proj-menu');
  if (menu.hidden) return;
  menu.hidden = true;
  pmItems().forEach((el) => el.classList.remove('on'));
  const btn = document.getElementById('proj-pick');
  btn.setAttribute('aria-expanded', 'false');
  btn.classList.remove('open');
  if (returnFocus) btn.focus();
}

function moveProjMenu(step) {
  const items = pmItems();
  if (!items.length) return;
  items[pmIndex]?.classList.remove('on');
  pmIndex = (pmIndex + step + items.length) % items.length;
  items[pmIndex].classList.add('on');
  items[pmIndex].scrollIntoView({ block: 'nearest' });
}

function chooseProject(el) {
  closeProjMenu(true);
  const id = Number(el.dataset.id);
  if (id === store.currentId && !store.switchingProject) return;
  if (store.activeProjects.some(p => p.id === id)) store.select(id);
}

function setupProjPick() {
  const btn = document.getElementById('proj-pick');
  const menu = document.getElementById('proj-menu');

  btn.addEventListener('click', () => {
    menu.hidden ? openProjMenu() : closeProjMenu(true);
  });
  menu.addEventListener('click', (e) => {
    const it = e.target.closest('.pm-item');
    if (it) chooseProject(it);
  });
  // 鼠标划过要跟着挪高亮，否则键盘停在的那行和眼睛看到的不是同一行
  menu.addEventListener('mousemove', (e) => {
    const it = e.target.closest('.pm-item');
    if (!it) return;
    const items = pmItems();
    items[pmIndex]?.classList.remove('on');
    pmIndex = items.indexOf(it);
    it.classList.add('on');
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#proj-pick') && !e.target.closest('#proj-menu')) closeProjMenu(false);
  });
  document.addEventListener('keydown', (e) => {
    if (menu.hidden) return;
    if (e.key === 'Escape') { closeProjMenu(true); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); moveProjMenu(1); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); moveProjMenu(-1); return; }
    if (e.key === 'Enter') {
      // 必须吃掉默认行为：焦点还在触发按钮上时，Enter 的默认动作是再点一次，
      // 会把刚关掉的菜单又开回来
      e.preventDefault();
      const it = menu.querySelector('.pm-item.on');
      if (it) chooseProject(it);
    }
  });
}

function syncChrome() {
  const cur = store.current;
  const btn = document.getElementById('proj-pick');
  document.getElementById('cur-name').textContent = cur ? projectLabel(cur, store.projects) : '未选择项目';
  // 判空看在产的：只剩归档项目时，下拉点开是空的，这里就该提示去项目中心
  const pickable = store.activeProjects.length;
  btn.disabled = pickable === 0;
  btn.title = pickable ? '切换项目' : '没有在产项目，到项目中心新建或恢复';
  document.getElementById('cur-path').textContent = '';
  paintEpisode();
}

/* ---------------- 顶栏当前集（0037） ----------------
 * 与项目切换器同一套做法（自绘菜单、键盘可达、点外面收起），
 * 因为"当前集"和"当前项目"是同一类东西：全站上下文，不是某个页面的局部筛选。
 */

function paintEpisode() {
  const btn = document.getElementById('ep-pick');
  const label = document.getElementById('cur-episode');
  if (!btn || !label) return;
  const ep = store.currentEpisode;
  label.textContent = ep ? `第 ${ep.seq} 集` : '未选集';
  const name = document.getElementById('cur-episode-title');
  const title = ep?.title?.trim();
  if (name) name.textContent = title ? `· ${title}` : '';
  const full = title ? `${label.textContent} · ${title}` : label.textContent;
  btn.setAttribute('aria-label', `切换当前集，${full}`);
  const has = (store.episodes || []).length;
  btn.disabled = !store.currentId || has === 0;
  btn.title = !store.currentId ? '先选一个项目'
    : has === 0 ? '这个项目还没有集，去创作中心建一集'
      : `切换当前集 · ${full}`;
}

/** 顶栏两种选择器共用方向键和归焦。移动焦点不改当前值，只有激活才提交。 */
function bindTopMenu(btn, menu, render, choose) {
  const rows = () => [...menu.querySelectorAll('.pm-item')];
  const close = (restore = false) => {
    if (menu.hidden) return;
    menu.hidden = true;
    btn.setAttribute('aria-expanded', 'false');
    if (restore) btn.focus({ preventScroll: true });
  };
  const open = (last = false) => {
    render();
    menu.hidden = false;
    btn.setAttribute('aria-expanded', 'true');
    const items = rows();
    const current = last ? items.at(-1) : menu.querySelector('[aria-selected="true"]') || items[0];
    current?.focus();
  };

  btn.addEventListener('click', () => menu.hidden ? open() : close(true));
  btn.addEventListener('keydown', e => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    if (menu.hidden) open(e.key === 'ArrowUp');
  });
  menu.addEventListener('click', e => {
    const item = e.target.closest('.pm-item');
    if (!item || menu.hidden) return;
    close(true);
    choose(item);
  });
  menu.addEventListener('keydown', e => {
    if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === 'Tab') return close(true);
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      return close(true);
    }
    const item = e.target.closest('.pm-item');
    if (!item) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      if (!e.repeat) item.click();
      return;
    }
    const items = rows();
    const at = items.indexOf(item);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    items[(to + items.length) % items.length]?.focus();
  });
  const outside = e => {
    if (!btn.contains(e.target) && !menu.contains(e.target)) close();
  };
  document.addEventListener('click', outside, true);
  document.addEventListener('focusin', outside);
}

function setupEpPick() {
  const btn = document.getElementById('ep-pick');
  const menu = document.getElementById('ep-menu');
  if (!btn || !menu) return;
  bindTopMenu(btn, menu, () => {
    menu.innerHTML = store.episodes.map(e => {
      const current = e.id === store.currentEpisodeId;
      return `<div class="pm-item${current ? ' on' : ''}" role="option" aria-selected="${current}"
        data-id="${e.id}" tabindex="-1">
        <span class="pm-tick">${current ? TICK : ''}</span>
        <span class="pm-name">第 ${e.seq} 集${e.title ? ' · ' + escapeHtml(e.title) : ''}</span></div>`;
    }).join('');
  }, row => store.selectEpisode(Number(row.dataset.id)));
}

/* ---------------- 轻提示 ----------------
 * 全站共用一条：写回失败、预检阻塞这类"只有一句话"的反馈，
 * 不值得弹一层模态，但也不能什么都不说。
 *
 * 2026-11-09 从"一条自己 fixed 定位的浮层"改成"一个堆栈"，两条硬理由：
 *   ① 原来每条 toast 各自 `position:fixed;right:24px;bottom:24px`，坐标完全
 *      相同。批量操作连失败三次，第 2、3 条直接盖在第 1 条身上——人只看见
 *      最后一句，还以为只错了一次。现在一个容器纵向排，谁也别压谁。
 *   ② 原来恒为 `chip amber` 且 4200ms 一律自动消失。于是"写回失败"和
 *      "记住这一集了"共用一张脸，失败提示还会在人读完之前自己走掉。
 *      现在按 kind 分色；失败类不自动消失，必须点掉。
 *
 * 调用约定：`toast(文案, kind)`，kind ∈ err|warn|ok|info（缺省 info）。
 * 视图照旧只派 `app:toast` 事件，把 kind 放进 detail——util.js 不 import
 * 这个壳（反向依赖会把工具模块和应用壳绑死）。
 */

const TOAST_TONE = { err: 'tone-err', warn: 'tone-warn', ok: 'tone-ok', info: 'tone-info' };
const TOAST_MAX = 4;      // 最多同时挂 4 条，再多先挤掉最老的非失败条目
const TOAST_TTL = 3000;   // 非失败类的自动消失时长（3 秒）
let toastHost = null;

function ensureToastHost() {
  // 原生模态框会让 body 中其余节点不可交互，单纯提高 z-index 无效。
  const selector = CSS.supports('selector(dialog:modal)') ? 'dialog:modal' : 'dialog[open]';
  const dialog = document.activeElement?.closest(selector) || [...document.querySelectorAll(selector)].at(-1);
  const parent = dialog || document.body;
  if (!toastHost) {
    toastHost = document.createElement('div');
    toastHost.className = 'toast-host';
    toastHost.id = 'toast-host';
  }
  if (toastHost.parentNode !== parent) {
    parent.appendChild(toastHost);
    if (dialog) {
      toastHost.setAttribute('aria-live', 'polite');
      dialog.addEventListener('close', () => {
        if (toastHost.parentNode === dialog && !dialog.open) ensureToastHost();
      }, { once: true });
    } else toastHost.removeAttribute('aria-live');
  }
  return toastHost;
}

const TOAST_GLYPH = {
  ok: '<path d="m5 12 4 4L19 6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.2"/>',
  warn: '<path d="M12 3 2 20h20L12 3Zm0 6v4m0 3v.2"/>',
  err: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v.2"/>',
};

function toastDismiss(el) {
  if (!el || el.dataset.leaving || !el.isConnected) return;
  el.dataset.leaving = '1';
  if (el.dataset.timer) {
    clearTimeout(Number(el.dataset.timer));
    delete el.dataset.timer;
  }
  el.style.height = `${el.offsetHeight}px`;
  void el.offsetHeight;
  let removed = false;
  const finish = () => {
    if (removed) return;
    removed = true;
    el.remove();
  };
  el.addEventListener('transitionend', (ev) => {
    if (ev.target === el && ev.propertyName === 'height') finish();
  }, { once: true });
  el.classList.add('toast-out');
  setTimeout(finish, 280);
}

function toastPause(el) {
  clearTimeout(Number(el.dataset.timer));
  delete el.dataset.timer;
}

function toastArmTimer(el) {
  toastPause(el);
  if (el.dataset.leaving || !el.isConnected || el.matches(':focus-within')
      || (matchMedia('(hover: hover)').matches && el.matches(':hover'))) return;
  el.dataset.timer = String(setTimeout(() => toastDismiss(el), TOAST_TTL));
}

function toastTrim(host) {
  const items = [...host.querySelectorAll('.toast-item')].filter((el) => !el.dataset.leaving);
  while (items.length > TOAST_MAX) {
    // 先挤最老的非失败条目；清一色失败条目时再挤最老那条
    const idx = items.slice(0, -1).findIndex((el) => el.dataset.kind !== 'err');
    const victim = items.splice(idx >= 0 ? idx : 0, 1)[0];
    if (victim) {
      if (victim.dataset.timer) clearTimeout(Number(victim.dataset.timer));
      victim.remove();
    }
  }
}

/** 读屏念轻提示时的语气前缀。
 * 只念正文不行："上下文写回失败"和"已保存"在耳朵里必须是两种语气；
 * 前缀就是屏幕上那条 3px 左边条的听觉对应物。 */
function prefixOf(kind) {
  return { err: '出错了：', warn: '提示：', ok: '完成：', info: '' }[kind] || '';
}

function toast(text, kind = 'info') {
  const body = String(text || '').trim();
  if (!body) return;
  const k = Object.hasOwn(TOAST_TONE, kind) ? kind : 'info';
  const host = ensureToastHost();

  // 同文案合并计数：批量失败的 5 条原因常常一字不差——那不是 5 个问题，
  // 是同一个问题发生了 5 次。合并成一条 ×5 比并排挂 5 张一样的脸好读。
  for (const el of host.querySelectorAll('.toast-item')) {
    if (el.dataset.leaving || el.dataset.kind !== k || el.dataset.text !== body) continue;
    const n = Number(el.dataset.count || 1) + 1;
    el.dataset.count = String(n);
    const badge = el.querySelector('.toast-count');
    if (badge) { badge.textContent = `x${n}`; badge.hidden = n < 2; }
    if (k !== 'err') toastArmTimer(el);
    host.scrollTop += el.getBoundingClientRect().top - host.getBoundingClientRect().top;
    // 合并了也要出声：屏幕上数字从 x1 变 x2，读屏若不说话，
    // 用耳朵的人会以为只发生了一次。这里**强制**重播，
    // 因为同文同义、普通去重会把它当重复吞掉。
    announce(`${prefixOf(k)}${body}（第 ${n} 次）`, true);
    return;
  }

  const el = document.createElement('div');
  el.className = `toast-item ${TOAST_TONE[k]}`;
  el.dataset.kind = k;
  el.dataset.text = body;
  el.dataset.count = '1';
  el.setAttribute('role', 'group');
  el.setAttribute('aria-label', { ok: '成功', info: '信息', warn: '提醒', err: '错误' }[k]);
  el.innerHTML = `<svg class="toast-icon" viewBox="0 0 24 24" aria-hidden="true">${TOAST_GLYPH[k]}</svg>`
    + '<span class="toast-text"></span>'
    + '<span class="toast-count" hidden></span>'
    + '<button class="toast-x" type="button" aria-label="关闭">&times;</button>';
  el.querySelector('.toast-text').textContent = body;   // 调用方给什么显示什么
  el.addEventListener('click', (e) => {
    if (e.target.closest('.toast-x')) toastDismiss(el);
  });
  if (k !== 'err') {
    el.addEventListener('pointerenter', e => { if (e.pointerType !== 'touch') toastPause(el); });
    el.addEventListener('pointerleave', () => toastArmTimer(el));
    el.addEventListener('focusin', () => toastPause(el));
    el.addEventListener('focusout', () => queueMicrotask(() => toastArmTimer(el)));
  }
  host.appendChild(el);
  toastTrim(host);
  host.scrollTop = host.scrollHeight;
  const message = el.querySelector('.toast-text');
  if (message.scrollHeight > message.clientHeight) message.tabIndex = 0;
  if (k !== 'err') toastArmTimer(el);   // 失败不自动消失：人得有机会读完

  // 读屏：轻提示是**新增信息**，得念出来。
  announce(prefixOf(k) + body, k === 'err');   // 失败要压过正在念的内容，force 重播
}

/* ---------------- 登录闸门 ----------------
 * /api/auth/me 返回 401 就把整屏盖住，登录成功后同一份 DOM 继续 boot，
 * 不跳转页面（省一次整页重载，也不会丢掉已渲染的壳）。
 * appStarted 用来区分"还没进应用"和"已经在用、从菜单里改密"：
 * 后者改完只需刷新当前视图。
 */

let lastLoginPassword = '';   // 强制改密时拿它当"原密码"，省得再输一遍
let appStarted = false;

// 只在新一轮登录时抽取场景。同一屏切换主题时保留构图，刷新尽量不连抽同一组。
const LOGIN_SCENES = ['bay', 'studio', 'palace', 'loft'];
function chooseLoginScene() {
  let previous;
  try { previous = sessionStorage.getItem('fv.loginScene'); } catch { /* 禁用存储时独立抽取 */ }
  const choices = LOGIN_SCENES.filter(name => name !== previous);
  const scene = choices[Math.floor(Math.random() * choices.length)];
  try { sessionStorage.setItem('fv.loginScene', scene); } catch { /* 不影响登录 */ }
  return scene;
}

let dismissPalette;
function showGate(mode, note = '') {
  clearFieldError(document.getElementById('gate-form'));
  dismissPalette?.(false);
  closeProjMenu(false);
  const gate = document.getElementById('gate');
  const login = document.getElementById('gate-login');
  const pwd = document.getElementById('gate-password');
  // 强制改密只有在"刚登录过"时才能省掉原密码框；刷新页面后重进就没这条线索了
  const needOld = mode === 'voluntary' || (mode === 'force' && !lastLoginPassword);

  document.getElementById('gate-err').hidden = true;
  document.getElementById('gate-perr').hidden = true;
  login.hidden = mode !== 'login';
  pwd.hidden = mode === 'login';
  document.getElementById('gate-old-wrap').hidden = !needOld;
  document.getElementById('gate-pcancel').hidden = mode !== 'voluntary';
  // 说明放在哪一块取决于当前是哪一屏：登录那一屏原来没有可放话的地方
  const loginNote = document.getElementById('gate-login-note');
  loginNote.hidden = !(mode === 'login' && note);
  if (loginNote.hidden) loginNote.textContent = ''; else loginNote.textContent = note;
  document.getElementById('gate-note').textContent = mode === 'login' ? '' : note;
  if (mode !== 'login') delete gate.dataset.scene;
  else if (!gate.dataset.scene) gate.dataset.scene = chooseLoginScene();
  gate.hidden = false;
  // 闸门是不透明的整屏盖层：底下那一屏虽然看不见，按钮却还在 Tab 序列里。
  // 导航项改成真按钮之后这条路更容易撞上（键盘用户从登录框按 Tab 会走进背后的
  // 侧栏与顶栏）。把 .app 整块锁成 inert，焦点才只留在闸门里。
  setInert(document.querySelector('.app'), 'gate', true);
  gate.scrollTop = 0;
  document.getElementById(mode === 'login' ? 'gate-user' : needOld ? 'gate-old' : 'gate-new').focus();
}

function hideGate() {
  clearFieldError(document.getElementById('gate-form'));
  const gate = document.getElementById('gate');
  gate.hidden = true;
  delete gate.dataset.scene;
  setInert(document.querySelector('.app'), 'gate', false);
  ['gate-pass', 'gate-old', 'gate-new', 'gate-new2']
    .forEach((id) => { document.getElementById(id).value = ''; });
}

/** 让登录卡抖一下。先移除再强制重排，否则连续输错只有第一次会动 */
function shakeGate() {
  const card = document.querySelector('.gate-card');
  card.classList.remove('shake');
  void card.offsetWidth;
  card.classList.add('shake');
}

function renderUserChip() {
  const u = store.user;
  if (!u) return;
  const btn = document.getElementById('user-btn');
  btn.textContent = (u.display_name || u.username).slice(0, 1);
  btn.title = `${u.display_name}（${u.username}）`;
  btn.setAttribute('aria-label', `账户，${btn.title}`);
}

async function submitLogin() {
  const userEl = document.getElementById('gate-user');
  const passEl = document.getElementById('gate-pass');
  const errEl = document.getElementById('gate-err');
  const btn = document.getElementById('gate-submit');
  if (btn.disabled) return;
  clearFieldError(btn.form);
  errEl.hidden = true;
  if (!userEl.value.trim()) return fieldError(userEl, '请输入用户名。', errEl);
  if (!passEl.value) return fieldError(passEl, '请输入密码。', errEl);
  btn.disabled = true;
  try {
    const me = await api.login(userEl.value.trim(), passEl.value);
    // 过期后换账号时重新建立模块状态，不让前一账号的草稿和缓存进入新会话。
    if (store.user && store.user.id !== me.user.id) {
      btn.disabled = false;
      location.reload();
      return;
    }
    lastLoginPassword = passEl.value;
    store.setSession(me);
  } catch (err) {
    errEl.textContent = err.message || '登录失败';
    errEl.hidden = false;
    btn.disabled = false;
    shakeGate();
    return;
  }
  btn.disabled = false;
  renderUserChip();

  if (store.user.must_change_password) {
    showGate('force', `${store.user.display_name}，这是第一次登录，先设一个新密码。`);
    return;
  }
  hideGate();
  if (appStarted) window.dispatchEvent(new CustomEvent('app:refresh'));
  else await startApp();
}

async function submitChangePassword() {
  const oldEl = document.getElementById('gate-old');
  const newEl = document.getElementById('gate-new');
  const new2El = document.getElementById('gate-new2');
  const errEl = document.getElementById('gate-perr');
  const btn = document.getElementById('gate-psave');
  const needsOld = !document.getElementById('gate-old-wrap').hidden;

  if (btn.disabled) return;
  clearFieldError(btn.form);
  errEl.hidden = true;
  const invalid = (field, message, related) => {
    fieldError(field, message, errEl, related);
    shakeGate();
  };
  if (needsOld && !oldEl.value) return invalid(oldEl, '请输入原密码。');
  const length = Array.from(newEl.value).length;
  if (length < 6 || length > 64) return invalid(newEl, '新密码须为 6 至 64 个字符。');
  if (newEl.value !== new2El.value) {
    return invalid(new2El, '两次输入的新密码不一样，请重新核对。', [newEl]);
  }

  btn.disabled = true;
  try {
    await api.changePassword(needsOld ? oldEl.value : lastLoginPassword, newEl.value);
    // 服务端改密会把该用户的所有会话作废（含这一次），所以拿新口令重登一次
    const me = await api.login(store.user.username, newEl.value);
    lastLoginPassword = newEl.value;
    store.setSession(me);
  } catch (err) {
    errEl.textContent = err.message || '改密失败';
    errEl.hidden = false;
    btn.disabled = false;
    shakeGate();
    return;
  }
  btn.disabled = false;
  hideGate();
  if (appStarted) window.dispatchEvent(new CustomEvent('app:refresh'));
  else await startApp();
}

function setupGate() {
  document.getElementById('gate-form').addEventListener('submit', (e) => {
    e.preventDefault();
    if (!document.getElementById('gate-login').hidden) submitLogin();
    else submitChangePassword();
  });
  // 只有"主动改密"才给取消——强制改密没有退路，取消就得回到登录
  document.getElementById('gate-pcancel').addEventListener('click', () => {
    hideGate();
    document.getElementById('user-btn').focus({ preventScroll: true });
  });
}

function bindUserMenu() {
  const btn = document.getElementById('user-btn');
  const menu = document.getElementById('user-menu');
  const renderMenu = () => {
    const u = store.user;
    if (!u) return;
    menu.innerHTML = `
      <div class="pm-item" role="menuitem" tabindex="-1" data-act="pwd">
        <span class="pm-tick"></span>
        <span class="pm-name">修改密码</span>
        <span class="pm-meta">${escapeHtml(u.username)}</span>
      </div>
      <div class="pm-item" role="menuitem" tabindex="-1" data-act="jump">
        <span class="pm-tick"></span><span class="pm-name">搜索与跳转</span><span class="pm-meta">⌘ / Ctrl K</span>
      </div>
      <div class="pm-item" role="menuitem" tabindex="-1" data-act="prefs">
        <span class="pm-tick"></span><span class="pm-name">个人工作区</span>
      </div>
      <div class="pm-item" role="menuitem" tabindex="-1" data-act="out">
        <span class="pm-tick"></span>
        <span class="pm-name">退出登录</span>
        <span class="pm-meta"></span>
      </div>`;
  };

  bindTopMenu(btn, menu, renderMenu, async item => {
    if (item.dataset.act === 'prefs') return preferences(MODULES.filter(m => !m.hidden && allowed(m)));
    if (item.dataset.act === 'jump') return window.dispatchEvent(new Event('app:command'));
    if (item.dataset.act === 'pwd') {
      showGate('voluntary', '改完密码会退出所有端，需要重新登录。');
      return;
    }
    // 退出：服务端删会话，本地也清干净，然后整页重来一遍最省心
    const uid = store.user?.id;
    if (hasTemporaryDrafts(uid) && !(await confirmDanger({
      title: '退出会清除本标签页的草稿',
      body: '尚未提交的内容和重试记录会被清除。需要保留的内容请先保存或复制。',
      okText: '继续退出',
    }))) return;
    if (!(await guardEdit({ logout: true })) || store.user?.id !== uid) return;
    try { await api.logout(); } catch { /* 会话本来就过期了也无所谓 */ }
    resetUnloadChecks();
    clearTemporary(uid);
    store.clearSession();
    location.reload();
  });
}

/* ---------------- 命令面板 ---------------- */

function setupPalette() {
  const pal = document.getElementById('palette');
  const app = document.querySelector('.app');
  const input = document.getElementById('palette-input');
  const list = document.getElementById('palette-list');
  const desktopSearch = document.getElementById('ws-palette');
  let shown = [];
  let index = 0;
  let opener;

  const highlight = next => {
    const previous = list.children[index];
    previous?.classList.remove('cur');
    previous?.setAttribute('aria-selected', 'false');
    index = next;
    const row = list.children[index];
    row.classList.add('cur');
    row.setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', row.id);
    row.scrollIntoView({ block: 'nearest' });
  };
  const status = document.createElement('div');
  status.className = 'r4-results hint';
  status.setAttribute('role','status');
  list.after(status);
  const draw = rows => {
    const selected = input.value === list.dataset.query && shown[index]?.id;
    list.dataset.query = input.value;
    shown = rows;
    if (!shown.length) {
      list.innerHTML = '<div class="pal-empty" role="status">没有匹配的结果</div>';
      input.removeAttribute('aria-activedescendant');
      return;
    }
    list.innerHTML = shown.map(m =>
      `<div class="pal-item" role="option" aria-selected="false" id="pal-${m.id}" data-v="${m.id}">${escapeHtml(m.label)}</div>`).join('');
    highlight(Math.max(0, shown.findIndex(m => m.id === selected)));
  };
  const commands = commandSearch(() => MODULES.filter(m => !m.hidden && allowed(m)),draw,status);
  const render = () => commands.search(input.value);
  const open = () => {
    if (!appStarted || !document.getElementById('gate').hidden || !pal.hidden) return;
    if (app.inert || document.querySelector('.modal:not([hidden]),dialog[open],.drawer:not([hidden])')) return;
    const source = document.activeElement;
    const topMenu = source?.closest('.proj-menu');
    opener = topMenu ? document.querySelector(`[aria-controls="${topMenu.id}"]`) : source;
    closeProjMenu(false);
    if (!document.getElementById('bell-menu').hidden) document.getElementById('bell-btn').click();
    setInert(app, 'palette', true);
    pal.hidden = false;
    input.value = '';
    render();
    input.focus();
  };
  const close = (restore = true) => {
    if (pal.hidden) return;
    commands.cancel();
    shown = [];
    list.replaceChildren();
    status.textContent = input.value = '';
    delete list.dataset.query;
    pal.hidden = true;
    setInert(app, 'palette', false);
    if (restore) {
      const target = opener?.isConnected && opener !== document.body && !opener.disabled && opener.getClientRects().length
        ? opener : desktopSearch?.offsetWidth ? desktopSearch : document.getElementById('user-btn');
      target?.focus({ preventScroll: true });
    }
    opener = null;
  };
  dismissPalette = close;
  const contextChanged = () => { if (!pal.hidden && !commands.valid()) close(); };
  window.addEventListener('app:context', contextChanged);
  window.addEventListener('app:refresh', contextChanged);
  window.addEventListener('app:command', open);
  desktopSearch?.addEventListener('click', open);
  document.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (!e.repeat) pal.hidden ? open() : close();
    }
  });
  pal.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229) return;
    if (!['Tab','Escape','ArrowDown','ArrowUp','Enter'].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === 'Tab') return input.focus();
    if (e.key === 'Escape') return close();
    if (!shown.length) return;
    if (e.key === 'Enter') {
      const row = shown[index];
      close();
      commands.run(row);
    } else {
      highlight((index + (e.key === 'ArrowDown' ? 1 : -1) + shown.length) % shown.length);
    }
  });
  input.addEventListener('input', render);
  pal.addEventListener('click', e => { if (e.target === pal) close(); });
  pal.addEventListener('mousedown', e => { if (e.target !== input) e.preventDefault(); });
  list.addEventListener('click', e => {
    const item = e.target.closest('.pal-item');
    if (item) {
      const row = shown.find(m => m.id === item.dataset.v);
      close();
      commands.run(row);
    }
  });
}

/* ---------------- 白天 / 夜间 ----------------
 * 首屏用哪套由 index.html 里那段前置脚本决定（模块脚本要等整页解析完才跑，
 * 等它再设就会先按默认主题画一帧），这里只接手动态切换，所以不再自己判时间。
 * localStorage 的键名 'fv.theme' 和那段前置脚本是同一个，改一处要改两处。
 */

const THEME_KEY = 'fv.theme';

function setupSidebar() {
  const root = document.documentElement;
  const toggle = document.getElementById('sidebar-toggle');
  const wide = matchMedia('(min-width: 1500px)');
  const key = () => wide.matches ? 'fv.sidebar.wide' : 'fv.sidebar.laptop';
  const choices = new Map();
  function sync(mode) {
    root.dataset.sidebar = mode;
    const expanded = mode === 'pinned';
    toggle.title = expanded ? '收窄模块导航' : '展开模块导航';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.setAttribute('aria-expanded', String(expanded));
  }
  sync(root.dataset.sidebar);
  toggle.addEventListener('click', () => {
    const next = root.dataset.sidebar === 'pinned' ? 'compact' : 'pinned';
    choices.set(key(), next);
    try { localStorage.setItem(key(), next); } catch { /* 本次窗口仍然有效 */ }
    sync(next);
  });
  wide.addEventListener('change', () => {
    let mode = choices.get(key());
    let legacy;
    try {
      mode ||= localStorage.getItem(key());
      legacy = localStorage.getItem('fv.sidebar');
    } catch { /* 不依赖持久存储 */ }
    sync(mode === 'compact' || mode === 'pinned' ? mode
      : wide.matches || legacy === 'pinned' ? 'pinned' : 'compact');
  });
  document.getElementById('worker-status').addEventListener('click', () => gotoEntry({ module: 'monitor' }));
}

function getSystemIsDark() {
  try {
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  } catch {
    const h = new Date().getHours();
    return !(h >= 6 && h < 18);
  }
}

function updateThemeTooltips(theme, mode) {
  let title = '';
  if (mode === 'auto') {
    const sysText = theme === 'night' ? '深色 · 暗金片场' : '浅色 · 极光玻璃';
    title = `当前：跟随系统（${sysText}） · 点击切到${theme === 'night' ? '白天' : '夜间'}模式`;
  } else if (mode === 'day') {
    title = '当前：锁定浅色（白天 · 极光玻璃） · 点击切到夜间模式';
  } else {
    title = '当前：锁定深色（夜间 · 暗金片场） · 点击恢复跟随系统';
  }
  document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
    btn.title = title;
    btn.setAttribute('aria-label', title);
  });
}

function applyTheme(targetTheme, targetMode) {
  const root = document.documentElement;
  root.dataset.theme = targetTheme;
  root.dataset.themeMode = targetMode;

  if (targetTheme === 'night') applyPicks(); else restorePicks();

  try {
    if (targetMode === 'auto') {
      localStorage.removeItem(THEME_KEY);
    } else {
      localStorage.setItem(THEME_KEY, targetMode);
    }
  } catch { /* 禁用存储时切完这次仍然生效 */ }

  updateThemeTooltips(targetTheme, targetMode);
}

function setupTheme() {
  const root = document.documentElement;
  let mode = root.dataset.themeMode || 'auto';
  let theme = root.dataset.theme || (getSystemIsDark() ? 'night' : 'day');

  applyTheme(theme, mode);

  // 1. 动态监听操作系统深色/浅色偏好变动（系统切换外观时实时联动）
  if (window.matchMedia) {
    const mql = window.matchMedia('(prefers-color-scheme: dark)');
    const handleSystemChange = (e) => {
      const curMode = root.dataset.themeMode || 'auto';
      if (curMode === 'auto') {
        const nextTheme = e.matches ? 'night' : 'day';
        applyTheme(nextTheme, 'auto');
      }
    };
    if (mql.addEventListener) {
      mql.addEventListener('change', handleSystemChange);
    } else if (mql.addListener) {
      mql.addListener(handleSystemChange);
    }
  }

  // 2. 按钮点击支持智能三态循环：跟随系统 -> 反色模式 -> 另一模式 -> 跟随系统
  document.querySelectorAll('[data-theme-toggle]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const curMode = root.dataset.themeMode || 'auto';
      let nextMode = 'day';
      let nextTheme = 'day';

      if (curMode === 'auto') {
        if (root.dataset.theme === 'day') {
          nextMode = 'night';
          nextTheme = 'night';
        } else {
          nextMode = 'day';
          nextTheme = 'day';
        }
      } else if (curMode === 'day') {
        nextMode = 'night';
        nextTheme = 'night';
      } else {
        nextMode = 'auto';
        nextTheme = getSystemIsDark() ? 'night' : 'day';
      }

      applyTheme(nextTheme, nextMode);
    });
  });
}

/* ---------------- 启动 ---------------- */

function renderBackendDown(err) {
  // 后端没起来时给一句人话，别让页面白屏
  document.getElementById('view-root').innerHTML =
    `<section class="view on"><div class="card"><div class="empty">
       <div class="empty-t">连不上后端</div>
       <p>${escapeHtml(err.message)}</p>
       <p class="hint">先在 backend 目录启动：uvicorn main:app --reload</p>
     </div></div></section>`;
}

async function startApp() {
  try {
    await store.load();
  } catch (err) {
    const denied = err.status === 403;
    const root = document.getElementById('view-root');
    root.innerHTML = `<section class="view on"><div class="card"><div class="empty" role="alert">
      <h2>${denied ? '没有读取项目列表的权限' : '暂时无法读取项目列表'}</h2>
      <p>${denied ? '请联系管理员确认项目访问权限。' : '请检查服务连接，恢复后重新加载。'}</p>
      <button type="button" class="btn" data-project-retry>重新加载</button>
    </div></div></section>`;
    root.querySelector('[data-project-retry]').onclick = () => location.reload();
    return;
  }

  resumeSession();
  applyPreferences();
  appStarted = true;
  // 铃铛在 boot 里挂过一次（未登录也要在），这里再挂一次是**幂等**的：
  // 节点委托有 __bellBound 判重，轮询与 document 监听每次先收再挂。
  // 需要这一次是因为会话过期那条路把它收掉了，而重登只走 startApp，
  // 不再经过 boot——不补这一下，过期重登后角标就永远不动了。
  mountNotifications();
  await store.loadWorker();
  if (!appStarted) return;
  // 0037：当前集是服务端上下文，不是浏览器缓存——启动时读一次，
  // 之后顶栏、工作台、成片都按它算
  await store.loadContext();
  if (!appStarted) return;
  buildNav();
  syncChrome();
  await goHashView();
}

async function boot() {
  mountHelpTips();
  setupTheme();       // 要在问身份之前：未登录时能看见的只有闸门里那枚切换钮
  setupSidebar();
  setupRightQueueDock({ isReady: () => appStarted, onNavigate: gotoEntry });
  // 通知铃铛（0049）：DOM 就绪就能挂；未登录时接口 401，refresh 内部 catch
  // 掉、不显示角标——所以不必等身份回来。
  mountNotifications();
  watchPicks();
  bindNav();
  followOverlayArea();
  setupModuleSheet();
  setupProjPick();
  setupEpPick();
  setupPalette();
  setupGate();
  bindUserMenu();

  // 视图自己的 render 可能改当前项目（项目中心进入时会重拉列表，当前项被删或归档
  // 就退回在产第一个）。所以渲染完要再同步一次顶栏——先同步的那次拿的是旧状态，
  // 会出现"列表里已经没有这个项目、顶栏还写着它"。
  window.addEventListener('app:context', syncChrome);
  window.addEventListener('app:visited', ({ detail: id }) => {
    if (appStarted && MODULES.some(m => m.id === id && !m.hidden && allowed(m))) rememberAction(id);
  });
  window.addEventListener('app:worker', paintWorker);
  window.addEventListener('app:go', (e) => gotoEntry({ module: e.detail }));
  window.addEventListener('hashchange', (event) => {
    if (!appStarted) return;
    void goHashView(event);
  });
  // 轻提示的统一出口：视图只派事件，不各自攒一个浮层
  window.addEventListener('app:toast', (e) => toast(e.detail?.text || '', e.detail?.kind || 'info'));
  let refreshTimer = 0;
  window.addEventListener('app:refresh', (event) => {
    if (!appStarted) return;
    // 一次操作常连发两三条（保存 + 刷新列表 + 切集）。合并成一次重绘，
    // 既少闪一下，也不让刚恢复的焦点被下一次重绘再冲掉。
    clearTimeout(refreshTimer);
    // 用户直接选集同样代表一次新导航，不让它在防抖期内落到后续点击之后。
    if (event.detail?.selection) {
      syncChrome();
      void refreshView({ selection: true });
      return;
    }
    const refresh = refreshForCurrentMount();
    refreshTimer = setTimeout(async () => {
      syncChrome();
      await refresh();
    }, 80);
  });
  // 会话过期的出口（W02-a）：api.js 认到 401 就派这条。原来只有启动那一次
  // 会去挂登录闸门，之后过期只会弹一句"失败：未登录"，人没地方重登。
  // 闸门已经开着就别重复 focus——会把人正在输入的口令框清空焦点。
  window.addEventListener('app:unauthorized', () => {
    if (!document.getElementById('gate').hidden) return;
    // 会话过期与登出不同：登出是 location.reload()，进程里的一切自然没了；
    // 这条路只是把闸门盖上，页面还活着。不在这儿收掉通知轮询，它就会
    // 每 20 秒再吃一个 401、再派一次 app:unauthorized，一直转到人重新登录
    // 或关掉标签页（2026-11-11 审计 F-07 实测：过期后 22 秒仍有 1 次请求）。
    clearTimeout(refreshTimer);
    suspendSession();
    workerSpoken = workerOnlineSpoken = null;
    appStarted = false;      // worker 心跳那两条回调也据此停下
    stopNotifications();
    showGate('login', '登录会话已过期（默认 12 小时）。重新登录后回到原来这一页。');
  });

  // 先问身份：401 就去登录，其余错误当后端没起来处理
  try {
    await store.loadMe();
  } catch (err) {
    if (err.status === 401) {
      showGate('login');
      return;
    }
    renderBackendDown(err);
    return;
  }

  renderUserChip();
  if (store.user.must_change_password) {
    showGate('force', `${store.user.display_name}，先设一个新密码再进。`);
    return;
  }
  await startApp();
}

async function refreshWorkerStatus(maxAge = 0) {
  if (!appStarted) return;
  await store.loadWorker({ maxAge });
}

// 在登录入口返回前注册一次，登录闸门关闭后由 appStarted 启用。
setInterval(() => {
  if (document.hidden) return;
  refreshWorkerStatus(3000);
}, 20000);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  refreshWorkerStatus();
});

boot();
