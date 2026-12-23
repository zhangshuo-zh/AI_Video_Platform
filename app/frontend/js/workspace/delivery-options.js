import { escapeHtml as esc, fmtBytes } from '../util.js';
import { profiles } from '../ui/delivery-list.js';

const check = (name, key, title, extra='', selected=false) =>
  `<label><input type="checkbox" name="${name}" value="${key}" ${selected?'checked':''}><span>${esc(title)}</span>
  ${extra?`<small>${esc(extra)}</small>`:''}</label>`;

export function packageOptions(d, row) {
  const older = d.latest && row.version < d.latest;
  const titles = d.caption_source==='burn' || d.caption_source==='sidecar';
  return `<fieldset class="ship-options">
    <legend>视频规格</legend>
    <div class="ship-master"><b>✓ 原始母版</b><span>${row.width} × ${row.height} · ${fmtBytes(row.bytes)}</span></div>
    <div class="ship-grid">${Object.entries(d.profiles).map(([key,size])=>
      check('profiles',key,profiles[key],size.join(' × '))).join('')}</div>
    <small>MP4 · H.264 · 等比补边，完整保留画面</small>
    </fieldset>
    <fieldset class="ship-options"><legend>字幕和音轨</legend>
    ${titles?`<div class="ship-row">${check('subtitles','srt','SRT','',d.caption_source==='sidecar')}
      ${check('subtitles','vtt','WebVTT')}<small>${d.cue_count} 条 · ${d.caption_source==='burn'?'已烧录':'外挂字幕'}</small></div>`
      : `<small>${d.caption_source==='invalid'?'字幕异常，请回成片中心校时。':'本版未附字幕'}</small>`}
    <div class="ship-row ship-audio">${d.sound?check('mix','mix','总混音'):''}
      ${Object.entries(d.stems).map(([key,label])=>check('stems',key,label)).join('')}</div>
    <small>${d.sound?'分轨从片头对齐 · WAV 48 kHz / 24 bit':'本版未登记声音'}</small>
    </fieldset>
    <label class="ship-name">交付备注 <input class="ctl" maxlength="60" name="label" placeholder="选填，如平台首发版" autocomplete="off"></label>
    ${older?`<div class="ship-row ship-alert">${check('older','yes',`已有 v${d.latest}，仍使用 v${row.version}`)}</div>`:''}`;
}

export function chosen(form) {
  const fd = new FormData(form);
  return {profiles:fd.getAll('profiles'), subtitles:fd.getAll('subtitles'), mix:fd.has('mix'), stems:fd.getAll('stems'),
    label:(fd.get('label')||'').trim(), allow_older:fd.has('older')};
}

export function estimate(options, ms) {
  const wav = options.stems.length + Number(options.mix);
  const total = 1 + options.profiles.length + options.subtitles.length + wav;
  return `${total} 份媒体 + 2 份清单${wav?' · WAV 约 '+fmtBytes(ms * 288 * wav):''}`;
}

export function statusStrip(d) {
  const qa = d.quality;
  return [
    [d.signed, d.signed?'整片已签':'等待签字'],
    [d.pending===0, d.pending==null?'问题待核对':d.pending?d.pending+' 项待解决':'无未结问题'],
    [qa && !qa.errors && (!qa.warnings || qa.confirmed_at), !qa?'尚未质检':qa.errors?qa.errors+' 项异常':
      qa.confirmed_at?'提示已复核':qa.warnings?qa.warnings+' 项提示':'质检通过']
  ].map(([ok,label])=>`<span class="chip ${ok?'green':'amber'}">${label}</span>`).join('');
}
