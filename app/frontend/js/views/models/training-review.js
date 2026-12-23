import { escapeHtml as esc } from '../../util.js';

const views = ['正面', '侧身', '表情'];
export const dimensions = {face:'面部',hair:'头发',ornament:'头饰',costume:'服装',pose:'姿态',expression:'表情',prop:'道具'};
const labels = {match:'相符', mismatch:'不符', uncertain:'待核对'};
export const fullReference = ref => '/files/'+ref.split('/').map(encodeURIComponent).join('/');
export const thumb = ref => fullReference(ref)+'?thumb=true';

export function holdout(index, trainingOnly=false) {
  return `<select aria-label="第 ${index+1} 张留出用途" data-wb-view ${trainingOnly?'disabled':''}>
    <option value="">不留出</option>${views.map(v=>`<option>${v}</option>`).join('')}</select>`;
}

export function auditSetup() {
  return `<details class="wb-audit"><summary>本机视觉模型 · 训练集诊断与多维审核</summary>
    <p>在上方图片中分别指定正面、侧身和表情，标注栏填写对应出图提示词。留出图不参加训练。单档审核生成 6 张图、评分 3 次。云端三档共 12 张图、评分 9 次。</p>
    <label><input type="checkbox" id="wb-prop" checked>诊断道具覆盖，并要求审核侧身图还原道具</label>
    <div class="wb-line"><button type="button" class="btn" data-op="vision">检测本机视觉模型</button>
    <select aria-label="自动审核模型" id="wb-vision"><option value="">尚未检测</option></select></div>
    <p>云端三档会自动审核，本机训练请在任务中点「多维审核」。未启用本机视觉模型时仍可做普通对照。</p></details>`;
}

export function auditPayload(host, assets) {
  const model=host.querySelector('#wb-vision').value;
  if(!model) throw Error('请在多维审核设置中检测并选择本机视觉模型');
  const slots=Array.from(host.querySelectorAll('[data-wb-view]'));
  const samples=views.map(view=>{
    const selected=slots.filter(el=>el.value===view);
    if(selected.length!==1) throw Error('请为「'+view+'」指定一张留出图');
    const card=selected[0].closest('.wb-sample');
    const caption=card.querySelector('[data-caption]').value.trim();
    if(!caption) throw Error('请补全「'+view+'」提示词');
    return {...assets[Number(card.querySelector('[data-img]').dataset.img)],caption};
  });
  return {model,samples,require_prop:host.querySelector('#wb-prop').checked};
}

// Both the interactive comparator and the frozen evidence must address the same artifact pair.
export function comparisonImages(c,index,{trainingRef='',lazy=false,selection=null}={}) {
  const sample=c.samples?.[index];
  const image=(src,label,output=false)=>`<figure><a target="_blank" rel="noopener" href="${src.split('?')[0]}"><img ${output?'data-profile-result':''} alt="${label}" ${lazy?'loading="lazy"':''} src="${src}"></a><figcaption>${label}</figcaption></figure>`;
  const artifact=i=>'/api/jobs/'+(selection?.parent??c.id)+'/artifacts/'+(selection?.indices[i]??index*2+i);
  const ref=sample?.ref||trainingRef;
  return `<div class="wb-pair">
    ${ref?image(lazy?thumb(ref):fullReference(ref),sample?'留出参考':'当前训练参考 · 非留出图'):''}
    ${image(artifact(0),'原底模')+image(artifact(1),'叠加 LoRA · '+(selection?.label??'0.8'),true)}
  </div>`;
}

export function dimensionTags(row) {
  return `<div class="wb-dims">${Object.entries(dimensions).map(([key,label])=>{
    const state=row.dimensions[key];
    return `<span class="${state==='match'?'':'wb-bad'}">${label} · ${labels[state]||'待核对'}</span>`;
  }).join('')}</div>`;
}

export function evidence(c) {
  const report=c.audit;
  const pairs=(c.samples||[null]).map((sample,i)=>{
    const row=report?.rows?.[i];
    return `${sample?`<strong>${views[i]}</strong><p>${esc(sample.caption)}</p>`:''}
      ${comparisonImages(c,i,{lazy:true})}
      ${row?`${dimensionTags(row)}<p>距最近训练图 ${Number(row.train_mae)} · 跨提示词最小差异 ${Number(row.other_mae)} · 叠加变化 ${Number(row.pair_mae)}</p>`:''}`;
  }).join('');
  if(!c.samples) return pairs;
  return `<p class="${c.eligible?'':'wb-warning'}">${c.eligible?'自动审核通过，仍需人工核对':esc(report?.flags?.join(' · ')||'证据不足')} · ${esc(report?.model||'')} · ${c.require_prop?'核对道具':'道具仅供参考'}</p>
    <p>像素差异 0–255，越低越相似。仅提示近重复，不能证明没有过拟合。点击图片查看原图。</p>${pairs}`;
}
