/** 以原始长度和本版剪点预演相对延迟。尾音截断可保存，已入混起点越界不可保存。 */
import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { levelChange, saveLevels } from './audio-editor.js';

export function stamp(ms) {
  return `${Math.floor(ms/60000)}:${String(Math.floor(ms/1000)%60).padStart(2,'0')}.${String(ms%1000).padStart(3,'0')}`;
}

export function editLevel(open,c,ctx) {
  if (!c || c.status!=='ready') return;
  const writable = ctx.canWrite && store.can('audio:write');
  const disabled = writable ? '' : 'disabled';
  const anchor = c.kind !== 'music' && c.shot_id ? `第 ${c.shot_seq} 镜起点` : '片头';
  const base = c.start_ms - c.offset_ms;
  const total = ctx.desk.total_ms;
  const form = open(`${c.kind_label} · #${c.id} ${c.speaker}`,`
    <p class="mix-text">${esc(c.text)}</p>
    <label class="au-check"><input name="enabled" type="checkbox" ${c.mix_enabled?'checked':''} ${disabled}>
      参与混音 <small>取消后保留为备选</small></label>
    <div class="mix-times">
      <span>${anchor}<b>${stamp(base)}</b></span>
      <span>原长<b>${c.duration_ms?stamp(c.duration_ms):'待确认'}</b></span>
      <span>片尾<b>${total?stamp(total):'待确认'}</b></span>
    </div>
    <div class="mix-step">
      <label for="mix-delay">相对${anchor}延迟（秒）</label>
      <input id="mix-delay" name="delay" class="ctl" type="number" min="0" max="3600" step="0.001" inputmode="decimal"
        value="${c.offset_ms/1000}" required aria-describedby="mix-fit" ${disabled}>
      ${writable?`<button type="button" class="btn sm" data-delay-step="-100" aria-label="延迟减少 100 毫秒">−0.1</button>
        <button type="button" class="btn sm" data-delay-step="100" aria-label="延迟增加 100 毫秒">+0.1</button>
        <button type="button" class="btn sm" data-delay-step="0">归零</button>`:''}
    </div>
    <div id="mix-fit" role="status"></div>
    <div class="mix-gain">
      <label for="mix-db">片段增益（dB）</label>
      <input type="range" min="-60" max="12" step="any" aria-label="拖动调整片段增益" data-mix-gain ${disabled}>
      <input id="mix-db" name="gain" class="ctl" type="number" min="-60" max="12" step="any"
        value="${c.clip_gain_db}" required ${disabled}>
      ${writable?'<button type="button" class="btn sm" data-mix-unity>归零</button>':''}
    </div>
    <p class="hint">增益范围 −60 至 +12 dB。${writable?'保存后可在时间线上试听，不改已有成片。':'当前账号仅可查看。'}</p>`,
    writable ? async values => {
      const offset = Math.round(Number(values.get('delay'))*1000);
      if (!store.can('audio:write')) throw Error('当前账号不能修改混音，请重新加载');
      if (values.has('enabled') && total && base+offset>=total) throw Error('声音入点需要早于片尾');
      const change=levelChange(c,values.has('enabled'),offset,Number(values.get('gain')));
      await saveLevels(ctx,[change]);
    } : null, ['level', ctx.episode.id, c.id, c.mix_revision ?? c.revision]);
  if (!form) return;
  const delay=form.elements.namedItem('delay'), gain=form.elements.namedItem('gain');
  const enabled=form.elements.namedItem('enabled');
  const fit=form.querySelector('#mix-fit'), slider=form.querySelector('[data-mix-gain]');
  const steps=form.querySelectorAll('[data-delay-step]');
  function update() {
    if (Number.isFinite(gain.valueAsNumber)) {
      slider.value=gain.value;
      slider.setAttribute('aria-valuetext',gain.value+' dB');
    }
    delay.setCustomValidity('');
    const offset=Math.round(delay.valueAsNumber*1000);
    for (const b of steps) {
      const step=Number(b.dataset.delayStep);
      b.disabled=step!==0 && (!Number.isFinite(offset) || offset+step<0 || offset+step>3600000);
    }
    const invalid=!Number.isFinite(offset) || !delay.validity.valid;
    const start=base+offset, end=start+c.duration_ms;
    const beyond=!!total && start>=total;
    const tail=total && c.duration_ms && end>total ? end-total : 0;
    fit.classList.toggle('mix-warning',invalid || beyond || !!tail || !c.duration_ms);
    if (invalid) {
      fit.textContent='延迟为 0 到 3600 秒，最多三位小数。';
      return;
    }
    const summary=enabled.checked?'入点 ':'备选 · 预计入点 ';
    const warning=beyond?'入点须早于片尾':!c.duration_ms?c.error||'时长待确认'
      :tail?`片尾将截去 ${tail} ms`:'';
    fit.textContent=summary+stamp(start)+(c.duration_ms?' → '+stamp(end):'')+(warning?' · '+warning:'');
    if (beyond && enabled.checked) delay.setCustomValidity('声音入点需要早于片尾');
  }
  function set(input,value) {
    input.value=String(value);
    input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  if (writable) {
    slider.oninput=()=>set(gain,Math.round(slider.valueAsNumber*10)/10);
    for (const b of steps) b.onclick=()=>{
      const step=Number(b.dataset.delayStep);
      set(delay,step?(Math.round(delay.valueAsNumber*1000)+step)/1000:0);
    };
    form.querySelector('[data-mix-unity]').onclick=()=>set(gain,0);
    form.addEventListener('input',update);
  }
  update();
}
