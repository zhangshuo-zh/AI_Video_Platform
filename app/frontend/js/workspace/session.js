/** 只允许用户从分镜脚本显式进入。地址栏保留旧链接，history 只放一次会话内的索引。 */

let sequence = 0;
const pageId = Date.now().toString(36);
let active = null;
const entries = new Map();

export function canUseDesktop(store) {
  return store.pilotEnabled('desktop_workspace') && !!store.user?.id && !!store.currentId && !!store.currentEpisodeId
    && store.can('project:read') && store.can('doc:read');
}

export function resetDesktop() {
  active = null;
  entries.clear();
}

export function desktopStart(store) {
  return {
    user: store.user.id, project: store.currentId, episode: store.currentEpisodeId,
    board: { query: '', scroll: 0, selected: null, focus: false, files: new Map() },
    id: 'writing', shot: null, choice: null,
  };
}

export function desktopRoute(store, id, sub, detail, options) {
  if (!canUseDesktop(store)) {
    resetDesktop();
    return null;
  }
  // 只有试点内导航、浏览器历史恢复、原地刷新三种操作保留工作区。
  const entry = options.desktop || (options.fromHash ? entries.get(history.state?.desktop)
    : Object.keys(options).length === 0 ? active : null);
  if (!entry || entry.id !== id || entry.user !== store.user.id
      || entry.project !== store.currentId || entry.episode !== store.currentEpisodeId) return null;
  if (id === 'writing' && sub === 2 && !detail) return entry;
  if (id === 'shot' && entry.shot === detail) return entry;
  if (id === 'review' && sub === 1 && entry.choice?.jobId === detail
      && store.can('job:read') && store.can('review:read')) return entry;
  return null;
}

// 只在通过编辑守卫且页面成功挂载后提交，失败或取消不消费上一页的来源。
export function commitDesktop(entry) {
  active = entry;
  if (!entry) return null;
  if (!entry.key) entry.key = pageId + '-' + (++sequence);
  entries.set(entry.key, entry);
  if (entries.size > 60) entries.delete(entries.keys().next().value);
  return { desktop: entry.key };
}
