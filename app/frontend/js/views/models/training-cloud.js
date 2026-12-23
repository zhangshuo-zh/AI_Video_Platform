/** Cloud and local views use the same evidence cards, labels and cost units. */
import { escapeHtml as esc } from '../../util.js';
import { auditPayload } from './training-review.js';

const price = micros => '¥'+(micros/1e6).toFixed(4);
const memory = mib => (mib/1024).toFixed(2)+' GiB';
export function executionPicker(node) {
  return node?`<label class="ls-node">执行位置<select data-cloud>
    <option value="">本机训练</option>
    <option value="${esc(node.profile)}">云端三档 · ${esc(node.profile)}</option>
    <option value="adaptive/${esc(node.profile)}" data-adaptive>云端纠偏 · 双种子强度评测</option>
    </select></label>`:'';
}

export function sweepRequest(host,plan,assets) {
  const selected=host.querySelector('[data-cloud]')?.value;
  const adaptive=!!selected?.startsWith('adaptive/');
  const profile=adaptive?selected.split('/')[1]:selected;
  if(!profile) return plan;
  return {cloud:true,...(adaptive?{adaptive:true}:{}),profile,plan,review:auditPayload(host,assets)};
}

export function confirmUpload(payload,proof) {
  const detail=payload.adaptive?'200 / 300 步，每档 0.50、0.65、0.80，两组种子，36 次本机图像审核。':'';
  return `${detail}将 ${payload.plan.samples.length} 张训练图、标注及 3 条出图提示词发送到 ${payload.profile}，按 ${price(proof.hourly_micros)} / 小时计时。云端保留输入、权重及对照图。3 张留出图仅在本机评分。确认开始训练并生成 ${proof.images??(payload.adaptive?42:12)} 张图吗？`;
}

export function forecast(data,plan,adaptive=false) {
  const node=data.cloud;
  if(!node) return '云端节点配置已失效，请刷新页面。';
  const prev=data.tasks.find(t=>t.cloud_run?.profile===node.profile && !!t.cloud_run.adaptive===adaptive && t.plan?.base===plan.base &&
    t.plan.rank===plan.rank && t.plan.resolution===plan.resolution && t.plan.steps===plan.steps)?.cloud_run;
  return `<strong>云端训练 + 对照出图 · ${price(node.hourly_micros)} / 小时</strong>
    <div>${prev?`上次同配置 ${Math.round(prev.seconds)} 秒 · 按现价约 ${price(prev.seconds*node.hourly_micros/3600)} · 训练峰值 ${memory(prev.train.peak_mib)}`:'暂无同配置云端记录，预检会核对可用显存。'}</div>
    <small>${adaptive?'200 / 300 步 × 0.50、0.65、0.80 × 两组种子。含 6 张底模共 42 张，本机复核 36 张。':'三档共用底模对照。'}请留出正面、侧身、表情各一张，去「诊断」选本机视觉模型。</small>
    <button class="btn sm" data-op="setup-vision" type="button">设置本机审核 →</button>`;
}

export function meter(run, status) {
  if(!run) return '';
  return `<div class="ls-meter"><div class="ls-head"><b>云端 · ${esc(run.train.device.name)}</b>
    <strong>${price(run.cost_micros)} · ${status==='known'?'机时折算，实付见账单':'待对账'}</strong></div>
    <div>训练 ${run.train.seconds.toFixed(1)} 秒 / 峰值 ${memory(run.train.peak_mib)}　出图 ${run.render.seconds.toFixed(1)} 秒 / 预留峰值 ${memory(run.render.reserved_mib)}　等待 ${run.gap_seconds.toFixed(1)} 秒</div>
    <small>整轮 ${run.seconds.toFixed(1)} 秒 × ${price(run.hourly_micros)} / 小时。下方各步为累计值，未含实例其他空闲时间。</small></div>`;
}

export function scoreLine(point) {
  const s=point.comparison?.scores, tick=point.timing;
  if(!s&&!tick) return '';
  return `<div class="ls-score" data-score="${point.steps}">
    ${tick?`<span>累计 ${tick.seconds.toFixed(1)} 秒 · ${memory(tick.peak_mib)}</span>`:''}
    ${s?`<b>角色相符 ${s.identity.match}/${s.identity.total}</b>
      <span>不符 ${s.identity.mismatch} · 待核 ${s.identity.uncertain}</span>
      <span>关键项 ${s.required.match}/${s.required.total}</span>
      <span>距训练图 ${s.nearest} · 跨提示词 ${s.separation}</span>`:''}</div>`;
}

export const explanation='角色分统计三组脸、头发、头饰、服装的相符项。两项距离均为最小像素平均绝对差（0–255），≤4 提示疑似复刻或雷同，数值较高仍需人工查看。';
