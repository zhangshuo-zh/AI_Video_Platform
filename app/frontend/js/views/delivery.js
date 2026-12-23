/** 选版不触发签字或导出。所有交付动作绑定当前项目、分集、合成 id 和实物摘要。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { getParam } from '../navstate.js';
import { gotoEntry } from '../goto.js';
import { escapeHtml as esc, fmtBytes } from '../util.js';
import { releaseMedia } from '../video-frames.js';
import { bindDeliveryQuality } from '../delivery-quality.js';
import { episodePicker } from '../ui/film-scope.js';
import { timeLabel } from '../ui/track-layout.js';
import { textAt } from '../ui/timed-text.js';
import { historyPanel } from '../ui/delivery-list.js';
import { chosen, estimate, packageOptions, statusStrip } from '../workspace/delivery-options.js';

const purpose = mode => mode==='animatic'?'动态故事板':'正式成片';
const qualityLabel = r => !r?'尚未质检':r.errors?'质检异常':r.confirmed_at?'已复核':r.warnings?'待复核':'质检通过';

function versions(list, current) {
  return list.map(row=>`<button type="button" data-ship-version="${row.id}" aria-pressed="${current.id===row.id}">
    <b>v${row.version}</b><span>${purpose(row.params?.mode)}</span>
    <small>${row.status==='succeeded'?esc(timeLabel(row.duration_ms))+' · ':''}<span data-qa-version="${row.id}">${
      row.status==='succeeded'?qualityLabel(row.quality_summary):esc(row.status_label)}</span></small>
    <small>${esc(row.created_at?.slice(0,16) || '')}</small></button>`).join('');
}

function workspace(row, list) {
  const playable = row.status==='succeeded' && row.artifact_url;
  return `<div class="ship-layout">
    <aside class="card ship-versions"><header><h2>成片版本</h2><small>共 ${list.length} 版</small></header>
      <div>${versions(list,row)}</div></aside>
    <section class="card ship-screen">
      <header><h2>第 ${row.episode_seq} 集 · v${row.version}</h2><small>${purpose(row.params?.mode)} · ${row.shot_count} 镜</small>
        <button class="btn sm" data-compose>回到合成</button></header>
      <div class="film-screen">${playable?`<video controls playsinline preload="auto" src="${esc(row.artifact_url)}" aria-label="交付母版 v${row.version}"></video>
        <div data-sub-preview></div>`:`<div>${esc(row.status_label)} · 请回到合成查看进度</div>`}</div>
      <div class="ship-caption"><small>${playable?`${row.width} × ${row.height} · ${timeLabel(row.duration_ms)} · ${fmtBytes(row.bytes)}`:'暂无可播放文件'}</small>
        <small title="${esc(row.sha256)}">SHA-256 · ${esc(row.sha256?.slice(0,12)||'—')}</small></div>
      <div class="ship-gate"><div class="ship-line" data-ship-checks aria-live="polite"></div>
        <p data-ship-next>正在核对签字、报告和文件…</p>
        <div class="ship-line">
          ${playable?'<button class="btn sm" data-quality-open aria-haspopup="dialog">交付质检</button>':''}
          ${row.job_id && store.can('review:read')?'<button class="btn sm" data-ship-review>审核与返工</button>':''}
          <button class="btn sm" data-ship-refresh>重新核对</button></div>
      </div>
    </section>
    <form class="card ship-form multi-check">
      <header><h2>交付设置</h2><small data-ship-mode></small></header>
      <div data-options></div>
      <footer><small data-ship-estimate></small>
        <button class="btn primary" type="submit" data-ship-build disabled>生成交付包</button></footer>
    </form>
  </div>
  <p role="status" aria-live="polite" data-ship-status></p>
  <section class="card ship-history"><header><h2>交付历史</h2><small>同集各版本 · 最新批次在前</small></header>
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
    </div><ol><li><b>01　选择成片</b>版本保留各自的剪点、混音和字幕。</li>
    <li><b>02　核对签字和质检</b>定位异常，在审核中心处理返工。</li>
    <li><b>03　生成交付包</b>按需选择视频规格、字幕和 WAV 分轨。</li></ol></section>
    ${available.length?`<div class="ship-line ship-other">已有合成记录 ${available.map(e=>
      `<button class="btn sm" data-ship-other="${e.id}">第 ${e.seq} 集 · ${esc(e.title)}</button>`).join('')}</div>`:''}`;
}

export default {
  async render({signal, clearDetail}) {
    const project = store.current, id = Number(getParam('delivery')) || null;
    if (!project) return '<section class="view on ship-desk">'+blank('先选择要交付的项目','data-pick','去项目中心')+'</section>';
    let all, episodes;
    try {
      [all,episodes] = await Promise.all([api.compositions(project.id,{}, {signal}), api.episodes(project.id)]);
    } catch (err) {
      return '<section class="view on ship-desk">'+blank(err.message,'data-retry','重新加载')+'</section>';
    }
    const target = project.delivery_mode || 'standard';
    const exact = all.find(row=>row.id===id);
    const eid = exact?.episode_id || store.currentEpisodeId || all[0]?.episode_id || episodes[0]?.id;
    const list = all.filter(row=>row.episode_id===eid);
    const selected = exact || list.find(row=>(row.params?.mode||'standard')===target) || list[0];
    const missing = id && !exact;
    if (missing) clearDetail();
    const body = missing ? blank('当前项目未找到这版成片，请重新选择。','data-retry','查看本集版本')
      : selected ? workspace(selected,list)
      : emptyEpisode(eid, episodes, all, target);
    return `<section class="view on ship-desk" data-ship="${selected?.id||''}" data-episode="${eid||''}">
      <div class="page-head"><h1>交付中心</h1><span>${esc(project.name)} · ${purpose(target)}</span>${episodePicker(episodes,eid)}
        <div class="right">${store.can('project:read')?'<button class="btn" data-progress>项目交付进度 →</button>':''}</div>
      </div>${body}</section>`;
  },

  async mount(root, signal) {
    const q = s => root.querySelector(s);
    const page = q('.ship-desk');
    if (!page) return;
    const pid = store.currentId, eid = Number(page.dataset.episode) || undefined, id = Number(page.dataset.ship);
    const active = () => !signal.aborted && page.isConnected && store.currentId===pid;
    const go = (module, options={})=>active() && gotoEntry({module,project_id:pid,episode_id:eid,...options});
    q('[data-pick]')?.addEventListener('click',()=>gotoEntry({module:'projects'}));
    q('[data-write-episode]')?.addEventListener('click',()=>go('writing',{sub:2}));
    for (const btn of page.querySelectorAll('[data-ship-other]'))
      btn.onclick=()=>go('delivery',{episode_id:Number(btn.dataset.shipOther),param:null});
    q('[data-retry]')?.addEventListener('click',()=>go('delivery',{param:null}));
    q('[data-progress]')?.addEventListener('click',()=>go('production',{param:'deliver'}));
    q('[data-compose]')?.addEventListener('click',()=>go('composition',{sub:0,param:id||null}));
    q('[data-film-episode]')?.addEventListener('change',e=>go('delivery',{episode_id:Number(e.target.value),param:null}));
    page.addEventListener('click',e=>{
      const choice = e.target.closest('[data-ship-version]');
      if (choice && Number(choice.dataset.shipVersion)!==id) go('delivery',{param:Number(choice.dataset.shipVersion)});
    });
    if (!id || !q('.ship-form')) return;
    const form = q('.ship-form'), build = q('[data-ship-build]'), options = q('[data-options]');
    const video = q('video'), status = q('[data-ship-status]'), list = q('[data-ship-list]');
    const refresh = q('[data-ship-refresh]');
    const selected = q('.ship-versions [aria-pressed=true]');
    if (selected) {
      selected.parentElement.scrollTop = Math.max(0,selected.offsetTop-8);
      selected.parentElement.scrollLeft = Math.max(0,selected.offsetLeft-8);
    }
    if (video) signal.addEventListener('abort',()=>releaseMedia(video),{once:true});
    const canBuild = store.can('job:submit') || store.can('review:sign');
    let row, desk, working = false, loading = false, epoch = 0, reveal = 0, bound = false;
    const scope = data => data.project_id===pid && data.episode_id===eid;
    function message(text, bad=false) {
      status.classList.toggle('ship-alert',bad);
      status.textContent = text;
    }
    function update() {
      const opts = chosen(form);
      const older = form.elements.namedItem('older');
      const busy = working || loading;
      refresh.disabled = busy;
      build.disabled = busy || !desk || !canBuild || !!desk.blockers.length || (!!older && !opts.allow_older);
      build.textContent = working?'正在生成交付包…':!canBuild?'仅可查看交付包':`生成交付包 · v${row?.version||'—'}`;
      q('[data-ship-estimate]').textContent = desk?.proof ? estimate(opts, row.duration_ms) : '';
    }
    function bind() {
      if (bound) return;
      bound = true;
      if (video) {
        const cues = row.timeline?.package_cues || [];
        const overlay = q('[data-sub-preview]');
        const caption = ()=>{ overlay.textContent=textAt(cues,Math.round(video.currentTime*1000)); };
        for (const event of ['timeupdate','seeked']) video.addEventListener(event,caption,{signal});
        caption();
        bindDeliveryQuality(page,row,{player:video,signal,onQuality:()=>{ if (!working) load(); }});
      }
      q('[data-ship-review]')?.addEventListener('click',()=>go('review',{sub:1,job_id:row.job_id}));
    }
    async function load() {
      if (!active() || working) return;
      const n = ++epoch;
      loading=true;
      update();
      try {
        const [comp, data] = await Promise.all([row || api.composition(id,{signal}),api.deliveryDesk(id,signal)]);
        if (!active() || n!==epoch) return;
        if (!scope(comp) || !scope(data) || comp.id!==id || data.composition_id!==id || comp.sha256!==data.sha256 ||
            (video && video.src!==new URL(comp.artifact_url,location.href).href)) throw Error('成片来源已变化，请重新打开本版。');
        row = comp;
        bind();
        const recreate = !desk || desk.latest!==data.latest || !!desk.proof!==!!data.proof || desk.sha256!==data.sha256;
        desk = data;
        if (recreate) options.innerHTML = desk.proof ? packageOptions(desk, row) :
          '<p class="ship-blank">成片就绪且通过完整性核对后即可选择交付规格。</p>';
        q('[data-ship-checks]').innerHTML = statusStrip(desk);
        q('[data-ship-mode]').textContent = desk.mode ? '可多选' : '暂不可用';
        q('[data-ship-next]').textContent = desk.blockers.join('。') || '本版可打包。请看片确认字幕安全区和口型。';
        if (desk.quality) q(`[data-qa-version="${id}"]`).textContent = qualityLabel(desk.quality);
        list.innerHTML = historyPanel(desk,reveal);
        if (reveal) {
          list.querySelector(`[data-batch="${reveal}"]`)?.scrollIntoView({block:'nearest'});
          reveal=0;
        }
      } catch(err) {
        if (!active() || n!==epoch) return;
        desk=null;
        list.innerHTML='';
        q('[data-ship-checks]').innerHTML='';
        q('[data-ship-next]').textContent = err.message+' 请重新核对。';
      } finally {
        if (active() && n===epoch) { loading=false; update(); }
      }
    }
    form.addEventListener('input',update);
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if (build.disabled || !active()) return;
      const body = {...chosen(form),proof:desk.proof};
      working=true;
      options.inert=true;
      update();
      message('正在核验并写入本机。长片可稍后回到本集刷新交付历史。');
      try {
        const receipt = await api.packageDelivery(id,body,signal);
        if (!active()) return;
        if (receipt.composition_id!==id || !scope(receipt.manifest) || receipt.manifest.source_sha256!==row.sha256)
          throw Error('回执与当前版本不符，请重新核对。');
        reveal=receipt.id;
        message(`${receipt.reused?'已复用':'已生成'} D${String(receipt.revision).padStart(2,'0')} · ${fmtBytes(receipt.bytes)} · 在下方核对清单和下载。`);
      } catch(err) {
        if (active()) message(err.message+' 请先核对交付历史。',true);
      } finally {
        if (active()) { working=false; options.inert=false; await load(); }
      }
    });
    refresh.onclick=()=>{message(''); load();};
    await load();
  }
}
