import { api } from '../api.js';
import { store } from '../store.js';
import { charCount, isAiTerminal } from './writing-shared.js';
import { formatMoney, confirmDanger, escapeHtml } from '../util.js';

const SUMMARY_POLL_MS = 800;
const SUMMARY_POLL_MAX = 90;

/**
 * 故事简介 AI 提炼：询价 →（云端）确认费用 → 提交作业 → 轮询结果并写入目标输入框。
 * 导入弹窗与编辑器简介条共用这一条链路，计价口径、确认文案与轮询上限只维护一份。
 */
async function runAiSummaryExtract({ btn, targetInput, getTitle, getContent }) {
  if (!btn || !targetInput) return;
  const content = String(getContent() || '');
  if (!content.trim()) {
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: '请先贴入或导入正文内容再提炼简介', kind: 'warn' },
    }));
    return;
  }
  const originalText = btn.textContent;
  btn.disabled = true;
  btn.textContent = '询价中…';
  try {
    const o = await api.projectSummaryOptions(store.currentId, charCount(content));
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
    btn.textContent = '提炼中…';
    const job = await api.projectSummarySubmit(store.currentId, {
      title: String(getTitle() || '').trim(),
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
    if (!job?.job_id) throw new Error('后端没有返回作业编号');
    for (let i = 0; i < SUMMARY_POLL_MAX; i += 1) {
      if (!targetInput.isConnected) return;
      await new Promise((resolve) => setTimeout(resolve, SUMMARY_POLL_MS));
      if (!targetInput.isConnected) return;
      const res = await api.projectSummaryJob(store.currentId, job.job_id);
      if (!targetInput.isConnected) return;
      if (res.ready) {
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
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: `故事简介提炼失败：${err.message || '未知错误'}`, kind: 'err' },
    }));
  } finally {
    btn.disabled = false;
    btn.textContent = originalText;
  }
}

export { runAiSummaryExtract };
