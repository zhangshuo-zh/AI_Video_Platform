/** 时间轴只画正在参与混音的片段。备选留在素材列表中，避免误会两版一起播放。 */
import { escapeHtml as esc } from '../util.js';
import { timeLabel, trackLayout } from '../ui/track-layout.js';

export const trackNames = { dialogue:'对白', narration:'旁白', music:'配乐', sfx:'音效' };

export function audioTimeline({ desk, sounds, listen }) {
  const { shots, total_ms: total } = desk;
  if (!total) return '';
  const { place, lanes } = trackLayout(total);
  const count = shots.filter(s => s.measured).length;
  const active = sounds.filter(c => c.status === 'ready' && c.mix_enabled);
  const issues = active.filter(c => c.error || c.start_ms + c.duration_ms > total);
  const valid = active.filter(c => c.duration_ms && !c.error);
  const shotsHtml = shots.map(s =>
    `<button data-cue="${s.shot_id}" title="第 ${s.seq} 镜 · ${s.measured?'实测':'计划'} ${timeLabel(s.duration_ms)}"
      style="${place(s.start_ms,s.duration_ms)}">第 ${s.seq} 镜</button>`).join('');
  const groups = Object.entries(trackNames).map(([kind,name]) => {
    const rows = lanes(valid.filter(c => c.kind === kind));
    return `<div class="au-lane"><span>${name}</span><div class="au-stack" data-lane="${kind}">${rows.length
      ? rows.map(row => `<div>${row.map(c => {
        const title = `${c.speaker || name} · ${c.text} · 入点 ${timeLabel(c.start_ms)} · ${c.clip_gain_db} dB`;
        return `<button type="button" data-level="${c.id}" style="${place(c.start_ms,c.duration_ms)}"
          aria-label="${esc(title)}" title="${esc(title)}">${esc(c.speaker || c.text)}</button>`;
      }).join('')}</div>`).join('') : `<div><button class="au-empty" data-switch="${kind}">＋ 添加${name}</button></div>`}
      </div></div>`;
  }).join('');
  return `<section class="card au-timeline">
    <header><h2>多轨时间线</h2><span>${timeLabel(total)} · ${valid.length} 条入混 · ${count} 镜实测${shots.length>count?`，${shots.length-count} 镜按计划`:''}</span>
    <div class="au-tools">
      <label>从 <input type="number" id="au-start" step="0.001" min="0" max="${(total-1)/1000}" value="0" class="ctl sm"> 秒</label>
      ${listen?`<button class="btn sm primary" data-mix-listen ${valid.length?'':'disabled'}>试听混音 · 最长 12 秒</button>`:''}
    </div></header>
    <div class="au-scale"><span>时间</span><div>${[0,.25,.5,.75,1].map(n=>`<span>${timeLabel(total*n)}</span>`).join('')}</div></div>
    <div class="au-tracks"><div class="au-lane"><span>画面</span><div class="au-stack" data-lane="video"><div>${shotsHtml}</div></div></div>
    ${groups}<div class="au-headline" aria-hidden="true"><i></i></div></div>
    <footer>点画面切换镜头，点声音调整入点和音量。试听使用已保存的独立音轨，对白时自动压低配乐。成片另可叠加视频原声、拟音和轨道增益。</footer>
    ${issues.map(c=>`<button class="btn sm" data-level="${c.id}">#${c.id} · ${esc(c.error || '超出片尾，尾音将截断')}</button>`).join('')}
  </section>`;
}
