/** 模型定位只交接编号和能力维度，禁止在这里改配置、试跑或探测。 */
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { openPipelineRun } from './pipeline-links.js';

let handoff;
const allowed = () => store.can('system:config') && !store.switchingProject && !store.pendingEpisodeWrite;
const matches = ref => ref && ref.user === store.user && ref.pid === store.currentId && ref.episode === store.currentEpisodeId;

export function openModelTarget({sub=0, capability, backend, provider, model, model_code, instance_id}, origin) {
  if (!allowed() || !Number.isInteger(sub) || sub<0 || sub>5) return false;
  const ref = { user:store.user, pid:store.currentId, episode:store.currentEpisodeId };
  const back = origin || (matches(handoff) ? handoff.back : undefined);
  const target = {sub, capability, backend, provider, model:model ?? model_code, model_code:model_code ?? model, instance_id};
  return gotoEntry({module:'models', sub, onEnter(){
    if (matches(ref)) handoff={...ref, target, back};
  }});
}

export function modelTarget(sub, signal) {
  const ref=handoff;
  if (!allowed() || !matches(ref) || ref.target?.sub!==sub) return null;
  // 挂载前被第二次导航取代时，不让下一次普通访问继承未完成的定位。
  signal?.addEventListener('abort',()=>{
    if (handoff===ref && ref.target) handoff=undefined;
  },{once:true});
  return ref.target;
}

export function clearModelTarget(id) {
  if (id!=='models' || !matches(handoff)) handoff=undefined;
  else if (handoff) handoff.target=null;
}

export function modelReturnLabel() {
  const r=matches(handoff) && handoff.back;
  if (!r || !allowed()) return '';
  if (r.module==='monitor') return `返回监控 · 实例 #${r.instance_id}`;
  if (!store.can('job:read')) return '';
  if (r.module==='pipeline') return `返回产线 #${r.id}`;
  if (r.module==='generate') return `返回作业 #${r.job_id}`;
  return '';
}

let monitorInstance;
export function takeMonitorInstance() {
  const ref=monitorInstance;
  monitorInstance=null;
  return allowed() && matches(ref) ? ref.instance_id : null;
}

export function modelReturn() {
  const r=matches(handoff) && handoff.back;
  if (!r || !allowed()) return;
  if (r.module==='pipeline' && store.can('job:read')) return openPipelineRun(r);
  if (r.module==='generate' && store.can('job:read')) return gotoEntry({module:'generate',sub:0,job_id:r.job_id});
  if (r.module==='monitor') return gotoEntry({module:'monitor',onEnter(){
    if (matches(handoff)) monitorInstance={...handoff,instance_id:r.instance_id};
  }});
}
