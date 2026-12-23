import {request} from '../../api.js';
import {escapeHtml as esc} from '../../util.js';
import {recordLink} from './training-profile.js';
import {containedPoint,drawRepairCrop,repairImage} from './training-repair-canvas.js';

const names={guard:'剑格',sheath:'剑鞘',hanger:'腰带挂点'};
const states={found:'已定位',hidden:'被遮挡',absent:'未检出',uncertain:'待核对'};
const template=`<details data-prop-locate>
  <summary>跨姿态定位 · 剑格、剑鞘与挂点</summary>
  <div class="ls-pair-body">
    <div class="wb-line">
      <label>动作 <select data-locate-pose>
        <option value="carry">佩挂</option><option value="hold">握剑</option>
        <option value="draw">拔剑</option><option value="swing">挥剑</option>
      </select></label>
      <button type="button" class="btn primary" data-locate-auto disabled>自动定位</button>
      <strong data-locate-source></strong>
    </div>
    <small>沿用上方原图、朝向和佩剑挂点。先自动定位，偏差明显时可用两点校正。定位不会修改原图。</small>
    <div data-locate-status role="status"></div>
    <div class="ls-locate" hidden>
      <img data-locate-image alt="剑格、剑鞘与挂点定位叠图">
      <canvas data-locate-canvas role="button" tabindex="0" aria-label="标记剑格和剑尖方向，方向键移动，回车落点" hidden></canvas>
      <div>
        <div data-locate-report></div>
        <div class="wb-line">
          <button type="button" class="btn sm" data-locate-adjust>两点校正</button>
          <button type="button" class="btn sm" data-locate-reset hidden>重置标记</button>
          <button type="button" class="btn primary" data-locate-apply hidden>按两点重新定位</button>
        </div>
        <small data-locate-help hidden>在原图上先点剑格中心，再沿剑尖方向点一点。也可用方向键移动，按回车落点。</small>
      </div>
    </div>
  </div>
</details>`;

function showReport(host,result,source,hints,linkMask){
  const {overlay,mask,...record}=result;
  const usable=result.status==='review'&&Boolean(mask);
  const part=([key,title])=>{
    const {state,note}=result.parts[key];
    return `<div><b class="${state==='found'?'':'ls-warn'}">${title} · ${states[state]||'待核对'}</b>
      <small>${esc(note)}</small></div>`;
  };
  host.innerHTML=`<div class="ls-evidence">${Object.entries(names).map(part).join('')}</div>
    <small>黄圈为剑格，青圈为鞘口，紫圈为待核挂点。绿色允许修改，橙色保护手部，蓝色保护衣袖。</small>
    <p>本次允许修改 · ${usable?result.targets.map(k=>names[k]||esc(k)).join('、'):'无'}</p>
    ${result.reason?'<small class="ls-warn">'+esc(result.reason)+'</small>':''}
    <p>前景保护 · 手部 ${Number(result.protected.hands)} 像素 · 衣袖 ${Number(result.protected.sleeves)} 像素</p>
    <div class="wb-line"><a data-locate-record>下载定位 JSON</a>${usable?'<a data-locate-mask>下载蒙版 PNG</a><button type="button" class="btn sm" data-locate-use>用此蒙版对照</button>':''}</div>
    <small>${usable?'请目视核对遮挡与白色允许区域。精修后可在下方用同一张蒙版比对。':'定位依据不足，暂不提供蒙版。看不清剑格或方向时请保留待核对。'}</small>`;
  const name='prop-'+result.pose+'-'+result.proof.slice(0,12);
  const link=host.querySelector('[data-locate-record]');
  link.download=name+'.json';
  recordLink(link,{...record,source,hints});
  if(usable){
    const png=host.querySelector('[data-locate-mask]');
    png.href='data:image/png;base64,'+mask;
    const filename=name+'-mask.png';
    png.download=filename;
    // Keep the trusted response in this closure. A changed link must never change the mask.
    const use=host.querySelector('[data-locate-use]');
    use.onclick=()=>{
      if(!host.contains(use))return;
      const file=new File([Uint8Array.from(atob(mask),ch=>ch.charCodeAt(0))],filename,{type:'image/png'});
      linkMask(file,{...record,hints});
    };
  }
}

export function propLocate(host,endpoint,signal,useMask){
  host.querySelector('[data-repair-pair]').insertAdjacentHTML('beforebegin',template);
  const el=host.querySelector('[data-prop-locate]');
  const q=k=>el.querySelector('[data-locate-'+k+']');
  const panel=el.querySelector('.ls-locate'),pose=q('pose'),status=q('status'),report=q('report');
  const canvas=q('canvas'),overlay=q('image'),auto=q('auto'),adjust=q('adjust'),apply=q('apply');
  let original,pending,image,cursor,points=[];
  function clear(){
    useMask(null);
    pending?.abort();
    pending=null;
    points=[];
    image=null;
    canvas.width=canvas.height=1;
    overlay.removeAttribute('src');
    panel.hidden=true;
    status.textContent='';
    report.replaceChildren();
    auto.disabled=!original;
  }
  function guide(enabled){
    overlay.hidden=adjust.hidden=enabled;
    canvas.hidden=q('reset').hidden=apply.hidden=q('help').hidden=!enabled;
    if(enabled){
      useMask(null);
      points=[];
      cursor=[Math.floor(image.naturalWidth/2),Math.floor(image.naturalHeight/2)];
      report.replaceChildren();
      draw();
      canvas.focus({preventScroll:true});
    }
  }
  function draw(){
    const w=image.naturalWidth,h=image.naturalHeight;
    drawRepairCrop(canvas,image,[0,0,w,h]);
    const ctx=canvas.getContext('2d');
    const size=Math.max(6,Math.min(canvas.width,canvas.height)/55);
    function mark([x,y],color){
      ctx.beginPath();
      ctx.arc(x*canvas.width/w,y*canvas.height/h,size,0,2*Math.PI);
      ctx.lineWidth=3;
      ctx.strokeStyle='#141619';
      ctx.stroke();
      ctx.lineWidth=1.5;
      ctx.strokeStyle=color;
      ctx.stroke();
    }
    points.forEach(p=>mark(p,'#57ffcb'));
    if(points.length<2)mark(cursor,'#fff');
    status.textContent=['第一点 · 请选择剑格中心','第二点 · 请沿剑尖方向选择一点','已标记两点，请重新定位或重置标记'][points.length];
    apply.disabled=points.length!==2;
  }
  function place([x,y]){
    if(points.length>=2)return;
    cursor=[Math.floor(x),Math.floor(y)];
    if(points.length&&points[0].every((v,i)=>v===cursor[i]))return;
    points.push(cursor);
    draw();
  }
  canvas.onclick=e=>{
    const point=containedPoint(e,[0,0,image.naturalWidth,image.naturalHeight]);
    if(point)place(point);
  };
  canvas.onkeydown=e=>{
    const move={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
    if(e.key==='Enter'||e.key===' '){e.preventDefault();place(cursor);return;}
    if(!Object.hasOwn(move,e.key)||points.length>=2)return;
    e.preventDefault();
    const dims=[image.naturalWidth,image.naturalHeight];
    cursor=cursor.map((p,i)=>Math.max(0,Math.min(dims[i]-1,p+move[e.key][i]*(e.shiftKey?1:5))));
    draw();
  };
  async function locate(hints){
    clear();
    const controller=pending=new AbortController();
    const valid=()=>controller===pending&&!signal.aborted&&el.isConnected;
    auto.disabled=true;
    status.textContent='正在定位并检查前景遮挡…';
    try{
      const {record,file,src}=original;
      const blob=file||await request(src,{signal:controller.signal},{blob:true});
      if(!valid())return;
      if(blob.size>32*1024**2)throw Error('单图不能超过 32 MiB');
      const body=new FormData();
      body.set('file',blob,'profile.png');
      body.set('pose',pose.value);
      body.set('side',record.side);
      body.set('hip',record.hip);
      if(hints)body.set('hints',JSON.stringify(hints));
      const result=await request(endpoint+'/prop-locate',{signal:controller.signal,method:'POST',body},{timeoutMs:60000});
      if(!valid())return;
      overlay.src='data:image/png;base64,'+result.overlay;
      const [base]=await Promise.all([repairImage(blob,result),overlay.decode()]);
      if(!valid())return;
      image=base;
      const label=pose.selectedOptions[0].textContent+' · '+(result.mode==='guided'?'两点校正':'自动定位');
      showReport(report,result,record,hints,(file,location)=>{
        if(el.isConnected&&!signal.aborted)useMask({file,record:location,label});
      });
      status.textContent=(result.mode==='guided'?'两点校正':'自动定位')+(result.status==='review'?' · 请复核':' · 证据不足');
      guide(false);
      panel.hidden=false;
    }catch(error){if(valid())status.textContent=error.message;}
    finally{if(valid()){pending=null;auto.disabled=false;}}
  }
  signal.addEventListener('abort',clear,{once:true});
  el.oninput=e=>e.stopPropagation();
  pose.onchange=clear;
  auto.onclick=()=>locate(null);
  adjust.onclick=q('reset').onclick=()=>guide(true);
  apply.onclick=()=>locate(points);
  return source=>{
    original=source;
    clear();
    q('source').textContent=source?.title||'请先选择侧身图或另选实验图';
  };
}
