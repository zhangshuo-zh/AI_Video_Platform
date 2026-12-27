/** 方案选择只切换参照组，不切换实际生成引擎或填写报价。 */
import { get } from './api.js';
import { escapeHtml as esc } from './util.js';
import { money, seconds } from './production-units.js';

export const generationFrames = count => Math.ceil((count - 1) / 4) * 4 + 1;
const key = g => JSON.stringify([g.mode, g.provider, g.model, g.instance_id || null, g.profile || null]);
const route = g => `${g.mode === 'cloud' ? '云端' : '本地'} · ${g.provider} / ${g.profile || g.model}${g.instance_id ? ' #' + g.instance_id : ''}`;
const basis = { manual: '时价试算', engine: '实例现价', quoted: '历史报价', actual: '历史实付' };
const fee = g => g?.cost_micros == null ? g?.ms ? '未定价' : '—' :
  `${esc(g.currency)} ${money(g.cost_micros)} · ${basis[g.basis]}`;
const duration = g => g?.ms ? seconds(g.ms * 1000) : '缺少依据';
const find = (groups, spec, operation, frames) => groups.find(g => g.operation === operation &&
  g.width === spec.width && g.height === spec.height && g.frames === frames);

export function loadForecast(pid, signal, rate = '') {
  const query = rate === '' ? '' : '?hourly_rate=' + encodeURIComponent(rate);
  return get(`/api/projects/${pid}/video-forecast${query}`, { signal });
}

export function scheduleTable(est) {
  if (!est.groups?.length) return '';
  return `<div class="table-wrap" data-schedule><table>
    <thead><tr><th>整镜执行环境</th><th>画幅与帧数</th><th>成功样本</th><th>每镜均耗时</th><th>剩余串行用时</th></tr></thead>
    <tbody>${est.groups.map(g => `<tr><td>${esc(route(g))}</td>
      <td>${g.width ? `${g.width}×${g.height} · ${g.frames} 帧` : '规格缺失'}</td><td>${g.n} 次</td>
      <td>${duration(g)}</td><td>${g.minutes == null ? '—' : `约 ${g.minutes || '&lt;0.01'} 分钟`}</td></tr>`).join('')}</tbody></table></div>`;
}

export function jobHint(groups, engine, params, segment) {
  const g = find(groups.filter(x => key(x) === key(engine)), params, segment ? 'segment' : 'whole', params.frames);
  return `同规格成功 ${g?.n || 0} 次 · ${duration(g)} · ${fee(g)}${engine.mode === 'cloud' ? '，本次以确认报价为准' : ''}`;
}

export function bindComparison(host, pid, info, signal) {
  host.innerHTML = `<strong>方案比较</strong>
    <select class="ctl" aria-label="选择参照模型" hidden></select>
    <div class="sr-plans" aria-live="polite">正在查找同规格样本…</div>
    <div class="sr-row" data-rate hidden><label>本地时价 <input type="number" class="ctl" min="0" max="1000000"
      placeholder="原时价" step="0.000001" inputmode="decimal"> 元/时</label><button class="btn xs" type="button">重算</button></div>
    <div class="hint" hidden>仅比较执行用时和新增生成费。至少 <span data-minimum></span> 次同规格成功样本才估算，不含排队、人工和最终合成。</div>`;
  const select = host.querySelector('select'), plans = host.querySelector('.sr-plans');
  const input = host.querySelector('input'), controls = host.querySelector('[data-rate]');
  let groups, routes, current, count = 0, seq = 0;
  function render() {
    if (!groups) return;
    if (!count) { plans.textContent = '请先选择有效帧区间'; return; }
    const clip = generationFrames(count);
    const options = groups.filter(g => (g.operation === 'whole' && g.frames === info.frame_count)
      || (g.operation === 'segment' && g.frames === clip));
    routes = [...new Map(options.map(g => [key(g), g])).values()];
    if (!routes.some(g => key(g) === current)) current = routes.length ? key(routes[0]) : null;
    select.innerHTML = routes.map((g, i) => `<option value="${i}" ${key(g) === current ? 'selected' : ''}>${esc(route(g))}</option>`).join('');
    select.hidden = !routes.length;
    controls.hidden = routes[select.selectedIndex]?.mode !== 'local';
    const samples = options.filter(g => key(g) === current);
    const whole = find(samples, info, 'whole', info.frame_count), part = find(samples, info, 'segment', clip);
    const splice = find(groups, info, 'splice', info.frame_count);
    const row = (label, name, frames, g, extra = '') =>
      `<div data-plan="${name}"><b>${label}</b><span>${frames} 帧 · ${g?.n || 0} 次</span>
        <span>${duration(g)}${extra}</span><span>${fee(g)}</span></div>`;
    plans.innerHTML = row('整镜重跑', 'whole', info.frame_count, whole) +
      row('局部补拍 + 拼接', 'segment', clip, part, splice?.ms ?
        ` + ${duration(splice)} 拼接（${splice.n} 次）` : ` + 拼接待测（${splice?.n || 0} 次）`) +
      '<div data-plan="edit"><b>仅重剪</b><span>无需生成</span><span>0 秒生成</span><span>0 生成费</span></div>';
  }
  async function refresh() {
    if (!input.reportValidity()) return;
    const own = ++seq;
    try {
      const data = await loadForecast(pid, signal, input.value);
      if (signal.aborted || own !== seq) return;
      host.querySelector('[data-minimum]').textContent = data.minimum;
      host.querySelector('.hint').hidden = false;
      groups = data.groups.filter(g => g.width === info.width && g.height === info.height);
      render();
    } catch (err) {
      if (signal.aborted || own !== seq) return;
      groups = null;
      plans.textContent = `预估暂不可用 · ${err.message}`;
      controls.hidden = false;
    }
  }
  select.onchange = () => { current = key(routes[select.selectedIndex]); render(); };
  controls.querySelector('button').onclick = refresh;
  refresh();
  return n => { if (count !== n) { count = n; render(); } };
}
