import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { money } from '../production-units.js';
import { episodeClock } from './memory.js';

const fraction = (n,total) => total ? `${n}/${total} · ${(100*n/total).toFixed(1)}%` : '—';
const metric = (name,value) => `<div><small>${esc(name)}</small><strong>${esc(String(value))}</strong></div>`;
export function videoMetrics(data) {
  // 不用“任务成功”替代“首轮可用”。只看平台整镜，排除本地导入、片段、回执重取。
  const attempts = data.rows.filter(r => r.shot_id && r.capability === 'video' && r.source === 'job'
    && r.basis !== 'duplicate' && ['used','unused','failed','unknown'].includes(r.outcome));
  const first = new Map(), models = new Map();
  for (const r of attempts) {
    if (!first.has(r.shot_id) || first.get(r.shot_id).job_id > r.job_id) first.set(r.shot_id,r);
    const label = [r.provider, r.model || r.workflow].filter(Boolean).join(' / ') || '未记录';
    if (!models.has(label)) models.set(label, {name:label, count:0, adopted:0, known:0, failed:0, retake:0});
    const m = models.get(label);
    m.count++;
    if (r.outcome === 'failed') m.failed++;
    if (r.retake) m.retake++;
    if (r.outcome === 'used' || r.outcome === 'unused') m.known++;
    if (r.outcome === 'used') m.adopted++;
  }
  const known = attempts.filter(r => ['used','unused'].includes(r.outcome));
  const initial = data.adoption_known ? [...first.values()].filter(r => r.outcome !== 'unknown' && !r.retake) : [];
  return { models:[...models.values()], shots:first.size, attempts:attempts.length,
    average:first.size ? (attempts.length/first.size).toFixed(2) : '—',
    adopted:fraction(known.filter(r => r.outcome === 'used').length,known.length),
    first:fraction(initial.filter(r => r.outcome === 'used').length,initial.length) };
}

export function metricsHtml(data,review) {
  const signed = review?.whole_approved === true && !review.stale && data.chosen?.mode === 'standard';
  const label = !data.chosen ? '暂无成片' : data.chosen.mode === 'animatic' ? '预演' :
    signed ? '整条已签' : review ? '未取得有效整条通过' : '签审状态未知';
  const m = videoMetrics(data), s = data.summary;
  const unpriced = !!(s.missing || data.unpriced_imports || data.rows.some(r => r.basis === 'pending'));
  const price = s.currencies.map(r => metric(r.currency + (signed ? ' / 已签成片秒' : ' / 成片秒'), money(r.per_second_micros))).join('');
  return `<h3>生产效率 · ${data.chosen ? '成片 V' + data.chosen.version + ' · '+label : label}</h3>
    <div class="r4-metrics">
      ${metric('首单入片 / 可判断镜',m.first)}${metric('成功候选入片',m.adopted)}
      ${metric('每镜尝试 · '+m.shots+' 镜',m.average)}${metric('全能力返工 / 生成',fraction(s.retakes,s.count))}
      ${price || metric('成片单位成本','—')}
    </div>
    <p class="hint">按本集至今的累计费用和所选版本时长摊销，可能包括此后新增的试拍与估算。只有当前整条签审通过的正式版标为已签，交付仍须另行质检。${unpriced ? '存在缺价、待核账或导入缺回执，金额不完整。' : ''}
      ${data.adoption_known ? '' : '采用关系缺失。'} 无有效分母显示 —。</p>
    <details><summary>逐模型采用与失败 · ${m.attempts} 次整镜生成</summary>
      <p>同镜按作业编号取最早一单，首单入片不代表首次人工审核通过。尝试只算平台成功和失败的整镜视频，排除重复请求、导入、片段、未结束和取消。成功候选以能判断采用关系的作业为分母。补拍和失败可能重叠。</p>
      <div class="r4-scroll"><table><thead><tr><th>供应商 / 模型</th><th>尝试</th><th>失败</th><th>返工</th><th>成功候选入片</th></tr></thead>
      <tbody>${m.models.map(r => `<tr><td>${esc(r.name)}</td><td>${r.count}</td><td>${r.failed}</td><td>${r.retake}</td>
        <td>${fraction(r.adopted,r.known)}</td></tr>`).join('')}</tbody></table></div></details>`;
}

// 显式开始，站内同集跨页继续。后台、切集、登出或刷新都停表，绝不自动重启。
let running;
export function stopClock() {
  if (!running) return;
  running.save();
  clearInterval(running.timer);
  document.removeEventListener('visibilitychange', running.onVisibility);
  running.controller.abort();
  running.badge.remove();
  running = null;
}

export function clockPanel(host, signal, getDuration) {
  const uid = store.user.id, pid = store.currentId, eid = store.currentEpisodeId;
  const valid = () => uid === store.user?.id && pid === store.currentId && eid === store.currentEpisodeId;
  const box = episodeClock(uid,pid,eid);
  const read = (record) => {
    const ms = record?.ms;
    return Number.isFinite(ms) && ms >= 0 ? ms : 0;
  };
  if (running && !running.valid()) stopClock();
  host.innerHTML = `<div class="r4-controls"><strong>人工计时</strong>
    <button class="btn sm" type="button"></button><output></output></div>
    <small>只计本机手动开启的前台时间，离开标签页暂停。等待生成时请点暂停，避免多标签同时计时。累计保留 90 天。</small>`;
  const toggle = host.querySelector('button');
  const output = host.querySelector('output');
  const show = () => {
    if (signal.aborted || !valid()) return;
    const duration = getDuration();
    const state = running?.valid() && running;
    const record = box.read();
    const ms = state ? state.value() : read(record);
    const title = state ? '暂停并保存' : ms ? '继续计时' : '开始计时';
    if (toggle.textContent !== title) toggle.textContent = title;
    const text = (ms/60000).toFixed(2) + ' 分钟 · 每分钟成片 ' +
      (duration > 0 && ms > 0 ? (ms/duration).toFixed(2)+' 人工分钟' : '—') +
      (record?.temporary ? ' · 仅当前页面' : '');
    if (output.value !== text) output.value = text;
  };
  toggle.onclick = () => {
    if (document.hidden || signal.aborted || !valid()) return;
    if (running) { stopClock(); show(); return; }
    const controller = new AbortController(), opts = {signal:controller.signal};
    const badge = document.createElement('button');
    badge.type = 'button';
    badge.className = 'btn sm r4-timer';
    badge.onclick = stopClock;
    document.body.append(badge);
    const base = read(box.read()), start = performance.now();
    const value = () => base + Math.round(performance.now() - start);
    const save = () => {
      const ms = value();
      if (!box.write({ms})) box.write({ms,temporary:true});
      badge.textContent = '暂停计时 · ' + (ms/60000).toFixed(1) + ' 分';
    };
    const timer = setInterval(() => {
      if (document.hidden || !valid()) return stopClock();
      save();
    }, 1000);
    const onVisibility = () => {
      if (document.hidden) return stopClock();
    };
    running = {valid,save,value,timer,badge,controller,onVisibility};
    document.addEventListener('visibilitychange', onVisibility);
    const checkContext = () => { if (!valid()) stopClock(); };
    window.addEventListener('app:context', checkContext, opts);
    window.addEventListener('app:refresh', checkContext, opts);
    window.addEventListener('pagehide', stopClock, opts);
    window.addEventListener('app:unauthorized', stopClock, opts);
    save();
    show();
  };
  show();
  const id = setInterval(() => {
    if (document.hidden) return;
    show();
  },1000);
  const refresh = () => {
    if (document.hidden) return;
    show();
  };
  document.addEventListener('visibilitychange', refresh);
  signal.addEventListener('abort', () => {
    clearInterval(id);
    document.removeEventListener('visibilitychange', refresh);
  }, {once:true});
}
