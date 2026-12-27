/** 存储清单只渲染当前页。每次搜索、换页都会重建行，清理选择不会藏到别页。 */
import { escapeHtml as esc, fmtBytes } from '../../util.js';

export const icon=name=>`<svg class="sg-icon" width="18" height="18" aria-hidden="true"><use href="#ic-${name}"/></svg>`;
export const bytes=value=>fmtBytes(value).replace(/([KMGT])B$/,'$1iB');
export const total=items=>items.reduce((n,r)=>n+(r.bytes||0),0);
export const tag=(label,tone='')=>`<span class="sg-tag ${tone}">${esc(label)}</span>`;
export const action=(op,label,attrs='',style='')=>`<button type="button" class="btn sm ${style}" data-op="${op}" ${attrs}>${label}</button>`;
export const statusLabel={failed:'失败',cancelled:'已取消',succeeded:'被取代',running:'运行中',queued:'排队中'};
export const types={image:'图像',video:'视频',text:'文本',tts:'语音',music:'音乐',audio:'音频'};
export const opts=rows=>rows.map(([key,title])=>`<option value="${esc(key)}">${esc(title)}</option>`).join('');

export function shell(name,placeholder,options,addition=''){
  return `<div class="sg-filter">
    <label>${icon('search')}<input type="search" data-sg-query placeholder="${placeholder}" aria-label="搜索${name}"></label>
    ${options?`<select data-sg-filter aria-label="筛选${name}">${opts(options)}</select>`:''}
    <select data-sg-sort aria-label="排序${name}">${opts([['priority','推荐顺序'],['size','占用从大到小'],['date','时间从新到旧'],['name','按名称排序']])}</select>
    ${addition}
  </div>
  <div class="sg-tally"><span data-sg-total role="status"></span><button type="button" class="btn sm ghost" data-sg-reset hidden>重置筛选</button></div>
  <div data-sg-rows class="sg-rows" role="list"></div>
  <div class="sg-pager" hidden><button type="button" class="btn sm" data-sg-prev>上一页</button><span></span>
    <button type="button" class="btn sm" data-sg-next>下一页</button></div>`;
}

const PAGE=24;
export function listView(host,{row,match,empty,changed,unit='项',initial=''}){
  const q=s=>host.querySelector(s);
  const query=q('[data-sg-query]'), filter=q('[data-sg-filter]'), sort=q('[data-sg-sort]');
  const pager=q('.sg-pager'), area=q('[data-sg-rows]');
  let items=[],page=0;
  const byName=(a,b)=>a.name.localeCompare(b.name,'zh-Hans');
  function paint(){
    const words=query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const mode=filter?.value||'';
    const visible=items.filter(item=>match(item,mode)&&words.every(s=>item.search.includes(s)));
    if(sort.value==='size')visible.sort((a,b)=>(b.bytes??-1)-(a.bytes??-1));
    if(sort.value==='name')visible.sort(byName);
    if(sort.value==='date')visible.sort((a,b)=>String(b.date||'').localeCompare(String(a.date||''),'en',{numeric:true}));
    const pages=Math.ceil(visible.length/PAGE);
    page=Math.min(page,Math.max(0,pages-1));
    const start=page*PAGE;
    const slice=visible.slice(start,start+PAGE);
    area.innerHTML=slice.map(row).join('')||`<p class="sg-empty">${esc(items.length?'没有符合条件的记录，请更换筛选条件。':empty)}</p>`;
    q('[data-sg-reset]').hidden=!(mode||words.length||sort.value!=='priority');
    q('[data-sg-total]').textContent=`${visible.length} ${unit} · ${bytes(total(visible))}${visible.some(x=>x.bytes==null||x.files?.some(f=>f?.bytes===null))?'（仅计已核实）':''}`+
      (pages>1?` · 第 ${start+1}–${start+slice.length} ${unit}`:'');
    pager.hidden=pages<=1;
    pager.querySelector('span').textContent=(page+1)+' / '+pages;
    q('[data-sg-prev]').disabled=!page;
    q('[data-sg-next]').disabled=page+1>=pages;
    changed?.(slice,visible);
  }
  function replace(rows){
    items=rows.map(item=>({...item,search:String(item.search||item.name).toLowerCase()}));
    paint();
  }
  function reset(next=''){
    if(filter)filter.value=next;
    query.value='';sort.value='priority';page=0;paint();
  }
  function jump(delta){
    page+=delta;
    paint();
    query.focus({preventScroll:true});
    host.scrollIntoView({block:'start'});
  }
  function update(){page=0;paint();}
  if(filter){filter.value=initial;filter.onchange=update;}
  sort.onchange=update;
  query.oninput=update;
  q('[data-sg-prev]').onclick=()=>jump(-1);
  q('[data-sg-next]').onclick=()=>jump(1);
  q('[data-sg-reset]').onclick=()=>{reset();query.focus();};
  return {replace,reset,update};
}
