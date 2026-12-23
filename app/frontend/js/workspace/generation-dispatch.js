/** 单镜和编排共用预检参数。多镜先检查整组，再按选择顺序入队。 */
import { api } from '../api.js';
import { confirmDanger, escapeHtml as esc } from '../util.js';
import { newSubmissionKey } from '../submission.js';
import { estimateMicros, quoteMoney } from '../model-submission.js';

export function precheckQuery(body, cloud) {
  const q = { capability:body.capability };
  for (const k of ['execution_mode','provider_code','model_code','engine_instance_id']) {
    if (body[k]) q[k] = String(body[k]);
  }
  if (cloud) q.confirmed_cloud = 'true';
  return q;
}

export function plannedCost(count, cloud, estimate) {
  if (!cloud) return `本地执行 · ${count} 项 · 不计供应商费用`;
  if (!estimate) return `云端执行 · ${count} 项 · 待报价`;
  const unit = estimateMicros(estimate);
  const total = count * unit;
  const amount = Number.isSafeInteger(total) ? quoteMoney(total, estimate.currency) : '金额超出范围';
  return `云端 · ${count} × ${quoteMoney(unit,estimate.currency)} · 预计 ${amount}`;
}

export async function verifyShots(episodeId, shots) {
  const latest = new Map((await api.shots(episodeId)).map(s => [s.id,s]));
  for (const shot of shots) {
    const row = latest.get(shot.id);
    if (!row || row.revision !== shot.revision || row.seq !== shot.seq) {
      throw new Error(`第 ${shot.seq} 镜已变化，请重新读取分镜再编排。`);
    }
  }
}

export async function dispatchPlan({ body, shots, scope, active, progress, receipt }) {
  const cloud = body.execution_mode === 'cloud';
  const quote = plannedCost(shots.length, cloud, body.estimate);
  if (cloud && (!body.user_confirmed_cloud || !body.estimate ||
      !Number.isSafeInteger(estimateMicros(body.estimate) * shots.length))) throw new Error('请逐镜核对有效报价。');
  const tasks = [];
  const q = precheckQuery(body, cloud);
  for (const shot of shots) {
    if (!active()) return;
    const label = `第 ${shot.seq} 镜`;
    if (!shot.prompt.trim()) throw new Error(label + '缺少提示词。');
    if (shot.prompt.length > 8000) throw new Error(label + '的提示词超过 8000 字。');
    progress(`预检 ${tasks.length+1} / ${shots.length} · ${label}`);
    const check = await api.precheckShot(shot.id, q);
    const blocked = check.items.filter(i => i.level === '阻塞');
    if (blocked.length) throw new Error(`${label}预检阻塞 · ${blocked.map(i => i.text).join('；')}`);
    const warning = check.items.filter(i => i.level === '警告').map(i => i.text).join('；');
    tasks.push({ shot, label, warning, payload:{ ...body, shot_id:shot.id, expected_shot_revision:shot.revision, prompt:shot.prompt.trim(),
      idempotency_key:newSubmissionKey() } });
  }
  const route = esc([body.provider_code,body.model_code].join(' / '));
  const detail = t => `<p><b>${t.label}</b> · ${esc(t.payload.prompt.slice(0,100))}${t.payload.prompt.length > 100 ? '…' : ''}
    ${t.warning ? `<br>提醒 · ${esc(t.warning)}` : ''}</p>`;
  progress('');
  if (!active() || !await confirmDanger({
    title:`确认编排 · ${shots.length} 项`, scope, danger:false,
    body:`<b>${route}</b><p>${esc(quote)}</p>所有镜头共用模型、参数及已填写的参考图。按以下次序提交，遇错即停。
      ${tasks.map(detail).join('')}`,
    okText:cloud ? '逐镜确认费用' : `确认提交 ${shots.length} 项`,
  })) return;
  if (cloud) {
    for (const t of tasks) {
      if (!active() || !await confirmDanger({
        title:`确认计费 · ${t.label}`, scope, charge:true, danger:false,
        body:`${route}${detail(t)}<p>${esc(plannedCost(1,true,body.estimate))} · ${esc(body.estimate.source)}</p>全部确认后开始提交，取消则整组不提交。`,
        okText:'确认本镜费用',
      })) return;
    }
  }
  if (!active()) return;
  await verifyShots(body.episode_id, shots);
  for (const [i,t] of tasks.entries()) {
    if (!active()) return;
    progress(`提交 ${i+1} / ${tasks.length} · ${t.label}`);
    let job;
    try {
      job = await api.submitJob(t.payload);
    } catch (err) {
      receipt(t.shot, null, err);
      return;
    }
    if (!job?.id) { receipt(t.shot, null, { outcomeUnknown:true }); return; }
    receipt(t.shot, job);
  }
}
