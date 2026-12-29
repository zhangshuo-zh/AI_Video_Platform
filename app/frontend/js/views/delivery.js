/** 选版不触发签字或导出。所有交付动作绑定当前项目、分集、合成 id 和实物摘要。 */
import { deliveryNotice, exportPosition, positionMatches } from '../film-library.js';
import { localPosition } from '../workspace/preparation.js';
import { seekMedia } from '../media-playback.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { getParam } from '../navstate.js';
import { gotoEntry } from '../goto.js';
import { bindRetryButtons, errorBox, escapeHtml as esc, fmtBytes } from '../util.js';
import { releaseMedia } from '../video-frames.js';
import { bindDeliveryQuality, inspectionSummary } from '../delivery-quality.js';
import { episodePicker } from '../ui/film-scope.js';
import { timeLabel } from '../ui/track-layout.js';
import { textAt } from '../ui/timed-text.js';
import { historyPanel, bindHistory } from '../ui/delivery-list.js';
import { chosen, estimate, packageOptions, statusStrip, mountSpecs, updateSpecs, resetOlder } from '../workspace/delivery-options.js';

import { bindShipmentJumps, bindVersions, purpose, versionRail } from '../workspace/delivery-versions.js';

function matchingOptions(options, request) {
  return options?.label===request.label && options.mix===request.mix &&
    ['profiles','stems','subtitles'].every(k=>Array.isArray(options[k]) &&
      JSON.stringify([...options[k]].sort())===JSON.stringify([...request[k]].sort()));
}

function workspace(row, list, target) {
  const playable = row.status==='succeeded' && row.artifact_url;
  return `<nav aria-label="交付中心分区" class="ship-jumps">
    <button class="btn sm" data-ship-jump="versions">选版</button>
    <button class="btn sm" data-ship-jump="screen">看片质检</button>
    <button class="btn sm" data-ship-jump="options">交付设置</button>
    <button class="btn sm" data-ship-jump="history">清单下载</button>
  </nav>
  <div class="ship-layout" data-target="${esc(target)}" data-version="${row.version}" data-job="${row.job_id||''}"
       data-source="${esc(row.sha256||'')}" data-mode="${esc(row.params?.mode||'standard')}">
    ${versionRail(list,row,target)}
    <section class="card ship-screen" tabindex="-1">
      <header><h2>第 ${row.episode_seq} 集 · v${row.version}</h2><small>${purpose(row.params?.mode)} · ${row.shot_count} 镜</small>
        <button class="btn sm" data-compose>回成片中心</button></header>
      <div class="film-screen">${playable?`<video controls playsinline preload="auto" src="${esc(row.artifact_url)}" aria-label="交付母版 v${row.version}"></video>
        <div data-sub-preview></div>`:`<div>${esc(row.status_label)} · 请回到合成查看进度</div>`}</div>
      <div class="ship-caption"><small>${playable?`${row.width} × ${row.height} · ${timeLabel(row.duration_ms)} · ${fmtBytes(row.bytes)}`:'暂无可播放文件'}</small>
        ${playable?'<button type="button" class="btn xs" hidden data-ship-sub aria-pressed="true">预览字幕</button>':''}
        <small title="${esc(row.sha256)}">SHA-256 · ${esc(row.sha256?.slice(0,12)||'—')}</small></div>
      <div class="ship-gate"><div class="ship-line" data-ship-checks aria-live="polite"></div>
        <p data-ship-next id="ship-gate-note" role="status">正在核对签字、报告和文件…</p>
        <button type="button" data-ship-reopen hidden>重新打开本版</button>
        <div class="ship-line">
          ${playable?'<button class="btn sm" data-quality-open aria-haspopup="dialog" disabled aria-describedby="ship-gate-note">交付质检</button>':''}
          ${row.job_id && store.can('review:read')?'<button class="btn sm" data-ship-review aria-describedby="ship-gate-note" disabled>审核与返工</button>':''}
          <button class="btn sm" data-ship-refresh>重新核对</button></div>
        <div data-ship-inspection></div>
      </div>
    </section>
    <form class="card ship-form multi-check" tabindex="-1">
      <header><h2>交付设置 · v${row.version}</h2><small data-ship-mode></small></header>
      <div data-options></div>
      <footer><small data-ship-estimate></small>
        <div data-ship-reason hidden></div>
        <button type="button" class="btn sm" data-sv-recover hidden>清除筛选，找回 v${row.version}</button>
        <button class="btn" type="submit" data-ship-build aria-describedby="ship-gate-note" disabled>正在核对…</button></footer>
    </form>
  </div>
  <p role="status" aria-live="polite" data-ship-status></p>
  <section class="card ship-history" tabindex="-1"><header><h2>交付历史</h2><small>同集各版本 · 最新批次在前</small>
      <button class="btn xs ghost" data-ship-jump="screen">返回预览 ↑</button></header>
    <div data-ship-list></div></section>`;
}

function blank(text, action, title) {
  return `<div class="card"><div class="empty"><div class="empty-t">${esc(text)}</div>
    <button class="btn" ${action}>${title}</button></div></div>`;
}

function emptyEpisode(eid, episodes, all, target) {
  const available = episodes.filter(e=>all.some(row=>row.episode_id===e.id));
  const write = !eid && store.can('doc:read');
  return `<section class="card ship-start"><div>
    <span class="chip gray">${purpose(target)}</span>
    <h2>${eid?'本集还没有合成版本':'项目还没有分集'}</h2>
    <p>${eid?'在成片中心生成第一版，完成后即可在这里核对和打包。':'先在创作中心编排分集，再准备画面与声音。'}</p>
    <button class="btn primary" ${write?'data-write-episode':'data-compose'}>${write?'前往创作中心':'前往成片中心'} →</button>
    </div><ol><li aria-current="step"><b>01　选择成片</b>版本保留各自的剪点、混音和字幕。</li>
    <li><b>02　核对签字和质检</b>定位异常，在审核中心处理返工。</li>
    <li><b>03　生成交付包</b>按需选择视频规格、字幕和 WAV 分轨。</li></ol></section>
    ${available.length?`<div class="ship-line ship-other">已有合成记录 ${available.map(e=>
      `<button class="btn sm" data-ship-other="${e.id}">第 ${e.seq} 集 · ${esc(e.title)}</button>`).join('')}</div>`:''}`;
}

export default {
  async render({signal, clearDetail, initialCompositions}) {
    const project = store.current, id = Number(getParam('delivery')) || null;
    if (!project) return '<section class="view on ship-desk">'+blank('先选择要交付的项目','data-pick','去项目中心')+'</section>';
    let all, episodes;
    try {
      if (initialCompositions?.error) throw initialCompositions.error;
      [all,episodes] = await Promise.all([initialCompositions ?? api.compositions(project.id,{}, {signal}), api.episodes(project.id)]);
    } catch (err) {
      return `<section class="view on ship-desk" data-ship-error>
        <div class="page-head"><h1>交付中心</h1><p>${esc(project.name)}</p></div>
        <div class="card">${errorBox('交付版本', err)}</div></section>`;
    }
    const target = project.delivery_mode || 'standard';
    const exact = all.find(row=>row.id===id);
    const eid = exact?.episode_id || store.currentEpisodeId || all[0]?.episode_id || episodes[0]?.id;
    const list = all.filter(row=>row.episode_id===eid);
    const selected = exact || list.find(row=>(row.params?.mode||'standard')===target) || list[0];
    const missing = id && !exact;
    if (missing) clearDetail();
    const body = missing ? blank('当前项目未找到这版成片，请重新选择。','data-retry','查看本集版本')
      : selected ? workspace(selected,list,target)
      : emptyEpisode(eid, episodes, all, target);
    return `<section class="view on ship-desk" data-ship="${selected?.id||''}" data-episode="${eid||''}">
      <div class="page-head episode-head"><h1>交付中心</h1><p><span title="${esc(project.name)}">${esc(project.name)}</span> · ${purpose(target)}</p>
        <div class="right">${episodePicker(episodes,eid)}
        ${selected && !missing?'<button class="btn" data-ship-jump="history" data-ship-archive>清单与下载</button>':''}
        ${store.can('project:read')?'<button class="btn" data-progress>项目签字进度 →</button>':''}</div>
      </div>${body}</section>`;
  },

  async mount(root, signal) {
    const q = s => root.querySelector(s);
    const page = q('.ship-desk');
    if (!page) return;
    if (page.hasAttribute('data-ship-error')) {
      // 只有确认原版不存在时才清除版本号，暂时读不到时保留深链。
      const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
      bindRetryButtons(root, refresh);
      return;
    }
    const pid = store.currentId, eid = Number(page.dataset.episode) || undefined, id = Number(page.dataset.ship);
    const owner = store.user?.id;
    const active = () => !signal.aborted && page.isConnected && store.currentId===pid && store.user?.id===owner;
    bindShipmentJumps(page,signal);
    const go = (module, options={})=>active() && gotoEntry({module,project_id:pid,episode_id:eid,...options});
    q('[data-pick]')?.addEventListener('click',()=>gotoEntry({module:'projects'}));
    q('[data-write-episode]')?.addEventListener('click',()=>go('writing',{sub:2}));
    for (const btn of page.querySelectorAll('[data-ship-other]'))
      btn.onclick=()=>go('delivery',{episode_id:Number(btn.dataset.shipOther),param:null});
    q('[data-retry]')?.addEventListener('click',()=>go('delivery',{param:null}));
    q('[data-progress]')?.addEventListener('click',()=>go('production',{param:'deliver',onEnter:()=>{
      localPosition('ship-progress').back = id && q('.ship-form') && row ? {projectId:pid,episodeId:eid,compositionId:id,
        version:row.version,position:exportPosition(row,video)} : null;
    }}));
    const transfer = localPosition('film-transfer');
    const from = transfer.from;
    delete transfer.from;
    if (!id) q('[data-compose]')?.addEventListener('click',()=>go('composition',{sub:0,param:null}));
    q('[data-film-episode]')?.addEventListener('change',e=>go('delivery',{episode_id:Number(e.target.value),param:null}));
    page.addEventListener('click',e=>{
      const choice = e.target.closest('[data-ship-version]');
      if (choice && Number(choice.dataset.shipVersion)!==id) go('delivery',{param:Number(choice.dataset.shipVersion),
        onEnter:()=>{ localPosition('film-transfer').batch={id:Number(choice.dataset.shipVersion),packageId:Number(choice.dataset.historyTarget)}; }});
    });
    if (!id || !q('.ship-form')) return;
    const form = q('.ship-form'), build = q('[data-ship-build]'), options = q('[data-options]');
    const video = q('video'), status = q('[data-ship-status]'), list = q('[data-ship-list]');
    const refresh = q('[data-ship-refresh]');
    q('[data-compose]')?.addEventListener('click',()=>go('composition',{sub:0,param:id,
      reviewReturn:exportPosition(row,video)}));
    const source=q('.ship-layout').dataset;
    if (video) signal.addEventListener('abort',()=>releaseMedia(video),{once:true});
    const canBuild = store.can('job:submit') || store.can('review:sign');
    let row, desk, working = false, loading = false, epoch = 0, reveal = 0, bound = false;
    if (transfer.batch?.id===id && transfer.batch.packageId) reveal=transfer.batch.packageId;
    delete transfer.batch;
    const scope = data => data?.project_id===pid && data.episode_id===eid;
    let configKey;
    const reopen=q('[data-ship-reopen]');
    reopen.onclick=()=>go('delivery',{param:id});
    const reviewButton=q('[data-ship-review]');
    const qualityButton=q('[data-quality-open]');
    let outside = false;
    const updateVersions = bindVersions(page,source.target,excluded=>{
      outside=excluded;
      update();
    });
    function message(text, bad=false) {
      status.classList.toggle('ship-alert',bad);
      status.textContent = text;
    }
    function update() {
      const opts = chosen(form);
      if (desk?.proof && row) updateSpecs(form,opts,desk,row,canBuild);
      const older = form.elements.namedItem('older');
      const busy = working || loading;
      const reason = q('[data-ship-reason]');
      reason.hidden=busy || !desk?.proof || !canBuild || (!desk.blockers.length && (!older || opts.allow_older));
      reason.textContent=desk?.blockers[0] || '请先确认使用历史成片';
      refresh.disabled = busy;
      options.inert=busy || !desk?.proof;
      if (bound) {
        if (reviewButton) reviewButton.disabled=busy || !desk;
        if (qualityButton) qualityButton.disabled=busy || !desk;
      }
      build.disabled = busy || outside || !desk?.proof || !canBuild || !!desk.blockers.length || (!!older && !opts.allow_older);
      build.classList.toggle('primary', !build.disabled);
      if (desk && !loading) {
        const ready = desk.proof && canBuild && !desk.blockers.length && (!older || opts.allow_older);
        q('[data-ship-next]').textContent = working ? `正在打包 v${row.version}，请等待回执。`
          : outside && ready ? `当前播放 v${row.version}。请找回本版或选择筛选结果中的版本后再打包。`
          : deliveryNotice(desk, row, canBuild, opts.allow_older)
            + (build.disabled ? '' : '请看片确认字幕安全区和口型。');
      }
      page.dataset.deliveryStep = working || !build.disabled ? 'pack' : 'check';
      build.textContent = working ? '正在生成交付包…' : loading ? '正在核对…'
        : !canBuild ? '仅可查看交付包' : !desk?.proof ? '暂不可打包'
        : outside ? `v${row.version} 在筛选外，暂不可打包`
        : `生成交付包 · v${row.version}`;
      q('[data-ship-estimate]').textContent = desk?.proof ? estimate(opts, row.duration_ms) : '';
    }
    function bind() {
      if (bound) return;
      bound = true;
      if (video) {
        if (positionMatches(row,from)) seekMedia(video,from.time,signal);
        const cues = row.subtitles?.length ? [] : row.timeline?.package_cues || [];
        const overlay = q('[data-sub-preview]');
        const toggle = q('[data-ship-sub]');
        if (cues.length && !row.subtitles?.length) {
          toggle.hidden=false;
          toggle.title='只影响当前播放器，不修改交付规格';
          toggle.onclick=()=>{
            overlay.hidden=!overlay.hidden;
            toggle.setAttribute('aria-pressed',String(!overlay.hidden));
          };
        }
        const caption = ()=>{ overlay.textContent=textAt(cues,Math.round(video.currentTime*1000)); };
        for (const event of ['timeupdate','seeked']) video.addEventListener(event,caption,{signal});
        caption();
        bindDeliveryQuality(page,row,{player:video,signal,onQuality:()=>{ if (!working) load(); }});
      }
      const review = q('[data-ship-review]');
      review?.addEventListener('click',()=>go('review',{sub:1,job_id:row.job_id,
        reviewReturn:exportPosition(row,video)}));
      // 首次核对完成前还没有绑定报告与审核入口，不能呈现可点击但没有响应的按钮。
      if (review) review.disabled = false;
      const quality = q('[data-quality-open]');
      if (quality && video) quality.disabled = false;
    }
    async function load() {
      if (!active() || working) return;
      const n = ++epoch;
      loading=true;
      q('[data-ship-inspection]').replaceChildren();
      list.inert=true;
      reopen.hidden=true;
      q('[data-ship-checks]').replaceChildren();
      q('[data-ship-next]').textContent='正在核对签字、报告和文件…';
      update();
      try {
        const [comp, data] = await Promise.all([api.composition(id,{signal}),api.deliveryDesk(id,signal)]);
        if (!active() || n!==epoch) return;
        // 合成尚无产物时，详情把数据库的 NULL 映射为 ''，交付台沿用 null。
        const pending = !video && !data.proof && comp.sha256==='' && data.sha256===null;
        if (!scope(comp) || !scope(data) || comp.id!==id || data.composition_id!==id || (!pending && comp.sha256!==data.sha256) ||
            comp.version!==Number(source.version) || (comp.job_id||0)!==Number(source.job) || comp.sha256!==source.source ||
            (comp.params?.mode||'standard')!==source.mode || (data.proof && (!data.sha256 || data.mode!==source.mode)) ||
            (video && video.src!==new URL(comp.artifact_url,location.href).href)) {
          reopen.hidden=false;
          throw Error('成片来源已变化，请重新打开本版。');
        }
        // 另一标签页可能刚提交新版本。只在版本列表落后时补读，不重置播放器和表单。
        let versions;
        if (data.latest && !q(`.sv-list [data-sv-number="${Number(data.latest)}"]`)) {
          const all = await api.compositions(pid,{}, {signal});
          if (!active() || n!==epoch) return;
          versions=all.filter(item=>scope(item));
          if (!versions.some(item=>item.id===id) || !versions.some(item=>item.version===data.latest))
            throw Error('成片列表更新中。');
        }
        row = comp;
        bind();
        // 断网后恢复同版配置，历史版许可随交付凭据失效，绝不自动勾选。
        const key=JSON.stringify([data.sha256,!!data.proof,data.caption_source,data.stems,data.sound,data.profiles]);
        const recreate=configKey!==key;
        const needsConfirmation = recreate || desk?.proof!==data.proof || desk?.latest!==data.latest;
        configKey=key;
        desk = data;
        if (recreate) options.innerHTML = desk.proof ? packageOptions(desk, row) :
          '<p class="ship-blank">成片就绪且通过完整性核对后即可选择交付规格。</p>';
        if (desk.proof && needsConfirmation) resetOlder(form,desk,row,canBuild);
        if (recreate && desk.proof) mountSpecs(form,desk,row,signal,canBuild);
        q('[data-ship-inspection]').innerHTML = inspectionSummary(desk);
        q('[data-ship-checks]').innerHTML = desk.proof ? statusStrip(desk) : '';
        q('[data-ship-mode]').textContent = desk.proof ? (canBuild?'可多选':'仅查看') : '暂不可用';
        updateVersions(desk,versions);
        q('[data-ship-archive]').textContent='清单与下载 · '+desk.history.length;
        list.innerHTML = historyPanel(desk,reveal);
        bindHistory(list,desk,signal,reveal);
        if (reveal) {
          list.querySelector(`[data-batch="${reveal}"]`)?.scrollIntoView({block:'nearest'});
          reveal=0;
        }
      } catch(err) {
        if (!active() || n!==epoch) return;
        desk=null;
        updateVersions(null);
        q('[data-ship-archive]').textContent='清单与下载';
        q('[data-ship-mode]').textContent='等待重新核对';
        q('[data-ship-inspection]').replaceChildren();
        list.innerHTML='';
        q('[data-ship-checks]').innerHTML='';
        q('[data-ship-next]').textContent = err.message+(reopen.hidden?' 请重新核对。':'');
        list.innerHTML='<p class="ship-blank">交付记录未能核对，请返回预览重新核对。</p>';
      } finally {
        if (active() && n===epoch) { loading=false; list.inert=false; update(); }
      }
    }
    form.addEventListener('input',update);
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if (build.disabled || !active()) return;
      const body = {...chosen(form),proof:desk.proof};
      working=true;
      list.inert=true;
      update();
      message('正在核验并写入本机。长片可稍后回到本集刷新交付历史。');
      try {
        const receipt = await api.packageDelivery(id,body,signal);
        if (!active()) return;
        const m=receipt.manifest;
        if (!receipt.id || !scope(m) || receipt.composition_id!==id || m.composition_id!==id || m.version!==row.version ||
            m.job_id!==row.job_id || m.source_sha256!==row.sha256 || m.revision!==receipt.revision ||
            m.sign_id!==desk.sign_id || m.signed_at!==desk.signed_at || !matchingOptions(m.options,body))
          throw Error('回执与当前版本不符，请重新核对。');
        reveal=receipt.id;
        message(`${receipt.reused?'已复用':'已生成'} D${String(receipt.revision).padStart(2,'0')} · ${fmtBytes(receipt.bytes)} · 在下方核对清单和下载。`);
      } catch(err) {
        if (active()) message(err.message+' 请先核对交付历史。',true);
      } finally {
        if (active()) { working=false; await load(); }
      }
    });
    refresh.onclick=()=>{message(''); load();};
    await load();
  }
}
