import { escapeHtml as esc } from '../util.js';
import { trackLayout,timeLabel } from '../ui/track-layout.js';

export const transitions = {cut:'直切',crossfade:'叠化',fade_black:'淡黑'};
export const tracks = {dialogue:'对白',narration:'旁白',music:'配乐',sfx:'音效'};
export const clipName = c => [tracks[c.kind] || c.kind, c.speaker || '', '#'+c.clip_id].filter(Boolean).join(' ');

export function filmTracks(desk, cues, state) {
  const {total_ms:total,shots} = desk;
  const {pct,place,lanes} = trackLayout(total);
  const mark = (i,n) => `<button style="left:${pct(total*i/n)}" data-time="${Math.round(total*i/n)}">${timeLabel(total*i/n)}</button>`;
  const row = (kind, label, clips, blank) => {
    const rows = lanes(clips);
    return `<div class="film-track" data-track="${kind}"><b>${label}</b>
      <div class="film-bed">${rows.length ? rows.map(items=>`<div class="film-lane">${items.map(c=>{
        const title = `${timeLabel(c.start_ms)} · ${c.label}${c.summary?' · '+c.summary:''}`;
        return `<button style="${place(c.start_ms,c.duration_ms)}" data-${kind}="${c.key}"
          aria-pressed="${!!c.selected}" title="${esc(title)}" aria-label="${esc(title)}"
          class="${c.enabled===false?'film-muted':''}">${esc(c.label)}${c.summary?` · ${esc(c.summary)}`:''}</button>`;
      }).join('')}</div>`).join('') : `<button class="film-blank" data-panel="${kind==='cue'?'titles':'sound'}">${blank}</button>`}</div></div>`;
  };
  const sounds = kind => desk.tracks.filter(c=>c.kind===kind && c.status==='ready').map(c=>({
    ...c, key:c.clip_id, label:(c.enabled?'':'备选 · ')+clipName(c),selected:state.tab==='sound'&&c.clip_id===state.clip,
  }));
  const count = 6*state.zoom;
  return `<div class="film-sheet" style="--film-zoom:${100*state.zoom}%;--film-min:${640*state.zoom}px">
    <div class="film-track film-ruler"><b>时间</b><div class="film-bed">${Array.from({length:count+1},(_,i)=>mark(i,count)).join('')}</div></div>
    ${row('shot','画面',shots.map((s,i)=>({...s,key:s.shot_id,label:`${s.seq} · ${!s.binding?'缺片':!s.review_id?'待审': i && s.transition!=='cut'?transitions[s.transition]:timeLabel(s.duration_ms)}`,selected:s.shot_id===state.shot})))}
    ${row('sound','人声',[...sounds('dialogue'),...sounds('narration')],'调整人声')}
    ${row('sound','配乐',sounds('music'),'选择配乐')}
    ${row('sound','音效',sounds('sfx'),'选择音效')}
    ${row('cue','字幕',cues.map((c,i)=>({...c,duration_ms:c.end_ms-c.start_ms,key:i,label:c.text,selected:state.tab==='titles'&&i===state.cue})),'＋ 添加或载入字幕')}
    <div class="film-cursor"><i data-pointer></i></div></div>`;
}
