/** 时间轴只画正在参与混音的片段。备选和过短的声音可以从清单定位。 */
import { escapeHtml as esc } from '../util.js';
import { timeLabel, trackLayout } from '../ui/track-layout.js';
import { stamp } from './audio-level.js';
export { editLevel } from './audio-level.js';

export const trackNames = { dialogue:'对白', narration:'旁白', music:'配乐', sfx:'音效' };
const level = gain => (gain > 0 ? '+' : '') + gain + ' dB';
const clipName = c => c.speaker || c.text || trackNames[c.kind];
const anchor = c => c.shot_id && c.kind !== 'music' ? '第 '+c.shot_seq+' 镜' : '整集';
const endOf = c => c.start_ms + c.duration_ms;
const caption = c => [c.speaker || trackNames[c.kind],c.text].filter(Boolean).join(' · ');
const label = c => `#${c.id} · ${anchor(c)} · ${caption(c)} · 入点 ${stamp(c.start_ms)} · ${level(c.clip_gain_db)}`;

function reason(c,total) {
  if (c.error) return c.error;
  if (!c.duration_ms) return '时长待核对';
  if (c.start_ms >= total) return '入点须早于片尾';
  return endOf(c)>total ? `片尾截去 ${endOf(c)-total} ms` : '';
}

function mixState({desk, sounds}) {
  const total = desk.total_ms;
  const active = sounds.filter(c => c.status === 'ready' && c.mix_enabled);
  const usable = active.filter(c=>c.duration_ms && !c.error && c.start_ms<total);
  const backup = sounds.filter(c=>c.status==='ready' && !c.mix_enabled);
  const issues = active.filter(c=>reason(c,total));
  return { active, usable, backup, issues };
}

export function audioTimeline(ctx) {
  const { shots, total_ms:total } = ctx.desk;
  if (!total) return '';
  const { active, usable, backup, issues } = mixState(ctx);
  const { place, lanes } = trackLayout(total);
  const count = shots.filter(s => s.measured).length;
  const timing = [count && count+' 镜实测', shots.length>count && (shots.length-count)+' 镜按计划']
    .filter(Boolean).join('，');
  const shotsHtml = shots.map(s =>
    `<button type="button" data-cue="${s.shot_id}" title="第 ${s.seq} 镜 · ${s.measured?'实测':'计划'} ${timeLabel(s.duration_ms)}"
      style="${place(s.start_ms,s.duration_ms)}" aria-label="第 ${s.seq} 镜"><span>第 </span>${s.seq}<span> 镜</span></button>`).join('');
  const groups = Object.entries(trackNames).map(([kind,name]) => {
    const rows = lanes(usable.filter(c => c.kind === kind));
    return `<div class="au-lane"><span>${name}</span><div class="au-stack" data-lane="${kind}">${rows.length
      ? rows.map(row => `<div>${row.map(c => {
        const warning = reason(c,total);
        const title = esc(label(c)+(warning?' · '+warning:''));
        return `<button type="button" data-level="${c.id}" data-mix-owner="${c.shot_id||0}"
          class="${warning?'mix-cut':''}" style="${place(c.start_ms,c.duration_ms)}"
          aria-label="${title}" title="${title}"><span>${esc(clipName(c))}</span><span class="mix-unit"> · ${level(c.clip_gain_db)}</span></button>`;
      }).join('')}</div>`).join('') : `<div><button type="button" class="au-empty" data-switch="${kind}">${ctx.canWrite?'＋ 添加':'查看'}${name}</button></div>`}
      </div></div>`;
  }).join('');
  const filters = [['active','已选',active],['backup','备选',backup],['issues','需核对',issues]];
  const blocked = active.length!==usable.length;
  return `<section class="card au-timeline" aria-label="多轨时间线">
    <header>
      <h2>多轨时间线</h2>
      <span>${timeLabel(total)} · ${timing}</span>
      <div class="mix-filters" role="group" aria-label="展开片段清单">
        ${filters.map(([key,title,clips])=>`<button type="button" class="btn sm" data-mix-filter="${key}"
          aria-expanded="false" aria-controls="mix-clips" ${clips.length?'':'disabled'}>${title} ${clips.length}</button>`).join('')}
      </div>
      <div class="au-tools">
        <button class="btn sm" type="button" data-mix-home>本镜起点</button>
        <label>从 <input type="number" id="au-start" aria-label="时间线位置（秒）" step="0.001" min="0" max="${(total-1)/1000}" value="0" class="ctl sm"> 秒</label>
        ${ctx.listen?`<button type="button" class="btn sm primary" data-mix-listen ${!blocked && usable.length?'':'disabled'}>试听混音 · 最长 12 秒</button>`:''}
      </div>
    </header>
    <div data-mix-status role="status"></div>
    ${blocked?`<div class="mix-warning">有选用的片段无法入混，请展开「需核对」${ctx.canWrite?'调整或取消参与':'查看'}。</div>`:''}
    ${!active.length?`<div class="hint">当前没有入混片段。${ctx.canWrite?'可在就绪片段的「混音设置」里勾选参与混音。':''}</div>`:''}
    <div id="mix-clips" hidden></div>
    <div class="au-scale"><span>时间</span><div>${[0,.25,.5,.75,1].map(n=>`<span>${timeLabel(total*n)}</span>`).join('')}</div></div>
    <div class="mix-ruler"><input type="range" min="0" max="${total-1}" value="0" step="1" data-mix-ruler aria-label="拖动时间尺定位"></div>
    <div class="au-tracks"><div class="au-lane"><span>画面</span><div class="au-stack" data-lane="video"><div>${shotsHtml}</div></div></div>
      ${groups}<div class="au-headline" aria-hidden="true"><i></i></div></div>
    <footer><strong data-mix-window></strong>拖动时间尺选起点，点画面切镜，点声音${ctx.canWrite?'调整':'查看'}入点和音量。${ctx.listen
      ? '试听只用已保存的独立音轨，人声期间自动压低配乐。成片可另加原声、拟音和轨道增益。'
      : '混音试听需要查看作业的权限。'}</footer>
  </section>`;
}

function listRow(c,total) {
  const warning = reason(c,total);
  return `<div data-mix-row="${c.id}">
    <div><strong title="${esc(caption(c))}">${esc(caption(c))}</strong>
      <small>#${c.id} · ${trackNames[c.kind]} · ${anchor(c)} · ${level(c.clip_gain_db)}</small></div>
    <div>${stamp(c.start_ms)}${c.duration_ms?' → '+stamp(endOf(c)):''}
      ${warning?`<small class="mix-warning">${esc(warning)}</small>`:''}</div>
    ${c.mix_enabled && !c.error && c.duration_ms && c.start_ms < total
      ? `<button class="btn sm" type="button" data-mix-at="${c.start_ms}" aria-label="定位到片段 ${c.id}">定位</button>`:''}
    <button class="btn sm" type="button" data-level="${c.id}" aria-label="片段 ${c.id} 混音设置">混音设置</button></div>`;
}

export function bindAudioTimeline(root, signal, ctx) {
  const host = root.querySelector('.au-timeline');
  if (!host) return () => {};
  const {shots,total_ms:total} = ctx.desk;
  const q = s=>host.querySelector(s);
  const home = q('[data-mix-home]'), start = q('#au-start'), ruler=q('[data-mix-ruler]');
  const notice=q('[data-mix-window]'), list=q('#mix-clips');
  const filters=[...host.querySelectorAll('[data-mix-filter]')];
  const state = mixState(ctx);
  function update() {
    const ms=Math.round(start.valueAsNumber*1000);
    const valid=start.value!=='' && start.validity.valid && ms>=0 && ms<total;
    if (valid) {
      ruler.value=String(ms);
      q('.au-headline i').style.left=trackLayout(total).pct(ms);
    }
    ruler.setAttribute('aria-valuetext', (Number(ruler.value)/1000).toFixed(3)+' 秒');
    notice.textContent=!valid ? '请输入片尾前的有效起点'
      : ctx.listen ? `试听区间 ${stamp(ms)} → ${stamp(Math.min(total,ms+12000))}`
      : `当前位置 ${stamp(ms)}`;
    notice.classList.toggle('mix-warning',!valid);
  }
  function seek(ms) {
    start.value=String(ms/1000);
    start.dispatchEvent(new Event('input',{bubbles:true}));
  }
  start.addEventListener('input',update,{signal});
  ruler.oninput=()=>seek(Number(ruler.value));
  home.onclick=()=>seek(shots.find(s=>s.shot_id===ctx.focus)?.start_ms??0);
  for (const button of filters) button.onclick=()=>{
    const show=button.getAttribute('aria-expanded')!=='true';
    filters.forEach(b=>b.setAttribute('aria-expanded',String(b===button && show)));
    list.hidden=!show;
    list.innerHTML=show?state[button.dataset.mixFilter].map(c=>listRow(c,total)).join(''):'';
    list.scrollTop=0;
  };
  list.onclick=e=>{
    const button=e.target.closest('[data-mix-at]');
    if (button) {
      seek(Number(button.dataset.mixAt));
      ruler.focus({preventScroll:true});
      ruler.scrollIntoView({block:'nearest'});
    }
  };
  return ()=>{
    home.textContent=ctx.focus?'本镜起点':'回到片头';
    for (const b of host.querySelectorAll('[data-mix-owner]')) {
      b.classList.toggle('mix-focus',Number(b.dataset.mixOwner)===ctx.focus);
    }
    update();
  };
}
