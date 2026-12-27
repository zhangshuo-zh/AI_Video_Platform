import { api, get } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { shotTasks, SHOT_TASK_GROUPS, openShotTask } from '../episode-work.js';
import { frameUrl } from '../ui/media-url.js';
import { room } from './room.js';
import { resumeShot } from './screen.js';
import { shelf } from './memory.js';
import { clockPanel, metricsHtml } from './metrics.js';

const canOpen = () => store.user && store.currentId && store.currentEpisode && store.can('project:read') && store.can('doc:read');
export function directorEntry(root,signal) {
  const host = root.querySelector('.page-head .right') || root.querySelector('.page-head');
  if (!host || !canOpen()) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn sm';
  button.dataset.director = '';
  button.setAttribute('aria-haspopup','dialog');
  button.textContent = '本集导演台';
  button.onclick = () => openDirector(root,signal);
  host.append(button);
}

export function openDirector(root,outer) {
  if (!canOpen()) return;
  const pid = store.currentId, eid = store.currentEpisodeId, uid = store.user.id;
  const ui = room(root, '本集导演台 · 第 ' + store.currentEpisode.seq + ' 集', outer,'r4-board');
  if (!ui) return;
  const {body,close,signal} = ui;
  body.dataset.fluidPicks = '';
  const permissions = JSON.stringify(store.permissions);
  const valid = () => !signal.aborted && body.isConnected && pid === store.currentId && eid === store.currentEpisodeId
    && uid === store.user?.id && permissions === JSON.stringify(store.permissions);
  // 命令面板没有页面挂载信号。路由完成后即使仍在同集，也要释放已被整页替换的弹窗。
  const checkContext = () => { if (!valid()) close(); };
  window.addEventListener('app:context',checkContext,{signal});
  window.addEventListener('app:refresh',checkContext,{signal});
  const state = shelf('board',[uid,pid,eid],{tab:true});
  const snap = state.read();
  const resume = resumeShot(uid,pid,eid);
  const jobs = store.can('job:read');
  body.innerHTML = `<div class="r4-controls">
    <button class="btn sm" data-return hidden></button>
    <button class="btn sm" data-go="writing">分镜脚本</button>
    ${jobs ? '<button class="btn sm" data-go="composition">成片中心</button>' : ''}
    <button class="btn sm" data-refresh>更新本集</button>
    <span class="hint">点镜头打开工作台，待办按当前分组连续处理</span></div>
    <section data-shots><p role="status">读取分镜与待办…</p></section>
    ${jobs && store.can('review:read') ? '<details data-edits><summary>本集变更与影响范围</summary><div></div></details>' : ''}
    <section data-clock></section>
    ${jobs ? '<details data-meters><summary>生产效率与成本</summary><div></div></details>' : ''}`;
  const q = s => body.querySelector(s);
  const leave = entry => {
    if (!valid()) return;
    close();
    gotoEntry({project_id:pid, episode_id:eid,...entry});
  };
  body.querySelectorAll('[data-go]').forEach(b => b.onclick = () => leave({
    module:b.dataset.go, sub:b.dataset.go === 'writing' ? 2 : 0,
  }));
  q('[data-refresh]').onclick = () => { if (valid()) { close(); openDirector(root,outer); } };
  let duration;
  clockPanel(q('[data-clock]'),signal,() => duration);
  const edits = q('[data-edits]');
  if (edits) edits.ontoggle = async () => {
    if (!valid() || !edits.open || edits.dataset.read) return;
    const panel = edits.querySelector('div');
    edits.dataset.read = '1';
    panel.textContent = '核对来源与剪点…';
    try {
      const {items,baseline} = await api.changeImpact(eid,signal);
      if (!valid()) return;
      const affected = items.filter(t => t.block_reason || t.changes?.length || t.edits?.length);
      const unknown = items.filter(t => t.unknown && !t.block_reason && !t.edits?.length && !t.changes?.length);
      panel.innerHTML = `<p>${baseline ? '对照 V'+Number(baseline.version) : '尚无历史对照'} · 变更或阻塞 ${affected.length} 项 · 来源待确认 ${unknown.length} 项</p>`;
      const list = document.createElement('div');
      list.className = 'r4-change-list';
      for (const t of affected) {
        const line = document.createElement('div');
        line.className = 'r4-controls';
        const note = document.createElement('span');
        note.textContent = [t.block_reason,...(t.changes||[]),...(t.edits||[]),
          ...(t.cuts||[]).map(pair => pair.join(' → '))].filter(Boolean).join(' · ');
        const open = document.createElement('button');
        open.className = 'btn sm';
        open.textContent = '第 '+t.seq+' 镜';
        open.disabled = !t.shot_id;
        open.onclick = () => leave({module:'shot',shot_id:t.shot_id,focus:'preview'});
        line.append(open,note);
        list.append(line);
      }
      panel.append(list);
    } catch {
      if (valid()) { delete edits.dataset.read; panel.textContent = '变更清单不可读，收起后可再试。'; }
    }
  };
  const meters = q('[data-meters]');
  if (meters) {
    let initialized = false, request = 0;
    const content = meters.querySelector('div');
    const statistics = document.createElement('div');
    meters.append(statistics);
    async function load(id = 0) {
      if (!valid()) return;
      const turn = ++request;
      initialized = true;
      duration = null;
      statistics.textContent = '读取分集账本…';
      const open = content.querySelector('[data-film-open]');
      if (open) open.disabled = true;
      try {
        const url = `/api/episodes/${eid}/production-cost` + (id ? '?composition_id='+id : '');
        const data = await get(url,{signal});
        if (!valid() || request !== turn) return;
        if (data.project_id !== pid || data.episode_id !== eid || id && data.chosen?.id !== id)
          throw new Error('分集或版本不符');
        const jobId = data.chosen?.job_id;
        const signature = jobId && store.can('review:read')
          ? await api.jobReview(jobId,{signal}).catch(() => null) : null;
        if (!valid() || request !== turn) return;
        const review = signature?.job_id === jobId && signature?.episode_id === eid && signature?.project_id === pid
          ? signature : null;
        duration = data.duration_ms;
        const versions = data.versions || [];
        if (!id) content.innerHTML = `<div class="r4-controls">
          ${versions.length ? '<label>统计版本 <select class="ctl sm">'+versions.map(v =>
            `<option value="${v.id}" ${v.id === data.chosen?.id ? 'selected' : ''}>V${v.version} · ${v.mode === 'animatic' ? '预演' : '正式'}</option>`
            ).join('')+'</select></label><button class="btn sm" type="button" data-film-open>查看该版</button>' : ''}
          </div>`;
        statistics.innerHTML = metricsHtml(data,review);
        const version = content.querySelector('select');
        if (version) {
          version.onchange = () => load(Number(version.value));
          content.querySelector('[data-film-open]').disabled = false;
          content.querySelector('[data-film-open]').onclick = () => leave({module:'composition',sub:0,param:data.chosen.id});
        }
      } catch {
        if (valid() && request === turn) {
          initialized = false;
          content.replaceChildren();
          statistics.textContent = '账本读取失败，收起再展开可重试。';
        }
      }
    }
    meters.ontoggle = () => { if (meters.open && !initialized) load(); };
  }
  const section = q('[data-shots]');
  Promise.allSettled([api.shots(eid,{signal,includeJobs:jobs}),api.production(pid,eid,true,{signal})]).then(([rows,result]) => {
    if (!valid()) return;
    const shots = rows.value;
    if (!Array.isArray(shots) || shots.some(s => s.episode_id !== eid)) {
      section.textContent = '分镜不可读或与本集不符，请更新本集。';
      return;
    }
    if (!shots.length) { section.textContent = '本集尚无分镜，可进入分镜脚本开始。'; return; }
    const byId = new Map(shots.map(s => [s.id,s]));
    const board = result.value?.board;
    const complete = board?.episode_id === eid && Array.isArray(board.shot_tasks);
    const tasks = complete ? shotTasks(board).filter(t => (!t.job_id || jobs) && byId.get(t.shot_id)?.seq === t.seq) : [];
    const counts = new Map(), byShot = new Map();
    for (const t of tasks) {
      if (!byShot.has(t.shot_id)) byShot.set(t.shot_id,[]);
      byShot.get(t.shot_id).push(t);
      counts.set(t.group,(counts.get(t.group)||0)+1);
    }
    const groups = ['failed','rework','review','assets','storyboard','video'].filter(k => counts.has(k));
    const most = groups.slice().sort((a,b) => counts.get(b)-counts.get(a))[0];
    const changed = shots.filter(s => s.source_stale);
    const review = complete && jobs && store.can('review:read') && board.stages?.find(s => s.key === 'review');
    const ready = shots.filter(s => s.job_summary?.preview?.capability === 'video');
    const pending = new Set(tasks.filter(t => !t.optional).map(t => t.shot_id));
    const prior = byId.get(resume?.shot_id);
    if (prior && (!resume.job_id || jobs)) {
      const back = q('[data-return]');
      back.classList.add('primary');
      back.hidden = false;
      back.textContent = '续看第 ' + prior.seq + ' 镜' + (Number.isFinite(resume.seat.time) && resume.seat.time > 0 ? ' · ' + resume.seat.time.toFixed(1)+' s' : '');
      back.onclick = () => leave(resume);
    }
    section.innerHTML = `<div class="r4-metrics">
      <div><small>分镜 / 计划时长</small><strong>${shots.length} 镜 · ${shots.reduce((n,s) => n+s.duration,0).toFixed(1)} s</strong></div>
      ${jobs ? '<div><small>可预览视频</small><strong>'+ready.length+' 镜</strong></div>' : ''}
      <div><small>非可选待办</small><strong>${complete ? pending.size+' 镜' : '暂不可读'}</strong></div>
      <div><small>来源已变</small><strong>${changed.length} 镜</strong></div>
      ${review?.total ? '<div><small>工作台审核进度</small><strong>'+review.done+' / '+review.total+'</strong></div>' : ''}
      ${most ? '<div><small>最多待办 · 含可选</small><strong>'+SHOT_TASK_GROUPS[most]+' '+counts.get(most)+'</strong></div>' : ''}
      </div><div class="r4-controls"><input type="search" class="ctl sm" maxlength="80" placeholder="镜号、摘要、角色或道具" aria-label="筛选分镜">
      <select class="ctl sm" aria-label="待办类别"><option value="all">全部分镜</option><option value="changed">来源已变</option>
      ${groups.map(g => `<option value="${g}">${SHOT_TASK_GROUPS[g]} · ${counts.get(g)}</option>`).join('')}</select>
      <output></output></div><div class="r4-reel" aria-label="本集分镜"></div>
      <div class="r4-controls" data-begin></div>
      <small>缩略图取分镜首帧参考，视频可预览不代表已签字。${!complete ? '待办读取不全，请更新本集。' : ''}</small>`;
    const input = section.querySelector('input'), filter = section.querySelector('select');
    const track = q('.r4-reel');
    if (typeof snap?.text === 'string') input.value = snap.text.slice(0,80);
    if (groups.includes(snap?.key) || snap?.key === 'changed') filter.value = snap.key;
    const remember = () => state.write({text:input.value, key:filter.value, left:track.scrollLeft});
    const normalize = s => String(s || '').normalize('NFKC').replace(/\s+/g,'').toLowerCase();
    const searchable = shots.map(s => [
      s.seq,'第'+s.seq+'镜',s.summary,...(store.can('asset:read') ? s.continuity_assets || [] : []).map(a => a.name),
    ].map(normalize));
    let shown;
    const render = () => {
      const key = filter.value;
      const match = normalize(input.value);
      const criterion = t => key === 'all' || key === 'changed' || t.group === key;
      shown = shots.filter((s,i) => (key === 'all' || (key === 'changed' ? s.source_stale : byShot.get(s.id)?.some(criterion))) &&
        (!match || searchable[i].some(text => text.includes(match))));
      section.querySelector('output').value = shown.length + ' / ' + shots.length + ' 镜';
      track.innerHTML = shown.map((s,i) => {
        const url = frameUrl(s.first_frame_image,true);
        const labels = [...new Set((byShot.get(s.id)||[]).map(t => SHOT_TASK_GROUPS[t.group]).filter(Boolean))];
        return `<button type="button" data-reel="${i}" ${prior === s ? 'aria-current="step"' : ''}>
          <span>${url ? '<img loading="lazy" decoding="async" alt="" src="'+esc(url)+'">' : ''}<b>${s.seq}</b></span>
          <strong>${esc(s.summary || '未填摘要')}</strong><small>${s.source_stale ? '来源已变 · ' : ''}${esc(labels.join(' / ') || (s.job_summary?.preview ? '有预览' : '查看分镜'))}</small></button>`;
      }).join('') || '<p>没有匹配镜头，试试清除筛选。</p>';
      const actions = q('[data-begin]');
      actions.replaceChildren();
      const visible = new Set(shown.map(s => s.id));
      for (const group of groups) {
        const first = tasks.find(t => t.group === group && criterion(t) && visible.has(t.shot_id));
        if (!first) continue;
        const b = document.createElement('button');
        b.className = 'btn sm';
        b.textContent = SHOT_TASK_GROUPS[group] + ' · 从第 ' + first.seq + ' 镜开始';
        b.onclick = () => {
          if (!valid()) return;
          remember();
          close();
          openShotTask(first,pid,eid);
        };
        actions.append(b);
      }
    };
    track.onclick = e => {
      const b = e.target.closest('[data-reel]');
      if (!b) return;
      remember();
      leave({module:'shot',shot_id:shown[Number(b.dataset.reel)].id,pendingFocus:true});
    };
    input.oninput = filter.onchange = () => { render(); track.scrollLeft = 0; remember(); };
    track.addEventListener('scrollend',remember);
    signal.addEventListener('abort',remember,{once:true});
    render();
    if (Number.isFinite(snap?.left)) track.scrollLeft = snap.left;
    else track.querySelector('[aria-current]')?.scrollIntoView({inline:'center',block:'nearest'});
  }).catch(() => { if (valid()) section.textContent = '无法展示本集信息，请更新本集。'; });
}
