/** 两个已导出版本按成片时间码对照。B 只读，始终由 A 驱动，不切换交付对象。 */
import { api } from './api.js';
import { linkMedia } from './ui/media-link.js';
import { cueTime } from './ui/review-cues.js';
import { releaseMedia } from './video-frames.js';
import { store } from './store.js';

export function filmCompare(panel, d, signal) {
  const root = panel.closest('[data-composition-id]');
  const screen = root?.querySelector('.fp-view');
  const a = screen?.querySelector('.cp-video');
  const button = panel.querySelector('[data-fp-compare]');
  if (!a || !button) return;
  const info = panel.querySelector('[data-fp-info]');
  const source = panel.querySelector('[data-cut-other]');
  const latest = [...source.options].slice(1).filter(o=>o.dataset.playable==='true').sort((x,y)=>Number(y.dataset.version)-Number(x.dataset.version));
  const fallback = latest.find(o=>Number(o.dataset.version)<d.version) || latest[0];
  let controller, b, linked, control, originalControls;
  const current = () => source.value ? latest.find(o=>o.value===source.value) : fallback;
  function label() {
    const option = current();
    button.hidden = !option;
    if (!option) return;
    button.textContent = !controller ? `画面对比 · v${option.dataset.version}` : linked ? '退出画面对比' : '取消加载';
    button.setAttribute('aria-pressed',String(!!linked));
  }
  function close(text='') {
    if (controller) {
      controller.abort();
      controller=null;
      linked?.dispose();
      if (b) releaseMedia(b);
      control.remove();
      screen.querySelector('[data-fp-b]').remove();
      screen.querySelector('[data-fp-a]').remove();
      screen.classList.remove('fp-pair','fp-wipe');
      screen.style.removeProperty('--fp-split');
      a.controls=originalControls;
      b=linked=control=null;
    }
    info.textContent=text;
    label();
  }
  async function compare() {
    const option=current();
    if (controller) return close();
    if (!option || !panel.isConnected || signal.aborted || !store.can('job:read')) return;
    if (!source.value) {
      source.value=option.value;
      source.dispatchEvent(new Event('input'));
      source.dispatchEvent(new Event('change',{bubbles:true}));
    }
    const id=Number(option.value);
    const version=Number(option.dataset.version);
    const job=Number(option.dataset.job);
    const user=store.user?.id;
    controller=new AbortController();
    const own=controller.signal;
    const active=()=>!own.aborted && !signal.aborted && panel.isConnected && store.currentId===d.project_id &&
      store.user?.id===user && store.can('job:read') && Number(source.value)===id;
    label();
    originalControls=a.controls;
    a.pause();
    screen.insertAdjacentHTML('beforeend',`<span data-fp-a>A　v${d.version}</span><div data-fp-b><span>B　v${version}</span></div>`);
    control=document.createElement('div');
    control.className='fp-inspect';
    screen.after(control);
    control.innerHTML=`<span class="hint" role="status">正在核对第 ${version} 版…</span>
      <button class="btn sm" type="button" data-fp-close>退出对比</button>`;
    const q=s=>control.querySelector(s);
    q('[data-fp-close]').onclick=()=>close();
    const fail=text=>{if(!own.aborted) close(active()?text:'');};
    try {
      const other=await api.composition(id,{signal:own});
      if (!active()) return fail('');
      if (other.id!==id || other.project_id!==d.project_id || other.episode_id!==d.episode_id ||
          other.version!==version || other.id===d.id || (job && other.job_id!==job))
        return fail('对照版本与本集不符，请重新选择。');
      if (!other.artifact_url || other.status!=='succeeded') return fail('该版还没有可播放的成片，可先核对剪辑差异。');
      b=document.createElement('video');
      b.playsInline=true;
      b.muted=true;
      b.preload='auto';
      b.setAttribute('aria-label',`对照版 v${version}`);
      screen.querySelector('[data-fp-b]').prepend(b);
      const onError=()=>fail('无法播放该版本，请检查文件或重新点击画面对比。');
      for (const video of [a,b]) video.addEventListener('error',onError,{signal:own});
      b.addEventListener('loadeddata',()=>{
        if (!active()) return fail('');
        if (a.error) return onError();
        screen.classList.add('fp-pair');
        control.insertAdjacentHTML('afterbegin',`
          <button type="button" class="btn sm" aria-pressed="true" data-fp-pair>并排</button>
          <button type="button" class="btn sm" aria-pressed="false" data-fp-wipe>划像</button>
          <label hidden>分界<input aria-label="A 与 B 分界" type="range" min="0" max="100" value="50"></label>
          <button type="button" class="btn sm" data-fp-hear="a">听 A</button>
          <button type="button" class="btn sm" data-fp-hear="b">听 B</button>
          <button type="button" class="btn sm" data-fp-hear="mute">静音</button>`);
        a.controls=false;
        const status=q('[role=status]');
        const note=()=>{status.textContent=`按成片时间联播 · B ${cueTime(b.duration*1000)} · 以短版为限`;};
        const muted=a.muted;
        linked=linkMedia(a,b,{signal:own,onError,
          onStop:()=>{status.textContent='已到共同片尾，退出对比可看完整 A。';}});
        label();
        note();
        const hear=choice=>{
          linked.hear(choice);
          for (const btn of control.querySelectorAll('[data-fp-hear]'))
            btn.setAttribute('aria-pressed',String(btn.dataset.fpHear===choice));
        };
        for (const btn of control.querySelectorAll('[data-fp-hear]')) btn.onclick=()=>hear(btn.dataset.fpHear);
        hear(muted?'mute':'a');
        const mode=wipe=>{
          screen.classList.toggle('fp-wipe',wipe);
          q('label').hidden=!wipe;
          q('[data-fp-wipe]').setAttribute('aria-pressed',String(wipe));
          q('[data-fp-pair]').setAttribute('aria-pressed',String(!wipe));
        };
        q('[data-fp-pair]').onclick=()=>mode(false);
        q('[data-fp-wipe]').onclick=()=>mode(true);
        q('input').oninput=event=>screen.style.setProperty('--fp-split',event.target.value+'%');
        // 两路播放在同一个用户手势里发出，避免移动端拒绝延迟启动有声 B。
        a.addEventListener('fp-play',event=>{event.preventDefault();linked.play();},{signal:own});
        a.addEventListener('play',note,{signal:own});
        // 暂停拖到较短 B 的片尾之后，保持 A 在目标位置，明确标记 B 已结束。
        a.addEventListener('seeked',()=>{
          if (a.currentTime>b.duration) status.textContent='B 已到片尾，画面停留在最后一帧。';
          else note();
        },{signal:own});
        screen.scrollIntoView({block:'nearest'});
      },{signal:own,once:true});
      b.src=other.artifact_url;
    } catch (error) { fail(error.message || '无法读取对照版，请重新选择。'); }
  }
  button.onclick=compare;
  source.addEventListener('change',()=>close(),{signal});
  signal.addEventListener('abort',()=>close(),{once:true});
  label();
}
