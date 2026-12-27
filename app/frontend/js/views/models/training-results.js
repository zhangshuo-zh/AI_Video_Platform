import { queueBoard, progressBar, jobLink, diffLabels } from './training-queue.js';
import {profileLab} from './training-profile-lab.js';
import { duration, escapeHtml as esc } from '../../util.js';
import { JOB_ACTIVE, jobTone } from '../../validation.js';
import { checkpointList, compareCaution, gib } from '../../workspace/training-plan.js';
import { trialDraft } from '../../workspace/model-selection.js';
import { gotoEntry } from '../../goto.js';
import { loadComfyCheckpoints } from '../../comfyui.js';
import { comparisonImages,dimensionTags,evidence } from './training-review.js';

import { strengthSummary, strengthSelection, seedControls } from './training-strength.js';
import { meter, scoreLine, explanation } from './training-cloud.js';

const names = {queued:'排队中',starting:'准备中',running:'运行中',succeeded:'完成',failed:'失败',
  cancelled:'已取消',cancel_requested:'取消中',needs_attention:'需确认'};
const chip = s => `<span class="chip ${jobTone(s)}">${esc(names[s]||s)}</span>`;
const active = t => JOB_ACTIVE.includes(t?.status);
const action=(op,label,fields,more='')=>`<button type="button" class="btn sm ${more}" data-op="${op}" ${fields}>${label}</button>`;
const title=p=>`#${p.task.id} · ${p.steps?p.steps+' 步':'末步'} · ${p.task.name}`;
const tier=p=>p.tier==='release'?'正式版':p.tier==='trial'?'试验版':'候选';
const viewName=['正面','侧身','表情'];
function buttons(task) {
  const fields=`data-id="${task.id}"`;
  return jobLink(task.id)+action('logs','日志',fields)+(['queued','starting','running'].includes(task.status)?action('cancel','取消',fields):'')+
    (['failed','cancelled'].includes(task.status)?action('retry','重新排队',fields):'');
}
function controls(p, compact=false) {
  const c=p.comparison, ok=c?.status==='succeeded';
  const fields=`data-id="${p.task.id}" data-step="${p.step}" data-compare="${c?.id||0}"`;
  if(p.tier==='release') return action('use','去生成 →',fields,'primary');
  if(active(c)) return chip(c.status);
  if(compact && ok) return action('review',p.tier?'查看审核 →':'核对并入库 →',fields);
  const actions=p.task.cloud_run?.adaptive?action('recheck-grid','复核三档强度',fields):
    action('compare',ok?'重做普通对照':'生成同种子对照',fields)+action('audit','多维审核',fields);
  return actions+
    (ok && !p.approved?action('approve','保存试验版',fields,'primary'):'')+
    (ok && c.eligible && p.tier==='trial'?action('release','发布正式版',fields,'primary'):'');
}
function summary(t) {
  const p=t.plan;
  const elapsed=t.elapsed_ms?(t.cloud_run?'本机任务耗时 '+duration(t.elapsed_ms)+'（含轮询，不计价）':duration(t.elapsed_ms)):'';
  const memory=t.mps_bytes?'MPS '+gib(t.mps_bytes):t.rss_kb?'RSS '+gib(t.rss_kb*1024):'';
  return `<article tabindex="-1" class="card wb-task" data-training="${t.id}" data-state="${esc(t.status)}">
    <header class="ls-head"><h3>#${t.id} · ${esc(t.name)}</h3>${chip(t.status)}
    <span>${t.execution_mode==='cloud'?'云端':'本机'} · ${p?esc(p.base)+' · '+p.samples.length+' 张 · '+p.steps+' 步 · Rank '+p.rank+' · '+p.resolution+' px':''}</span>
    ${t.points.some(pt=>pt.comparison?.samples?.length===3)?action('correct-set','新建纠偏草稿',`data-id="${t.id}"`):''}
    ${p?action('reuse','复用方案',`data-id="${t.id}"`):''}${buttons(t)}</header>
    ${progressBar(t)}
    ${t.error_message?`<p class="wb-warning">${esc(t.error_message)}</p>`:''}
    <small>${[t.created_at,elapsed,memory].filter(Boolean).map(esc).join(' · ')}</small>
    ${meter(t.cloud_run,t.billable_status)}${strengthSummary(t)}
    ${t.points.map(pt=>{
      const c=pt.comparison;
      return `<section tabindex="-1" class="ls-check" data-point="${t.id}-${pt.step}">
        <div class="wb-line"><b>${pt.steps?pt.steps+' 步':'最终权重'}</b>
        <span class="chip ${pt.tier==='release'?'green':pt.tier?'amber':'gray'}">${tier(pt)}</span>
        ${c?`对照 #${c.id} ${chip(c.status)} ${buttons(c)}`:'未对照'}
        <div class="ls-row-actions">${action('pair','对比此档',`data-id="${t.id}" data-step="${pt.step}"`)}${controls({...pt,task:t})}</div></div>
        ${progressBar(c)}
        ${scoreLine(pt)}
        ${pt.approved?`<small>${esc(pt.approved)} · ${pt.tier==='release'?'已冻结审核证据':'仅限对照，完成多维审核并人工确认后才能用于生成'}</small>`:''}
        ${c?.error_message?`<p class="wb-warning">${esc(c.error_message)}</p>`:''}
        ${c?.status==='succeeded'?`<details class="ls-proof"><summary>查看对照证据 · ${c.eligible?'自动审核通过':c.audit?'需复核':'普通对照'}</summary>${evidence(c)}</details>`:''}
      </section>`;
    }).join('')}</article>`;
}
function pane(p,side,points,view,assets,pct,seed){
  const t=p.task, c=p.comparison;
  const index=c?.samples?view:0;
  const sample=c?.samples?.[index];
  const selection=strengthSelection(p,pct,seed,index);
  const row=(selection?.trial??c?.audit)?.rows?.[index];
  const option=x=>`<option value="${x.key}" ${x.key===p.key?'selected':''}>${esc(title(x))} · ${tier(x)}</option>`;
  const first=t.plan?.samples?.[0];
  const trainingRef=points.length===1 && !sample && !first?.crop &&
    assets.some(x=>x.ref===first?.ref && x.asset===first?.asset)?first.ref:'';
  const metrics=t.plan?`${esc(t.plan.base)} · ${t.plan.resolution} px · Rank ${t.plan.rank} · 种子 ${selection?.trial.seeds[index]??t.plan.seed+(sample?index+1:0)}`:'配置未记录';
  return `<article data-side="${side}">
    <header class="ls-line"><b>${side}</b><select aria-label="检查点 ${side}" data-point-picker="${side}">${points.map(option).join('')}</select></header>
    <small>${metrics}</small>${selection?.markup??scoreLine(p)}
    ${c?.status==='succeeded'?`${comparisonImages(c,index,{trainingRef,selection})}
        <p>${esc(sample?.caption||first?.caption||'提示词未记录')}</p>
        ${row?`${dimensionTags(row)}
          <p>${selection?selection.warning:esc(c.eligible?'自动审核通过，仍需人工复核':c.audit.flags?.join(' · ')||'证据不足，请核对审核记录')}</p>`:'<p>普通对照只供选型，发布需三组独立留出图。</p>'}`:
      `<p class="ls-empty">${c?'对照'+esc(names[c.status]||c.status):'这档还没有对照图。'}</p>`}
    <div class="wb-line">${controls(p,true)}</div></article>`;
}

export function resultDesk(host,current,enter,endpoint,signal){
  const lab=profileLab(host,endpoint,signal);
  const q=s=>host.querySelector(s);
  const grid=q('[data-comparator]'), board=queueBoard(host,current,summary);
  let lastPoints;
  let A,B,view=0,seed=0;
  const levels={A:80,B:80};
  function paint(){
    const points=checkpointList(current().tasks);
    const a=points.find(p=>p.key===A)||points[0];
    const b=points.find(p=>p.key===B)||points.find(p=>p.task.id===a?.task.id && p.key!==a?.key)||points.find(p=>p.key!==a?.key);
    if(!a) {lab(null,null,0,0,levels);grid.innerHTML='<p class="ls-empty">完成训练后，在这里选择两个检查点进行同种子对比。</p>';return;}
    A=a.key;B=b?.key;
    if([a,b].some(p=>p&&!p.comparison?.audit?.grid)) seed=0;
    const multi=[a,b].some(p=>p?.comparison?.samples);
    grid.innerHTML=`<header class="ls-head"><h2>检查点对比</h2>
        ${multi?viewName.map((v,i)=>`<button type="button" class="btn sm" data-angle="${i}" aria-pressed="${i===view}">${v}</button>`).join(''):''}</header>
      ${diffLabels(a,b)}
      ${seedControls([a,b],seed)}
      <div class="ls-columns">${pane(a,'A',points,view,current().assets,levels.A,seed)}${b?pane(b,'B',points,view,current().assets,levels.B,seed):''}</div>
      ${[a,b].some(p=>p?.comparison?.scores)?`<small>${explanation}</small>`:''}
      <p data-caution>${!b?'本项目只有一份权重。下次可选「三档对比」，一轮保留多个检查点。':
        a===b&&a.comparison?.audit?.grid&&levels.A!==levels.B?'同一权重 · 对比不同强度。':
        a===b?'两栏选择了同一份权重。':compareCaution(a,b)}</p>`;
    lab(a,b,view,seed,levels);
  }
  grid.onchange=e=>{
    if(e.target.dataset.pointPicker==='A') A=e.target.value;
    else if(e.target.dataset.pointPicker==='B') B=e.target.value;
    else return;
    const side=e.target.dataset.pointPicker;
    paint();
    grid.querySelector('[data-point-picker="'+side+'"]')?.focus({preventScroll:true});
  };
  grid.onclick=e=>{
    const el=e.target.closest('[data-angle],[data-strength],[data-seed-set]');
    if(!el) return;
    const {angle,strength,seedSet}=el.dataset;
    const side=el.closest('[data-side]')?.dataset.side;
    if(angle!=null) view=Number(angle);
    else if(seedSet!=null) seed=Number(seedSet);
    else levels[side]=Number(strength);
    paint();
    const focus=side?`[data-side="${side}"] [data-strength="${strength}"]`:
      angle!=null?`[data-angle="${angle}"]`:`[data-seed-set="${seedSet}"]`;
    grid.querySelector(focus)?.focus({preventScroll:true});
  };
  function focus(key,job){
    enter(3);
    return board.locate(key,job);
  }
  function pair(key){
    const points=checkpointList(current().tasks);
    const a=points.find(p=>p.key===key);
    if(!a)throw Error('该检查点已变化，请刷新后核对。');
    A=key;
    B=(points.find(p=>p.task.id===a.task.id && p.key!==key && p.comparison?.status==='succeeded')||
       points.find(p=>p.key!==key))?.key;
    view=seed=0;
    levels.A=levels.B=80;
    enter(2);
    paint();
    grid.querySelector('[data-point-picker=A]')?.focus({preventScroll:true});
    grid.scrollIntoView({block:'start'});
  }
  function refresh(){
    const d=current(), points=checkpointList(d.tasks);
    q('[data-counter="2"]').textContent=points.length||'';
    q('[data-counter="3"]').textContent=d.tasks.length||'';
    q('[data-counter="1"]').textContent=d.supplements.filter(x=>x.status==='pending').length||'';
    board.render(d.tasks,points);
    // 仅进度变化时保留图片、对照操作焦点、强度和本机复核输入。
    const stamp=JSON.stringify([d.tasks.filter(t=>t.points.length),d.assets],(k,v)=>k==='progress'?undefined:v);
    if(lastPoints!==stamp){paint();lastPoints=stamp;}
  }
  return {refresh,focus,pair,board};
}

export async function tryReleased(data,key,pid,valid) {
  const p=checkpointList(data.tasks).find(item=>item.key===key);
  if(p?.tier!=='release'||!p.approved||!p.task.plan) throw Error('仅限已发布且有训练配置的正式版。');
  const plan=p.task.plan, checkpoint=data.bases_files[plan.base];
  const pick=document.querySelector('#wb-jobs [data-trial-node]');
  const node=data.local_nodes.length===1? data.local_nodes[0]:data.local_nodes.find(n=>n.id===Number(pick?.value));
  if(!data.local_nodes.length) throw Error('请先在引擎管理启用本机 ComfyUI。');
  if(!node) {
    document.querySelector('#wb-panel [data-stage="3"]')?.click();
    pick?.focus();
    throw Error('请先选择本次试用的本机 ComfyUI 实例。');
  }
  const installed=await loadComfyCheckpoints({instanceId:node.id,force:true});
  if(!valid()) return;
  if(pick&&pick.value!==String(node.id)) throw Error('试用实例已变化，请重新核对。');
  if(!installed.ok||!installed.loras_probed||!installed.loras.includes(p.approved)||!installed.checkpoints.includes(checkpoint))
    throw Error('当前本机实例未核验到底模或正式版 LoRA，请先检查实例和权重。');
  const row={capability:'image',backend:'local',provider:'comfyui',model_code:'comfyui-workflow',display_name:title(p)};
  const draft=trialDraft(row,{...node,cloud_provider:'local'},pid,plan.samples[0].caption,'LoRA');
  draft.params={checkpoint,lora:p.approved,lora_strength:0.8,seed:plan.seed,width:plan.resolution,height:plan.resolution};
  draft.template.params=draft.params;
  draft.modelTrial.release={key,checkpoint,lora:p.approved};
  gotoEntry({module:'generate',project_id:pid,sub:0,jobPrefill:draft});
}
