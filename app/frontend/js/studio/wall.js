/** 同一文件清单里的候选逐件展示。墙上只有私人标记，签字与采用须回原有入口。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { mediaFiles, reviewSelection } from '../review-media.js';
import { money, seconds } from '../production-units.js';
import { basis } from '../production-cost-view.js';
import { room, isTyping, moveFrame } from './room.js';
import { shelf } from './memory.js';

export function candidates(d) {
  return d.videos.jobs.flatMap(job => job.status !== 'succeeded' || !job.artifact_version ? [] :
    mediaFiles(job).filter(f => f.available).map(f => ({
      job, choice:{jobId:job.job_id, version:job.artifact_version, index:f.index},
    })));
}

function describeClip({job:j, choice:c}, decision, selected) {
  const m = j.meter;
  const cost = m ? `${esc(basis[m.basis] || '待核')} ${esc(m.currency || '')} ${money(m.cost_micros)} · ${seconds(m.execution_us)}` : '未提供计量';
  let params;
  try { params = JSON.parse(j.params); } catch { /* 早期版本 */ }
  const fields = Object.entries({width:'宽',height:'高',fps:'帧率',frames:'帧数',steps:'步数',seed:'种子',cfg:'CFG',duration:'时长'}).flatMap(([k,name]) =>
    ['number','string'].includes(typeof params?.[k]) ? [esc(name + ' ' + String(params[k]).slice(0,48))] : []);
  const state = decision === 'approved' && j.block_reason ? '需复核'
    : {approved:'已通过',rejected:'已驳回',returned:'已退回'}[decision] || '待签';
  const model = esc(m?.workflow || j.model || j.provider || '导入');
  return `<div class="rw-identity"><b>#${j.job_id} · 第 ${c.index+1} 件</b>
    <span class="rw-model" title="${model}">${model}</span>
    <span class="rw-state">${selected ? '当前' : state}</span></div>
    <small class="rw-meta">${model} · ${state} · 整单 ${cost}${fields.length ? '  /  '+fields.join(' · ') : ''}</small>`;
}

function shuffle(items) {
  const copy = items.slice();
  for (let i = copy.length - 1; i > 0; i--) {
    const other = Math.floor(Math.random() * (i + 1));
    [copy[i],copy[other]] = [copy[other],copy[i]];
  }
  return copy;
}

export function openWall(parent, d, clips, signal, choose, fps, {selected, time = 0, fpsBasis} = {}) {
  const ui = room(parent, '第 ' + d.setting.seq + ' 镜 · 选片墙', signal, 'r4-wall');
  if (!ui) return;
  const {body, close} = ui, uid = store.user.id;
  const blinded = new Map();
  const marks = new Map(clips.map(c => [c, shelf('rank', [uid,d.project_id,d.episode_id,d.shot_id,
    c.choice.jobId,c.choice.version,c.choice.index], {tab:true})]));
  const reasons = ['身份','动作','道具','构图','穿帮','节奏','其他'];
  const stepHint = `按 A 窗${fpsBasis === 'estimated' ? '估测' : fpsBasis === 'default' ? '默认' : ''} ${+fps.toFixed(3)} fps 步进`;
  ui.dialog.querySelector('h2').insertAdjacentHTML('afterend', '<span class="rw-note"></span>');
  body.innerHTML = `<div class="r4-controls rw-tools">
    <div>
      <select data-count aria-label="同屏数量"><option value="2">双窗</option><option value="4" selected>四窗</option></select>
      <button class="btn sm" data-blind aria-pressed="false">随机盲看</button>
      <button class="btn sm" data-meta aria-pressed="false">参数与费用</button>
    </div>
    <output data-tally></output>
    <div>
      <select data-filter aria-label="筛选私人标记"><option value="">全部</option><option>首选</option><option>备选</option><option>淘汰</option></select>
      <button class="btn sm" data-prev>上一组</button><output data-group></output><button class="btn sm" data-next>下一组</button>
    </div>
  </div><div class="r4-grid"></div>
  <div class="rw-empty" hidden>暂无符合筛选的候选 <button class="btn sm" data-clear>查看全部</button></div>
  <div class="r4-transport">
    <input type="range" min="0" max="1000" step="any" value="0" aria-label="统一进度">
    <div class="r4-controls"><button class="btn sm primary" data-play>同步播放</button>
    <button class="btn sm" data-frame="-1" title="${stepHint}">上一帧</button><button class="btn sm" data-frame="1" title="${stepHint}">下一帧</button>
    <select data-speed aria-label="播放倍速">${[.5,.75,1,1.5,2].map(n => `<option value="${n}" ${n === 1 ? 'selected' : ''}>${n}×</option>`).join('')}</select>
    <output data-time></output><span role="status"></span>
    <small>静音 · 同比例 · ${stepHint}<span> · 点击画面或按 1–4 放大</span></small></div>
  </div>`;
  const q = s => body.querySelector(s), grid = q('.r4-grid'), range = q('input'), play = q('[data-play]');
  const count = q('[data-count]'), filter = q('[data-filter]'), speed = q('[data-speed]');
  const status = q('[role=status]'), blind = q('[data-blind]');
  const meta = q('[data-meta]'), tally = q('[data-tally]');
  // 只在首次从审核页进入时还原精确时间，切组仍从头放映。
  let start;
  let sorted = clips, offset = 0, hidden = false, playing = false, frame, attempt = 0, videos = [], page;
  const size = () => Number(count.value);
  const ready = v => v.readyState >= 1 && Number.isFinite(v.duration) && v.duration > 0 && !v.error;
  function summarize() {
    if (hidden) {
      tally.textContent = '隐藏来源与旧标记 · 揭晓后可审核';
      return;
    }
    const counts = {首选:0, 备选:0, 淘汰:0};
    marks.forEach(mark => {
      const rank = mark.read()?.rank;
      if (Object.hasOwn(counts, rank)) counts[rank]++;
    });
    tally.textContent = Object.entries(counts).map(([rank,n]) => rank + ' ' + n).join('　');
  }
  function pause() {
    attempt++;
    playing = false;
    cancelAnimationFrame(frame);
    videos.forEach(v => v.pause());
    play.textContent = '同步播放';
  }
  ui.signal.addEventListener('abort', pause, {once:true});
  document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); }, {signal:ui.signal});
  function position(v, ratio) {
    if (!ready(v)) return;
    const target = ratio * v.duration;
    // 重排与首次播放都从零开始。重复设置 currentTime 会让已解码的首帧再次进入 seeking。
    if (v.currentTime !== target) v.currentTime = target;
  }
  function jump(ratio) {
    pause();
    start = 0;
    range.value = ratio * 1000;
    videos.forEach(v => position(v,ratio));
    showTime();
  }
  function showTime() {
    const v = videos[0];
    q('[data-time]').value = v && ready(v) ? v.currentTime.toFixed(2) + ' / ' + v.duration.toFixed(2) + ' s' : '';
  }
  function tick() {
    if (!playing) return;
    const first = videos[0], fraction = first.currentTime / first.duration;
    range.value = fraction * 1000;
    showTime();
    if (first.ended || fraction >= 1) return jump(1);
    if (videos.some(v => v.error || (v.paused && !v.ended) || (!v.ended && v.readyState < 2))) {
      pause();
      status.textContent = '候选缓冲中或已暂停，可稍后继续。';
      return;
    }
    for (const v of videos.slice(1)) {
      const desired = v.duration * fraction;
      if (!v.seeking && Math.abs(v.currentTime - desired) > .1) v.currentTime = desired;
    }
    frame = requestAnimationFrame(tick);
  }
  async function toggle() {
    if (playing) return pause();
    if (!videos.length || !videos.every(ready)) {
      status.textContent = '请等全部视频可用，或切换组。';
      return;
    }
    jump(Number(range.value) >= 999 ? 0 : Number(range.value)/1000);
    const token = ++attempt;
    playing = true;
    play.textContent = '全部暂停';
    status.textContent = '';
    try {
      await Promise.all(videos.map(v => {
        v.muted = true;
        v.playbackRate = Math.max(.25,Math.min(4,Number(speed.value) * v.duration / videos[0].duration));
        return v.play();
      }));
      if (token === attempt) tick();
    } catch (error) {
      if (token !== attempt) return;
      pause();
      status.textContent = error?.name === 'NotAllowedError'
        ? '浏览器阻止了同步播放，已全部暂停。请点击同步播放重试。'
        : '同步播放失败，已全部暂停。可改为双窗或单片审核。';
    }
  }
  function step(direction) {
    if (!videos.length || !videos.every(ready)) {
      status.textContent = '请等全部视频可用，或切换组。';
      return;
    }
    pause();
    moveFrame(videos[0], direction, fps);
    jump(videos[0].currentTime / videos[0].duration);
  }
  function describe(clip) {
    const item = reviewSelection(clip.job,clip.choice,d.review.signs);
    return describeClip(clip,item.sign?.decision,clip === selected);
  }
  function reveal() {
    blind.setAttribute('aria-pressed', String(hidden));
    blind.textContent = hidden ? '揭晓来源' : '随机盲看';
    ui.dialog.querySelector('.rw-note').textContent = hidden ? '盲看 · 只改所选标记' : '本标签页私选 · 不签字';
    filter.disabled = meta.disabled = hidden;
    summarize();
    [...grid.querySelectorAll('article')].forEach((card,i) => {
      const info = card.querySelector('.r4-info');
      info.innerHTML = hidden ? '' : describe(page[i]);
      card.toggleAttribute('data-current',!hidden && selected === page[i]);
      card.querySelector('.r4-decide').hidden = hidden;
      if (!hidden) {
        const [rank,reason] = card.querySelectorAll('select'), saved = marks.get(page[i]).read();
        rank.value = saved?.rank || '';
        reason.value = saved?.reason || '';
        card.dataset.rank = rank.value;
        for (const control of [rank,reason]) control.dispatchEvent(new Event('input',{bubbles:true}));
      }
    });
  }
  function zoom(i) {
    const card = grid.children[i];
    if (!card) return;
    const grow = !card.classList.contains('r4-grow');
    [...grid.children].forEach(other => {
      other.hidden = grow && other !== card;
      other.classList.toggle('r4-grow', grow && other === card);
      other.querySelector('[data-zoom]').setAttribute('aria-pressed', String(grow && other === card));
    });
    card.querySelector('[data-zoom]').focus({preventScroll:true});
    card.scrollIntoView({block:'nearest'});
  }
  function load(initialTime = 0) {
    pause();
    start = initialTime;
    videos.forEach(v => { v.removeAttribute('src'); v.load(); });
    range.value = 0;
    status.textContent = '';
    const matching = sorted.filter(c => !filter.value || marks.get(c).read()?.rank === filter.value);
    offset = Math.min(offset, Math.max(0, Math.ceil(matching.length/size()) - 1) * size());
    page = matching.slice(offset,offset+size());
    grid.replaceChildren();
    q('[data-prev]').disabled = offset === 0;
    q('[data-next]').disabled = offset + size() >= matching.length;
    q('[data-group]').value = matching.length ? (offset+1) + '–' + (offset+page.length) + ' / ' + matching.length : '尚无标记';
    q('.rw-empty').hidden = matching.length > 0;
    videos = page.map((clip,i) => {
      const label = String.fromCharCode(65+i);
      const card = document.createElement('article');
      card.innerHTML = `<button class="r4-lens" aria-pressed="false" data-zoom aria-label="放大或还原候选 ${label}"><span>${label}</span>
        <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10V4h6M14 4h6v6M20 14v6h-6M10 20H4v-6"/></svg>
        <video muted playsinline preload="metadata" disablepictureinpicture></video></button>
        <div class="rw-actions"><div class="r4-info"></div><div class="r4-controls">
        <select aria-label="${label} 私人标记"><option value="">未定</option><option>首选</option><option>备选</option><option>淘汰</option></select>
        <select aria-label="${label} 原因"><option value="">原因</option>${reasons.map(t => '<option>'+t+'</option>').join('')}</select>
        <span class="r4-decide"><button class="btn xs" data-view>审核</button> <button class="btn xs" data-cut>对比与采用</button></span></div></div>
        <div class="rw-error" hidden><small role="alert">视频不可用</small> <button class="btn sm" data-retry-video>重试</button></div>`;
      grid.append(card);
      const v = card.querySelector('video');
      const error = card.querySelector('.rw-error');
      v.muted = true;
      v.onerror = () => {
        if (!v.isConnected || !v.hasAttribute('src')) return;
        pause();
        error.hidden = false;
        status.textContent = label + ' 窗读取失败，请重试或切换组。';
      };
      card.querySelector('[data-retry-video]').onclick = () => {
        if (!v.isConnected) return;
        pause();
        error.hidden = true;
        status.textContent = '';
        v.src = api.jobArtifactUrl(clip.choice.jobId, clip.choice.index);
        card.querySelector('[data-zoom]').focus({preventScroll:true});
      };
      v.onloadedmetadata = () => {
        if (!v.isConnected || !ready(v)) return;
        if (i === 0 && start > 0) {
          jump(Math.min(1,start/v.duration));
        } else {
          position(v,Number(range.value)/1000);
          showTime();
        }
      };
      v.src = api.jobArtifactUrl(clip.choice.jobId, clip.choice.index);
      const [rank, reason] = card.querySelectorAll('select');
      const mark = marks.get(clip), old = hidden ? blinded.get(clip) : mark.read();
      rank.value = old?.rank || '';
      reason.value = old?.reason || '';
      card.dataset.rank = rank.value;
      rank.onchange = reason.onchange = event => {
        const value = {rank:rank.value,reason:reason.value};
        if (hidden) {
          // 旧标记看不到，改动一项时不可误清空另一项。只展示本轮亲自设置的字段。
          blinded.set(clip,{...value});
          const other = event.target === rank ? 'reason' : 'rank';
          value[other] = mark.read()?.[other] || '';
        }
        const ok = mark.write(value.rank || value.reason ? value : null);
        card.dataset.rank = rank.value;
        summarize();
        if (filter.value && rank.value !== filter.value) {
          load();
          const control = filter.closest('.fv-pick')?.querySelector('.fv-pick-btn') || filter;
          control.focus({preventScroll:true});
        }
        status.textContent = ok ? '标记已暂存' : '仅当前页面保留标记';
      };
      card.querySelector('[data-zoom]').onclick = () => zoom(i);
      const view = compare => {
        if (hidden || signal.aborted || !card.isConnected) return;
        const at = ready(v) ? v.currentTime : 0;
        close();
        choose(clip,compare,at);
      };
      card.querySelector('[data-view]').onclick = () => view(false);
      card.querySelector('[data-cut]').onclick = () => view(true);
      return v;
    });
    reveal();
    showTime();
    play.disabled = range.disabled = speed.disabled = !videos.length;
    body.querySelectorAll('[data-frame]').forEach(b => b.disabled = !videos.length);
  }
  count.onchange = filter.onchange = () => { offset = 0; load(); };
  q('[data-clear]').onclick = () => {
    filter.value = '';
    filter.onchange();
    filter.focus();
  };
  meta.onclick = () => {
    meta.setAttribute('aria-pressed', String(grid.classList.toggle('rw-details')));
  };
  blind.onclick = () => {
    hidden = !hidden;
    if (!hidden) return reveal();
    blinded.clear();
    sorted = shuffle(clips);
    filter.value = '';
    offset = 0;
    load();
  };
  q('[data-next]').onclick = () => { offset += size(); load(); };
  q('[data-prev]').onclick = () => { offset = Math.max(0,offset-size()); load(); };
  play.onclick = toggle;
  speed.onchange = () => { if (playing) { pause(); toggle(); } };
  range.oninput = () => jump(Number(range.value)/1000);
  body.querySelectorAll('[data-frame]').forEach(b => b.onclick = () => step(Number(b.dataset.frame)));
  ui.dialog.addEventListener('keydown', e => {
    if (isTyping(e) || e.shiftKey) return;
    if (e.code === 'Space') toggle();
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') step(e.key === 'ArrowLeft' ? -1 : 1);
    else if (/^[1-4]$/.test(e.key)) zoom(Number(e.key)-1);
    else return;
    e.preventDefault();
  });
  load(time);
}
