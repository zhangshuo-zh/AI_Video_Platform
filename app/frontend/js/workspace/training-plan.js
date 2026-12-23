/** Creation and restore share the same step limits. Never turn missing device data into a zero price. */
import { hourlyFor } from './model-selection.js';

export const presets = {
  pilot:{label:'小样验证',steps:56,save_every:0,resolution:512,rank:8},
  sweep:{label:'三档对比',steps:300,save_every:100,resolution:512,rank:8},
  detail:{label:'细节训练',steps:500,save_every:0,resolution:768,rank:16},
};
export function stepsFor(steps, interval) {
  if (!Number.isInteger(steps)||steps<1||steps>5000||!Number.isInteger(interval)||interval<0||
      interval>=steps || interval && Math.floor((steps-1)/interval)>5) return [];
  const points=[];
  if(interval) for(let i=interval;i<steps;i+=interval) points.push(i);
  return [...points,steps];
}
const median = values => {
  const list=values.filter(n=>Number.isFinite(n)&&n>0).sort((a,b)=>a-b);
  const m=Math.floor(list.length/2);
  return list.length ? (list[m]+list[list.length-1-m])/2 : null;
};
export const gib = bytes => (bytes/2**30).toFixed(2)+' GiB';
export function trainingBudget(tasks, plan, host, rate, manual) {
  const matches=tasks.filter(t=>t.execution_mode!=='cloud' && !t.cloud_run && t.status==='succeeded' && t.plan?.base===plan.base &&
    t.plan.rank===plan.rank && t.plan.resolution===plan.resolution && t.plan.steps>0 && t.elapsed_ms>0);
  const per=median(matches.map(t=>t.elapsed_ms/t.plan.steps));
  const seconds=per && plan.steps>0 && plan.steps<=5000 ? Math.ceil(per*plan.steps/1000) : null;
  const mps=host.os==='Darwin' ? Math.max(0,...matches.map(x=>x.mps_bytes||0)) : 0;
  const rss=Math.max(0,...matches.map(x=>x.rss_kb||0))*1024;
  const estimate=manual!==''?manual:seconds;
  return {seconds, count:matches.length, mps,rss, quote:estimate?hourlyFor(rate,estimate,'CNY'):'',
    pressure:!!(host.memory_gib && mps && mps>=host.memory_gib*2**29)};
}
export function checkpointList(tasks) {
  return tasks.flatMap(task=>task.points.map(p=>({...p,task,key:task.id+'-'+p.step})));
}
export function compareCaution(a,b) {
  if (!a || !b) return '选择两个已出图的检查点，可对照相同视角。';
  const inputs=p=>{
    const plan=p.task.plan, c=p.comparison;
    if (!plan || c?.status!=='succeeded') return '';
    return JSON.stringify([plan.base,plan.seed,plan.resolution,c.samples?.map(s=>[s.ref,s.caption])||plan.samples[0].caption]);
  };
  if (!inputs(a) || !inputs(b)) return '请先为两档生成对照图。';
  if (inputs(a)!==inputs(b)) return '底模、种子、分辨率或提示词与留出图不同，仅供参考。';
  return a.task.id===b.task.id?'同一轮训练 · 底模、种子和提示词一致':'验证输入一致，跨任务仍需核对训练集与参数。';
}
export function collectRecipe(host, assets) {
  const form=host.querySelector('#wb-plan');
  const plan=Object.fromEntries(new FormData(form));
  for(const key of ['steps','rank','lr','seed','resolution','save_every']) plan[key]=Number(plan[key]);
  plan.samples=[];
  const holdouts=[];
  const cards=Array.from(host.querySelectorAll('.wb-sample'));
  cards.sort((a,b)=>Number(a.dataset.planOrder??1000)-Number(b.dataset.planOrder??1000));
  for(const card of cards){
    const box=card.querySelector('[data-img]'), view=card.querySelector('[data-wb-view]').value;
    if(!box.checked && !view) continue;
    const {asset,ref}=assets[Number(box.dataset.img)];
    const item={asset,ref,caption:card.querySelector('[data-caption]').value.trim()};
    if(view) holdouts.push({...item,view});
    else plan.samples.push({...item,repeat:Number(card.querySelector('[data-repeat]').value)});
  }
  return {plan,holdouts,require_prop:host.querySelector('#wb-prop').checked};
}
