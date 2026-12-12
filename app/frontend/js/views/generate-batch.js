import { api } from '../api.js';
import { store } from '../store.js';
import { confirmDanger, run } from '../util.js';

export let batchSelectMode = false;
export const selectedJobIds = new Set();

export function syncBatchBar(root) {
  const toggleBtn = root.querySelector('#gen-batch-toggle');
  if (toggleBtn) {
    toggleBtn.classList.toggle('primary', batchSelectMode);
    toggleBtn.textContent = batchSelectMode ? '退出批量' : '☑️ 批量操作';
  }
  const batchBar = root.querySelector('#gen-batch-bar');
  if (batchBar) batchBar.hidden = !batchSelectMode;
  const selTh = root.querySelector('.gen-table thead .gen-sel-col');
  if (selTh) selTh.hidden = !batchSelectMode;
  const cntEl = root.querySelector('#gen-batch-selected-count');
  if (cntEl) cntEl.textContent = `已选 ${selectedJobIds.size} 项`;
  const retryBatchBtn = root.querySelector('#gen-batch-retry-btn');
  if (retryBatchBtn) {
    retryBatchBtn.disabled = !selectedJobIds.size;
    retryBatchBtn.textContent = selectedJobIds.size ? `🔄 批量重试所选 (${selectedJobIds.size})` : '🔄 批量重试所选';
  }
}

export function bindJobBatch({ root, rows, state, paint, refresh }) {
  root.querySelector('#gen-batch-toggle')?.addEventListener('click', () => {
    batchSelectMode = !batchSelectMode;
    if (!batchSelectMode) selectedJobIds.clear();
    paint();
  });
  root.querySelector('#gen-batch-select-shown')?.addEventListener('click', () => {
    rows.querySelectorAll('input[data-select-job]:not(:disabled)').forEach((chk) => {
      chk.checked = true;
      selectedJobIds.add(Number(chk.dataset.selectJob));
      chk.closest('tr')?.classList.add('is-selected');
    });
    syncBatchBar(root);
  });
  root.querySelector('#gen-batch-clear-sel')?.addEventListener('click', () => {
    selectedJobIds.clear();
    rows.querySelectorAll('input[data-select-job]').forEach((chk) => {
      chk.checked = false;
      chk.closest('tr')?.classList.remove('is-selected');
    });
    syncBatchBar(root);
  });
  root.querySelector('#gen-batch-retry-btn')?.addEventListener('click', async (e) => {
    const ids = [...selectedJobIds];
    if (!ids.length) return;
    const btn = e.currentTarget;
    const go = await confirmDanger({
      title: `批量重试所选 ${ids.length} 条作业`,
      danger: false,
      okText: '确认批量重试',
      body: `<p>将把所选的 <b>${ids.length}</b> 条本地失败作业重新放回队列（若原引擎实例已停用或更换，将自动切至当前活跃实例）。</p>`,
    });
    if (!go) return;
    const byProject = new Map();
    ids.forEach((jid) => {
      const job = state.jobs.find((j) => Number(j.id) === jid);
      const pid = Number(job?.project_id || store.currentId || 0);
      if (!pid) return;
      if (!byProject.has(pid)) byProject.set(pid, []);
      byProject.get(pid).push(jid);
    });
    if (!byProject.size && store.currentId) byProject.set(Number(store.currentId), ids);
    let totalRetried = 0;
    let totalSkipped = 0;
    const ok = await run('批量重试所选', async () => {
      for (const [pid, pidIds] of byProject.entries()) {
        const res = await api.retryFailedJobs(pid, { job_ids: pidIds });
        totalRetried += Number(res?.retried_count || 0);
        totalSkipped += Number(res?.skipped_count || 0);
      }
    }, { btn });
    if (!ok) return;
    selectedJobIds.clear();
    batchSelectMode = false;
    const msg = totalRetried
      ? `已重投 ${totalRetried} 条失败作业${totalSkipped ? `，跳过 ${totalSkipped} 条` : ''}`
      : '所选作业中没有可重投的本地失败作业';
    window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: msg, kind: totalRetried ? 'ok' : 'info' } }));
    await refresh();
  });
  rows.addEventListener('change', (e) => {
    const chk = e.target.closest('input[data-select-job]');
    if (!chk) return;
    const jid = Number(chk.dataset.selectJob);
    if (chk.checked) selectedJobIds.add(jid);
    else selectedJobIds.delete(jid);
    chk.closest('tr')?.classList.toggle('is-selected', chk.checked);
    syncBatchBar(root);
  });
}
