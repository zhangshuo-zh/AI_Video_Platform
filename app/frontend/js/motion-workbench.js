/** 镜头建议只更新本次预填。动作片段保留在原项目，预览和时长选择相互独立。 */
import { get, send } from './api.js';
import { escapeHtml } from './util.js';
import { store } from './store.js';

const esc = v => escapeHtml(String(v ?? ''));
const purposes = { timing: '节奏参考', review: '仅供观察', avoid: '反例' };
const library = plan => plan?.direction?.library || [];
const options = (plan, selected) => library(plan).map(m =>
  `<option value="${esc(m.code)}" ${selected === m.code ? 'selected' : ''}>${esc(m.title)}</option>`).join('');

export function clipForm(plan) {
  if (!library(plan).length) return '';
  return `<details class="sw-clip-form"><summary>收藏选段到项目动作库</summary>
    <div class="sr-row"><select class="ctl" id="sr-cue" aria-label="动作类型">${options(plan, plan.direction.default)}</select>
      <select class="ctl" id="sr-purpose" aria-label="参考用途"><option value="review">仅供观察</option>
        <option value="timing">节奏参考</option><option value="avoid">反例</option></select></div>
    <label>片段名与使用限制<input class="ctl" id="sr-label" maxlength="80" placeholder="例如　末步落地，手臂受遮挡"></label>
    <p class="hint">仅收藏帧区间，不复制原片。请确认素材可在本项目内使用。</p>
    <button type="button" id="sr-save-motion" class="btn sm">收藏当前选段</button></details>`;
}

export function clipShelf() {
  if (!store.can('job:read')) return '';
  return `<details class="sd-motion" data-motion-shelf><summary>项目动作库</summary>
    <p class="hint">在「局部返工」选择起止帧即可收藏。这里可预览本项目选段，只有节奏参考能带入时长。不会上传视频或绑定骨骼。</p>
    <div class="actions"><select class="ctl" aria-label="按动作筛选" data-motion-filter></select>
      <button type="button" class="btn xs" data-motion-refresh>刷新</button></div>
    <div data-motion-rows></div><button type="button" class="btn xs" data-motion-more hidden>下一页</button>
    <video data-motion-video hidden playsinline muted controls aria-label="动作选段预览"></video>
    <p data-motion-message class="hint" role="status"></p></details>`;
}

function cueHtml(cue, plan) {
  if (!cue) return '<p class="hint">可选择一个动作查看节拍和约束。</p>';
  return `<div class="sw-beats">${cue.beats.map((beat, i) => `<span>${i+1}　${esc(beat)}</span>`).join('')}</div>
    <p>${esc(cue.framing)}　·　${esc(cue.inspect)}</p>
    <p class="hint">正向追加　${esc(cue.positive)}</p>
    <p class="hint">${plan.direction.negative_active ? '负向合并　' + esc(cue.negative) : '此模板仅使用正向描述，负面词不会传给采样器。'}</p>`;
}

export function planHtml(plan) {
  if (!plan) return '';
  return `<section id="sw-video-plan" class="card u-mb-12" aria-label="视频生成建议"><div class="card-body">
    <div class="actions"><strong><span data-plan-name>推荐　${esc(plan.title)}</span></strong>
      ${plan.alternate ? `<select class="ctl" id="sw-route" aria-label="视频工作流">
        <option value="main">推荐方案</option><option value="alt">对照　${esc(plan.alternate.title)}</option></select>` : ''}
      <span class="hint" data-motion-size></span>
      ${store.can('job:submit') ? `<button type="button" class="btn sm" id="sw-apply-plan" ${plan.ready ? '' : 'disabled'}>按推荐预填</button>` : ''}</div>
    <div class="swi-plan-input" data-plan-input></div>
    <details class="swi-recipe"><summary>核对本次预填内容</summary>
      <p>正向提示词</p><pre data-plan-positive></pre>
      <p>负面提示词</p><pre data-plan-negative></pre>
      <p class="hint">此处仅预填。请在生成中心核对模型、参数和费用后再提交。</p></details>
    <p data-motion-reason>${esc(plan.reason)}</p>
    <div class="hint" data-motion-notes></div>
    ${plan.direction ? `<details class="sd-motion"><summary>动作与提示词　·　${esc(library(plan).find(c=>c.code===plan.direction.default)?.title || '选择动作')}</summary>
      ${plan.direction.split ? `<p>建议拆镜　${plan.direction.steps.map(m=>esc(m.title)+'（'+esc(m.framing)+'）').join(' → ')}</p>` : ''}
      <div class="actions"><select class="ctl" id="sw-cue" aria-label="本镜动作">
        <option value="">保留原词</option>${options(plan, plan.direction.default)}</select>
        <label><input type="checkbox" id="sw-motion" ${plan.direction.default && !plan.direction.split ? 'checked' : ''}> 预填时追加约束</label></div>
      <div data-motion-preview></div>
      <p class="hint">可切换动作和工作流。仅调整本次预填，分镜原词保留。</p></details>` : ''}
    <div class="actions" data-motion-timing hidden><span></span><button type="button" class="btn xs">还原分镜时长</button></div>
    ${clipShelf()}</div></section>`;
}

function bindShelf(host, shot, signal, setTiming) {
  if (!host) return;
  const q = name => host.querySelector(`[data-motion-${name}]`);
  const url = `/api/shots/${shot.shot_id}/segment-rework/motions`;
  const filter = q('filter'), rows = q('rows'), message = q('message'), video = q('video');
  filter.innerHTML = `<option value="">全部动作</option>${options(shot.video_plan)}`;
  const names = Object.fromEntries(library(shot.video_plan).map(c=>[c.code, c.title]));
  let seq = 0, next, items = [], selection;
  function reset() {
    selection = null;
    video.pause();
    video.hidden = true;
    if (video.hasAttribute('src')) { video.removeAttribute('src'); video.load(); }
  }
  async function load(before) {
    const stamp = ++seq;
    reset();
    rows.replaceChildren();
    message.textContent = '正在读取选段…';
    q('more').hidden = true;
    try {
      const query = new URLSearchParams({code: filter.value});
      if (before) query.set('before', before);
      const page = await get(url + '?' + query, { signal });
      if (stamp !== seq || signal.aborted) return;
      items = page.items;
      next = page.before;
      q('more').hidden = !next;
      message.textContent = items.length ? '' : '尚未收藏此类选段。';
      rows.innerHTML = items.map((r,i) => `<div class="sw-motion-row">
        <div><strong>${esc(r.label)}</strong><div class="hint">${esc(names[r.code])} · ${esc(purposes[r.purpose])} · #${r.job_id} · 第 ${r.start_frame+1}–${r.end_frame} 帧</div></div>
        <div class="actions"><button type="button" class="btn xs" data-watch="${i}">回看</button>
        ${setTiming && r.purpose === 'timing' && names[r.code] && store.can('job:submit') ? `<button type="button" class="btn xs" data-time="${i}">用此节奏</button>` : ''}
        ${store.can('job:submit') ? `<button type="button" class="btn xs" data-remove="${i}">移出</button>` : ''}</div>
        </div>`).join('');
    } catch (e) { if (stamp === seq && !signal.aborted) message.textContent = e.message; }
  }
  host.addEventListener('toggle', () => { if (host.open) load(); else reset(); }, { signal });
  filter.onchange = () => load();
  q('refresh').onclick = () => load();
  q('more').onclick = () => load(next);
  rows.addEventListener('click', async e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const { watch, time, remove } = btn.dataset;
    const item = items[Number(watch ?? time ?? remove)];
    if (!item) return;
    if (remove !== undefined) {
      if (!window.confirm('从本项目动作库移出该选段？原片会保留。')) return;
      btn.disabled = true;
      try {
        await send('DELETE', url + '/' + item.id, undefined, {signal});
        if (!signal.aborted) { setTiming?.(null, item.id); load(); }
      } catch (err) { message.textContent = err.message; btn.disabled = false; }
      return;
    }
    reset();
    selection = item;
    message.textContent = '正在核对原件…';
    video.hidden = false;
    video.onloadedmetadata = () => {
      if (selection !== item) return;
      video.currentTime = item.start_frame * item.fps_den / item.fps_num;
      if (time !== undefined) {
        if (setTiming(item)) message.textContent = '已带入动作与近似时长。可在上方核对并还原。';
        else message.textContent = '时长或动作不适用当前工作流。';
      } else message.textContent = '已定位选段，可使用播放器回看原片。';
      video.play().catch(()=>{});
    };
    video.src = url + '/' + item.id + '/source';
  }, { signal });
  video.addEventListener('timeupdate', () => {
    if (selection && video.currentTime >= selection.end_frame * selection.fps_den / selection.fps_num) {
      const end = selection.end_frame * selection.fps_den / selection.fps_num;
      selection = null; video.pause(); video.currentTime = end;
    }
  }, {signal});
  video.onerror = () => { if (selection) message.textContent = '来源已变化或不可用，请重新收藏。'; };
  signal.addEventListener('abort', reset, {once:true});
}

export function bindMotion(root, shot, signal) {
  const plan = shot.video_plan, panel = root.querySelector('#sw-video-plan');
  if (!panel || !plan) return () => null;
  const q = sel => panel.querySelector(sel);
  const select = q('#sw-cue'), include = q('#sw-motion'), route = q('#sw-route');
  let timing = null;
  function result() {
    const active = route?.value === 'alt' ? plan.alternate : plan;
    const cue = library(active).find(c => c.code === select?.value);
    const params = {...active.params};
    const block = active.workflow === 'ltx-av' ? 8 : 4;
    if (timing) params.frames = Math.max(1, Math.round(((timing.end_frame - timing.start_frame)
      * timing.fps_den / timing.fps_num * params.fps - 1) / block)) * block + 1;
    let prompt = active.prompt;
    if (include?.checked && cue) {
      if (!prompt.includes(cue.positive)) prompt += '\n' + cue.positive;
      if (active.workflow === 'wan-i2v') params.negative_prompt = cue.negative;
    }
    return {...active, route: plan.route, params, prompt, cue, ready: active.ready && params.frames <= 513};
  }
  function paint() {
    const p = result(), {width, height, frames, fps} = p.params;
    q('[data-plan-name]').textContent = (route?.value === 'alt' ? '对照　' : '推荐　') + p.title;
    q('[data-motion-size]').textContent = `${width} × ${height} · ${frames} 帧 · ${fps} fps · ${(frames/fps).toFixed(2)} 秒`;
    q('[data-plan-input]').textContent = [
      p.params.image ? '首帧已带入' : '未带首帧', p.params.last_frame_image ? '尾帧已带入' : '未带尾帧',
      p.params.steps && p.params.steps + ' 步', p.params.cfg != null && 'CFG ' + p.params.cfg,
    ].filter(Boolean).join('　·　');
    q('[data-plan-positive]').textContent = p.prompt || '未填写';
    q('[data-plan-negative]').textContent = p.params.negative_prompt || '本次不带入负面提示词';
    q('[data-motion-reason]').textContent = p.reason;
    q('[data-motion-notes]').innerHTML = p.notes.map(n=>`<div>${esc(n)}</div>`).join('');
    const btn = q('#sw-apply-plan');
    if (btn) { btn.disabled = btn.hasAttribute('aria-busy') || !p.ready; btn.textContent = route?.value === 'alt' ? '按对照预填' : '按推荐预填'; }
    if (select) {
      q('[data-motion-preview]').innerHTML = cueHtml(p.cue, p);
      include.disabled = !p.cue;
    }
    const t = q('[data-motion-timing]');
    t.hidden = !timing;
    t.querySelector('span').textContent = timing ? '参考节奏　' + timing.label : '';
  }
  if (select) select.onchange = () => { timing = null; include.checked = !!select.value; paint(); };
  if (route) route.onchange = () => { timing = null; paint(); };
  q('[data-motion-timing] button').onclick = () => { timing = null; paint(); };
  bindShelf(q('[data-motion-shelf]'), shot, signal, (item, removed) => {
    if (removed && timing?.id !== removed) return false;
    if (item && (!select || item.purpose !== 'timing')) return false;
    timing = item;
    if (item) {
      if (result().params.frames > 513) { timing = null; paint(); return false; }
      select.value = item.code;
      include.checked = true;
      select.closest('details').open = true;
    }
    paint();
    return true;
  });
  paint();
  return result;
}
