/** 本集批量重投。资格、限额和跳过原因由服务端判定。回执只留在当前登录与分集内。 */
import { api } from './api.js';
import { gotoEntry } from './goto.js';
import { store } from './store.js';
import { confirmDanger, escapeHtml as esc, run } from './util.js';
import { localPosition } from './workspace/preparation.js';

const pending = new Set();
const key = eid => [store.user?.id, store.currentId, eid].join('/');
const receipt = () => localPosition('productionBatch');

export function retryBtn(board) {
  const n = board.counts?.videos_retryable;
  if (!board.episode_id || !store.can('job:submit') || !n) return '';
  const state = receipt();
  if (state.episode === board.episode_id && state.uncertain) return '';
  const busy = pending.has(key(board.episode_id));
  return `<button type="button" class="btn xs" id="pb-retry-failed" data-episode="${board.episode_id}"
    data-count="${n}" data-seq="${board.episode_seq}" ${busy ? 'disabled aria-busy="true"' : ''}
    title="仅本集本机失败或取消的视频，每次最多 50 镜">${busy ? '正在重投…' : `重投卡住的镜头（${n}）`}</button>`;
}

function jobLink(id, title) {
  if (!store.can('job:read') || !Number.isSafeInteger(id) || id < 1) return '';
  return `<button type="button" class="btn xs" data-batch-job="${id}">${title} #${id}</button>`;
}

function submitted(rows) {
  if (!rows.length) return '';
  return `<details open><summary>已重投 ${rows.length} 条</summary><ul tabindex="0" aria-label="已重投明细">
    ${rows.map(r => `<li><b>镜头 ID ${Number(r.shot_id)}</b><span>已提交到本机队列</span>
      <div>${jobLink(r.job_id, '原作业')}${jobLink(r.new_job_id, '新作业')}</div>
    </li>`).join('')}</ul></details>`;
}

// 只合并原因完全相同的行。原文保留，不从字符串判断是否可重试。
function skippedRows(rows) {
  if (!rows.length) return '';
  const groups = new Map();
  for (const row of rows) {
    if (!groups.has(row.reason)) groups.set(row.reason, []);
    groups.get(row.reason).push(row);
  }
  return `<details open class="pb-skipped"><summary>已跳过 ${rows.length} 条 · ${groups.size} 种原因</summary>
    ${[...groups].map(([text, items]) => `<div>
      <p><strong>${items.length} 条</strong>${esc(text)}</p>
      <ul tabindex="0" aria-label="${esc(text)}">${items.map(r => `<li><b>镜头 ID ${Number(r.shot_id)}</b>
        ${jobLink(r.job_id, '原作业')}</li>`).join('')}</ul>
    </div>`).join('')}</details>`;
}

export function retryOutput(board) {
  if (!board.episode_id || !store.can('job:submit')) return '';
  const { result, uncertain, episode } = receipt();
  if (episode !== board.episode_id) return '';
  if (uncertain) return `<div class="card-body pb-batch" tabindex="-1"><p class="bar warn" role="alert">
    未收到完整的重投回执。请先刷新并核对生成中心的队列，避免重复提交。</p>
    <div>${store.can('job:read') ? '<button type="button" class="btn sm" data-batch-queue>核对项目队列</button>' : ''}
      <button type="button" class="btn sm" data-batch-check>已核对，刷新进度</button></div></div>`;
  if (!result) return '';
  const { counts, retried, skipped } = result;
  return `<section class="card-body pb-batch" id="pb-retry-out" aria-label="本集重投回执" tabindex="-1">
    <div><b role="status">第 ${board.episode_seq} 集 · 重投 ${counts.retried} 条、跳过 ${counts.skipped} 条</b>
      <span>共 ${counts.shots} 镜有视频作业 · 入队后请查看生成进度</span>
      <button type="button" class="btn xs" data-batch-close aria-expanded="true" aria-controls="pb-batch-items">收起回执</button></div>
    <div id="pb-batch-items">${submitted(retried)}${skippedRows(skipped)}</div>
  </section>`;
}

function complete(result, pid, eid) {
  if (result?.project_id !== pid || result.episode_id !== eid || result.capability !== 'video') return false;
  const { counts, retried, skipped } = result;
  if (!Array.isArray(retried) || !Array.isArray(skipped) || counts?.retried !== retried.length ||
      counts.skipped !== skipped.length || counts.shots !== retried.length + skipped.length) return false;
  const valid = value => Number.isSafeInteger(value) && value > 0;
  const original = row => valid(row?.shot_id) && valid(row.job_id);
  return retried.every(row => original(row) && valid(row.new_job_id) && row.job_id !== row.new_job_id)
    && skipped.every(row => original(row) && typeof row.reason === 'string' && row.reason.trim());
}

export function bindRetry(root, signal) {
  const btn = root.querySelector('#pb-retry-failed');
  const out = root.querySelector('.pb-batch');
  if (!btn && !out) return;
  const eid = store.currentEpisodeId;
  const pid = store.currentId;
  const state = receipt();
  const id = key(eid);
  const current = () => eid && key(store.currentEpisodeId) === id && receipt() === state
    && store.can('job:submit') && !store.switchingProject && !store.pendingEpisodeWrite;
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  out?.addEventListener('click', event => {
    const link = event.target.closest('button');
    if (!link || !current() || !out.isConnected) return;
    if (link.hasAttribute('data-batch-close')) {
      const items = out.querySelector('#pb-batch-items');
      items.hidden = !items.hidden;
      link.setAttribute('aria-expanded', String(!items.hidden));
      link.textContent = items.hidden ? '展开回执' : '收起回执';
    } else if (link.hasAttribute('data-batch-check')) {
      state.uncertain = false;
      refresh();
    } else if (link.hasAttribute('data-batch-queue') && store.can('job:read')) {
      gotoEntry({ module:'generate', project_id:pid, episode_id:eid, projectJobs:true,
        taskOrigin:'本集重投回执', productionTab:'tasks' });
    } else if (link.dataset.batchJob && store.can('job:read')) {
      gotoEntry({ module:'generate', project_id:pid, episode_id:eid, job_id:Number(link.dataset.batchJob),
        taskOrigin:'本集重投回执', productionTab:'tasks' });
    }
  }, { signal });
  if (out && state.focus) {
    delete state.focus;
    requestAnimationFrame(() => {
      if (!out.isConnected || !current()) return;
      out.focus({preventScroll:true});
      out.scrollIntoView({block:'start'});
    });
  }
  if (!btn) return;
  const pick = root.querySelector('#pb-episode');
  const active = () => !signal.aborted && btn.isConnected && current()
    && eid === Number(btn.dataset.episode) && (!pick || eid === Number(pick.value));
  btn.addEventListener('click', async () => {
    if (!active() || pending.has(id)) return;
    const n = Number(btn.dataset.count);
    const ok = await confirmDanger({ title:'重投卡住的镜头', danger:false, scope:btn,
      okText:'确认重投', body:`第 ${Number(btn.dataset.seq)} 集当前可重投 ${n} 镜，单次上限 50 镜。
      仅处理本集本机失败或已取消的视频作业，以提交时的最新状态为准。
      云端需逐笔确认计费，结果待核对的作业不会自动重投。` });
    if (!ok || !active() || pending.has(id)) return;
    pending.add(id);
    let result;
    try {
      await run('批量重投', async () => { result = await api.jobRetryBatch(eid); }, {btn, doing:'正在重投…'});
    } finally {
      pending.delete(id);
    }
    if (!current()) {
      // 用户可能已切集后又回来。新页面不能接收旧回执，需让它重新读取可重投数。
      if (key(store.currentEpisodeId) === id && root.querySelector('#pb-retry-failed[disabled]')) refresh();
      return;
    }
    const valid = complete(result, pid, eid);
    Object.assign(state, { episode:eid, result:valid ? result : null, uncertain:!valid, focus:true });
    if (root.querySelector('#pb-shot-tasks, #pb-retry-failed')) refresh();
  }, { signal });
}
