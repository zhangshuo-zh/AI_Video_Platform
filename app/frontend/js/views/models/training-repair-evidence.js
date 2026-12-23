import {request} from '../../api.js';
import {escapeHtml as esc} from '../../util.js';
import {bindObservations,recordLink} from './training-profile.js';
import {repairImage,repairViews} from './training-repair-canvas.js';

const fields={guard:'剑格形制',sheath:'剑鞘色泽与走向',hanger:'腰带挂扣与连接',identity:'人物与姿态一致性'};

const template=`<details data-repair-pair>
  <summary>佩剑精修 · 修前修后对照</summary>
  <div class="ls-pair-body">
    <div class="ls-fields">
      <label>修前 · 跟随上方原图<strong data-pair-source></strong></label>
      <label>修后图<input type="file" accept="image/png,image/jpeg,image/webp" data-pair-after></label>
      <label>允许改动的区域<input type="file" accept="image/png" data-pair-mask></label>
      <button type="button" class="btn primary" data-pair-compare disabled>核对像素变化</button>
    </div>
    <strong data-pair-linked role="status"></strong>
    <small>三图同尺寸。蒙版用纯黑白 PNG，白色允许改动，面积不超过全图 25%。建议修后图也用 PNG，避免压缩引起区外变化。仅在平台核对像素，不调用模型。</small>
    <div data-pair-status role="status"></div>
    <div data-pair-report></div>
  </div>
</details>`;

function display(report,images,auto,source){
  const blocked=auto.status!=='review'||auto.outside_changed!==0||!(auto.inside_changed>0);
  const reason=auto.outside_changed?'保护区有变化，请检查蒙版或图像压缩。':'允许区域内没有变化，请检查修后图。';
  const n=value=>Number(value).toLocaleString('zh-CN');
  const choice=([key,name])=>`<label>${name}<select data-pair-choice="${key}" data-observation="${key}">
      <option value="">请选择</option><option value="match">相符</option>
      <option value="mismatch">需返工</option><option value="uncertain">待核对</option></select></label>`;
  const frame=label=>`<figure><figcaption>${label}</figcaption><canvas role="button" tabindex="0" aria-label="${label}"></canvas></figure>`;
  const panel=document.createElement('section');
  panel.dataset.pairResult=auto.status;
  panel.innerHTML=`<div class="ls-line">
      <b class="${blocked?'ls-warn':''}">${blocked?'未通过 · '+reason:'区外未变 · 请目视核对'}</b>
      <span>区内变化 ${n(auto.inside_changed)} / ${n(auto.mask_pixels)} 像素</span>
      <span>区外变化 ${n(auto.outside_changed)} 像素</span>
      <span>区内 RGB 平均绝对差 ${Number(auto.inside_mae).toFixed(2)} / 255</span>
    </div>
    <div class="wb-line">
      <label>同步查看 <select data-pair-zoom><option value="context">局部及周边</option><option value="bounds">放大选区</option><option value="focus">聚焦细节</option><option value="full" ${blocked?'selected':''}>全图</option></select></label>
      <label>辅助图 <select data-pair-layer><option value="diff">差异 × 5</option><option value="mask">允许区域</option></select></label>
      <small>点击任一画面同步放大，方向键移动。差异为缩放预览，统计使用原图。</small>
    </div>
    <div class="wb-local-pair">${['修复前','修复后','差异 × 5'].map(frame).join('')}</div>
    <div data-pair-record>
      ${blocked?'':`<div class="ls-fields">${Object.entries(fields).map(choice).join('')}</div>
        <label>可见证据<input type="text" data-pair-note maxlength="300" placeholder="例如剑格已还原，挂扣仍被袖口遮挡"></label>
        <small>切到全图检查侧姿、面部、发色、服装与发冠。四项和依据填齐后可下载，遮挡处请选择待核对。</small>`}
      <div class="wb-line">
        <a data-pair-download hidden download="repair-${esc(auto.after_proof.slice(0,12))}.json">下载${blocked?'异常':'对照复核'}记录</a>
        <small>记录包含三图摘要，不改评分或入库状态。换图前请先下载。</small>
      </div>
    </div>`;
  repairViews(panel,images,auto);
  const form=panel.querySelector('[data-pair-record]');
  if(blocked)recordLink(form.querySelector('a'),{source,auto,outcome:'blocked'});
  else bindObservations(form,({manual,note})=>{
    const values=Object.values(manual);
    const outcome=values.includes('mismatch')?'mismatch':values.includes('uncertain')?'uncertain':'match';
    return {source,auto,manual,note,outcome};
  });
  report.replaceChildren(panel);
}

export function repairEvidence(host,endpoint,signal){
  host.insertAdjacentHTML('beforeend',template);
  const el=host.querySelector('[data-repair-pair]');
  const q=k=>el.querySelector('[data-pair-'+k+']');
  const after=q('after'),mask=q('mask'),button=q('compare'),report=q('report'),status=q('status');
  let original,pending,linked;
  function clear(){
    pending?.abort();
    pending=null;
    report.replaceChildren();
    status.textContent='';
    button.disabled=!original||!after.files[0]||!(linked||mask.files[0]);
  }
  signal.addEventListener('abort',clear,{once:true});
  el.oninput=e=>e.stopPropagation();
  function useMask(next){
    if(!next&&!linked)return;
    linked=next;
    q('linked').textContent=linked?'已带入定位蒙版 · '+linked.label+' · 原图 '+linked.record.proof.slice(0,12)+' · 另选文件可替换':'';
    if(linked){
      mask.value='';
      el.open=true;
      el.scrollIntoView({block:'nearest'});
    }
    clear();
  }
  after.onchange=clear;
  mask.onchange=()=>{if(linked)useMask(null);else clear();};
  button.onclick=async()=>{
    clear();
    const controller=pending=new AbortController();
    const valid=()=>controller===pending&&!signal.aborted&&el.isConnected;
    const files={after:after.files[0],mask:linked?.file||mask.files[0]};
    button.disabled=true;
    status.textContent='正在核对原图、修后图和掩膜…';
    try{
      files.before=original.file||await request(original.src,{signal:controller.signal},{blob:true});
      if(!valid())return;
      const body=new FormData();
      for(const [key,file] of Object.entries(files)){
        if(file.size>32*1024**2) throw Error('单图不能超过 32 MiB');
        body.set(key,file,key+'.png');
      }
      const auto=await request(endpoint+'/repair-evidence',{method:'POST',body,signal:controller.signal},{timeoutMs:60000});
      if(!valid())return;
      if(linked&&auto.before_proof!==linked.record.proof){
        useMask(null);
        status.textContent='定位原图与修前图摘要不一致，已移除蒙版，请重新定位。';
        return;
      }
      const images=await Promise.all([files.before,files.after,files.mask].map(blob=>repairImage(blob,auto)));
      if(!valid())return;
      display(report,images,auto,{...original.record,after:files.after.name,mask:files.mask.name,location:linked?.record});
      status.textContent='';
    }catch(error){if(valid())status.textContent=error.message;}
    finally{if(valid()){pending=null;button.disabled=false;}}
  };
  function setOriginal(source){
    useMask(null);
    original=source;
    q('source').textContent=source?.title||'请先选择侧身图或另选实验图';
    after.value=mask.value='';
    clear();
  }
  return {setOriginal,useMask};
}
