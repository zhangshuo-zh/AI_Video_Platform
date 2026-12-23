import { suggestions } from './training-fill.js';
import { send } from '../../api.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';
import { thumb } from './training-review.js';

const names={view:'视角',frame:'景别',expression:'表情',collar:'领口',pattern:'衣纹',belt:'腰带',prop:'道具'};
const keys=Object.keys(names);
const cmd=(op,label)=>`<button type="button" class="btn" data-op="${op}">${label}</button>`;

export function repeatField(i) {
  return `<label class="wb-repeat" title="这张训练图每轮采样次数">每轮<input type="number" min="1" max="10" step="1" value="1" data-repeat disabled aria-label="第 ${i+1} 张每轮次数"></label>`;
}

export function diagnosticsPanel() {
  return `<section class="wb-diagnosis"><h3>训练集诊断</h3>
    <p>先选同一角色的训练图与留出图。快速诊断读取用途和画面相似度，无需模型。可选本机双轮识别，每图调用两次。</p>
    <div class="wb-line">${cmd('diagnose','诊断选图')}${cmd('identify','本机看图补标')}${cmd('reset-tags','清除本次标签')}</div>
    <div role="status" id="wb-diag-note"></div><div id="wb-report"></div></section>`;
}

function summary(r) {
  const t=r.training, h=r.holdout;
  return `<strong data-diag-count>训练 ${t.sources} 个来源 · ${t.files} 张 · 每轮 ${t.draws} 次</strong>
    <p>另有留出 ${h.files} 张，不计入训练。编号对应所选图片顺序。</p>
    <div class="wb-shares">${r.shares.map(s=>`<div><span>#${s.index+1}</span><progress max="100" value="${s.share}"></progress>
      <span>${s.draws} 次 · ${s.share}%</span></div>`).join('')}</div>
    <h4>补图与调整建议</h4><ul>${r.tips.map(v=>`<li>${esc(v)}</li>`).join('')||'<li>暂未发现规则内的缺口，请继续核对原图。</li>'}</ul>
    <details open><summary>覆盖情况 · 训练来源 / 每轮次数 / 留出张数</summary>
    ${keys.map(k=>{
      const a=t.coverage[k],b=h.coverage[k];
      return `<div class="wb-line"><b>${names[k]}</b><div class="wb-dims">${[...new Set([...Object.keys(a),...Object.keys(b)])].map(v=>
        `<span>${esc(v)}　${a[v]?.sources||0} / ${a[v]?.draws||0} / ${b[v]?.files||0}</span>`).join('')}</div></div>`;
    }).join('')}</details>`;
}

function render(r, samples, existing) {
  const pic=i=>`<a href="${thumb(samples[i].ref).split('?')[0]}" target="_blank" rel="noopener"><img loading="lazy" alt="查看第 ${i+1} 张原图" src="${thumb(samples[i].ref)}"></a>`;
  const guide=r.guide||{};
  const specs=`${guide.outfit?`<p><b>服装设定</b>　${esc(guide.outfit)}</p>`:''}
    ${guide.accessories?`<p><b>配饰设定</b>　${esc(guide.accessories)}</p>
    <p>道具覆盖按可见性统计，请逐件核对造型、佩戴位置和遮挡。</p>`:''}
    ${guide.compare?`<div class="wb-warning">按角色自身左右核对。正面和背面时，同一侧配饰在画面中的左右应互换。
    <div class="wb-line">${guide.compare.map(i=>`<div>${pic(i)}<br>#${i+1} ${esc(r.rows[i].tags.view)}</div>`).join('')}</div></div>`:''}`;
  return summary(r)+specs+suggestions(r,samples,existing)+`<details data-duplicates><summary>重复与相近构图 · ${r.pairs.length} 对</summary>
    <p>相近只是一条线索，表情不同可以保留。仅能确定同一原图记录下的裁切，外部裁切需手动核对。</p>
    ${r.pairs.map(p=>`<div class="wb-line">${pic(p.a)}${pic(p.b)} <span>#${p.a+1} 与 #${p.b+1} · ${esc(p.kind)}${p.split?' · 跨训练和留出':''}</span></div>`).join('')}</details>
    <h4>逐张校对 · ${r.rows.filter(row=>row.conflicts.length).length} 张有分歧</h4>
    <p>展开可改标签，再点「诊断选图」重算。只在本页有效，不修改资产和训练标注。</p>
    ${r.rows.map((row,i)=>`<details class="wb-diag-row">
      <summary>#${i+1} · ${row.holdout?'留出':row.repeat+' 次'} · ${esc(row.purpose||'未标用途')} · ${esc(row.tags.view)} · ${esc(row.tags.expression)}
      ${row.conflicts.length?`<strong>待核对 ${row.conflicts.map(k=>names[k]).join('、')}</strong>`:''}</summary>
      ${pic(i)}
      ${row.observed.map((o,j)=>`<p>${j?'朝向与表情':'衣装与道具'}轮　${keys.map(k=>names[k]+' '+esc(o[k])).join(' · ')}</p>`).join('')}
      <div class="wb-fields">${keys.map(k=>`<label>${names[k]}<select data-tag="${k}" data-ref="${esc(samples[i].ref)}">
        <option value="">${row.corrections[k]?'恢复建议':'建议 · '+esc(row.tags[k])}</option>${r.options[k].map(v=>`<option ${row.corrections[k]===v?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`).join('')}</div>
      <p>已校对　${Object.keys(row.corrections).map(k=>names[k]).join('、')||'无'}</p></details>`).join('')}
    ${cmd('diagnose','重新统计')}`;
}

export function createDiagnostics(host,endpoint,opts,valid,currentSupplements) {
  const $=selector=>host.querySelector(selector);
  const cache=new Map();
  let revision=0, dataset=null;
  const guide=$('[data-guide-samples]');
  function drawGuide(report,samples) {
    guide.hidden=false;
    const unverified=report.rows.filter(r=>r.conflicts.length).length;
    guide.innerHTML=`<div class="ls-head"><h3>逐图核对</h3><button type="button" class="btn sm" data-near>相近 ${report.pairs.length} 对 →</button></div>
        <p>点击图片校对标签 · 冲突 ${unverified} 张</p>
        <div class="ls-strips">${report.rows.map((r,i)=>`<button type="button" data-inspect="${i}" class="${r.conflicts.length?'ls-warn':''}">
          <img src="${thumb(samples[i].ref)}" loading="lazy" alt="校对第 ${i+1} 张">
          <span>#${i+1} · ${r.holdout?'留出':r.repeat+' 次'}</span><span>${esc(r.tags.view)}${r.conflicts.length?' · 冲突':''}</span>
        </button>`).join('')}</div>`;
  }
  guide.onclick=event=>{
    const b=event.target.closest('button');
    if(!b)return;
    const el=b.hasAttribute('data-near')?$('#wb-report [data-duplicates]'):
      host.querySelectorAll('#wb-report .wb-diag-row')[Number(b.dataset.inspect)];
    if(!el)return;
    el.open=true;
    el.querySelector('summary')?.focus({preventScroll:true});
    el.scrollIntoView({block:'nearest'});
  };
  function invalidate(target){
    if(!target.matches('[data-img],[data-wb-view],[data-repeat],[data-tag],#wb-prop,#wb-vision')) return;
    dataset=null;
    guide.hidden=true;
    revision++;
    if(target.matches('[data-tag]')){
      const row=cache.get(target.dataset.ref);
      if(!row) return;
      if(target.value) row.corrections[target.dataset.tag]=target.value;
      else delete row.corrections[target.dataset.tag];
      $('#wb-report').classList.add('wb-stale');
      $('#wb-diag-note').textContent='校对已修改，请重新统计。';
      return;
    }
    if(target.id==='wb-vision') for(const item of cache.values()) item.observed=[];
    $('#wb-report').replaceChildren();
    $('#wb-diag-note').textContent='选图或设置已变更，请重新诊断。';
  }
  async function run(op,assets) {
    dataset=null;
    guide.hidden=true;
    const mark=++revision;
    const current=()=>valid() && mark===revision;
    const status=msg=>{if(current()) $('#wb-diag-note').textContent=msg;};
    if(op==='reset-tags'){
      cache.clear();
      $('#wb-report').replaceChildren();
      status('本页标签已清除。');
      return;
    }
    const samples=[];
    for(const box of host.querySelectorAll('[data-img]')){
      const card=box.closest('.wb-sample'), holdout=!!card.querySelector('[data-wb-view]').value;
      if(!box.checked && !holdout) continue;
      const {asset,ref}=assets[Number(box.dataset.img)];
      const repeat=holdout?1:Number(card.querySelector('[data-repeat]').value);
      if(!Number.isInteger(repeat)||repeat<1||repeat>10) throw Error('每轮次数应为 1 至 10 的整数');
      samples.push({asset,ref,repeat,holdout,...cache.get(ref)});
    }
    if(!samples.length) throw Error('请先选择角色图片');
    const require_prop=$('#wb-prop').checked;
    const read=body=>send('POST',endpoint+'/diagnose',{require_prop,...body},{...opts,timeoutMs:body.model?245000:60000});
    status('正在检查图片与采样次数…');
    const remember=(row,sample)=>{
      const {proof,observed,corrections}=row;
      cache.set(sample.ref,{proof,observed,corrections});
      Object.assign(sample,cache.get(sample.ref));
    };
    const show=report=>{
      if(!current()) return;
      report.rows.forEach((row,i)=>remember(row,samples[i]));
      $('#wb-report').classList.remove('wb-stale');
      dataset={samples,require_prop};
      $('#wb-report').innerHTML=render(report,samples,currentSupplements());
      drawGuide(report,samples);
      status('诊断完成，未提交训练。');
    };
    show(await read({samples}));
    if(op!=='identify'||!current()) return;
    const model=$('#wb-vision').value;
    if(!model) {
      $('.wb-audit').open=true;
      throw Error('请在「本机视觉模型」中检测并选择模型');
    }
    const pending=samples.filter(s=>!s.observed.length);
    if(!pending.length){status('已复用本次识别标签。');return;}
    if(!await confirmDanger({body:`在本机识别 ${pending.length} 张，预计调用 ${pending.length*2} 次。图片不会上传。继续吗？`})||!current()) return;
    for(const [i,sample] of pending.entries()){
      status(`正在识别 ${i+1} / ${pending.length}，已完成的结果可复用。`);
      const one=await read({samples:[sample],model});
      if(!current()) return;
      remember(one.rows[0],sample);
    }
    show(await read({samples}));
  }
  function sync(){
    if(!dataset || !$('#wb-report .wb-fill')) return;
    const taken=currentSupplements().filter(x=>x.asset===dataset.samples[0].asset && x.status!=='rejected');
    for(const el of host.querySelectorAll('[data-slot]')){
      const prev=taken.find(x=>x.slot===el.dataset.slot);
      el.disabled=!!prev;
      if(prev) el.checked=false;
      const label=el.nextSibling;
      label.textContent=label.textContent.replace(/ · (已通过|待处理)$/,'')+(prev?(prev.status==='approved'?' · 已通过':' · 待处理'):'');
    }
  }
  return {invalidate,run,sync,dataset:()=>dataset};
}
