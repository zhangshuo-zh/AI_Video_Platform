/** 模型登记和作业使用不同字段。运行位置是身份的一部分，界面显示名不参与匹配。 */
import { estimateMicros, validEstimate, quoteMoney, fixed } from '../model-submission.js';

export const modelName = row => row.display_name || row.model_label || row.model_code || row.provider_label || row.provider;
export const routeKey = row => JSON.stringify([row.capability, row.backend, row.provider, row.model_code]);
export const fromJob = job => routeKey({capability:job.capability, backend:job.execution_mode,
  provider:job.provider_code, model_code:job.model_code});
export const nodeName = n => n.display_name || n.engine_code + ' #' + n.id;
export function hostLabel(n) {
  return ({local:'本机', autodl:'AutoDL', colab:'Colab', runpod:'RunPod', vast:'Vast.ai'})[n.cloud_provider] || '手工接入';
}
export function hostGroup(n) {
  if (!n.enabled) return 'off';
  if (!n.cloud_provider || n.cloud_provider === 'manual') return 'manual';
  return n.cloud_provider === 'local' ? 'local' : 'cloud';
}
export const jobCost = sample => {
  const actual = sample.actual_cost_micros;
  if (actual != null && sample.currency) return '实付 ' + quoteMoney(actual, sample.currency);
  if (sample.rental_micros != null) return '当时租金估算 ' + quoteMoney(sample.rental_micros,sample.rental_currency);
  if (sample.execution_mode==='cloud' && sample.currency && sample.cost_micros != null)
    return '当时报价 ' + quoteMoney(sample.cost_micros,sample.currency);
  return '费用未记录';
};

// 选定一个计价档单独试算，绝不把不同币种或输入、输出 token 的价目相加。
export function quoteFor(price, quantity) {
  if (!price) return '';
  const estimate = {quantity, unit:price.unit, unit_price_micros:price.amount_micros,
    currency:price.currency,source:price.source};
  if (!validEstimate(estimate)) return '';
  const amount = estimateMicros(estimate);
  return Number.isSafeInteger(amount) ? quoteMoney(amount,estimate.currency) : '';
}
export function hourlyFor(rate, seconds, currency) {
  const us = fixed(seconds,3), micro = fixed(rate,6);
  if (!us || us>604800000 || !micro || micro>1e12) return '';
  const amount = (BigInt(us)*BigInt(micro)+1800000n)/3600000n;
  return amount<=BigInt(Number.MAX_SAFE_INTEGER) ? quoteMoney(Number(amount),currency) : '';
}

export const serviceModel = row => row.backend==='local' && ['comfyui','ollama','draw_things'].includes(row.provider);
export function trialProblem(row, node, options) {
  if (row.registered && !row.enabled) return '请先启用该登记';
  if (row.backend==='remote') return '远程自建登记需要配置可执行路线';
  if (!row.model_code) return '尚无可试用的模型规格';
  if (serviceModel(row) && !node?.enabled) return '请先选择启用中的实例';
  if (!row.registered && row.provider!=='comfyui') return '明确试用此模型需要先登记';
  if (!options) return '执行路线暂时无法读取';
  const option=options.find(o=>o.capability===row.capability && o.backend===row.backend &&
    o.provider===row.provider && o.model===row.model_code);
  if (!option) return '当前无可提交路线，请核对登记和引擎';
  if (option.models?.length && !option.models.some(spec=>spec.code===row.model_code))
    return '该模型尚未登记参数规格';
  if (['missing','unconfigured'].includes(option.health_state)) return '请先补齐引擎环境或密钥';
  return '';
}

export function trialMatch(trial, body) {
  if (!trial) return true;
  if (trial.release && (body.params?.lora!==trial.release.lora || body.params?.checkpoint!==trial.release.checkpoint ||
      body.params?.workflow_json?.trim())) return false;
  return body.project_id===trial.projectId && fromJob(body)===trial.route &&
    !body.shot_id && !body.episode_id && (body.engine_instance_id || null)===(trial.nodeId || null);
}
export function trialDraft(row,node,pid,prompt,letter,onSubmitted) {
  return {projectId:pid,capability:row.capability,prompt,template:{capability:row.capability,
    execution_mode:row.backend,provider_code:row.provider,model_code:row.model_code,params:{}},
    modelTrial:{projectId:pid,route:routeKey(row),letter,name:modelName(row),
      nodeId:serviceModel(row)?node?.id:null,
      location:node ? hostLabel(node)+' · '+nodeName(node) : '', onSubmitted}};
}
export function candidate(row, nodes, samples, previous) {
  const key=routeKey(row);
  const history=samples.filter(j=>fromJob(j)===key);
  const instances=row.backend==='local' ? nodes.filter(n=>n.engine_code===(row.engine_code || row.provider)) : [];
  // 服务型引擎允许指定实例，其余路线由服务端选择，绝不把 A 机的证据贴给 B 机。
  const selectable=serviceModel(row);
  const recent=history.find(j=>instances.some(n=>n.enabled && n.id===j.engine_instance_id));
  const preferred=instances.find(n=>n.enabled && n.id===recent?.engine_instance_id) || instances.find(n=>n.enabled);
  const nodeId=selectable ? (previous && Object.hasOwn(previous,'nodeId') ? previous.nodeId : preferred?.id ?? null) : null;
  const node=instances.find(n=>n.id===nodeId);
  const jobs=history.filter(j=>!selectable || (j.engine_instance_id ?? null)===nodeId);
  const sample=jobs.find(j=>j.id===previous?.jobId) || jobs[0];
  return {key,row,node,nodeId,instances,history,jobs,sample,jobId:sample?.id};
}
