/** 版本筛选只影响列表。打开、质检和交付一律按项目、集和成片 ID 定位。 */
import { api } from './api.js';
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';
import { localPosition } from './workspace/preparation.js';
import { statusStrip } from './workspace/delivery-options.js';

export function libraryFilters() {
  return `<div class="fc-filters">
    <input class="ctl" type="search" data-fc-search aria-label="搜索成片版本" placeholder="集名、第几集、v2 或 #作业号">
    <select class="ctl" data-fc-kind aria-label="成片类型">
      <option value="">全部类型</option><option value="standard">正式成片</option><option value="animatic">动态预演</option>
    </select>
    <select class="ctl" data-fc-status aria-label="版本状态">
      <option value="">全部状态</option><option value="active">进行中</option>
      <option value="succeeded">已完成</option><option value="other">需处理</option>
    </select>
    <button type="button" class="btn sm" data-fc-here aria-pressed="false">仅本集</button>
    <button type="button" class="btn sm ghost" data-fc-reset>重置</button>
    <span class="hint" data-fc-count role="status"></span>
  </div>`;
}

export function bindLibrary(root, signal) {
  const history = root.querySelector('[data-fc-history]');
  const search = history?.querySelector('[data-fc-search]');
  const list = history?.querySelector('[data-comp-list]');
  if (!list || !search) return;
  const state = localPosition('filmLibrary');
  // 从另一集的历史链接直接进入时，全局分集仍可能指向上次会话。
  const current = Number(root.querySelector('#cp-detail-host')?.dataset.episode) || store.currentEpisodeId;
  const kind = history.querySelector('[data-fc-kind]');
  const status = history.querySelector('[data-fc-status]');
  const here = history.querySelector('[data-fc-here]');
  const count = history.querySelector('[data-fc-count]');
  const tidy = value => value.toLowerCase().replace(/\s/g,'');
  function apply() {
    const term = tidy(search.value);
    const id = /^#(\d+)$/.exec(term);
    const version = /^v(\d+)$/.exec(term);
    const episode = /^第?(\d+)集$/.exec(term);
    let matched=0;
    for (const row of list.rows) {
      const d=row.dataset;
      const hit = id ? Number(d.fcJob)===Number(id[1])
        : version ? Number(d.cutVersion)===Number(version[1])
        : episode ? Number(d.fcSeq)===Number(episode[1]) : d.fcText.includes(term);
      row.hidden = !hit || (state.here && Number(d.cutEpisode)!==current) ||
        (kind.value && kind.value!==d.fcKind) || (status.value && status.value!==d.fcStatus);
      if (!row.hidden) matched++;
    }
    count.textContent = matched ? `${matched} / ${list.rows.length} 版` : '没有匹配的版本，请调整筛选。';
    here.setAttribute('aria-pressed',String(!!state.here));
    Object.assign(state,{term:search.value,kind:kind.value,status:status.value});
  }
  search.value=state.term || '';
  kind.value=state.kind || '';
  status.value=state.status || '';
  here.disabled=!current;
  if (!current) state.here=false;
  here.onclick=()=>{state.here=!state.here;apply();};
  search.oninput=kind.onchange=status.onchange=apply;
  history.querySelector('[data-fc-reset]').onclick=()=>{
    search.value=kind.value=status.value='';
    state.here=false;
    apply();
    search.focus();
  };
  root.querySelector('[data-fc-browse]')?.addEventListener('click',()=>{
    if (history.tagName==='DETAILS') history.open=true;
    history.scrollIntoView({block:'start'});
    search.focus({preventScroll:true});
  },{signal});
  history.querySelector('[data-fc-top]').onclick=()=>{
    root.querySelector('.page-head')?.scrollIntoView({block:'start'});
    root.querySelector('[data-fc-browse]')?.focus({preventScroll:true});
  };
  apply();
  return apply;
}

export function libraryRow(item, active) {
  const status = active.has(item.status)?'active':item.status==='succeeded'?'succeeded':'other';
  const text=[item.episode_title,'第'+item.episode_seq+'集','v'+item.version,item.created_at,'#'+item.job_id]
    .join(' ').toLowerCase().replace(/\s/g,'');
  return `data-fc-kind="${esc(item.params?.mode || 'standard')}" data-fc-job="${item.job_id || ''}"
    data-fc-seq="${item.episode_seq}" data-fc-status="${status}" data-fc-text="${esc(text)}"`;
}

// 工作版和历史成片的轨道不同，只有同一份已导出文件可以共用播放时间。
export function exportPosition(comp, player) {
  if (!comp?.sha256 || !player?.readyState || !Number.isFinite(player.currentTime)) return null;
  return { origin:'delivery-time', projectId:comp.project_id,episodeId:comp.episode_id,
    compositionId:comp.id,jobId:comp.job_id,version:comp.version,sha256:comp.sha256,time:player.currentTime };
}

export function positionMatches(comp, from) {
  return from?.origin==='delivery-time' && !!comp.sha256 && from.projectId===comp.project_id &&
    from.episodeId===comp.episode_id && from.compositionId===comp.id && from.jobId===comp.job_id &&
    from.version===comp.version && from.sha256===comp.sha256;
}

export function releasePanel(d, review) {
  if (d.status!=='succeeded') return '';
  const burn = d.subtitles?.length>0;
  const packageOnly = d.timeline?.package_cues?.length>0;
  const captions = burn ? '字幕已烧录' : packageOnly ? '字幕随工程包，MP4 未烧录' : '未附字幕';
  const check = store.can('job:read') && d.sha256;
  const next = d.params?.mode==='animatic' ? '预演版 · 核对节奏与画面'
    : review?.whole_approved ? '整条已签 · 核对交付条件'
    : !review ? '请核对本版签字状态' : '审核当前版本，处理未结问题';
  return `<section class="fc-gate" aria-label="交付条件">
    <header><h3>交付条件</h3>
      ${check ? '<button class="btn xs" type="button" data-fc-check>核对本版</button>' : ''}</header>
    <div role="status" data-fc-proof>${next}</div>
    <div class="fc-foot">${captions} · 下载不改变签字状态</div>
    ${store.can('project:read') ? '<button class="btn xs ghost" data-project-delivery>查看项目签字进度</button>' : ''}
  </section>`;
}

export function deliveryNotice(desk, row, canBuild, confirmed = false) {
  const notes = [...desk.blockers];
  if (!canBuild) notes.push('当前账号仅可查看交付包');
  else if (desk.latest > row.version && !confirmed) {
    notes.push(`已有 v${desk.latest}，仍用 v${row.version} 需在交付设置中确认`);
  }
  if (!desk.proof && !notes.length) return '交付凭据缺失，请重新核对。';
  return notes.join('。') || '本版可打包。打包前会再次校验。';
}

export function bindReleasePanel(host, d, signal, review, reloadReview) {
  const button = host.querySelector('[data-fc-check]');
  if (!button) return;
  const proof = host.querySelector('[data-fc-proof]');
  const valid = () => !signal.aborted && button.isConnected && store.currentId===d.project_id && store.can('job:read');
  let request=0;
  let stale=false;
  function invalidate() {
    if (stale) return;
    ++request;
    button.disabled=false;
    button.textContent='重新核对';
    proof.textContent='质检结果已更新，请重新核对交付条件。';
  }
  button.onclick=async()=>{
    if (!valid() || button.disabled) return;
    if (stale) return reloadReview();
    const seq=++request;
    button.disabled=true;
    proof.textContent='正在核对成片、签字与质检…';
    try {
      const desk=await api.deliveryDesk(d.id,signal);
      if (!valid() || seq!==request) return;
      if (desk.composition_id!==d.id || desk.project_id!==d.project_id || desk.episode_id!==d.episode_id ||
          desk.sha256!==d.sha256) throw new Error('成片来源已变化，请重新打开本版。');
      // 其他审核员可能已经签字或撤回。旧操作和新凭据不能同时展示。
      if (typeof review?.whole_approved==='boolean' &&
          (typeof desk.signed!=='boolean' || desk.signed!==review.whole_approved)) {
        stale=true;
        host.querySelector('.fc-actions').hidden=true;
        proof.textContent=desk.signed==null ? (desk.blockers.join('。') || '无法验证原件，请重新读取。')
          : '整条签字已变化，请重新读取本版后再导出。';
        return;
      }
      const message=deliveryNotice(desk,d,store.can('job:submit') || store.can('review:sign'));
      proof.innerHTML=`<div class="fc-proof">${statusStrip(desk)}</div><p>${esc(message)}</p>`;
    } catch (e) {
      if (valid() && seq===request) proof.textContent='本次未能核对。'+(e.message || '请重试。');
    } finally {
      if (seq===request && button.isConnected) {
        button.disabled=false;
        button.textContent=stale?'重新读取本版':'重新核对';
      }
    }
  };
  return invalidate;
}
