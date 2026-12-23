import {propLocate} from './training-prop-locate.js';
import {repairEvidence} from './training-repair-evidence.js';
import {get, request, send} from '../../api.js';
import {escapeHtml as esc} from '../../util.js';
import {attributeFields, hipField, profileChecks, profileZoom, readAttributes, reviewRecord} from './training-profile.js';

const template=`<details class="ls-profile">
  <summary>侧身专项 · 人数、朝向与佩剑挂点</summary>
  <div class="ls-profile-body">
    <div class="ls-fields">
      <label>绑定检查点<select data-profile-point><option value="A">A</option><option value="B">B</option></select></label>
      <label>画面朝向<select data-profile-side><option value="right">朝右迈步</option><option value="left">朝左站立</option></select></label>
      ${hipField()}
    </div>
    <small data-profile-target></small>
    <div class="ls-lab">
      <div>
        <h3>单图复核</h3>
        <div class="ls-preview"><img alt="专项待审图" hidden><div>
          <small data-profile-current></small>
          <label>或另选实验图<input data-profile-file type="file" accept="image/png,image/jpeg,image/webp"></label>
          <button type="button" class="btn sm" data-lab="reset" hidden>用当前对比图</button>
          <label>同向深度图（可选）<input type="file" data-profile-depth accept="image/png"></label>
        </div></div>
        <div data-profile-zoom></div>
        <div class="wb-line"><button type="button" class="btn sm" data-lab="models">检测本机模型</button>
          <select data-profile-model aria-label="单图审核模型"><option value="">请选择视觉模型</option></select>
          <button type="button" data-lab="audit" class="btn primary">审核这张图</button></div>
        <div role="status" data-profile-output></div>
        <small>单图送到本机平台，用本机模型盲审。结果不写入原评分。</small>
      </div>
      <div>
        <h3>分项约束 · 导出实验工作流</h3>
        <div class="ls-fields">
          <label>条件组合<select data-profile-mode><option value="head">深度 + 头部 0.25</option><option value="dual">深度 + 头腰各 0.25</option><option value="depth">只加深度</option></select></label>
          <label>实验种子<input data-profile-seed type="number" min="0" max="2147483647" required></label>
        </div>
        ${attributeFields(false)}
        <div class="wb-line"><button type="button" class="btn" data-lab="export">生成 API 工作流</button>
        <small>固定 LoRA 0.80 · 深度 0.80 · 不自动上传或出图</small></div>
        <div data-profile-link role="status"></div>
      </div>
    </div>
  </div>
</details>`;

export function profileLab(host,endpoint,signal){
  const grid=host.querySelector('[data-comparator]');
  grid.insertAdjacentHTML('afterend',template);
  const el=grid.nextElementSibling;
  const q=s=>el.querySelector(s);
  const field=k=>q('[data-profile-'+k+']');
  const output=field('output'),link=field('link'),photo=field('file'),depth=field('depth');
  const picker=field('point'),side=field('side'),hip=q('[data-hip]'),preview=q('img');
  const {setOriginal,useMask}=repairEvidence(q('.ls-profile-body'),endpoint,signal);
  const setLocate=propLocate(q('.ls-profile-body'),endpoint,signal,useMask);
  const describeSource=(file,p)=>file?{file:file.name}:{job:p.id,step:p.step,src:p.src,selection:p.title};
  let pair={},previous='',owner,fileURL,graphURL;
  const versions={audit:0,export:0};
  function clear(scope){
    if(scope!=='export'){
      versions.audit++;
      output.replaceChildren();
    }
    if(scope!=='audit'){
      versions.export++;
      link.replaceChildren();
      if(graphURL) URL.revokeObjectURL(graphURL);
      graphURL=null;
    }
  }
  function freePhoto(){
    if(fileURL) URL.revokeObjectURL(fileURL);
    fileURL=null;
  }
  signal.addEventListener('abort',()=>{clear();freePhoto();},{once:true});
  function refresh(newPoint=false,scope){
    clear(scope);
    freePhoto();
    const p=pair[picker.value];
    if(newPoint){
      photo.value='';
      depth.value='';
      field('seed').value=p?.seed??42;
      if(owner!==p?.owner){
        owner=p?.owner;
        for(const input of el.querySelectorAll('[data-attr]')) input.value=input.dataset.attr==='trigger'?p?.trigger??'':'';
        q('[data-focus-hip]').checked=false;
      }
    }
    const file=photo.files[0];
    if(file&&file.size<=32*1024**2) fileURL=URL.createObjectURL(file);
    const src=file?fileURL:p?.src;
    if(src) preview.src=src;
    else preview.removeAttribute('src');
    preview.hidden=!src;
    field('zoom').innerHTML=profileZoom(src);
    field('current').textContent=file?file.name:(p?.src?p.title:'切换到侧身视角，或另选一张图片');
    const original=src?{src,file,title:field('current').textContent,
      record:{...describeSource(file,p),side:side.value,hip:hip.value}}:null;
    setLocate(original);
    setOriginal(original);
    q('[data-lab=reset]').hidden=!file;
    q('[data-lab=audit]').disabled=!src;
    q('[data-lab=export]').disabled=!p;
    const near=side.value===hip.value;
    field('target').textContent=`${p?.label||'独立图片'} · 单人朝画面${side.value==='right'?'右':'左'} · 佩剑${near?'在近侧，核对带扣和鞘口':'在远侧，遮挡时保留待核对'}`;
    const focus=q('[data-focus-hip]');
    if(!near)focus.checked=false;
    focus.disabled=!near;
    if(file&&!fileURL)output.textContent='单图不能超过 32 MiB';
  }
  el.oninput=e=>{
    if(e.target.closest('[data-manual]'))return;
    if(e.target===side)depth.value='';
    if(e.target===photo)refresh(false,'audit');
    else if(e.target===picker||e.target===side||e.target===hip) refresh(e.target===picker);
    else clear(e.target===depth||e.target===field('model')?'audit':'export');
  };
  el.onclick=async event=>{
    const button=event.target.closest('[data-lab]');
    if(!button||button.disabled)return;
    const op=button.dataset.lab;
    if(op==='reset'){photo.value='';refresh(false,'audit');return;}
    const scope=op==='export'?'export':'audit';
    clear(scope);
    const id=versions[scope],p=pair[picker.value];
    const valid=()=>id===versions[scope]&&!signal.aborted&&el.isConnected;
    const target=op==='export'?link:output;
    button.disabled=true;
    try{
      if(op==='models'){
        target.textContent='正在检测…';
        const result=await get(endpoint+'?vision=true',{signal});
        if(!valid()) return;
        const models=Object.entries(result.models);
        field('model').replaceChildren(...models.map(([k,name])=>new Option(name,k)));
        target.textContent=models.length?'':'未找到本机视觉模型，请检查 Ollama。';
      }else if(op==='export'){
        if(!field('seed').reportValidity()) throw Error('请检查实验种子');
        const recipe={attributes:readAttributes(el,side.value),seed:Number(field('seed').value),side:side.value,mode:field('mode').value};
        target.textContent='校验检查点…';
        const result=await send('POST',endpoint+'/'+p.id+'/profile-workflow?step='+p.step,recipe,{signal});
        if(!valid()) return;
        graphURL=URL.createObjectURL(new Blob([JSON.stringify(result.workflow,null,2)],{type:'application/json'}));
        target.innerHTML=`<a href="${graphURL}" download="profile-${p.id}-${result.step}-${recipe.side}-${recipe.seed}.json">下载 JSON · ${result.step} 步</a>
          <small>隔离环境权重 ${esc(result.adapter)} · SHA-256 ${esc(result.sha256)}</small>
          <small>输入文件 ${esc(result.inputs.join('、'))}。请使用同方向深度图与获准参考，勿用留出图。</small>`;
      }else if(op==='audit'){
        const model=field('model').value;
        if(!model)throw Error('请先检测并选定本机视觉模型');
        target.textContent='单图盲审中…';
        const body=new FormData();
        body.set('side',side.value);body.set('hip',hip.value);body.set('model',model);
        if(depth.files[0])body.set('depth',depth.files[0]);
        const blob=photo.files[0]||await request(p.src,{signal},{blob:true});
        if(!valid())return;
        if(blob.size>32*1024**2||depth.files[0]?.size>32*1024**2)throw Error('单图不能超过 32 MiB');
        body.set('file',blob,'profile.png');
        const result=await request(endpoint+'/profile-review',{signal,body,method:'POST'},{timeoutMs:135000});
        if(!valid())return;
        target.innerHTML=profileChecks(result)+`<small>${esc(result.model)} · 图像摘要 ${esc(result.proof.slice(0,12))}</small>`;
        reviewRecord(output,result,describeSource(photo.files[0],p));
      }
    }catch(error){if(valid())target.textContent=error.message;}
    finally{
      button.disabled=op==='audit'?preview.hidden:op==='export'?!pair[picker.value]:false;
    }
  };
  return (a,b,view,seed,levels)=>{
    const describe=(p,k)=>{
      if(!p)return null;
      const img=grid.querySelector('[data-side='+k+'] img[data-profile-result]');
      const src=view===1&&p.comparison?.samples?img?.getAttribute('src'):null;
      const token=p.task.plan?.samples?.[0]?.caption?.split(',')[0].trim()||'';
      const label=`${k} · #${p.task.id} · ${p.steps||'末'} 步`;
      return {label,owner:(p.task.plan?.samples?.[0]?.asset??p.task.id)+'/'+token,id:p.task.id,step:p.step,src,trigger:/^[\w-]{1,48}$/.test(token)?token:'',
        seed:p.comparison?.audit?.grid?.levels?.[0]?.trials?.[seed]?.seeds[1]??(p.task.plan?.seed??40)+2,
        title:`${label} · 种子 ${seed?'B':'A'} · ${p.comparison?.audit?.grid?(levels[k]/100).toFixed(2):'0.80'}`};
    };
    pair={A:describe(a,'A'),B:describe(b,'B')};
    const key=JSON.stringify([view,seed,pair]);
    if(key===previous)return;
    previous=key;
    picker.options[1].disabled=!b;
    if(!b)picker.value='A';
    for(const k of ['A','B']){
      const option=picker.querySelector('option[value="'+k+'"]');
      option.textContent=pair[k]?.label||k;
    }
    refresh(true);
  };
}
