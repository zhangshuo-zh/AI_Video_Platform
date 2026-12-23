import { correctivePreset } from '../../workspace/training-correction.js';
import { executionPicker, forecast } from './training-cloud.js';
import { ASSET_KIND_LABELS as displayKind } from '../../enums.js';
import { duration, escapeHtml as esc } from '../../util.js';
import { holdout, thumb, auditSetup } from './training-review.js';
import { diagnosticsPanel, repeatField } from './training-diagnosis.js';
import { presets, collectRecipe, stepsFor, trainingBudget, gib } from '../../workspace/training-plan.js';
import { openImageGallery } from '../../ui/image-gallery.js';
import { gotoEntry } from '../../goto.js';

const btn=(op,label,extra='')=>`<button type="button" class="btn sm" data-set="${op}" ${extra}>${label}</button>`;
const options=(values,chosen)=>values.map(v=>`<option ${chosen===v?'selected':''}>${v}</option>`).join('');
export function sampleCards(assets,items,subjects) {
  const labels=new Map(items.filter(x=>x.status==='approved').map(x=>[x.ref,x.name+' · '+x.label]));
  const map=new Map(subjects.map(a=>[a.id,a]));
  return assets.map((a,i)=>{
    const subject=map.get(a.asset), purpose=subject?.purposes?.[a.ref]||'参考图';
    const caption=labels.get(a.ref)||purpose;
    return `<article class="wb-sample" data-owner="${a.asset}">
      <label><input type="checkbox" data-img="${i}" aria-label="选择 ${esc(subject?.name)} ${esc(caption)}">
        <img src="${thumb(a.ref)}" loading="lazy" alt="${esc(a.caption)}">
        <span title="${esc(caption)}">${esc(subject?.name)} · ${esc(caption)}</span></label>
      <button class="ls-zoom" type="button" data-preview-index="${i}" aria-label="查看第 ${i+1} 张原图">↗</button>
      <input aria-label="第 ${i+1} 张标注" maxlength="512" value="${esc(a.caption)}" data-caption>
      <div class="ls-usage">${holdout(i,labels.has(a.ref))}${repeatField(i)}</div></article>`;
  }).join('') || '<p>还没有参考图，可先去资产中心添加。</p>';
}
export function trainer(data) {
  return `<nav class="ls-tabs" aria-label="训练流程">
    ${['训练集与参数','诊断与补图','检查点对比','审核与入库'].map((label,i)=>`<button type="button" data-stage="${i}" aria-pressed="${!i}"><small>0${i+1}</small>${label} <span data-counter="${i}"></span></button>`).join('')}
    <span data-next></span><span data-stage-tip hidden></span></nav>
    <div data-pane="0"><form id="wb-plan">
      <section class="card ls-library">
        <header class="ls-head"><h2>训练集</h2>
          <select aria-label="已保存的训练集" data-saved></select>${btn('restore','载入')+btn('forget','移除')+btn('save','保存版本')}</header>
        <div class="ls-tools">
          <select aria-label="按资产筛选" data-owner-filter></select>
          <input type="search" placeholder="搜索资产、用途或标注" data-find-sample aria-label="搜索样本">
          ${btn('assets','资产中心 ↗')}
        </div>
        <div class="ls-summary">
          <strong id="wb-count">已选 0 张</strong><span data-counts></span>
          <label><input type="checkbox" data-picked> 只看已选</label>
          ${btn('all','选中本组')+btn('clear','清空本组')}
        </div>
        <div class="wb-images">${sampleCards(data.assets,data.supplements,data.subjects)}</div>
        <div class="ls-foot"><span data-guidance></span>${btn('diagnose','诊断选图 →')}</div>
      </section>
      <aside class="card ls-controls">
        <header class="ls-head"><h2>训练参数</h2><small data-engine>SDXL · 本机</small></header>
        ${executionPicker(data.cloud)}
        <div class="ls-presets">${Object.entries(presets).map(([k,p])=>btn(k,p.label)).join('')}</div>
        <div class="wb-fields">
          <label>名称<input name="name" required maxlength="48" placeholder="例如 晏观微"></label>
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
        <section class="ls-budget"><h3>资源与费用</h3>
          <div data-device></div>
          <div data-local-cost><div class="ls-price"><label>元 / 小时<input type="number" min="0" step="any" placeholder="自填时价" data-rate></label>
            <label>用时 / 秒<input type="number" min="0" step="any" data-duration></label>
            <output data-quote></output></div>
          <small>只试算训练时长。时价不改变执行位置，不含对照与审核。</small></div>
        </section>
        <div data-env></div>
        <div class="ls-actions"><button class="btn" type="button" data-op="check" disabled>检查数据集与环境</button>
          <button class="btn primary" type="button" data-op="train" disabled>加入训练队列</button></div>
        <p id="wb-confirm" role="status"></p>
      </aside>
    </form></div>
    <div class="ls-grid" data-pane="1" hidden>
      <section class="card">${diagnosticsPanel()}</section>
      <aside class="card">${auditSetup()}<div data-guide-samples hidden></div><section id="wb-inbox"><h3></h3><div data-inbox></div><details><summary>已审核记录</summary><div data-history></div></details></section></aside>
    </div>
    <section class="card ls-compare" data-pane="2" hidden><div data-comparator></div></section>
    <section data-pane="3" hidden><div id="wb-jobs"></div><pre id="wb-log" hidden></pre></section>`;
}

export function manageDataset(host,signal,current,enter,assetId) {
  const q=selector=>host.querySelector(selector);
  const form=q('#wb-plan'), owner=q('[data-owner-filter]'), saved=q('[data-saved]');
  const caption=c=>c.querySelector('[data-caption]').value;
  const boxes=()=>Array.from(host.querySelectorAll('.wb-sample'));
  const subject=()=>current().subjects.find(a=>a.id===Number(owner.value));
  const recipe=()=>collectRecipe(host,current().assets);
  const trigger=()=>form.dispatchEvent(new Event('input',{bubbles:true}));
  form.onsubmit=e=>e.preventDefault();
  function filters() {
    const finder=q('[data-find-sample]').value.trim().toLowerCase();
    let count=0;
    const selected=q('[data-picked]').checked;
    for (const card of boxes()) {
      const picked=card.querySelector('[data-img]').checked||card.querySelector('[data-wb-view]').value;
      card.hidden=!!(owner.value && card.dataset.owner!==owner.value || selected && !picked ||
        finder && !(card.querySelector('span').textContent+caption(card)).toLowerCase().includes(finder));
      if(!card.hidden)count++;
    }
    q('[data-set=all]').disabled=!count;
    q('[data-set=clear]').disabled=!count;
    q('[data-counts]').dataset.visible=count;
  }
  function budget(plan) {
    const data=current(), h=data.host;
    const cloud=!!q('[data-cloud]')?.value;
    q('[data-engine]').textContent=cloud?'SDXL · 云端':'SDXL · 本机';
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
    filters();
    q('#wb-count').textContent='已选 '+total+' 张';
    q('[data-counts]').textContent=`留出 ${holdouts.length} · 每轮 ${draws} 次 · 当前显示 ${q('[data-counts]').dataset.visible} 张`;
    q('[data-counter="0"]').textContent=total||'';
    q('[data-guidance]').textContent=owners.size>1?'跨资产选图，角色诊断与多维审核需同一角色。':
      total<2?'至少选 2 张训练图，留出图不参加训练。':total>100?'最多 100 张训练图。':
      '首张标注用于普通对照。留出图请分别选择正面、侧身和表情。';
    const disabled=total<2 || total>100 || !intervals.length;
    q('[data-op=check]').disabled=disabled;
    q('[data-set=save]').disabled=disabled;
    q('[data-next]').textContent=total<2?'下一步 · 选训练图':owners.size>1?'核对选图范围':!intervals.length?'调整间隔':'下一步 · 诊断或预检';
    budget(plan);
  }
  function init(first=false,selectKey=null) {
    const d=current(), id=first ? assetId : Number(owner.value);
    const available=new Set(d.assets.map(a=>a.asset));
    owner.innerHTML='<option value="">全部资产</option>'+d.subjects.filter(a=>available.has(a.id)||id===a.id).map(a=>
      `<option value="${a.id}" ${id===a.id?'selected':''}>${displayKind[a.kind]||'资产'} · ${esc(a.name)}</option>`).join('');
    const key=Number(selectKey||saved.value);
    saved.innerHTML='<option value="">我的训练集 · '+d.datasets.length+'</option>'+d.datasets.map(ds=>
      `<option value="${ds.id}" ${key===ds.id?'selected':''}>#${ds.id} · ${esc(ds.plan.name)} · ${ds.plan.samples.length} 张 · ${ds.plan.steps} 步</option>`).join('');
    saved.onchange=()=>{for(const op of ['restore','forget']) q('[data-set="'+op+'"]').disabled=!saved.value;};
    saved.onchange();
    q('[data-env]').textContent=d.issues.join(' · ');
    if(first && subject()) form.elements.namedItem('name').value=subject().name;
    sync();
  }
  function restore({plan,holdouts=[],require_prop=true}){
    if(plan.samples.some(s=>s.crop)) throw Error('该方案包含局部裁切，不能按整图恢复。');
    const order=new Map(plan.samples.map((s,i)=>[s.ref,i]));
    const rows=new Map([...plan.samples,...holdouts].map(s=>[s.ref,s]));
    const assets=current().assets;
    if(rows.size!==plan.samples.length+holdouts.length || [...rows.values()].some(s=>!assets.some(a=>a.asset===s.asset&&a.ref===s.ref)))
      throw Error('参考图已移除或重复引用，请重新选图。当前选择已保留。');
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
    } else if(op==='assets') gotoEntry({module:'assets',sub:0,asset_id:subject()?.id});
  }
  owner.onchange=()=>{
    const name=form.elements.namedItem('name');
    if(!recipe().plan.samples.length && subject()) name.value=subject().name;
    sync();
  };
  function preview(index){
    const frames=boxes().flatMap((c,i)=>c.hidden?[]:[{path:current().assets[i].ref,name:c.querySelector('span').textContent,label:caption(c),i}]);
    openImageGallery('训练样本',frames,frames.find(f=>f.i===index),signal);
  }
  return {init,restore,act,recipe,sync,preview};
}
