/** 复核时保留原版标记。镜序与剪辑时长可能改变，按同镜在两版各自的起点定位。 */
import { spatial } from './ui/review-cues.js';
import { linkMedia } from './ui/media-link.js';
import { api } from './api.js';
import { escapeHtml as esc } from './util.js';
import { timelineBlocks } from './timeline-media.js';
import { pictureBox, releaseMedia } from './video-frames.js';
import { iwButton, issueTime } from './issue-work-view.js';

export function correspondingTimes(source, next, shotId, startMs) {
  const blocks = [source, next].map(t => t.find(b => b.shot.shot_id === shotId));
  if (blocks.some(b => !b)) throw new Error('找不到对应的镜头，请刷新返工进度。');
  const [a, b] = blocks;
  const marked = startMs >= a.start && startMs < a.end;
  const ratio = marked ? (startMs - a.start) / a.dur : .5;
  return [marked ? startMs : Math.round(a.start + a.dur / 2),
    Math.min(b.end - 1, b.start + Math.round(b.dur * ratio))];
}

export async function mountIssueCompare(host, row, { projectId, episodeId, writable, signal }) {
  const sources = [row.issue, row.verification];
  const video = Boolean(row.composition_id) || row.targets[0]?.capability === 'video';
  let timelines;
  if (row.composition_id) {
    const versions = await Promise.all([row.composition_id, row.verification.composition_id]
      .map(id => api.composition(id, { signal })));
    if (signal.aborted) return;
    timelines = versions.map((v, i) => {
      if (v.project_id !== projectId || v.episode_id !== episodeId || v.job_id !== sources[i].job_id ||
        v.status !== 'succeeded' || !v.timeline?.shots) throw new Error('成片版本已变动，请刷新。');
      return timelineBlocks(v.timeline.shots);
    });
  }
  const title = i => row.composition_id ? `成片 v${[row.composition_version, row.verification.composition_version][i]}`
    : `第 ${row.targets[0].seq} 镜`;
  host.innerHTML = `<section class="iw-compare">
    <div class="iw-actions">${iwButton('back','‹ 返回返工清单')}<strong>问题 #${row.issue.id} · ${issueTime(row)}</strong></div>
    <p>${esc(row.issue.note)}</p>
    ${timelines ? `<div class="iw-actions">${row.targets.map(t =>
      iwButton(`pair="${t.shot_id}"`, `第 ${t.seq} 镜`)).join('')}</div>` : ''}
    <div class="iw-screens">
    ${sources.map((s,i) => `<article>
      <header><strong>${i ? '复核版' : '原版'} · ${title(i)}</strong><span class="hint">#${s.job_id}</span></header>
      <div class="iw-media">${video ? '<video controls playsinline preload="auto"></video>' : '<img alt="审核画面">'}
        ${i ? '' : '<span class="iw-marker" hidden></span>'}</div>
      <output class="hint"></output>
    </article>`).join('')}</div>
    <div class="iw-actions">
      <span class="hint">${row.issue.mix_revision ? '原批注参考工作混音。此处播放两版文件原声，需另核混音。' : spatial(row.issue) ? '仅原版显示原标记。' : '按时间定位。'}${video ? '新版定位供参考，可分别播放查看。' : ''}确认解决不改变签字。</span>
      ${video ? `${iwButton('link','同步播放')}<button type="button" class="btn sm" data-iw-sound hidden>听复核版</button>` : ''}
      ${iwButton('restore','回到标注')}
      ${writable ? '<button type="button" class="btn sm primary" data-iw-verify disabled>复核通过并解决</button>' : ''}
    </div></section>`;
  const media = [...host.querySelectorAll('.iw-media video,.iw-media img')];
  const outputs = host.querySelectorAll('output');
  const marker = host.querySelector('.iw-marker');
  const verify = host.querySelector('[data-iw-verify]');
  const ready = [false, false];
  const initial = row.targets.find(t => t.suggested) || row.targets[0];
  let times, failed = false;

  function draw() {
    const screen = marker.parentElement;
    const box = pictureBox(media[0]);
    marker.hidden = !spatial(row.issue) || !box || !ready[0] || (video && Math.abs(media[0].currentTime * 1000 - row.issue.start_ms) > 40);
    if (marker.hidden) return;
    const frame = screen.getBoundingClientRect();
    marker.style.left = `${box.left - frame.left + row.issue.x * box.width}px`;
    marker.style.top = `${box.top - frame.top + row.issue.y * box.height}px`;
  }
  function update(i) {
    const player = media[i];
    ready[i] = !player.error && (video ? player.readyState >= 2 && !player.seeking : !!player.naturalWidth);
    if (!failed) outputs[i].textContent = ready[i] ? (video ? `${player.currentTime.toFixed(3)} 秒` : '静帧') : '定位中…';
    if (verify) verify.disabled = failed || !ready.every(Boolean);
    draw();
  }
  function seek(i) {
    const player = media[i];
    if (video && player.readyState >= 1) {
      player.pause();
      player.currentTime = Math.min(times[i] / 1000, Math.max(0, player.duration - .001));
    }
    update(i);
  }
  let link;
  const sound = host.querySelector('[data-iw-sound]');
  const toggle = host.querySelector('[data-iw-link]');
  function unlink() {
    if (!link) return;
    link.dispose();
    link = null;
    media[1].controls = true;
    sound.hidden = true;
    toggle.textContent = '同步播放';
  }
  if (video) toggle.onclick = () => {
    if (link) return unlink();
    media[1].controls = false;
    sound.hidden = false;
    let second = false;
    sound.textContent = '听复核版';
    sound.onclick = () => {
      second = !second;
      link.hear(second ? 'b' : 'a');
      sound.textContent = second ? '听原版' : '听复核版';
    };
    toggle.textContent = '解除联播';
    link = linkMedia(...media, { signal, offset: (times[1]-times[0])/1000,
      onError: text => { unlink(); outputs[0].textContent = text; } });
    media[0].pause();
    link.play();
  };
  function select(target, restore = false) {
    unlink();
    const ms = row.issue.start_ms;
    times = timelines ? correspondingTimes(...timelines, target.shot_id, ms) : [ms, ms];
    if (restore) times[0] = ms;
    host.querySelectorAll('[data-iw-pair]').forEach(b => {
      const chosen = Number(b.dataset.iwPair) === target.shot_id;
      b.classList.toggle('primary', chosen);
      b.setAttribute('aria-pressed', String(chosen));
    });
    media.forEach((_, i) => seek(i));
  }
  const observer = new ResizeObserver(draw);
  observer.observe(media[0]);
  signal.addEventListener('abort', () => {
    observer.disconnect();
    for (const player of media) releaseMedia(player);
  }, { once: true });
  media.forEach((player, i) => {
    player.addEventListener('error', () => {
      failed = true;
      outputs[i].textContent = '画面无法读取，请返回刷新后重试。';
      if (verify) verify.disabled = true;
    }, { signal });
    if (video) {
      player.addEventListener('loadedmetadata', () => seek(i), { signal });
      for (const event of ['seeked','loadeddata','seeking','timeupdate']) {
        player.addEventListener(event, () => update(i), { signal });
      }
      player.addEventListener('play', () => { if (!link) media[1-i].pause(); }, { signal });
    } else player.addEventListener('load', () => update(i), { signal });
    player.src = api.jobArtifactUrl(sources[i].job_id, sources[i].artifact_index);
  });
  select(initial, true);
  host.querySelector('[data-iw-restore]').onclick = () => select(initial, true);
  for (const b of host.querySelectorAll('[data-iw-pair]')) {
    b.onclick = () => select(row.targets.find(t => t.shot_id === Number(b.dataset.iwPair)));
  }
}
