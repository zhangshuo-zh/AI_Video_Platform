import { submitTextJob } from '../submission.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { charCount, isAiTerminal } from './writing-shared.js';
import { formatMoney, confirmDanger, escapeHtml } from '../util.js';

const SUMMARY_POLL_MS = 800;
const SUMMARY_POLL_MAX = 90;

const sessions = new WeakMap();

function cancelSummary(input) {
  const active = sessions.get(input);
  if (!active) return;
  sessions.delete(input);
  active.dispose();
}

function showSuggestion(input, summary) {
  const panel = document.createElement('aside');
  panel.className = 'brief-suggestion';
  panel.setAttribute('aria-label', 'AI 简介建议');
  panel.innerHTML = `<strong>保留了你的修改</strong><p></p>
    <div><button type="button" class="btn xs" data-dismiss>忽略</button>
    <button type="button" class="btn xs primary" data-apply>采用 AI 简介</button></div>`;
  panel.querySelector('p').textContent = summary;
  panel.querySelector('[data-dismiss]').onclick = () => panel.remove();
  panel.querySelector('[data-apply]').onclick = () => {
    input.value = summary;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    panel.remove();
    input.focus();
  };
  input.after(panel);
  return panel;
}

/**
 * 故事简介 AI 提炼：询价 →（云端）确认费用 → 提交作业 → 轮询结果并写入目标输入框。
 * 导入弹窗与编辑器简介条共用这一条链路，计价口径、确认文案与轮询上限只维护一份。
 */
async function runAiSummaryExtract({ btn, targetInput, getTitle, getContent }) {
  if (!btn || btn.disabled || !targetInput) return;
  const pid = store.currentId;
  const title = String(getTitle() || '').trim();
  const initial = targetInput.value;
  const content = String(getContent() || '');
  if (!content.trim()) {
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: '请先贴入或导入正文内容再提炼简介', kind: 'warn' },
    }));
    return;
  }
  const previous = sessions.get(targetInput);
  // 重试询价或提交时保留不确定的操作标识，关闭后再打开属于新操作。
  const owner = previous?.owner || {};
  cancelSummary(targetInput);
  const originalText = btn.textContent;
  let edited = false;
  let suggestion;
  const markEdited = () => { edited = true; };
  const release = () => {
    targetInput.removeEventListener('input', markEdited);
    btn.disabled = false;
    btn.textContent = originalText;
  };
  const session = { owner, dispose() { release(); suggestion?.remove(); } };
  sessions.set(targetInput, session);
  const active = () => sessions.get(targetInput) === session
    && targetInput.isConnected && store.currentId === pid;
  const sourceChanged = () => content !== String(getContent() || '')
    || title !== String(getTitle() || '').trim();
  targetInput.addEventListener('input', markEdited);
  btn.disabled = true;
  btn.textContent = '询价中…';
  try {
    const o = await api.projectSummaryOptions(pid, charCount(content));
    if (!active()) return;
    if (o.health_state !== 'ok') {
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `文本模型现在不可用：${o.health_detail || o.health_state}`, kind: 'err' },
      }));
      return;
    }
    const isLocal = o.execution_mode === 'local';
    if (!isLocal) {
      const costMicros = Math.round(Number(o.estimated_quantity || 0) * Number(o.unit_price_micros || 0));
      const costText = formatMoney(costMicros, o.currency);
      const modelName = `${o.provider || ''} · ${o.model || ''}`;
      const confirmed = await confirmDanger({
        title: 'AI 提炼故事简介',
        body: `将使用默认模型 <b>${escapeHtml(modelName)}</b> 提炼故事简介，`
          + `预估费用 <b>${escapeHtml(costText)}</b>，确认后按供应商计费提交。`,
        okText: '确认提炼',
      });
      if (!confirmed) return;
    }
    if (!active()) return;
    if (sourceChanged()) throw new Error('标题或正文已修改，请重新提炼');
    btn.textContent = '提炼中…';
    const job = await submitTextJob(owner, api.projectSummarySubmit, pid, {
      title,
      content,
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity,
        unit: o.unit,
        unit_price_micros: o.unit_price_micros,
        currency: o.currency,
        source: o.source,
      },
      user_confirmed_cloud: !isLocal,
    });
    for (let i = 0; i < SUMMARY_POLL_MAX; i += 1) {
      if (!active()) return;
      await new Promise((resolve) => setTimeout(resolve, SUMMARY_POLL_MS));
      if (!active()) return;
      const res = await api.projectSummaryJob(pid, job.job_id);
      if (!active()) return;
      if (res.ready) {
        if (edited || targetInput.value !== initial || sourceChanged()) {
          suggestion = showSuggestion(targetInput, res.summary || '');
          return;
        }
        targetInput.value = res.summary || '';
        targetInput.dispatchEvent(new Event('input', { bubbles: true }));
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '故事简介已提炼，可按需微调', kind: 'ok' },
        }));
        return;
      }
      if (res.error_message) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: res.error_message, kind: 'err' },
        }));
        return;
      }
      if (res.status && isAiTerminal(res.status)) {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: res.status_label || '故事简介提炼失败', kind: 'err' },
        }));
        return;
      }
    }
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: '故事简介提炼超时，请稍后重试', kind: 'err' },
    }));
  } catch (err) {
    if (!active()) return;
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: `故事简介提炼失败：${err.message || '未知错误'}`, kind: 'err' },
    }));
  } finally {
    if (sessions.get(targetInput) === session) release();
  }
}

export { runAiSummaryExtract, cancelSummary };
