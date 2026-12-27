/** 实例按登记的部署方分组。连接协议或本机回环地址不能证明算力就在本机。 */
import { hostGroup, hostLabel } from '../../workspace/model-selection.js';
import { escapeHtml as esc } from '../../util.js';
import { fixed } from '../../model-submission.js';

let next=false;
export function showInstances() { next=true; }
const needsAttention = row => row.enabled && ['missing','down','error'].includes(row.health_state);
export function instanceFilters(items) {
  const labels={all:'全部',local:'本机',cloud:'云主机',manual:'手工接入',off:'已停用'};
  const errors = items.filter(needsAttention).length;
  return `<div class="ml-nodes ml-line" role="group" aria-label="实例位置">
    ${Object.entries(labels).map(([k,v])=>`<button class="btn sm" data-host="${k}" aria-pressed="${k==='all'}">${v} ${items.filter(r=>k==='all'||hostGroup(r)===k).length}</button>`).join('')}
    ${errors ? `<button class="btn sm" data-host="error" aria-pressed="false">连接异常 ${errors}</button>` : ''}
    <input type="search" class="ctl" data-find-node placeholder="编号、引擎、显卡或地址" aria-label="搜索实例">
    <small data-node-count role="status"></small>
    <button type="button" class="btn sm" data-reset-nodes hidden>清除筛选</button></div>
    <p class="ml-origin">按登记的部署方分组。手工接入可能包含隧道连接，请核对实际主机。查看实时连接请点「探测」。</p>`;
}
export function nodeAttributes(row) {
  return `data-host-group="${hostGroup(row)}" data-node-error="${needsAttention(row)}" data-search="${esc([
    row.engine_code,row.display_name,row.gpu_name,hostLabel(row),row.external_instance_id,row.endpoint,'#'+row.id
  ].join(' ').toLowerCase())}"`;
}
export function bindInstances(root) {
  if(next) {next=false;root.querySelector('[data-eng-tab="instances"]')?.click();}
  const input=root.querySelector('[data-find-node]');
  if (!input) return;
  const rows=[...root.querySelectorAll('.engine-inst')], buttons=root.querySelectorAll('[data-host]');
  const reset=root.querySelector('[data-reset-nodes]');
  let active='all';
  const filter=()=>{
    const str=input.value.toLowerCase().trim();
    let n=0;
    rows.forEach(tr=>{
      const group=active==='error' ? tr.dataset.nodeError==='true' : active==='all'||tr.dataset.hostGroup===active;
      const match=group && (/^#\d+$/.test(str) ? '#'+tr.dataset.inst===str : tr.dataset.search.includes(str));
      tr.hidden=!match;
      if(match)n++;
    });
    buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.host===active)));
    root.querySelector('[data-node-count]').textContent=n?'显示 '+n+' 台':rows.length?'无匹配实例':'尚未登记';
    reset.hidden=!str && active==='all';
  };
  input.oninput=filter;
  reset.onclick=()=>{active='all';input.value='';filter();input.focus();};
  buttons.forEach(b=>{b.onclick=()=>{active=b.dataset.host;filter();};});
  filter();
}

export function endpointIssue(raw) {
  const text=raw.trim();
  let u;
  try { u=new URL(text); } catch { return '请填写完整的 http://主机:端口 或 https://主机。'; }
  if (!/^https?:\/\/[^/?#\\\s@]+\/?$/i.test(text) || u.username || u.password)
    return '地址只能包含协议、主机和端口，不能包含账号、密码、参数或路径。';
  if (u.protocol==='http:' && !u.port || u.port && Number(u.port)<1024)
    return '端口范围为 1024 至 65535，HTTPS 也可以使用默认端口 443。';
}

export function fieldError(el, text) {
  el.setCustomValidity(text);
  el.reportValidity();
  el.addEventListener('input',()=>el.setCustomValidity(''),{once:true});
}

export function nodeNumbers(price,vram,idle) {
  const p=fixed(price.value,6), v=fixed(vram.value,0), i=fixed(idle.value,0);
  if (price.validity.badInput || price.value && p==null) return fieldError(price,'小时单价须为非负数，最多六位小数。免费填 0，留空清除。');
  if (vram.validity.badInput || vram.value && !v) return fieldError(vram,'显存须为正整数，单位 GB。');
  if (idle.validity.badInput || idle.value && !i) return fieldError(idle,'闲置关机时间须为正整数，单位分钟。');
  return {hourly_price_micros:p,vram_gb:v,idle_stop_minutes:i};
}

const properties = ['engine_code','connection_type','display_name','shared_secret_env','note','cloud_provider',
  'gpu_name','vram_gb','hourly_price_micros','currency','external_instance_id','idle_stop_minutes'];
const sameInstance=(a,b)=>a && [...properties,'id','endpoint','enabled'].every(k=>(a[k]??null)===(b[k]??null));

/** 端点本身不可改。新登记先暂停，连通和版本都确认后才可退役旧实例。 */
export async function replaceNode(api,item,endpoint,alive) {
  const config=Object.fromEntries(properties.map(k=>[k,item[k]]));
  const next={...config,endpoint,enabled:false};
  const out=await api.createEngine(next);
  if (!Number.isSafeInteger(out?.id) || out.id<=0 || out.id===item.id || out.warning)
    throw Error('新登记回执异常，未撤旧实例。请检查实例列表。');
  next.id=out.id;
  const verify=async()=>{
    const rows=(await api.engines()).items;
    if (!sameInstance(rows?.find(r=>r.id===item.id),item) ||
        !sameInstance(rows?.find(r=>r.id===next.id),next) || !alive())
      throw Error('实例信息或页面已变化，未撤旧实例。请核对两条登记。');
  };
  await verify();
  if (item.enabled) {
    const probe=await api.probeEngine(next.id);
    if (probe?.id!==next.id || probe.state!=='ok' || !alive())
      throw Error(`新实例 #${next.id} 已暂停，未撤旧实例。${probe?.detail||'请核对连接状态。'}`);
    await verify();
    const patch=await api.patchEngine(next.id,{enabled:true});
    if (patch?.id!==next.id || patch.enabled!==true)
      throw Error('未能确认新实例已启用，未撤旧实例。请核对两条登记。');
    next.enabled=true;
    await verify();
  }
  const removed=await api.removeEngine(item.id);
  if (removed?.removed!==item.id) throw Error('未能核对撤销结果，请刷新查看实例列表。');
  return next;
}
