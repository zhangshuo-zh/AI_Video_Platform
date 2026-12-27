/** 只筛选这一集的候选。v 是成片版次，D 是该集交付批次。 */
import { escapeHtml as esc } from '../util.js';
import { timeLabel } from '../ui/track-layout.js';

export const purpose = mode => mode==='animatic'?'动态故事板':'正式成片';
const qualityLabel = r => !r?'尚未质检':r.errors?'质检异常':r.confirmed_at?'已复核':r.warnings?'待复核':'质检通过';
const batchLabel = n => 'D' + String(n).padStart(2,'0');

function versionButtons(list, currentId, target) {
  const latest = list.find(item=>(item.params?.mode || 'standard')===target);
  return list.map(row=>{
      const success=row.status==='succeeded', mode=row.params?.mode||'standard';
      return `<button type="button" data-ship-version="${row.id}" data-sv-job="${row.job_id||''}"
          data-sv-number="${row.version}" data-sv-mode="${esc(mode)}" aria-pressed="${currentId===row.id}">
        <b>v${row.version}</b><span>${purpose(mode)}${latest===row?'<em>最新</em>':''}</span>
        <small>${success?esc(timeLabel(row.duration_ms))+' · ':''}<span data-qa-version="${row.id}">${
          success?qualityLabel(row.quality_summary):esc(row.status_label)}</span></small>
        <small data-sv-batches>${row.job_id?'#'+row.job_id:''}</small>
        <small>${esc(row.created_at?.replace('T',' ').slice(0,16) || '')}</small></button>`;
    }).join('');
}

export function versionRail(list, current, target) {
  return `<aside class="card ship-versions" tabindex="-1" aria-label="本集成片版本">
    <header><h2>成片版本</h2><small data-sv-count role="status">共 ${list.length} 版</small></header>
    <section class="sv-filter">
      <input class="ctl" type="search" data-sv-search aria-label="按成片版本、交付批次或作业号查找" placeholder="v2、D02 或 #作业号">
      <button type="button" class="btn xs" data-sv-target aria-pressed="false" title="仅看符合项目交付目标的版本">仅${purpose(target)}</button>
      <button type="button" class="btn xs ghost" data-sv-reset>重置</button>
    </section>
    <p class="sv-outside" data-sv-outside hidden role="status">当前 v${current.version} 在筛选外，选择版本后才会切换。</p>
    <div class="sv-list">${versionButtons(list,current.id,target)}</div>
    <p class="sv-caption">v 为成片版本，D 为交付批次</p>
  </aside>`;
}

export function bindVersions(page, target, onScope) {
  const q=s=>page.querySelector(s);
  let rows=[...page.querySelectorAll('.sv-list [data-ship-version]')];
  let selected=rows.find(el=>el.getAttribute('aria-pressed')==='true');
  const filter=q('[data-sv-target]'), search=q('[data-sv-search]');
  let byVersion = null, failed = false;
  const outside = q('[data-sv-outside]');
  const recover = q('[data-sv-recover]');
  function apply() {
    const term=search.value.trim().toLowerCase().replace(/\s/g,'');
    const match=/^([vd#]?)(\d+)$/.exec(term);
    const only=filter.getAttribute('aria-pressed')==='true';
    let count=0;
    for (const el of rows) {
      const d=el.dataset;
      const hit=!term || (match && (match[1]==='d'
        ? byVersion?.get(Number(d.shipVersion))?.includes(Number(match[2]))
        : Number(match[1]==='#'?d.svJob:d.svNumber)===Number(match[2])));
      el.hidden=!hit || (only && d.svMode!==target);
      if (!el.hidden) count++;
    }
    q('[data-sv-count]').textContent=!byVersion && match?.[1]==='d'?(failed?'批次未读取，请重新核对':'等待批次核对')
      : count?`${count} / ${rows.length} 版`:'未找到版本';
    const excluded = !selected || selected.hidden;
    if (excluded !== !outside.hidden) {
      outside.hidden = recover.hidden = !excluded;
      onScope(excluded);
    }
  }
  function reset() {
    filter.setAttribute('aria-pressed','false');
    search.value='';
    apply();
    const viewport=selected?.parentElement;
    if (viewport) {
      viewport.scrollTop=Math.max(0,selected.offsetTop-8);
      viewport.scrollLeft=Math.max(0,selected.offsetLeft-8);
    }
  }
  search.oninput=apply;
  filter.onclick=()=>{filter.setAttribute('aria-pressed',String(filter.getAttribute('aria-pressed')!=='true'));apply();};
  q('[data-sv-reset]').onclick=()=>{reset();search.focus({preventScroll:true});};
  recover.onclick=()=>{
    reset();
    selected?.focus({preventScroll:true});
    q('.ship-versions').scrollIntoView({block:'nearest'});
  };
  reset();
  return (desk,versions)=>{
    if (versions) {
      q('.sv-list').innerHTML=versionButtons(versions,desk.composition_id,target);
      rows=[...page.querySelectorAll('.sv-list [data-ship-version]')];
      selected=rows.find(el=>Number(el.dataset.shipVersion)===desk.composition_id);
    }
    failed=!desk;
    byVersion=desk?new Map():null;
    for (const item of desk?.history || []) {
      const m=item.manifest;
      if (m?.project_id!==desk.project_id || m.episode_id!==desk.episode_id ||
          m.composition_id!==item.composition_id || m.revision!==item.revision) continue;
      if (!byVersion.has(item.composition_id)) byVersion.set(item.composition_id,[]);
      byVersion.get(item.composition_id).push(item.revision);
    }
    for (const el of rows) {
      const d=el.dataset, packages=byVersion?.get(Number(d.shipVersion))||[];
      const label=packages.length?batchLabel(Math.max(...packages))+(packages.length>1?' 等 '+packages.length+' 批':''):'暂无批次';
      el.querySelector('[data-sv-batches]').textContent=[d.svJob?'#'+d.svJob:'',desk?label:''].filter(Boolean).join(' · ');
      if (el===selected && desk && (desk.proof || desk.sha256)) {
        const qa=el.querySelector('[data-qa-version]');
        qa.textContent=desk.proof?qualityLabel(desk.quality):'需核对';
      }
    }
    apply();
  };
}

export function bindShipmentJumps(page, signal) {
  const controls=page.querySelectorAll('[data-ship-jump]');
  const zones={versions:'.ship-versions',screen:'.ship-screen',options:'.ship-form',history:'.ship-history'};
  for (const btn of controls) btn.addEventListener('click',()=>{
    const target=page.querySelector(zones[btn.dataset.shipJump]);
    if (!target) return;
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'start'});
  },{signal});
}
