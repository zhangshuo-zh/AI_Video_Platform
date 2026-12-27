/** 顶栏和试点工作区共用的按需队列。关窗、切页、会话过期即取消读取。 */
import { api } from './api.js';
import { store } from './store.js';
import { escapeHtml, setInert } from './util.js';
import { CAPS } from './enums.js';
import { jobLabel, jobTone } from './validation.js';

export function setupRightQueueDock({ isReady, onNavigate }) {
  const edge = document.getElementById('queue-toggle');
  const dock = document.getElementById('right-dock');
  const listEl = document.getElementById('rd-list');
  const goBtn = document.getElementById('rd-go-gen');
  const tabsEl = document.getElementById('rd-tabs');
  const statsEl = document.getElementById('rd-stats');
  let activeTab = 'jobs';
  let trigger, timer, reading;

  // 刷新只替换变化的内容，按作业或进程编号保留键盘焦点。
  const FOCUS_ATTRS = ['data-job-id', 'data-proc-id'];
  const lastHtml = new WeakMap();
  const focusKeyOf = (el) => {
    const host = el?.closest?.(FOCUS_ATTRS.map((a) => `[${a}]`).join(','));
    if (!host) return null;
    const name = FOCUS_ATTRS.find((a) => host.hasAttribute(a));
    return name ? { name, value: host.getAttribute(name) } : null;
  };
  const setHtml = (el, html) => {
    if (lastHtml.get(el) === html) return;
    lastHtml.set(el, html);
    const keep = el.contains(document.activeElement) ? focusKeyOf(document.activeElement) : null;
    el.innerHTML = html;
    if (!keep) return;
    const next = [...el.querySelectorAll(`[${keep.name}]`)]
      .find((x) => x.getAttribute(keep.name) === keep.value);
    // 那一项没了：焦点落到面板本身（tabindex=-1），
    // 至少别甩回 body 让人从头 Tab。
    (next || dock).focus({ preventScroll: true });
  };

  const renderJobs = (items) => {
    if (!items || !items.length) {
      setHtml(listEl, '<div class="rd-empty">暂无最近作业记录</div>');
      return;
    }
    setHtml(listEl, items.map((j) => {
      const stLabel = jobLabel(j.status, j.status_label) || '未知';
      const stTone = jobTone(j.status);
      const capLabel = CAPS[j.capability] || j.capability || '任务';
      const prompt = (j.prompt_snapshot || '').trim() || `#${j.id} · ${j.model_code || '默认模型'}`;
      return `<button type="button" class="rd-item" data-job-id="${j.id}">`
        + `<div class="rd-item-top">`
        + `<span class="chip ${stTone}">${escapeHtml(stLabel)}</span>`
        + `<span class="rd-cap">${escapeHtml(capLabel)} · #${j.id}</span>`
        + `</div>`
        + `<div class="rd-prompt">${escapeHtml(prompt)}</div>`
        + `</button>`;
    }).join(''));
  };

  const renderProcesses = (w) => {
    if (activeTab !== 'procs') return;
    if (!w) {
      setHtml(listEl, `<div class="rd-empty">${escapeHtml(store.workerError || '暂未获取到进程状态')}</div>`);
      return;
    }
    const workers = Array.isArray(w.workers) ? w.workers : [];
    const liveList = workers.filter((x) => x.online);
    const liveCount = Number(w.live_count ?? liveList.length);
    const histCount = Number(w.history_count || 0);
    const alerts = Array.isArray(w.alerts) ? w.alerts : [];
    {
      const pills = [`<span class="chip ${liveCount > 0 ? 'green' : 'red'}">在线 ${liveCount}</span>`];
      if (histCount > 0) pills.push(`<span class="chip">离线记录 ${histCount}</span>`);
      if (alerts.length > 0) pills.push(`<span class="chip red">告警 ${alerts.length}</span>`);
      statsEl.innerHTML = pills.join('');
    }
    const blocks = [];
    alerts.slice(0, 2).forEach((al) => {
      const msg = al.text || al.message || al.title || al.code || '队列状态告警';
      blocks.push(`<div class="rd-alert">${escapeHtml(msg)}</div>`);
    });
    if (!liveList.length) {
      blocks.push('<div class="rd-empty">暂无在线 Worker 进程（排队作业不会自动执行）</div>');
    } else {
      liveList.forEach((node) => {
        const pidTxt = node.pid ? `PID ${node.pid}` : (node.worker_id || 'Worker');
        const busyJob = node.current_job_id;
        const badgeCls = busyJob ? 'blue' : 'green';
        const badgeTxt = busyJob ? `运行 #${busyJob}` : '待命中';
        const ageTxt = node.age_seconds != null ? `心跳 ${node.age_seconds}s 前` : '在线';
        const widTxt = node.worker_id && node.pid ? `${node.worker_id} · ${ageTxt}` : ageTxt;
        blocks.push(
          `<button type="button" class="rd-item" data-proc-id="${escapeHtml(node.worker_id || '')}">`
          + `<div class="rd-item-top">`
          + `<span class="chip ${badgeCls}">${escapeHtml(badgeTxt)}</span>`
          + `<span class="rd-cap">${escapeHtml(pidTxt)}</span>`
          + `</div>`
          + `<div class="rd-prompt">${escapeHtml(widTxt)}</div>`
          + `</button>`,
        );
      });
    }
    setHtml(listEl, blocks.join(''));
  };

  function syncWorker() {
    if (dock.hidden || !isReady()) return;
    const w = store.confirmedWorker;
    if (!w?.queue) {
      statsEl.textContent = '状态暂不可用，稍后自动重试';
      renderProcesses(null);
    } else if (activeTab === 'procs') renderProcesses(w);
    else statsEl.textContent = `运行 ${w.queue.running} · 排队 ${w.queue.queued}　最近 6 条作业`;
  }

  async function refresh() {
    if (dock.hidden || !isReady() || document.hidden || reading) return;
    const controller = new AbortController();
    reading = controller;
    const { signal } = controller;
    const worker = store.loadWorker({ signal, maxAge: 1500 });
    try {
      if (activeTab === 'jobs') {
        if (store.can('job:read')) {
          const { items } = await api.jobs({ limit: 6 }, { signal });
          if (!signal.aborted && isReady()) renderJobs(items);
        } else setHtml(listEl, '<div class="rd-empty">当前账号无作业读取权限</div>');
      }
    } catch (err) {
      if (!signal.aborted) setHtml(listEl, `<div class="rd-empty">读取队列失败，稍后重试。 ${escapeHtml(err.message)}</div>`);
    } finally {
      await worker;
      if (reading === controller) reading = null;
    }
  }

  function stopRead() {
    reading?.abort();
    reading = null;
  }
  function select(tab) {
    stopRead();
    activeTab = tab;
    for (const button of tabsEl.querySelectorAll('button')) {
      const selected = button.dataset.rdTab === tab;
      button.classList.toggle('on', selected);
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
    }
    goBtn.hidden = !store.can('job:read') || tab !== 'jobs';
    statsEl.textContent = '';
    setHtml(listEl, '<div class="rd-empty">正在读取…</div>');
    refresh();
  }
  const visibility = () => {
    if (document.hidden) return stopRead();
    refresh();
  };
  function close(restore = true) {
    if (dock.hidden) return;
    const returnFocus = restore && dock.contains(document.activeElement);
    stopRead();
    clearInterval(timer);
    window.removeEventListener('app:worker', syncWorker);
    document.removeEventListener('visibilitychange', visibility);
    dock.hidden = true;
    dock.classList.remove('open');
    setInert(dock, 'right-dock', true);
    trigger.setAttribute('aria-expanded', 'false');
    setHtml(listEl, '');
    statsEl.textContent = '';
    if (returnFocus) (trigger.isConnected ? trigger : edge).focus({ preventScroll: true });
    trigger = null;
  }
  function toggle(button) {
    if (!isReady()) return;
    if (!dock.hidden) {
      const same = button === trigger;
      close();
      if (same) return;
    }
    trigger = button;
    trigger.setAttribute('aria-expanded', 'true');
    dock.hidden = false;
    dock.classList.add('open');
    setInert(dock, 'right-dock', false);
    window.addEventListener('app:worker', syncWorker);
    select('jobs');
    tabsEl.querySelector('.on').focus({ preventScroll: true });
    timer = setInterval(() => {
      if (document.hidden) return;
      refresh();
    }, 3000);
    document.addEventListener('visibilitychange', visibility);
  }
  setInert(dock, 'right-dock', true);
  edge.addEventListener('click', () => toggle(edge));
  document.addEventListener('click', e => {
    const button = e.target.closest?.('[data-workspace] [data-queue]');
    if (button) toggle(button);
  });
  document.addEventListener('workspace:leave', e => {
    if (e.target === trigger) close(false);
  });
  document.addEventListener('pointerdown', e => {
    if (trigger && !dock.contains(e.target) && !trigger.contains(e.target)) close(false);
  }, { passive: true });
  document.addEventListener('focusin', e => {
    if (trigger && !dock.contains(e.target) && !trigger.contains(e.target)) close(false);
  });
  window.addEventListener('app:unauthorized', () => close(false));
  window.addEventListener('hashchange', () => close(false));
  dock.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.stopPropagation(); close(); return; }
    if (!e.target.matches('[data-rd-tab]') || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    const next = tabsEl.querySelector(':not(.on)[data-rd-tab]');
    next.focus();
    next.click();
  });
  dock.addEventListener('click', e => {
    const button = e.target.closest('button');
    if (!button) return;
    if (button.dataset.rdTab) {
      if (button.dataset.rdTab !== activeTab) select(button.dataset.rdTab);
      return;
    }
    const jobs = button === goBtn || button.hasAttribute('data-job-id');
    close();
    if (button.id === 'rd-close') return;
    if (jobs && store.can('job:read')) {
      onNavigate({ module: 'generate', sub: 0, job_id: Number(button.dataset.jobId) || undefined });
    } else onNavigate({ module: 'monitor' });
  });
}
