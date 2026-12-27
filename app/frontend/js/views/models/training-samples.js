/** 筛选限定批处理的可见范围。标注与采样次数只修改本次训练集。 */
import { escapeHtml as esc } from '../../util.js';

export const sampleTools = `
  <div class="ts-filters">
    <select data-sample-mode aria-label="按样本用途筛选">
      <option value="">全部用途</option><option value="train">参与训练</option>
      <option value="hold">留出评估</option><option value="idle">未选用</option>
      <option value="empty">缺少标注</option><option value="added">已审补图</option>
    </select>
    <label><input type="checkbox" data-picked> 只看已选</label>
    <button type="button" class="btn sm" data-set="all">选中本组</button>
    <button type="button" class="btn sm" data-set="clear">清空本组</button>
    <button type="button" class="btn sm" aria-expanded="false" aria-controls="ts-batch" data-batch-toggle>批量标注</button>
  </div>
  <section id="ts-batch" hidden>
    <div class="ts-inline"><select data-batch-mode aria-label="批量编辑方式"><option value="append">追加标注</option>
      <option value="prepend">前置标注</option><option value="repeat">每轮次数</option></select>
      <input data-batch-text placeholder="保留原标注，用逗号分隔" maxlength="512" aria-label="批量标注内容">
      <input type="text" inputmode="numeric" data-batch-repeat hidden disabled value="1" aria-label="批量每轮次数">
      <button type="button" class="btn sm" data-batch-apply>应用</button>
      <button type="button" class="btn sm" data-batch-undo disabled>撤销</button></div>
    <small data-batch-tip role="status"></small>
  </section>
  <div class="ts-empty" data-sample-empty hidden>没有符合条件的样本。<button class="btn sm" type="button" data-reset-samples>重置筛选</button></div>`;

export function sampleScope(form, trigger) {
  const q=s=>form.querySelector(s), owner=q('[data-owner-filter]'), search=q('[data-find-sample]');
  const mode=q('[data-sample-mode]'), only=q('[data-picked]'), panel=q('#ts-batch'), undo=q('[data-batch-undo]');
  const text=q('[data-batch-text]'), repeat=q('[data-batch-repeat]'), way=q('[data-batch-mode]');
  const rows=()=>Array.from(form.querySelectorAll('.wb-sample'));
  const selected=row=>row.querySelector('[data-img]').checked;
  const visible=()=>rows().filter(r=>!r.hidden);
  const targets=()=>visible().filter(selected);
  let changes=[];
  function resetUndo() { changes=[]; undo.disabled=true; }
  function resetFilters(){
    owner.value=''; only.checked=false; mode.value=''; search.value='';
  }
  const tell=msg=>q('[data-batch-tip]').textContent=msg;
  function filter(){
    const terms=search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    const list=rows();
    let count=0, training=0, available=0;
    for (const row of list) {
      const checked=selected(row), held=row.querySelector('[data-wb-view]').value;
      const caption=row.querySelector('[data-caption]');
      const usage=held?'hold':checked?'train':'idle';
      const empty=!caption.value.trim();
      const matches=mode.value==='added'?row.hasAttribute('data-supplement'):
        mode.value==='empty'?empty:!mode.value||mode.value===usage;
      const haystack=(row.querySelector('label span').textContent+' '+caption.value).toLowerCase();
      // 输入法合成期间不卸载正在编辑的文本框，失焦后应用筛选。
      const editing=row.contains(document.activeElement) && document.activeElement===caption;
      row.hidden=!editing && !!((owner.value && row.dataset.owner!==owner.value)||
        (only.checked && usage==='idle')||!matches||terms.some(w=>!haystack.includes(w)));
      row.dataset.usage=usage;
      row.querySelector('[data-purpose]').textContent=held?'留出 · '+held:checked?'训练':'备选';
      caption.setAttribute('aria-invalid',String(empty&&usage!=='idle'));
      if(!row.hidden) {count++; if(checked)training++; if(!held)available++;}
    }
    q('[data-set=all]').disabled=!available;
    q('[data-set=clear]').disabled=!training;
    q('[data-set=clear]').title='仅取消当前可见训练图，保留留出图';
    q('[data-visible]').textContent=count;
    q('[data-sample-empty]').hidden=!!count||!list.length;
    q('.wb-images').hidden=!count&&!!list.length;
    const apply=q('[data-batch-apply]');
    apply.disabled=!training;
    apply.textContent='应用到 '+training+' 张';
    if(!panel.hidden) tell('仅改动当前显示且已勾选的训练图，跳过留出图与隐藏项。');
  }
  form.addEventListener('focusout',e=>{if(e.target.matches('[data-caption]')) filter();});
  q('[data-reset-samples]').onclick=()=>{resetFilters();mode.dispatchEvent(new Event('input',{bubbles:true})); search.focus();};
  q('[data-batch-toggle]').onclick=e=>{
    panel.hidden=!panel.hidden;
    e.currentTarget.setAttribute('aria-expanded',String(!panel.hidden));
    if(!panel.hidden){filter();(repeat.hidden?text:repeat).focus();}
  };
  way.onchange=()=>{
    const times=way.value==='repeat';
    text.disabled=text.hidden=times;
    repeat.disabled=repeat.hidden=!times;
    (times?repeat:text).focus();
  };
  q('[data-batch-apply]').onclick=()=>{
    const picked=targets();
    if(!picked.length) return;
    if(new Set(picked.map(r=>r.dataset.owner)).size>1) return tell('请先选择同一个资产，再批量修改。');
    const times=way.value==='repeat', value=times?repeat.value:text.value.trim();
    if(!value || times&&!/^(?:[1-9]|10)$/.test(value)) return tell(times?'请填写 1 至 10 的整数。':'请先填写要添加的标注。');
    const next=picked.map(row=>{
      const input=row.querySelector(times?'[data-repeat]':'[data-caption]');
      const old=input.value;
      const parts=way.value==='append'?[old.trim(),value]:[value,old.trim()];
      return {input,old,value:times?value:parts.filter(Boolean).join(', ')};
    });
    if(!times&&next.some(n=>n.value.length>512)) return tell('合并后有标注超过 512 字符，未修改任何一张。');
    for(const change of next) change.input.value=change.value;
    trigger();
    changes=next;
    undo.disabled=false;
    text.value='';
    tell('已修改 '+changes.length+' 张训练图，保存版本后可再次载入。');
  };
  undo.onclick=()=>{
    if(!changes.length||changes.some(n=>!form.contains(n.input)||n.input.value!==n.value)){
      resetUndo();tell('样本或标注已变更，保留后续修改。');return;
    }
    for(const {input,old} of changes) input.value=old;
    resetUndo();trigger();tell('已撤销本次批量修改。');
  };
  return {filter,resetUndo,resetFilters};
}

export function savedSummary(form, data, recipe){
  const ds=data.datasets.find(d=>d.id===Number(form.querySelector('[data-saved]').value));
  const el=form.querySelector('[data-saved-info]');
  el.hidden=!ds;
  if(!ds) return;
  const plan=ds.plan, current=recipe.plan;
  const diff=['name','base','steps','save_every','rank','resolution','lr','seed'].filter(k=>plan[k]!==current[k]);
  const labels={name:'名称',base:'底模',steps:'步数',save_every:'间隔',rank:'秩',resolution:'分辨率',lr:'学习率',seed:'种子'};
  const same=(a,b)=>a.length===b.length&&a.every((s,i)=>['asset','ref','caption','view','repeat'].every(k=>s[k]===b[i][k]));
  const changes=[!same(plan.samples,current.samples)&&'训练图或标注',!same(ds.holdouts||[],recipe.holdouts)&&'留出图',
    (ds.require_prop??true)!==recipe.require_prop&&'道具要求',...diff.map(k=>labels[k])].filter(Boolean);
  const count=plan.samples.length+(ds.holdouts?.length||0);
  const missing=count-[...plan.samples,...ds.holdouts||[]].filter(s=>data.assets.some(x=>x.asset===s.asset&&x.ref===s.ref)).length;
  el.innerHTML=`<b>${esc(plan.base)} · Rank ${plan.rank} · ${plan.resolution}px · 留出 ${ds.holdouts?.length||0} 张</b>
    <span>${missing?'缺少 '+missing+' 张来源图，暂不能载入':changes.length?'与当前不同 · '+changes.join('、'):'与当前选图和参数一致'}</span>`;
  form.querySelector('[data-set=restore]').disabled=!!missing;
}


export function validateSelection(form, plan, cloudPreset){
  let issue;
  const used=new Set();
  let message='';
  for(const card of form.querySelectorAll('.wb-sample')){
    const hold=card.querySelector('[data-wb-view]'), input=card.querySelector('[data-caption]'), repeat=card.querySelector('[data-repeat]');
    const selected=card.querySelector('[data-img]').checked;
    if(!selected&&!hold.value) continue;
    if(!input.value.trim()){issue=input;message='所选图片缺少标注，请补全后再保存。';break;}
    if(hold.value&&used.has(hold.value)){issue=hold;message='「'+hold.value+'」重复留出，每个角度只能选一张。';break;}
    if(hold.value)used.add(hold.value);
    if(selected&&(!repeat.value||!repeat.validity.valid)){issue=repeat;message='每轮次数应为 1 至 10 的整数。';break;}
  }
  const name=form.elements.namedItem('name');
  name.setCustomValidity(!name.value||/^[\p{L}\p{N}_-]+$/u.test(name.value.trim())?'':'请使用中文、字母、数字、下划线或短横线。');
  const inputs=Array.from(form.querySelectorAll('.wb-fields input'));
  for(const input of inputs) input.setAttribute('aria-invalid',String(!input.validity.valid));
  const invalid=inputs.find(el=>!el.validity.valid);
  const mismatch=cloudPreset&&['steps','save_every','rank','resolution'].some(k=>plan[k]!==cloudPreset[k]);
  const prompt=form.querySelector('#ts-param-tip');
  const title=invalid?.parentElement.firstChild.textContent.trim();
  const total=plan.samples.length;
  prompt.textContent=invalid?title+' · '+(invalid.name==='name'?'请填写名称，仅用中英文、数字、下划线或短横线。':invalid.validationMessage):
    mismatch?'云端方案需 300 步、间隔 '+cloudPreset.save_every+'、512 px、Rank 8。请恢复对应设置。':
    message||(total<2?'至少选择 2 张训练图。':total>100?'最多选 100 张训练图。':'');
  prompt.hidden=!prompt.textContent;
  return {message,issue,invalid,mismatch};
}
