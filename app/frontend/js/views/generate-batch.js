import { api } from '../api.js';
import { canBatchRetry } from '../job-recovery.js';
import { store } from '../store.js';
import { confirmDanger, run } from '../util.js';

export let batchSelectMode = false;
// 选择时记住作业的项目。翻页后不能拿当前工作台项目代替原项目。
export const selectedJobIds = new Map();
// 只有用户选择、筛选重置改变版本。轮询移除已重投的行不能打断同一次确认。
let selectionRevision = 0;
export function resetJobBatch(exit = true) {
  selectionRevision++;
  selectedJobIds.clear();
  if (exit) batchSelectMode = false;
}

function remember(state, id) {
  const job = state.jobs.find(item => item.id === id);
  if (job && canBatchRetry(job)) selectedJobIds.set(id, job.project_id);
}

export function syncBatchBar(root) {
  const toggleBtn = root.querySelector('#gen-batch-toggle');
  if (toggleBtn) {
    toggleBtn.classList.toggle('primary', batchSelectMode);
    toggleBtn.textContent = batchSelectMode ? '退出批量' : '批量重试';
  }
  const batchBar = root.querySelector('#gen-batch-bar');
  if (batchBar) batchBar.hidden = !batchSelectMode;
  const selTh = root.querySelector('.gen-table thead .gen-sel-col');
  if (selTh) selTh.hidden = !batchSelectMode;
  const cntEl = root.querySelector('#gen-batch-selected-count');
  if (cntEl) cntEl.textContent = `已选 ${selectedJobIds.size} 项`;
  const retryBatchBtn = root.querySelector('#gen-batch-retry-btn');
  if (retryBatchBtn) {
    retryBatchBtn.disabled = !store.can('job:submit') || !selectedJobIds.size || retryBatchBtn.hasAttribute('aria-busy');
    const label = retryBatchBtn.querySelector('.gen-wide') || retryBatchBtn;
    label.textContent = selectedJobIds.size ? `批量重试所选 (${selectedJobIds.size})` : '批量重试所选';
  }
}

export function bindJobBatch({ root, rows, state, paint, refresh, signal }) {
  const owner = store.user, project = store.currentId, generation = store.contextGeneration;
  const active = () => !signal?.aborted && rows.isConnected && owner && owner === store.user &&
    store.can('job:read') && store.can('job:submit') && !store.switchingProject &&
    store.currentId === project && generation === store.contextGeneration;
  function toggleBatch() {
    if (!active()) return;
    batchSelectMode = !batchSelectMode;
    if (!batchSelectMode) resetJobBatch();
    paint();
  }
  root.querySelector('#gen-batch-toggle')?.addEventListener('click', toggleBatch);
  root.querySelector('#gen-batch-exit')?.addEventListener('click', toggleBatch);
  root.querySelector('#gen-batch-select-shown')?.addEventListener('click', () => {
    if (!active() || !batchSelectMode) return;
    selectionRevision++;
    rows.querySelectorAll('input[data-select-job]:not(:disabled)').forEach((chk) => {
      chk.checked = true;
      remember(state, Number(chk.dataset.selectJob));
      chk.closest('tr')?.classList.add('is-selected');
    });
    syncBatchBar(root);
  });
  root.querySelector('#gen-batch-clear-sel')?.addEventListener('click', () => {
    if (!active() || !batchSelectMode) return;
    resetJobBatch(false);
    rows.querySelectorAll('input[data-select-job]').forEach((chk) => {
      chk.checked = false;
      chk.closest('tr')?.classList.remove('is-selected');
    });
    syncBatchBar(root);
  });
  root.querySelector('#gen-batch-retry-btn')?.addEventListener('click', async (e) => {
    if (!active() || !batchSelectMode) return;
    const revision = selectionRevision, scope = state.projectId;
    const inScope = () => active() && state.projectId === scope;
    const ids = [...selectedJobIds.entries()];
    if (!ids.length) return;
    const btn = e.currentTarget;
    const go = await confirmDanger({
      title: `批量重试所选 ${ids.length} 条作业`,
      scope: rows,
      danger: false,
      okText: '确认批量重试',
      body: `<p>将把所选的 <b>${ids.length}</b> 条本地失败作业重新放回队列（若原引擎实例已停用或更换，将自动切至当前活跃实例）。</p>`,
    });
    if (!go || !inScope() || revision !== selectionRevision ||
        ids.some(([id, pid]) => selectedJobIds.get(id) !== pid)) return;
    const byProject = new Map();
    for (const [jid, pid] of ids) {
      if (!byProject.has(pid)) byProject.set(pid, []);
      byProject.get(pid).push(jid);
    }
    let totalRetried = 0;
    let totalSkipped = 0;
    const ok = await run('批量重试所选', async () => {
      for (const [pid, pidIds] of byProject.entries()) {
        // 全部项目视图允许同一批包含多个项目。只验证发起时的上下文，不拿当前项目去替换 pid。
        if (!inScope()) return;
        let res;
        try {
          res = await api.retryFailedJobs(pid, { job_ids: pidIds });
        } catch (error) {
          if (!inScope()) return;
          throw error;
        }
        totalRetried += Number(res?.retried_count || 0);
        totalSkipped += pidIds.length - Number(res?.retried_count || 0);
      }
    }, { btn });
    if (!active()) return;
    if (ok && inScope() && revision === selectionRevision) resetJobBatch();
    syncBatchBar(root);
    if (!ok || !inScope()) return;
    const msg = totalRetried
      ? `已重投 ${totalRetried} 条失败作业${totalSkipped ? `，跳过 ${totalSkipped} 条` : ''}`
      : '所选作业中没有可重投的本地失败作业';
    window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: msg, kind: totalRetried ? 'ok' : 'info' } }));
    await refresh();
  });
  rows.addEventListener('change', (e) => {
    const chk = e.target.closest('input[data-select-job]');
    if (!chk || !active() || !batchSelectMode) return;
    selectionRevision++;
    const jid = Number(chk.dataset.selectJob);
    if (chk.checked) remember(state, jid);
    else selectedJobIds.delete(jid);
    chk.closest('tr')?.classList.toggle('is-selected', chk.checked);
    syncBatchBar(root);
  });
}
