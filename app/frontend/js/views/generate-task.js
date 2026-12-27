/** 生成中心只展示服务端观测。阶段百分比、累计帧数、未知进度分别处理。 */
import { elapsed, escapeHtml as esc, agoText } from '../util.js';
import { progressText } from '../job-alerts.js';
import { logMetaHtml } from './generate-job-display.js';

const stages = new Set(['inference','download','task']);
export function stageReadout(signal) {
  const bar = stages.has(signal?.phase) && Number.isFinite(signal.value)
    && signal.value >= 0 && signal.value <= 100;
  return `<span class="task-stage${signal?.state === 'stale' ? ' stale' : ''}">
    <span>${esc(progressText(signal))}</span>
    ${bar ? `<span class="task-meter" aria-hidden="true"><i style="width:${signal.value}%"></i></span>` : ''}</span>`;
}

export function rowReadout(job, live) {
  const id = job.id;
  if (job.status === 'failed') {
    const label = job.error_label || job.error_code || '查看原因';
    return `<button type="button" class="task-reason" data-reason="${id}"
      aria-label="查看作业 #${id} 失败原因" title="${esc(label)}">${esc(label)}</button>`;
  }
  if (job.status === 'needs_attention') return '<span class="t-desc">结果待核对</span>';
  if (job.status === 'queued') return '';
  if (!['running','starting','cancel_requested'].includes(job.status)) return '';
  const note = job.status === 'cancel_requested' ? '取消中' : job.status === 'starting' ? '启动中' : '';
  return `<button type="button" class="task-log-link" data-open-log="${id}"
    aria-label="查看作业 #${id} 的日志 · ${esc(progressText(live?.progress_signal))}" title="查看执行日志">
    ${note ? `<span>${note}</span>` : ''}${stageReadout(live?.progress_signal)}</button>`;
}

export function taskBanner(job, worker, diag) {
  const live = worker?.running_jobs?.find(row => row.id === job.id);
  let title, body, meter = '';
  if (job.status === 'queued') {
    title = '等待领取';
    body = !worker ? '暂时无法获取执行器状态。' : !worker.online ? 'Worker 未接入，任务仍在队列中。'
      : worker.concurrency?.effective?.global === 0 ? '全机暂停领取新作业。'
      : `全机 ${worker.queue.running} 条运行，${worker.queue.queued} 条等待。领取顺序取决于任务类型和并发限制。`;
  } else if (['starting','running','cancel_requested'].includes(job.status)) {
    title = job.status === 'cancel_requested' ? '正在取消，等待执行器确认'
      : job.status === 'starting' ? '正在启动' : '执行进度';
    const signal = live?.progress_signal;
    const age = signal?.idle_seconds;
    const time = live?.started_seconds ?? job.running_seconds;
    const parts = [time != null ? '已运行 ' + elapsed(time) : '', age != null ? '阶段读数更新于 ' + agoText(age) : ''];
    meter = stageReadout(signal);
    body = parts.filter(Boolean).join(' · ') || '暂无阶段时间记录';
    if (signal?.state === 'stale') body += '，请查看日志确认是否仍在推进。';
  } else if (job.status === 'needs_attention') {
    title = '先核对原单';
    body = '请核实供应商回执与实际扣费，避免重复提交。';
  } else if (job.status === 'failed' || job.status === 'cancelled') {
    if (job.retry_count || job.superseded_by_job_id) {
      title = '已有后续作业';
      body = '查看重试记录中的最后一次尝试。';
    } else {
      title = job.status === 'failed' ? '重试前请确认' : '作业已取消';
      body = job.retryable === false && job.retry_hint ? job.retry_hint
        : job.execution_mode === 'cloud' ? '云端重试可能再次计费，请先核对原单。'
        : diag?.diagnosis?.action || '重试会新建作业并保留本次记录。';
    }
  } else return '';
  return `<section class="task-banner" data-task-state="${esc(job.status)}">
    <strong>${esc(title)}</strong>${meter}<p>${esc(body)}</p></section>`;
}

const areas = { summary:'概况', log:'日志', facts:'信息', cost:'费用', params:'参数', outputs:'产物' };
export const taskNav = `<nav class="task-nav" aria-label="作业详情分区" hidden>${Object.entries(areas).map(([key,text]) =>
  `<button type="button" data-task-jump="${key}">${text}</button>`).join('')}</nav>`;

// 日志节点独立于其余信息。停止跟随时保留正在阅读的内容，继续跟随才换到最新尾段。
function createLog(host, reload) {
  host.innerHTML = `<div class="task-log-head"><h3 class="drawer-h">执行日志</h3>
    <button type="button" class="btn xs" data-follow aria-pressed="true">跟随最新</button>
    <button type="button" class="btn xs" data-log-refresh>刷新日志</button></div>
    <div data-log-meta></div><p role="status" data-log-note hidden></p>
    <pre class="code-block log-block" tabindex="0" aria-label="执行日志尾段"></pre>`;
  const pre = host.querySelector('pre');
  const follow = host.querySelector('[data-follow]');
  const note = host.querySelector('[data-log-note]');
  const refresh = host.querySelector('[data-log-refresh]');
  const meta = host.querySelector('[data-log-meta]');
  let latest = '', reading = '', following = true, failed = false;

  function sync() {
    follow.setAttribute('aria-pressed', String(following));
    follow.textContent = following ? '跟随最新' : '回到最新';
    refresh.textContent = failed ? '重读日志' : '刷新日志';
    if (following && latest !== reading) {
      reading = latest;
      if (reading) {
        pre.hidden = false;
        pre.textContent = reading;
        pre.scrollTop = pre.scrollHeight;
      }
    }
    note.textContent = failed ? '日志读取失败。' + (reading ? '保留上次内容，可重读日志。' : '请重读日志。')
      : following ? '' : latest !== reading ? '有新日志，回到最新即可查看。' : '已暂停跟随。';
    note.hidden = !note.textContent;
    pre.hidden = failed && !reading;
    if (!reading) pre.textContent = failed ? '' : '还没有日志。';
    follow.hidden = !reading && following;
  }
  pre.addEventListener('scroll', () => {
    if (following && pre.scrollHeight - pre.clientHeight - pre.scrollTop > 4) {
      following = false;
      sync();
    }
  });
  follow.addEventListener('click', () => {
    following = !following;
    sync();
    if (following) pre.scrollTop = pre.scrollHeight;
  });
  refresh.addEventListener('click', reload);
  // 旋转或调整窗口会让原来一行的日志重新换行。
  const observer = new ResizeObserver(() => {
    if (following) pre.scrollTop = pre.scrollHeight;
  });
  observer.observe(pre);
  function update(job,logs) {
    failed = !logs || typeof logs.text !== 'string';
    if (!failed) {
      latest = logs.text;
      meta.innerHTML = logMetaHtml(job,logs);
    } else meta.replaceChildren();
    sync();
  }
  return { update, stop:() => observer.disconnect() };
}

export function bindTaskSections(drawer, reload, paintPart) {
  const body = drawer.querySelector('.drawer-body');
  const nav = drawer.querySelector('.task-nav');
  let log, jumpTop;
  const previous = new WeakMap();
  const byKey = key => body.querySelector(`[data-task-area="${key}"]`);
  const mark = selected => {
    for (const button of nav.children) {
      if (button.dataset.taskJump === selected) button.setAttribute('aria-current','location');
      else button.removeAttribute('aria-current');
    }
  };
  function jump(key) {
    const area = byKey(key);
    if (!area) return;
    body.scrollTop += area.getBoundingClientRect().top - body.getBoundingClientRect().top - 12;
    // 最后几个分区可能无法滚到顶部。保留刚选中的位置，直到用户继续滚动。
    jumpTop = body.scrollTop;
    area.focus({ preventScroll:true });
    mark(key);
  }
  nav.addEventListener('click', e => {
    if (e.target.dataset.taskJump) jump(e.target.dataset.taskJump);
  });
  body.addEventListener('scroll', () => {
    if (nav.hidden || body.scrollTop === jumpTop) return;
    jumpTop = undefined;
    const y = body.getBoundingClientRect().top + 28;
    const current = [...body.children].filter(el => el.getBoundingClientRect().top <= y).at(-1);
    mark(current?.dataset.taskArea || 'summary');
  });
  return {
    jump,
    reset() { nav.hidden = true; log?.stop(); log = null; jumpTop = undefined; },
    paint(job, parts, logs) {
      if (!log) {
        body.innerHTML = Object.keys(areas).map(key =>
          `<section tabindex="-1" data-task-area="${key}"></section>`).join('');
        log = createLog(byKey('log'), reload);
        nav.hidden = false;
        mark('summary');
      }
      const scroll = body.scrollTop;
      const edge = body.getBoundingClientRect().top + 24;
      const anchor = [...body.children].find(el => el.getBoundingClientRect().bottom > edge);
      const relative = anchor && anchor.getBoundingClientRect().top;
      const focus = body.contains(document.activeElement) ? document.activeElement.id : '';
      for (const [key, html] of Object.entries(parts)) {
        const el = byKey(key);
        // 保留视频、日志、文本选择和展开状态。操作区每轮按最新权限与作业状态更新。
        if (typeof html === 'function') paintPart(el,html);
        else if (previous.get(el) !== html) {
          paintPart(el,() => html);
          previous.set(el,html);
        }
      }
      log.update(job,logs);
      body.scrollTop = anchor && scroll > 0 ? scroll + anchor.getBoundingClientRect().top - relative : scroll;
      if (focus && document.activeElement === document.body) {
        const target = document.getElementById(focus);
        if (target && body.contains(target)) target.focus({ preventScroll:true });
      }
    },
  };
}
