/** 多轨编辑辅助。工作版的全集时间线在服务端保存后重新生成，不拿预计时长替代。 */
import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { timeLabel } from '../ui/track-layout.js';
import { transitions } from './film-tracks.js';

export function filmReel(shots, ready) {
  const canOrder=store.can('doc:write') && shots.length>1;
  return `<div class="card film-reel">
    <header><strong>镜头序列</strong><span>已签 ${ready} / ${shots.length}</span>
      ${canOrder?'<button class="btn xs" data-order-toggle aria-expanded="false">调序</button>':''}
    </header>
    <nav aria-label="切换镜头">
      <button class="btn xs" data-skip="-1">上一镜</button><output data-film-index></output>
      <button class="btn xs" data-skip="1">下一镜</button>
    </nav>
    ${canOrder?`<div data-order-box hidden>
        <label><span data-order-from></span>移至<input class="ctl" data-order-slot type="number" min="1" max="${shots.length}" required step="1" inputmode="numeric" aria-label="目标镜号"></label>
        <button class="btn sm primary" data-apply-order>调整镜序</button>
      </div>`:''}
    <div data-lenses>${shots.map(s=>`<button data-shot="${s.shot_id}" title="${esc(s.summary||'未命名镜头')}">
      <b>${String(s.seq).padStart(2,'0')}</b><strong>${esc(s.summary||'未命名镜头')}</strong>
      <span class="${s.review_id?'':'film-warning'}">${s.review_id?'已签':s.binding?'待审':'缺片'} · ${timeLabel(s.duration_ms)}${s.transition!=='cut'?' · '+(transitions[s.transition]||''):''}</span>
      </button>`).join('')}</div>
    ${ready<shots.length?`<button class="btn xs" data-next-gap>定位待补审 · ${shots.length-ready}</button>`:''}
  </div>`;
}

// 只滚动镜序和时间线各自的容器。scrollIntoView 会连带滚动外层页面，打断输入。
export function revealShot(host) {
  const rail=host.querySelector('[data-lenses]');
  const current=rail?.querySelector('[aria-pressed=true]');
  if (!current) return;
  for (const axis of ['x','y']) {
    const [prop,offset,extent,size]=axis==='x' ? ['scrollLeft','offsetLeft','offsetWidth','clientWidth']
      : ['scrollTop','offsetTop','offsetHeight','clientHeight'];
    if (axis==='x' && rail.scrollWidth>rail.clientWidth) {
      rail.scrollLeft=current.offsetLeft+(current.offsetWidth-rail.clientWidth)/2;
      continue;
    }
    const end=current[offset]+current[extent]+4;
    if (end>rail[prop]+rail[size]) rail[prop]=end-rail[size];
    if (current[offset]<rail[prop]+4) rail[prop]=current[offset]-4;
  }
}

export function selectInReel(host, index, count) {
  const q = sel=>host.querySelector(sel);
  const lenses=q('[data-lenses]').children;
  q('[data-lenses] [aria-pressed=true]')?.setAttribute('aria-pressed','false');
  lenses[index].setAttribute('aria-pressed','true');
  q('[data-film-index]').textContent=`${index+1} / ${count}`;
  for (const step of host.querySelectorAll('[data-skip]')) {
    const next=index+Number(step.dataset.skip);
    step.disabled=next<0 || next>=count;
  }
  if (q('[data-order-box]')) {
    q('[data-order-box]').hidden=true;
    q('[data-order-toggle]').setAttribute('aria-expanded','false');
  }
  revealShot(host);
}

export function revealTime(host, keepCenter=false) {
  const area=host.querySelector('[data-beds]');
  const line=area?.querySelector('[data-pointer]');
  if (!line || line.hidden) return;
  const left=area.querySelector('.film-track b').offsetWidth;
  const x=line.getBoundingClientRect().left-area.getBoundingClientRect().left;
  const right=area.clientWidth;
  if (keepCenter || x<left+12 || x>right-18) area.scrollLeft+=x-(left+right)/2;
}

function overlap(a,b,transition) {
  if (transition!=='crossfade') return 0;
  const value=Math.min(300,Math.floor(a/4),Math.floor(b/4));
  return value>=80 ? value : 0;
}

// 对齐后端 composition.timing.placements，剪短一镜会同时影响进出两个叠化。
export function cutTiming(desk,shot,first,last,transition) {
  const i=desk.shots.indexOf(shot);
  const prev=desk.shots[i-1], next=desk.shots[i+1];
  const length=last-first;
  const incoming=overlap(prev?.duration_ms||0,length,transition);
  const outgoing=overlap(length,next?.duration_ms||0,next?.transition);
  const oldIn=prev ? prev.start_ms+prev.duration_ms-shot.start_ms : 0;
  const oldOut=next ? shot.start_ms+shot.duration_ms-next.start_ms : 0;
  const total=desk.total_ms+length-shot.duration_ms-incoming-outgoing+oldIn+oldOut;
  const effect=transition==='crossfade' ? incoming ? `叠化 ${incoming} ms`
    : prev?'不足 80 ms，按直切处理':'首镜无叠化' : transitions[transition];
  return {length,total,effect};
}
