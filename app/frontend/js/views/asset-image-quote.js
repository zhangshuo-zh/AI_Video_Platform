/** 补图面板按实际选中的每张图取价，只有按钮上的这份报价能被提交。 */
import { imageCharges, summarizeCharges } from '../model-submission.js';

export function quoteImages(model, params, estimateForImage) {
  const [execution_mode, provider_code, model_code] = model.split('|');
  const steps = params.map(values => ({
    execution_mode, provider_code, model_code,
    estimate: estimateForImage(execution_mode, provider_code, model_code, values),
  }));
  const charges = imageCharges(steps);
  const estimates = steps.map(s => s.estimate);
  const missing = charges.some(c => !c.estimate);
  const label = !charges.length ? `预计提交 ${steps.length} 条本地生图任务 · 无云端计费`
    : missing ? '所选任务缺少适用的云端清单价，请调整规格或模型。' : summarizeCharges(charges);
  return { estimates, missing, label };
}

export function imageQuoteControl(button, output, select, estimateForImage, inputs, empty) {
  const localLabel = button.textContent;
  let displayed = '';
  function read() {
    const params = inputs();
    const model = select.value;
    const result = quoteImages(model, params, estimateForImage);
    const key = JSON.stringify([model, params, result.estimates]);
    return { ...result, key, count: params.length, cloud: model.startsWith('cloud|') };
  }
  function update() {
    const { key, count, label, missing, cloud } = read();
    output.style.whiteSpace = 'pre-line';
    output.textContent = count ? label : empty;
    button.disabled = !count || missing || !select.value || select.selectedOptions[0]?.disabled;
    button.textContent = cloud ? '确认云端费用并提交' : localLabel;
    displayed = button.disabled ? '' : key;
  }
  function take() {
    const { key, estimates } = read();
    if (displayed !== key || button.disabled) {
      update();
      return null;
    }
    displayed = '';
    return estimates;
  }
  return { update, take };
}
