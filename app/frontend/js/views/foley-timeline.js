import { api } from '../api.js';
import { store } from '../store.js';
import { renderFoley, wavBlob, rate } from './foley-render.js';
import { rainSources } from './foley-rain.js';

export function foleyEditorHtml() {
  return `<details class="card" data-foley>
    <summary class="card-head"><strong>混合拟音时间线</strong></summary>
    <div class="card-body">
      <div class="foley-presets">
        <button class="btn" data-foley-rain hidden>载入示例</button>
        <label>项目版本 <select class="ctl" data-foley-history disabled>
          <option value="">尚未保存</option>
        </select></label>
      </div>
      <p class="hint" data-foley-help>导入工作流 JSON 和对应源 WAV，即可调音。另选锁定画面的 MP4 可生成视频预览。</p>
      <div class="row" style="gap:12px;flex-wrap:wrap">
        <label>清单 <input data-foley-recipe type="file" accept=".json"></label>
        <label>分轨 <input data-foley-stems type="file" accept=".wav" multiple></label>
        <label>画面 <input data-foley-video type="file" accept="video/mp4,.mp4"></label>
      </div>
      <p data-foley-status role="status" aria-live="polite">等待载入清单</p>
      <div data-foley-tracks></div>
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <button class="btn" data-foley-listen disabled>试听混音</button>
        <button class="btn" data-foley-preview disabled>生成混音预览</button>
        <button class="btn primary" data-foley-export disabled>导出 MP4</button>
        <button class="btn" data-foley-project-save disabled>保存拟音到项目</button>
        <button class="btn" data-foley-save disabled>保存工作流 JSON</button>
      </div>
      <audio data-foley-audio controls hidden></audio>
      <video data-foley-player controls playsinline hidden style="width:100%;max-width:760px"></video>
    </div>
  </details>`;
}

function validate(recipe, catalog, fromProject) {
  const legacy = (recipe.version ?? 1) === 1;
  if (legacy && (recipe.groups || (recipe.preset ?? 'coast') !== 'coast')) throw new Error('海岸配方格式无效');
  if (!legacy && (recipe.version !== 2 || recipe.preset !== 'rain-night' || !recipe.groups ||
      (!fromProject && !catalog.rain))) throw new Error('此拟音预设暂不可用');
  const groups = legacy ? structuredClone(catalog.coast.groups) : recipe.groups;
  const registered = legacy ? catalog.coast.groups : catalog.rain?.groups;
  if (registered && Object.keys(groups).length !== Object.keys(registered).length) throw new Error('拟音分组缺失');
  for (const [id, group] of Object.entries(groups)) {
    if (legacy && group.tail_key) group.tail = recipe[group.tail_key];
    if (!/^[a-z]+$/.test(id) || !Array.isArray(group.members) || !group.members.length ||
        !group.members.every(key => /^[a-z]+$/.test(key)) ||
        (registered && (registered[id]?.label !== group.label ||
          JSON.stringify(registered[id]?.members) !== JSON.stringify(group.members))) ||
        typeof (group.duck ?? false) !== 'boolean' ||
        ('tail' in group && (group.tail?.length !== 2 || !group.tail.every(Number.isFinite) ||
         group.tail[0] < 0 || group.tail[1] <= 0 || (!legacy && group.tail[0] >= recipe.duration)))) throw new Error('无效拟音分组 ' + id);
  }
  const sourceNames = Object.values(groups).flatMap(group => group.members);
  const finite = Number.isFinite;
  if (!finite(recipe.duration) || recipe.duration < .025 || recipe.duration > 120 ||
      !recipe.tracks || Object.keys(recipe.tracks).length !== sourceNames.length ||
      !Array.isArray(recipe.cues) || recipe.cues.length > 200 ||
      recipe.ambience_dip?.length !== 5 || !recipe.ambience_dip.every(finite) ||
      recipe.ambience_dip[1] <= 0 || recipe.ambience_dip[3] <= 0 ||
      !finite(recipe.master_gain_db ?? 0) ||
      (recipe.preview_gain !== undefined && (!finite(recipe.preview_gain) || recipe.preview_gain <= 0))) throw new Error('无效的拟音工作流清单');
  for (const name of sourceNames) {
    const track = recipe.tracks[name];
    if (!legacy && registered && track?.label !== catalog.rain.tracks[name].label) throw new Error('无效分轨名称 ' + name);
    if (!track || typeof track.file !== 'string' || !finite(track.level_db) ||
        (track.width && (!Array.isArray(track.width) || track.width.length !== 2 ||
          !Number.isInteger(track.width[0]) || track.width[0] < 0 || !finite(track.width[1])))) {
      throw new Error('无效分轨 ' + name);
    }
  }
  const cueIds = new Set();
  for (const cue of recipe.cues) {
    if (!sourceNames.includes(cue.track) || typeof cue.id !== 'string' ||
        !finite(cue.at) || !finite(cue.original_at) || cue.source?.length !== 2 ||
        !cue.source.every(finite) || cue.source[0] < 0 || cue.source[1] > recipe.duration ||
        cue.source[1] <= cue.source[0] || !finite(cue.duck_offset ?? 0) ||
        (cue.duck && (![2,4].includes(cue.duck.length) || !cue.duck.every(finite) ||
          !cue.duck.slice(1).every((value) => value > 0)))) throw new Error('无效动作点');
    if (!legacy && (!cue.id || cueIds.has(cue.id) || cue.at < 0 || cue.at > recipe.duration ||
        cue.original_at < 0 || cue.original_at > recipe.duration || cue.duck?.[0] < 0 ||
        Math.round((cue.source[0] + cue.at - cue.original_at)*rate) < 0 ||
        Math.round((cue.source[1] + cue.at - cue.original_at)*rate) > Math.round(recipe.duration*rate))) {
      throw new Error('动作点重复或超出时间线');
    }
    cueIds.add(cue.id);
  }
  return groups;
}

async function decodeWav(file, count) {
  if (file.size > count*4+65536) throw new Error(file.name + ' 超出预期大小');
  const bytes = new DataView(await file.arrayBuffer());
  const tag = (offset) => bytes.getUint32(offset);
  if (bytes.byteLength < 44 || tag(0) !== 0x52494646 || tag(8) !== 0x57415645)
    throw new Error(file.name + ' 不是 WAV');
  let pcm = null;
  let format = false;
  for (let i = 12; i+8 <= bytes.byteLength;) {
    const size = bytes.getUint32(i+4,true);
    const start = i+8;
    if (start+size > bytes.byteLength) throw new Error(file.name + ' 文件不完整');
    if (tag(i) === 0x666d7420 && size >= 16) {
      format = bytes.getUint16(start,true) === 1 && bytes.getUint16(start+2,true) === 2 &&
        bytes.getUint32(start+4,true) === rate && bytes.getUint16(start+14,true) === 16;
    }
    if (tag(i) === 0x64617461 && size === count*4) {
      pcm = Float64Array.from({length: count*2}, (_,j) => bytes.getInt16(start+j*2,true)/32768);
    }
    i = start+size+(size%2);
  }
  if (!format || !pcm) throw new Error(file.name + ' 需要与清单等长的 48 kHz 双声道 PCM16');
  return pcm;
}

function save(blob, name) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function mountFoleyEditor(host, projectId, onRevision = () => {}, signal) {
  if (!host) return;
  const get = (name) => host.querySelector('[data-foley-'+name+']');
  const [manifestPicker, stemPicker, videoPicker] = ['recipe','stems','video'].map(get);
  const [status, tracks, player, audio, preview, download, saveRecipe] =
    ['status','tracks','player','audio','preview','export','save'].map(get);
  const saveProject = get("project-save");
  const [rain, history, listen, help] = ['rain','history','listen','help'].map(get);
  const catalogRequest = api.projectFoley(projectId, {catalog: true, signal});
  let recipe, groups, inputs, sources, exported, referenceGain, busy = false, revision = 0;
  let catalog, readOnly = false;
  function presetName(saved) {
    const preset = saved.version === 2 ? catalog.rain : catalog.coast;
    return (preset?.title ?? saved.title) + ' v' + (saved.version ?? 1);
  }
  function versionLabel(saved) {
    return presetName(saved) + ' · ' + saved.duration + ' 秒 · ' + saved.revision.slice(0, 8);
  }
  function setHistory(selected = '') {
    history.replaceChildren(new Option(catalog.versions.length ? '选择已保存的版本' : '尚未保存', ''));
    history.options[0].disabled = true;
    for (const saved of catalog.versions) {
      const date = saved.saved_at ? new Date(saved.saved_at*1000).toLocaleString() + ' · ' : '';
      history.add(new Option(date + versionLabel(saved), saved.revision));
    }
    history.value = selected;
  }
  const ready = () => {
    rain.disabled = busy;
    history.disabled = busy || !catalog?.versions.length;
    listen.disabled = busy || !inputs;
    preview.disabled = busy || !inputs || readOnly || !videoPicker.files.length;
    download.disabled = !exported || busy;
    saveRecipe.disabled = !recipe || busy || readOnly;
    saveProject.disabled = !inputs || busy || readOnly;
    for (const el of tracks.querySelectorAll('input')) el.disabled = busy || readOnly;
    for (const el of [manifestPicker, stemPicker, videoPicker]) el.disabled = busy;
  };
  function clear(media) {
    if (media.src) URL.revokeObjectURL(media.src);
    media.removeAttribute('src');
    media.load();
    media.hidden = true;
  }
  function invalidate(dirty = true) {
    revision++;
    if (dirty) {
      history.value = '';
      onRevision(null);
    }
    exported = null;
    clear(player);
    clear(audio);
    ready();
  }
  function mix(solo) {
    return wavBlob({...renderFoley(recipe,groups,inputs,solo), gain: referenceGain});
  }
  function play(name) {
    if (!inputs || busy) return;
    try {
      player.pause();
      clear(audio);
      audio.src = URL.createObjectURL(mix(name));
      audio.hidden = false;
      audio.play().catch(() => {});
      status.textContent = '试听' + (name ? groups[name].label : '混音');
    } catch (error) { status.textContent = error.message; }
  }
  listen.addEventListener('click', () => play());
  function renderControls() {
    tracks.replaceChildren();
    for (const [name, {label, members}] of Object.entries(groups)) {
      const row = document.createElement('div');
      row.className = 'foley-group';
      row.innerHTML = `<strong></strong>
        <label>音量 <input type="range" min="-30" max="12" step="0.5" value="0"></label>
        <output>0 dB</output><button class="btn xs" type="button">试听</button>`;
      row.querySelector('strong').textContent = label;
      const slider = row.querySelector('input');
      slider.setAttribute('aria-label', label + '音量');
      row.querySelector('button').setAttribute('aria-label', '试听' + label);
      const base = members.map((member) => recipe.tracks[member].level_db);
      slider.addEventListener('input', () => {
        members.forEach((member,i) => { recipe.tracks[member].level_db = base[i]+Number(slider.value); });
        row.querySelector('output').textContent = slider.value+' dB';
        invalidate();
        status.textContent = '音量已更新，切换版本前请先保存到项目';
      });
      row.querySelector('button').addEventListener('click', () => play(name));
      tracks.append(row);
    }
    for (const cue of recipe.cues) {
      const row = document.createElement('div');
      row.style.cssText = 'max-width:680px;padding:5px 0';
      const label = document.createElement('label');
      label.textContent = ({unclip:'解扣',pointer:'指针加速'})[cue.id] ?? cue.id;
      const slider = document.createElement('input');
      slider.type = 'range';
      slider.min = Math.max(0,cue.original_at-cue.source[0]).toFixed(3);
      slider.max = Math.min(recipe.duration,recipe.duration-cue.source[1]+cue.original_at).toFixed(3);
      slider.step = '.001'; slider.value = cue.at;
      slider.style.cssText = 'display:block;width:100%';
      const readout = document.createElement('output');
      const lane = document.createElement('div');
      lane.style.cssText = 'height:5px;position:relative;background:var(--foley-track)';
      const active = document.createElement('span');
      active.style.cssText = 'height:100%;position:absolute;background:var(--foley-range)';
      lane.append(active);
      function update() {
        const [db, span, attack] = cue.duck ?? [];
        readout.textContent = cue.at.toFixed(3)+' 秒';
        if (!db) return;
        const start = cue.at+(cue.duck_offset ?? 0)-(attack === undefined ? span*3 : 0);
        const end = start+(attack === undefined ? span*6 : span);
        active.style.left = Math.max(0,start)/recipe.duration*100+'%';
        active.style.width = Math.max(0,Math.min(recipe.duration,end)-Math.max(0,start))/recipe.duration*100+'%';
        readout.textContent += ' · 环境压低 '+Math.max(0,start).toFixed(2)+'–'+Math.min(recipe.duration,end).toFixed(2)+' 秒';
      }
      slider.addEventListener('input', () => {
        cue.at = Number(slider.value);
        update();
        invalidate();
        status.textContent = '动作点已更新，切换版本前请先保存到项目';
      });
      label.append(slider,readout);
      row.append(label,lane);
      tracks.append(row);
      update();
    }
  }
  // One load path for local files, a generated example and immutable project versions.
  async function load(kind, savedId = '') {
    inputs = recipe = sources = null;
    tracks.replaceChildren();
    invalidate();
    const version = revision;
    status.textContent = '正在载入拟音…';
    try {
      await catalogRequest;
      if (version !== revision || signal?.aborted) return;
      let parsed, files;
      if (kind === 'project') {
        parsed = (await api.projectFoley(projectId, {revision: savedId, signal})).recipe;
      } else if (kind === 'rain') {
        parsed = structuredClone(catalog.rain);
      } else {
        if (!manifestPicker.files.length) throw new Error('请先选择工作流 JSON');
        const file = manifestPicker.files[0];
        if (file.size > 100000) throw new Error('拟音清单过大');
        parsed = JSON.parse(await file.text());
      }
      if (version !== revision || signal?.aborted) return;
      const layout = validate(parsed, catalog, kind === 'project');
      const pairs = Object.entries(parsed.tracks);
      if (kind === 'rain') {
        files = rainSources(parsed);
      } else if (kind === 'project') {
        files = Object.fromEntries(await Promise.all(pairs.map(async ([key]) => {
          const blob = await api.foleySource(projectId, savedId, key, signal);
          return [key, new File([blob],key+'.wav',{type:'audio/wav'})];
        })));
      } else {
        const byName = new Map([...stemPicker.files].map((file) => [file.name,file]));
        files = Object.fromEntries(pairs.map(([key,track]) => [key, byName.get(track.file.split('/').pop())]));
        const missing = pairs.filter(([key]) => !files[key]);
        if (missing.length) throw new Error('请选择源分轨 '+missing.map(([,track])=>track.file).join('、'));
      }
      if (version !== revision || signal?.aborted) return;
      const decoded = Object.fromEntries(await Promise.all(pairs.map(async ([key]) => [
        key, await decodeWav(files[key], Math.round(parsed.duration*rate))
      ])));
      if (version !== revision || signal?.aborted || !host.isConnected) return;
      referenceGain = parsed.preview_gain ?? renderFoley(parsed, layout, decoded).gain;
      recipe = parsed;
      groups = layout;
      inputs = decoded;
      sources = files;
      readOnly = recipe.version === 2 && !catalog.rain;
      if (kind !== 'files') manifestPicker.value = stemPicker.value = '';
      if (savedId) {
        history.value = savedId;
        if (!readOnly) onRevision(savedId, versionLabel({...recipe, revision:savedId}));
      }
      renderControls();
      help.textContent = presetName(recipe) + ' · ' + recipe.duration + ' 秒 · ' +
        pairs.map(([, track]) => track.label ? track.label + '（' + track.file + '）' : track.file).join('、');
      status.textContent = readOnly ? '试点已关闭，此版本仅供回听' : savedId ? '已恢复项目拟音配置'
        : recipe.version === 2 ? '三组拟音已载入，可直接试听混音' : '四条轨道已载入';
    } catch (error) {
      if (version === revision && !signal?.aborted) status.textContent = error.message;
    }
    ready();
  }
  manifestPicker.addEventListener('change',() => load('files'));
  stemPicker.addEventListener('change',() => load('files'));
  rain.addEventListener('click', () => load('rain'));
  history.addEventListener('change', () => load('project', history.value));
  videoPicker.addEventListener('change',() => { if (inputs) invalidate(false); });
  signal?.addEventListener('abort', () => {
    revision++;
    clear(player);
    clear(audio);
    inputs = sources = exported = null;
  }, {once:true});
  saveRecipe.addEventListener('click',() => save(new Blob([JSON.stringify({...recipe,preview_gain:referenceGain},null,2)],{type:'application/json'}),'workflow.json'));
  saveProject?.addEventListener('click',async () => {
    const version = revision;
    busy = true;
    ready();
    status.textContent = '正在保存源音轨、动作配置和渲染分轨';
    try {
      const form = new FormData();
      form.append('recipe', JSON.stringify({...recipe,preview_gain:referenceGain}));
      for (const [name,file] of Object.entries(sources)) form.append('stems',file,'source-'+name);
      for (const name of Object.keys(groups)) form.append('stems',mix(name),'mix-'+name);
      const saved = await api.saveProjectFoley(projectId, form);
      if (version !== revision || signal?.aborted) return;
      const item = {revision: saved.revision, duration: recipe.duration, version: recipe.version ?? 1,
        saved_at: Date.now()/1000};
      catalog.versions.unshift(item);
      setHistory(saved.revision);
      onRevision(saved.revision, versionLabel(item));
      status.textContent = '已保存到项目，可在新建成片时选用此版本';
    } catch (error) {
      if (version === revision) status.textContent = error.message;
    } finally {
      busy = false;
      ready();
    }
  });
  catalogRequest.then((result) => {
    if (signal?.aborted) return;
    catalog = result;
    if (!store.pilotEnabled('foley_v2')) catalog.rain = null;
    rain.hidden = !catalog.rain;
    if (catalog.rain) rain.textContent = '载入' + catalog.rain.title + ' · ' + catalog.rain.duration + ' 秒样例';
    setHistory();
    ready();
    if (!revision && catalog.latest) load('project', catalog.latest);
  }).catch((error) => {
    if (!signal?.aborted) status.textContent = error.message;
  });
  preview.addEventListener('click',async () => {
    invalidate(false);
    const version = revision;
    busy = true;
    ready();
    status.textContent = '正在渲染并封装预览';
    try {
      const form = new FormData();
      form.append('video',videoPicker.files[0]);
      form.append('audio',mix(),'mix.wav');
      const blob = await api.previewFoley(projectId, form);
      if (version !== revision) return;
      exported = blob;
      player.src = URL.createObjectURL(blob);
      player.hidden = false;
      status.textContent = '预览已就绪，可播放或导出';
    } catch (error) {
      if (version === revision) status.textContent = error.message;
    } finally {
      busy = false;
      ready();
    }
  });
  download.addEventListener('click',() => save(exported,'foley-preview.mp4'));
}
