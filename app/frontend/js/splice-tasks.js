/** 多次打开工作台都从任务记录恢复。轮询只随当前页面存活。 */
import { api, get } from './api.js';
import { escapeHtml as esc } from './util.js';

const activeStates = new Set(['queued', 'starting', 'running', 'cancel_requested']);
const labels = { queued: '排队中，等待合成槽', starting: '正在启动', cancel_requested: '取消中',
  succeeded: '拼接完成', cancelled: '已取消', failed: '拼接失败' };

function progress(task) {
  if (task.status !== 'running') return labels[task.status] || task.status;
  if (task.progress >= 0.95) return '复核版本与签字';
  if (task.progress >= 0.8) return '逐帧比对新版';
  if (task.progress >= 0.6) return '校验原片和音轨';
  return task.progress >= 0.25 ? '拼接画面' : '检查原片与补拍片段';
}

export function bindSpliceTasks(host, shotId, signal, selectVersion) {
  if (!host) return;
  let timer, seq = 0;
  const active = () => host.isConnected && !signal.aborted;
  function paint(items) {
    const focus = host.contains(document.activeElement) ? document.activeElement : null;
    const focusedTask = focus?.closest('[data-splice-id]')?.dataset.spliceId;
    host.hidden = !items.length;
    const rows = items.map(t => {
      const { segment: s, status, job_id: id } = t;
      return `<div class="sr-row" data-splice-id="${id}">
        <strong>局部返工 #${id}</strong><span>原片 #${s.source_job_id} · 第 ${s.start_frame + 1}–${s.end_frame} 帧</span>
        <span role="status">${esc(progress(t))}</span>
        ${activeStates.has(status) ? `<progress max="1" value="${t.progress}" aria-label="处理阶段"></progress>
          <small>可以离开页面</small>${status !== 'cancel_requested' ? '<button class="btn xs" data-stop>取消</button>' : ''}`
          : status === 'succeeded' ? `<button class="btn sm" data-open>查看新版</button>`
          : `<span class="hint">${esc(t.error || '')}</span><button class="btn xs" data-retry>重试拼接</button>`}
      </div>`;
    });
    const n = Math.max(1, items.filter(t => activeStates.has(t.status)).length);
    const expanded = host.querySelector('details')?.open;
    host.innerHTML = rows.slice(0, n).join('') + (items.length > n
      ? `<details ${expanded ? 'open' : ''}><summary>其他拼接任务 · ${items.length - n}</summary>${rows.slice(n).join('')}</details>` : '');
    if (focusedTask) {
      const action = focus.hasAttribute('data-stop') ? '[data-stop]' :
        focus.hasAttribute('data-open') ? '[data-open]' : '[data-retry]';
      host.querySelector(`[data-splice-id="${focusedTask}"] ${action}`)?.focus({ preventScroll: true });
    } else if (focus?.matches('summary')) host.querySelector('summary')?.focus({ preventScroll: true });
  }
  async function refresh() {
    clearTimeout(timer);
    const own = ++seq;
    try {
      const { items } = await get(`/api/shots/${shotId}/segment-rework/tasks`, { signal });
      if (own !== seq || !active()) return;
      paint(items);
      if (items.some(t => activeStates.has(t.status))) timer = setTimeout(refresh, 1800);
    } catch (err) {
      if (active() && own === seq) error(err);
    }
  }
  function error(err) {
    host.hidden = false;
    host.innerHTML = `<span role="alert">${esc(err.message)}</span> <button class="btn xs" data-refresh>刷新拼接进度</button>`;
  }
  host.onclick = async e => {
    const btn = e.target.closest('button');
    if (!btn || btn.disabled) return;
    if (btn.hasAttribute('data-refresh')) return refresh();
    const id = Number(btn.closest('[data-splice-id]').dataset.spliceId);
    if (btn.hasAttribute('data-open')) return selectVersion(id);
    clearTimeout(timer);
    seq++;
    host.inert = true;
    try {
      if (btn.hasAttribute('data-stop')) await api.cancelJob(id);
      else await api.retryJob(id);
      if (active()) await refresh();
    } catch (err) { if (active()) error(err); }
    finally { host.inert = false; }
  };
  signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
  refresh();
  return refresh;
}
