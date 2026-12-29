import { mountAudioReturn } from './workspace/audio-links.js';
import { mountSettingsReturn } from './workspace/settings-links.js';
import { mountAgentReturn } from './workspace/agent-links.js';
import { clearModelTarget } from './workspace/model-links.js';
import { mountPipelineLinks } from './workspace/pipeline-links.js';
import { mountPreparation, resetPreparation, preparation, localPosition } from './workspace/preparation.js';
import { desktopRoute, commitDesktop, resetDesktop } from './workspace/session.js';
import { takeNav } from './take.js';
import { mountDirectoryReturn } from './workspace/directory-return.js';
import { mountTaskTrail } from './task-trail.js';
import { api } from './api.js';
import { guardEdit, hasUnsavedEdits, resumeEditSession } from './edit-session.js';
import { store } from './store.js';
/** 路由：按 id 渲染视图并同步侧栏高亮、地址栏 hash。 */
import { loadView, hasView } from './views/index.js';
import { getParam, getSub, setParam, setSub, setShotEntry, stageRoute, syncAddress,
  setJobPrefill, setAgentPrefill, setReviewReturn } from './navstate.js';
import { MODULES } from './modules.js';
import { escapeHtml, announce } from './util.js';
import { mountRecordLists } from './ui/record-list.js';
import { applyPicks } from './pick.js';

let currentId = null;
let mountedSub;
let firstPaint = true;
// 每一次渲染的序号。`view.render()` 是 async 的（十几个视图里都有 await），
// 快速切页时先发出的那一次可能后回来，把已经不该显示的旧页面盖回屏幕上——
// 各视图自己判 `isConnected` 只能挡住"往死节点上写"，挡不住"晚到的整页覆盖新页"。
// 这里是所有渲染的唯一入口，所以在这一处判一次，十四个视图一起受益。
let renderSeq = 0;
let pendingRender;
let navigating;
let disposeView = null;
function disposeCurrent() {
  const dispose = disposeView;
  disposeView = null;
  dispose?.();
}

// 以实际卸载为界。导航被编辑守卫取消时，当前页仍应保留资源。
function mountView(view, root, id) {
  const owner = new AbortController();
  let cleanup = null;
  disposeView = () => {
    owner.abort();
    cleanup?.();
  };
  function register(fn) {
    if (typeof fn !== 'function') return;
    if (owner.signal.aborted) fn();
    else cleanup = fn;
  }
  mountRecordLists(root, owner.signal);
  takeNav(root, owner.signal, id);
  const result = view.mount?.(root, owner.signal);
  if (typeof result?.then === 'function') {
    Promise.resolve(result).then(register).catch((err) => {
      owner.abort();
      console.error('[router] 视图初始化或清理失败', err);
    });
  } else register(result);
}

/**
 * 重绘会替换整个 `#view-root`，焦点与滚动位置默认一起丢。
 * 保存"人在哪、看到哪"，渲染后放回去——多数刷新（保存、切页签、轮询）
 * 并不是人想换地方，只是数据变了。
 */
function captureFocus(root) {
  const el = document.activeElement;
  if (!el || el === document.body || !root.contains(el)) return null;
  let sel = el.id ? `#${CSS.escape(el.id)}` : '';
  if (!sel && el.matches('.take [data-shot-view]')) sel = `[data-shot-view="${CSS.escape(el.dataset.shotView)}"]`;
  if (!sel) {
    for (const attr of ['data-k', 'data-field', 'data-act', 'data-i', 'name']) {
      const v = el.getAttribute(attr);
      if (v) { sel = `[${attr}="${CSS.escape(v)}"]`; break; }
    }
  }
  if (!sel) return null;
  const snap = { sel, key:el.dataset.focusKey, start: null, end: null };
  try {
    snap.start = el.selectionStart;
    snap.end = el.selectionEnd;
  } catch { /* 不是文本控件 */ }
  return snap;
}

function restoreFocus(root, snap) {
  if (!snap) return;
  const el = root.querySelector(snap.sel);
  if (!el || el.dataset.focusKey !== snap.key) return;
  // preventScroll 让 focus 不再把页面拽回去；滚动位置由下面单独恢复。
  try { el.focus({ preventScroll: true }); } catch { el.focus(); }
  if (snap.start != null && typeof el.setSelectionRange === 'function') {
    try { el.setSelectionRange(snap.start, snap.end); } catch { /* 类型不支持选区 */ }
  }
}

// 侧栏、命令面板、深链和业务入口共用同一份可见性规则，后端仍做权限校验。
export function canVisit(item) {
  const entry = typeof item === 'string' ? MODULES.find(m => m.id === item) : item;
  return !!entry && (!entry.perms || entry.perms.some(code => store.can(code)));
}

let suspended = false;
export function suspendSession() {
  suspended = true;
  ++renderSeq;
  pendingRender?.abort();
  pendingRender = navigating = null;
  resetDesktop();
  resetPreparation();
  const root = document.getElementById('view-root');
  // 普通编辑器保留原有草稿守卫。其余页面与桌面工作区立即停止推送、轮询和监听。
  if (!root.querySelector('[data-workspace]') && hasUnsavedEdits()) return;
  disposeCurrent();
  root.replaceChildren();
  currentId = null;
}

export function resumeSession() {
  suspended = false;
}

// 旧视图在目的页挂载前仍连接着 DOM，异步预填不能抢回用户刚发起的导航。
export function navigationCheckpoint() {
  const seq = renderSeq;
  return () => seq === renderSeq && !navigating && !suspended;
}

export function currentViewId() {
  return currentId;
}

/** 打开某模块的详情：地址变成 #assets/1/a57，刷新与粘贴都回得到那一条。 */
export function openDetail(viewId, param) {
  return renderView(viewId, { param });
}

export function closeDetail(viewId) {
  return renderView(viewId, { param: undefined });
}

// 防抖期间即便已完成导航，也不能把来源页待执行的刷新派给新弹窗。
export function refreshForCurrentMount() {
  const owner = disposeView;
  return () => owner === disposeView ? refreshView() : undefined;
}

// 旧页面的保存、轮询会延迟派发刷新。跨页期间它没有权力重新导航到来源页。
export function refreshView({ selection = false } = {}) {
  if (!selection && (store.switchingProject || (navigating && navigating.project === store.currentId))) return;
  // 顶栏换集只清除旧文稿或成片版本。保留原模块、子页与编辑守卫。
  if (selection && (currentId === 'writing' || currentId === 'delivery' || currentId === 'composition')) return renderView(currentId, { param: undefined });
  return renderView(currentId || 'overview');
}

// 保留当前页面和焦点。离开编辑确认通过后才计时，快速切换和后台轮询不闪提示。
function routeProgress(id, signal) {
  const label = MODULES.find(m => m.id === id)?.label || '页面';
  let notice;
  const timer = setTimeout(() => {
    notice = document.createElement('div');
    notice.className = 'route-progress';
    notice.setAttribute('role', 'status');
    notice.textContent = `正在加载${label}…`;
    document.body.append(notice);
  }, 350);
  function clear() {
    clearTimeout(timer);
    notice?.remove();
    signal.removeEventListener('abort', clear);
  }
  signal.addEventListener('abort', clear, { once: true });
  return clear;
}

export async function renderView(id, options = {}) {
  if (suspended) return false;
  if (hasView(id) && !canVisit(id)) return false;
  const seq = ++renderSeq;
  const project = store.currentId;
  pendingRender?.abort();
  const request = new AbortController();
  pendingRender = request;
  navigating = id !== currentId || Object.keys(options).length ? { project } : null;
  let clearProgress, shown;
  const started = () => {
    if (navigating || document.querySelector('#view-root .empty.err')) {
      clearProgress = routeProgress(id, request.signal);
    }
  };
  try {
    shown = await renderTarget(id, options, seq, project, request.signal, started);
    // 只在这一次地址栏导航取消或失败时复位。加载中刷新应仍访问所请求的地址。
    if (!shown && seq === renderSeq && options.previousURL && location.href === options.requestedURL) {
      history.replaceState(null, '', options.previousURL);
    }
    return shown;
  } finally {
    clearProgress?.();
    if (seq === renderSeq) {
      pendingRender = null;
      navigating = null;
      if (!shown) resumeEditSession();
      window.dispatchEvent(new CustomEvent('app:context'));
    }
  }
}

async function renderTarget(id, options, seq, project, signal, started) {
  let destination = options.project ?? project;
  let episode = options.episode;
  const sub = options.sub ?? getSub(id) ?? (id === 'writing' ? 2 : 0);
  const detail = 'param' in options ? options.param : getParam(id);
  const guardTarget = { view: id, project: destination, sub, episode };
  if (id === 'writing') guardTarget.document = detail;
  if (id === 'assets') guardTarget.asset = detail;
  if (!(await guardEdit(guardTarget))) return;
  if (seq !== renderSeq || project !== store.currentId) return;
  started();
  // 视图按需加载（2026-11-11 审计 F-06）。这一句必须在**任何** DOM 改动之前
  // await：取模块要走一次网络，中途人可能已经点了别处，等它回来再看 seq。
  // 所以「拿视图」放在最前面，拿不到就不必再动屏幕。
  //
  // `hasView` 判一次是保留原来的语义：未知 id 退回总览（不是空白页）。
  // loadView 内部也做了同样的兜底，这里判是为了下面取 label 时也走同一条路。
  const viewId = hasView(id) ? id : 'overview';
  let view;
  try {
    // 已验证的试点路径不必先下载完整工作台、审核页和其余编辑器。
    if (!options.desktop || !desktopRoute(store, viewId, sub, detail, options)) view = await loadView(viewId);
  } catch (err) {
    // 模块取不下来（网络断了、文件名写错）与 render() 抛错是两件事，但表现
    // 都是「点了没反应」。走同一个兜底卡片，别让人对着上一屏发呆。
    if (seq !== renderSeq) return;
    console.error(`[router] ${id} 视图模块加载失败`, err);
    const root0 = document.getElementById('view-root');
    root0.classList.toggle('cold', false);
    disposeCurrent();
    root0.innerHTML = `<section class="view on">
      <div class="page-head"><h1>${escapeHtml(MODULES.find((m) => m.id === id)?.label || id)}</h1></div>
      <div class="card"><div class="empty err" role="alert">
        <div class="empty-t">这一页没有加载出来</div>
        <p>请检查网络连接后重试。如果仍然无法打开，请保存其他页面的草稿后刷新浏览器。</p>
      <button class="btn" data-page-retry>重新加载本页</button>
      </div></div></section>`;
    document.querySelector('[data-page-retry]')?.addEventListener('click', () => renderView(id, options));
    return;
  }
  // 只有通过编辑确认且仍为最新的目标才能写回。等待期间不改子页、详情和返回位置。
  if (seq !== renderSeq || project !== store.currentId) return;
  // 裸镜头深链只带镜号，先解析归属。工作台复用这次读取，避免二次请求。
  let initialShot;
  if (viewId === 'shot' && options.param && episode == null) {
    try {
      initialShot = await api.shotWorkbench(detail, options.shotEntry?.jobId, { signal });
    } catch (error) {
      if (signal.aborted) return;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { kind: 'err', text: `暂时读不到这一镜：${error.message || '请稍后再试。'} 请重新打开镜头。` } }));
      if (!currentId) return renderView('shot', { param: undefined });
      return;
    }
    if (signal.aborted || project !== store.currentId) return;
    if (initialShot.project_id !== destination && !options.fromHash) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { kind: 'err', text: '镜头与目标项目不符，请重新选择。' } }));
      return;
    }
    destination = initialShot.project_id;
    episode = initialShot.episode_id;
  }
  // 地址只含成片编号。复用本来就要读的项目版本列表，不用外部链接切换项目。
  let initialCompositions;
  if (['composition','delivery'].includes(viewId) && project && destination === project && detail && episode == null) {
    try {
      initialCompositions = await api.compositions(project, {}, { signal });
      episode = initialCompositions.find(row => row.id === Number(detail) && row.project_id === project)?.episode_id;
    } catch (error) {
      initialCompositions = { error }; // 交给原列表的可重试错误提示。
    }
    if (signal.aborted || seq !== renderSeq || project !== store.currentId) return;
  }
  // 粘贴链接时，另一个标签页可能刚新建项目。权限以最新的在产项目清单为准。
  if (options.fromHash && destination !== project && !store.activeProjects.some(p => p.id === destination)) {
    try { await store.load(); } catch { /* 仍需经过下面的可见性校验 */ }
    if (signal.aborted) return;
    project = store.currentId;
  }
  if (destination !== project || store.switchingProject) {
    if (!store.activeProjects.some(p => p.id === destination)) {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { kind: 'err', text: '目标项目不可用，请重新选择。' } }));
      if (!currentId) return renderView('overview');
      return;
    }
    if (!(await store.commitProject(destination, {
      episode: episode ?? (destination === project ? store.currentEpisodeId : null), refresh: false,
    }))) return;
    project = destination;
    if (navigating && seq === renderSeq) navigating.project = project;
  } else if (episode != null) {
    if (!(await store.commitEpisode(episode))) return;
  } else if (store.pendingEpisodeWrite) {
    await store.pendingEpisodeWrite;
  }
  if (seq !== renderSeq || project !== store.currentId || !canVisit(viewId)) return;
  options.onEnter?.();
  const selectedEpisode = store.currentEpisodeId;
  // 模块可收窄自己的深链参数。校验和回退都走同一个导航事务。
  if (view?.normalizeParam && 'param' in options) options.param = view.normalizeParam(options.param);
  stageRoute(viewId, options, signal,
    () => project === store.currentId && selectedEpisode === store.currentEpisodeId);

  // 未知 id 已经在这里被换成 overview 了，下面所有落点都该用换过的那个：
  // 原来只有"画哪一屏"用了兜底值，而 `body[data-view]`、侧栏高亮、地址栏
  // 写的仍是那个不存在的 id——人看到的页面是总览、外壳状态却认着另一个名字。
  // （2026-11-11 审计 F-06 一并修掉：`#nope-not-a-view` 实测 body 上写的就是
  //  nope-not-a-view。）CSS 与调试都读这个属性，它得和屏幕上那一屏一致。
  id = viewId;

  // 深链可能带着已经不存在的二级页下标（撤掉成本账之后的 #projects/2 就是这种），
  // 在渲染之前钳回第一项，视图和侧栏高亮看到的才是同一个值。
  const subCount = (MODULES.find((m) => m.id === id)?.subs || []).length;
  if (id === 'knowledge' && preparation() && getSub(id) == null) setSub(id, 2);
  if (!subCount) {
    // 模块根本没有二级页（项目中心 v0.46 起合并成一页）：
    // 清掉残留下标，地址栏下面才会归一成 #projects 而不是一直挂着 #projects/1
    setSub(id, undefined);
  } else if (getSub(id) !== undefined && (!Number.isInteger(getSub(id)) || getSub(id) < 0 || getSub(id) >= subCount)) {
    setSub(id, 0);
  }

  const desktop = desktopRoute(store, id, getSub(id), getParam(id), options);
  if (desktop && navigating) navigating.desktop = true;
  const root = document.getElementById('view-root');

  // 同视图刷新（保存、轮询、app:refresh、切项目）保留焦点与滚动；换视图才归零。
  // **必须算在 cold 之前**：入场动画的判据要用到它（见下）。
  const visibleSub = getSub(id) ?? (id === 'writing' ? 2 : 0);
  const sameView = currentId === id && mountedSub === visibleSub;
  // 地图范围只随本项目同一页签的刷新和显式列表操作保留，外部详情与普通入口走完整队列。
  const reviewScope = localPosition('review-pending');
  const reviewPending = id === 'review' ? options.reviewPending
    ?? (sameView && !('param' in options) && !options.fromHash ? reviewScope.count : undefined) : undefined;

  // 入场动画只在"人主动换了一页"时播。三档写清：
  //   首屏（firstPaint）  不播——浏览器本身已有一次白→内容，叠加只会更慢；
  //   同视图重绘（sameView）不播——保存、轮询、**切项目**都会走到这里，
  //                       播一遍就是闪一下（整块从透明+裁切变不透明），
  //                       而切项目一次连发两三条 refresh，肉眼就是连续闪屏；
  //   换视图              播——这时整页内容确实换了，淡入帮人接住这次跳转。
  // 原来这里只判 `firstPaint`：首屏之后它恒为 false，于是每一次同视图刷新
  // 都会重播 `view-in`（`.cold` 只压在首屏），切项目就闪。
  root.classList.toggle('cold', firstPaint || sameView);
  firstPaint = false;

  const focusSnap = sameView ? captureFocus(root) : null;
  const scrollY = sameView ? window.scrollY : 0;
  const innerTop = sameView ? root.scrollTop : 0;
  const innerLeft = sameView ? root.scrollLeft : 0;

  // 这个坐标是在 `await view.render()` **之前**取的，而 render 要走一次网络。
  // 人在这几百毫秒里很可能自己滚了一下——那一动比手里这个旧坐标新，是他的
  // 意图。落地时若无条件写回，就是在人已经看别处之后把页面拽回原处。
  // 所以只认**手势**（滚轮/触摸/键盘），程序性滚动不算：内容替换会让浏览器
  // 自己钳一次 scrollY，那不是人干的，不能当成"他滚了"。
  let movedWhileWaiting = false;
  const noteMove = () => { movedWhileWaiting = true; };
  const dropMoveWatch = () => {
    window.removeEventListener('wheel', noteMove);
    window.removeEventListener('touchmove', noteMove);
    window.removeEventListener('keydown', noteMove);
  };
  if (sameView) {
    window.addEventListener('wheel', noteMove, { passive: true });
    window.addEventListener('touchmove', noteMove, { passive: true });
    window.addEventListener('keydown', noteMove);
  }

  // 视图 render 抛错必须在这里落地，不能让它变成一条未捕获的 Promise 拒绝：
  // 那样页面会**停在上一屏不动**（root.innerHTML 根本没执行），人看到的是
  // "点了没反应"，控制台里才有一行红字。宁可摆一张"这一页没渲染出来"的卡片。
  let html;
  try {
    const clearDetail = () => {
      if (!signal.aborted && project === store.currentId) setParam(id, undefined);
    };
    if (desktop) {
      const { desktopView } = await import('./workspace/desktop.js');
      if (signal.aborted) { dropMoveWatch(); return; }
      view = desktopView(desktop, renderView, options.desktopSnapshot);
    }
    if (!view) view = await loadView(viewId);
    if (signal.aborted) { dropMoveWatch(); return; }
    html = await view.render({ signal, initialShot, initialCompositions, clearDetail, reviewPending,
      firstProject: id === 'projects' && options.firstProject === true, sourceDocument: options.sourceDocument });
  } catch (err) {
    dropMoveWatch();
    if (seq !== renderSeq) return;
    console.error(`[router] ${id} 渲染失败`, err);
    root.classList.toggle('cold', false);
    disposeCurrent();
    root.innerHTML = `<section class="view on">
      <div class="page-head"><h1>${escapeHtml(MODULES.find((m) => m.id === id)?.label || id)}</h1></div>
      <div class="card"><div class="empty err" role="alert">
        <div class="empty-t">这一页没有渲染出来</div>
        <p>${escapeHtml(err?.status != null && err.message || '页面暂时无法显示，请重新加载。如果问题持续，请联系管理员。')}</p>
      <button class="btn" data-page-retry>重新加载本页</button>
      </div></div></section>`;
    document.querySelector('[data-page-retry]')?.addEventListener('click', () => renderView(id, options));
    return;
  }
  if (seq !== renderSeq || (project !== store.currentId && id !== 'projects')) { dropMoveWatch(); return; }  // 已有更晚的导航在跑，这份作废
  // 换模块时把上一个模块的详情参数清掉：从资产详情跳去创作中心再跳回来，
  // 应该回到列表，而不是莫名其妙落在那条旧资产上（它可能已经被删了）。
  if (currentId && currentId !== id) {
    setParam(currentId, undefined);
    if (currentId === 'shot') setShotEntry(null);
  }

  // 只交给即将挂载的视图。取消、写回失败和迟到的页面不应提前消耗草稿。
  if ('param' in options) {
    if (id === 'generate') setJobPrefill(options.jobPrefill);
    if (id === 'agents') setAgentPrefill(options.agentPrefill);
    if (id === 'review' || id === 'composition') setReviewReturn(options.reviewReturn);
  }
  // 只在目标页读取成功且导航已确定提交时交接媒体。挂载与卸载之间不做异步等待。
  view.prepareSwap?.(root);
  disposeCurrent();
  root.innerHTML = html;
  reviewScope.count = reviewPending;
  mountedSub = visibleSub;
  // 页面切换先归顶。留给挂载钩子最后定位详情、来源卡片或列表内的对象。
  if (!sameView) {
    window.scrollTo(0, 0);
    root.scrollTop = root.scrollLeft = 0;
  }
  mountPreparation(root, id, options, origin => origin
    ? renderView(origin.id, { sub: origin.sub, param: undefined, backToEvidence: true, onEnter: origin.onReturn })
    : renderView(id));
  mountPipelineLinks(root, id);
  mountAgentReturn(root, id);
  mountSettingsReturn(root, id);
  mountDirectoryReturn(root, id, options, renderView);
  mountView(view, root, id);
  clearModelTarget(id);
  mountAudioReturn(root, id);
  mountTaskTrail(root, id, options, (project, episode, param) => renderView('production', { project, episode, param }));
  // 首帧同步增强，异步表单由 watchPicks 增量处理。
  applyPicks(root);

  if (sameView) {
    root.scrollTop = innerTop;
    root.scrollLeft = innerLeft;
    restoreFocus(root, focusSnap);
    // 一次到位。原来这里是个 6 次 × 50ms 的重试循环：那时列表由 mount 异步
    // 填内容，页面先矮着，scrollTo 当场被浏览器钳到"当前最大滚动位置"，
    // 只能反复试到内容长够为止——最长拖 300ms，而且每一跳都落在肉眼可见的
    // 位置，人看到的是页面自己往下"蹭"了三四下。
    //
    // 现在异步填充的地方摆的是骨架占位（util.js 的 `skeleton()`），高度当场
    // 就是最终的形状，一次 scrollTo 就已经滚得到位——那个循环失去了存在理由。
    // 留着它反而有害：它会对着**已经正确**的位置反复写 window.scrollY，
    // 人在这 300ms 里主动滚动会被它拽回去。
    //
    // 同一个道理也适用于"一次到位"：位置是 render 之前量的，人在这段时间里
    // 自己滚过就别再写——他手上的动作比这个旧坐标新。
    if (!movedWhileWaiting) window.scrollTo(0, scrollY);
  }
  dropMoveWatch();

  currentId = id;
  document.body.dataset.view = id;
  // 换页要报一次：单页应用里地址变了、整块内容换了，读屏却可能一个字都不说，
  // 人还以为按钮没生效。同视图重绘不报——
  // 保存一次就念一遍页面名，那是噪音。
  if (!sameView) {
    // 名字只从 MODULES 取：视图对象上没挂名字（那几个文件导出的是
    // render/mount，不是导航元数据），侧栏、首页、命令面板读的也是它。
    const label = MODULES.find((m) => m.id === id)?.label || id;
    announce(`已进入${label}`);
  }
  const parentId = id === 'shot' ? 'writing' : id;
  document.querySelectorAll('.nav-item').forEach((el) => {
    const selected = el.dataset.v === parentId;
    el.classList.toggle('on', selected);
    if (selected) el.setAttribute('aria-current', id === parentId ? 'page' : 'location');
    else el.removeAttribute('aria-current');
  });

  // 二级导航的高亮由视图自己声明（subIndex），默认第一个
  const group = document.querySelector(`.nav-item[data-v="${parentId}"]`)?.closest('.nav-group');
  if (group) {
    group.querySelectorAll('.sub').forEach((el, i) => {
      el.classList.toggle('on', i === (id === 'shot' ? 2 : getSub(id) ?? view.subIndex ?? 0));
    });
  }
  if (options.exitDesktop) resetDesktop();
  syncAddress(id, commitDesktop(desktop), !!options.desktop || !!options.productionTab
    || options.directoryOrigin?.id === 'overview'
    || (id === 'production' && options.param === 'tasks' && !options.fromHash));
  window.dispatchEvent(new CustomEvent('app:visited', { detail: id }));
  return true;
}
