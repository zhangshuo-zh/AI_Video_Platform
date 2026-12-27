import { tabDraft } from '../studio/drafts.js';
import { watchUnload } from '../edit-session.js';
import { gotoEntry } from '../goto.js';
/** 登记、按集配音和智能体巡检共享同一个已核验的目标。 */
import { api } from '../api.js';
import { audioShotFor, currentSubTab, setAudioShot, syncAddress } from '../navstate.js';
import { store } from '../store.js';
import { escapeHtml, run } from '../util.js';

export async function readAudioTarget(project, canWrite, signal, includeJobs = false) {
  const episodes = await api.episodes(project);
  // 顶栏默认乐观切集。写入未定时不按中间值开放操作，也不抢读其他集。
  while (store.pendingEpisodeWrite && !signal?.aborted) await store.pendingEpisodeWrite;
  const episode = episodes.find(e => e.id === store.currentEpisodeId && e.project_id === project);
  const shot = audioShotFor(project, episode?.id);
  const target = { episodes, episode, shot, shots: [] };
  if (!episode || (!canWrite && !store.can('doc:read')) || signal?.aborted || project !== store.currentId) return target;
  try {
    target.shots = (await api.shots(episode.id, { includeJobs, signal })).filter(s => s.episode_id === episode.id);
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

// 表单改目标时允许携带输入，分镜导航只恢复该镜自己的草稿。
let carry;
const registering = new Set();
const receipts = new EventTarget();
const same = (a,b) => a && a.text===b.text && a.kind===b.kind && a.speaker===b.speaker;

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
  let draftShot = audioShotFor(project, episode);
  let changing = false;
  const key = () => `${owner}:${episode}:${draftShot || 0}`;
  const boxFor = () => tabDraft('audio', project, tab, episode, draftShot);
  let box = boxFor();
  function persist() {
    if (!text) return;
    box.write(text.value || speaker.value ? { text: text.value, speaker: speaker.value, kind: kind.value } : null);
  }
  function restore(fallback) {
    if (!text) return;
    const prior = box.read();
    const valid = prior && typeof prior.text === 'string' && typeof prior.speaker === 'string'
      && [...kind.options].some(o => o.value === prior.kind);
    const value = valid ? prior : fallback;
    text.value = value?.text || '';
    speaker.value = value?.speaker || '';
    kind.value = value?.kind || kind.options[0].value;
    const restored=q('[data-draft-state]');
    if (restored) restored.textContent=valid && prior.text?'已恢复未登记草稿':'仅保存草稿';
    if (!valid && fallback) persist();
  }
  const fields = () => ({ text: text.value, speaker: speaker.value, kind: kind.value });
  restore(carry?.owner === owner && carry.episode === episode && !draftShot ? carry.fields : null);
  carry = null;
  for (const el of [text, speaker, kind]) el?.addEventListener('input', persist);
  text?.addEventListener('input',()=>{q('[data-draft-state]').textContent='仅保存草稿';});
  kind?.addEventListener('change', () => { persist(); sync(); });
  if (text) watchUnload(() => text.isConnected && !!text.value, signal);
  signal?.addEventListener('abort', persist, { once: true });

  const active = () => page.isConnected && !signal?.aborted && project === store.currentId;
  function target() {
    if (!active() || changing || store.pendingEpisodeWrite || !episode || episode !== store.currentEpisodeId) return null;
    if (ep && (Number(ep.value) !== episode || shot.disabled || shot.selectedOptions[0]?.disabled !== false)) return null;
    if (shot && (Number(shot.value)||undefined)!==draftShot) return null;
    return { project, episode, shot: Number(shot?.value) || null };
  }
  function sync() {
    const disabled = !target();
    const add = q('#audio-add');
    if (add && !add.hasAttribute('aria-busy')) {
      const dest = shot.value ? shot.selectedOptions[0]?.textContent.split(' · ')[0] : '不挂镜头';
      add.textContent = disabled ? '请确认登记目标' : `登记 · ${dest}`;
    }
    const scope = q('#audio-scope');
    if (scope) scope.textContent = disabled ? '请确认目标' : shot.value
      ? '单镜 · ' + shot.selectedOptions[0].textContent.split(' · ')[0] : '整集环境音';
    const note = q('[data-au-hint]');
    if (note) {
      if (kind.value==='narration' || kind.value==='dialogue') {
        speaker.placeholder=kind.value==='narration'?'旁白角色（可留空）':'角色姓名（可选）';
        text.placeholder=kind.value==='narration'?'输入旁白，可分行（必填）':'输入台词，或切换为旁白（必填）';
      }
      note.textContent = ({
        dialogue: '台词建议关联镜头，便于对齐画面',
        narration: shot.value ? '旁白从本镜起算，可在混音时调整' : '整集旁白从片头起算',
        music: '配乐从片头起算，挂镜头仅作关联',
        sfx: shot.value ? '动作音效随镜头剪点定位' : '整集环境音从片头起算',
      })[kind.value];
    }
    const unavailable = batch?.hasAttribute('data-unavailable');
    for (const btn of actions) {
      btn.disabled = disabled || (btn===submit && submit.hasAttribute('data-unavailable')) || (btn.id==='audio-add' && registering.has(key())) || btn.hasAttribute('aria-busy') || (unavailable && (btn === batch || btn === submit));
    }
    if (batch) {
      const preview = q('#audio-batch-preview');
      preview.textContent = unavailable ? preview.dataset.counts
        : disabled ? '请先确认目标集与镜头。'
        : `${preview.dataset.counts} · ${submit.checked ? '自动送进队列' : '仅建单，不入队'}。只为没有配音素材的镜头补建。已有旁白或备选时请单独补录对白。`;
    }
  }
  sync();
  if (signal) window.addEventListener('app:refresh', sync, { signal });
  if (!ep) return {target};
  // 提交过程中允许切镜、换布局。回执只能清除同一镜头且内容未变的那份原稿。
  async function register(button, selected) {
    const id=key(), original=fields(), savedBox=box;
    if (registering.has(id) || !target()) return;
    registering.add(id);
    let ok=false;
    try {
      ok=await run('登记音频',()=>api.createAudioClip(project,{
        episode_id:episode, shot_id:selected.shot, kind:original.kind,
        speaker:original.speaker.trim(), text:original.text.trim(),
      }),{btn:button});
      if (ok && same(savedBox.read(),original)) {
        savedBox.write(original.speaker ? {...original,text:''} : null);
      }
    } finally {
      registering.delete(id);
      receipts.dispatchEvent(new CustomEvent('registered',{detail:{id,owner,episode,original,ok}}));
    }
  }
  receipts.addEventListener('registered',({detail:d})=>{
    if (d.owner!==owner || d.episode!==episode || !active()) return;
    if (d.ok && d.id===key() && same(fields(),d.original)) {
      text.value='';
      text.dispatchEvent(new Event('input',{bubbles:true}));
    }
    sync();
    if (d.ok && target()) window.dispatchEvent(new CustomEvent('app:refresh'));
  },{signal});
  if (active() && store.currentEpisodeId === episode) {
    setAudioShot(draftShot, project, episode);
  }
  submit?.addEventListener('change', sync);
  shot.addEventListener('change', event => {
    if (!active() || changing || store.pendingEpisodeWrite || episode!==store.currentEpisodeId ||
        Number(ep.value)!==episode || shot.disabled || shot.selectedOptions[0]?.disabled!==false) return;
    const next = Number(shot.value) || undefined;
    if (next !== draftShot) {
      persist();
      draftShot = next;
      box = boxFor();
      restore(event.detail?.browse ? null : fields());
      kind.dispatchEvent(new Event('change', { bubbles: true }));
    }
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
    if (!(await store.selectEpisode(wanted, { waitForSave: true }))) {
      if (active() && Number(ep.value) === wanted && store.currentEpisodeId === episode) {
        ep.value = String(episode);
        shot.disabled = changing = false;
        sync();
      }
      return;
    }
    if (!active()) {
      window.dispatchEvent(new CustomEvent('app:refresh'));
      return;
    }
    carry = { owner, episode: wanted, fields: fields() };
    gotoEntry({ module: 'audio', sub: tab, project_id: project, episode_id: wanted });
  });
  return {target,register};
}
