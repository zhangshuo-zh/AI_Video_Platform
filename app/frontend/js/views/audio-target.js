import { draftNotice, tabDraft } from '../studio/drafts.js';
import { watchUnload } from '../edit-session.js';
import { gotoEntry } from '../goto.js';
/** 登记、按集配音和智能体巡检共享同一个已核验的目标。 */
import { api } from '../api.js';
import { audioShotFor, currentSubTab, setAudioShot, syncAddress } from '../navstate.js';
import { store } from '../store.js';
import { escapeHtml, run } from '../util.js';
import { fieldError } from '../ui/form-feedback.js';
import { clipUrl } from '../ui/audio-playback.js';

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

// 快捷入口在写入前先检查本地文件。浏览器无法读取的格式仍可用原来的分步上传。
async function checkAudioFile(file, signal) {
  if (!file.size || file.size > 50 * 1024 * 1024) throw Error('请选择非空、大小不超过 50 MB 的音频。');
  const bytes = new Uint8Array(await file.slice(0,12).arrayBuffer());
  const header = String.fromCharCode(...bytes);
  const format = {
    wav: header.startsWith('RIFF') && header.slice(8)==='WAVE',
    mp3: header.startsWith('ID3') || (bytes[0]===255 && (bytes[1] & 224)===224),
    ogg: header.startsWith('OggS'), flac: header.startsWith('fLaC'), m4a: header.slice(4,8)==='ftyp',
  };
  if (format[file.name.split('.').pop().toLowerCase()] !== true)
    throw Error('请检查音频内容和扩展名，支持 MP3、WAV、OGG、FLAC、M4A。');
  if (signal.aborted) return;
  const probe = document.createElement('video');
  const url = URL.createObjectURL(file);
  let timer, abort;
  try {
    await new Promise((resolve, reject) => {
      const fail = () => reject(Error('无法读取有效音频，未登记。请核对文件，或使用分步导入。'));
      timer = setTimeout(fail, 8000);
      probe.onloadedmetadata = () => !probe.videoWidth && Number.isFinite(probe.duration) && probe.duration>0 ? resolve() : fail();
      probe.onerror = fail;
      abort = resolve;
      signal.addEventListener('abort', abort, {once:true});
      probe.preload = 'metadata';
      probe.src = url;
    });
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', abort);
    probe.onloadedmetadata = probe.onerror = null;
    probe.removeAttribute('src');
    probe.load();
    URL.revokeObjectURL(url);
  }
}

export function bindAudioTarget(root, signal, tabs, onImport) {
  const q = s => root.querySelector(s);
  const page = q('[data-audio-project]');
  const project = Number(page.dataset.audioProject);
  const episode = Number(page.dataset.audioEpisode);
  const tab = currentSubTab('audio', tabs);
  const userId = store.user?.id;
  const owner = `${userId}:${project}:${tab}`;
  const ep = q('#audio-ep'), shot = q('#audio-shot');
  const text = q('#audio-text'), speaker = q('#audio-speaker'), kind = q('#audio-kind');
  const batch = q('#audio-batch-tts'), submit = q('#audio-batch-submit');
  const addFile = q('#audio-add-file'), picker = q('#audio-add-file-input');
  const actions = [q('#audio-add'), addFile, batch, submit, q('#au-agent-audit'), q('#audio-compose')].filter(Boolean);
  let picking = null;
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

  const active = () => page.isConnected && !signal?.aborted && project === store.currentId && userId === store.user?.id;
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
      const adding = btn === add || btn === addFile;
      btn.disabled = disabled || (btn===submit && submit.hasAttribute('data-unavailable')) ||
        (adding && (!!picking || registering.has(key()) || !store.can('audio:write'))) ||
        btn.hasAttribute('aria-busy') || (unavailable && (btn === batch || btn === submit));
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
  async function register(button, selected, file) {
    const id=key(), original=fields(), savedBox=box;
    if (picking || registering.has(id) || !target() || !store.can('audio:write')) return;
    registering.add(id);
    const data = {episode_id:episode, shot_id:selected.shot, kind:original.kind,
      speaker:original.speaker.trim(), text:original.text.trim()};
    let ok=false, clip, uploaded=false;
    sync();
    try {
      await run(file ? '登记并导入音频' : '登记音频', async () => {
        const created = await api.createAudioClip(project, data);
        if (!file) { ok = true; return; }
        const matches = row => row?.project_id===project && !row.job_id &&
          Object.entries(data).every(([k,v])=>row[k]===v);
        if (!matches(created) || created.status!=='draft' || !created.draft_version ||
            !Number.isSafeInteger(created.id) || created.id<=0 || created.path)
          throw Error('登记回执与原输入不符，未导入。请刷新后核对台账，避免重复登记。');
        clip = created;
        ok = true;
        if (!target() || key()!==id || !store.can('audio:write') || !same(fields(),original))
          throw Error('目标或输入已变化，已保留登记条目，未上传文件。');
        const ready = await api.uploadAudioClip(clip.id,file);
        if (!matches(ready) || ready.id!==clip.id || !clipUrl(ready))
          throw Error('无法核对音频导入回执，请先查看本条素材。');
        uploaded = true;
      },{btn:button});
      if (ok && same(savedBox.read(),original)) {
        savedBox.write(original.speaker ? {...original,text:''} : null);
      }
    } finally {
      registering.delete(id);
      receipts.dispatchEvent(new CustomEvent('registered',{detail:{id,owner,episode,original,ok,clip,uploaded}}));
    }
  }
  if (addFile) {
    const cancel = () => { picking = null; sync(); };
    for (const el of [text, speaker, kind, shot, ep]) {
      const invalidate = () => { if (picking) picking.changed = true; };
      el.addEventListener('input', invalidate);
      el.addEventListener('change', invalidate);
    }
    addFile.onclick = () => {
      const selected = target();
      if (!selected || addFile.disabled || picking || !store.can('audio:write')) return;
      if (!text.value.trim() || text.value.length > text.maxLength) return fieldError(text,'请填写音乐或音效描述，最多 4000 字。');
      if (speaker.value.length > speaker.maxLength) return fieldError(speaker,'素材名称最多 80 字。');
      picking = {selected, original:fields(), id:key(), user:store.user};
      sync();
      picker.value = '';
      picker.click();
    };
    picker.oncancel = () => { if (!picking?.reading) cancel(); };
    picker.onchange = async () => {
      const request = picking, file = picker.files[0];
      picker.value = '';
      if (!request || request.reading) return;
      if (!file) return cancel();
      request.reading = true;
      try {
        await checkAudioFile(file, signal);
      } catch (error) {
        if (active()) draftNotice(error.message);
        return;
      } finally {
        if (picking === request) cancel();
      }
      if (!active()) return;
      if (request.changed || store.user!==request.user || !target() || key()!==request.id || !same(fields(),request.original) ||
          !store.can('audio:write') || kind.value!==tabs[tab].key || currentSubTab('audio', tabs)!==tab) {
        draftNotice('目标或输入已变化，未登记。请核对后重新选择文件。');
        return;
      }
      await register(addFile,request.selected,file);
    };
  }
  receipts.addEventListener('registered',({detail:d})=>{
    if (d.owner!==owner || d.episode!==episode || !active()) return;
    if (d.clip) onImport(d.clip, d.uploaded);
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
