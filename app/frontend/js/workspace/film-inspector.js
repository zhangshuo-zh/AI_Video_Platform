import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { preparation } from './preparation.js';
import { api } from '../api.js';
import { timeLabel } from '../ui/track-layout.js';
import { transitions,clipName } from './film-tracks.js';

const field = (name,label,value,min,max,step=1) => `<label>${label}
  <input class="ctl" name="${name}" type="number" required value="${value}" min="${min}" max="${max}" step="${step}"></label>`;
const option = (value,label,selected) => `<option value="${esc(String(value))}" ${selected?'selected':''}>${esc(label)}</option>`;
const save = (name, label, disabled=false) => `<div class="film-actions">
  <button class="btn sm primary" data-write="${name}" ${disabled?'disabled':''}>${label}</button>
  <button class="btn sm" data-revert>还原</button></div>`;
const at = `<div class="film-pair">
  <button class="btn xs" data-set="in">此处设入点</button>
  <button class="btn xs" data-set="out">此处设出点</button></div>`;

function cutPanel(desk, s) {
  const first = s===desk.shots[0];
  const ok = s.binding && s.review_id && store.can('doc:write');
  return `<div class="film-line"><strong>第 ${s.seq} 镜</strong>
      <span>${s.measured?'原片':'计划'} ${timeLabel(s.raw_duration_ms)}</span>
      <button class="btn xs" data-to="shot">镜头工作台</button></div>
    <p class="film-summary" title="${esc(s.summary||'')}">${esc(s.summary || '暂无分镜描述')}</p>
    <fieldset ${ok?'':'disabled'}>
      <div class="film-pair">${field('first','入点 / ms',s.trim_in_ms,0,s.raw_duration_ms-100)}
        ${field('last','出点 / ms',s.trim_in_ms+s.duration_ms,100,s.raw_duration_ms)}</div>
      <div class="film-cut-rail" data-cut-rail>
        <input type="range" data-edge="in" aria-label="移动入点" min="0" max="${s.raw_duration_ms}" step="1" value="${s.trim_in_ms}">
        <input type="range" data-edge="out" aria-label="移动出点" min="0" max="${s.raw_duration_ms}" step="1" value="${s.trim_in_ms+s.duration_ms}">
      </div>
      ${at}
      <label class="film-effect">转场<select name="transition" class="ctl" >${Object.entries(transitions).filter(([key])=>!first || key!=='crossfade' || s.transition===key).map(
        ([key,label])=>option(key,key==='cut'?label:key==='crossfade'?'叠化 · 衔接上镜':'淡黑 · 本镜',s.transition===key)).join('')}</select></label>
      <small data-cut-length aria-live="polite"></small>
    </fieldset>
    <div class="film-cut-actions">${ok?save('cut','保存并采用本镜'):`<small class="film-warning">${!s.binding?'缺少可用视频，请先补片。':!s.review_id?'签字通过后才能采用。':'缺少分镜编辑权限。'}</small>`}
    ${s.binding && store.can('review:read')?`<button class="btn sm" data-to="review">审核 #${s.binding.job_id}</button>`:''}</div>`;
}

function mixPanel(desk, clip) {
  const can = store.can('audio:write');
  return `<label>声音素材<select class="ctl" data-choose-clip>
      ${desk.tracks.map(c=>option(c.clip_id,clipName(c)+(c.enabled?' · 入混':' · 备选'),c===clip)).join('')}
    </select></label>
    ${clip ? `<div class="film-line"><strong>${clip.kind!=='music' && clip.shot_id?'跟随镜头':'跟随片头'}</strong>
      <span>入点 ${timeLabel(clip.start_ms)}</span></div>
      ${clip.error?`<small class="film-warning">${esc(clip.error)}</small>`:''}
      <fieldset ${can?'':'disabled'}>
        <div class="film-pair">${field('offset','偏移 / ms',clip.offset_ms,0,3600000)}
          ${field('gain','音量 / dB',clip.gain_db,-60,12,'any')}</div>
        <label><input type="checkbox" name="enabled" ${clip.enabled?'checked':''}> 参与混音</label>
        <small>可拖动已选片段调整偏移，保存后试听。视频原声、拟音与总音量在合成时设置。</small>
      </fieldset>
      ${can?save('mix','保存混音'):''}`:'<small>本集还没有声音素材。</small>'}
    <button class="btn sm" data-to="audio">去音频中心配音 / 配乐</button>`;
}

function textPanel(desk, state, cues, files, path) {
  const c = cues[state.cue];
  const can = store.can('job:submit');
  const packaged=preparation();
  return `<label>${packaged?'工程包字幕':'工作版字幕'}<select class="ctl" data-library>
      <option value="">${packaged?'自动生成 · 合成时跟随剪点':'不挂载字幕'}</option>
      ${files.map(f=>option(f.path, f.modified_at+' · '+f.name.slice(0,8),f.path===path)).join('')}
    </select></label>
    <div class="film-actions">
      ${can?`<button class="btn xs" data-build>从台词生成</button>
        <button class="btn xs" data-add><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg>此处加字幕</button>
        <label class="btn xs">导入<input type="file" hidden data-import accept=".srt,.vtt"></label>`:''}
      ${path?`<a class="btn xs" href="${esc(api.compositionSubtitleUrl(store.currentId,path))}" download>下载</a>`:''}</div>
    ${c ? `<select class="ctl" aria-label="当前字幕" data-choose-cue>${cues.map((row,i)=>option(i,
      `${i+1} / ${cues.length} · ${timeLabel(row.start_ms)} · ${row.text.slice(0,24)}`,c===row)).join('')}</select>
      <fieldset ${can?'':'disabled'}><div class="film-pair">
        ${field('first','起始 / ms',c.start_ms,0,desk.total_ms-1)}${field('last','结束 / ms',c.end_ms,1,desk.total_ms)}
      </div>${at}<textarea class="ctl" aria-label="字幕正文" name="text" required rows="2">${esc(c.text)}</textarea></fieldset>
      ${can?`<div class="film-actions"><button class="btn sm primary" data-write="titles">${packaged?'另存并随包':'另存为新字幕'}</button>
        <button class="btn sm" data-remove>移除此条</button><button class="btn sm" data-revert>还原</button></div>`:''}`:
      `<small>选择文件，或从台词生成后逐条校时。${packaged?'自动模式只在合成时生成，有台词时优先用台词。':''}</small>`}
    <small>拖动已选字幕可校时，叠字仅供预览。${packaged?'选定文件按绝对时间随包。':'新建成片时需手动选择使用。'}本次选择限当前集，刷新后需重选。</small>`;
}

export function filmInspector(desk,s,state,cues,files,path) {
  const clip = desk.tracks.find(t=>t.clip_id===state.clip);
  return `<div class="film-tabs">${[['cut','剪辑'],['sound','混音'],['titles','字幕']].map(([id,label])=>
    `<button aria-pressed="${state.tab===id}" data-panel="${id}">${label}</button>`).join('')}</div>
    <div class="film-fields">${state.tab==='cut'?cutPanel(desk,s):state.tab==='sound'?mixPanel(desk,clip):textPanel(desk,state,cues,files,path)}<small data-edit-message class="film-warning"></small></div>`;
}
