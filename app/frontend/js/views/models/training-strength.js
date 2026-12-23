/** All trial thumbnails and tags follow one immutable reference / view / seed selection. */
import {escapeHtml as esc} from '../../util.js';
import {dimensions} from './training-review.js';

const strength = pct=>(pct/100).toFixed(2);
const select=(value,label,pressed,attrs)=>`<button class="btn sm" type="button" ${attrs}="${value}" aria-pressed="${pressed}">${label}</button>`;

export function strengthSummary(task) {
  if(!task.cloud_run?.adaptive) return '';
  const pick=task.strength_pick;
  const done=task.points.length===2&&task.points.every(p=>p.comparison?.audit?.grid);
  const label=pick?`${pick.stable?'跨种子建议':'优先复核'} · ${pick.steps} 步 × ${strength(pick.pct)}`:
    done?'证据不足，暂无强度建议':'两档审核完成后给出建议';
  return `<div class="ls-head ls-pick"><b>${label}</b><span>下方为 0.80 第一组得分 · 正式入库要求 0.80 两组通过并人工确认</span></div>`;
}

export function seedControls(points, seed) {
  const ready=points.filter(Boolean);
  if(!ready.some(p=>p.comparison?.audit?.grid)) return '';
  const both=ready.every(p=>p.comparison?.audit?.grid);
  return `<div class="ls-summary ls-seeds"><b>强度评测</b>
    ${both?[0,1].map(i=>select(i,'种子 '+(i?'B':'A'),seed===i,'data-seed-set')).join(''):'旧对照仅有种子 A'}
    <span>两栏可分别切换强度，得分合计两组种子，图片与标签跟随当前种子。</span></div>`;
}

export function strengthSelection(point, pct, seed, view) {
  const grid=point.comparison?.audit?.grid;
  if(!grid) return null;
  const active=grid.levels.find(r=>r.pct===pct)||grid.levels.at(-1);
  const trial=active.trials[seed];
  const issue=active.views[view];
  const gaps=issue.missing.map(k=>dimensions[k]).concat(issue.similar?['图像距离异常']:[]);
  const choice=grid.views[view];
  const note=choice?`本视角建议 ${strength(choice)}`:'本视角暂无稳定档';
  const hint=grid.recommended?`三视角建议 ${strength(grid.recommended)}`:grid.inspect?
    `暂无全项通过 · 先复核 ${strength(grid.inspect)}`:'证据不足，暂不推荐';
  return {trial,indices:trial.indices[view],label:strength(active.pct),parent:point.task.id,
    markup:`<div class="ls-levels" role="group" aria-label="LoRA 强度">
    ${grid.levels.map(r=>select(r.pct,`<strong>${strength(r.pct)}</strong><span>角色 ${r.identity}/24</span>
      <span>关键 ${r.required}/${r.total}</span>`,r===active,'data-strength')).join('')}</div>
    <div class="ls-score" data-strength-note><b>${hint}</b><span>${note}</span>
    <span>待核 ${active.uncertain} · 距训练图 ${active.nearest} · 跨种子 ${issue.gap}</span></div>`,
    warning:gaps.length?`双种子需复核 · ${esc(gaps.join('、'))}`:'当前视角两组关键项均相符，仍需目视核对'};
}
