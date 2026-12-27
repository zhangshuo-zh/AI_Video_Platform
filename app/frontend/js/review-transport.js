// 审核接口没有源帧率。以所选帧率的绝对帧格定位，避免连续步进时累计毫秒误差。
import { seekMedia } from './media-playback.js';

const rates = [8, 10, 12, 15, 16, 20, 24000/1001, 24, 25, 30000/1001, 30, 48, 50, 60000/1001, 60];
const rateLabel = rate => +rate.toFixed(3);

export function frameTools() {
  return `<div class="rv-frames" role="group" aria-label="逐帧检查" data-fluid-picks
    title="自动模式在播放后估测 A 的帧率，也可手动指定步进基准。变帧率视频请以时间码为准。">
    <div class="rv-frame-step">
      ${[['first','首帧'],['-1','上一帧'],['1','下一帧'],['last','尾帧']].map(([value,text])=>
        `<button class="btn xs" type="button" data-rv-frame="${value}">${text}</button>`).join('')}
    </div>
    <output data-rv-number aria-live="off"></output>
    <select class="ctl" data-rv-fps aria-label="逐帧步进基准" title="按所选帧率定位。变帧率视频请以时间码为准。">
      <option value="">${globalThis.HTMLVideoElement?.prototype?.requestVideoFrameCallback ? '自动估测' : '默认 24 fps'}</option>
      ${rates.map(rate=>`<option value="${rate}">${rateLabel(rate)} fps</option>`).join('')}
    </select>
    <select class="ctl" data-rv-rate aria-label="播放速度">
      ${[.25,.5,.75,1,1.25,1.5,2].map(r=>`<option value="${r}" ${r===1?'selected':''}>${r}×</option>`).join('')}
    </select>
  </div>`;
}

export function bindFrameTools(host,player,signal) {
  const fps = host.querySelector('[data-rv-fps]');
  const speed = host.querySelector('[data-rv-rate]');
  const counter = host.querySelector('[data-rv-number]');
  const steps = [...host.querySelectorAll('[data-rv-frame]')];
  let estimate = 0, frameRequest = null, previous, samples = [];
  const base = () => Number(fps.value) || estimate || 24;
  const count = () => !player.error && Number.isFinite(player.duration) && player.duration > 0
    ? Math.max(1, Math.ceil(player.duration * base() - .02)) : 0;
  const position = () => Math.min(count()-1, Math.floor(player.currentTime * base() + .0001));

  function update() {
    const total = count(), current = position();
    const label = fps.value ? '' : estimate ? '估测 ' + rateLabel(estimate) + ' fps · ' : '默认 24 fps · ';
    const basis = fps.value ? 'manual' : estimate ? 'estimated' : 'default';
    if (fps.dataset.basis!==basis || fps.dataset.base!==String(base())) {
      fps.dataset.basis = basis;
      fps.dataset.base = String(base());
    }
    const text = total ? `${label}${current + 1} / ${total} 帧` : '等待视频';
    if (counter.textContent!==text) counter.textContent = text;
    for (const b of steps) {
      const backwards = ['-1','first'].includes(b.dataset.rvFrame);
      b.disabled = !total || (backwards ? (b.dataset.rvFrame==='first' ? !player.currentTime : current <= 0)
        : (b.dataset.rvFrame==='last' ? current===total-1 && !player.ended : current>=total-1));
    }
    if (speed.disabled!==!total) speed.disabled = !total;
  }

  function move(action) {
    const total = count();
    if (!total) return;
    const index = action==='first' ? 0 : action==='last' ? total-1 : position() + Number(action);
    // 对准目标帧中间，首帧回到零。避免关键帧附近及毫秒取整后的批注落在上一帧。
    const time = index<=0 ? 0 : Math.min((index + .5)/base(), (index/base() + player.duration)/2);
    player.pause();
    seekMedia(player,time,signal);
    update();
  }
  for (const b of steps) b.onclick = () => move(b.dataset.rvFrame);

  // 只观察本来就在播放的 A，跳帧、拖动时重新取样。手动选择优先，不额外解码或请求文件。
  function stop() {
    if (frameRequest !== null) player.cancelVideoFrameCallback(frameRequest);
    frameRequest = previous = null;
    samples = [];
  }
  function observe() {
    if (fps.value || estimate || !player.requestVideoFrameCallback || player.paused || frameRequest!==null) return;
    frameRequest = player.requestVideoFrameCallback((_,meta)=>{
      frameRequest = null;
      if (previous && !player.seeking && meta.presentedFrames===previous.presentedFrames+1)
        samples.push(meta.mediaTime-previous.mediaTime);
      else samples = [];
      previous = meta;
      if (samples.length===6) {
        const mean = samples.reduce((a,b)=>a+b,0)/samples.length;
        const best = rates.reduce((a,b)=>Math.abs(mean*b-1)<Math.abs(mean*a-1) ? b : a);
        if (samples.every(delta=>Math.abs(delta*best-1)<.01)) {
          estimate = best;
          update();
        }
        samples.shift();
      }
      observe();
    });
  }
  player.addEventListener('playing',observe,{signal});
  for (const event of ['pause','seeking','error']) player.addEventListener(event,stop,{signal});
  signal.addEventListener('abort',stop,{once:true});
  fps.onchange = ()=>{stop();update();observe();};
  speed.onchange = ()=>{player.playbackRate=Number(speed.value);};
  player.addEventListener('ratechange',()=>{
    const value = String(player.playbackRate);
    if (![...speed.options].some(o=>o.value===value)) speed.add(new Option(value+'×', value));
    speed.value=value;
    speed.dispatchEvent(new Event('input'));
  },{signal});
  update();
  return update;
}
