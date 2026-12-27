import { localPosition } from './preparation.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { isCompositionReview } from '../composition-review.js';
import { mediaFiles, reviewMediaIndex } from '../review-media.js';
import { escapeHtml as esc } from '../util.js';
import { linkMedia } from '../ui/media-link.js';
import { episodePosition } from '../ui/shot-time.js';
import { cueTime } from '../ui/review-cues.js';
import { releaseMedia } from '../video-frames.js';

function sameScope(a,b) {
  if (a.project_id !== b.project_id || a.episode_id !== b.episode_id || a.capability !== b.capability || !b.reviewable) return false;
  if (a.job_id === b.job_id) return true;
  if (!a.episode_id) return false;
  return a.shot_id ? a.shot_id === b.shot_id : isCompositionReview(a) && isCompositionReview(b);
}
function choices(target, queue) {
  return queue.filter(job=>sameScope(target,job)).flatMap(job=>
    mediaFiles(job).filter(f=>f.available && (job.job_id !== target.job_id || f.index !== reviewMediaIndex(target)))
      .map(f=>({job,index:f.index,file:f.name,key:job.job_id + '.' + f.index})));
}
const name = (job,index) => `#${job.job_id} · 第 ${index+1} 件`;

function approved({job,index}) {
  return job.whole_approved || job.signatures?.some(s=>s.current && s.decision==='approved' && s.anchor==='artifact:'+index);
}

function quickCompare(target, options) {
  const original = options.find(c=>c.job.job_id===target.rework_of_job_id && c.index===reviewMediaIndex(c.job));
  const signed = options.find(approved);
  const choice = original || signed || options.find(c=>c.job.job_id===target.job_id) || options[0];
  if (!choice) return '';
  const label = original ? '返工原版' : signed ? '通过版' : choice.job.job_id===target.job_id ? '同批' : '版本';
  return `<button type="button" class="btn sm" data-rv-quick="${choice.key}"
    title="对照${label} · ${name(choice.job,choice.index)} · ${esc(choice.file)}">对照${label} #${choice.job.job_id}</button>`;
}

export function sourceTools(target, queue) {
  const options = choices(target, queue);
  const video = target.capability === 'video';
  const audio = video && target.shot_id && target.episode_id && store.can('audio:read');
  const mix = audio && store.can('doc:read') && store.can('job:read');
  return `<div class="rv-tools rv-versions" data-fluid-picks>
    <strong>A · ${name(target,reviewMediaIndex(target))}</strong>
    ${quickCompare(target,options)}
    ${options.length ? `<select data-rv-compare class="ctl" aria-label="选择只读对照版本 B">
      <option value="">对照版本 B · ${options.length} 件</option>
      ${options.map(c=>`<option value="${c.key}">${name(c.job,c.index)}${approved(c)?' · 已通过':''} · ${esc(c.file)} · ${esc(c.job.model_code)} ${esc((c.job.finished_at || '').slice(5,16))}</option>`).join('')}
    </select>` : '<span class="hint">暂无其他可对照版本</span>'}
    ${mix ? '<button class="btn sm" data-rv-mix>试听工作混音</button>' : ''}
    ${audio ? '<button class="btn sm ghost" data-rv-audio>音频中心 →</button>' : ''}
  </div>
  <div class="rv-tools rv-monitor" hidden>
    <strong data-rv-source></strong>
    <button type="button" class="btn xs" data-rv-split aria-pressed="false">滑动对比</button>
    ${video ? `<button class="btn xs" data-rv-hear="a">听 A 原声</button>
      <button class="btn xs" data-rv-hear="b">听 B 原声</button>
      <button class="btn xs" data-rv-hear="mute">静音</button>` : ''}
    <button class="btn xs" data-rv-close>退出对照</button>
  </div>`;
}

// 从真实工作版的有效剪点换算到全集混音。成片一律审文件自身的声音。
function slice(desk, target, now) {
  const shot = desk.shots.find(s=>s.shot_id===target.shot_id);
  const choice={jobId:target.job_id,index:reviewMediaIndex(target),version:target.base_version};
  if (episodePosition(shot,choice,shot?.trim_in_ms)==null)
    throw Error('A 与音频中心的工作版不一致，请先核对选片。当前仍听文件原声。');
  const start = Math.max(now,shot.trim_in_ms);
  const end = Math.min(start + 12000,shot.trim_in_ms + shot.duration_ms);
  const at = episodePosition(shot,choice,start);
  if (at==null || start >= end) throw Error('当前位置已越过本镜剪点，请向前定位后再试听。');
  if (!desk.tracks.some(t=>t.enabled && t.duration_ms && !t.error && t.start_ms < at + end - start && t.start_ms+t.duration_ms>at))
    throw Error('此段没有可试听的独立音轨，请先在音频中心选入素材。');
  return {start,end,at,revision:desk.revision};
}

export function bindReviewSources(host, target, queue, {signal, message, reset, progress}) {
  const q = sel=>host.querySelector(sel);
  const primary = q('[data-issue-screen] video,[data-issue-screen] img');
  const screen = q('[data-rv-screen]');
  const other = q('[data-rv-other]');
  const monitor = q('.rv-monitor');
  const picker = q('[data-rv-compare]');
  const quick = q('[data-rv-quick]');
  const split = q('[data-rv-split]');
  const wipe = q('[data-rv-wipe]');
  const slider = wipe.querySelector('input');
  const divider = q('[data-rv-divider]');
  const aMeta = q('[data-rv-a-meta]'), bMeta = q('[data-rv-b-meta]');
  const retry = q('.rv-retry');
  const versions = q('.rv-versions');
  const video = target.capability==='video';
  const mixButton = q('[data-rv-mix]');
  const listens = [...host.querySelectorAll('[data-rv-hear]')];
  const options = choices(target,queue);
  let secondary, link, url, mix, mode, ticket = 0, controls;
  const active = id => id===ticket && !signal.aborted && host.isConnected && store.currentId===target.project_id;
  function showWipe(enabled) {
    if (video && enabled && wipe.hidden) {
      controls = primary.controls;
      primary.controls = false;
    } else if (video && !enabled && !wipe.hidden) primary.controls = controls;
    wipe.hidden = !enabled;
    split.setAttribute('aria-pressed',String(enabled));
    split.textContent = enabled ? '恢复并排' : '滑动对比';
    screen.classList.toggle('rv-wipe',enabled);
    if (enabled) slider.oninput();
  }
  slider.oninput = ()=>{
    screen.style.setProperty('--rv-divider',slider.value+'%');
    slider.setAttribute('aria-valuetext',`A ${slider.value}% · B ${100-Number(slider.value)}%`);
  };
  divider.onpointerdown = e=>{
    if (e.isPrimary && !e.button) divider.setPointerCapture(e.pointerId);
  };
  divider.onpointermove = e=>{
    if (!divider.hasPointerCapture(e.pointerId)) return;
    const box = screen.getBoundingClientRect();
    slider.value = String(Math.round(100*(e.clientX-box.left)/box.width));
    slider.oninput();
  };
  split.onclick = ()=>showWipe(wipe.hidden);
  function dimensions(media) {
    if (video && media.videoWidth && Number.isFinite(media.duration)) return media.videoWidth+' × '+media.videoHeight+' · '+cueTime(Math.floor(media.duration*1000));
    if (!video && media.naturalWidth) return media.naturalWidth+' × '+media.naturalHeight;
    return '加载中…';
  }
  function metadata() {
    aMeta.textContent = 'A · 审核  '+dimensions(primary);
    if (!secondary || mix) return;
    bMeta.textContent = 'B · 只读  '+dimensions(secondary);
    rangeCheck();
  }
  function rangeCheck() {
    if (!video || !secondary || mix) return;
    const ended = primary.currentTime>=secondary.duration && secondary.duration<primary.duration;
    screen.classList.toggle('rv-short',ended);
    bMeta.classList.toggle('rv-ended',ended);
  }
  const ready = video ? 'loadedmetadata' : 'load';
  primary.addEventListener(ready,()=>{
    retry.hidden = true;
    versions.hidden = false;
    metadata();
  },{signal});
  if (video) for (const event of ['timeupdate','seeking','seeked']) primary.addEventListener(event,rangeCheck,{signal});
  metadata();
  function hear(value) {
    mode = value;
    link?.hear(value);
    message('');
    for (const b of listens) b.setAttribute('aria-pressed',String(b.dataset.rvHear===value));
  }
  function close(clear = true) {
    ticket++;
    reset();
    link?.dispose();
    if (video) primary.pause();
    if (secondary) releaseMedia(secondary);
    if (url) URL.revokeObjectURL(url);
    link = secondary = url = mix = mode = null;
    monitor.hidden = other.hidden = true;
    showWipe(false);
    screen.classList.remove('rv-pair','rv-short');
    bMeta.textContent = '';
    bMeta.classList.remove('rv-ended');
    if (quick) quick.hidden = false;
    other.replaceChildren();
    if (mixButton) mixButton.disabled = false;
    if (clear && picker) {
      picker.value = '';
      picker.dispatchEvent(new Event('input'));
    }
    message('');
    progress?.();
  }
  function fail(id,text) {
    if (!active(id)) return;
    close();
    message(text);
  }
  function connect(id, label, src) {
    split.hidden = !!mix;
    if (quick) quick.hidden = picker.value===quick.dataset.rvQuick;
    q('[data-rv-source]').textContent = label;
    monitor.hidden = false;
    q('[data-rv-close]').textContent = mix ? '结束试听' : '退出对照';
    secondary = document.createElement(mix ? 'audio' : video ? 'video' : 'img');
    other.replaceChildren(secondary);
    other.hidden = !!mix;
    screen.classList.toggle('rv-pair',!mix);
    if (!mix) {
      metadata();
      secondary.addEventListener(ready,()=>{if (active(id)) metadata();},{once:true});
    }
    secondary.addEventListener('error',()=>fail(id,'对照媒体无法读取，请重新选取。'),{once:true});
    if (video) {
      secondary.playsInline = true;
      secondary.preload = 'auto';
      q('[data-rv-hear=b]').textContent = mix ? '听工作混音' : '听 B 原声';
      link = linkMedia(primary,secondary, { signal, offset:mix ? -mix.start/1000 : 0,
        until:mix ? mix.end/1000 : Infinity, onError:text=>fail(id,text) });
      hear(mix ? 'b' : 'a');
    } else secondary.alt='对照图 B';
    secondary.src = src;
    if (mix) secondary.load();
    progress?.();
    message(mix ? '点击联播试听独立音轨，文件原声与签字对象保持不变。' :
      (video ? '联播到较短一版结束。批注与签字只作用于 A。' : '批注与签字只作用于 A。'));
  }
  if (quick) quick.onclick = ()=>{
    picker.value = quick.dataset.rvQuick;
    picker.dispatchEvent(new Event('input'));
    picker.dispatchEvent(new Event('change',{bubbles:true}));
  };
  function loadError() {
    close();
    aMeta.textContent='A · 加载失败';
    versions.hidden=true;
    retry.hidden=false;
  }
  primary.addEventListener('error',loadError,{signal});
  if (primary.error || (!video && primary.complete && !primary.naturalWidth)) {
    queueMicrotask(()=>{ if (!signal.aborted) loadError(); });
  }
  async function verify(job,index) {
    const check = await api.jobReview(job.job_id,{signal});
    if (check.job_id !== job.job_id || !job.base_version || check.base_version !== job.base_version || !sameScope(target,check)
      || !mediaFiles(check).some(f=>f.index===index && f.available)) throw Error('文件已变化，请刷新后重选。');
    return api.jobArtifactUrl(job.job_id,index);
  }
  const reload = q('[data-rv-retry]');
  reload.onclick = async ()=>{
    const id = ++ticket;
    reload.disabled=true;
    message('正在核对审核文件…');
    try {
      const src = await verify(target,reviewMediaIndex(target));
      if (!active(id)) return;
      retry.hidden=true;
      aMeta.textContent='A · 重新加载中…';
      message('');
      primary.src=src;
      if (video) primary.load();
    } catch(e) {
      if (active(id)) message(e.message);
    } finally {
      reload.disabled=false;
    }
  };
  if (picker) picker.onchange = async () => {
    const choice = options.find(c=>c.key===picker.value);
    close(false);
    if (!choice) return;
    const id=ticket;
    message('正在核对对照版本…');
    try {
      const {job,index} = choice;
      const src = await verify(job,index);
      if (!active(id)) return;
      connect(id,'B · '+name(job,index),src);
    } catch(e) { fail(id,e.message); }
  };
  if (mixButton) mixButton.onclick = async () => {
    close();
    const id=ticket, now=Math.round(primary.currentTime*1000);
    mixButton.disabled=true;
    message('正在核对工作版与剪点…');
    try {
      const plan=await api.audioDesk(target.project_id,target.episode_id,signal);
      if (!active(id)) return;
      const part=slice(plan,target,now);
      const blob=await api.audition(target.project_id,target.episode_id,{start_ms:part.at,revision:part.revision},signal);
      if (!active(id)) return;
      mixButton.disabled=false;
      mix=part;
      url=URL.createObjectURL(blob);
      primary.pause();
      primary.currentTime=part.start/1000;
      connect(id,`工作混音 ${part.revision.slice(0,8)} · ${cueTime(part.start)} – ${cueTime(part.end)}`,url);
    } catch(e) { fail(id,e.message); }
  };
  q('[data-rv-audio]')?.addEventListener('click',()=>{
    primary.pause();
    const context={jobId:target.job_id,projectId:target.project_id,episode:target.episode_id,shot:target.shot_id,
      artifactChoice:{jobId:target.job_id,version:target.base_version,index:reviewMediaIndex(target),time:primary.currentTime}};
    gotoEntry({module:'audio',sub:0,project_id:target.project_id,episode_id:target.episode_id,shot_id:target.shot_id,
      onEnter:()=>{localPosition('audio').review=context;}});
  });
  q('[data-rv-close]').onclick=()=>close();
  for (const b of listens) b.onclick=()=>hear(b.dataset.rvHear);
  signal.addEventListener('abort',()=>{close();releaseMedia(primary);},{once:true});
  return {
    toggle:()=>link ? link.play() : primary.paused ? primary.play().catch(()=>message('请点击视频上的播放按钮。')) : primary.pause(),
    linked:()=>!!link,
    annotation(subject,start,end) {
      if (!secondary && (mixButton?.disabled || picker?.value)) {
        if (['sync','sound'].includes(subject)) throw Error('请等待试听来源就绪。');
        close();
      }
      if (primary.muted && mode!=='b' && ['sound','sync'].includes(subject))
        throw Error('请先开启 A 原声或试听工作混音。');
      if (!['sync','sound'].includes(subject)) return null;
      if (mode==='mute' || (mode==='b' && !mix)) throw Error('请先听 A 原声或工作混音，再为 A 添加声音批注。');
      if (!mix || mode!=='b') return null;
      if (start<mix.start || start>=mix.end || end>mix.end) throw Error('请在本次工作混音试听范围内标注。');
      return mix.revision;
    },
    canReplay(item) {
      return !item.mix_revision || (item.mix_revision===mix?.revision &&
        item.start_ms>=mix.start && item.start_ms<mix.end && item.end_ms<=mix.end);
    },
    locate(item) {
      if (!item) return;
      showWipe(false);
      if (secondary && !mix && !item.mix_revision) {
        hear('a');
        return;
      }
      if (item.mix_revision && item.mix_revision===mix?.revision && item.start_ms>=mix.start && item.start_ms<mix.end) hear('b');
      else {
        close();
        if (item.mix_revision) message('此批注依据工作混音 '+item.mix_revision.slice(0,8)+'。当前为文件原声，可重新试听并核对版本。');
      }
    }
  };
}
