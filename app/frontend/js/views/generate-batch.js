import { api } from '../api.js';
import { canBatchRetry } from '../job-recovery.js';
import { store } from '../store.js';
import { confirmDanger, escapeHtml, run, withBusy } from '../util.js';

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
    toggleBtn.setAttribute('aria-pressed', String(batchSelectMode));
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

// 仅呈现这次确认的原单，不从当前页重新推断上一页勾选的项目或作业。
function batchBreakdown(groups, problem) {
  const names = new Map(store.projects.map(p => [p.id, p.name]));
  return `<ul class="gen-batch-groups">${groups.map(({ pid, jobs, result }) =>
    `<li><b>${escapeHtml(names.get(pid) || '项目')} #${pid}</b> · ${jobs.length} 条${result ? ' · ' + result : ''}
      ${pid === problem?.pid
        ? `<div>${jobs.map(id => `<button class="btn sm" data-check-job="${id}" type="button">核对原单 #${id}</button>`).join(' ')}</div>`
        : `<small>原单 ${jobs.map(id => '#' + id).join('、')}</small>`}</li>`).join('')}</ul>`;
}

export function bindJobBatch({ root, rows, state, paint, refresh, openDrawer, signal }) {
  const owner = store.user, project = store.currentId, generation = store.contextGeneration;
  const active = () => !signal?.aborted && rows.isConnected && owner && owner === store.user &&
    store.can('job:read') && store.can('job:submit') && !store.switchingProject &&
    store.currentId === project && generation === store.contextGeneration;
  const receipt = root.querySelector('#gen-batch-receipt');
  function clearReceipt() {
    receipt.hidden = true;
    receipt.replaceChildren();
  }
  receipt.addEventListener('click', e => {
    if (!active()) return;
    const job = e.target.closest('[data-check-job]');
    if (job) void openDrawer(Number(job.dataset.checkJob));
    const button = e.target.closest('[data-check-queue]');
    if (button && !button.disabled) void withBusy(button, '刷新中…', () => refresh());
    if (e.target.closest('[data-close-receipt]')) clearReceipt();
  });
  // 手动勾选只改了 DOM 属性，队列的行模板可能仍是未选中，增量刷新会复用旧节点。
  function syncCheckboxes() {
    rows.querySelectorAll('input[data-select-job]').forEach(chk => {
      chk.checked = selectedJobIds.has(Number(chk.dataset.selectJob));
      chk.closest('tr')?.classList.toggle('is-selected', chk.checked);
    });
  }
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
    syncCheckboxes();
    syncBatchBar(root);
  });
  root.querySelector('#gen-batch-retry-btn')?.addEventListener('click', async (e) => {
    if (!active() || !batchSelectMode) return;
    const revision = selectionRevision, scope = state.projectId;
    const inScope = () => active() && state.projectId === scope;
    const ids = [...selectedJobIds.entries()];
    if (!ids.length) return;
    const btn = e.currentTarget;
    if (btn.disabled || btn.hasAttribute('aria-busy')) return;
    const byProject = new Map();
    for (const [jid, pid] of ids) {
      if (!byProject.has(pid)) byProject.set(pid, { pid, jobs: [] });
      byProject.get(pid).jobs.push(jid);
    }
    const groups = [...byProject.values()];
    const go = await confirmDanger({
      title: `批量重试所选 ${ids.length} 条作业`,
      scope: rows,
      danger: false,
      okText: '确认批量重试',
      body: `<p>将按以下 <b>${groups.length}</b> 个项目重投所选的本地失败作业，跨页勾选也会计入。</p>
        ${batchBreakdown(groups)}
        <p>若原引擎实例已停用或更换，将自动切至当前活跃实例。</p>`,
    });
    if (!go || !inScope() || revision !== selectionRevision ||
        ids.some(([id, pid]) => selectedJobIds.get(id) !== pid)) return;
    clearReceipt();
    let totalRetried = 0;
    let totalSkipped = 0;
    let problem;
    const ok = await run('批量重试所选', async () => {
      for (const group of groups) {
        if (!inScope()) return;
        const { pid, jobs } = group;
        try {
          const res = await api.retryFailedJobs(pid, { job_ids: jobs });
          const count = res?.retried_count;
          if (!Number.isSafeInteger(count) || count < 0 || count > jobs.length ||
              (res.project_id != null && res.project_id !== pid)) {
            throw Object.assign(new Error('回执不完整，请核对原单。'), { verifyResult: true });
          }
          totalRetried += count;
          totalSkipped += jobs.length - count;
          group.result = `已重投 ${count} 条，跳过 ${jobs.length - count} 条`;
        } catch (error) {
          if (!inScope()) return;
          if (error?.status === 401) throw error;
          problem = group;
          group.result = '请核对原单';
          throw error;
        }
      }
    }, { btn });
    if (!inScope()) return;
    if (problem) {
      const unchanged = revision === selectionRevision;
      let unsent = 0;
      for (const group of groups) {
        if (!group.result) {
          group.result = '尚未发送';
          unsent += group.jobs.length;
        } else if (unchanged) {
          // 收到回执和结果不明的原单都不应默认再次重试。保留未发出的选择。
          for (const jid of group.jobs) selectedJobIds.delete(jid);
        }
      }
      const hint = !unchanged ? '已保留你后来修改的选择。'
        : unsent ? '本次只保留未发送的勾选。' : '本次勾选已清空。';
      receipt.innerHTML = `<div><strong>批量重试中断</strong> · 已重投 ${totalRetried} 条 · 跳过 ${totalSkipped} 条
        · 待核对 ${problem.jobs.length} 条 · 未发送 ${unsent} 条</div>
        <p>${hint}请先核对原单，避免重复提交。</p>${batchBreakdown(groups, problem)}
        <button class="btn sm" type="button" data-check-queue>刷新队列</button>
        <button class="btn sm" type="button" data-close-receipt>收起回执</button>`;
      receipt.hidden = false;
      syncCheckboxes();
      syncBatchBar(root);
      await refresh();
      return;
    }
    if (!ok || groups.some(group => !group.result)) {
      syncBatchBar(root);
      return;
    }
    if (revision === selectionRevision) resetJobBatch();
    syncBatchBar(root);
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
