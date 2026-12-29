/** 只画本页收到的采样。时间轴取服务端的秒数，四张图共用同一时刻。 */
import { escapeHtml as esc, fmtBytes, elapsed } from '../util.js';

const metrics = { cpu:'CPU', memory:'内存', swap:'交换空间', disk:'磁盘' };
const entries = Object.entries(metrics);
const clock = seconds => new Date(seconds * 1000).toLocaleTimeString('zh-CN', { hour12:false });
const pct = value => value == null ? '—' : Math.round(value) + '%';
const reading = (sample, key) => {
  const item = sample[key];
  if (!Number.isFinite(item?.percent) || (key !== 'cpu' && !item.total_bytes)) return null;
  return Math.min(100, Math.max(0, item.percent));
};

function caption(sample, key) {
  const row = sample[key];
  if (reading(sample, key) == null) return key === 'swap' && row?.total_bytes === 0 ? '未启用' : '未读取';
  if (key === 'cpu') return `${row.cores} 核 · 1 分钟负载 ${row.load_1m.toFixed(1)}`;
  if (key === 'disk') return '可用 ' + fmtBytes(row.free_bytes);
  return fmtBytes(row.used_bytes) + ' / ' + fmtBytes(row.total_bytes);
}

// 每条独立的折线从基线闭合。缺读数或超过两拍时断开，防止误读为持续稳定。
function chart(key, samples, x) {
  const groups = [];
  let line;
  for (const sample of samples) {
    const value = reading(sample, key);
    if (value == null) { line = null; continue; }
    if (!line || sample.observed_at - line.at(-1).at > 10) {
      line = [];
      groups.push(line);
    }
    line.push({ at:sample.observed_at, x:x(sample), y:50 - value * .48 });
  }
  const paths = groups.map(group => {
    const first = group[0], last = group.at(-1);
    if (group.length === 1) return `<circle cx="${first.x}" cy="${first.y}" r="1.8" fill="currentColor"/>`;
    const path = 'M' + group.map(p => p.x + ',' + p.y.toFixed(2)).join(' L');
    return `<path d="${path} V51 H${first.x} Z" fill="url(#run-fill-${key})"/>
      <path class="run-curve" d="${path}" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
  }).join('');
  return `<svg viewBox="0 0 170 52" preserveAspectRatio="none" aria-hidden="true" fill="none">
    <defs><linearGradient id="run-fill-${key}" x1="0" x2="0" y1="0" y2="1">
      <stop stop-color="currentColor" stop-opacity=".26"/><stop offset="1" stop-color="currentColor" stop-opacity=".02"/>
    </linearGradient></defs>
    <path d="M0 2H170 M0 26H170 M0 50H170" stroke="currentColor" stroke-opacity=".21" stroke-dasharray="3 4"/>
    ${paths}<line class="run-guide" y1="0" y2="52" stroke="currentColor" opacity=".6"/>
    </svg><i class="run-point" aria-hidden="true"></i>`;
}

export function mountTrends(host) {
  const box = host.querySelector('[data-sample=hardware]');
  const header = host.querySelector('#run-time');
  const history = [];
  let span = 300, points = [], chosen = null, duration = 0;
  const x = sample => 3 + 164 * (1 - (points.at(-1).observed_at - sample.observed_at) / Math.max(1, duration));

  function inspect(sample) {
    chosen = sample?.observed_at ?? null;
    const row = sample || points.at(-1);
    const readout = box.querySelector('[data-inspect]');
    readout.textContent = (sample ? '回看 ' : '最新 ') + clock(row.observed_at);
    box.querySelector('[data-latest]').disabled = !sample;
    for (const [key, label] of entries) {
      const tile = box.querySelector(`[data-metric="${key}"]`);
      const value = reading(row, key);
      tile.querySelector('strong').textContent = pct(value);
      tile.querySelector('.run-note').textContent = caption(row, key);
      tile.dataset.level = value == null ? 'idle' : value >= 85 ? 'high' : value >= 65 ? 'warm' : 'normal';
      const hit = tile.querySelector('.run-plot');
      hit.setAttribute('aria-valuenow', String(points.indexOf(row) + 1));
      hit.setAttribute('aria-valuetext', `${label} ${clock(row.observed_at)} ${pct(value)}`);
      if (!duration) continue;
      const at = x(row);
      const guide = tile.querySelector('.run-guide');
      guide.setAttribute('x1', at);
      guide.setAttribute('x2', at);
      guide.style.display = sample ? '' : 'none';
      const point = tile.querySelector('.run-point');
      point.style.left = at / 170 * 100 + '%';
      point.style.top = (50 - (value ?? 0) * .48) / 52 * 100 + '%';
      point.style.display = value == null ? 'none' : '';
    }
  }

  function draw() {
    const latest = history.at(-1);
    if (!latest) return;
    points = history.filter(row => latest.observed_at - row.observed_at <= span);
    duration = latest.observed_at - points[0].observed_at;
    const selected = points.find(row => row.observed_at === chosen);
    const onReturn = document.activeElement.matches('[data-latest]');
    const focus = box.contains(document.activeElement) ? document.activeElement.dataset.plot : null;
    const cards = entries.map(([key,label]) => {
      const series = points.map(row => reading(row, key)).filter(n => n != null);
      const peak = series.length ? pct(Math.max(...series)) : '—';
      const view = duration ? chart(key, points, x)
        : `<div class="run-track"><i style="width:${series[0] || 0}%"></i></div>`;
      return `<div class="run-stat" data-metric="${key}">
        <div class="run-stat-title">${label}</div><div class="run-amount"><strong></strong>
          <span>${duration ? '峰值 ' + peak : '当前占用'}</span></div>
        <div class="run-plot" tabindex="${duration ? 0 : -1}" role="slider" data-plot="${key}" aria-label="${label} 采样回看"
          aria-valuemin="1" aria-valuemax="${points.length}">${view}</div>
        <div class="run-note"></div></div>`;
    }).join('');
    const os = latest.platform === 'Darwin' ? 'macOS' : latest.platform;
    const cache = latest.cache;
    box.innerHTML = `<div class="run-metrics">${cards}</div>
      <div class="run-legend"><span data-inspect></span><button type="button" data-latest disabled>返回最新</button>
        <span>${esc(os)} · ${duration ? elapsed(duration) + '内 ' + points.length + ' 次采样' : '等待下次采样'}</span>
        <span>产物缓存 ${fmtBytes(cache.total_bytes)} · 可回收 ${fmtBytes(cache.reclaimable_bytes)}</span></div>`;
    inspect(selected);
    if (focus) box.querySelector(`[data-plot="${focus}"]`)?.focus({ preventScroll:true });
    if (onReturn) box.querySelector(selected ? '[data-latest]' : '[data-plot]')?.focus({ preventScroll:true });
    header.textContent = clock(latest.observed_at);
  }

  host.querySelectorAll('[data-span]').forEach(button => button.addEventListener('click', () => {
    span = Number(button.dataset.span);
    for (const el of host.querySelectorAll('[data-span]')) el.setAttribute('aria-pressed', String(el === button));
    chosen = null;
    if (!box.dataset.error) draw();
  }));
  const pointer = e => {
    const plot = e.target.closest('[data-plot]');
    if (!plot) return;
    const rect = plot.getBoundingClientRect();
    const pos = (e.clientX - rect.left) * 170 / rect.width;
    const nearest = points.reduce((a,b) => Math.abs(x(a)-pos) < Math.abs(x(b)-pos) ? a : b);
    inspect(nearest === points.at(-1) ? null : nearest);
  };
  box.addEventListener('pointermove', e => { if (e.pointerType === 'mouse') pointer(e); });
  box.addEventListener('click', e => {
    if (!e.target.matches('[data-latest]')) return pointer(e);
    inspect(null);
    box.querySelector('[data-plot]').focus({ preventScroll:true });
  });
  box.addEventListener('pointerleave', e => {
    if (e.pointerType === 'mouse' && chosen && box.querySelector('[data-inspect]')) inspect(null);
  });
  box.addEventListener('keydown', e => {
    if (!e.target.matches('[data-plot]')) return;
    const last = points.length - 1;
    const index = chosen == null ? last : points.findIndex(row => row.observed_at === chosen);
    const to = { ArrowLeft:index-1, ArrowDown:index-1, ArrowRight:index+1, ArrowUp:index+1, Home:0, End:last, Escape:last };
    if (!Object.hasOwn(to, e.key)) return;
    e.preventDefault();
    inspect(to[e.key] >= last ? null : points[Math.max(0,to[e.key])]);
  });
  return data => {
    if (!Number.isFinite(data.observed_at)) throw new Error('缺少采样时间');
    const previous = history.at(-1)?.observed_at;
    if (previous > data.observed_at) throw new Error('采样时间早于上一条记录');
    if (previous === data.observed_at) history.pop();
    history.push(data);
    if (history.length > 60) history.shift();
    draw();
  };
}
