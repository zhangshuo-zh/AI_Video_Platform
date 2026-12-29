import { escapeHtml as esc, fmtBytes } from '../util.js';
import { profiles } from '../ui/delivery-list.js';
import { shelf } from '../studio/memory.js';
import { store } from '../store.js';

// 用同一母版和服务端规格示意补黑边方向。最终像素以 FFmpeg 偶数取整为准。
function profileCard(row, key, [width,height]) {
  const fit = Math.min(width/row.width, height/row.height);
  const w = row.width * fit / width, h = row.height * fit / height;
  const box = Math.min(22/width,22/height);
  const valid = Number.isFinite(w+h+box);
  const title = profiles[key] || key;
  const placement = !valid ? '' : w<0.9999?'左右补边':h<0.9999?'上下补边':'等比铺满';
  const frame = valid ? `<i class="spec-frame" aria-hidden="true" style="width:${width*box}px;height:${height*box}px">
      <i style="width:${w*100}%;height:${h*100}%"></i></i>` : '';
  return `<label data-fit="${placement}" title="${esc(title)} · ${placement}">
    <input type="checkbox" name="profiles" value="${esc(key)}" aria-label="${esc(title)} ${width} × ${height} ${placement}">
    <span>${esc(title)}</span>${frame}<small>${width} × ${height}</small>
  </label>`;
}

const check = (name, key, title, selected=false) =>
  `<label><input type="checkbox" name="${name}" value="${esc(key)}" ${selected?'checked':''}><span>${esc(title)}</span></label>`;

export function packageOptions(d, row) {
  const titles = d.caption_source==='burn' || d.caption_source==='sidecar';
  const audio = d.sound || Object.keys(d.stems).length;
  return `<div class="spec-sheet">
    <div class="spec-quick" role="group" aria-label="快速选择交付内容">
      <button type="button" class="btn sm" data-spec-set="default">默认</button>
      <button type="button" class="btn sm" data-spec-set="master">仅母版</button>
      <button type="button" class="btn sm" data-spec-set="review">审看版</button>
      <button type="button" class="btn sm" data-spec-set="all">全选</button>
    </div>
    <button type="button" class="btn sm ghost" data-resume-spec hidden>恢复本版上次选择</button>
    <fieldset class="ship-options">
      <legend>视频规格</legend>
      <div class="ship-master"><b>原始母版 · 必含</b><span>${row.width} × ${row.height} · ${fmtBytes(row.bytes)}</span></div>
      <div class="ship-grid">${Object.entries(d.profiles).map(([key,size])=>profileCard(row,key,size)).join('')}</div>
      <small data-scale-note></small>
    </fieldset>
    <fieldset class="ship-options">
      <legend>独立字幕${titles?`<small>${d.cue_count} 条 · ${d.caption_source==='burn'?'画面已烧录':'外挂字幕'}</small>`:''}</legend>
      ${titles?`<div class="ship-row">${check('subtitles','srt','SRT',d.caption_source==='sidecar')}
        ${check('subtitles','vtt','WebVTT')}</div>`
        : `<small>${d.caption_source==='invalid'?'字幕异常，请回成片中心校时。':'本版未附字幕'}</small>`}
    </fieldset>
    <fieldset class="ship-options">
      <legend>音频${audio?'<small>WAV · 48 kHz / 24 bit · 双声道</small>':''}</legend>
      ${audio?`<div class="ship-row ship-audio">${d.sound?check('mix','mix','总混音'):''}
        ${Object.entries(d.stems).map(([key,label])=>check('stems',key,label)).join('')}</div>`
        :'<small>本版未登记声音</small>'}
    </fieldset>
    <details class="spec-preview">
      <summary>包内预览 <small data-spec-count aria-live="polite"></small></summary>
      <div data-spec-files></div>
    </details>
    <label class="ship-name">交付备注 <input class="ctl" maxlength="60" name="label" placeholder="选填，如平台首发版" autocomplete="off"></label>
  </div>`;
}

// 新提交的版本只改变确认条件。更换凭据后必须重新勾选，保留其余未提交的选择和备注。
export function resetOlder(form, desk, row, canBuild) {
  const sheet=form.querySelector('.spec-sheet');
  sheet.querySelector('[data-older]')?.remove();
  if (desk.latest>row.version) {
    const title=`已有 v${desk.latest}，仍使用 v${row.version}`;
    sheet.insertAdjacentHTML('beforeend',`<div class="ship-row ship-alert" data-older>${check('older','yes',title)}</div>`);
    if (!canBuild) sheet.querySelector('[name=older]').disabled=true;
  }
}

const mediaInputs = sheet => [...sheet.querySelectorAll('input[type=checkbox]:not([name=older])')];
const optionId = el => el.name+'/'+el.value;
const marks = inputs => inputs.filter(el=>el.checked).map(optionId);
const isDefault = input => input.defaultChecked;

const sets = {
    default:isDefault, master:()=>false, all:()=>true,
    review:el=>isDefault(el) || (el.name==='profiles' && el.value==='review'),
  };

// 选择只来自本版实际存在的选项，旧版确认、备注、审核凭据始终排除。
export function mountSpecs(form, desk, row, signal, canBuild) {
  const sheet = form.querySelector('.spec-sheet');
  if (!sheet) return;
  const buttons = sheet.querySelector('.spec-quick');
  const resume = sheet.querySelector('[data-resume-spec]');
  const inputs = mediaInputs(sheet);
  const owner = store.user?.id;
  const box = shelf('delivery-options',[owner,row.project_id,row.episode_id,row.id,row.sha256],{tab:true,limit:30});
  const saved = box.read();
  if (!canBuild) {
    sheet.querySelectorAll('input,button').forEach(el=>{el.disabled=true;});
    buttons.hidden=true;
    return;
  }
  if (row.sha256 && Array.isArray(saved) && saved.every(id=>inputs.some(el=>optionId(el)===id)) &&
      inputs.some(el=>el.checked!==saved.includes(optionId(el)))) resume.hidden=false;

  const valid = () => !signal.aborted && owner===store.user?.id && sheet.isConnected && !sheet.closest('[inert]');
  sheet.oninput = e=>{
    if (!valid() || (e.target!==sheet && !inputs.includes(e.target))) return;
    resume.hidden=true;
    if (row.sha256) box.write(inputs.every(el=>el.checked===isDefault(el)) ? null : marks(inputs));
  };
  function select(pick) {
    if (!valid()) return;
    for (const el of inputs) el.checked=pick(el);
    sheet.dispatchEvent(new Event('input',{bubbles:true}));
  }
  buttons.onclick = e=>{
    const key = e.target.closest('[data-spec-set]')?.dataset.specSet;
    if (key) select(sets[key]);
  };
  resume.onclick = ()=>{ if (Array.isArray(saved) && !resume.hidden) select(el=>saved.includes(optionId(el))); };
}

function preview(options, source) {
  const videos = ['master',...options.profiles];
  const sounds = [...(options.mix?['mix']:[]), ...options.stems];
  const files = [...videos.map(v=>'video/'+v+'.mp4'),
    ...options.subtitles.map(k=>'subtitles/master.'+k), ...sounds.map(k=>'audio/'+k+'.wav'),
    'manifest.json', '交付清单.txt'];
  const hints = ['母版保留原文件，其他视频为 H.264 MP4。'];
  if (options.subtitles.length) hints.push('独立字幕需手动加载。');
  else if (source==='sidecar') hints.push('未选独立字幕，包内不含字幕文件。');
  if (options.mix) hints.push('总混音取自母版。');
  if (options.stems.length) hints.push('分轨从片头对齐，单独渲染，相加可能与总混音不同。');
  return `<p>${hints.join('')}</p><ul>${files.map(path=>`<li>${esc(path)}</li>`).join('')}</ul>`;
}

export function updateSpecs(form, opts, desk) {
  const sheet = form.querySelector('.spec-sheet');
  if (!sheet) return;
  const inputs = mediaInputs(sheet);
  const signature = marks(inputs).join(',')+'|'+desk.caption_source;
  if (sheet.dataset.specSelection===signature) return;
  sheet.dataset.specSelection=signature;
  let matched=false;
  for (const button of sheet.querySelectorAll('[data-spec-set]')) {
    const pick = sets[button.dataset.specSet];
    const active = !matched && inputs.every(input=>input.checked===pick(input));
    button.setAttribute('aria-pressed', String(active));
    matched ||= active;
  }
  const n = opts.profiles.length, audio = opts.stems.length+Number(opts.mix);
  const scale = inputs.filter(el=>el.name==='profiles' && el.checked).map(el=>el.closest('label'));
  const fit = scale.map(el=>el.querySelector('span').textContent+el.dataset.fit);
  sheet.querySelector('[data-scale-note]').textContent = n
    ? fit.join(' · ') : '附加规格等比补边，保留完整画面';
  sheet.querySelector('[data-spec-count]').textContent =
    `视频 ${n+1} · 字幕 ${opts.subtitles.length} · 音频 ${audio}`;
  sheet.querySelector('[data-spec-files]').innerHTML = preview(opts,desk.caption_source);
}


export function chosen(form) {
  const fd = new FormData(form);
  // 只读视图允许检查默认文件。FormData 会跳过被禁用的输入项。
  for (const input of form.querySelectorAll('.spec-sheet input[type=checkbox]:disabled:checked:not([name=older])'))
    fd.append(input.name,input.value);
  return {profiles:fd.getAll('profiles'), subtitles:fd.getAll('subtitles'), mix:fd.has('mix'), stems:fd.getAll('stems'),
    label:(fd.get('label')||'').trim(), allow_older:fd.has('older')};
}

export function estimate(options, ms) {
  const wav = options.stems.length + Number(options.mix);
  const total = 1 + options.profiles.length + options.subtitles.length + wav;
  return `${total} 份媒体 + 2 份清单${wav?' · WAV 约 '+fmtBytes(ms * 288 * wav):''}`;
}

function qualityBadge({quality:qa, quality_status:status}) {
  if (status === 'stale') return ['amber', '质检已失效'];
  if (status === 'unavailable') return ['gray', '质检状态未知'];
  if (qa?.errors) return ['red', qa.errors + ' 项异常'];
  if (status === 'failed') return ['red', '质检未完成'];
  if (status === 'unchecked') return ['amber', '尚未质检'];
  if (status === 'pending' || (!status && qa?.warnings && !qa.confirmed_at)) {
    return ['amber', qa?.warnings ? qa.warnings + ' 项提示' : '质检待复核'];
  }
  const legacy = !status && qa?.errors === 0 && (qa.warnings === 0 || qa.confirmed_at);
  if (qa && (legacy || status === 'passed')) return ['green', qa.confirmed_at ? '提示已复核' : '质检通过'];
  return ['gray', '质检状态未知'];
}

export function statusStrip(d) {
  return [
    typeof d.signed !== 'boolean' ? ['gray', '签字状态未知'] : d.signed ? ['green', '整片已签'] : ['amber', '等待签字'],
    !Number.isInteger(d.pending) || d.pending < 0 ? ['gray', '问题数未知'] : d.pending ? ['amber', d.pending + ' 项待解决'] : ['green', '无未结问题'],
    qualityBadge(d)
  ].map(([tone,label]) => `<span class="chip ${tone}">${esc(label)}</span>`).join('');
}
