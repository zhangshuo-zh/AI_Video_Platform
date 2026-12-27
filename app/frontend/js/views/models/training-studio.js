import { sampleScope, sampleTools, savedSummary, validateSelection } from './training-samples.js';
import { correctivePreset } from '../../workspace/training-correction.js';
import { executionPicker, forecast } from './training-cloud.js';
import { ASSET_KIND_LABELS as displayKind } from '../../enums.js';
import { duration, escapeHtml as esc } from '../../util.js';
import { holdout, thumb, auditSetup } from './training-review.js';
import { diagnosticsPanel, repeatField } from './training-diagnosis.js';
import { presets, collectRecipe, stepsFor, trainingBudget, gib } from '../../workspace/training-plan.js';
import { openImageGallery } from '../../ui/image-gallery.js';
import { setAssetDetailSection } from '../asset-entry.js';
import { gotoEntry } from '../../goto.js';

const btn=(op,label,extra='')=>`<button type="button" class="btn sm" data-set="${op}" ${extra}>${label}</button>`;
const options=(values,chosen)=>values.map(v=>`<option ${chosen===v?'selected':''}>${v}</option>`).join('');
export function sampleCards(assets,items,subjects) {
  const labels=new Map(items.filter(x=>x.status==='approved').map(x=>[x.ref,x.name+' · '+x.label]));
  const map=new Map(subjects.map(a=>[a.id,a]));
  return assets.map((a,i)=>{
    const subject=map.get(a.asset), purpose=subject?.purposes?.[a.ref]||'参考图';
    const caption=labels.get(a.ref)||purpose;
    return `<article class="wb-sample" data-owner="${a.asset}" ${labels.has(a.ref)?'data-supplement':''}>
      <label><input type="checkbox" data-img="${i}" aria-label="选择 ${esc(subject?.name)} ${esc(caption)}">
        <img src="${thumb(a.ref)}" loading="lazy" alt="${esc(a.caption)}">
        <span title="${esc(caption)}">${esc(subject?.name)} · ${esc(caption)}</span><small data-purpose>备选</small></label>
      <button class="ls-zoom" type="button" data-preview-index="${i}" aria-label="查看第 ${i+1} 张原图"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-expand"/></svg></button>
      <input aria-label="第 ${i+1} 张标注" maxlength="512" value="${esc(a.caption)}" data-caption>
      <div class="ls-usage">${holdout(i,labels.has(a.ref))}${repeatField(i)}</div></article>`;
  }).join('') || '<p>还没有参考图，可先去资产中心添加。</p>';
}
export function trainer(data) {
  return `<nav class="ls-tabs" aria-label="训练流程">
    ${['训练集与参数','诊断与补图','检查点对比','进度与入库'].map((label,i)=>`<button type="button" data-stage="${i}" aria-pressed="${!i}"><small>0${i+1}</small>${label} <span data-counter="${i}"></span></button>`).join('')}
    <span data-next></span><span data-stage-tip hidden></span></nav>
    <div data-pane="0">
      <div class="ts-warning" role="status" data-source-note hidden></div>
      <div class="ts-resume" hidden><span>有本页暂存的选图与参数，恢复后请重新预检。</span>
        ${btn('resume','恢复草稿')+btn('discard','丢弃')}</div>
      <form id="wb-plan">
      <div class="ts-jumps" aria-label="快速定位"><button type="button" class="btn sm" data-ts-jump="library">选图与标注</button>
        <button type="button" class="btn sm" data-ts-jump="controls">参数与预检 ↓</button></div>
      <section class="card ls-library">
        <header class="ls-head"><h2>训练集</h2><span id="wb-count">已选 0 张</span>
          ${btn('save','保存版本')+btn('diagnose','诊断选图 →')}</header>
        <div class="ls-tools ops-saved">
          <select aria-label="已保存的训练集" data-saved></select>${btn('restore','载入')+btn('forget','移除')}
        </div>
        <div data-saved-info hidden></div>
        <div class="ls-tools">
          <select aria-label="按资产筛选" data-owner-filter></select>
          <input type="search" placeholder="搜索资产、用途或标注" data-find-sample aria-label="搜索样本">
          ${btn('assets','资产中心 ↗')}
        </div>
        ${sampleTools}
        <div class="ls-summary"><span data-counts><span data-draws></span> · 当前显示 <span data-visible></span> 张</span><button type="button" class="btn sm" data-display>列表标注</button><button class="btn sm" type="button" data-ts-issue hidden>定位问题</button></div>
        <div class="wb-images">${sampleCards(data.assets,data.supplements,data.subjects)}</div>
        <div class="ls-foot"><span data-guidance></span><button type="button" class="btn sm" data-ts-jump="controls">调整参数 ↓</button></div>
      </section>
      <aside class="card ls-controls">
        <header class="ls-head"><h2>LoRA 参数</h2><small data-engine>SDXL · 本机</small>
          <button class="btn sm" type="button" data-ts-jump="library">返回选图 ↑</button></header>
        ${executionPicker(data.cloud)}
        <div class="ls-presets">${Object.entries(presets).map(([k,p])=>btn(k,p.label)).join('')}</div>
        <div class="wb-fields">
          <label>名称 *<input name="name" required maxlength="48" placeholder="中英文、数字、_ 或 -" aria-describedby="ts-param-tip"></label>
          <label>底模<select name="base">${Object.entries({'noobai-xl':'NoobAI XL',sdxl:'SDXL'}).map(([k,v])=>
            `<option value="${k}">${v}${data.bases[k]?'':' · 未安装'}</option>`).join('')}</select></label>
          <label>总步数<input name="steps" type="number" value="56" min="1" max="5000" required></label>
          <label>保存间隔 · 0 仅末步<input name="save_every" type="number" value="0" min="0" max="4999" required></label>
          <label>秩 Rank<select name="rank">${options([4,8,16,32,64],8)}</select></label>
          <label>分辨率<select name="resolution">${options([512,768,1024],512)}</select></label>
          <label>学习率<input name="lr" type="number" value="0.0001" min="0.000001" max="0.001" step="any" required></label>
          <label>种子<input name="seed" type="number" min="0" max="2147483647" value="42" required></label>
        </div>
        <div data-interval aria-live="polite"></div>
        <div id="ts-param-tip" role="status"></div>
        <div class="ls-actions"><button class="btn" type="button" data-op="check" disabled>检查数据集与环境</button>
          <button class="btn primary" type="button" data-op="train" disabled>加入训练队列</button></div>
        <p id="wb-confirm" role="status"></p>
        <details class="ts-guide"><summary>参数怎么选</summary>
          <p>先用小样检查流程。要对照不同训练长度，选三档对比。细节训练提高分辨率与秩，先核对显存。</p>
          <p>步数控制更新总次数，保存间隔决定可对比的中间权重。秩越高，可训练参数通常越多。学习率控制每次更新幅度。对照时固定底模、提示词和种子。</p>
          <p>保存版本记录选图、标注、次数、留出图和参数。不会启动训练，也不会保存云端授权。</p></details>
        <section class="ls-budget"><h3>资源与费用</h3>
          <div data-device></div>
          <div data-local-cost><div class="ls-price"><label>元 / 小时<input type="number" min="0" step="any" placeholder="自填时价" data-rate></label>
            <label>用时 / 秒<input type="number" min="0" step="any" data-duration></label>
            <output data-quote></output></div>
          <small>只试算训练时长。时价不改变执行位置，不含对照与审核。</small></div>
        </section>
        <div data-env></div>
      </aside>
    </form></div>
    <div class="ls-grid" data-pane="1" hidden>
      <section class="card">${diagnosticsPanel()}</section>
      <aside class="card">${auditSetup()}<div data-guide-samples hidden></div><section id="wb-inbox"><h3></h3><div data-inbox></div><details><summary>已审核记录</summary><div data-history></div></details></section></aside>
    </div>
    <section class="card ls-compare" data-pane="2" hidden><div data-comparator></div></section>
    <section data-pane="3" hidden><div id="wb-jobs"></div></section>`;
}

export function manageDataset(host,signal,current,enter,assetId,checkHint) {
  const q=selector=>host.querySelector(selector);
  const form=q('#wb-plan'), owner=q('[data-owner-filter]'), saved=q('[data-saved]');
  const caption=c=>c.querySelector('[data-caption]').value;
  const boxes=()=>Array.from(host.querySelectorAll('.wb-sample'));
  const subject=()=>current().subjects.find(a=>a.id===Number(owner.value));
  const recipe=()=>collectRecipe(host,current().assets);
  const trigger=()=>form.dispatchEvent(new Event('input',{bubbles:true}));
  form.onsubmit=e=>e.preventDefault();
  const scope=sampleScope(form,trigger);
  for(const button of form.querySelectorAll('[data-ts-jump]')) button.onclick=()=>{
    const target=button.closest('.ts-jumps') && button.dataset.tsJump==='library'&&!q('.wb-images').hidden?q('.wb-images'):q('.ls-'+button.dataset.tsJump);
    target.tabIndex=-1;
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'start'});
  };
  const layout=matchMedia('(max-width:670px)');
  let chosenLayout;
  const display=()=>{
    const list=chosenLayout??layout.matches;
    q('.wb-images').classList.toggle('ts-list',list);
    q('[data-display]').textContent=list?'网格选图':'列表标注';
  };
  display();
  layout.addEventListener('change',display,{signal});
  q('[data-display]').onclick=()=>{
    const grid=q('.wb-images');
    const start=grid.getBoundingClientRect().top;
    const anchor=boxes().find(el=>!el.hidden&&el.getBoundingClientRect().bottom>start);
    chosenLayout=!grid.classList.contains('ts-list');
    display();
    if(anchor)grid.scrollTop+=anchor.getBoundingClientRect().top-start-4;
  };
  let issue;
  q('[data-ts-issue]').onclick=()=>{
    if(!issue) return;
    scope.resetFilters();
    sync();
    issue?.focus({preventScroll:true});
    issue?.scrollIntoView({block:'center'});
  };
  function budget(plan) {
    const data=current(), h=data.host;
    const cloud=!!q('[data-cloud]')?.value;
    q('[data-engine]').textContent=(plan.base==='noobai-xl'?'NoobAI XL':'SDXL')+(cloud?' · 云端':' · 本机');
    q('[data-local-cost]').hidden=cloud;
    q('[data-env]').hidden=cloud;
    q('[data-op=train]').textContent=cloud?'确认云端训练与评测':'加入训练队列';
    if(cloud) {
      q('[data-device]').innerHTML=forecast(data,plan,!!q('[data-cloud]')?.value.startsWith('adaptive/'));
      return;
    }
    const cost=trainingBudget(data.tasks,plan,h,q('[data-rate]').value,q('[data-duration]').value);
    const {count,seconds,mps,rss}=cost;
    q('[data-duration]').placeholder=seconds?String(seconds):'自填秒数';
    q('[data-quote]').textContent=cost.quote||'待试算';
    const time=seconds?'约 '+duration(seconds*1000):'暂无用时';
    q('[data-device]').innerHTML=`<strong>${esc(h.os==='Darwin'?'macOS':h.os)} · ${esc(h.arch)} · ${h.memory_gib?h.memory_gib+' GiB 整机内存':'整机内存未知'}</strong>
      <div>${mps?'显存参考 · 历史 MPS 峰值 '+gib(mps):'缺少同配置显存记录'}${rss?' · 进程峰值 '+gib(rss):''}</div>
      <small>${count?`同底模、秩和分辨率共 ${count} 次，按每步用时中位数折算 · ${time}。含启动开销。`:'暂无相同配置记录。先小样验证，未知项不按零计算。'}</small>
      ${cost.pressure?'<small class="ls-warn">历史 MPS 用量已达整机内存的一半或以上，建议关闭其他推理任务。</small>':''}`;
  }
  function sync() {
    const {plan,holdouts}=recipe();
    const total=plan.samples.length, draws=plan.samples.reduce((sum,s)=>sum+s.repeat,0);
    const owners=new Set([...plan.samples,...holdouts].map(s=>s.asset));
    const intervals=form.elements.namedItem('save_every').value?stepsFor(plan.steps,plan.save_every):[];
    q('[data-interval]').textContent=intervals.length?'保留检查点　'+intervals.join(' / ')+' 步':'间隔需小于总步数，最多保留 5 个中间版本。';
    q('[data-interval]').classList.toggle('ls-warn',!intervals.length);
    for(const [key,p] of Object.entries(presets)){
      q('[data-set="'+key+'"]').setAttribute('aria-pressed',String(['rank','resolution','steps','save_every'].every(k=>p[k]===plan[k])));
    }
    scope.filter();
    savedSummary(form,current(),{plan,holdouts,require_prop:q('#wb-prop').checked});
    q('#wb-count').textContent='已选 '+total+' 张';
    q('[data-draws]').textContent=`留出 ${holdouts.length} · 每轮 ${draws} 次`;
    q('[data-counter="0"]').textContent=total||'';
    const cloud=q('[data-cloud]')?.value;
    const choice=cloud?.startsWith('adaptive/')?correctivePreset:presets.sweep;
    const state=validateSelection(form,plan,cloud&&choice);
    issue=state.issue;
    q('[data-ts-issue]').hidden=!issue;
    q('[data-guidance]').textContent=state.message||(owners.size>1?'跨资产选图，角色诊断与多维审核需同一角色。':
      total<2?'至少选 2 张训练图，留出图不参加训练。':total>100?'最多 100 张训练图。':
      '首张标注用于普通对照。留出图请分别选择正面、侧身和表情。');
    const disabled=total<2 || total>100 || !intervals.length || !!issue || !!state.invalid;
    q('[data-op=check]').disabled=disabled || !!state.mismatch;
    q('[data-set=save]').disabled=disabled;
    q('[data-next]').textContent=checkHint() || (total<2?'下一步 · 选训练图':issue?'核对样本':state.invalid||state.mismatch?'核对训练参数':owners.size>1?'核对选图范围':!intervals.length?'调整间隔':'下一步 · 诊断或预检');
    budget(plan);
  }
  function init(first=false,selectKey=null) {
    const d=current(), id=first ? assetId : Number(owner.value);
    const available=new Set(d.assets.map(a=>a.asset));
    const options='<option value="">全部资产</option>'+d.subjects.filter(a=>available.has(a.id)||id===a.id).map(a=>
      `<option value="${a.id}">${displayKind[a.kind]||'资产'} · ${esc(a.name)}</option>`).join('');
    if(owner.dataset.options!==options){owner.innerHTML=options;owner.dataset.options=options;owner.value=available.has(id)||d.subjects.some(a=>a.id===id)?String(id):'';}
    const key=Number(selectKey||saved.value);
    saved.parentElement.hidden = !d.datasets.length;
    const choices='<option value="">我的训练集 · '+d.datasets.length+'</option>'+d.datasets.map(ds=>
      `<option value="${ds.id}">#${ds.id} · ${esc(ds.plan.name)} · ${ds.plan.samples.length} 张 · ${ds.plan.steps} 步</option>`).join('');
    if(saved.dataset.options!==choices){saved.innerHTML=choices;saved.dataset.options=choices;}
    saved.value=d.datasets.some(ds=>ds.id===key)?String(key):'';
    saved.onchange=()=>{for(const op of ['restore','forget']) q('[data-set="'+op+'"]').disabled=!saved.value;};
    saved.onchange();
    const base=form.elements.namedItem('base');
    for(const option of base.options){
      const label=(option.value==='sdxl'?'SDXL':'NoobAI XL')+(d.bases[option.value]?'':' · 未安装');
      if(option.text!==label) option.text=label;
    }
    q('[data-env]').textContent=d.issues.join(' · ');
    if(first && subject()) form.elements.namedItem('name').value=form.elements.namedItem('name').dataset.suggested=subject().name;
    sync();
  }
  function restore({plan,holdouts=[],require_prop=true}){
    if(plan.samples.some(s=>s.crop)) throw Error('该方案包含局部裁切，不能按整图恢复。');
    const order=new Map(plan.samples.map((s,i)=>[s.ref,i]));
    const rows=new Map([...plan.samples,...holdouts].map(s=>[s.ref,s]));
    const assets=current().assets;
    if(rows.size!==plan.samples.length+holdouts.length || [...rows.values()].some(s=>!assets.some(a=>a.asset===s.asset&&a.ref===s.ref)))
      throw Error('参考图已移除或重复引用，请重新选图。当前选择已保留。');
    if(holdouts.some(h=>boxes().some(card=>assets[Number(card.querySelector('[data-img]').dataset.img)].ref===h.ref&&card.querySelector('[data-wb-view]').disabled)))
      throw Error('留出图已变为补图，请重新核对。当前选择已保留。');
    scope.resetFilters();scope.resetUndo();
    if(q('[data-cloud]')) q('[data-cloud]').value='';
    for(const key of ['name','base','steps','rank','resolution','lr','seed','save_every'])
      form.elements.namedItem(key).value=plan[key]??0;
    for(const card of boxes()){
      const box=card.querySelector('[data-img]'), asset=assets[Number(box.dataset.img)], match=rows.get(asset.ref);
      const view=card.querySelector('[data-wb-view]'), repeat=card.querySelector('[data-repeat]');
      card.dataset.planOrder=String(order.get(asset.ref)??1000);
      view.value=match?.view||'';
      box.disabled=!!view.value;
      box.checked=!!match && !box.disabled;
      card.querySelector('[data-caption]').value=match?.caption??asset.caption;
      repeat.value=match?.repeat||1;
      repeat.disabled=!box.checked;
    }
    q('#wb-prop').checked=require_prop;
    owner.value='';q('[data-picked]').checked=true;q('[data-find-sample]').value='';
    enter(0);trigger();
  }
  function act(op) {
    if(op==='adaptive'||presets[op]){
      const chosen=op==='adaptive'?correctivePreset:presets[op];
      const cloud=q('[data-cloud]');
      if(cloud?.value && op!=='adaptive') cloud.value=op==='sweep'?cloud.options[1].value:'';
      for(const k of ['steps','save_every','resolution','rank']) form.elements.namedItem(k).value=chosen[k];
      q('[data-duration]').value=''; trigger();
    } else if(op==='all'||op==='clear') {
      const group=boxes().filter(card=>!card.hidden);
      if(op==='all' && new Set(group.map(c=>c.dataset.owner)).size>1)
        throw Error('批选前请先限定一个资产，避免混入其他角色。');
      for(const card of group) {
        const box=card.querySelector('[data-img]');
        if(box.disabled) continue;
        box.checked=op==='all';
        card.querySelector('[data-repeat]').disabled=!box.checked;
      }
      trigger();
    } else if(op==='assets') {
      const asset=subject();
      return gotoEntry({module:'assets',sub:0,asset_id:asset?.id,
        onEnter:asset?()=>setAssetDetailSection('refs'):undefined});
    }
  }
  owner.onchange=()=>{
    const name=form.elements.namedItem('name');
    if(!recipe().plan.samples.length && subject()&&(!name.value||name.value===name.dataset.suggested)) {
      name.value=name.dataset.suggested=subject().name;
    }
    sync();
  };
  function preview(index){
    const frames=boxes().flatMap((c,i)=>c.hidden?[]:[{path:current().assets[i].ref,name:c.querySelector('span').textContent,label:caption(c),i}]);
    openImageGallery('训练样本',frames,frames.find(f=>f.i===index),signal);
  }
  return {init,restore,act,recipe,sync,preview,scope};
}
