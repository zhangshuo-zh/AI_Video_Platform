import { escapeHtml } from './util.js';
import { JOB_FINISHED_BAD } from './validation.js';

// 工作台按钮和生成中心筛选使用同一组键，数量、链末状态与归属由服务端给出。
const scopes = {
  failed: ['当前失败', '先看详情中的错误和处理建议。仅可批量重试本地失败作业，云端费用需要逐条确认。'],
  attention: ['结果待核对', '请先查供应商记录，确认结果和实际扣款。这里保留每一笔结果不明的原单。'],
  retrying: ['重试中', '展示正在排队或执行的最后一次尝试，请等待结果。'],
  recovered: ['重试成功', '每组展示最终成功的作业。打开详情可以追溯之前的失败记录。'],
  cancelled: ['重试已取消', '每组展示最终取消的作业。请确认是否仍需生成，再决定是否重试。'],
  history: ['历史失败记录', '这里按尝试次数列出已有后续作业的失败记录。请从详情查看最后一次尝试。'],
  unverified: ['重试关联待查', '重试记录关联不完整，请检查作业记录和日志，避免重复提交。'],
};

export function recoveryKey(status) {
  const key = status?.startsWith('recovery-') ? status.slice(9) : '';
  return Object.hasOwn(scopes, key) ? key : '';
}

export function recoveryOptions() {
  return Object.entries(scopes).map(([key, [label]]) => [`recovery-${key}`, label]);
}

export function recoveryHelp(status) {
  const key = recoveryKey(status);
  return key ? scopes[key][1] : '';
}

export function canRetry(job) {
  return !job.retry_count && job.superseded_by_job_id == null && job.status !== 'needs_attention'
    && (job.retryable ?? JOB_FINISHED_BAD.includes(job.status));
}

export function canBatchRetry(job) {
  return !!job.project_id && job.status === 'failed' && job.execution_mode === 'local' && canRetry(job);
}

function errors(items = []) {
  return items.map(e => `<span class="recovery-cause" title="${escapeHtml(e.error_code)}">${escapeHtml(e.label)} × ${e.n}</span>`).join('');
}

export function recoveryPanel(stats, canRead) {
  const recovery = stats?.recovery;
  const counts = recovery?.counts;
  if (!counts || !Object.values(counts).some(Boolean)) return '';
  const action = (key) => {
    const n = counts[key];
    if (!n) return '';
    const text = `${scopes[key][0]} <b>${n}</b>`;
    return canRead
      ? `<button class="btn sm" data-recovery="${key}" title="在生成中心查看">${text} →</button>`
      : `<span>${text}</span>`;
  };
  const current = counts.failed || counts.attention || counts.unverified;
  return `<section class="card mb-card job-recovery" aria-label="项目作业恢复">
    <div class="recovery-line">
      <b>项目作业</b>
      ${current ? '' : '<span class="chip green" data-recovery-clear>当前无失败或结果待核对</span>'}
      ${['attention', 'failed', 'unverified', 'retrying'].map(action).join('')}
      ${errors(recovery.current_errors)}
    </div>
    ${counts.attention ? '<p class="note flush">结果不明的原单仍需核对，重试成功也不会自动结清。</p>' : ''}
    ${counts.history ? `<details class="recovery-history">
      <summary>历史失败 ${counts.history} 次 · 重试成功 ${counts.recovered} 组 · 已取消 ${counts.cancelled} 组</summary>
      <div class="recovery-line">${['recovered', 'cancelled', 'history'].map(action).join('')}</div>
      <p class="note flush">每次失败都保留记录。同一组重试只看最终结果，仍失败或进行中的作业列在上方。</p>
    </details>` : ''}
  </section>`;
}

export function recoveryTrail(job) {
  const chain = job.retry_chain || [];
  const latest = chain.at(-1);
  if (!latest || chain.length < 2) {
    return job.superseded_by_job_id ? '<p class="bar warn">后续作业关联待查，请先核实记录。</p>' : '';
  }
  const step = item => `<button class="btn xs" data-attempt="${item.id}"${item.id === job.id
    ? ' disabled aria-current="step"' : ''}>#${item.id} · ${escapeHtml(item.status_label)}</button>`;
  return `<section class="job-attempts" aria-label="重试记录">
    <div class="recovery-line"><b>最后一次尝试</b>${step(latest)}</div>
    <details><summary>查看全部 ${chain.length} 次尝试</summary>
      <div class="recovery-line">${chain.map(step).join('')}</div>
    </details>
  </section>`;
}
