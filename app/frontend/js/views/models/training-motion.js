import {request} from '../../api.js';
import {escapeHtml as esc} from '../../util.js';
import {fullReference} from './training-review.js';
import {framePoint,names} from './training-parts.js';

const sessions=new WeakMap();
const catalog=item=>(item.templates||[]).filter(t=>Object.keys(names).some(k=>t.parts[k]));
const button=(id,label)=>`<button type="button" class="btn" data-mv-${id}>${label}</button>`;
const labels={review:'低置信',conflict:'轨迹冲突',occluded:'遮挡',lost:'失跟',linked:'剑柄联动'};

export function motionEditor(item) {
  const templates=catalog(item);
  if(!templates.length) return '<p>在局部修复中登记可用的道具部件后，可跟踪短片。</p>';
  return `<details class="wb-motion"><summary>道具自动分割与跨帧跟踪</summary>
    <p>选一段首帧可见佩剑的 H.264 MP4，恒定帧率，最多 121 帧、720p、32 MiB。预览静音，不替换候选图。</p>
    <div class="wb-fields">
      <label>身份模板<select data-mv-template>${templates.map(t=>`<option value="${Number(t.id)}">${esc(t.name)} · v${Number(t.version)}</option>`).join('')}</select></label>
      <label>选择原片<input type="file" accept="video/mp4" data-mv-file></label>
    </div>
    <div data-mv-editor hidden>
      <div class="wb-fields">
        <label>部件<select data-mv-component></select></label>
        <label>宽度（原片像素）<input type="number" min="4" max="512" data-mv-width></label>
      </div>
      <div class="wb-line"><canvas width="156" height="108" data-mv-ref aria-label="参考部件起点和终点"></canvas>
        <span>按参考图 1 → 2 的顺序，在原片点两端中点。可切换部件继续标记，剑柄能辅助找回剑格。</span></div>
      <div class="wb-draw">
        <video muted playsinline data-mv-raw></video>
        <video muted playsinline data-mv-review hidden></video>
        <video muted playsinline data-mv-fixed hidden></video>
        <svg aria-label="原片标记"><polygon/><circle r="4"/></svg>
      </div>
      <div class="wb-line" data-mv-controls hidden>
        <select aria-label="对照画面" data-mv-view><option value="raw">原片</option><option value="review">分层</option><option value="fixed">修复</option></select>
        ${button('play','播放')}${button('prev','上一帧')}${button('next','下一帧')}
        <output data-mv-position></output>
        <input type="range" aria-label="定位原片帧" min="0" value="0" step="1" data-mv-frame>
      </div>
      <div class="wb-line" data-mv-keys></div>
      <div class="wb-line">${button('remove','撤掉当前标记')}${button('reset','清空标记')}</div>
    </div>
    <button type="button" class="btn" data-op="fill-track" disabled>分割并跟踪</button>
    <p role="status" data-mv-note></p>
    <div data-mv-result hidden>
      <p>绿为贴合区域，红为疑似手指，蓝为衣袖或背景，橙框为待核查。点下方区间回到原片，必要时补两点，重新跟踪。</p>
      <div data-mv-stats></div>
      <div class="wb-line"><a data-mv-export download="prop-preview.mp4">保存静音预览</a>
        <a data-mv-log download="prop-track.json">保存轨迹</a></div>
    </div>
  </details>`;
}

function corners({a:[x,y],b:[u,v],width},[w,h]) {
  const d=Math.hypot(x-u,y-v);
  if(d<5 || !Number.isInteger(width) || width<4 || width>512) throw Error('请拉开两个端点，宽度为 4 至 512 的整数');
  const dx=(v-y)*width/(2*d), dy=(x-u)*width/(2*d);
  const pts=[[x-dx,y-dy],[x+dx,y+dy],[u+dx,v+dy],[u-dx,v-dy]].map(p=>p.map(Math.round));
  if(pts.some(([a,b])=>a<0||b<0||a>=w||b>=h)) throw Error('选区超出画面，请缩小宽度或重新点选');
  return pts;
}

function videoBlob(text){
  const data=atob(text), bytes=new Uint8Array(data.length);
  for(let i=0;i<data.length;i++) bytes[i]=data.charCodeAt(i);
  return new Blob([bytes],{type:'video/mp4'});
}

function reference(canvas,source){
  const ctx=canvas.getContext('2d');
  const points=source.corners;
  const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
  const [cx,cy]=[xs,ys].map(a=>(Math.min(...a)+Math.max(...a))/2);
  const scale=Math.min(124/(Math.max(...xs)-Math.min(...xs)),78/(Math.max(...ys)-Math.min(...ys)));
  const img=new Image();
  canvas.hidden=true;
  canvas.dataset.ref=JSON.stringify(source);
  img.onload=()=>{
    if(!canvas.isConnected||canvas.dataset.ref!==JSON.stringify(source))return;
    canvas.hidden=false;
    ctx.clearRect(0,0,156,108);
    ctx.drawImage(img,78-cx*scale,54-cy*scale,img.width*scale,img.height*scale);
    ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='bold 13px sans-serif';
    for(const i of [0,2]){
      const x=78+scale*((xs[i]+xs[i+1])/2-cx),y=54+scale*((ys[i]+ys[i+1])/2-cy);
      ctx.beginPath();ctx.arc(x,y,10,0,Math.PI*2);
      ctx.fillStyle=i?'#f9b345':'#73e7bd';ctx.fill();
      ctx.fillStyle='#152136';ctx.fillText(i?'2':'1',x,y);
    }
  };
  img.src=fullReference(source.ref);
}

function describe(container,report,jump){
  container.replaceChildren();
  for(const [key,t] of Object.entries(report.tracks)){
    const block=document.createElement('div'),title=document.createElement('strong');
    const acc=t.raw_jitter==null?'':` · 平滑前后中心二阶差分 ${t.raw_jitter.toFixed(2)} → ${t.smooth_jitter.toFixed(2)} px/帧²`;
    title.textContent=`${names[key]}　贴合 ${t.rows.filter(r=>r.painted).length} / ${t.rows.length} 帧${acc}`;
    block.append(title);
    for(const {state,first,last} of t.spans) {
      if(!labels[state]) continue;
      const btn=document.createElement('button');
      btn.type='button';btn.className='btn';
      btn.textContent=labels[state]+' '+first+(last===first?'':'–'+last);
      btn.onclick=()=>jump(key,first);
      block.append(btn);
    }
    container.append(block);
  }
}

export function mountMotion(card,item) {
  const box=card.querySelector('.wb-motion');
  if(!box)return;
  const get=id=>box.querySelector('[data-mv-'+id+']');
  const file=get('file'), part=get('component'), width=get('width'), view=get('view');
  const run=box.querySelector('[data-op=fill-track]'), svg=box.querySelector('svg');
  const input=get('raw'), slider=get('frame'), template=get('template');
  const source=()=>catalog(item).find(t=>t.id===Number(template.value));
  const note=text=>{get('note').textContent=text;};
  const marks=new Map(), urls=new Map();
  let size,video,frame=0,start=null,pending;
  const id=()=>part.value+'-'+frame;
  const active=()=>get(view.value);

  function release(key) {
    if(!urls.has(key))return;
    const el=get(key);
    if(el.tagName==='VIDEO') {el.pause();el.removeAttribute('src');el.load();}
    else el.removeAttribute('href');
    URL.revokeObjectURL(urls.get(key));
    urls.delete(key);
  }
  function put(key,blob){
    const url=URL.createObjectURL(blob);
    urls.set(key,url);
    get(key).src=url;
  }
  function draw(){
    const k=marks.get(id()), raw=view.value==='raw';
    const stopped=raw && input.paused;
    svg.style.display=stopped?'':'none';
    const dot=svg.querySelector('circle');
    dot.style.display=start?'':'none';
    if(start){dot.setAttribute('cx',start[0]);dot.setAttribute('cy',start[1]);}
    svg.querySelector('polygon').setAttribute('points',!start && k?k.corners.map(p=>p.join(',')).join(' '):'');
    get('remove').disabled=!start&&!k;
    get('reset').disabled=!marks.size&&!start;
    get('play').textContent=active().paused?'播放':'暂停';
    get('position').textContent=frame+' / '+(video?video.count-1:0)+' 帧';
    slider.value=frame;
    run.disabled=!!pending||!size||!marks.size||!!start;
  }
  function show(index,mode='raw') {
    start=null;
    frame=video?Math.min(video.count-1,Math.max(0,index)):0;
    view.value=mode;
    for(const key of ['raw','review','fixed']){
      const el=get(key);
      el.pause();
      el.hidden=key!==mode;
    }
    if(marks.has(id()))width.value=marks.get(id()).width;
    if(video && urls.has(mode))active().currentTime=(frame+0.1)/video.fps;
    draw();
  }
  function invalidate(){
    pending?.abort();
    pending=null;
    get('result').hidden=true;
    get('stats').replaceChildren();
    get('export').removeAttribute('href');
    view.options[1].disabled=view.options[2].disabled=true;
    release('review');release('fixed');release('log');
    if(view.value!=='raw'||!input.paused)show(frame);
    note('');
  }
  function list(){
    get('keys').replaceChildren();
    for(const m of marks.values()){
      const btn=document.createElement('button');
      btn.type='button';btn.className='btn';btn.textContent=names[m.component]+' · '+m.frame+' 帧';
      btn.onclick=()=>jump(m.component,m.frame);
      get('keys').append(btn);
    }
    draw();
  }
  function guide(){
    if(size)reference(get('ref'),source().parts[part.value]);
  }
  function jump(key,index){
    part.value=key;
    guide();
    show(index);
    get('editor').scrollIntoView({block:'nearest'});
    note('已定位到原片，可重新点选两端或逐帧检查。');
  }
  function reset(){
    start=null;
    marks.clear();
    invalidate();
    show(0);
    list();
  }
  function preset(){
    part.replaceChildren();
    for(const [k,v] of Object.entries(names))if(source().parts[k])part.add(new Option(v,k));
    reset();guide();
  }
  template.onchange=preset;
  part.onchange=()=>{guide();show(frame);note('点选'+names[part.value]+'的两端。');};
  get('reset').onclick=reset;
  get('remove').onclick=()=>{
    if(start)start=null;
    else {invalidate();marks.delete(id());}
    list();note('');
  };
  function mark(a,b){
    const m={a,b,component:part.value,frame,width:width.valueAsNumber};
    invalidate();
    try {
      m.corners=corners(m,size);
      if(!marks.has(id())&&[...marks.values()].filter(r=>r.component===m.component).length>=12)
        throw Error('每个部件最多 12 个标记，请先移除旧标记');
      marks.set(id(),m);
      width.value=m.width;
      start=null;
      note('已标记'+names[m.component]+'，可调整宽度、换部件或开始跟踪。');
    } catch(err) {
      if(marks.has(id()))width.value=marks.get(id()).width;
      note(err.message);
    }
    list();
  }
  svg.onclick=e=>{
    if(!size||!input.paused||input.seeking||view.value!=='raw')return;
    const p=framePoint(svg,e,size,Math.round);
    if(!p)return;
    if(start)mark(start,p);
    else {invalidate();start=p;note('再点另一端。');draw();}
  };
  width.onchange=()=>{
    const m=marks.get(id());
    if(m&&!start)mark(m.a,m.b);
  };
  file.onchange=()=>{
    release('raw');
    size=video=null;
    get('controls').hidden=get('editor').hidden=true;
    reset();
    const clip=file.files[0];
    if(!clip)return;
    if(clip.size>32*1024**2){note('原片超过 32 MiB，请先截取动作片段。');return;}
    put('raw',clip);
  };
  input.onerror=()=>{if(urls.has('raw'))note('无法播放原片，请使用 H.264 MP4。');};
  input.onloadedmetadata=()=>{
    if(input.currentSrc!==urls.get('raw'))return;
    const w=input.videoWidth,h=input.videoHeight;
    if(Math.min(w,h)<64||Math.max(w,h)>1280||w*h>921600||w%2||h%2){
      note('请选择不超过 720p 的偶数宽高视频。');return;
    }
    size=[w,h];guide();
    width.value=Math.max(6,Math.round(Math.min(w,h)*0.05));
    svg.setAttribute('viewBox','0 0 '+w+' '+h);
    get('editor').hidden=false;
    note('在首帧点选'+names[part.value]+'的两端。');
    draw();
  };

  slider.oninput=()=>show(+slider.value,view.value);
  view.onchange=()=>show(frame,view.value);
  get('prev').onclick=()=>show(frame-1,view.value);
  get('next').onclick=()=>show(frame+1,view.value);
  get('play').onclick=async()=>{
    if(!active().paused){show(Math.floor(active().currentTime*video.fps),view.value);return;}
    start=null;
    try{await active().play();draw();}catch{note('无法播放，请检查视频编码。');}
  };
  for(const el of box.querySelectorAll('video')){
    el.ontimeupdate=()=>{
      if(!video||el!==active()||el.paused)return;
      frame=Math.min(video.count-1,Math.floor(el.currentTime*video.fps));
      draw();
    };
    el.onended=()=>{if(video&&el===active())show(video.count-1,view.value);};
  }
  preset();
  async function submit({path,valid,opts}){
    if(run.disabled)return;
    invalidate();
    const job=new AbortController();
    pending=job;
    const cancel=()=>job.abort();
    opts.signal?.addEventListener('abort',cancel,{once:true});
    const selected=source();
    const tracks=Object.keys(names).map(component=>({
      template:selected.id,version:selected.version,component,
      marks:[...marks.values()].filter(m=>m.component===component)
        .sort((a,b)=>a.frame-b.frame).map(({frame,corners})=>({frame,corners}))
    })).filter(t=>t.marks.length);
    const body=new FormData();
    body.append('file',file.files[0]);
    body.append('spec',JSON.stringify({proof:item.proof,size,tracks}));
    note('正在跟踪和核对遮挡区域…');
    draw();
    try{
      const out=await request(path+'/repair/track',{method:'POST',signal:job.signal,body},{timeoutMs:190000});
      if(pending!==job||!valid()||!box.isConnected)return;
      video=out.report.video;
      slider.max=video.count-1;
      for(const key of ['review','fixed'])put(key,videoBlob(out[key]));
      urls.set('log',URL.createObjectURL(new Blob([JSON.stringify(out.report,null,2)],{type:'application/json'})));
      get('log').href=urls.get('log');
      get('export').href=urls.get('fixed');
      get('result').hidden=get('controls').hidden=false;
      view.options[1].disabled=view.options[2].disabled=false;
      describe(get('stats'),out.report,jump);
      show(frame,'review');
      const changed=out.report.frames.filter(r=>r.changed).length;
      note(`${changed} / ${video.count} 帧有局部修改，保护区越界 0。帧号从 0 开始，联动与遮挡请逐段复核。`);
    } catch(err) {
      if(pending===job && !job.signal.aborted){invalidate();note(err.message);}
    } finally {
      opts.signal?.removeEventListener('abort',cancel);
      if(pending===job)pending=null;
      draw();
    }
  }
  sessions.set(box,{submit,dispose(){
    pending?.abort();
    pending=null;
    for(const key of [...urls.keys()])release(key);
    sessions.delete(box);
  }});
}

export function disposeMotion(host){
  host.querySelectorAll('.wb-motion').forEach(box=>sessions.get(box)?.dispose());
}

export function trackMotion(ctx){
  return sessions.get(ctx.card.querySelector('.wb-motion'))?.submit(ctx);
}
