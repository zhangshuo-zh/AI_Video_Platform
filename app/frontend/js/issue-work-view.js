/** 问题清单、来源镜头提示条共用状态。候选只供人工复核，不根据作业号自动销项。 */
import { cueLabel } from './ui/review-cues.js';
import { escapeHtml as esc } from './util.js';

export const canCompose = row => !!row.composition_id && row.dispatched && !row.verification
  && row.targets.length && row.targets.every(t => t.available && t.candidate?.approved);

export function activeIssue(row) {
  return row.issue.current && !row.issue.resolved_at;
}

export function issueState(row) {
  if (row.issue.resolved_at) return 'resolved';
  if (!row.issue.current) return 'history';
  if (!row.dispatched) return 'pending';
  if (row.verification) return 'verify';
  if (canCompose(row)) return 'compose';
  return 'dispatched';
}

export const issueLabels = { pending: '待派发', dispatched: '返工中', compose: '待合成', verify: '待复核',
  resolved: '已解决', history: '原版已失效' };

export function originLabel(row) {
  const source = row.composition_id ? `成片 v${row.composition_version}`
    : row.targets[0] ? `第 ${row.targets[0].seq} 镜` : '原作业';
  return `${source} · #${row.issue.job_id}`;
}

export function issueTime(row) {
  if (!row.composition_id && row.targets[0]?.capability === 'image') return '静帧';
  const { start_ms: start, end_ms: end } = row.issue;
  return `${cueLabel(row.issue)} · ${(start / 1000).toFixed(3)}${end != null ? ' – ' + (end / 1000).toFixed(3) : ''} 秒`;
}

export const iwButton = (key, text, primary = false) =>
  `<button type="button" class="btn sm${primary ? ' primary' : ''}" data-iw-${key}>${esc(text)}</button>`;

function choices(row) {
  const possible = row.targets.filter(t => t.available);
  if (!possible.length) return '<p class="hint">没有可派发的来源镜头，请核对原版素材与镜头归属。</p>';
  const count = possible.filter(t => t.suggested).length;
  return `<div class="iw-legend">
    <strong>选择返工镜头${possible.length > 1 ? '（可多选）' : ''}</strong>
    <span class="hint">${row.composition_id ? '按原片时间预选，叠化可能同时命中两镜。可补选其他受影响的镜头。' : '沿用原作业的镜头与类型。'}</span>
    </div>
    <div class="iw-choices multi-check">${row.targets.map(t =>
      `<label title="${esc(t.summary || '')}"><input type="checkbox" data-iw-shot="${t.shot_id}"
        ${!t.available ? 'disabled' : t.suggested ? 'checked' : ''}>
        <span><b>第 ${t.seq} 镜</b> <small>${!t.available ? '来源不可用' : t.suggested ? '标注所在' : '#' + t.job_id}</small>
          <span>${esc(t.summary || '暂无描述')}</span></span></label>`).join('')}</div>
    <div class="iw-actions">
      <span class="hint">仅登记返工范围，保留原签字。不会提交生成或产生费用。</span>
      <button class="btn sm primary" type="button" data-iw-dispatch ${!count ? 'disabled' : ''}>派发 ${count} 镜</button>
    </div>`;
}

function progress(t) {
  if (!t.available) return '来源不可用';
  const c = t.candidate;
  if (!c) return '待替换';
  if (c.approved) return `#${c.job_id} 已通过`;
  return `#${c.job_id} ${['returned','rejected'].includes(c.decision) ? '需重做' : '待审核'}`;
}

function taskRows(row) {
  return `<div class="iw-targets">${row.targets.map(t => `<div>
    <strong>第 ${t.seq} 镜</strong><span class="hint">原版 #${t.job_id || '—'}</span>
    <span class="chip ${t.candidate?.approved ? 'green' : 'plain'}">${progress(t)}</span>
    <div class="iw-actions">
      ${t.available ? iwButton(`open="${t.shot_id}"`, '镜头工作台') : ''}
      ${t.available && t.candidate ? iwButton(`candidate="${t.shot_id}"`, '查看新版', !t.candidate.approved) : ''}
    </div></div>`).join('')}</div>`;
}

export function issueWorkflow(state, composition) {
  const stages = ['pending', 'dispatched', ...(composition ? ['compose'] : []), 'verify', 'resolved'];
  if (!stages.includes(state)) return '';
  const current = stages.indexOf(state);
  return `<ol class="iw-steps" aria-label="返工阶段">${stages.map((key, i) =>
    `<li ${current === i ? 'aria-current="step"' : ''}>${issueLabels[key]}</li>`).join('')}</ol>`;
}

export function issueCard(row, { writable, submit, expanded }) {
  const state = issueState(row), item = row.issue;
  const name = issueLabels[state], closed = state === 'resolved';
  const active = item.current && !closed;
  const ready = row.targets.filter(t => t.available && t.candidate?.approved).length;
  const count = active && row.dispatched ? ` · ${ready}/${row.targets.length} 镜已通过` : '';
  return `<details class="iw-card" data-iw-item="${item.id}" data-state="${state}" ${expanded ? 'open' : ''}>
    <summary>
      <span class="chip ${closed ? 'green' : state === 'history' ? 'plain' : ['dispatched', 'verify'].includes(state) ? 'blue' : 'amber'}">${name}</span>
      <span class="iw-summary"><strong>${esc(item.note)}</strong>
        <span class="hint">问题 #${item.id} · ${originLabel(row)} · ${issueTime(row)} · ${esc(item.assignee || '待指派')}${count}</span></span>
    </summary>
    <div class="iw-content">
      ${active ? issueWorkflow(state, row.composition_id) : ''}
      <div class="iw-actions">
        ${item.current ? iwButton('locate', '定位原问题') : ''}
        ${closed ? `<span class="hint">${esc(item.resolver || '已注销')} · ${esc(item.resolved_at)}</span>` : ''}
        ${closed && row.verified_job_id ? iwButton('verified', `回看复核版 #${row.verified_job_id}`) : ''}
        ${closed && item.current && writable ? iwButton('reopen','重新打开') : ''}
        ${active && row.dispatched && writable ? iwButton('cancel','撤销派发') : ''}
      </div>
      ${!item.current ? '<p class="hint">原产物已变化。请在可用版本重新标记。</p>' : ''}
      ${active && !row.dispatched && writable ? choices(row) : ''}
      ${active && !row.dispatched && !writable ? '<p class="hint">待审核人员选择返工镜头。</p>' : ''}
      ${active && row.dispatched ? taskRows(row) : ''}
      ${active && row.dispatched ? `<div class="iw-actions">
        <span class="hint">${row.verification ? '对照原标注与新版，确认问题是否消失。'
          : canCompose(row) ? '替换镜头已审，请在成片中心合成包含全部替换镜头的新版。'
          : '工作台可导入或生成新版本。这里跟踪同镜的候选，是否修好由审核人判断。'}</span>
        ${canCompose(row) && submit ? iwButton('compose','去合成新版',true) : ''}
        ${row.verification ? iwButton('compare',`对照复核 · #${row.verification.job_id}`,true) : ''}
      </div>` : ''}
    </div></details>`;
}

export function shotIssueBanner(row, target, submit) {
  const open = row.dispatched && !row.issue.resolved_at && row.issue.current && target?.available;
  return `<div class="iw-actions">
    <span class="chip blue">问题 #${row.issue.id} · ${issueLabels[issueState(row)]}</span>
    <span class="hint">${originLabel(row)} · ${issueTime(row)} · ${esc(row.issue.assignee || '待指派')}</span>
    ${open ? `<span class="hint">${progress(target)}</span>` : ''}
    </div><p>${esc(row.issue.note)}</p>
    <div class="iw-actions">
      ${iwButton('track','查看返工进度')}
      ${open && submit ? iwButton('import','导入替换版') +
        iwButton(`generate="${target.shot_id}"`,'按问题返工',true) : ''}
    </div>`;
}
