import { store } from '../store.js';
import { seekMedia } from '../media-playback.js';
import { videoArtifactIndex } from '../review-media.js';
import { lastSeat, shelf } from './memory.js';
import { isTyping, moveFrame } from './room.js';
import { candidates, openWall } from './wall.js';

let reloadUsed = false;
export function reloadSeat(d) {
  if (reloadUsed || performance.getEntriesByType('navigation')[0]?.type !== 'reload') return null;
  reloadUsed = true;
  const uid = store.user.id;
  const tab = shelf('reload',[uid],{tab:true}).read();
  if (tab?.pid !== d.project_id || tab.eid !== d.episode_id || tab.id !== d.shot_id ||
      !store.can('job:read') || !tab.choice?.version || !Number.isFinite(tab.time)) return null;
  // 生成队列也能送来关键帧。恢复时只用编号，让工作台用最新清单重新核对文件。
  if (tab.queue && tab.panel === 'review') {
    const { jobId, index, version } = tab.choice;
    if (!Number.isSafeInteger(jobId) || jobId <= 0 || !Number.isSafeInteger(index) || index < 0 || typeof version !== 'string') return null;
    const media = { job_id:jobId, artifact_index:index, artifact_version:version };
    return { shotId:tab.id, focus:'review', pendingFocus:true, jobId, sourceMedia:media,
      generationOrigin:{ projectId:tab.pid, episodeId:tab.eid, shotId:tab.id, jobId, media, time:tab.time } };
  }
  const job = tab.panel === 'review' ? d.videos.jobs.find(j => j.job_id === tab.choice.jobId) : d.preview.formal_video;
  if (!job || job.job_id !== tab.choice.jobId || job.artifact_version !== tab.choice.version ||
      !candidates(d).some(c => c.choice.jobId === job.job_id && c.choice.index === tab.choice.index)) return null;
  return {shotId:d.shot_id,seat:tab,focus:tab.panel,jobId:tab.panel === 'review' ? tab.choice.jobId : null,
    artifactChoice:tab.panel === 'review' ? tab.choice : null};
}

export function resumeShot(uid, pid, eid) {
  const item = lastSeat(uid, pid, eid).read();
  if (!Number.isSafeInteger(item?.id) || item.id <= 0) return null;
  const review = item.panel === 'review';
  return { module:'shot', project_id:pid, episode_id:eid, shot_id:item.id,
    job_id:review ? item.choice?.jobId : null, focus:review ? 'review' : 'preview',
    seat:item };
}

export function bindScreening(page, d, target, entry, signal, { choose, busy, toast, current }) {
  const q = s => page.querySelector(s);
  const uid = store.user.id;
  const box = lastSeat(uid, d.project_id, d.episode_id);
  const tab = shelf('reload',[uid],{tab:true});
  const modes = shelf('screen', [uid, d.project_id, d.episode_id], {tab:true});
  const clips = candidates(d);
  const panel = () => q('#sw-panel-review').hidden ? 'preview' : 'review';
  function source() {
    const review = panel() === 'review';
    const v = q(review ? '#sw-review-target video' : '#sw-stage-player');
    const j = review ? target : d.preview.formal_video;
    const index = videoArtifactIndex(j);
    const choice = v && index >= 0 && j?.artifact_version ?
      { jobId:j.job_id, index, version:j.base_version || j.artifact_version } : null;
    return { v, choice };
  }
  const valid = () => current() && store.user?.id === uid;
  const prior = entry?.seat;
  let pendingSeek = null;
  let last = 0;
  function record(event) {
    if (!valid()) return;
    const { v, choice } = source();
    if (event?.target?.tagName === 'VIDEO' && event.target !== v) return;
    if (event?.type === 'timeupdate' && performance.now() - last < 750) return;
    last = performance.now();
    // 同一版本尚未取得元数据时，浏览器报告的 0 不是用户的新位置。
    // 仅在等待该播放器首次定位时沿用原值，加载后主动回到片头仍需记录。
    if (pendingSeek?.readyState) pendingSeek = null;
    const time = !choice ? 0 : pendingSeek === v ? prior.time : v.currentTime;
    const media = entry?.generationOrigin?.media;
    const queue = panel() === 'review' && media?.artifact_version && media.job_id === target?.job_id
      && media.artifact_index === target.media_index && media.artifact_version === target.artifact_version;
    const seat = {id:d.shot_id,seq:d.setting.seq,panel:panel(),choice,time};
    if (queue && v && !v.readyState && Number.isFinite(entry.generationOrigin.time)) seat.time = entry.generationOrigin.time;
    box.write(seat);
    // 不把文件名、路径和请求参数带入浏览器存储或通用的「继续审片」。
    const selected = queue ? {jobId:media.job_id, index:media.artifact_index, version:media.artifact_version} : choice;
    tab.write({...seat,choice:selected,queue:!!queue,pid:d.project_id,eid:d.episode_id});
  }
  if (prior?.id === d.shot_id && prior.panel === panel() && prior.choice) {
    const { v, choice } = source();
    if (choice && ['index','jobId','version'].every(k => choice[k] === prior.choice[k])) {
      if (!v.readyState && Number.isFinite(prior.time)) pendingSeek = v;
      seekMedia(v, prior.time, signal);
    } else toast('上次的文件已变，本次从头查看。');
  }
  for (const v of [q('#sw-stage-player'), q('#sw-review-target video')].filter(Boolean)) {
    for (const type of ['pause','timeupdate','seeked','loadedmetadata']) v.addEventListener(type, record, {signal});
  }
  window.addEventListener('pagehide', record, { signal });
  page.querySelectorAll('[data-panel]').forEach(b => b.addEventListener('click', record, {signal}));
  if (!prior?.choice || source().v?.readyState) record();
  const tools = document.createElement('div');
  tools.className = 'r4-toolbar';
  tools.innerHTML = `${clips.length ? '<button type="button" class="btn sm" data-wall aria-haspopup="dialog">选片墙 · '+clips.length+'</button>' : ''}
    <button type="button" class="btn sm" data-screen>连续审片</button>
    <div data-screen-tools hidden>
      <button type="button" class="btn xs" data-move="-1">−1 帧</button>
      <button type="button" class="btn xs" data-move="1">+1 帧</button>
      <label>步进帧率 <select aria-label="步进帧率">${[12,16,24,25,30,48,50,60].map(n => '<option>'+n+'</option>').join('')}</select></label>
      <button type="button" class="btn xs" data-focus aria-pressed="false">聚焦</button>
      <span class="hint">空格播放 · ← → 按所选帧率步进 · ⇧ ← → 换镜 · 1–4 选片 · M 标记 · F 聚焦 · Esc 退出</span>
    </div>`;
  const modesBar = q('.sd-tools');
  const bar = document.createElement('div');
  bar.className = 'sd-work-tools';
  modesBar.before(bar);
  bar.append(modesBar, tools);
  // 窄屏审片先看当前画面。工具沿用原节点，换面板和转屏时不重载播放器。
  const phone = matchMedia('(max-width: 729px)');
  const screen = q('#sw-review-target .sd-screen');
  function placeTools() {
    const host = phone.matches && panel() === 'review' && screen ? screen : bar;
    if (tools.parentElement === host) return;
    const focus = tools.contains(document.activeElement) && document.activeElement;
    host.append(tools);
    if (focus) focus.focus({preventScroll:true});
  }
  phone.addEventListener('change', placeTools, {signal});
  page.querySelectorAll('[data-panel]').forEach(b => b.addEventListener('click', placeTools, {signal}));
  placeTools();
  const settings = modes.read();
  const toggle = q('[data-screen]'), row = q('[data-screen-tools]'), fps = row.querySelector('select');
  fps.value = String(settings?.fps || 24);
  if (!fps.value) fps.value = '24';
  function focus(value) {
    page.classList.toggle('r4-focused', value);
    const theater = q('[data-theater]');
    if (panel() === 'review' && theater && value !== (theater.getAttribute('aria-pressed') === 'true')) theater.click();
    q('[data-focus]').setAttribute('aria-pressed', String(value));
    if (value) (tools.parentElement === screen ? screen : tools).scrollIntoView({block:'start'});
  }
  function enable(value) {
    toggle.setAttribute('aria-pressed', String(value));
    row.hidden = !value;
    if (!value && page.classList.contains('r4-focused')) focus(false);
    modes.write({active:value, fps:Number(fps.value)});
  }
  enable(!!settings?.active);
  toggle.onclick = () => enable(row.hidden);
  fps.onchange = () => enable(true);
  q('[data-focus]').onclick = () => focus(!page.classList.contains('r4-focused'));
  const move = n => moveFrame(source().v, n, Number(fps.value));
  row.querySelectorAll('[data-move]').forEach(b => b.onclick = () => move(Number(b.dataset.move)));
  function switchTo(clip, compare) {
    if (!clip || !valid()) return;
    if (busy()) return toast('请先处理正在编辑的问题或等待保存。');
    choose(clip.choice.jobId, null, clip.choice, null, compare);
  }
  const wall = q('[data-wall]');
  if (wall) wall.onclick = () => {
    if (busy()) return toast('请先保存或取消正在编辑的问题。');
    page.querySelectorAll('video').forEach(v => v.pause());
    openWall(page, d, clips, signal, switchTo, Number(fps.value));
  };
  document.addEventListener('keydown', e => {
    if (row.hidden || !valid() || isTyping(e) || busy() || (e.target !== document.body && !page.contains(e.target)) ||
        document.querySelector('.modal:not([hidden]),dialog[open],.palette:not([hidden]),button[aria-haspopup][aria-expanded=true]')) return;
    const v = source().v;
    const key = e.key.toLowerCase();
    if (key === 'arrowleft' || key === 'arrowright') {
      e.preventDefault();
      const forward = key === 'arrowright';
      if (e.shiftKey) q(forward ? '.sd-rail [data-step=next]' : '.sd-rail [data-step=prev]')?.click();
      else move(forward ? 1 : -1);
      return;
    }
    if (e.shiftKey) return;
    if (key === 'escape') page.classList.contains('r4-focused') ? focus(false) : enable(false);
    else if (key === 'f') q('[data-focus]').click();
    else if (key === 'm') {
      const add = q('#sw-review-target [data-ri-add]:not([hidden]):enabled');
      const details = add?.closest('details');
      if (panel() === 'review' && details) details.open = true;
      if (panel() !== 'review' || !add || !add.getClientRects().length) return toast('请切换到可标记的审核版本。');
      v?.pause();
      add.click();
    } else if (/^[1-4]$/.test(key)) switchTo(clips[Number(key)-1]);
    else if (e.code === 'Space' && v) v.paused ? v.play().catch(() => valid() && toast('请在播放器重试。')) : v.pause();
    else return;
    e.preventDefault();
  }, {signal, capture:true});
}
