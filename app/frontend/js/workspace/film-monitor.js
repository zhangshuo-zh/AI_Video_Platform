import { api } from '../api.js';
import { linkMedia } from '../ui/media-link.js';
import { episodePosition } from '../ui/shot-time.js';
import { textAt } from '../ui/timed-text.js';
import { bindPlayback,seekMedia } from '../media-playback.js';
import { releaseMedia } from '../video-frames.js';
import { cueTime } from '../ui/review-cues.js';

export function monitorResume(desk, shot, state) {
  const origin = state.audioReturn;
  delete state.audioReturn;
  if (!origin || origin.shotId !== shot.shot_id) return;
  const ms = episodePosition(shot, origin, origin.fileMs);
  if (ms != null && ms >= 0 && ms < desk.total_ms) return ms;
}

export function filmMonitor(host, {pid,eid,desk,shot,signal,note,cues,trim,dirty,start}) {
  const controller = new AbortController();
  const own = controller.signal;
  const b = shot.binding;
  const choice = b && {jobId:b.job_id,index:b.index,version:b.version};
  const find = sel => host.querySelector(sel);
  const end = shot.start_ms + shot.duration_ms;
  host.innerHTML = `<div class="film-line film-clocks"><strong>第 ${shot.seq} 镜 · ${b?'源片':'待补片'}</strong>
    <span data-file-clock></span><span data-readout></span></div>
    <div class="film-screen">${b?'<video controls playsinline preload="auto" aria-label="当前镜头"></video>':'<span>暂无可预览视频</span>'}
      <div data-sub-preview></div></div>
    <div class="film-line film-audition">
      <button class="btn sm" data-preview ${b?'':'disabled'}>试播剪辑段</button>
      <button class="btn sm" data-listen ${b?'':'disabled'}>准备同步试听</button>
      <button class="btn sm" data-original hidden>切回原声</button>
      <button class="btn sm" data-reload-film hidden>重载视频</button>
      <small data-audible role="status">${b?'源片原声':'缺少画面'}</small></div>`;
  let ms = start, link, url, audio, request, loadedFrom, limit;
  const video = find('video'), listen = find('[data-listen]'), original = find('[data-original]');
  const preview = find('[data-preview]'), reload = find('[data-reload-film]');
  const player = bindPlayback([video],own,note);
  const caption = find('[data-sub-preview]'), readout = find('[data-readout]');
  const source = find('[data-file-clock]'), audible = find('[data-audible]');
  const fileMs = () => Math.round((video?.currentTime || 0)*1000);
  function position() {
    if (video?.readyState) ms = episodePosition(shot,choice,fileMs());
    return ms;
  }
  function audioCursor() {
    return {pid,eid,shotId:shot.shot_id,...choice,time:position(),fileMs:fileMs()};
  }
  function reset() {
    request?.abort();
    link?.dispose();
    if (audio) releaseMedia(audio);
    if (url) URL.revokeObjectURL(url);
    link = url = audio = request = null;
    original.hidden = true;
    listen.disabled = !b || !reload.hidden;
    listen.removeAttribute('aria-busy');
    listen.textContent = '准备同步试听';
    audible.textContent = b ? '源片原声' : '缺少画面';
  }
  let frame;
  function destroy() {
    signal.removeEventListener('abort', destroy);
    controller.abort();
    cancelAnimationFrame(frame);
    reset();
    if (video) releaseMedia(video);
  }
  signal.addEventListener('abort',destroy,{once:true});
  // 字幕可能有重叠，逐帧更新时码时仅在穿过字幕边界后重新查找。
  let from, until;
  function draw(refresh = true) {
    const t = position();
    readout.textContent = t==null ? '剪辑段外' : '全集 '+cueTime(t);
    if (video) source.textContent='原片 '+cueTime(fileMs());
    if (refresh || t == null || from == null || t < from || t >= until) {
      const lines = cues();
      const title = textAt(lines,t);
      if (caption.textContent!==title) caption.textContent=title;
      from=t;
      until=Infinity;
      for (const line of lines) {
        if (line.start_ms>t && line.start_ms<until) until=line.start_ms;
        if (line.end_ms>t && line.end_ms<until) until=line.end_ms;
      }
    }
    const bar = host.closest('[data-film]')?.querySelector('[data-pointer]');
    if (bar) {
      bar.hidden = t==null;
      bar.style.left = Math.min(100,100*t/desk.total_ms)+'%';
    }
  }
  function step() {
    cancelAnimationFrame(frame);
    if (own.aborted || video.paused) return;
    draw(false);
    frame=requestAnimationFrame(step);
  }
  function seek(t) {
    if (!video || own.aborted || !Number.isFinite(t) || t<shot.start_ms || t>=end) return false;
    video.pause();
    player.clear();
    if (request && (!link || t<loadedFrom || t>=limit)) reset();
    ms = t;
    seekMedia(video,(t-shot.start_ms+shot.trim_in_ms)/1000,own);
    draw();
    return true;
  }
  function auditionFailed(message) {
    reset();
    audible.textContent = '试听失败，可重试';
    note(message);
  }
  function interval() {
    limit = Math.min(end, loadedFrom + (Number.isFinite(audio.duration) ? Math.round(audio.duration*1000) : 12000));
    audible.textContent = '独立音轨 '+cueTime(loadedFrom)+' – '+cueTime(limit);
  }
  if (video) {
    video.src = api.jobArtifactUrl(b.job_id,b.index);
    seek(start);
    video.addEventListener('error', () => {
      reset();
      reload.hidden=false;
      preview.disabled=listen.disabled=true;
      audible.textContent='画面读取失败';
      note('视频读取失败，请重载或去镜头工作台核对版本。');
    }, {signal:own});
    reload.onclick=()=>{
      reload.hidden=true;
      preview.disabled=listen.disabled=false;
      video.load();
      seek(shot.start_ms);
    };
    video.addEventListener('playing', step, {signal:own});
    for (const ev of ['timeupdate','seeked','loadeddata']) video.addEventListener(ev,()=>draw(false),{signal:own});
    video.addEventListener('seeking',()=>{
      if (!request) return;
      const t = position();
      if (t==null || t<loadedFrom || t>=limit || (!link && t!==loadedFrom)) {
        reset();
        note('播放位置已变化，已切回原声。可从新位置准备试听。');
      }
    },{signal:own});
    preview.onclick = () => {
      const [first,last] = trim();
      if (!(first>=0 && last-first>=100 && last<=shot.raw_duration_ms)) return note('剪辑段至少需要 100 ms，且不能超出原片。');
      reset();
      player.play(video,first/1000,last/1000);
    };
    original.onclick = () => { reset(); note('已切回源片原声。'); };
    listen.onclick = async () => {
      if (dirty()) return note('请先保存或还原本次修改，再同步试听。');
      if (link) { link.play(); return; }
      if (!video.readyState) return note('请等待画面加载完成。');
      video.pause();
      player.clear();
      const t = position();
      if (t==null) return note('请将播放头移到剪辑段内。');
      loadedFrom = t;
      limit = Math.min(end,t+12000);
      listen.disabled = true;
      listen.setAttribute('aria-busy','true');
      listen.textContent = '准备中…';
      request = new AbortController();
      const pending = request.signal;
      try {
        const blob = await api.audition(pid,eid,{start_ms:t,revision:desk.revision},pending);
        if (pending.aborted) return;
        if (dirty() || position()!==t || !video.paused) {
          reset();
          return note('播放位置或编辑内容已变化，请重新准备试听。');
        }
        url = URL.createObjectURL(blob);
        audio = new Audio(url);
        const offset = (shot.start_ms-shot.trim_in_ms-t)/1000;
        // 只有本次请求仍有效时才能接入声音，旧响应不能改变新镜的监听源。
        link = linkMedia(video,audio,{offset,until:(shot.trim_in_ms+shot.duration_ms)/1000,signal:own,
          onError:message=>{if (!pending.aborted) auditionFailed(message);}});
        link.hear('b');
        audio.addEventListener('loadedmetadata',interval,{once:true,signal:pending});
        original.hidden = false;
        listen.disabled = false;
        listen.removeAttribute('aria-busy');
        listen.textContent = '试听 / 暂停';
        interval();
        note('已准备好，请点「试听 / 暂停」。不含原声与合成时附加的拟音。');
      } catch (err) {
        if (!pending.aborted) auditionFailed(err.message);
      }
    };
  }
  draw();
  return {destroy,draw,fileMs,position,reset,seek,audioCursor,pause:()=>video?.pause()};
}
