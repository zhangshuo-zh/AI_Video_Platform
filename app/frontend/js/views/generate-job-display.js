import { duration, escapeHtml } from '../util.js';
import { jobLabel, jobTone, publicStatus } from '../validation.js';

export function machineTime(ms) {
  const value = Number(ms || 0);
  return value >= 3_600_000 ? `${(value / 3_600_000).toFixed(2)} 小时` : duration(value);
}

// 日志"现在动没动"的事实：只有正文分不清慢慢写和早就卡住。
// 静默时长、字节数、更新时间都来自服务端 stat，界面不自己推算。
export function logMetaHtml(job, logs) {
  const bits = [];
  const silent = logs?.silent_seconds ?? job.log_silent_seconds;
  if (silent != null) bits.push(`距上次写入 ${duration(silent * 1000)}`);
  const size = logs?.size ?? job.log_size;
  if (size) bits.push(`${(size / 1024).toFixed(1)} KB`);
  if (logs?.mtime) bits.push(`更新于 ${String(logs.mtime).slice(5, 16)}`);
  if (job.running_seconds != null) bits.push(`已运行 ${duration(job.running_seconds * 1000)}`);
  const lease = job.lease_expired ? '<span class="chip red">租约已过期</span>' : '';
  if (!bits.length && !lease) return '';
  return `<p class="modal-meta log-meta">${bits.map(escapeHtml).join(' · ')} ${lease}</p>`;
}

export function timeText(value) {
  return value ? String(value).slice(5, 16) : '—';
}

export function statusChip(status, label, fine = false) {
  /* §12.3：列表显示六档（等待中／进行中／需要处理／已成功／已失败／已取消），
     细粒度原词留在 title 与抽屉详情里。后端状态语义一个字都没合并，
     只是不再让制作人员在六七个同义词之间自己找规律。
     `fine=true` 是详情那一处（抽屉头部与副标题），那里要的就是原词。 */
  const text = fine ? jobLabel(status, label) : publicStatus(status);
  return `<span data-job-status class="chip ${jobTone(status)}" title="${escapeHtml(jobLabel(status, label))}">`
    + `${escapeHtml(text)}</span>`;
}
