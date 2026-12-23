import {escapeHtml as esc} from '../../util.js';

const labels={trigger:'触发词',face:'面部与年龄',hair:'发色与发型',garment:'服装与配色',crown:'发冠与头饰',sword:'剑柄与剑鞘'};
const hints=['character','young adult man','long red hair','green hanfu','jade crown and hairpin','jade hilt and dark scabbard'];
const targets={people:'单人构图',direction:'鼻尖与身体朝向',mount:'佩剑挂点'};
const states={match:'相符',mismatch:'不符',uncertain:'待核对'};
const views={left:'朝左',right:'朝右',other:'非正侧',front:'正面',unknown:'不明'};
const hips={left:'自身左腰',right:'自身右腰'};
const count={one:'一人',multiple:'多个人形',none:'未检出人物',unknown:'人数不明'};
const sword={belt:'近侧带剑',hand:'手持',multiple:'多把剑',absent:'未见佩剑',hidden:'遮挡',floating:'悬空',unknown:'看不清'};
const contact={visible:'连接可见',hidden:'连接遮挡',unknown:'挂点不明'};
const parts={both:'柄鞘可见',partial:'仅见局部',none:'未见柄鞘',unknown:'细节不明'};

export function hipField(){
  return `<label>佩剑挂点<select data-hip><option value="right">人物自身右腰</option><option value="left">人物自身左腰</option></select></label>`;
}

export function attributeFields(hip=true){
  return `<div class="ls-fields">${Object.entries(labels).map(([k,v],i)=>`<label>${v}<input type="text" data-attr="${k}" maxlength="${i?96:48}" placeholder="${hints[i]}"></label>`).join('')}${hip?hipField():''}</div>
    <label><input type="checkbox" data-focus-hip> 腰部区域加强 · 仅限近侧，固定 3∶4 全身构图</label>
    <small>每格一条英文短语，方向由侧身选项决定。佩剑被挡住时不要强行画到近侧。</small>`;
}

export function readAttributes(panel,side){
  const result={hip:panel.querySelector('[data-hip]').value,focus:panel.querySelector('[data-focus-hip]').checked};
  if(result.focus && result.hip!==side) throw Error('佩剑在远侧，请先关闭腰部区域加强');
  for(const [key,label] of Object.entries(labels)){
    const el=panel.querySelector('[data-attr='+key+']');
    const value=el.value.trim();
    if(!(key==='trigger'?/^[\p{L}\p{N}_-]+$/u:/^[\p{L}\p{N}_ .'-]+$/u).test(value)){
      el.focus();
      throw Error('请填写'+label+'，不加逗号、括号或权重');
    }
    result[key]=value;
  }
  return result;
}

export function profileChecks(report){
  if(!report) return '';
  const {evidence:e,checks,shape}=report;
  const conflict=e.people==='one'&&views[e.view]&&['left','right'].includes(e.view)&&['left','right'].includes(e.body)&&e.view!==e.body;
  const cue=shape&&shape.iou>=.65&&shape.iou-shape.mirror>=.08?'轮廓支持目标方向':shape&&shape.mirror>shape.iou+.08?'镜像更接近，请检查方向':'请复看人物轮廓';
  const details={people:count[e.people],direction:`鼻尖${views[e.view]} · 身体${views[e.body]}`,
    mount:`${sword[e.sword]} · ${contact[e.contact]} · ${parts[e.parts]}`};
  return `<div class="ls-evidence">${Object.entries(targets).map(([k,v])=>`<div>
      <b>${v} · <span class="${checks[k]==='match'?'':'ls-warn'}">${states[checks[k]]||'待核对'}</span></b>
      <small>${esc(details[k])}</small></div>`).join('')}</div>
    ${conflict?'<small class="ls-warn">模型对鼻尖与身体的判断冲突，请对照侧脸和鞋尖。</small>':''}
    ${report.depth_proof?`<small>${shape?`${cue} · 同向 ${(shape.iou*100).toFixed(1)}%　镜像 ${(shape.mirror*100).toFixed(1)}%`:'轮廓不可用，请核对画幅或背景'}</small>`:''}
    <small>目标${views[report.side]} · ${hips[report.hip]}${report.near?'在近侧，请放大检查腰带、护手和剑鞘的连接。':'在远侧，遮挡不能证明挂点正确。'} 仅供复核。</small>`;
}


export function profileZoom(src){
  if(!src) return '';
  const picture=(label,part)=>`<figure><div><img loading="lazy" src="${esc(src)}" alt="${label}" class="ls-crop-${part}"></div><figcaption>${label}</figcaption></figure>`;
  return `<details class="ls-review-zoom"><summary>放大复核 · 发冠、鼻尖、腰带与鞋尖</summary>
    <div>${picture('头部与朝向','head')}${picture('挂点与遮挡','waist')}${picture('步态与鞘尾','foot')}</div>
    <small>按居中全身图截取视野，画面边缘请对照原图。</small></details>`;
}

export function recordLink(anchor,data){
  anchor.hidden=!data;
  if(!data)anchor.removeAttribute('href');
  else anchor.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(data,null,2));
}

export function bindObservations(section,record){
  const anchor=section.querySelector('a[download]');
  section.oninput=()=>{
    const manual=Object.fromEntries([...section.querySelectorAll('[data-observation]')].map(e=>[e.dataset.observation,e.value]));
    const note=section.querySelector('input[type=text]').value.trim();
    recordLink(anchor,note&&Object.values(manual).every(Boolean)?record({manual,note}):null);
  };
}

export function reviewRecord(output,result,source){
  const section=document.createElement('details');
  section.dataset.manual='';
  section.innerHTML=`<summary>记录目视结论</summary><div class="ls-fields">
    ${Object.entries(targets).map(([k,v])=>`<label>${v}<select data-observation="${k}">
      <option value="">请选择</option>${Object.entries(states).map(([s,v])=>`<option value="${s}">${v}</option>`).join('')}</select></label>`).join('')}
    </div><label>可见证据<input type="text" maxlength="300" placeholder="例如右腰有剑，衣袖遮住连接处"></label>
    <small>说明依据后可保存到本机。记录不会改变模型分数或入库状态。</small>
    <a download="profile-${esc(result.proof.slice(0,12))}.json" hidden>下载单图复核记录</a>`;
  bindObservations(section,manual=>({source,auto:result,...manual}));
  output.append(section);
}

export function profileSignoff(item,src){
  const c=item.constraints;
  if(!c) return '';
  const a=c.attributes;
  return `<p>单人 · ${views[c.side]} · ${hips[a.hip]}（${c.near?'近侧':'远侧'}）</p>
    <small>${[a.face,a.hair,a.garment,a.crown,a.sword].map(esc).join(' · ')}</small>
    ${profileZoom(src)}${profileChecks(item.inspection?.special)}
    <div class="wb-targets">${Object.entries(targets).map(([key,label])=>`<label>
    <input type="checkbox" data-special="${key}">已核对${label}</label>`).join('')}</div>`;
}
