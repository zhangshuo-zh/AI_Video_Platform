import { fitDialogArea, visualArea, watchVisualArea } from './visual-area.js';

/** 同一份作业表单，定位原控件。保留模型切换、草稿和计费确认原有的事件链。 */
export function bindGenerationJumps(modal, signal) {
  const find = selector => modal.querySelector(selector);
  const plan = modal.classList.contains('gp-modal');
  const bar = document.createElement('nav');
  bar.className = 'jm-jumps';
  bar.setAttribute('aria-label', '作业表单定位');
  bar.innerHTML = `
    <button type="button" data-jump="scope">${plan ? '分镜' : '项目'}</button>
    <button type="button" data-jump="model">模型</button>
    <label class="jm-locator">参数
      <select aria-label="定位模板或模型参数"></select>
    </label>
    <button type="button" data-jump="prompt">提示词</button>
    <button type="button" data-jump="cost">费用</button>
    ${plan ? '<button type="button" data-jump="tools">工具</button>' : ''}`;
  const body = find('.modal-body');
  body.before(bar);
  const desktop = document.createElement('nav');
  desktop.className = 'jm-desktop-locator';
  desktop.setAttribute('aria-label', '快速定位作业字段');
  desktop.innerHTML = `
    <button type="button" class="btn ghost sm" data-field="model">模型</button>
    <select aria-label="定位模型参数"></select>
    <button type="button" class="btn ghost sm" data-field="prompt">提示词</button>
    <button type="button" class="btn ghost sm" data-field="cost">费用</button>`;
  find('.modal-head').append(desktop);

  // 键盘可能只改变视觉视口。弹窗适应可见区，保留表单自身的滚动位置。
  function fit(area, previous) {
    if (modal.hidden) return;
    const normal = area.scale === 1;
    const field = document.activeElement;
    // 用户滑走查看其他参数时，地址栏变化不能把人拽回原输入框。
    const before = normal && body.contains(field) && bar.offsetHeight && body.getBoundingClientRect();
    const anchor = before && field.getBoundingClientRect();
    const constrained = fitDialogArea(modal, area);
    modal.classList.toggle('jm-constrained', constrained || (normal && area.height < 360));
    modal.classList.toggle('jm-short', normal && area.height < 228);
    if (!anchor) return;
    if (previous?.width === area.width && (anchor.bottom <= before.top || anchor.top >= before.bottom)) return;
    const bounds = body.getBoundingClientRect();
    const rect = field.getBoundingClientRect();
    if (rect.top < bounds.top || rect.bottom > bounds.bottom) {
      field.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
    }
  }
  watchVisualArea(fit, signal);

  function reveal(control) {
    if (!control || modal.hidden || control.closest('[inert]')) return;
    const field = control.closest('.fv-pick')?.querySelector('.fv-pick-btn') || control;
    field.focus({ preventScroll: true });
    // 费用按整组定位，给下方的价格来源和确认框留出空间。
    const cost = control.id === 'jm-qty' && find('#jm-cost');
    (cost || field).scrollIntoView({ block: cost ? 'start' : 'center', inline: 'nearest', behavior: 'instant' });
  }

  const targets = {
    scope: plan ? '#gp-list' : '#jm-project',
    model: '#jm-mode',
    prompt: '#jm-prompt',
    cost: '#jm-qty',
    tools: '.gp-tools [data-gp-tool][aria-current]',
  };
  bar.addEventListener('click', event => {
    const action = event.target.closest('[data-jump]');
    if (action) reveal(find(targets[action.dataset.jump]));
  });
  desktop.addEventListener('click', event => {
    const action = event.target.closest('[data-field]');
    if (action) reveal(find(targets[action.dataset.field]));
  });

  // 原生选择器只列当前模型的真实字段。ComfyUI 异步替换输入框后也按名称重新找。
  const locator = bar.querySelector('select');
  const quick = desktop.querySelector('select');
  function locate({ target }) {
    const key = target.value;
    target.value = '';
    if (key === 'template') reveal(find('#jm-template'));
    else if (key.startsWith('param:')) {
      reveal(find(`#jm-params [data-param="${CSS.escape(key.slice(6))}"]`));
    }
  }
  locator.addEventListener('change', locate);
  quick.addEventListener('change', locate);
  return () => {
    fit(visualArea());
    const start = new Option('定位参数', '', true, true);
    start.disabled = true;
    const options = Array.from(modal.querySelectorAll('#jm-params [data-param]'), field => {
      const name = field.dataset.param;
      return new Option(parameterLabel(name), 'param:' + name);
    });
    locator.replaceChildren(start, new Option('参数模板', 'template'), ...options);
    quick.replaceChildren(...Array.from(locator.options, option => option.cloneNode(true)));
  };
}

// 保留清单原名，未收录的新模型字段也能直接定位。
export function parameterLabel(name) {
  const label = fieldLabels.get(name);
  return label ? `${label} · ${name}` : name;
}

const fieldLabels = new Map(Object.entries({
  workflow_json: '工作流', output_node: '输出节点', last_frame_image: '尾帧',
  width: '宽度', height: '高度', frames: '帧数', fps: '帧率', steps: '采样步数',
  seed: '种子', negative_prompt: '负面提示词', poll_timeout: '等待上限', duration: '时长',
}));
