import { estimateMicros } from '../model-submission.js';
import { requestKey } from '../request-key.js';
import { api } from '../api.js';
import { confirmDanger, escapeHtml } from '../util.js';
import { characterComfySize } from '../asset-slots.js';

const styles = { '2d': '2D 动画', '25d': '2.5D 插画', '3d': '3D 动画' };
const template = { key: 'character_turnaround', version: 1 };
const amount = (micros) => (micros / 1_000_000).toLocaleString('zh-CN', {
  minimumFractionDigits: 2, maximumFractionDigits: 6,
});

export function generationRequestKey() {
  return requestKey('asset');
}

// 普通批次和步骤模板共用同一套图生图、实例与风格参数拼装。
export function coverSteps(specs, { kind, mode, provider, model, instance, checkpoint, lora, params, image }) {
  return specs.map((spec) => {
    const next = {
      ...params, ...spec.params, ...characterComfySize(kind, checkpoint, spec.purpose), image,
      ...(checkpoint ? { checkpoint } : {}),
    };
    if (provider === 'comfyui') {
      if (lora) {
        next.lora = lora;
        next.lora_strength = 0.55;
      } else {
        delete next.lora;
        delete next.lora_strength;
      }
    }
    return {
      purpose: spec.purpose, label: spec.label, image_prompt: spec.prompt,
      execution_mode: mode, provider_code: provider, model_code: model,
      ...(instance ? { engine_instance_id: instance } : {}),
      params: next, estimate: null, user_confirmed_cloud: mode === 'cloud',
    };
  });
}

export function templateFields(asset, image, style, checks, advanced) {
  return `<section class="generation-steps">
    <div class="gs-source">
      <img src="/files/${escapeHtml(image)}" alt="封面定妆">
      <div><strong>${escapeHtml(asset.name)}</strong>
        <p class="hint">两种视角都参考这张定妆照。新图成功入槽后会替换所选视角的旧图。</p></div>
    </div>
    <label>画风 <select class="ctl" data-step-style>
      ${Object.entries(styles).map(([key, label]) =>
        `<option value="${key}"${key === style ? ' selected' : ''}>${label}</option>`).join('')}
    </select></label>
    <div class="gs-views" role="group" aria-label="补全视角">每个视角一张 ${checks}</div>
    <label data-step-cap hidden>预算上限 <input class="ctl" data-step-budget type="text" inputmode="decimal"
      placeholder="本次预估费用上限" maxlength="14"> <span data-step-currency></span></label>
    <details><summary>模型、实例与工作流参数</summary>
      <p class="hint">使用内置单图流程。确认前可以查看完整参数与提示词。</p>
      ${advanced}
    </details>
    <p class="hint" data-cc-estimate aria-live="polite"></p>
    <button type="button" class="btn primary" data-cc-submit>预览作业与费用</button>
  </section>`;
}

export function renderTemplateEstimate(dialog, mode, provider, model, estimates) {
  const count = estimates.length;
  const area = dialog.querySelector('[data-step-cap]');
  const budget = dialog.querySelector('[data-step-budget]');
  const currency = count && estimates.every(e => e && e.currency === estimates[0].currency)
    ? estimates[0].currency : '';
  area.hidden = !currency;
  if (budget.dataset.currency !== currency) budget.value = '';
  budget.dataset.currency = currency;
  dialog.querySelector('[data-step-currency]').textContent = currency;
  const cost = mode !== 'cloud' ? '本地执行，无云端计费' : (currency
    ? `云端预估 ${amount(estimates.reduce((sum, e) => sum + estimateMicros(e), 0))} ${currency}` : '云端报价未知，需核对价格');
  return `${count} 张 · ${count} 条作业 · ${provider} / ${model} · ${cost}`;
}

function budgetMap(dialog) {
  const field = dialog.querySelector('[data-step-budget]');
  if (!field.dataset.currency || !field.value.trim()) return {};
  const value = field.value.trim();
  if (!/^\d{1,7}(?:\.\d{1,6})?$/.test(value) || Number(value) > 2_000_000) {
    field.focus();
    throw new Error('预算请输入 0 到 2000000 之间的金额，最多六位小数');
  }
  const [integer, fraction = ''] = value.split('.');
  return { [field.dataset.currency]: Number(integer + fraction.padEnd(6, '0')) };
}

function receiptBody(receipt, name) {
  const costs = Object.entries(receipt.costs_micros).map(([currency, micros]) =>
    `${amount(micros)} ${escapeHtml(currency)}（预算 ${amount(receipt.template.budgets_micros[currency])}）`);
  return `<section class="generation-steps gs-receipt">
    <div class="gs-source">
      <img src="/files/${escapeHtml(receipt.reference_path)}?v=${escapeHtml(receipt.reference_sha256)}" alt="实际参考定妆照">
      <div><strong>${escapeHtml(name)} · ${styles[receipt.template.style]}</strong>
        <div>封面定妆 · SHA-256 ${escapeHtml(receipt.reference_sha256.slice(0, 12))}…</div></div>
    </div>
    <strong>${receipt.job_count} 条作业 · ${costs.length ? '预估 ' + costs.join('、') : '本地执行，无云端计费'}</strong>
    ${costs.length ? '<div class="hint">预算仅校验清单估价，实际费用以供应商账单为准。</div>' : ''}
    ${receipt.steps.map((step) => `<details>
      <summary>${escapeHtml(step.purpose)} · ${escapeHtml(step.provider_code)} / ${escapeHtml(step.model_code)}
        ${step.engine_instance_id ? ' · 实例 #' + Number(step.engine_instance_id) : ''}</summary>
      <p>${escapeHtml(step.image_prompt)}</p>
      <pre>${escapeHtml(JSON.stringify(step.params, null, 2))}</pre>
    </details>`).join('')}
  </section>`;
}

export async function confirmTemplate(dialog, projectId, asset, steps, style, active) {
  const request_key = generationRequestKey();
  const request = { request_key, template: { ...template, style, budgets_micros: budgetMap(dialog) },
    steps: steps.map((step) => ({ ...step, user_confirmed_cloud: false })) };
  const receipt = await api.previewAssetGeneration(projectId, asset.id, request);
  if (!active()) return null;
  if (receipt.blockers.length) {
    const current = Object.entries(receipt.costs_micros).map(([code, sum]) => `${amount(sum)} ${code}`);
    throw new Error([...current, ...receipt.blockers].join(' · '));
  }
  const confirmed = await confirmDanger({
    title: `确认补视角 · 模板 v${receipt.template.version}`,
    body: receiptBody(receipt, asset.name), danger: false,
    okText: receipt.steps.some((s) => s.execution_mode === 'cloud') ? '确认费用并提交' : '确认提交',
  });
  return confirmed && active() ? { request_key, template: receipt.template } : null;
}
