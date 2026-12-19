/** 当前表单的资源预估。只有点建议时才写回参数，节点图由后台按模板识别。 */
import { send } from './api.js';
import { money, seconds } from './production-units.js';
import { escapeHtml as esc } from './util.js';

const gib = bytes => (bytes / 2 ** 30).toFixed(2) + ' GiB';
const capacity = { registered: '登记', history: '历史可见', probe: '近期探测' };
const risk = { room: '显存有余量', tight: '显存余量偏小', over: '显存可能不足', unknown: '显存待核对' };

function advice(s) {
  if (s.kind === 'node') return `换至 #${s.instance_id} · ${gib(s.capacity_bytes)}${s.tested ? '（有实测）' : '（需核对权重）'}`;
  if (s.kind === 'wan') return `改用 Wan 首帧 · ${s.width}×${s.height}（无原声）`;
  return `${s.tested ? '使用已测尺寸' : '降低分辨率试拍'} · ${s.width}×${s.height}`;
}

function render(result, nodeSelectable) {
  if (result.reason === 'no_node') return '未找到启用的 ComfyUI 节点，请核对实例配置。';
  if (result.reason === 'unsupported') return '暂无法匹配实测记录。请核对帧数、尺寸和参考图，自定义节点图不套用内置模型数据。';
  const r = result;
  const ms = r.ms ?? r.reference_ms;
  const fee = r.cost_micros ?? r.reference_cost_micros;
  const time = ms ? `${r.ms ? '预计执行' : '单次参考'} ${seconds(ms * 1000)} · ${fee == null
    ? '节点未定价' : `租金约 ${esc(r.currency)} ${money(fee)}（${money(r.hourly_micros)}/时）`}`
    : '本节点暂无同规格执行记录，耗时与费用待测';
  const memory = r.peak_bytes ? `${r.peak_source === 'other' ? '其他节点参考' : '历史设备峰值'} ${gib(r.peak_bytes)}（${r.vram_n} 次）`
    : '无同规格显存记录';
  const limit = r.capacity_bytes ? `${capacity[r.capacity_source]}容量 ${gib(r.capacity_bytes)}`
    : r.capacity_source === 'offline' ? '近期探测离线' : '请在实例设置登记显存或检查连接';
  const short = ['over','tight'].includes(r.risk);
  const suggestions = r.suggestions.map((s, i) => s.kind === 'node' && !nodeSelectable ? '' :
    `<button type="button" class="btn sm" data-budget-apply="${i}">${advice(s)}</button>`).join('');
  return `<div class="bar ${short ? 'warn' : ''}" data-budget-risk="${r.risk}">
    <p><strong>${risk[r.risk]}</strong>　${esc(r.title)} · 节点 #${r.instance_id} · ${r.width}×${r.height} · ${r.frames} 帧</p>
    <p>${memory} · ${limit}</p><p>${time}</p>
    ${short ? `<p>${r.risk === 'over' ? '历史占用超过容量' : '剩余不足 10% 或 1 GiB'}，按余量建议选择至少 ${Math.ceil(Math.max(r.peak_bytes / .9, r.peak_bytes + 2 ** 30) / 2 ** 30)} GiB 总容量。${r.operation === 'segment' ? '局部返工需保持原片尺寸和首尾帧。' : '试拍方案仍需实测。'}</p>` : ''}
    ${suggestions ? `<div class="actions" style="display:flex;flex-wrap:wrap;gap:6px;margin:8px 0">${suggestions}</div>` : ''}
    <details><summary>估算依据 · 本节点计时 ${r.n} 次</summary>
      本项目同工作流、分辨率、帧数、帧率和步数。至少两次才计算均值。设备峰值含其他进程，容量不代表空闲显存。
      按当前时价估算执行租金，不含排队、传输和闲置。${r.workflow === 'ltx-av' ? 'LTX 按节点图的实际两倍放大尺寸计量。' : ''}
    </details></div>`;
}

export function bindVideoBudget(root, host) {
  const get = selector => root.querySelector(selector);
  const field = key => get(`#jm-params [data-param="${key}"]`);
  let active;
  function reset() {
    if (!active) return;
    clearTimeout(active.timer);
    active.request.abort();
    active = null;
    host.textContent = '';
    host.hidden = true;
    const submit = get('#jm-submit');
    if (submit) submit.textContent = '提交';
  }

  function update(pid, params, segment) {
    const node = get('#jm-comfy-instance');
    const body = { instance_id: get('#jm-mode').value === 'default' ? null : Number(node?.value) || null,
      segment: Boolean(segment), last_frame: Boolean(params.last_frame_image),
      width: params.width, height: params.height, frames: params.frames, fps: params.fps, steps: params.steps,
      workflow_json: params.workflow_json || '' };
    const key = JSON.stringify([pid, body, Boolean(node)]);
    if (key === active?.key) return;
    reset();
    const state = { key, request: new AbortController() };
    active = state;
    host.hidden = false;
    host.textContent = '正在核对本项目实测数据…';
    const load = async () => {
      try {
        const result = await send('POST', `/api/projects/${pid}/video-forecast`, body,
          { signal: state.request.signal, timeoutMs: 4500 });
        if (state !== active) return;
        state.result = result;
        host.innerHTML = render(result, node && get('#jm-mode').value !== 'default');
        if (result.risk === 'over') get('#jm-submit').textContent = '按当前配置提交（显存风险）';
      } catch {
        if (state === active) host.textContent = '预估暂不可用，请核对规格和节点。';
      }
    };
    state.start = () => {
      clearTimeout(state.timer);
      return state.promise ||= load();
    };
    state.timer = setTimeout(state.start, 220);
  }

  host.addEventListener('click', event => {
    const button = event.target.closest('[data-budget-apply]');
    if (!button || get('#jm-submit').disabled) return;
    const result = active?.result;
    const s = result?.suggestions[Number(button.dataset.budgetApply)];
    if (!s) return;
    if (s.kind === 'node') {
      const node = get('#jm-comfy-instance');
      if (node && [...node.options].some(opt => Number(opt.value) === s.instance_id)) {
        node.value = String(s.instance_id);
        node.dispatchEvent(new Event('change', { bubbles: true }));
      }
      return;
    }
    const wf = field('workflow_json');
    if (s.kind === 'wan') {
      wf.value = '';
      field('output_node').value = '18';
    } else if (result.workflow === 'ltx-av') {
      const graph = JSON.parse(wf.value);
      Object.assign(graph['6'].inputs, { width: s.width / 2, height: s.height / 2 });
      wf.value = JSON.stringify(graph);
    }
    field('width').value = String(s.width);
    field('height').value = String(s.height);
    const hint = get('#jm-params [data-workflow-hint]');
    if (hint) hint.textContent = wf.value ? `双阶段音画 · ${s.width}×${s.height}` : '内置 Wan · 无原声';
    wf.dispatchEvent(new Event('input', { bubbles: true }));
    wf.dispatchEvent(new Event('change', { bubbles: true }));
  });

  async function ready() {
    const state = active;
    if (!state || state.result) return true;
    await state.start();
    if (state !== active) return false;
    if (state.result?.risk !== 'over') return true;
    host.scrollIntoView({ block: 'nearest' });
    return false;
  }
  return { update, reset, ready };
}
