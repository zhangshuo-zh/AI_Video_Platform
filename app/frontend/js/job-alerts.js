/** 各入口只解释服务端已经判定的告警，不推算阈值，也不执行任务。 */
import { escapeHtml } from './util.js';
import { alertLabel } from './validation.js';

export const RUNNING_STATUS = 'starting,running,cancel_requested';
const statuses = new Map([
  ['queue_stalled', ['queued', '查看等待队列']],
  ['lease_expired', [RUNNING_STATUS, '查看进行中作业']],
  ['needs_attention', ['needs_attention', '核对原单']],
]);

function actionFor(a, { readJobs, monitor, inMonitor, monitorTarget, jobDetail, waiting }) {
  if (a.code === 'worker_offline' || a.code?.startsWith('concurrency_')) {
    if (!monitor) return '';
    const process = a.code === 'worker_offline';
    const target = process ? 'mc-process-card' : 'mc-concurrency-card';
    const label = process ? (waiting != null ? '查看执行器进程' : '查看 Worker 进程') : '查看并发设置';
    return `<button type="button" class="btn xs" data-monitor-target="${target}">${inMonitor || monitorTarget ? label : '打开平台监控'}</button>`;
  }
  if (!readJobs) return '';
  if (['log_silent', 'run_timeout', 'progress_stalled', 'engine_queue_impact'].includes(a.code)) {
    const id = Number(a.job_id);
    if (!Number.isSafeInteger(id) || id <= 0) return '';
    if (jobDetail && a.code === 'engine_queue_impact') return `<button type="button" class="btn xs" data-goto-job="${id}">查看作业 #${id}</button>`;
    const log = a.code !== 'engine_queue_impact';
    return `<button type="button" class="btn xs" data-goto-job="${id}"${log ? ' data-show-log' : ''}>${log ? `查看 #${id} 日志` : `查看等待作业 #${id}`}</button>`;
  }
  const entry = statuses.get(a.code);
  if (!entry) return '';
  return `<button type="button" class="btn xs" data-job-status="${entry[0]}">${entry[1]}</button>`;
}

const phases = new Map([['encode', '编码'], ['inference', '推理'], ['download', '下载'], ['task', '任务']]);

export function progressText(signal) {
  const name = phases.get(signal?.phase);
  if (!name || !Number.isFinite(signal.value)) return '进度未知';
  const count = signal.phase === 'encode' ? `${signal.value} 帧` : `${signal.value}%`;
  return `${name} ${count}${signal.state === 'stale' ? ' · 进度待检查' : ''}`;
}

export function workerAlerts(items = [], permissions) {
  const seen = new Set();
  const result = [];
  for (const a of items) {
    if (!a?.code || (a.job_id != null && !permissions.readJobs)) continue;
    const resource = a.engine_instance_id != null ? `engine-${a.engine_instance_id}` : (a.job_id ?? '');
    const key = `${a.code}-${a.project_id ?? ''}-${resource}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const bad = a.level === 'bad';
    const scope = a.job_id == null ? '全机 · ' : '';
    const hint = a.code === 'log_silent' ? ' 暂无新日志不代表作业已停止。' : '';
    // 首页和生成中心说明排队影响。启动命令和进程诊断仍由监控页展示。
    const offline = a.code === 'worker_offline' && Number.isSafeInteger(permissions.waiting);
    const label = offline ? '执行器离线' : alertLabel(a.code);
    const message = !offline ? a.text : permissions.waiting === 0
      ? '执行器恢复前，新作业会先排队。' : `${permissions.waiting} 条作业正在排队，无需重复提交。`;
    const content = `<span class="chip ${bad ? 'red' : 'amber'}">${scope}${escapeHtml(label)}</span>
      <span>${escapeHtml(message || '')}${hint}</span>${actionFor(a, permissions)}`;
    const tag = permissions.inMonitor ? 'li' : 'div';
    const cls = permissions.inMonitor ? 'mc-alert-item' : 'gen-alert ' + (bad ? 'bad' : 'warn');
    result.push(`<${tag} class="${cls}" data-alert-key="${escapeHtml(key)}">${content}</${tag}>`);
  }
  return result;
}

// 只传递本次进入监控要看的位置，不把筛选、作业号或项目资料写入 URL 和本机存储。
let monitorTarget = null;
export function markMonitorTarget(id, userId) { monitorTarget = { id, userId }; }
export function takeMonitorTarget(userId) {
  const target = monitorTarget;
  monitorTarget = null;
  return target?.userId === userId ? target?.id : null;
}
