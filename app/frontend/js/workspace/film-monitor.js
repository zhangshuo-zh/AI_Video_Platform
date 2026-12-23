import { api } from '../api.js';
import { linkMedia } from '../ui/media-link.js';
import { episodePosition } from '../ui/shot-time.js';
import { textAt } from '../ui/timed-text.js';
import { bindPlayback,seekMedia } from '../media-playback.js';
import { releaseMedia } from '../video-frames.js';
import { cueTime } from '../ui/review-cues.js';

export function filmMonitor(host, {pid,eid,desk,shot,signal,note,cues,trim,dirty,start}) {
  const controller = new AbortController();
  const own = controller.signal;
  const b = shot.binding;
  const choice = b && {jobId:b.job_id,index:b.index,version:b.version};
  const find = sel => host.querySelector(sel);
  host.innerHTML = `<div class="film-line"><strong>第 ${shot.seq} 镜 · ${b?'源片':'待补片'}</strong>
    <span data-readout></span></div>
    <div class="film-screen">${b?'<video controls playsinline preload="auto" aria-label="当前镜头"></video>':'<span>暂无可预览视频</span>'}
      <div data-sub-preview></div></div>
    <div class="film-line"><button class="btn sm" data-preview ${b?'':'disabled'}>试播剪辑段</button>
      <button class="btn sm" data-listen ${b?'':'disabled'}>准备同步试听</button>
      <button class="btn sm" data-original hidden>切回原声</button><small data-audible>源片原声</small></div>`;
  let ms = start, link, url, audio, request;
  const video = find('video'), listen = find('[data-listen]'), original = find('[data-original]');
  const player = bindPlayback([video],own,note);
  function reset() {
    request?.abort();
    link?.dispose();
    if (audio) releaseMedia(audio);
    if (url) URL.revokeObjectURL(url);
    link = url = audio = request = null;
    original.hidden = true;
    listen.disabled = !b;
    listen.textContent = '准备同步试听';
    find('[data-audible]').textContent = '源片原声';
  }
  function destroy() {
    signal.removeEventListener('abort', destroy);
    reset();
    controller.abort();
    if (video) releaseMedia(video);
  }
  signal.addEventListener('abort',destroy,{once:true});
  const fileMs = () => Math.round((video?.currentTime || 0)*1000);
  function position() {
    if (video?.readyState) ms = episodePosition(shot,choice,fileMs());
    return ms;
  }
  function draw() {
    const t = position();
    find('[data-readout]').textContent = t==null?'剪辑段外 · 原片 '+cueTime(fileMs()):'全集 '+cueTime(t);
    find('[data-sub-preview]').textContent = textAt(cues(),t);
    const bar = host.closest('[data-film]').querySelector('[data-pointer]');
    if (bar) {
      bar.hidden = t==null;
      bar.style.left = Math.min(100,100*t/desk.total_ms)+'%';
    }
  }
  if (video) {
    video.src = api.jobArtifactUrl(b.job_id,b.index);
    video.onerror = () => note('视频读取失败，请去镜头工作台核对版本。');
    seekMedia(video,(start-shot.start_ms+shot.trim_in_ms)/1000,own);
    for (const ev of ['timeupdate','seeked','loadeddata']) video.addEventListener(ev,draw,{signal:own});
    find('[data-preview]').onclick = () => {
      const [first,last] = trim();
      if (!(first>=0 && last-first>=100 && last<=shot.raw_duration_ms)) return note('剪辑段至少需要 100 ms，且不能超出原片。');
      reset();
      player.play(video,first/1000,last/1000);
    };
    original.onclick = () => { reset(); note('已切回源片原声。'); };
    listen.onclick = async () => {
      if (dirty()) return note('请先保存或还原本次修改，再同步试听。');
      if (link) { link.play(); return; }
      video.pause();
      player.clear();
      const t = position();
      if (t==null) return note('请将播放头移到剪辑段内。');
      listen.disabled = true;
      listen.textContent = '准备中…';
      request = new AbortController();
      const pending = request.signal;
      try {
        const blob = await api.audition(pid,eid,{start_ms:t,revision:desk.revision},pending);
        if (pending.aborted) return;
        url = URL.createObjectURL(blob);
        audio = new Audio(url);
        const offset = (shot.start_ms-shot.trim_in_ms-t)/1000;
        link = linkMedia(video,audio,{offset,until:(shot.trim_in_ms+shot.duration_ms)/1000,signal:own,onError:note});
        link.hear('b');
        original.hidden = false;
        listen.disabled = false;
        listen.textContent = '试听 / 暂停';
        find('[data-audible]').textContent = '独立音轨 · 最长 12 秒';
        note('已准备好，请点「试听 / 暂停」。不含原声与合成时附加的拟音。');
      } catch (err) {
        if (!pending.aborted) { reset(); note(err.message); }
      }
    };
  }
  draw();
  return {destroy,draw,fileMs,position,reset,pause:()=>video?.pause()};
}
