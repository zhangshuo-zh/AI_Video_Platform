/** D 编号对应同集交付批次；v 指成片版本。仅同版、同签字、同源片可发起下载。 */
import { escapeHtml as esc, fmtBytes } from '../util.js';
import { api } from '../api.js';
import { bindManifest, differences, manifestPanel, profiles } from './delivery-manifest.js';
import { batchNumber, downloadLog } from './delivery-downloads.js';

export { differences, profiles };

function scoped(p,d) {
  const m=p.manifest;
  return m?.project_id===d.project_id && m.episode_id===d.episode_id &&
    m.revision===p.revision && m.composition_id===p.composition_id;
}

function action(p,d) {
  const m=p.manifest;
  if (!p.present) return '<span class="chip red">归档文件异常</span>';
  if (p.composition_id!==d.composition_id)
    return `<button type="button" class="btn sm" data-ship-version="${p.composition_id}" data-history-target="${p.id}">查看来源 v${m.version}</button>`;
  const allowed=d.proof && !d.blockers.length && d.signed && m.source_sha256===d.sha256 &&
    m.sign_id===d.sign_id && m.signed_at===d.signed_at;
  return allowed ?
    `<a class="btn sm dh-download" data-ship-download="${p.id}" download href="${api.deliveryURL(p.id)}">下载 ${batchNumber(p.revision)}</a>`
    : '<span class="chip amber">需核对来源、签字与质检</span>';
}

function batch(p,d,prior,reveal) {
  const m=p.manifest, name=m.options.label || (m.mode==='animatic'?'动态故事板':'正式成片');
  const list=m.options.profiles.map(k=>profiles[k]).join('、');
  return `<article class="ship-batch" data-batch="${p.id}">
    <div class="dh-head">
      <b class="ship-num">${batchNumber(p.revision)}</b>
      <strong>${esc(name)} · v${m.version}</strong>
      ${p.composition_id===d.composition_id?'<span class="dh-current">当前版</span>':''}
      <span class="dh-contents">母版${list?'、'+esc(list):''} · ${m.files.length} 份媒体 · ${fmtBytes(p.bytes)}</span>
      <time>${esc(p.created_at.replace('T',' '))}</time>
      <small data-dh-attempts hidden></small>${action(p,d)}
    </div>
    <details data-dh-manifest ${reveal===p.id?'open':''}><summary>交付清单
      <span>${prior?'对比 '+batchNumber(prior.revision)+' · ':''}${esc(differences(m,prior))}</span>
    </summary><div class="ship-proof"></div></details>
  </article>`;
}

export function historyPanel(desk,reveal) {
  if (!desk.history.length) return '<p class="ship-blank">本集还没有交付包。生成后可在这里核对清单和下载历史版本。</p>';
  if (!desk.history.every(p=>scoped(p,desk)))
    return '<p class="ship-blank ship-alert" role="alert">交付清单与本集或批次不符，已暂停下载，请重新核对。</p>';
  return `<div class="dh-root">
    <div class="dh-tools">
      <input class="ctl" type="search" data-dh-search aria-label="查找交付批次" placeholder="D03、v2、备注或文件名">
      <button class="btn sm" type="button" data-dh-current aria-pressed="false">仅当前版</button>
      <button class="btn sm" type="button" data-dh-available aria-pressed="false">可下载</button>
      <button class="btn sm ghost" type="button" data-dh-reset>重置</button>
      <small data-dh-count role="status"></small>
      <button class="btn sm" type="button" data-dh-log aria-expanded="false">下载发起记录 · <b data-dh-log-count>0</b></button>
    </div>
    <div class="dh-log" hidden>
      <p>仅显示本账号在此浏览器对本集最近 50 次发起操作。是否保存成功请查看浏览器下载列表。</p>
      <small data-dh-empty-log>暂无发起记录</small><ol data-dh-records></ol>
    </div>
    <div data-dh-download-note role="status"></div>
    ${desk.history.map((p,i)=>batch(p,desk,desk.history[i+1]?.manifest,reveal)).join('')}
  </div>`;
}

function matches(p,term) {
  const batch=/^d(\d+)$/.exec(term), version=/^v(\d+)$/.exec(term);
  if (batch) return Number(batch[1])===p.revision;
  if (version) return Number(version[1])===p.manifest.version;
  return !term || [p.manifest.options.label,p.created_at,p.sha256,...p.manifest.files.map(f=>f.path)]
    .some(t=>t?.toLowerCase().includes(term));
}

export function bindHistory(list,desk,signal) {
  const root=list.querySelector('.dh-root');
  if (!root) return;
  const q=s=>root.querySelector(s);
  const rows=new Map(desk.history.map((p,i)=>[p.id,{p,i,el:q(`[data-batch="${p.id}"]`)}]));
  const search=q('[data-dh-search]'), current=q('[data-dh-current]'), available=q('[data-dh-available]');
  const count=q('[data-dh-count]'), log=q('[data-dh-log]');
  const pressed=button=>button.getAttribute('aria-pressed')==='true';
  function filter() {
    let n=0;
    const term=search.value.trim().toLowerCase();
    for (const {p,el} of rows.values()) {
      el.hidden=!matches(p,term) || (pressed(current) && p.composition_id!==desk.composition_id)
        || (pressed(available) && !el.querySelector('[data-ship-download]'));
      if (!el.hidden) n++;
    }
    count.textContent=n?`${n} / ${rows.size} 批`:'无匹配批次，试试重置';
  }
  function reset() {
    search.value='';
    current.setAttribute('aria-pressed','false');
    available.setAttribute('aria-pressed','false');
    filter();
  }
  search.oninput=filter;
  for (const button of [current,available]) button.onclick=()=>{
    button.setAttribute('aria-pressed',String(!pressed(button)));
    filter();
  };
  q('[data-dh-reset]').onclick=()=>{reset();search.focus();};
  log.onclick=()=>{
    const panel=q('.dh-log');
    panel.hidden=!panel.hidden;
    log.setAttribute('aria-expanded',String(!panel.hidden));
  };
  // 清单包含每一镜的来源。整集历史只先绘制摘要，在首次展开时装载文件与镜头详情。
  function populate(details) {
    const panel=details.querySelector('.ship-proof');
    if (panel.childElementCount) return;
    const {p,i}=rows.get(Number(details.closest('[data-batch]').dataset.batch));
    panel.innerHTML=manifestPanel(p,desk.history[i+1]?.manifest);
    bindManifest(panel,p);
  }
  for (const {el} of rows.values()) {
    const details=el.querySelector('[data-dh-manifest]');
    details.querySelector('summary').onclick=()=>populate(details);
    details.ontoggle=()=>{if (details.open) populate(details);};
    if (details.open) populate(details);
  }
  filter();
  downloadLog(root,desk,signal,id=>{
    const {el}=rows.get(id);
    reset();
    const details=el.querySelector('[data-dh-manifest]');
    populate(details);
    details.open=true;
    details.querySelector('summary').focus({preventScroll:true});
    el.scrollIntoView({block:'start'});
  });
}
