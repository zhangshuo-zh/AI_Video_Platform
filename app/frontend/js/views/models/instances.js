/** 实例按登记的部署方分组。连接协议或本机回环地址不能证明算力就在本机。 */
import { hostGroup, hostLabel } from '../../workspace/model-selection.js';
import { escapeHtml as esc } from '../../util.js';

let next=false;
export function showInstances() { next=true; }
export function instanceFilters(items) {
  const labels={all:'全部',local:'本机',cloud:'云主机',manual:'手工接入',off:'已停用'};
  return `<div class="ml-nodes ml-line" role="group" aria-label="实例位置">
    ${Object.entries(labels).map(([k,v])=>`<button class="btn sm" data-host="${k}" aria-pressed="${k==='all'}">${v} ${items.filter(r=>k==='all'||hostGroup(r)===k).length}</button>`).join('')}
    <input class="ctl" data-find-node placeholder="搜索实例、引擎或显卡" aria-label="搜索实例">
    <small data-node-count></small></div>
    <p class="ml-origin">按登记的部署方分组。手工接入可能包含隧道连接，需核对实际主机。</p>`;
}
export function nodeAttributes(row) {
  return `data-host-group="${hostGroup(row)}" data-search="${esc([row.engine_code,row.display_name,row.gpu_name,hostLabel(row)].join(' ').toLowerCase())}"`;
}
export function bindInstances(root) {
  if(next) {next=false;root.querySelector('[data-eng-tab="instances"]')?.click();}
  const input=root.querySelector('[data-find-node]');
  if (!input) return;
  const rows=[...root.querySelectorAll('.engine-inst')], buttons=root.querySelectorAll('[data-host]');
  let active='all';
  const filter=()=>{
    const str=input.value.toLowerCase().trim();
    let n=0;
    rows.forEach(tr=>{
      const match=(active==='all'||tr.dataset.hostGroup===active) && tr.dataset.search.includes(str);
      tr.hidden=!match;
      if(match)n++;
    });
    buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.host===active)));
    root.querySelector('[data-node-count]').textContent=n?'显示 '+n+' 台':'无匹配实例';
  };
  input.oninput=filter;
  buttons.forEach(b=>{b.onclick=()=>{active=b.dataset.host;filter();};});
  filter();
}
