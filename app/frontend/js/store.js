import { guardEdit } from './edit-session.js';
import { clearEpisodeTargets, clearProjectTargets } from './navstate.js';
/**
 * 前端唯一的状态源：项目列表、类型字典、当前选中的项目。
 * 视图只读 store，改状态一律走这里再派发 app:refresh。
 */
import { api } from './api.js';

// 升级时清除旧版跨账号持久化的实例地址和模型列表，保留用户自己的选项。
try {
  for (const key of Object.keys(window.localStorage)) {
    if (key === 'avp.comfyui.cache.instances' || key.startsWith('avp.comfyui.cache.ckpt.')) {
      window.localStorage.removeItem(key);
    }
  }
} catch { /* 浏览器禁用本地存储 */ }

// 换项目的序号：每次 select() 加一，在飞的旧链靠它判断自己是否已经作废
let selectSeq = 0;
let projectsSeq = 0;
let contextSeq = 0;
let pendingEpisodeWrite = null;
let unsavedFallback;
let switchingProject = false;
let contextWrites = Promise.resolve();
function writeContext(project, episode) {
  const request = contextWrites.then(() => api.setContext(project, episode));
  contextWrites = request.catch(() => {});
  return request;
}

let workerRequest;
let lastWorkerRead;

function resetWorkerRead() {
  workerRequest?.controller.abort();
  workerRequest = undefined;
  lastWorkerRead = undefined;
}

function readWorker({ signal, maxAge = 0 } = {}) {
  if (signal?.aborted) return Promise.reject(signal.reason);
  if (lastWorkerRead && performance.now() - lastWorkerRead.at < maxAge && !workerRequest) {
    return Promise.resolve(lastWorkerRead.value);
  }
  if (!workerRequest) {
    const controller = new AbortController();
    const flight = { controller, readers: 0 };
    workerRequest = flight;
    flight.result = Promise.resolve().then(() => {
      if (controller.signal.aborted) throw controller.signal.reason;
      return api.workerStatus({ signal: controller.signal });
    }).then(value => {
      if (controller.signal.aborted) throw controller.signal.reason;
      lastWorkerRead = { value, at: performance.now() };
      return value;
    }, error => {
      if (workerRequest === flight) lastWorkerRead = undefined;
      throw error;
    }).finally(() => {
      if (workerRequest === flight) workerRequest = undefined;
    });
  }
  const flight = workerRequest;
  flight.readers++;
  return new Promise((resolve, reject) => {
    const release = () => {
      signal?.removeEventListener('abort', cancel);
      flight.readers--;
    };
    const cancel = () => {
      release();
      reject(signal.reason);
      if (!flight.readers && workerRequest === flight) {
        workerRequest = undefined;
        flight.controller.abort();
      }
    };
    signal?.addEventListener('abort', cancel, { once: true });
    flight.result.then(value => {
      if (signal?.aborted) return;
      release();
      resolve(value);
    }, error => {
      if (signal?.aborted) return;
      release();
      reject(error);
    });
  });
}

export const store = {
  projects: [],
  contextGeneration: 0,
  currentId: null,
  // 0037：当前集。真相在 `user_context` 那一行，这里只是它的缓存——
  // 各页再各自记一个"我选中的集"，就会出现顶栏第 3 集、工作台第 1 集。
  episodes: [],
  currentEpisodeId: null,
  get switchingProject() { return switchingProject; },
  get pendingEpisodeWrite() { return pendingEpisodeWrite?.promise; },
  // 登录态：user 是后端 /api/auth/me 给的那一份，permissions 是权限点数组。
  // 界面按 can() 决定显不显示某个操作；真正的拦截在服务端，前端这层只是别让人白点。
  user: null,
  permissions: [],
  roles: [],
  pilots: {},
  pilotEnabled(key) { return this.pilots[key] === true; },
  // worker 在线状态与队列长度：顶栏、侧栏脚、首页共用这一份，别各拉各的
  worker: null,
  workerError: null,

  /** 拉当前用户。抛出的 error 带 status：401 表示没登录 */
  async loadMe() {
    const me = await api.me();
    this.setSession(me);
    return me;
  },

  setSession(me) {
    this.clearWorkerStatus();
    this.user = me.user;
    this.permissions = me.permissions;
    this.roles = me.roles || [];
    this.pilots = me.pilots || {};
  },

  clearSession() {
    unsavedFallback = null;
    this.contextGeneration++;
    this.clearWorkerStatus();
    this.user = null;
    this.permissions = [];
    this.roles = [];
    this.pilots = {};
  },

  can(code) {
    return this.permissions.includes(code);
  },

  /** 管理员以上对全部项目放行；这条要和后端 access.is_manager 保持一致 */
  get isManager() {
    return !!this.user?.is_superuser || this.roles.includes('admin');
  },

  /** 顶栏那个"当前项目"下拉只列在产的：归档的意思就是别再挡在眼前。
      项目中心那页要列已归档才能找回，它直接用 store.projects 自己筛。 */
  get activeProjects() {
    return this.projects.filter((p) => p.status !== 'archived');
  },

  readWorker,

  // 失败时旧快照只供诊断。当前在线状态和队列计数必须来自最近一次成功读取。
  get confirmedWorker() {
    return !this.workerError && typeof this.worker?.online === 'boolean' ? this.worker : null;
  },

  clearWorkerStatus() {
    resetWorkerRead();
    this.worker = null;
    this.workerError = null;
  },

  /** 拉 worker 状态，失败时保留最近一次结果。 */
  async loadWorker(options) {
    const session = this.user;
    try {
      const value = await this.readWorker(options);
      if (this.user !== session || options?.signal?.aborted) return;
      this.worker = value;
      this.workerError = null;
    } catch (err) {
      if (this.user !== session || options?.signal?.aborted) return;
      this.workerError = err.message || '无法读取运行状态';
    }
    window.dispatchEvent(new Event('app:worker'));
    return this.confirmedWorker;
  },

  /** 拉一次列表和类型字典；首次加载/新建项目后调用 */
  async load() {
    const request = ++projectsSeq;
    const projects = await api.projects('all', this.pilotEnabled('desktop_preparation'));
    if (request !== projectsSeq) return this;
    this.projects = projects;
    // 当前项目被删、还没选过、或**刚被归档**时重新挑一个：
    // 列表按"最后打开"排，projects[0] 完全可能是归档项目；顶栏菜单又只列在产，
    // 当前项目留着归档的话，会出现"面包屑写着 A、下拉里找不到 A"的两套事实。
    // 只剩归档的就宁可不选（顶栏照旧提示"未选择项目"）
    const cur = this.projects.find((p) => p.id === this.currentId);
    if (!cur || cur.status === 'archived') {
      const first = this.activeProjects[0] || null;
      const next = first?.id ?? null;
      if (next !== this.currentId) this.resetProject(next);
    }
    return this;
  },

  forgetDeletedProject(id) {
    ++projectsSeq;
    this.projects = this.projects.filter(p => p.id !== id);
    if (this.currentId === id) this.resetProject(this.activeProjects[0]?.id ?? null);
  },

  // 只处理服务端已确认的项目。主动归档与普通刷新不同，当前项目被收起后
  // 也要记住替代选择，否则恢复并刷新浏览器会跳回旧项目。不会记录为主动打开。
  async applyProjectStatus(ids, status) {
    if (!ids.length) return;
    ++projectsSeq;
    const changed = new Set(ids);
    this.projects = this.projects.map(p => changed.has(p.id) ? { ...p, status } : p);
    if (this.current && this.current.status !== 'archived') return;
    const next = this.activeProjects[0]?.id ?? null;
    if (next === this.currentId) return;
    this.resetProject(next);
    const seq = selectSeq;
    const generation = this.contextGeneration;
    const user = this.user;
    const saved = writeContext(next, null).catch(() => {
      if (generation !== this.contextGeneration || user !== this.user) return;
      unsavedFallback = { user, project: next };
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '项目状态已更新。请在项目中心重新保存当前选择。', kind: 'err' } }));
    });
    await Promise.all([saved, this.loadEpisodes(next)]);
    if (seq === selectSeq) window.dispatchEvent(new CustomEvent('app:context'));
  },

  get fallbackToSave() {
    return unsavedFallback?.user === this.user && unsavedFallback?.project === this.currentId
      ? unsavedFallback : null;
  },

  // 只重放未保存的选择，不再写项目状态，也不挤掉用户刚发起的切换。
  async saveFallback(fallback) {
    if (!fallback || fallback !== this.fallbackToSave || switchingProject || pendingEpisodeWrite) return false;
    fallback.request ??= writeContext(fallback.project, null).finally(() => { fallback.request = null; });
    await fallback.request;
    if (fallback !== this.fallbackToSave) return false;
    unsavedFallback = null;
    return true;
  },

  // 自动回退和手动切换共用作废规则，旧请求和旧写回失败都不能恢复上一集。
  resetProject(id) {
    unsavedFallback = null;
    ++contextSeq;
    ++selectSeq;
    pendingEpisodeWrite = null;
    switchingProject = false;
    if (id !== this.currentId) {
      this.contextGeneration++;
      clearProjectTargets();
    }
    this.currentId = id;
    this.episodes = [];
    this.currentEpisodeId = null;
  },

  get current() {
    return this.projects.find((p) => p.id === this.currentId) || null;
  },

  get currentEpisode() {
    return this.episodes.find((e) => e.id === this.currentEpisodeId) || null;
  },

  /** 读服务端上下文。项目换了就顺带把这一集的清单拉一次——顶栏那个下拉要用它。 */
  async loadContext() {
    let seq = ++contextSeq;
    pendingEpisodeWrite = null;
    const alive = () => seq === contextSeq;
    try {
      const ctx = await api.context();
      if (!alive()) return this;
      if (!this.activeProjects.some((p) => p.id === ctx.project_id)) {
        this.currentEpisodeId = null;
        return this;
      }
      if (ctx.project_id !== this.currentId) {
        this.resetProject(ctx.project_id);
        seq = contextSeq;
      }
      await this.loadEpisodes(ctx.project_id, alive);
      if (!alive()) return this;
      this.currentEpisodeId = this.episodes.some((e) => e.id === ctx.episode_id)
        ? ctx.episode_id : null;
    } catch {
      if (alive()) this.currentEpisodeId = null;
    }
    return this;
  },

  /**
   * 拉某个项目的集清单。`alive` 是个可选的「这次还作数吗」判断：
   * 换项目后旧请求回来时，#select 会传一个 `seq === selectSeq` 的闭包进来，
   * 对不上就**一个字都不写**——包括失败时的置空（那是最容易盖掉新数据的一步）。
   */
  async loadEpisodes(pid, alive) {
    const seq = selectSeq;
    const ok = () => seq === selectSeq && pid === this.currentId && (!alive || alive());
    if (!pid) { this.episodes = []; this.currentEpisodeId = null; return []; }
    try {
      const out = await api.episodes(pid);
      if (ok()) this.updateEpisodes(pid, out);
    } catch {
      if (ok()) this.episodes = [];
    }
    return this.episodes;
  },

  // 分镜表已经取过同一份清单，可直接供顶栏使用。删掉最后一集也要同步置空。
  updateEpisodes(project, episodes) {
    if (project !== this.currentId) return;
    this.episodes = episodes;
    if (!this.currentEpisode && !pendingEpisodeWrite) this.currentEpisodeId = null;
  },

  /** 顶栏可先显示所选集。跨页跳转由路由统一做编辑确认，等写回成功后再渲染。 */
  async selectEpisode(id, { waitForSave = false } = {}) {
    const project = this.currentId;
    if (!(await guardEdit({ project, episode: id })) || project !== this.currentId) return false;
    const result = this.commitEpisode(id, { optimistic: !waitForSave, refreshOnFailure: true });
    if (waitForSave) return result;
    window.dispatchEvent(new CustomEvent('app:refresh', { detail: { selection: true } }));
  },

  // 已通过编辑守卫的入口共用同一条串行队列。同集重复点击只等原请求。
  commitEpisode(id, { optimistic = false, refreshOnFailure = false } = {}) {
    const project = this.currentId;
    if (switchingProject) return this.commitProject(project, { episode: id, refresh: refreshOnFailure });
    if (pendingEpisodeWrite?.id === id) return pendingEpisodeWrite.promise;
    if (!pendingEpisodeWrite && this.currentEpisodeId === id) return Promise.resolve(true);
    const seq = ++contextSeq;
    // 连切 A→B→C 时，B 和 C 都可能失败。只能退回最后一次真正写成功的集。
    const saved = pendingEpisodeWrite?.saved || { id: this.currentEpisodeId };
    if (optimistic) this.currentEpisodeId = id;
    const promise = writeContext(project, id)
      .then(() => {
        saved.id = id;
        if (seq !== contextSeq) return false;
        unsavedFallback = null;
        this.contextGeneration++;
        clearEpisodeTargets();
        this.currentEpisodeId = id;
        return true;
      })
      .catch(() => {
        if (seq !== contextSeq) return;
        this.currentEpisodeId = saved.id;
        if (refreshOnFailure) window.dispatchEvent(new CustomEvent('app:refresh'));
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '这一集没记住：上下文写回失败，可能是项目已不可见', kind: 'err' } }));
        return false;
      })
      .finally(() => {
        if (seq === contextSeq) pendingEpisodeWrite = null;
      });
    pendingEpisodeWrite = { id, saved, promise };
    return promise;
  },

  async select(id, options) {
    if (!(await guardEdit({ project: id }))) return false;
    return this.commitProject(id, options);
  },

  // 跨项目深链将项目和集一次写回，不先写一个空集再由业务页补写。
  async commitProject(id, { created, episode = null, refresh = true } = {}) {
    if (created && created.id === id) {
      ++projectsSeq; // 新项目已经创建，先在本地可见，避免列表回读失败时重复提交。
      this.projects = [created, ...this.projects.filter(p => p.id !== id)];
    }
    const intent = ++selectSeq;
    const supersedes = switchingProject;
    switchingProject = true;
    // 与切集串行，服务端确认前保留原项目。连选时只有最后一次能换掉页面。
    try {
      await writeContext(id, episode);
    } catch {
      if (intent !== selectSeq) return false;
      switchingProject = false;
      // 较早的请求可能刚在服务端成功，以实际落库结果恢复项目和集。
      if (supersedes) await this.loadContext();
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '这个项目没记住：上下文写回失败，可能是项目已不可见', kind: 'err' } }));
      window.dispatchEvent(new CustomEvent('app:refresh'));
      return false;
    }
    if (intent !== selectSeq) return false;
    this.resetProject(id);
    this.currentEpisodeId = episode;
    const seq = selectSeq;
    const alive = () => seq === selectSeq;
    if (refresh) window.dispatchEvent(new CustomEvent('app:refresh'));
    if (!id) return true;
    const episodes = this.loadEpisodes(id, alive);
    if (!refresh) {
      api.openProject(id).catch(() => {});
      await episodes;
      return alive() && this.currentEpisodeId === episode;
    }
    episodes.then(() => { if (alive()) window.dispatchEvent(new CustomEvent('app:context')); });
    // 集清单先更新顶栏。列表按最近使用重排后，与集清单合并一次刷新。
    const recent = api.openProject(id).then(() => (alive() ? this.load() : this));
    Promise.allSettled([episodes, recent])
      .then(() => { if (alive()) window.dispatchEvent(new CustomEvent('app:refresh')); });
    return true;
  },
};


// 视图订阅必须绑定本次挂载的生命期。全局顶栏由 app.js 自行维护。
export function watchWorker(signal, update) {
  if (signal) window.addEventListener('app:worker', update, { signal });
}
