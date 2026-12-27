/** 快速校时仅改编辑区中已选择的一个声音或字幕；保存仍交给工作版。 */
import { cueTime } from '../ui/review-cues.js';

export function bindFilmSync(host, {desk,state,cues,clip,modify,selectCue,monitor,note}) {
  host.querySelector('[data-sync-tools]')?.remove();
  const titles = state.tab==='titles';
  const cue = titles && cues[state.cue];
  const inspector = host.querySelector('[data-inspector]');
  if (!inspector?.querySelector('[data-write]') || !(cue || (state.tab==='sound' && clip))) return;
  const field = name=>inspector.querySelector(`[name="${name}"]`);
  const read = name=>field(name).valueAsNumber;
  const write = (name,value)=>{field(name).value=String(value);};
  const from = titles ? 0 : clip.start_ms-clip.offset_ms;
  const strip = document.createElement('div');
  strip.className='film-sync';
  strip.dataset.syncTools='';
  strip.setAttribute('role','group');
  strip.setAttribute('aria-label',titles?'字幕校时':'声音校时');
  strip.innerHTML=`<div class="film-sync-heading">
    <strong>${titles?'字幕 '+(state.cue+1)+' / '+cues.length:'声音 #'+clip.clip_id}</strong>
    <span data-sync-clock></span></div>
    <div class="film-sync-buttons">
      ${titles ? `<button class="btn sm" data-prev-cue ${state.cue>0?'':'disabled'}>上一条</button>
        <button class="btn sm" data-next-cue ${state.cue<cues.length-1?'':'disabled'}>下一条</button>` : ''}
      <button class="btn sm" data-align-playhead title="${titles?'保留字幕时长，将起点移至当前播放头':'将声音入点移至当前播放头'}">对齐播放头</button>
      <button class="btn sm" data-nudge="-100" aria-label="提前 100 毫秒">−100 ms</button>
      <button class="btn sm" data-nudge="100" aria-label="延后 100 毫秒">+100 ms</button>
      <button class="btn sm" data-find-sync>定位起点</button>
    </div><span role="status" data-sync-hint></span>`;
  host.querySelector('.film-layout').after(strip);
  const clock = strip.querySelector('[data-sync-clock]');
  const hint = strip.querySelector('[data-sync-hint]');
  const range = () => {
    const start = titles ? read('first') : from+read('offset');
    const duration = titles ? read('last')-start : clip.duration_ms || 0;
    const max = titles ? desk.total_ms-duration : Math.min(desk.total_ms-1,from+3600000);
    const valid = Number.isInteger(start) && Number.isInteger(duration) && start>=from && start<=max && (!titles || duration>0);
    return {start,duration,max,valid};
  };
  function explain() {
    const {start,duration,valid} = range();
    const end = start+duration;
    const overlap = titles && cue && cues.some(row=>row!==cue && row.start_ms<end && row.end_ms>start);
    const message = !valid ? (titles?'起止时间须在本集内，结束晚于开始。':'请核对偏移，入点须早于片尾。')
      : titles && (!cue.text.trim() || /\n\s*\n|-->/.test(cue.text.trim())) ? '请核对正文，不能留空、含空行或时间箭头。'
      : overlap ? '与其他字幕重叠，请检查叠字。'
      : !titles && !field('enabled').checked ? '当前为备选，未参与混音。'
      : end>desk.total_ms ? '部分声音超出片尾。' : '';
    clock.textContent = valid ? cueTime(start)+(duration?' – '+cueTime(end):'') : '时间待校正';
    hint.textContent = message;
    hint.hidden = !message;
    for (const button of strip.querySelectorAll('[data-nudge],[data-align-playhead],[data-find-sync]')) {
      button.disabled = !valid;
    }
  }
  strip.addEventListener('sync',explain);
  strip.onclick = event=>{
    const btn = event.target.closest('button');
    if (!btn || btn.disabled || host.inert) return;
    if (btn.hasAttribute('data-prev-cue')) return selectCue(state.cue-1);
    if (btn.hasAttribute('data-next-cue')) return selectCue(state.cue+1);
    const {start,duration,max,valid} = range();
    if (!valid) return;
    if (btn.hasAttribute('data-find-sync')) {
      if (!monitor()?.seek(start)) {
        if (!titles) return note('入点位于其他镜头或缺少画面。请先保存，再从时间线选择该声音。');
        selectCue(state.cue);
      }
      const viewer = host.querySelector('[data-monitor]');
      if (viewer?.getBoundingClientRect().bottom < 120) viewer.scrollIntoView({block:'center'});
      return;
    }
    const moved = btn.hasAttribute('data-nudge') ? start+Number(btn.dataset.nudge) : monitor()?.position();
    if (!Number.isInteger(moved)) return note('请先定位到剪辑段内。');
    const to = Math.max(from,Math.min(max,moved));
    if (to!==start) {
      if (titles) {
        write('first',to);
        write('last',to+duration);
      } else write('offset',to-from);
      modify();
    }
    if (moved!==to) note(titles?'已到分集边界，保持原字幕时长。':'已到声音偏移边界。');
    else if (to!==start) note('已将入点移至 '+cueTime(to)+'，保存后生效。');
  };
  explain();
}
