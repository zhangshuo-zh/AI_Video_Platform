import { gotoEntry } from '../goto.js';
/** 登记、按集配音和智能体巡检共享同一个已核验的目标。 */
import { api } from '../api.js';
import { audioShotFor, currentSubTab, setAudioShot, syncAddress } from '../navstate.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';

export async function readAudioTarget(project, canWrite, signal) {
  const episodes = await api.episodes(project);
  // 顶栏默认乐观切集。写入未定时不按中间值开放操作，也不抢读其他集。
  while (store.pendingEpisodeWrite && !signal?.aborted) await store.pendingEpisodeWrite;
  const episode = episodes.find(e => e.id === store.currentEpisodeId && e.project_id === project);
  const shot = audioShotFor(project, episode?.id);
  const target = { episodes, episode, shot, shots: [] };
  if (!episode || (!canWrite && !store.can('doc:read')) || signal?.aborted || project !== store.currentId) return target;
  try {
    target.shots = (await api.shots(episode.id)).filter(s => s.episode_id === episode.id);
  } catch (error) {
    target.error = error;
  }
  return target;
}

export function audioSelectors({ episodes, episode, shot, shots, error }) {
  const missing = shot != null && !shots.some(s => s.id === shot);
  const episodeOptions = episodes.map(e =>
    `<option value="${e.id}"${e === episode ? ' selected' : ''}>第 ${e.seq} 集 · ${escapeHtml(e.title)}</option>`).join('');
  const shotOptions = shots.map(s =>
    `<option value="${s.id}"${s.id === shot ? ' selected' : ''}>第 ${s.seq} 镜 · ${escapeHtml(s.summary.slice(0, 24))}</option>`).join('');
  return `<select id="audio-ep" class="ctl sm" aria-label="所属集" style="width:auto">
      ${episode ? '' : '<option value="" selected disabled>请选择集</option>'}${episodeOptions}
    </select>
    <select id="audio-shot" class="ctl sm" aria-label="所属镜头" style="width:auto"${!episode || error ? ' disabled' : ''}>
      ${error ? '<option disabled selected>镜头读取失败</option>'
        : `${missing ? '<option value="missing" selected disabled>原镜头不可用，请重新选择</option>' : ''}
           <option value="">不挂镜头</option>${shotOptions}`}
    </select>`;
}

// 只在视图重绘时接回同一用户的未提交内容，不写浏览器存储，不把自动排队授权带到下一集。
let draft = null;

export function bindAudioTarget(root, signal, tabs) {
  const q = s => root.querySelector(s);
  const page = q('[data-audio-project]');
  const project = Number(page.dataset.audioProject);
  const episode = Number(page.dataset.audioEpisode);
  const tab = currentSubTab('audio', tabs);
  const owner = `${store.user?.id}:${project}:${tab}`;
  const ep = q('#audio-ep'), shot = q('#audio-shot');
  const text = q('#audio-text'), speaker = q('#audio-speaker'), kind = q('#audio-kind');
  const batch = q('#audio-batch-tts'), submit = q('#audio-batch-submit');
  const actions = [q('#audio-add'), batch, submit, q('#au-agent-audit'), q('#audio-compose')].filter(Boolean);
  let draftEpisode = episode;
  let draftShot = audioShotFor(project, episode);
  let changing = false;
  if (text && draft?.owner === owner && draft.episode === episode && draft.shot === draftShot) {
    text.value = draft.text;
    speaker.value = draft.speaker;
    kind.value = draft.kind;
  }
  if (text || draft?.owner !== owner) draft = null;
  signal?.addEventListener('abort', () => {
    if (text && (text.value || speaker.value)) {
      draft = { owner, episode: draftEpisode, shot: draftShot, text: text.value, speaker: speaker.value, kind: kind.value };
    }
  }, { once: true });

  const active = () => page.isConnected && !signal?.aborted && project === store.currentId;
  function target() {
    if (!active() || changing || store.pendingEpisodeWrite || !episode || episode !== store.currentEpisodeId) return null;
    if (ep && (Number(ep.value) !== episode || shot.disabled || shot.selectedOptions[0]?.disabled !== false)) return null;
    return { project, episode, shot: Number(shot?.value) || null };
  }
  function sync() {
    const disabled = !target();
    const unavailable = batch?.hasAttribute('data-unavailable');
    for (const btn of actions) {
      btn.disabled = disabled || btn.hasAttribute('aria-busy') || (unavailable && (btn === batch || btn === submit));
    }
    if (batch) {
      const preview = q('#audio-batch-preview');
      preview.textContent = unavailable ? preview.dataset.counts
        : disabled ? '请先确认目标集与镜头。'
        : `${preview.dataset.counts} · ${submit.checked ? '自动送进队列' : '仅建单，不入队'}。分镜中的新台词会另行补建。`;
    }
  }
  sync();
  if (signal) window.addEventListener('app:refresh', sync, { signal });
  if (!ep) return target;
  if (active() && store.currentEpisodeId === episode) {
    setAudioShot(draftShot, project, episode);
  }
  submit?.addEventListener('change', sync);
  shot.addEventListener('change', () => {
    if (!target()) return;
    draftShot = Number(shot.value) || undefined;
    setAudioShot(draftShot, project, episode);
    syncAddress('audio');
    sync();
  });
  ep.addEventListener('change', async () => {
    if (!active()) return;
    const wanted = Number(ep.value);
    if (!wanted) return;
    changing = true;
    shot.disabled = true;
    sync();
    if (!(await store.selectEpisode(wanted, { waitForSave: true }))) return;
    if (!active()) {
      window.dispatchEvent(new CustomEvent('app:refresh'));
      return;
    }
    draftEpisode = wanted;
    draftShot = undefined;
    gotoEntry({ module: 'audio', sub: tab, project_id: project, episode_id: wanted });
  });
  return target;
}
