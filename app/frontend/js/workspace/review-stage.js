import { gotoEntry } from '../goto.js';
import { escapeHtml as esc, confirmDanger } from '../util.js';
import { setEditSession } from '../edit-session.js';
import { issuePanelHtml, bindReviewIssues } from '../review-issues.js';
import { artifactPreview, mediaPicker, reviewMediaIndex } from '../review-media.js';
import { bindPlayback, seekMedia } from '../media-playback.js';
import { frameTools, bindFrameTools } from '../review-transport.js';
import { preparation } from './preparation.js';
import { trackLayout } from '../ui/track-layout.js';
import { subjects, cueTime, cueLabel } from '../ui/review-cues.js';
import { sourceTools, bindReviewSources } from './review-sources.js';

function transport(editable) {
  return `<div class="rv-transport">
    <div class="rv-markers" aria-label="当前文件的批注" data-rv-marks></div>
    <input type="range" min="0" max="0" step="1" value="0" aria-label="审片位置" data-rv-seek>
    <div class="rv-tools">
      <button class="btn sm" data-rv-play>播放</button>
      <button class="btn xs" aria-label="后退 0.1 秒" data-rv-step="-100">−0.1s</button>
      <button class="btn xs" aria-label="前进 0.1 秒" data-rv-step="100">+0.1s</button>
      <output data-rv-time></output>
      ${editable ? `<button class="btn xs" data-rv-in>区间起点</button><span data-rv-range></span>` : ''}
    </div>
    ${frameTools()}
    ${editable ? `<div class="rv-tools rv-add"><strong>添加批注</strong>
      ${Object.entries(subjects).map(([k,v])=>`<button class="btn sm" disabled data-rv-note="${k}">${v}</button>`).join('')}
    </div>` : ''}
  </div>`;
}

export function reviewStage(target,queue,{signPanel,findings,canSign}) {
  const good = reviewMediaIndex(target)>=0;
  const classic = !preparation();
  const panel = issuePanelHtml(target,{expanded:!classic});
  return `<div class="rv-stage${classic ? ' cr-layout' : ''}">
    <section class="rv-viewer${classic ? ' cr-preview' : ''}">
      ${mediaPicker(target)}
      ${good ? `${sourceTools(target,queue)}
        <div data-rv-screen tabindex="-1" aria-label="审核画面" role="group">
          <div data-issue-screen>${artifactPreview(target,true)}</div><div hidden data-rv-other></div>
          <span data-rv-divider aria-hidden="true" title="左右拖动分界线"></span>
        </div>
        <div class="rv-strip" hidden data-rv-wipe>
          <span>A</span><input type="range" min="0" max="100" value="50" aria-label="滑动分界线，对照 A 和 B"><span>B</span>
        </div>
        <div class="rv-media-meta"><span data-rv-a-meta></span><span data-rv-b-meta></span>
          <button type="button" class="btn sm" data-rv-to-check>核对 ↓</button></div>
        <div class="rv-retry" hidden role="alert">审核文件加载失败，请核对文件和浏览器支持的格式。
          <button type="button" class="btn sm" data-rv-retry>重新加载</button></div>
        ${target.capability==='video' ? transport(panel && canSign) : ''}
        <div class="hint" role="status" data-rv-message></div>
        ${panel}` : '<p class="hint">请选择可用的审核文件。</p>'}
      <details class="rv-details"><summary>产物明细与单件签字 · ${target.artifacts.length} 件</summary>${findings}</details>
    </section>
    <aside aria-label="审核清单与签字" class="rv-check" tabindex="-1">
      <header><h2>核对与签字</h2><span>仅 A · #${target.job_id}</span>
        ${good ? '<button type="button" class="btn sm" data-rv-to-screen>回画面 ↑</button>' : ''}</header>
      ${canSign ? '' : '<p class="hint">当前只读，不能更改清单或签字。</p>'}
      ${signPanel}
    </aside>
  </div>`;
}

function marks(host, rows, duration) {
  if (!duration) return;
  const layout = trackLayout(duration);
  const clips = rows.map(item=>({...item, start_ms: Math.min(item.start_ms,duration-1),
    duration_ms: Math.max((item.end_ms || 0)-item.start_ms, Math.ceil(duration*.08))}));
  host.innerHTML = layout.lanes(clips).map(lane=>`<div>${lane.map(item=>{
    const title = '#' + item.id + ' · ' + cueLabel(item) + ' · ' + cueTime(item.start_ms) + ' · ' + item.note;
    return `<button type="button" data-rv-cue="${item.id}" data-type="${item.subject}" title="${esc(title)}"
      aria-label="${esc(title)}" ${item.resolved_at ? 'class="done"' : ''}
      style="${layout.place(item.start_ms,(item.end_ms || item.start_ms)-item.start_ms)}">#${item.id}</button>`;
  }).join('')}</div>`).join('');
}

export function bindReviewStage(host,target,queue,{signal,initialId,updateQueue,canSign}) {
  const q = selector=>host.querySelector(selector);
  const all = selector=>[...host.querySelectorAll(selector)];
  const player=q('[data-issue-screen] video');
  if (!q('[data-rv-screen]')) return bindReviewIssues(host,target,{signal});
  // 只在同一详情里定位，保留来源、播放位置和意见。清单写回会替换条目，点击时再找。
  function locate(node) {
    node.focus({preventScroll:true});
    node.scrollIntoView({block:'start',inline:'nearest'});
  }
  q('[data-rv-to-check]').addEventListener('click',()=>{
    if (editing) return;
    for (const media of all('[data-rv-screen] video')) media.pause();
    locate(q('[data-rv-unchecked]') || q('.rv-check'));
  },{signal});
  q('[data-rv-to-screen]').addEventListener('click',()=>locate(q('[data-rv-screen]')),{signal});
  const index=reviewMediaIndex(target);
  const msg=q('[data-rv-message]');
  const message=text=>{msg.textContent=text;};
  const range=q('[data-rv-range]');
  const rail=q('[data-rv-marks]');
  const scrub=q('[data-rv-seek]');
  const play=q('[data-rv-play]');
  let editing=false, editable=false, rows=[], start=null, duration=0;
  const now=()=>Math.min(duration,Math.round(player.currentTime*1000));
  function reset(){
    start=null;
    if (range) {
      range.textContent='';
      q('[data-rv-in]').textContent='区间起点';
    }
    if (play) play.textContent='播放';
  }
  const frames=player && bindFrameTools(host,player,signal);
  const sources=bindReviewSources(host,target,queue,{signal,message,reset,progress:()=>{if (player) progress();}});
  function updateControls(){
    for (const btn of all('[data-rv-note],[data-rv-in]')) btn.disabled=!editable || editing || !duration;
    for (const btn of all('[data-rv-cue],[data-rv-play],[data-rv-step],[data-rv-seek]')) btn.disabled=editing || !duration;
    for (const box of [host.closest('.rv-desk')?.querySelector('.rv-rail'),...all('.rv-versions,.rv-monitor,.rv-check,.rv-details,.review-file-picker,.rv-retry')]) {
      if (box) box.inert=editing;
    }
    const desk=host.closest('.rv-desk');
    desk?.classList.toggle('rv-editing',editing);
    q('.rv-stage').classList.toggle('rv-editing',editing);
    const work=desk?.querySelector('#review-issue-work');
    if (work) work.disabled=editing;
  }
  const issues=bindReviewIssues(host,target,{signal,initialId,annotationSource:sources.annotation,
    onItems(items,write,fresh) {
      editable=canSign && write;
      rows=items.filter(row=>row.job_id===target.job_id && row.base_version===target.base_version && row.artifact_index===index);
      if (rail) marks(rail,rows,duration);
      if (fresh) updateQueue?.(target,items);
      updateControls();
    },
    onDraft(value){
      editing=value;
      if (value) reset();
      updateControls();
      if (value) q('.ri-editor').scrollIntoView({block:'nearest'});
    },
    onLocate:item=>{ if (item) sources.locate(item); }, replay:true,
    selectReviewVersion:(jobId,{issueId},artifactChoice)=>gotoEntry({module:'review',sub:1,job_id:jobId,
      episode_id:target.episode_id,reviewReturn:{jobId,issueId,artifactChoice,origin:'issue-location',projectId:target.project_id}})
  });
  setEditSession({dirty:()=>editing,matches:()=>false,discard:()=>issues.cancel?.(),
    confirmDiscard:()=>confirmDanger({title:'批注尚未保存',body:'离开审核页会丢弃当前批注。',okText:'丢弃并离开'})},signal);
  host.addEventListener('click',e=>{
    if (e.target.closest('[data-ri-work],[data-jsign],[data-return-composition]')) player?.pause();
  },{capture:true,signal});
  if (!player) return issues;
  function progress(){
    scrub.value=String(now());
    q('[data-rv-time]').textContent=cueTime(now())+' / '+cueTime(duration);
    play.textContent=player.paused ? (sources.linked()?'联播':'播放') : '暂停';
    frames();
  }
  function metadata(){
    duration=!player.error && Number.isFinite(player.duration) ? Math.floor(player.duration*1000) : 0;
    scrub.max=String(duration);
    marks(rail,rows,duration);
    progress();
    updateControls();
  }
  for (const event of ['durationchange','loadedmetadata','emptied','error']) player.addEventListener(event,metadata,{signal});
  for (const event of ['play','pause','seeked','timeupdate']) player.addEventListener(event,progress,{signal});
  const seek=ms=>{player.pause();seekMedia(player,ms/1000,signal);progress();};
  scrub.oninput=()=>seek(Number(scrub.value));
  for (const b of all('[data-rv-step]')) b.onclick=()=>seek(now()+Number(b.dataset.rvStep));
  play.onclick=()=>sources.toggle();
  const entry=q('[data-rv-in]');
  if (entry) entry.onclick=()=>{
    if (start!=null) return reset();
    player.pause();
    start=now();
    entry.textContent='取消起点';
    range.textContent=cueTime(start)+' → 移至终点后选批注类型';
  };
  rail.onclick=event=>{
    const b=event.target.closest('[data-rv-cue]');
    if (b) issues.locateId?.(Number(b.dataset.rvCue));
  };
  for (const b of all('[data-rv-note]')) b.onclick=()=>{
    player.pause();
    const subject=b.dataset.rvNote, time=now();
    if (start!=null && time<=start) return message('区间终点需晚于起点。');
    try {
      if (!issues.openAt({startMs:start??time,endMs:start==null?null:time,subject}))
        return message('当前不能添加批注，请检查视频和问题列表是否就绪。');
      message('');
    } catch(e) {message(e.message);}
  };
  const playback=bindPlayback([player],signal,message);
  host.addEventListener('click',event=>{
    const b=event.target.closest('[data-rv-replay]');
    if (!b || editing) return;
    const item=rows.find(r=>r.id===Number(b.dataset.rvReplay));
    if (!item?.end_ms) return;
    issues.locateId?.(item.id);
    if (!sources.canReplay(item)) return message('这条意见引用工作混音。请先在批注起点试听同版混音，再回放区间。');
    playback.play(player,item.start_ms/1000,item.end_ms/1000);
  },{signal});
  metadata();
  return issues;
}
