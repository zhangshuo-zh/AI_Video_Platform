import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { timelineMedia } from '../timeline-media.js';
import { sampleVideoFrame } from '../video-frames.js';
import { seekMedia } from '../media-playback.js';
import { shelf } from './memory.js';
import { cutChecks } from './cuts.js';

const time = ms => (ms/1000).toFixed(3)+'s';
const audio = {dialogue:'对白', narration:'旁白', sfx:'音效', music:'音乐',original:'原声'};
const issue = {picture:'画面',sound:'声音',sync:'同步',timing:'节奏'};
const finite = n => Number.isFinite(n) && n >= 0;

export function trackData(d, blocks, issues = []) {
  const length = [d.duration_ms,d.total_duration_ms,blocks.at(-1)?.end].find(n => finite(n) && n>0) || 0;
  const lanes = new Map(), warnings = [];
  const add = (name,start,end,label,kind='',shot=null) => {
    if (!finite(start) || !finite(end) || start >= length || end <= start) {
      warnings.push(name+' · '+label+' 时间不可用');
      return;
    }
    if (end > length + 1) warnings.push(name+' · '+label+' 超出片尾 '+time(end-length));
    if (!lanes.has(name)) lanes.set(name,[]);
    lanes.get(name).push({start,end:Math.min(end,length),label,kind,shot});
  };
  for (const {shot:s,start,end} of blocks) {
    const media = timelineMedia(s.video);
    if (!(s.duration_ms > 0)) warnings.push('第 '+s.seq+' 镜缺少实长，位置为历史时间线估算');
    add('画面',start,end,'镜 '+s.seq+' · '+media.label+' · '+time(end-start),media.track,s);
  }
  for (const a of d.audio || []) {
    const label = a.speaker || audio[a.kind] || '音频';
    add(audio[a.kind] || '其他音频',a.start_ms,a.start_ms+a.duration_ms,label,'audio');
  }
  const included = !d.subtitles?.length;
  const cues = included ? d.timeline?.package_cues : d.subtitles.flatMap(s => s.cues || []);
  for (const c of cues || []) add(included ? '随包字幕' : '烧录字幕',c.start_ms,c.end_ms,c.text || '字幕','titles');
  for (const m of issues) {
    const name = m.resolved_at ? '已解决' : '待解决';
    const label = '#'+m.id+' · '+(issue[m.subject]||'标注')+' '+m.note;
    if (m.end_ms == null && finite(m.start_ms) && m.start_ms <= length) {
      if (!lanes.has(name)) lanes.set(name,[]);
      lanes.get(name).push({start:m.start_ms,end:m.start_ms,label,kind:'issue'});
    } else add(name,m.start_ms,m.end_ms,label,'issue');
  }
  return {lanes,length,warnings};
}

// 每条轨道内按时间分层，叠化、同一时间的拟音和重叠批注不会互相盖住。
export function stack(items,minSpan=0,length=Infinity) {
  const ends = [];
  return items.slice().sort((a,b) => a.start-b.start).map(item => {
    // 片尾批注的按钮会向左收进轨道，定位仍用原始时间。
    const left = Math.min(item.start,length-minSpan);
    let level = ends.findIndex(n => n <= left);
    if (level < 0) level = ends.length;
    ends[level] = Math.max(item.end,left+minSpan);
    return {...item,level};
  });
}

export function bindTimeline(host,d,review,blocks,video,play,release,signal) {
  if (!blocks.length) return;
  const parent = host.querySelector('.cp-preview');
  if (!parent) return;
  const detail = document.createElement('details');
  detail.className = 'r4-film';
  detail.innerHTML = '<summary>精看时间线 · 问题与变化复核</summary>';
  parent.after(detail);
  const owner = store.user.id;
  const valid = () => !signal.aborted && detail.isConnected && store.currentId === d.project_id && store.user?.id === owner;
  const box = shelf('film',[owner,d.project_id,d.episode_id,d.id,d.job_id,d.sha256],{limit:24});
  let initialized = false, refresh, reader;
  detail.ontoggle = () => {
    if (!detail.open) { reader?.abort(); return; }
    if (initialized) return refresh?.();
    initialized = true;
    const prior = d.sha256 && box.read();
    detail.insertAdjacentHTML('beforeend',`<div class="r4-controls">
      <label>缩放 <input type="range" aria-label="时间线缩放" min="1" max="16" value="1"></label>
      <button class="btn xs" data-center>定位播放头</button><button class="btn xs" data-last hidden>回到上次位置</button>
      <button class="btn xs" data-read hidden>更新问题</button><span class="hint" role="status"></span></div>
      <div class="r4-scroll" tabindex="0" aria-label="横向滚动查看各轨"><div class="r4-strip"></div></div>
      <div class="r4-controls"><output>点轨道定位播放器</output><button class="btn xs" data-peek hidden>查看本镜中帧</button></div>
      <div data-still></div><div class="hint" data-gaps></div><div data-checks></div>`);
    const q = s => detail.querySelector(s);
    const area = q('.r4-scroll'), strip = q('.r4-strip'), zoom = q('input'), status = q('[role=status]');
    const peek = q('[data-peek]'), last = q('[data-last]');
    const {length} = trackData(d,blocks);
    if (!length) { status.textContent = '本版时长不可用，无法定位。'; return; }
    let selected, items, marker;
    const percent = ms => (100*ms/length)+'%';
    const position = () => {
      if (!valid() || !detail.open || !marker) return;
      marker.style.left = percent(Math.min(length,Math.max(0,video.currentTime*1000)));
    };
    function save() {
      if (valid() && d.sha256 && video.readyState && detail.open)
        box.write({time:video.currentTime,scale:Number(zoom.value)});
    }
    function center() {
      area.scrollLeft = marker.offsetLeft - area.clientWidth/2;
    }
    function magnify() {
      strip.style.width = (100*Number(zoom.value))+'%';
      center();
    }
    function seek(ms) {
      video.pause();
      release();
      seekMedia(video,ms/1000,signal);
    }
    // 只观察与轨道等宽的标尺，批注换行改变轨高不会再次触发。保留选中项与焦点。
    let observer, drawnWidth;
    const width = () => observer ? Math.max(660,strip.clientWidth) : 660;
    function layout(segments) {
      const issues = segments[0]?.kind === 'issue';
      const rows = stack(segments,issues ? 46*length/drawnWidth : 0,length);
      const levels = rows.reduce((n,r) => Math.max(n,r.level+1),0);
      return {issues,rows,levels};
    }
    if (window.ResizeObserver) {
      observer = new ResizeObserver(() => {
        if (!valid() || !detail.open) return;
        const next = width();
        if (drawnWidth === next) return;
        drawnWidth = next;
        for (const lane of strip.querySelectorAll('[data-issue-lane]')) {
          const buttons = [...lane.querySelectorAll('[data-time-index]')];
          const {rows,levels} = layout(buttons.map(b => items[b.dataset.timeIndex]));
          rows.forEach(({level},i) => { buttons[i].style.top = 'calc(var(--rh) * '+level+')'; });
          lane.style.height = 'calc(var(--rh) * '+levels+')';
        }
      });
      signal.addEventListener('abort',() => observer.disconnect(),{once:true});
    }
    function draw(notes) {
      if (selected?.kind === 'issue') {
        selected = null;
        q('output').value = '点轨道定位播放器';
      }
      const {lanes,warnings} = trackData(d,blocks,notes);
      observer?.disconnect();
      drawnWidth = width();
      items = [];
      strip.innerHTML = '<div class="r4-ruler">'+Array.from({length:10},(_,i) =>
        `<span>${(length*i/10000).toFixed(1)}s</span>`).join('')+'</div>'+
        [...lanes].map(([name,segments]) => {
          const {issues,rows,levels} = layout(segments);
          const buttons = rows.map(r => {
            const i = items.push(r)-1;
            const description = name+' · '+r.label+' · '+time(r.start)+(r.end>r.start ? ' – '+time(r.end) : '');
            const left = r.kind === 'issue' ? 'min('+percent(r.start)+',100% - var(--rh))' : percent(r.start);
            return `<button type="button" class="r4-seg" data-kind="${r.kind}" data-time-index="${i}"
              style="left:${left};width:${percent(r.end-r.start)};top:calc(var(--rh) * ${r.level})"
              title="${esc(description)}" aria-label="${esc(description)}">${esc(r.label)}</button>`;
          });
          return `<div class="r4-lane" ${issues ? 'data-issue-lane' : ''} style="height:calc(var(--rh) * ${levels})">
            <span>${esc(name)}</span>${buttons.join('')}</div>`;
        }).join('')+'<i class="r4-pin"></i>';
      q('[data-gaps]').textContent = warnings.slice(0,6).join('　') + (warnings.length>6 ? ' 等 '+warnings.length+' 项' : '');
      marker = q('.r4-pin');
      if (notes.length) observer?.observe(q('.r4-ruler'));
      position();
    }
    strip.onclick = e => {
      const button = e.target.closest('[data-time-index]');
      reader?.abort();
      q('[data-still]').replaceChildren();
      selected = button && items[Number(button.dataset.timeIndex)];
      peek.hidden = !selected?.shot;
      if (!selected) {
        const rect = strip.getBoundingClientRect();
        const ms = Math.max(0,Math.min(length,(e.clientX-rect.left)/rect.width * length));
        seek(ms);
        q('output').value = time(ms);
        return;
      }
      seek(selected.start);
      q('output').value = button.title;
    };
    peek.onclick = async () => {
      if (!selected?.shot || !valid()) return;
      const {start,end,shot} = selected;
      reader?.abort();
      const controller = reader = new AbortController();
      const result = q('[data-still]');
      result.textContent = '读取本版成片画面…';
      try {
        const frame = await sampleVideoFrame(video.src,{signal:controller.signal,startMs:start,endMs:end,position:.5});
        if (!valid() || controller.signal.aborted) return;
        const image = new Image();
        image.src = frame.thumbnail;
        image.alt = '成片第 '+shot.seq+' 镜中帧 · '+time(frame.timeMs);
        result.replaceChildren(image);
      } catch (e) {
        if (valid() && !controller.signal.aborted) result.textContent = e.message;
      }
    };
    draw([]);
    if (prior && finite(prior.time) && prior.time*1000 <= length) {
      last.hidden = false;
      last.textContent = '续看 '+time(prior.time*1000);
      last.onclick = () => { seek(prior.time*1000); position(); center(); };
      if (finite(prior.scale)) zoom.value = prior.scale;
    }
    magnify();
    q('[data-center]').onclick = center;
    zoom.oninput = magnify;
    zoom.onchange = save;
    video.addEventListener('timeupdate',position,{signal});
    video.addEventListener('pause',save,{signal});
    video.addEventListener('seeked',save,{signal});
    window.addEventListener('pagehide',save,{signal});
    signal.addEventListener('abort',() => reader?.abort(),{once:true});
    cutChecks(q('[data-checks]'),d,blocks,video,play,signal);
    if (!store.can('review:read') || !store.pilotEnabled('review_issues')) {
      status.textContent = '问题轨未启用';
      return;
    }
    if (!review?.base_version || review.job_id !== d.job_id || review.episode_id !== d.episode_id ||
        review.project_id !== d.project_id || !Number.isInteger(review.media_index)) {
      status.textContent = '未能确认本版审核文件，暂不显示问题轨';
      return;
    }
    const load = q('[data-read]');
    load.hidden = false;
    refresh = load.onclick = async () => {
      if (!valid() || load.disabled) return;
      load.disabled = true;
      status.textContent = '读取问题…';
      draw([]);
      try {
        const data = await api.reviewIssues(d.job_id,{signal});
        if (!valid()) return;
        if (data.base_version !== review.base_version) throw new Error('版本已变，请刷新成片');
        const notes = data.items.filter(i => i.current && i.job_id === d.job_id && i.base_version === data.base_version &&
          i.artifact_index === review.media_index);
        draw(notes);
        status.textContent = '本版问题 '+notes.filter(i => !i.resolved_at).length+' 项待处理';
      } catch (e) {
        if (valid()) { draw([]); status.textContent = '问题轨不可用 · '+e.message; }
      } finally { load.disabled = false; }
    };
    refresh();
  };
}
