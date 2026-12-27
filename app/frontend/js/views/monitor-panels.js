/** 展示已授权的全机汇总与可见项目明细。没有调用探测、执行或重试操作的入口。 */
import { escapeHtml as esc, agoText, elapsed } from '../util.js';
import { amountText } from '../job-money.js';
import { workerAlerts, progressText } from '../job-alerts.js';
import { hostGroup, hostLabel } from '../workspace/model-selection.js';
import { CAPS } from '../enums.js';
import { jobLabel } from '../validation.js';

const resources = { ...CAPS, audio:'音频', compose:'合成' };
const number = n => Number.isFinite(n) ? n.toLocaleString('zh-CN') : '—';
const money = (micros, currency) => esc(amountText(micros, currency));
const line = (name, text) => `<div class="run-line"><span>${name}</span><b>${text}</b></div>`;
const jobLink = id => `<button class="run-link" type="button" data-run-link="job" data-job="${Number(id)}">#${Number(id)}</button>`;

export function overview(w, permissions, error = false) {
  const q = w?.queue;
  const limit = w?.concurrency?.effective?.global;
  const critical = w?.alerts.some(a => a.level === 'bad');
  const count = w?.alerts.length;
  const paused = limit === 0;
  const title = !w ? error ? '队列状态未知' : '读取队列中'
    : !w.online ? 'Worker 离线' : paused ? '已暂停领取'
    : critical ? '队列异常' : count ? '队列需关注' : q.running ? '任务执行中' : q.queued ? '等待领取' : '队列空闲';
  const tint = !w ? 'idle' : critical ? 'bad' : !w.online || paused || count ? 'warn' : 'ok';
  const info = !w ? '等待更新' : !w.online ? q.queued ? '有任务等待接入' : '暂无在线执行器'
    : `${number(w.live_count)} 个在线 Worker`;
  function tile(label, value, key, target) {
    const go = target && w && (target === 'alerts' || permissions.readJobs);
    const body = `<span>${label}</span><strong>${value}</strong>`;
    return go ? `<button type="button" data-run-link="${target}" data-total="${key}">${body}</button>`
      : `<div data-total="${key}">${body}</div>`;
  }
  return `<div class="run-summary" data-state="${tint}">
    <div class="run-state"><span class="run-beacon"><svg width="26" height="26" aria-hidden="true"><use href="#ic-sub-pulse"/></svg></span>
      <div><strong>${title}</strong><span>${info}</span><time data-read-time="workers"></time></div></div>
    ${tile('运行中',number(q?.running),'running','running')}
    ${tile('排队中',number(q?.queued),'queued','queued')}
    ${tile('最长等待',q?.queued ? elapsed(w.oldest_queued_seconds) : '—','wait')}
    ${tile('并发上限',number(limit),'limit')}
    ${tile('队列告警',number(count),'alerts','alerts')}
  </div>`;
}

export function alerts(w, permissions) {
  const sorted = [...w.alerts].sort((a,b) => Number(b.level==='bad') - Number(a.level==='bad'));
  const rows = workerAlerts(sorted, { ...permissions, inMonitor:true, jobDetail:true });
  if (rows.length) {
    const more = rows.length > 2 ? `<details data-fold="more-alerts"><summary>另有 ${rows.length - 2} 条告警</summary>
      <ul class="run-alerts run-scroll">${rows.slice(2).join('')}</ul></details>` : '';
    return `<ul class="run-alerts">${rows.slice(0,2).join('')}</ul>${more}`;
  }
  if (!w.online) return '<p class="run-caution">Worker 尚未接入，新作业将留在队列中。</p>';
  if (w.concurrency?.effective?.global === 0) return '<p class="run-caution">并发上限为 0，暂不领取新作业。</p>';
  return '<p class="run-clear">当前没有队列告警</p>';
}

export function workers(w, permissions) {
  const limits = w.concurrency?.effective?.per || {};
  const rows = Object.entries(w.queue.by_resource || {}).map(([key,row]) => {
    const limit = limits[key];
    const filled = limit > 0 ? Math.min(100,100*row.running/limit) : 0;
    const waiting = row.queued > 0;
    return `<div class="run-lane" data-lane="${esc(key)}">
      <span>${esc(resources[key] || key)}</span>
      <div class="run-track" aria-hidden="true"><i style="width:${filled}%"></i></div>
      <span><b>${number(row.running)}</b> / ${number(limit)}</span>
      <b class="${waiting ? 'run-wait' : ''}">${number(row.queued)}</b></div>`;
  }).join('');
  const live = w.workers.filter(node => node.online);
  const details = live.map(node => `<div class="run-item"><div>${esc(node.worker_id)}${node.pid ? ' · PID ' + esc(node.pid) : ''}</div>
    <span>心跳 ${agoText(node.age_seconds)}</span>
    ${permissions.readJobs && node.current_job_id ? jobLink(node.current_job_id) : ''}</div>`).join('');
  const jobs = permissions.readJobs ? w.running_jobs.map(job => `<div class="run-item">
    <div>${jobLink(job.id)}　${esc(CAPS[job.capability] || job.capability)} · ${esc(job.model)}</div>
    <span>${esc(jobLabel(job.status))} · ${elapsed(job.started_seconds)} · ${esc(progressText(job.progress_signal))}</span></div>`).join('') : '';
  return `<div class="run-lane run-cols"><span>类型</span><span>运行 / 上限</span><span>等待</span></div>
    ${rows || '<p>暂未取得分类统计</p>'}
    ${jobs || details ? `<details data-fold="workers"><summary>${permissions.readJobs ? '进程与可见任务' : '在线进程'}</summary>
      <div class="run-scroll">${jobs}${details}</div></details>` : '<p class="run-secondary">暂无在线进程明细</p>'}`;
}

export function accounting(cost) {
  const charges = cost.currencies.map(c => {
    const parts = c.by_capability.map(part => line(`${esc(part.capability_label)} · ${number(part.jobs)} 笔`,
      money(part.total_micros, c.currency))).join('');
    return `<details class="run-currency" data-fold="${esc(c.currency)}"><summary>
      <span>${esc(c.currency)}</span> <strong>${money(c.total_micros, c.currency)}</strong></summary>
      ${line('费用已确认', number(c.known) + ' 笔')}${line('已计价待对账', number(c.pending) + ' 笔')}
      ${parts}</details>`;
  }).join('');
  return `<p class="run-secondary">可见项目累计 · 已计价金额含待对账项</p>
    ${charges || '<p class="run-empty">暂无已计价费用</p>'}
    <div class="run-bills">
      ${line('待对账',number(cost.pending_cloud))}${line('未定价',number(cost.unpriced_jobs))}${line('结果待核对',number(cost.result_attention))}
    </div>
    <p class="run-secondary">本地 ${number(cost.local.jobs)} 项 · 累计用时 ${elapsed(cost.local.elapsed_ms == null ? null : cost.local.elapsed_ms / 1000)}</p>`;
}

const probeText = state => ({ ok:'通过', missing:'失败', down:'失败', error:'失败' })[state] || '未知';

export function engines({ items }, allowLink=false) {
  const cloud = items.filter(row => hostGroup(row) === 'cloud');
  const failed = row => !row.probe_unsupported && probeText(row.health_state) === '失败';
  const rows = cloud.sort((a,b) => Number(failed(b)) - Number(failed(a))).map(row => {
    const hardware = [hostLabel(row), row.gpu_name || row.engine_code, row.vram_gb ? row.vram_gb + ' GB' : ''].filter(Boolean).join(' · ');
    const state = row.probe_unsupported ? '暂不支持探测' : failed(row) ? '连接失败'
      : row.health_state === 'ok' ? '连接通过' : row.last_probe_at ? '待复查' : '未检查';
    const last = row.last_probe_at ? `上次${probeText(row.last_probe_state)} · ${agoText(row.last_probe_age_seconds)}` : '暂无历史记录';
    return `<div class="run-instance" data-instance="${Number(row.id)}">
      <div class="run-line"><b>${esc(row.display_name || row.engine_code)}</b>
        <span data-probe="${failed(row) ? 'bad' : state==='连接通过' ? 'ok' : 'idle'}">${state}</span></div>
      <div class="run-line run-secondary"><span>${esc(hardware)}</span>
        ${allowLink ? `<button type="button" class="run-link" data-mh-instance="${Number(row.id)}">管理实例 #${Number(row.id)}</button>` : ''}</div>
      <div class="run-line run-secondary"><span title="${esc(row.last_probe_at || '')}">${last}</span>
      ${row.hourly_price_micros != null ? `<span>标价 ${money(row.hourly_price_micros,row.currency)}/时</span>` : ''}</div>
    </div>`;
  }).join('');
  const errors = cloud.filter(failed).length;
  return `<p class="run-secondary">已启用 ${cloud.length} 个${errors ? ` · ${errors} 个连接失败` : ''} · 仅读取缓存</p>
    ${rows ? `<div class="run-scroll">${rows}</div>` : '<p class="run-empty">暂无启用的云端实例</p>'}`;
}

export function failures({ items }) {
  if (!items.length) return '<p class="run-secondary">可见项目暂无失败记录</p>';
  const rows = items.map(j => {
    const reason = j.error_label || j.error_code || '失败';
    const model = j.model_code || j.provider_code;
    return `<div class="run-failure">${jobLink(j.id)}
      <span title="${esc([model,reason].filter(Boolean).join(' · '))}">${esc(j.capability_label || j.capability)} · ${esc(reason)}</span>
      <time title="${esc(j.finished_at || '')}">${esc(j.finished_at?.slice(5,16) || '—')}</time></div>`;
  });
  return rows.slice(0,2).join('') + (items.length > 2 ? `<details data-fold="older">
    <summary>再看 ${items.length - 2} 条失败记录</summary>${rows.slice(2).join('')}</details>` : '');
}
