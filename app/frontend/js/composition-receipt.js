/** 同一标签页只保存未收到结果的请求号和集号，查回操作永远是 GET。 */
import { api } from './api.js';
import { gotoEntry } from './goto.js';

export function bindCompositionReceipt(host, userId, projectId, signal) {
  const storageKey = `fv.composition.pending.${userId}.${projectId}`;
  let pending = null;
  let querying = false;
  let posting = false;
  try {
    const item = JSON.parse(sessionStorage.getItem(storageKey));
    if (item && typeof item.key === 'string' && item.key && Number.isSafeInteger(item.episodeId)) pending = item;
  } catch { /* 禁用存储时仍可在本页查询。 */ }

  const message = host.querySelector('[data-receipt-status]');
  const lookup = host.querySelector('[data-cp-recover]');
  const dismiss = host.querySelector('[data-cp-dismiss]');
  const page = host.closest('.view');
  function paint() {
    host.hidden = !pending;
    page.querySelectorAll('[data-new-comp]').forEach(b => { b.disabled = !!pending; });
    // 页面列表可能早于 POST，只有查回明确为空，才允许放弃这次查找。
    dismiss.hidden = true;
    lookup.disabled = posting || querying;
    if (pending) message.textContent = '上次合成的提交结果尚未确认。先查回已有版本，避免重复排队。';
  }
  function begin(key, episodeId) {
    if (pending) return false;
    posting = true;
    pending = { key, episodeId };
    try { sessionStorage.setItem(storageKey, JSON.stringify(pending)); } catch { /* 本页保留 */ }
    paint();
    return true;
  }
  function clear(key) {
    if (key !== pending?.key) return;
    posting = false;
    pending = null;
    try {
      if (JSON.parse(sessionStorage.getItem(storageKey))?.key === key) sessionStorage.removeItem(storageKey);
    } catch { /* 本页已清除 */ }
    paint();
  }
  function sent(key) {
    if (key !== pending?.key) return;
    posting = false;
    paint();
  }
  const current = () => host.isConnected && !signal.aborted;
  async function find() {
    if (!pending || posting || querying || !current()) return;
    const { key, episodeId } = pending;
    dismiss.hidden = true;
    querying = lookup.disabled = true;
    message.textContent = '正在查找上次提交…';
    try {
      const matches = await api.compositions(projectId, { request_key: key }, { signal });
      if (!current() || key !== pending?.key) return;
      if (Array.isArray(matches) && !matches.length) {
        message.textContent = '暂未找到对应成片。请求可能仍在处理，请稍后再查，或刷新核对版本列表后另建。';
        dismiss.hidden = false;
        return;
      }
      const [row] = matches;
      if (matches.length !== 1 || row.project_id !== projectId || row.episode_id !== episodeId || !row.job_id) {
        throw new Error('回执与原提交不符，请刷新核对版本列表。');
      }
      if (gotoEntry({ module: 'composition', sub: 0, param: row.id, project_id: projectId, episode_id: episodeId })) clear(key);
    } catch (error) {
      if (current()) message.textContent = `读取提交结果失败，未重新提交。${error.message || '请稍后再试'}`;
    } finally {
      querying = lookup.disabled = false;
    }
  }
  lookup.onclick = find;
  dismiss.onclick = () => { if (!dismiss.hidden) clear(pending?.key); };
  paint();
  return { begin, sent, clear, find, pending: () => Boolean(pending) };
}
