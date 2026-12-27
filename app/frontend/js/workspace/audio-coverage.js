/** 仅按入混片段的有效区间计时，重叠处只计一次。时间轴不推断文件内部静音。 */
import { escapeHtml as esc } from '../util.js';
import { trackLayout } from '../ui/track-layout.js';
import { stamp } from './audio-level.js';

export function coverage({desk,selected,tab}) {
  const music=tab===1;
  const total=desk.total_ms;
  const title=music?'配乐覆盖':'音效落点';
  const hint=music?'配乐按片头定位，延迟可调。对白和旁白期间默认压低配乐。'
    :'环境音选「不挂镜头」，动作音效跟随本镜剪点。';
  if (!total) return `<p class="au-note">${hint} 建立分镜后可核对有效时长。</p>`;
  const ready=selected.filter(c=>c.status==='ready' && c.mix_enabled);
  const clips=ready.filter(c=>c.duration_ms>0 && !c.error && c.start_ms<total)
    .sort((a,b)=>a.start_ms-b.start_ms);
  const {place}=trackLayout(total);
  let covered=0, edge=0;
  const dots=[], rows=[];
  for (const c of clips) {
    const start=c.start_ms, end=Math.min(total,start+c.duration_ms);
    const cut=start+c.duration_ms-end;
    covered+=Math.max(0,end-Math.max(start,edge));
    edge=Math.max(edge,end);
    dots.push(`<i style="${place(start,end-start)}"></i>`);
    rows.push(`<button type="button" data-au-at="${start}" title="定位到多轨时间线">
      <b>${esc(c.speaker||c.text)} · #${c.id}</b>
      <span>${music || !c.shot_id?'整集':'第 '+c.shot_seq+' 镜'} · ${c.clip_gain_db} dB</span>
      <small>${stamp(start)} → ${stamp(end)}${cut?` · 片尾截去 ${cut} ms`:''}</small>
    </button>`);
  }
  return `<section class="au-coverage" aria-label="${title}">
    <header><h2>${title}</h2><span>本集 · ${clips.length} 条</span></header>
    <div class="au-span" aria-hidden="true">${dots.join('')}</div>
    <small>覆盖 ${(covered/1000).toFixed(3)} 秒 · 留白 ${((total-covered)/1000).toFixed(3)} 秒</small>
    ${ready.length>clips.length?' <small class="au-alert">未计入异常片段，请检查时间线。</small>':''}
    <p>${hint}</p>
    ${clips.length?`<small>点片段定位到混音起点</small><div class="au-cuts">${rows.join('')}</div>`
      :'<small>本集暂无可用的入混片段。</small>'}
  </section>`;
}
