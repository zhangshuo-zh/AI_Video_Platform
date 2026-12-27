import { cueTime } from './ui/review-cues.js';
import { gotoEntry } from './goto.js';
import { bindPlayback, bindRangeMark, restorePosition, seekMedia, shotWindow } from './media-playback.js';
import { bindTimeline } from './studio/timeline.js';
import { playbackBlocks } from './timeline-media.js';
import { escapeHtml } from './util.js';

export function renderSummary(report, forecast = false) {
  if (!report) return '';
  if (report.mode === 'full') return `<p class="hint" data-render-mode="full">${forecast ? "预计" : ""}全量合成 · ${escapeHtml(report.reason)}</p>`;
  if (report.mode !== 'incremental') return '';
  const audio = { copy: '沿用原音轨', mix: '重新混音', none: '无音轨' }[report.audio] || '';
  return `<div class="cut-row" data-render-mode="incremental">
    <span class="chip green">${forecast ? "预计" : ""}增量合成</span>
    <span class="hint">沿用 v${Number(report.base_version)} 的 ${report.reused.length} 镜 · ${audio}</span>
    ${report.encoded.length ? `<span>重新编码 ${report.encoded.length} 镜</span>` : ''}
    ${forecast ? report.encoded.map(n => '第 ' + Number(n) + ' 镜').join('、') : report.encoded.map(n => `<button type="button" class="btn xs" data-render-shot="${Number(n)}">第 ${Number(n)} 镜</button>`).join('')}
  </div>`;
}

export function previewControls(shots, report) {
  if (!shots?.length) return '';
  return `<div class="fp-console">
    <div class="fp-transport">
      <button type="button" class="btn sm" data-fp-play>播放</button>
      <div class="fp-steps" aria-label="按输出帧率定位">
        <button type="button" class="btn xs" data-fp-frame="-1">上一帧</button>
        <button type="button" class="btn xs" data-fp-frame="1">下一帧</button>
      </div>
      <span class="fp-clock" data-fp-clock></span>
      <div class="fp-steps">
        <button type="button" class="btn xs" data-fp-skip="-1">上一镜</button>
        <button type="button" class="btn xs" data-fp-skip="1">下一镜</button>
      </div>
      <button type="button" class="btn sm" data-jump-shot="" data-fp-source>查看来源</button>
    </div>
    <div class="fp-scrub"><div data-fp-marks aria-hidden="true"></div>
      <input aria-label="成片时间线" data-fp-seek type="range" min="0" max="1" value="0" step="1">
    </div>
    <div class="fp-now">
      <strong data-fp-title></strong>
      <span class="hint" data-fp-bounds></span>
      <span class="hint" data-fp-fps></span>
    </div>
    <div class="bar warn" data-fp-error hidden role="alert">成片暂时无法播放。
      <button type="button" class="btn sm" data-fp-retry>重新加载</button></div>
  </div>
  ${renderSummary(report)}<div class="cut-row cp-preview">
    <label>定位 <select class="ctl sm" data-cp-shot>${shots.map((s, i) =>
      `<option value="${i}">第 ${escapeHtml(String(s.seq))} 镜</option>`).join('')}</select></label>
    <button class="btn sm" data-cp-one>播放本镜</button>
    <button class="btn sm" data-cp-neighbors ${shots.length === 1 ? 'disabled' : ''}>连看前后镜</button>
    <button class="btn sm" data-cp-mark>设为起点</button>
    <button class="btn sm" data-cp-replay hidden>重播标记</button>
    <span class="hint" data-cp-range role="status"></span>
    <span class="hint" data-cp-message role="status"></span>
  </div>`;
}

export const episodeScope = d => `composition/${d.project_id}/${d.episode_id}`;

// 毫秒剪点为向上取整的可安全 seek 值。反推原片位置时要扣除真实帧起点，
// 例如第 161 帧在 6708.333… ms，直接减 6709 会把恰在帧边缘的画面退回前一帧。
function previewBlocks(d) {
  const blocks = playbackBlocks(d);
  const fps = d.params?.fps;
  const direct = Number.isInteger(fps) && fps>0 && d.render && blocks.every(({shot})=>
    shot.transition==='cut' && shot.video?.media_kind==='video');
  return blocks.map(block=>{
    const tick = direct ? Math.round(block.start*fps/1000)*1000/fps : block.start;
    return { ...block, frameStart: Math.ceil(tick)===block.start ? tick : block.start };
  });
}

export function bindPreview(host, d, position, signal, review, returnTo) {
  const q = selector => host.querySelector(selector);
  const video = q('.cp-video');
  const select = q('[data-cp-shot]');
  if (!video || !select) return;
  const blocks = previewBlocks(d);
  const message = q('[data-cp-message]');
  const controls = bindPlayback([video], signal, text => { message.textContent = text; });
  if (returnTo?.origin === 'film-export') {
    if (returnTo.projectId === d.project_id && returnTo.episodeId === d.episode_id && returnTo.compositionId === d.id &&
        returnTo.jobId === d.job_id && returnTo.version === d.version && d.sha256 && returnTo.sha256 === d.sha256) {
      seekMedia(video,returnTo.time,signal);
    } else message.textContent = '成片文件已变化，未恢复原位置。';
  } else restorePosition(video, position, episodeScope(d), d.id, signal);

  // 片尾可能恰好是下一镜起点。区间播放期间锁定复查目标，方便重复播放同一个切点。
  let windowRange = null;
  const release = () => {
    windowRange = null;
    message.textContent = '';
  };
  video.addEventListener('seeking', () => {
    if (!windowRange) return;
    const ms = video.currentTime * 1000;
    if (Math.abs(ms - windowRange.start) > 1 && Math.abs(ms - windowRange.end) > 1) release();
  }, { signal });
  video.addEventListener('play', () => {
    if (windowRange && video.currentTime * 1000 >= windowRange.end - 1) release();
  }, { signal });

  bindTimeline(host, d, review, blocks, video, (start, end, onFinish) => {
    release();
    return controls.play(video, start / 1000, end / 1000, onFinish);
  }, release, signal);
  const playhead = q('.cp-playhead');
  const lane = q('.cp-track-lane');
  const title = q('[data-fp-title]'), bounds = q('[data-fp-bounds]'), source = q('[data-fp-source]');
  const step = host.querySelectorAll('[data-fp-frame]');
  const skip = host.querySelectorAll('[data-fp-skip]');
  const segments = host.querySelectorAll('.cp-track-seg[data-jump-shot]');
  const play = q('[data-fp-play]'), seek = q('[data-fp-seek]'), clock = q('[data-fp-clock]');
  const fps = Number(d.params?.fps);
  const total = Number(d.total_duration_ms) || blocks.at(-1).end;
  const marks = q('[data-fp-marks]');
  const length = () => Number.isFinite(video.duration) && video.duration>0 ? video.duration : 0;
  const frames = () => Math.round(length()*fps);
  const frame = () => Math.min(frames()-1, Math.floor(video.currentTime*fps + 0.00001));
  if (!(fps>0)) q('[data-fp-frame]').parentElement.hidden=true;
  let activeIndex, playableIndex, left = 0, width = 0;
  function update() {
    const ms = video.currentTime * 1000;
    playhead.style.left = `${left + Math.min(1, ms / total) * width}px`;
    playhead.hidden = false;
    // 区间复查时保留原选项。播放头显示实际画面，叠化处采用较晚开始的镜头。
    const index = windowRange?.index ?? Math.max(0, blocks.findLastIndex(block => block.frameStart <= ms + .001));
    if (index !== select.selectedIndex) {
      select.selectedIndex = index;
      select.dispatchEvent(new Event('input'));
    }
    const actual = windowRange ? Math.max(0,blocks.findLastIndex(block=>block.frameStart<=ms+.001)) : index;
    if (activeIndex !== actual) {
      const { shot, start, end } = blocks[actual];
      if (segments[activeIndex]) segments[activeIndex].removeAttribute('aria-current');
      segments[actual]?.setAttribute('aria-current','true');
      title.textContent = `第 ${shot.seq} 镜${shot.summary?' · '+shot.summary:''}`;
      title.title = title.textContent;
      bounds.textContent = cueTime(start)+' – '+cueTime(end);
      source.dataset.jumpShot = shot.shot_id;
      source.textContent = shot.video?.job_id ? `源片 #${shot.video.job_id}` : '镜头工作台';
      source.title = `打开第 ${shot.seq} 镜${shot.video?.job_id ? '的原始文件' : '工作台'}`;
      for (const b of skip) b.disabled = !blocks[actual+Number(b.dataset.fpSkip)];
      activeIndex = actual;
    }
    const duration = length();
    if (playableIndex!==duration) {
      playableIndex=duration;
      seek.disabled=play.disabled=!duration;
      seek.max=Math.max(1,Math.round(duration*1000));
      // 跨秒短镜仍按真实时间定位，极密处只保留每个像素附近的首个标记。
      let last=-2;
      marks.innerHTML=blocks.flatMap(({start})=>{
        const pos = Math.round(start/Number(seek.max)*1000);
        if (!pos || pos>=1000 || pos-last<2) return [];
        last=pos;
        return [`<i style="left:${pos/10}%"></i>`];
      }).join('');
    }
    play.textContent=video.paused?'播放':'暂停';
    seek.value=Math.round(ms);
    seek.setAttribute('aria-valuetext', cueTime(ms));
    clock.textContent=cueTime(ms)+' / '+cueTime(duration*1000);
    if (fps>0) {
      const idx=frame(), count=frames();
      q('[data-fp-fps]').textContent=count ? `${fps} fps · ${idx+1} / ${count} 帧` : '';
      for (const b of step) b.disabled=!count || (Number(b.dataset.fpFrame)<0 ? idx<=0 : idx>=count-1);
    }
  }
  function locate(time) {
    release();
    video.pause();
    seekMedia(video,time,signal);
    update();
  }
  play.onclick=()=>{
    if (!video.paused) return video.pause();
    release();
    if (!video.dispatchEvent(new Event('fp-play', {cancelable:true}))) return;
    video.play().catch(()=>{if (!signal.aborted) message.textContent='无法播放，请核对媒体后重试。';});
  };
  seek.oninput=()=>locate(Number(seek.value)/1000);
  for (const b of step) b.onclick=()=>{
    const index=frame()+Number(b.dataset.fpFrame);
    if (index>=0 && index<frames()) locate(index===0 ? 0 : (index+.5)/fps);
  };
  for (const b of skip) b.onclick=()=>{
    const target=blocks[activeIndex+Number(b.dataset.fpSkip)];
    if (target) locate(target.start/1000);
  };
  const failed = q('[data-fp-error]');
  const mediaError=()=>{ failed.hidden=false; play.disabled=true; };
  video.addEventListener('error',mediaError,{signal});
  video.addEventListener('loadedmetadata',()=>{failed.hidden=true;},{signal});
  q('[data-fp-retry]').onclick=()=>{
    const previous=video.currentTime;
    release();
    failed.hidden=true;
    video.load();
    seekMedia(video,previous,signal);
  };
  for (const event of ['loadedmetadata','durationchange','play','pause','seeked','timeupdate'])
    video.addEventListener(event, update, { signal });
  // 说明行在窄屏会换行，播放头只盖住轨道，不穿过标题。
  const resize = () => {
    left=lane.offsetLeft;
    width=lane.offsetWidth;
    playhead.style.top=`${lane.offsetTop-2}px`;
    update();
  };
  const monitor = new ResizeObserver(() => {
    if (playhead.isConnected) resize();
    else monitor.disconnect();
  });
  monitor.observe(lane);
  monitor.observe(playhead.parentElement);
  signal.addEventListener('abort', () => monitor.disconnect(), { once: true });
  resize();
  if (video.error) mediaError();

  select.onchange = () => {
    if (blocks[select.selectedIndex]) locate(blocks[select.selectedIndex].start / 1000);
  };
  host.addEventListener('click',event=>{
    const btn=event.target.closest('[data-fp-locate]');
    if (!btn) return;
    const item = blocks.find(b=>b.shot.shot_id===Number(btn.dataset.fpLocate));
    if (item) {
      locate(item.start/1000);
      video.scrollIntoView({block:'nearest'});
    }
  },{signal});
  host.querySelectorAll('[data-render-shot]').forEach(button => {
    button.onclick = () => {
      const index = blocks.findIndex(item => item.shot.seq === Number(button.dataset.renderShot));
      if (index < 0) return;
      select.selectedIndex = index;
      select.dispatchEvent(new Event('change'));
    };
  });
  const playWindow = context => {
    const part = shotWindow(blocks, select.selectedIndex, context);
    if (!part.length) return;
    const from = part[0], to = part.at(-1);
    windowRange = { index: select.selectedIndex, start: from.start, end: to.end };
    message.textContent = `第 ${from.shot.seq}${from === to ? '' : '–' + to.shot.seq} 镜 · ${from.start / 1000}–${to.end / 1000}s`;
    controls.play(video, from.start / 1000, to.end / 1000);
  };
  q('[data-cp-one]').onclick = () => playWindow(false);
  q('[data-cp-neighbors]').onclick = () => playWindow(true);
  const replay = q('[data-cp-replay]');
  bindRangeMark(q('[data-cp-mark]'), q('[data-cp-range]'), video, (start, end) => {
    replay.hidden = false;
    replay.textContent = `重播 ${start}–${end}s`;
    replay.onclick = () => {
      release();
      controls.play(video, Number(start), Number(end));
    };
    return true;
  });
  host.querySelectorAll('[data-seek-ms]').forEach(button => button.addEventListener('click', () => {
    release();
    controls.play(video, Number(button.dataset.seekMs) / 1000);
  }));
}

// 交接冻结时间线原件。工作台会复核来源作业、版本、件号和文件是否一致。
export function bindSourceShots(host, d, signal) {
  if (!d.timeline?.shots?.length) return;
  const blocks = previewBlocks(d);
  const player = host.querySelector('.cp-video');
  for (const button of host.querySelectorAll('[data-jump-shot]')) {
    button.addEventListener('click', () => {
      if (!button.isConnected || signal.aborted) return;
      const shotId = Number(button.dataset.jumpShot);
      const block = blocks.find(b => b.shot.shot_id === shotId);
      if (!block) return;
      const { shot, start, end, frameStart } = block;
      const source = shot.video?.job_id ? shot.video : null;
      const head = (player?.currentTime || 0) * 1000;
      const inside = head >= frameStart-.001 && (head < end || block === blocks.at(-1));
      const offset = inside ? Math.max(0,Math.min(head,end)-frameStart) : 0;
      player?.pause();
      gotoEntry({
        module:'shot', focus:source ? 'review' : undefined, project_id:d.project_id, episode_id:d.episode_id,
        shot_id:shotId, job_id:source?.job_id, sourceMedia:source,
        reviewReturn:{origin:'film-export', projectId:d.project_id, episodeId:d.episode_id, compositionId:d.id,
          jobId:d.job_id, version:d.version, sha256:d.sha256, time:(inside ? head : start) / 1000, shot:shotId,
          sourceJobId:source?.job_id, sourceTime:(Number(shot.trim_in_ms || 0) + offset) / 1000}
      });
    }, {signal});
  }
}
