import { renderFoley, wavBlob, rate, trackGroups } from './foley-render.js';

const labels = {surf:'海浪', wind:'风声', action:'动作拟音', ring:'阵纹共鸣'};
const sourceNames = Object.values(trackGroups).flat();

export function foleyEditorHtml() {
  return `<details class="card" data-foley>
    <summary class="card-head"><strong>混合拟音时间线</strong></summary>
    <div class="card-body">
      <p class="hint">选择工作流 JSON、六条源 WAV 和锁定画面的 MP4。导出生成本地预览文件。</p>
      <div class="row" style="gap:12px;flex-wrap:wrap">
        <label>清单 <input data-foley-recipe type="file" accept=".json"></label>
        <label>分轨 <input data-foley-stems type="file" accept=".wav" multiple></label>
        <label>画面 <input data-foley-video type="file" accept="video/mp4,.mp4"></label>
      </div>
      <p data-foley-status role="status" aria-live="polite">等待载入清单</p>
      <div data-foley-tracks></div>
      <div class="row" style="gap:8px">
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

function validate(recipe) {
  const finite = Number.isFinite;
  if (!finite(recipe.duration) || recipe.duration < .025 || recipe.duration > 120 ||
      !recipe.tracks || Object.keys(recipe.tracks).length !== sourceNames.length ||
      !Array.isArray(recipe.cues) || recipe.cues.length > 200 ||
      recipe.ambience_dip?.length !== 5 || !recipe.ambience_dip.every(finite) ||
      recipe.ambience_dip[1] <= 0 || recipe.ambience_dip[3] <= 0 ||
      recipe.ring_tail?.length !== 2 || !recipe.ring_tail.every(finite) || recipe.ring_tail[1] <= 0 ||
      !finite(recipe.master_gain_db ?? 0) ||
      (recipe.preview_gain !== undefined && (!finite(recipe.preview_gain) || recipe.preview_gain <= 0))) throw new Error('无效的拟音工作流清单');
  for (const name of sourceNames) {
    const track = recipe.tracks[name];
    if (!track || typeof track.file !== 'string' || !finite(track.level_db) ||
        (track.width && (!Array.isArray(track.width) || track.width.length !== 2 ||
          !Number.isInteger(track.width[0]) || track.width[0] < 0 || !finite(track.width[1])))) {
      throw new Error('无效分轨 ' + name);
    }
  }
  for (const cue of recipe.cues) {
    if (!sourceNames.includes(cue.track) || typeof cue.id !== 'string' ||
        !finite(cue.at) || !finite(cue.original_at) || cue.source?.length !== 2 ||
        !cue.source.every(finite) || cue.source[0] < 0 || cue.source[1] > recipe.duration ||
        cue.source[1] <= cue.source[0] || !finite(cue.duck_offset ?? 0) ||
        (cue.duck && (![2,4].includes(cue.duck.length) || !cue.duck.every(finite) ||
          !cue.duck.slice(1).every((value) => value > 0)))) throw new Error('无效动作点');
  }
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

export function mountFoleyEditor(host, projectId, onRevision = () => {}) {
  if (!host) return;
  const get = (name) => host.querySelector('[data-foley-'+name+']');
  const [manifestPicker, stemPicker, videoPicker] = ['recipe','stems','video'].map(get);
  const [status, tracks, player, audio, preview, download, saveRecipe] =
    ['status','tracks','player','audio','preview','export','save'].map(get);
  const saveProject = get("project-save");
  let recipe, inputs, sources, exported, referenceGain, busy = false, revision = 0;
  const ready = () => {
    preview.disabled = busy || !inputs || !videoPicker.files.length;
    download.disabled = !exported || busy;
    saveRecipe.disabled = !recipe || busy;
    saveProject.disabled = !inputs || busy;
  };
  function clear(media) {
    if (media.src) URL.revokeObjectURL(media.src);
    media.removeAttribute('src');
    media.load();
    media.hidden = true;
  }
  function invalidate() {
    revision++;
    exported = null;
    clear(player);
    clear(audio);
    ready();
  }
  function mix(solo) {
    return wavBlob({...renderFoley(recipe,inputs,solo), gain: referenceGain});
  }
  function renderControls() {
    tracks.replaceChildren();
    for (const [name, members] of Object.entries(trackGroups)) {
      const row = document.createElement('div');
      row.className = 'row';
      row.style.cssText = 'gap:12px;align-items:center;padding:6px 0';
      row.innerHTML = `<strong style="min-width:88px">${labels[name]}</strong>
        <label>音量 <input type="range" min="-30" max="12" step="0.5" value="0" aria-label="${labels[name]}音量"></label>
        <output>0 dB</output><button class="btn xs" type="button">试听</button>`;
      const slider = row.querySelector('input');
      const base = members.map((member) => recipe.tracks[member].level_db);
      slider.addEventListener('input', () => {
        members.forEach((member,i) => { recipe.tracks[member].level_db = base[i]+Number(slider.value); });
        row.querySelector('output').textContent = slider.value+' dB';
        invalidate();
        status.textContent = '音量已更新，重新生成预览后可导出';
      });
      row.querySelector('button').addEventListener('click', () => {
        if (!inputs || busy) return;
        try {
          player.pause();
          clear(audio);
          audio.src = URL.createObjectURL(mix(name));
          audio.hidden = false;
          audio.play().catch(() => {});
          status.textContent = '试听'+labels[name];
        } catch (error) { status.textContent = error.message; }
      });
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
      lane.style.cssText = 'height:5px;position:relative;background:#49747c36';
      const active = document.createElement('span');
      active.style.cssText = 'height:100%;position:absolute;background:#21aa9b';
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
        status.textContent = '动作点已更新，重新生成预览后可导出';
      });
      label.append(slider,readout);
      row.append(label,lane);
      tracks.append(row);
      update();
    }
  }
  async function load() {
    invalidate();
    inputs = recipe = sources = null;
    tracks.replaceChildren();
    ready();
    const version = revision;
    if (!manifestPicker.files.length) return;
    try {
      const parsed = JSON.parse(await manifestPicker.files[0].text());
      validate(parsed);
      const files = new Map([...stemPicker.files].map((file) => [file.name,file]));
      const pairs = Object.entries(parsed.tracks);
      const missing = pairs.filter(([,track]) => !files.has(track.file.split('/').pop()));
      if (missing.length) throw new Error('请选择源分轨 '+missing.map(([,track])=>track.file).join('、'));
      const decoded = await Promise.all(pairs.map(async ([key,track]) => [
        key, await decodeWav(files.get(track.file.split('/').pop()),Math.round(parsed.duration*rate))
      ]));
      if (version !== revision) return;
      recipe = parsed;
      inputs = Object.fromEntries(decoded);
      sources = Object.fromEntries(pairs.map(([key,track]) => [key, files.get(track.file.split("/").pop())]));
      referenceGain = recipe.preview_gain ?? renderFoley(recipe, inputs).gain;
      renderControls();
      status.textContent = '四条轨道已载入';
    } catch (error) {
      if (version === revision) status.textContent = error.message;
    }
    ready();
  }
  manifestPicker.addEventListener('change',load);
  stemPicker.addEventListener('change',load);
  videoPicker.addEventListener('change',() => { if (inputs) invalidate(); });
  saveRecipe.addEventListener('click',() => save(new Blob([JSON.stringify({...recipe,preview_gain:referenceGain},null,2)],{type:'application/json'}),'workflow.json'));
  const projectUrl = '/api/projects/'+projectId+'/foley';
  async function request(url, options = {}) {
    const response = await fetch(url, {...options,signal:AbortSignal.timeout(60000)});
    if (!response.ok) throw new Error((await response.json().catch(()=>null))?.detail || '项目拟音请求失败');
    return response;
  }
  saveProject?.addEventListener('click',async () => {
    const version = revision;
    busy = true;
    ready();
    status.textContent = '正在保存源音轨、动作配置和四条渲染分轨';
    try {
      const form = new FormData();
      form.append('recipe', JSON.stringify({...recipe,preview_gain:referenceGain}));
      for (const [name,file] of Object.entries(sources)) form.append('stems',file,'source-'+name);
      for (const name of Object.keys(trackGroups)) form.append('stems',mix(name),'mix-'+name);
      const saved = await (await request(projectUrl,{method:'PUT',body:form})).json();
      onRevision(saved.revision);
      if (version === revision) status.textContent = '已保存到项目，可在新建成片时选用此版本';
    } catch (error) {
      if (version === revision) status.textContent = error.message;
    } finally {
      busy = false;
      ready();
    }
  });
  async function restore() {
    const version = revision;
    try {
      const saved = await (await request(projectUrl)).json();
      if (!saved || version !== revision || !host.isConnected) return;
      onRevision(saved.revision);
      validate(saved.recipe);
      const loaded = await Promise.all(sourceNames.map(async (name) => {
        const response = await request(projectUrl+'/'+saved.revision+'/'+name);
        const file = new File([await response.blob()],name+'.wav',{type:'audio/wav'});
        return [name,file,await decodeWav(file,Math.round(saved.recipe.duration*rate))];
      }));
      if (version !== revision || !host.isConnected) return;
      recipe = saved.recipe;
      sources = Object.fromEntries(loaded.map(([key,file])=>[key,file]));
      inputs = Object.fromEntries(loaded.map(([key,,pcm])=>[key,pcm]));
      referenceGain = recipe.preview_gain ?? renderFoley(recipe,inputs).gain;
      renderControls();
      status.textContent = '已恢复项目拟音配置';
      ready();
    } catch (error) {
      if (version === revision) status.textContent = error.message;
    }
  }
  restore();
  preview.addEventListener('click',async () => {
    invalidate();
    const version = revision;
    busy = true;
    ready();
    status.textContent = '正在渲染并封装预览';
    try {
      const form = new FormData();
      form.append('video',videoPicker.files[0]);
      form.append('audio',mix(),'mix.wav');
      const response = await fetch('/api/projects/'+projectId+'/foley-preview',{
        method:'POST',body:form,signal:AbortSignal.timeout(60000),
      });
      if (!response.ok) throw new Error((await response.json().catch(()=>null))?.detail || '预览生成失败');
      const blob = await response.blob();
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
