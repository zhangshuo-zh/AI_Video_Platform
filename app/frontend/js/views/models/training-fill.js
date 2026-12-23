import {attributeFields, profileSignoff, readAttributes} from './training-profile.js';
import {disposeMotion, motionEditor, mountMotion, trackMotion} from './training-motion.js';
import { mountRepair, repairAction, repairEditor, repairReview } from './training-repair.js';
import { request, send } from '../../api.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';
import { thumb } from './training-review.js';
import { identityConfirmation, identityPanel, identitySummary, readIdentity, syncIdentity } from './training-identity.js';

const poseModes={none:'不控制 · 沿用主参考',openpose:'OpenPose 骨架',depth:'深度图',combined:'骨架 + 深度图'};
const isSide=slot=>slot==='left'||slot==='right';
const needsDepth=mode=>mode==='depth'||mode==='combined';

function posePanel(options,taken,control,identity,choices) {
  if(!control||!options.some(x=>isSide(x.slot)&&!taken.some(p=>p.slot===x.slot))) return '';
  return `<div class="wb-pose"><label>侧身姿态控制<select id="wb-pose">${Object.entries(poseModes).map(([key,name])=>`<option value="${key}">${name}</option>`).join('')}</select></label>
    <div id="wb-pose-help" hidden>
    ${control.present?'':`<p class="wb-warning">本机缺少 ${esc(control.weight)}。请将权重放到 ComfyUI 的 controlnet 目录后重新诊断，或关闭控制继续补图。</p>`}
    <p>只生成侧身。左为朝画面左站立，右为朝画面右迈步。本机使用 SDXL Union ProMax，不会自动下载。</p>
    <p id="wb-default-guide">仅用主参考，不加载角色 LoRA。请另查脸型、发色、腰饰和佩剑。</p>
    ${identityPanel(identity,choices)}
    <div id="wb-depth-box" hidden><label><span id="wb-depth-label"></span>
      <input id="wb-depth" type="file" accept="image/png"></label>
      <p>每次一个方向。使用 3∶4 竖版灰度 PNG，近白远黑，不能使用留出图或其衍生图。切换方向请重新选图。</p></div></div>
    </div>`;
}

function poseInput(host,target) {
  const mode=host.querySelector('#wb-pose')?.value;
  if(!mode || !target.matches('#wb-pose,[data-slot]')) return;
  const active=mode!=='none', depth=needsDepth(mode);
  const boxes=Array.from(host.querySelectorAll('[data-slot]'));
  if(target.id==='wb-pose'){
    const help=host.querySelector('#wb-pose-help');
    help.hidden=!active;
    host.querySelector('[data-op=fill-queue]').disabled=active&&!!help.querySelector(':scope > .wb-warning');
    host.querySelector('#wb-depth-box').hidden=!depth;
    host.querySelector('[data-op=fill-upload]').disabled=active;
    host.querySelector('#wb-upload').disabled=active;
    host.querySelector('#wb-companion').disabled=active;
    for(const box of boxes){
      if(active) box.dataset.restore??=String(box.checked);
      if(active && !isSide(box.dataset.slot)) {
        box.checked=false;
        box.closest('label').hidden=true;
      } else if(!active && box.dataset.restore!==undefined) {
        box.checked=!box.disabled&&box.dataset.restore==='true';
        box.closest('label').hidden=false;
        delete box.dataset.restore;
      }
    }
    const sides=boxes.filter(b=>isSide(b.dataset.slot)&&!b.disabled);
    if(active && sides.length && !sides.some(b=>b.checked)) sides[0].checked=true;
  }
  const file=host.querySelector('#wb-depth');
  file.value='';
  if(depth){
    const selected=target.checked?target:boxes.find(b=>b.checked&&!b.disabled);
    boxes.forEach(b=>{if(b!==selected) b.checked=false;});
    host.querySelector('#wb-depth-label').textContent=selected?
      `朝画面${selected.dataset.slot==='left'?'左':'右'}的深度图`:'请先选择朝向';
    file.disabled=!selected;
  }
}

const dimensions = {identity:'角色与发色', pose:'姿态与表情', costume:'服装细节', prop:'挂点、遮挡与握持'};
const states = {match:'相符', mismatch:'不符', uncertain:'待核对'};
const profileViews = {front:'正面', left:'朝画面左', right:'朝画面右', other:'非正侧身', unknown:'方向不确定'};
const actions = (op,text,extra='')=>`<button class="btn" type="button" data-op="fill-${op}" ${extra}>${text}</button>`;
const image=(url,title)=>`<figure><a href="${url.split('?')[0]}" target="_blank" rel="noopener"><img loading="lazy" src="${url}" alt="${title}"></a><figcaption>${title}</figcaption></figure>`;

export function suggestions(report,samples,existing) {
  if(!Array.isArray(report.slots))
    return '<p class="wb-warning">当前服务支持诊断，重启更新后的 API 与 Worker 即可启用候选补图。</p>';
  const refs=samples.map((s,i)=>({...s,i})).filter(s=>!s.holdout&&!s.crop);
  if(!refs.length) return '';
  const taken=existing.filter(x=>x.asset===refs[0].asset && x.status!=='rejected');
  const corrected=taken.find(x=>x.slot==='correct'&&x.status==='approved');
  const primary=corrected?.ref || refs.find(s=>report.rows[s.i].tags.view==='正面' && report.rows[s.i].tags.frame==='全身')?.ref;
  const choices=(selected)=>refs.map(s=>`<option value="${esc(s.ref)}" ${selected===s.ref?'selected':''}>#${s.i+1} ${esc(report.rows[s.i].purpose||report.rows[s.i].tags.view)}</option>`).join('');
  const options=[{slot:'correct',label:'先修正选中的正面原图'},...(report.slots||[])];
  return `<details class="wb-fill" open><summary>按缺口补图 · ${report.slots.length} 项建议</summary>
    <p>仅用勾选的训练图作参考。若挂件左右有误，先单独修正正面，审核通过后用新图重新诊断。</p>
    <div class="wb-fields"><label>主参考<select id="wb-anchor">${choices(primary)}</select></label>
    <label>外部补图另用过的参考<select id="wb-companion"><option value="">无</option>${choices()}</select></label></div>
    ${posePanel(options,taken,report.pose_control,report.identity_control,choices)}
    <div class="wb-targets">${options.map(s=>{
      const prev=taken.find(x=>x.slot===s.slot);
      return `<label><input type="checkbox" data-slot="${s.slot}" ${prev?'disabled':s.slot==='correct'?'':'checked'}>${esc(s.label)}${prev?(prev.status==='approved'?' · 已通过':' · 待处理'):''}</label>`;
    }).join('')}</div>
    ${report.guide?.compare?'<label><input id="wb-sides" type="checkbox">已按人物自身左右核对主参考的挂件</label>':''}
    ${options.some(o=>isSide(o.slot))?`<div class="ls-attrs">
      <label><input type="checkbox" id="wb-attrs"> 分项约束 · 单人侧身与佩剑</label>
      <div data-fields hidden>${attributeFields()}<p>仅用于单张侧身导入，或选择深度图和身份参考后本机生成。替代自由提示词，需额外核对三项。</p></div></div>`:''}
    <label>补充人物和道具描述（本机底模建议用英文，留空用角色设定）<textarea id="wb-prompt" maxlength="768" rows="2"></textarea></label>
    <p>沿用表单中的底模和种子，按用途分别排队。本机 ComfyUI 图生图可能出现姿势或外观偏差。</p>
    <div class="wb-line">${actions('queue','生成所选候选')}<span>或单选一项导入</span>
    <input type="file" id="wb-upload" aria-label="选择外部候选图" accept="image/png,image/jpeg,image/webp">${actions('upload','导入待审')}</div>
    <p role="status" id="wb-fill-note"></p></details>`;
}

function candidate(item) {
  const {id,label,name,anchor,ref,proof,job,inspection,guide}=item;
  const source=ref?thumb(ref):'/api/jobs/'+job+'/artifacts/0';
  const compare=inspection?.dimensions;
  const profile=inspection?.profile?.view;
  const checkSide=item.slot==='left'||item.slot==='right';
  const running=['queued','starting','running','cancel_requested'].includes(item.job_status);
  if(item.repair) return `<article class="wb-task wb-candidate" data-candidate="${id}">
    <strong>${esc(name)} · ${esc(label)}</strong>
    ${repairReview(item)}<p role="status" data-fill-status></p></article>`;
  return `<article class="wb-task wb-candidate" data-candidate="${id}">
    <strong>${esc(name)} · ${esc(label)}</strong>
    ${item.pose&&item.pose!=='none'?`<p>姿态控制 · ${esc(poseModes[item.pose]||item.pose)} · 核对鼻尖、肩线和鞋尖的朝向</p>`:''}
    ${identitySummary(item)}
    ${guide?`<p>人物自身左右　${esc(guide)}</p>`:''}
    ${proof?`<div class="wb-pair">${image(thumb(anchor),item.identity?.portrait===anchor?'主参考及头部参考':item.identity?.detail===anchor?'主参考及腰部参考':'主参考')}
      ${item.identity&&item.identity.portrait!==anchor?image(thumb(item.identity.portrait),'头部参考'):''}
      ${item.identity?.detail&&item.identity.detail!==anchor?image(thumb(item.identity.detail),'腰部参考'):''}${image(source,'待审候选')}</div>
      <p>点图看原图，逐项核对可见部分。特写可核对局部，遮挡处不要推断左右。</p>
      ${repairEditor(item)}
      ${motionEditor(item)}
      <div class="wb-targets">${Object.entries(dimensions).map(([key,title])=>`<label>
        <input type="checkbox" data-criterion="${key}">${title}${compare?' · '+(states[compare[key]]||'待核对'):''}</label>`).join('')}</div>
      ${profile?`<p class="wb-warning">单图复核 · ${esc(profileViews[profile]||'方向不确定')}。请对照鼻尖、肩线与鞋尖核对左右，不要仅凭视线判断。</p>`:''}
      ${profileSignoff(item,source.split('?')[0])}
      ${checkSide&&!item.constraints&&!profile?'<p>双图预审若判姿态相符，会再单看候选图检查方向。</p>':''}
      ${inspection?`<p>${esc(inspection.model)} 的结果仅供参考，有分歧请注明目视判断依据。</p>`:''}`:
      `<p>${esc(item.error|| (running?'正在生成，可离开本页':'未获得有效图片，请退回重做'))}</p>`}
    ${running?`<button type="button" class="btn" data-op="cancel" data-id="${job}">取消作业 #${job}</button>`:
      `<textarea aria-label="审核说明" placeholder="退回原因或目视复核依据" maxlength="300" data-reason rows="2"></textarea>
       <div class="wb-line">${proof?actions('inspect','本机预审')+actions('approve','通过并选入','disabled'):''}${actions('reject','退回')}</div>`}
    <p role="status" data-fill-status></p></article>`;
}

export function updateInbox(container,items) {
  const waiting=items.filter(r=>r.status==='pending');
  const history=items.filter(r=>r.status!=='pending');
  const stored=new Map(Array.from(container.querySelectorAll('[data-candidate]'),n=>[n.dataset.candidate,n]));
  const header=container.querySelector('h3');
  header.textContent='训练补图 · 待处理 '+waiting.length;
  const list=container.querySelector('[data-inbox]');
  for(const item of waiting) {
    const prior=stored.get(String(item.id));
    const key=JSON.stringify(item);
    stored.delete(String(item.id));
    if(prior?.dataset.state===key) continue;
    const next=document.createElement('div');
    next.innerHTML=candidate(item);
    const card=next.firstElementChild;
    card.dataset.state=key;
    mountRepair(card,item);
    mountMotion(card,item);
    if(prior) {
      if(prior.querySelector('[data-reason]') && card.querySelector('[data-reason]'))
        card.querySelector('[data-reason]').value=prior.querySelector('[data-reason]').value;
      disposeMotion(prior);
      prior.replaceWith(card);
    } else list.append(card);
  }
  stored.forEach(node=>{disposeMotion(node);node.remove();});
  container.querySelector('[data-history]').innerHTML=history.map(x=>`<p>${esc(x.name)} · ${esc(x.label)} · ${x.status==='approved'?'通过':'退回'}　${esc(x.note)}</p>`).join('')||'暂无记录';
}

export function fillInput(host,target) {
  poseInput(host,target);
  syncIdentity(host,target);
  if(target.id==='wb-attrs'){
    host.querySelector('.ls-attrs [data-fields]').hidden=!target.checked;
    host.querySelector('#wb-prompt').disabled=target.checked;
  }
  if(target.matches('[data-criterion],[data-special]')){
    const card=target.closest('[data-candidate]');
    card.querySelector('[data-op=fill-approve]').disabled=!!card.querySelector('[data-criterion]:not(:checked),[data-special]:not(:checked)');
  }
  if(target.matches('[data-slot]') && target.checked) {
    for(const box of host.querySelectorAll('[data-slot]')){
      if((box.dataset.slot==='correct')!==(target.dataset.slot==='correct')) box.checked=false;
    }
  }
}

export async function fillAction({op,button,host,endpoint,opts,valid,items,dataset,reload}) {
  const $=s=>host.querySelector(s);
  const url=endpoint+'/supplements';
  const card=button.closest('[data-candidate]');
  const status=card?.querySelector('[data-fill-status]')||$('#wb-fill-note');
  const note=text=>{if(valid()&&status)status.textContent=text;};
  try {
    if(!card){
      if(!dataset) throw Error('先重新诊断当前选图');
      const slots=Array.from(host.querySelectorAll('[data-slot]:checked:not(:disabled)'),el=>el.dataset.slot);
      if(!slots.length) throw Error('请选择需要补齐的用途');
      const spec={dataset,slots,anchor:$('#wb-anchor').value,companion:$('#wb-companion').value||null,
        prompt:$('#wb-prompt').value,base:$('[name=base]').value,seed:Number($('[name=seed]').value),
        sides_checked:!!$('#wb-sides')?.checked};
      if($('#wb-sides')&&!spec.sides_checked&&!slots.includes('correct')) throw Error('请先核对主参考的挂件方向');
      const pose=$('#wb-pose')?.value||'none';
      if(pose!=='none'){
        if(op==='fill-upload'||slots.some(k=>!isSide(k))) throw Error('姿态控制仅用于本机左右侧身补图');
        spec.pose=pose;
        spec.companion=null;
        const identity=readIdentity(host);
        if(identity) spec.identity=identity;
      }
      if($('#wb-attrs')?.checked){
        if(slots.length!==1||!isSide(slots[0])) throw Error('分项约束请单选朝左或朝右侧身');
        if(op!=='fill-upload'&&(!spec.identity||pose!=='depth')) throw Error('分项生成需要身份参考和单向深度图');
        spec.attributes=readAttributes($('.ls-attrs'),slots[0]);
        spec.prompt='';
      }
      const depth=needsDepth(pose)?$('#wb-depth').files[0]:null;
      if(needsDepth(pose)&&(!depth||slots.length!==1)) throw Error('请选择一个朝向和对应的深度图');
      if(op==='fill-upload'||depth){
        const file=depth||$('#wb-upload').files[0];
        if(slots.length!==1||!file) throw Error('请只勾选一个用途并选择一张图片');
        if(file.size>32*1024**2) throw Error('单图不能超过 32 MiB');
        if(depth&&(!await confirmDanger({body:`使用${poseModes[pose]}和已选深度图生成朝画面${slots[0]==='left'?'左':'右'}的候选？${identityConfirmation(spec.identity)}请核对方向，确保没有使用留出图。`})||!valid()||!button.isConnected)) return;
        const body=new FormData();
        body.append('spec',JSON.stringify(spec)); body.append('file',file);
        note(depth?'正在校验深度图…':'正在校验外部候选…');
        await request(url+(depth?'/depth':'/import'),{method:'POST',signal:opts.signal,body},{timeoutMs:60000});
      } else {
        if(!await confirmDanger({body:`使用本机 ComfyUI${pose==='none'?'':' 和 '+poseModes[pose]} 生成 ${slots.length} 张候选？${identityConfirmation(spec.identity)}每张独立排队，审核通过后才能训练。`})||!valid()||!button.isConnected) return;
        note('正在提交…');
        await send('POST',url,spec,{...opts,timeoutMs:60000});
      }
      if(!valid()) return;
      await reload();
      if(!valid()) return;
      note('已提交，在「训练补图」查看。');
      $('#wb-inbox').scrollIntoView({block:'nearest'});
      return;
    }
    const item=items.find(x=>x.id===Number(card.dataset.candidate));
    const proof=item.proof;
    const path=url+'/'+item.id;
    if(op==='fill-track'){await trackMotion({card,path,opts,valid});return;}
    if(op.startsWith('fill-repair-')){
      await repairAction({op,card,item,path,opts,valid,reload,note});
      return;
    }
    if(op==='fill-inspect'){
      const model=$('#wb-vision').value;
      if(!model) { $('.wb-audit').open=true; throw Error('请先在本机视觉模型中检测并选定模型'); }
      note('本机预审中，完成后请重新逐项确认…');
      await send('POST',path+'/inspect',{model,proof},{...opts,timeoutMs:245000});
      note('');
    } else {
      const action=op==='fill-approve'?'approve':'reject';
      const checked=Array.from(card.querySelectorAll('[data-criterion]:checked'),el=>el.dataset.criterion);
      const profile_checked=Array.from(card.querySelectorAll('[data-special]:checked'),el=>el.dataset.special);
      const reason=card.querySelector('[data-reason]').value.trim();
      if(action==='reject'&&!reason) throw Error('请说明退回原因');
      note('正在核验图片…');
      await send('POST',path+'/review',{action,checked,proof,note:reason,...(profile_checked.length?{profile_checked}:{})},opts);
    }
    if(valid()) await reload(op==='fill-approve'?item.id:null);
  } catch(err) { note(err.message); throw err; }
}
