/** Rebuild a new draft from a prior comparison. Never infer a prop, hair colour or sharing consent. */
export const correctivePreset={steps:300,save_every:200,rank:8,resolution:512};
const views=['正面','侧身','表情'];
const targets=['left','right','smile'];

export function correctionDraft(task,assets,supplements) {
  const prior=task.plan;
  const record=task.points.find(p=>p.comparison?.samples?.length===3 && !p.step)?.comparison ||
    task.points.find(p=>p.comparison?.samples?.length===3)?.comparison;
  if(!prior || !record) throw Error('需要先完成三组留出对照，才能沿用留出设置。');
  const holdouts=record.samples.map((s,i)=>({...s,view:views[i]}));
  const original=[...prior.samples,...holdouts];
  if(new Set(original.map(x=>x.asset)).size!==1 || original.some(s=>s.crop))
    throw Error('纠偏仅支持单角色、整图方案。');
  const used=new Set(original.map(s=>s.ref)), id=original[0].asset;
  const token=prior.samples[0].caption.split(',')[0].trim();
  const added=[], missing=[];
  for(const slot of targets){
    const match=supplements.filter(s=>s.asset===id && s.slot===slot && s.status==='approved')
      .sort((a,b)=>b.id-a.id)[0];
    if(!match) {missing.push({left:'朝左全身',right:'朝右全身',smile:'自然微笑特写'}[slot]);continue;}
    if(used.has(match.ref)) continue;
    const item=assets.find(a=>a.asset===id && a.ref===match.ref);
    if(!item) throw Error('已审补图不可用，请先刷新训练集。');
    const prompt=item.caption.split(',').slice(1).join(',').trim()||item.caption;
    const caption=(token+', '+prompt).slice(0,512);
    added.push({...item,caption,repeat:2});
    used.add(match.ref);
  }
  if(used.size>103) throw Error('加入补图后超过 100 张，请先精简训练集。');
  const plan={...prior,...correctivePreset,name:prior.name.slice(0,44)+'-fix',samples:[...prior.samples,...added]};
  return {plan,holdouts,require_prop:record.require_prop!==false,added,missing};
}
