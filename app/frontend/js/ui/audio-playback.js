/** 生成中心与音频中心公用的互斥试听。声音在用户操作中启动，切页立即释放。 */
import { api } from '../api.js';

export function clipUrl(clip) {
  if (!clip?.path || clip.status !== 'ready') return '';
  if (clip.job_id) return Number.isInteger(clip.artifact_index)
    ? api.jobArtifactUrl(clip.job_id, clip.artifact_index) : '';
  return clip.path.startsWith(`audio/${clip.project_id}/`) ? '/files/' + clip.path : '';
}

export function exclusiveAudio(root, signal) {
  const stop = except => root.querySelectorAll('audio').forEach(a => {
    if (a !== except && !a.paused) a.pause();
  });
  root.addEventListener('play', e => {
    if (e.target.tagName === 'AUDIO') stop(e.target);
  }, { capture: true, signal });
  signal?.addEventListener('abort', () => stop(), { once:true });
  return stop;
}

export function bindAudition(root, signal, message) {
  const stop = exclusiveAudio(root, signal);
  const player = root.querySelector('[data-listener]');
  const active = root.querySelector('[data-listener-label]');
  let blob = '', generation = 0, align;
  const release = () => {
    generation++;
    if (align) player.removeEventListener('loadedmetadata', align);
    player.pause();
    player.hidden = true;
    active.textContent = '';
    if (player.hasAttribute('src')) {
      player.removeAttribute('src');
      player.load();
    }
    if (blob) URL.revokeObjectURL(blob);
    blob = '';
  };
  signal.addEventListener('abort', release, { once:true });
  player.addEventListener('error', () => {
    if (player.error && player.hasAttribute('src')) message('当前浏览器无法播放这条素材，请检查文件或改用 WAV。');
  }, {signal});
  const play = (source, label, position = 0) => {
    if (signal.aborted || !source || !player.isConnected) return;
    stop();
    release();
    const ticket = generation;
    active.textContent = label;
    message('');
    player.preload = 'auto';
    player.src = source instanceof Blob ? (blob = URL.createObjectURL(source)) : source;
    player.hidden = false;
    player.load();
    align = () => {
      if (ticket !== generation || !position || !Number.isFinite(player.duration)) return;
      player.currentTime = position < player.duration ? position : 0;
    };
    if (position > 0) {
      if (player.readyState) align();
      else player.addEventListener('loadedmetadata', align, { once:true });
    }
    // Safari 异步拿到混音后可能要求再点一次，原生控件始终可用。
    player.play().catch(err => {
      if (generation === ticket && !player.error && err.name!=='AbortError') message('已准备好，请点播放器的播放键试听。');
    });
  };
  return { play, release };
}
