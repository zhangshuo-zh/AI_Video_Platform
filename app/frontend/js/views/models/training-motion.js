import {request} from '../../api.js';
import {escapeHtml as esc} from '../../util.js';
import {fullReference} from './training-review.js';
import {framePoint,names,partViews} from './training-parts.js';

const sessions=new WeakMap();
const catalog=item=>(item.templates||[]).filter(t=>Object.keys(names).some(k=>t.parts[k]));
const button=(id,label)=>`<button type="button" class="btn" data-mv-${id}>${label}</button>`;
const labels={resumed:'鞘口重识别',review:'低置信',conflict:'轨迹冲突',occluded:'遮挡',lost:'失跟',linked:'剑柄联动',recovered:'双向找回',independent:'鞘口独立跟踪'};

export function motionEditor(item) {
  const templates=catalog(item);
  if(!templates.length) return '<p>在局部修复中登记可用的道具部件后，可跟踪短片。</p>';
  return `<details class="wb-motion"><summary>道具自动分割与跨帧跟踪</summary>
    <p>选择 H.264 MP4，恒定帧率，最多 121 帧、720p、32 MiB。预览静音，不替换候选图。</p>
    <div class="wb-fields">
      <label>身份模板<select data-mv-template>${templates.map(t=>`<option value="${Number(t.id)}">${esc(t.name)} · v${Number(t.version)}</option>`).join('')}</select></label>
      <label>跟踪方式<select data-mv-mode></select></label>
      <label>选择原片<input type="file" accept="video/mp4" data-mv-file></label>
    </div>
    ${item.atlas?`<div class="ls-holder">
      <label><input type="checkbox" data-mv-holder ${item.binding?.proof?'checked':'disabled'}>绑定持剑人 · ${esc(item.character)}</label>
      <small data-mv-identity></small></div>`:''}
    <p data-mv-guide></p>
    <div data-mv-aspects>
      <p data-mv-registered></p>
      <label><input type="checkbox" data-mv-sample> 用本片原帧试配缺少的视角</label>
      <p>优先用已登记视角。试配只用于本次预览，不写入模板。缺少鞘口端面或背面图时，默认只标位置。</p>
    </div>
    <div data-mv-editor hidden>
      <div class="wb-fields" data-mv-manual>
        <label>部件<select data-mv-component></select></label>
        <label>宽度（原片像素）<input type="number" min="4" max="512" data-mv-width></label>
      </div>
      <div class="wb-line" data-mv-manual><canvas width="156" height="108" data-mv-ref aria-label="参考部件起点和终点"></canvas>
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
      <div class="wb-line" data-mv-keys data-mv-manual></div>
      <div class="wb-line" data-mv-manual>${button('remove','撤掉当前标记')}${button('reset','清空标记')}</div>
    </div>
    <button type="button" class="btn" data-op="fill-track" disabled>分割并跟踪</button>
    <p role="status" data-mv-note></p>
    <div data-mv-result hidden>
      <p>绿为贴合区域，红为疑似手指，蓝为衣袖或背景，橙框为待核查。紫圈标记挂点，青色十字标记翻转或找回位置。点区间定位，切换画面核对。${item.atlas?'持剑归属不明的帧保留原画。':'必要时改用手动跟踪。'}</p>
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
  if(report.auto){
    const {mounts,seams,mode}=report.auto;
    const add=(text,rows,key)=>{
      const block=document.createElement('div'),title=document.createElement('strong');
      title.textContent=text;
      block.append(title);
      for(let start=0;start<rows.length;start++){
        const state=rows[start];
        if(!state)continue;
        const first=start;
        while(rows[start+1]===state)start++;
        const btn=document.createElement('button');
        btn.type='button';btn.className='btn';
        btn.textContent=state+' '+first+(start===first?'':'–'+start);
        btn.onclick=()=>jump(key,first,true);
        block.append(btn);
      }
      container.append(block);
    };
    const visible=mounts.filter(m=>m.point).length;
    add(visible?`腰带挂点　可见 ${visible} / ${mounts.length} 帧 · 仅提示，不重绘`:'腰带挂点　证据不足，未标记',
        mounts.map(m=>m.point?'可见':m.state==='hidden'?'未确认':''),'guard');
    if(mode==='draw'){
      const n=seams.filter(g=>g?.painted).length;
      add(n?`鞘口接缝　局部修补 ${n} 帧 · 留意反光与金属边缘`:'鞘口接缝　未修补',
          seams.map(g=>g?(g.painted?'修补':'保护') : ''),'sheath');
    }else if(mode==='swing'){
      const marks=report.frames.map(f=>f.stabilized>0?'已稳定':'');
      const n=marks.filter(Boolean).length;
      add(n?`剑格纹样　稳定 ${n} / ${marks.length} 帧 · 核对急转与细纹`:'剑格纹样　相邻证据不足，未调整',marks,'guard');
    }
    const owners=report.auto.ownership||[];
    const joints=report.auto.holder||[];
    if(joints.length){
      const active=joints.filter(j=>j.reason==='linked'||j.reason==='flow').length;
      const n=report.frames.filter(x=>x.changed).length;
      const reasons={linked:'骨骼确认',flow:'双向光流',absent:'未确认角色',lookalike:'角色相似',hand:'手部不明',grip:'握柄不符',competing:'多剑冲突',crossing:'剑格重叠',short:'连续证据不足'};
      add(`持剑人 · 关联 ${active} / ${joints.length} 帧 · 实修 ${n} 帧 · 黄线为手臂，青线为手指`,joints.map((j,i)=>owners[i]==='returned'?'重新找回':reasons[j.reason]||'待复核'),'guard');
      container.lastElementChild.dataset.mvBinding='';
    }
    const states={matched:'已确认归属',overlap:'剑格重叠',ambiguous:'归属相近',unresolved:'暂缓贴合',returned:'重新确认',unverified:'返回待核'};
    if(!joints.length&&owners.some(v=>states[v]))add('持剑归属 · 点区间核对',owners.map(v=>states[v]||''),'guard');
    for(const [key,t] of Object.entries(report.tracks)){
      const protectedFrames=t.rows.map(r=>r.texture?'细节保护':'');
      if(protectedFrames.some(Boolean))add(names[key]+' · 自适应纹样',protectedFrames,key);
      const labels=t.rows.map(row=>{
        if(!row.view)return '';
        const kind=row.state==='reidentified'?'重新识别':partViews[key]?.[row.view]||'';
        const usage=row.reference==='observe'?'仅定位':row.reference==='sample'?'本片试配':
          row.reference==='main'?'主视角':'已登记';
        return kind+' · '+usage;
      });
      if(labels.some(Boolean))add(names[key]+'　视角与找回',labels,key);
      const seeds=(report.auto.candidates||[]).filter(c=>c.component===key);
      if(seeds.length){
        const points=Array(t.rows.length).fill('');
        for(const seed of seeds)points[seed.frame]=partViews[key][seed.view]+(seed.applied?'样本':'建议');
        add(names[key]+'　原片取样',points,key);
      }
    }
  }
  for(const [key,t] of Object.entries(report.tracks)){
    const block=document.createElement('div'),title=document.createElement('strong');
    const acc=t.raw_jitter==null||t.smooth_jitter==null?'':` · 平滑前后中心二阶差分 ${t.raw_jitter.toFixed(2)} → ${t.smooth_jitter.toFixed(2)} px/帧²`;
    title.textContent=`${names[key]}　贴合 ${t.rows.filter(r=>r.painted).length} / ${t.rows.length} 帧${acc}`;
    block.append(title);
    for(const {state,first,last} of t.spans) {
      if(!labels[state]) continue;
      const btn=document.createElement('button');
      btn.type='button';btn.className='btn';
      btn.textContent=labels[state]+' '+first+(last===first?'':'–'+last);
      btn.onclick=()=>jump(key,first,state==='independent');
      block.append(btn);
    }
    container.append(block);
  }
  const raster=report.video?.raster;
  if(raster?.sha256){
    const block=document.createElement('div');
    const [,matrix,full,format]=raster.profile;
    const profile=format==='planar8-q14-v1'?`BT.${matrix} · ${full?'全幅':'限幅'}`:'兼容解码';
    block.textContent=`解码摘要　${profile} · RGB ${raster.sha256.slice(0,12)}`;
    block.title='RGB SHA-256　'+raster.sha256+' · 完整逐帧摘要见轨迹文件';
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
  const mode=get('mode'), bound=get('holder');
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
    const stopped=!mode.value && raw && input.paused;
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
    run.disabled=!!pending||!size||(!mode.value&&(!marks.size||!!start));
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
    if(size&&!mode.value)reference(get('ref'),source().parts[part.value]);
  }
  function jump(key,index,review=false){
    part.value=key;
    guide();
    show(index,review?'review':'raw');
    get('editor').scrollIntoView({block:'nearest'});
    note(mode.value?'已定位，可切换原片、分层和修复逐帧比对。':'已定位到原片，可重新点选两端或逐帧检查。');
  }
  function reset(){
    start=null;
    marks.clear();
    invalidate();
    show(0);
    list();
  }
  function changeMode(){
    start=null;
    invalidate();
    for(const el of box.querySelectorAll('[data-mv-manual]'))el.hidden=!!mode.value;
    get('aspects').hidden=!mode.value;
    const views=source().views||{};
    const used=Object.entries(views).flatMap(([key,part])=>
      key==='sheath'&&mode.value!=='draw'?[]:Object.keys(part).filter(v=>part[v]).map(v=>names[key]+partViews[key][v]));
    get('registered').textContent=used.length?'已登记附加视角　'+used.join('、'):'目前使用主视角，可在道具身份模板中补充视角。';
    get('guide').textContent=mode.value==='draw'?'剑格离开后独立跟踪可见鞘口。仅在两段金属套之间修补银白接缝。':
      mode.value?'自动跟踪剑格和挂点。仅在双向匹配的贴合区域内稳定纹样。':
      '在原片上标记可见部件。模板包含剑格可自动挥剑跟踪，补齐剑鞘可自动处理拔剑。';
    if(bound){
      get('identity').textContent=bound.checked?'用定妆图核对发色与衣色，再检查肩、肘、腕和 21 个手部点。人物不明时保留原画。':
        (bound.disabled?(item.binding?.note||'缺少角色参考')+'。':'')+'当前只按道具判断，使用同款剑时可能选错人。';
    }
    run.textContent=mode.value?'自动跟踪并预览':'分割并跟踪';
    guide();show(frame);
  }
  mode.onchange=()=>{get('sample').checked=false;changeMode();};
  get('sample').onchange=changeMode;
  if(bound)bound.onchange=changeMode;
  function preset(){
    const {guard,sheath}=source().parts;
    mode.replaceChildren();
    if(guard&&sheath)mode.add(new Option('自动 · 拔剑','draw'));
    if(guard)mode.add(new Option('自动 · 挥剑','swing'));
    if(!item.atlas)mode.add(new Option('手动 · 两点标记',''));
    else {
      template.closest('label').hidden=true;
      get('sample').closest('label').hidden=true;
      get('aspects').lastElementChild.textContent='多人同镜时按剑柄与握持位置核验归属。证据不足或重叠时暂停该帧修复。';
    }
    part.replaceChildren();
    for(const [k,v] of Object.entries(names))if(source().parts[k])part.add(new Option(v,k));
    get('sample').checked=false;reset();changeMode();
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
    if(mode.value||!size||!input.paused||input.seeking||view.value!=='raw')return;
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
    note(mode.value?'视频已就绪，可直接跟踪。':'在首帧点选'+names[part.value]+'的两端。');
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
    const auto=mode.value||undefined;
    const components=auto?(auto==='draw'?['guard','sheath']:['guard']):Object.keys(names);
    const tracks=components.map(component=>({
      template:selected.id,version:selected.version,component,
      marks:auto?[]:[...marks.values()].filter(m=>m.component===component)
        .sort((a,b)=>a.frame-b.frame).map(({frame,corners})=>({frame,corners}))
    })).filter(t=>auto||t.marks.length);
    const body=new FormData();
    body.append('file',file.files[0]);
    body.append('spec',JSON.stringify({proof:item.proof,size,tracks,auto,holder:bound?.checked?item.binding.proof:undefined,sample_views:!!auto&&get('sample').checked}));
    note('正在跟踪和核对遮挡区域…');
    draw();
    try{
      const out=await request(path+'/repair/track',{method:'POST',signal:job.signal,body},{timeoutMs:190000});
      if(pending!==job||!valid()||!box.isConnected)return;
      if((out.report.request?.holder||null)!==(bound?.checked?item.binding.proof:null))throw Error('持剑人绑定已变化，请重新预览');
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
      note(!changed&&bound?.checked?'没有通过持剑人核验。请查看分层中的暂停原因，检查定妆图和持剑手。':!changed&&auto?('没有确认可贴合的部件，保留原片。'+(item.atlas?'请核对持剑归属和参考图，或换用握柄清晰的片段。':'可切换手动模式补点。')):`${changed} / ${video.count} 帧有局部修改，保护区越界 0。帧号从 0 开始，联动与遮挡请逐段复核。`);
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
