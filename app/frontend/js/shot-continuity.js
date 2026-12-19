import { bindDetail, detailHtml } from './shot-details.js';
import { send } from './api.js';
import { escapeHtml } from './util.js';

const names = { identity: '人物', outfit: '服装', scene: '场景', prop: '道具' };
const sources = { prev: '前镜尾帧', next: '后镜首帧', character: '人物母版', portrait: '面部母版', scene: '场景母版', prop: '道具状态图' };
const states = { risk: '疑似不符', clear: '未见冲突', unclear: '待确认' };
const outcome = { risk: '原选区仍有疑点', not_reproduced: '原选区疑点未复现', unclear: '原选区证据不足' };
const actions = { repair: '局部修复', rerun: '整镜重跑', review: '人工审核' };
const read = target => target?.continuity?.find(r => r.index === target.media_index);
const esc = value => escapeHtml(String(value ?? ''));
const seconds = ms => (ms / 1000).toFixed(2);

function basis(report) {
  const { images, neighbors, limits } = report.plan;
  const notes = Object.entries(images).map(([key, image]) => `${sources[key]} · ${image.name}${image.variant ? ' / ' + image.variant : ''}`);
  for (const [key, side] of Object.entries(neighbors)) {
    const timing = report.sides_ms[key];
    const label = Number.isInteger(timing) ? `#${side.job_id} · ${seconds(timing)} 秒 · ${side.shared.join('、')}` : side.skip || '未取得画面';
    notes.push(`${sources[key]}（第 ${side.seq} 镜）· ${label}`);
    for (const v of side.switches) {
      const from = v.before.join('、') || '基础形态', to = v.current.join('、') || '基础形态';
      notes.push(`${v.name} · ${key === 'prev' ? from + ' → ' + to : to + ' → ' + from}，按设定切换`);
    }
  }
  return [...notes, ...limits].map(n => `<li>${esc(n)}</li>`).join('') || '<li>暂无可比母版与邻镜</li>';
}

function rangeHtml(item, idx, editable) {
  return `<div class="sw-cross-range"><p>${esc(item.evidence)}</p>
    <button type="button" class="btn xs" data-cross-play="${idx}">回放 ${seconds(item.start_ms)}–${seconds(item.end_ms)} 秒</button>
    ${editable ? `<button type="button" class="btn xs" data-cross-repair="${idx}">带入局部返工</button>` : ''}</div>`;
}

export function continuityHtml(target, editable) {
  const r = read(target);
  const result = r && !r.stale && Object.hasOwn(actions, r.recommendation);
  if (!result && !editable && !r) return '';
  const summary = result ? '建议' + actions[r.recommendation] : r?.stale ? '依据已变化' : '待检查';
  return `<details class="sd-quality" data-continuity ${r?.stale || r?.ranges?.length || r?.recheck ? 'open' : ''}>
    <summary>跨镜头一致性 · ${summary}</summary>
    ${r?.stale ? '<p>视频、邻镜或参考资料已变化，旧结论已隐藏。请重新检查。</p>' : ''}
    ${result ? `${r.recheck ? `<p data-cross-result="${esc(r.recheck.outcome)}"><strong>补拍复检 · ${esc(outcome[r.recheck.outcome])}</strong>
      · 原片 #${esc(r.recheck.source_job_id)} · 第 ${r.recheck.start_frame + 1}–${r.recheck.end_frame} 帧
      <button type="button" class="btn xs" data-cross-play="recheck">回放修复段</button></p>` : ''}
      <p>${esc(r.reason)}</p>
      ${r.ranges.map((item, idx) => rangeHtml(item, idx, editable)).join('')}
      ${Object.entries(names).map(([code, label]) => {
        const item = r.checks[code];
        return `<div data-cross-code="${code}" data-qc-state="${esc(item.state)}">
          <strong>${label}<span>${esc(states[item.state])}</span></strong>
          <div>${sources[item.reference] ? esc(sources[item.reference]) + ' · ' : ''}${esc(item.evidence)}</div></div>`;
      }).join('')}
      <ul class="hint">${basis(r)}</ul>
      <p class="hint">${r.model ? esc(r.model) + ' · 抽查 ' + r.times_ms.length + ' 帧' : '视觉比对未完成'} ·
      ${r.complete_scan ? '已检查画面突变' : '未完成突变检查'} · ${esc(r.checked_at)}。以人工判断为准。</p>`
      : '<p class="hint">对照本镜绑定的角色、服装、场景、道具形态和相邻工作版。仅使用本机视觉服务。</p>'}
    ${detailHtml(result ? r.detail : null, editable)}
    ${editable ? `<button type="button" class="btn xs" data-cross-check>${r ? '重新检查' : '检查跨镜头一致性'}</button>` : ''}
    <span role="status" class="hint" data-cross-status></span></details>`;
}

export function bindContinuity(host, shot, target, signal, select, refresh) {
  const panel = host?.querySelector('[data-continuity]');
  if (!panel) return;
  const report = read(target);
  const readDetail = bindDetail(panel, host.querySelector('video'), report?.stale ? null : report?.detail, signal, select);
  const check = panel.querySelector('[data-cross-check]');
  const status = panel.querySelector('[data-cross-status]');
  panel.addEventListener('click', async e => {
    const btn = e.target.closest('button');
    if (!btn || btn.disabled) return;
    if (btn === check) {
      check.disabled = true;
      status.textContent = ' 正在核对本机模型、母版和相邻镜头…';
      try {
        await send('POST', `/api/shots/${shot.shot_id}/segment-rework/continuity`, {
          ...readDetail(), job_id: target.job_id, artifact_index: target.media_index,
          expected_artifact_version: target.artifact_version, expected_revision: shot.setting.revision
        }, { signal, timeoutMs: 265000 });
        if (!signal.aborted && panel.isConnected) refresh();
      } catch (err) {
        if (!signal.aborted) status.textContent = ' ' + err.message;
      } finally { check.disabled = false; }
      return;
    }
    const key = btn.dataset.crossPlay ?? btn.dataset.crossRepair;
    if (key === undefined || !report) return;
    const item = key === 'recheck' ? report.recheck : report.ranges[key];
    if (!item) return;
    select({ start: item.start_ms / 1000, end: item.end_ms / 1000, startFrame: item.start_frame,
      endFrame: item.end_frame, fps: report.fps }, btn.hasAttribute('data-cross-repair'));
  }, { signal });
}
