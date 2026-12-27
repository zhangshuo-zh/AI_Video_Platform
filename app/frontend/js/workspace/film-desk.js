/** 工作版只编辑已选分集。镜头与混音分别使用服务端修订号；字幕另存为新文件。 */
import { tabDraft, offerDraft } from '../studio/drafts.js';
import { episodePicker } from '../ui/film-scope.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { setEditSession,guardEdit } from '../edit-session.js';
import { confirmDanger,escapeHtml as esc } from '../util.js';
import { bindTrackDrag } from '../ui/track-drag.js';
import { timeLabel } from '../ui/track-layout.js';
import { serializeSrt } from '../ui/timed-text.js';
import { boundedTrim } from '../cut-player.js';
import { levelChange } from './audio-editor.js';
import { localPosition, preparation } from './preparation.js';
import { filmTracks } from './film-tracks.js';
import { filmInspector } from './film-inspector.js';
import { filmMonitor, monitorResume } from './film-monitor.js';
import { bindFilmSync } from './film-sync.js';
import { cutTiming, filmReel, revealShot, revealTime, selectInReel } from './film-editing.js';
import { seekMedia } from '../media-playback.js';

export function filmHeader(project,episodes,list,selected,tools) {
  const eid = selected?.episode_id || store.currentEpisodeId;
  const versions = list.filter(item=>item.episode_id===eid);
  return `<div class="page-head" data-fluid-picks>
    <h1>成片中心</h1><span>${esc(project.name)}</span>
    ${episodePicker(episodes,eid)}
    <select class="ctl" data-film-version aria-label="时间线版本"><option value="">工作版</option>
      ${versions.map(v=>`<option value="${v.id}" ${v.id===selected?.id?'selected':''}>v${v.version} · ${esc(v.status_label)}</option>`).join('')}</select>
    <div class="right">${tools}</div></div>`;
}

export function mountFilm(root, pid, signal) {
  const host = root.querySelector('[data-film]');
  const eid = store.currentEpisodeId;
  const state = localPosition('composition');
  const episode = root.querySelector('[data-film-episode]');
  const version = root.querySelector('[data-film-version]');
  function enter(id) {
    gotoEntry({module:'composition',project_id:pid,episode_id:id,sub:0,param:null});
  }
  for (const element of [episode,version]) if (element) element.onchange = () => {
    const value = Number(element.value);
    element.value = element.querySelector('[selected]')?.value || '';
    if (element===episode) { if (value) enter(value); }
    else if (!value) enter(Number(episode.value));
    else root.querySelector(`[data-open-comp="${value}"]`)?.click();
  };
  if (!host) return;
  if (!eid || (episode && Number(episode.value)!==eid)) {
    host.innerHTML = '<div class="card card-body">请先选择工作分集，或从下方打开历史版本。</div>';
    return;
  }
  if (!['job:read','audio:read','doc:read'].every(p=>store.can(p))) {
    host.innerHTML = '<div class="card card-body">多轨编辑需要分镜、作业和声音的读取权限。可从下方查看授权版本。</div>';
    return;
  }
  let desk, monitor, dirty=false, busy=false, files=[], cues=[], stored=[], path=null;
  const find = sel=>host.querySelector(sel);
  const owner=store.user;
  const active = ()=>!signal.aborted && host.isConnected && store.user===owner &&
    pid===store.currentId && eid===store.currentEpisodeId;
  const shot = ()=>desk.shots.find(s=>s.shot_id===state.shot);
  const clip = ()=>desk.tracks.find(c=>c.clip_id===state.clip);
  const at = time=>desk.shots.findLast(s=>s.start_ms<=time) || desk.shots[0];
  const input = name=>find(`[name="${name}"]`);
  const value = name=>input(name).valueAsNumber;
  function note(message) {
    const status = find('[data-note]');
    if (status) status.textContent = message;
    const local=find('[data-edit-message]');
    if (local) local.textContent=message.startsWith('未完成') ? message : '';
  }
  function mark(next) {
    dirty=next;
    if (next) monitor?.reset();
    if (find('[data-pending]')) find('[data-pending]').hidden=!dirty;
    host.toggleAttribute('data-editing',dirty);
  }
  // 每次只编辑一个剪点、混音片段或字幕文件；旧修订的输入不能套在另一版上。
  let recovery, offer;
  function currentBox() {
    if (state.tab === 'cut') {
      const s = shot();
      return tabDraft('film-cut', pid, eid, s.shot_id, s.shot_revision, s.review_id,
        s.binding?.job_id, s.binding?.index, s.binding?.version);
    }
    if (state.tab === 'sound') {
      const c = clip();
      return c && tabDraft('film-mix', pid, eid, c.clip_id, c.mix_revision ?? c.revision);
    }
    return tabDraft('film-titles', pid, eid, path, files.find(f => f.path === path)?.modified_at, desk.total_ms);
  }
  function remember() {
    offer?.remove();
    if (!recovery || !dirty) return;
    if (state.tab === 'titles') {
      recovery.write({ lines: cues, index: state.cue });
    } else {
      const values = {};
      for (const el of host.querySelectorAll('[data-inspector] [name]')) {
        values[el.name] = el.type === 'checkbox' ? el.checked : el.value;
      }
      recovery.write({ values });
    }
  }
  function recoveryPrompt() {
    recovery = currentBox();
    const saved = !dirty && recovery?.read();
    if (!saved) return;
    const titles = state.tab === 'titles';
    if (titles) {
      if (!store.can('job:submit') || !Array.isArray(saved.lines) || !saved.lines.length ||
          !saved.lines.every(c => typeof c?.text === 'string' &&
            [c.start_ms, c.end_ms].every(v => v === null || Number.isFinite(v)))) return;
    } else if (!find('[data-write]') || !saved.values) return;
    offer = offerDraft(find('[data-inspector]'), () => {
      if (busy) return false;
      mark(true);
      if (titles) {
        cues = saved.lines;
        state.cue = cues[saved.index] ? saved.index : 0;
        panel();
      } else {
        for (const el of host.querySelectorAll('[data-inspector] [name]')) {
          const v = saved.values[el.name];
          if (el.type === 'checkbox' && typeof v === 'boolean') el.checked = v;
          else if (typeof v === 'string') el.value = v;
        }
        if (state.tab === 'cut') length();
        timeline();
        find('[data-sync-tools]')?.dispatchEvent(new Event('sync'));
      }
      note('已载入草稿，核对并保存后才会更新工作版。');
    }, () => { recovery.write(null); }, '这里有未保存的工作版草稿。');
  }
  function revert() {
    if (dirty) recovery?.write(null);
    cues=stored.map(c=>({...c}));
    state.cue=Math.max(0,Math.min(state.cue||0,cues.length-1));
    mark(false);
  }
  setEditSession({dirty:()=>dirty || (busy && !!desk),matches:()=>false,discard:revert,
    confirmDiscard:()=>busy ? Promise.resolve(false) : confirmDanger({title:'放弃尚未保存的剪辑？',
      body:'这次修改还没有保存。继续切换会放弃改动，已保存的素材和版本不受影响。',okText:'放弃改动'})},signal);
  const trim = ()=>state.tab==='cut' && input('first')?[value('first'),value('last')]:
    [shot().trim_in_ms,shot().trim_in_ms+shot().duration_ms];
  function length() {
    const hint = find('[data-cut-length]');
    if (!hint) return;
    const [a,b]=trim();
    const s=shot();
    const transition=input('transition').value;
    const valid=Number.isInteger(a) && Number.isInteger(b) && a>=0 && b<=s.raw_duration_ms && b-a>=100;
    const save=find('[data-write=cut]');
    if (save) save.disabled=!valid;
    hint.classList.toggle('film-warning',!valid);
    if (!valid) {
      hint.textContent='请用原片范围内的整数毫秒，至少保留 100 ms。';
      return;
    }
    const {length,total,effect}=cutTiming(desk,s,a,b,transition);
    const change=total!==desk.total_ms ? ` · 预计全片 ${timeLabel(total)}`:'';
    hint.textContent=`保留 ${timeLabel(length)} · ${effect}${change}`;
    const rail=find('[data-cut-rail]');
    rail.style.setProperty('--cut-in',100*a/s.raw_duration_ms+'%');
    rail.style.setProperty('--cut-out',100*b/s.raw_duration_ms+'%');
    for (const handle of rail.querySelectorAll('input')) {
      const ms=handle.dataset.edge==='in'?a:b;
      handle.value=ms;
      handle.setAttribute('aria-valuetext',ms+' 毫秒');
    }
  }
  function timeline() {
    find('[data-zoom="-1"]').disabled=state.zoom<=1;
    find('[data-zoom="1"]').disabled=state.zoom>=6;
    const current=state.tab==='sound' && clip();
    const delta=current && input('offset') ? value('offset')-current.offset_ms : 0;
    const data = Number.isFinite(delta) && delta ? {...desk,tracks:desk.tracks.map(t=>
      t===current ? {...t,start_ms:t.start_ms+delta} : t)} : desk;
    find('[data-beds]').innerHTML=filmTracks(data,cues,state);
    monitor?.draw();
  }
  function panel() {
    find('[data-inspector]').innerHTML=filmInspector(desk,shot(),state,cues,files,path);
    recoveryPrompt();
    length();
    timeline();
    bindFilmSync(host,{desk,state,cues,clip:clip(),modify,selectCue,monitor:()=>monitor,note});
  }
  function focus(ms=shot().start_ms) {
    monitor?.destroy();
    monitor=null;
    selectInReel(host,desk.shots.indexOf(shot()),desk.shots.length);
    find('[data-inspector]').scrollTop=0;
    panel();
    monitor=filmMonitor(find('[data-monitor]'),{pid,eid,desk,shot:shot(),start:ms,signal,note,
      cues:()=>cues,trim,dirty:()=>dirty||busy});
    revealTime(host);
  }
  function jump(ms) {
    const pos=Math.min(desk.total_ms-1,Math.max(0,ms));
    state.shot=at(pos).shot_id;
    focus(pos);
  }
  function selectClip(id) {
    state.clip=id;
    state.tab='sound';
    if (clip()) jump(clip().start_ms);
    else panel();
  }
  function selectCue(index) {
    state.cue=index;
    state.tab='titles';
    if (cues[index]) jump(cues[index].start_ms);
    else panel();
  }
  async function library(file, jumpTo=0) {
    const items = file?.items || files;
    const selected = file?.generated_path || null;
    const data = selected ? await api.subtitleCues(pid,selected,signal) : {cues:[]};
    if (!active()) return;
    stored=data.cues;
    files=items;
    state.sidecar=path=selected;
    revert();
    selectCue(Math.max(0,Math.min(jumpTo,stored.length-1)));
    note(preparation() ? (path?'已为本集选定随包字幕，合成前可继续校时。':'已恢复自动随包字幕。')
      : path?'已选工作版字幕，创建成片时可手动使用。':'已取消工作版字幕选择。');
  }
  async function load(message='') {
    monitor?.destroy();
    monitor=null;
    host.innerHTML='<div class="card card-body" role="status">正在核对本集剪点与音轨…</div>';
    let warning='';
    const resume = state.filmShot;
    delete state.filmShot;
    try {
      const [data,library] = await Promise.all([api.audioDesk(pid,eid,signal),api.compositionSubtitles(pid)
        .catch(err=>{warning='字幕库读取失败 · '+err.message;return {items:[]};})]);
      if (!active()) return;
      desk=data;
      files=library.items;
      if (!desk.shots.length) {
        host.innerHTML='<div class="card card-body">这一集还没有分镜，先在创作中心拆分镜头。</div>';
        return;
      }
      if (!shot()) state.shot=desk.shots[0].shot_id;
      if (!clip()) state.clip=desk.tracks[0]?.clip_id;
      state.tab ||= 'cut';
      state.zoom ||= 1;
      path=null;
      stored=[];
      if (state.sidecar) {
        try {
          stored=(await api.subtitleCues(pid,state.sidecar,signal)).cues;
          path=state.sidecar;
        } catch (e) { warning='原选字幕不可用，请重新选择 · '+e.message; state.sidecar=null; }
      }
      if (!active()) return;
      const ready=desk.shots.filter(s=>s.review_id).length;
      host.innerHTML=`<nav class="film-quick" aria-label="工作版定位">
          <button class="btn sm" data-skip="-1">上一镜</button>
          <button class="btn sm" data-film-target=".film-monitor">看片</button>
          <button class="btn sm" data-film-target="[data-inspector]">编辑</button>
          <button class="btn sm" data-film-target=".film-timeline">时间线</button>
          <button class="btn sm" data-skip="1">下一镜</button></nav>
        <div class="film-layout">
        ${filmReel(desk.shots,ready)}
        <div class="card film-monitor" data-monitor></div>
        <aside class="card" data-inspector data-fluid-picks aria-label="剪辑属性"></aside></div>
        <div class="card film-timeline">
          <header><strong>工作时间线</strong><span>${timeLabel(desk.total_ms)} · ${desk.tracks.filter(c=>c.enabled && c.status==='ready').length} 条入混</span>
            <span class="film-warning" data-pending hidden>尚未保存</span>
            <span role="status" data-note></span>
            <div class="film-actions"><button class="btn xs" data-zoom="-1" aria-label="缩小时间线">−</button>
            <span data-scale>${state.zoom}×</span><button class="btn xs" data-zoom="1" aria-label="放大时间线">＋</button>
            <button class="btn xs" data-refresh-film>刷新</button></div></header>
          <div data-beds></div></div>`;
      revert();
      const s=shot();
      const same=resume && resume.shotId===s.shot_id && s.binding && resume.jobId===s.binding.job_id &&
        resume.version===s.binding.version && resume.index===s.binding.index;
      const here = resume ? (same && resume.fileMs>=s.trim_in_ms && resume.fileMs<s.trim_in_ms+s.duration_ms ?
        s.start_ms+resume.fileMs-s.trim_in_ms : s.start_ms) : monitorResume(desk,s,state);
      if (resume && !same) warning='原镜头或视频已变化，请核对当前版本。';
      focus(here);
      note(warning || message || (ready<desk.shots.length?`${desk.shots.length-ready} 镜待补片或审核`:'点片段定位，转场效果以合成版为准'));
    } catch (err) {
      if (active()) host.innerHTML=`<div class="card card-body">工作版暂不可用 · ${esc(err.message)} <button class="btn sm" data-refresh-film>重试</button></div>`;
    }
  }
  async function reorder(to) {
    const rows=desk.shots, from=rows.indexOf(shot());
    if (!rows[to] || from<0 || from===to) return note('未完成 · 请选择不同的目标镜号。');
    if (!store.can('doc:write')) throw Error('缺少分镜编辑权限。');
    const confirmed=await confirmDanger({
      title:`第 ${shot().seq} 镜移至第 ${to+1} 镜？`,scope:host,okText:'确认调序',danger:false,
      body:'同时更改分镜脚本中的镜头顺序，已合成的版本保持原样。随镜声音会跟随移动，请复查转场、配乐和固定时间字幕。',
    });
    if (!confirmed || !active() || store.switchingProject || !store.can('doc:write')) return;
    const ids=rows.map(s=>s.shot_id);
    const next=[...ids];
    next.splice(to,0,...next.splice(from,1));
    try {
      await api.reorderShots(eid,next,ids);
    } catch (error) {
      if (error.status!==409) throw error;
      if (active()) await load('镜序已变化，已读取最新工作版，请重新核对。');
      return;
    }
    if (active()) await load(`已将第 ${from+1} 镜移至第 ${to+1} 镜。`);
  }
  async function save(type) {
    for (const field of host.querySelectorAll('[data-inspector] :is(input,textarea)')) if (!field.reportValidity()) return;
    if (!store.can({titles:'job:submit',cut:'doc:write',mix:'audio:write'}[type])) throw Error('编辑权限有变，请重新核对。');
    if (type==='titles') {
      const file=new File([serializeSrt(cues,desk.total_ms)],'editor.srt',{type:'application/x-subrip'});
      const index=[...cues].sort((a,b)=>a.start_ms-b.start_ms).indexOf(cues[state.cue]);
      return library(await api.uploadCompositionSubtitle(pid,file),index);
    }
    if (type==='cut') {
      const s=shot(), b=s.binding, [first,last]=trim();
      if (!b || !s.review_id || last-first<100) throw Error('请核对已签版本与剪点，至少保留 100 ms');
      await api.saveShotCut(s.shot_id,{expected_revision:s.shot_revision,
        selection:{job_id:b.job_id,artifact_index:b.index,artifact_version:b.version,review_id:s.review_id},
        trim_in_ms:first,trim_out_ms:last===s.raw_duration_ms?0:last,transition:input('transition').value});
    } else {
      const c=clip();
      const enabled=input('enabled').checked;
      if (enabled && c.start_ms-c.offset_ms+value('offset')>=desk.total_ms) throw Error('声音入点需要早于片尾');
      await api.saveMix(pid,eid,[levelChange(c,enabled,value('offset'),value('gain'))]);
    }
    if (active()) {
      recovery?.write(null);
      mark(false);
      await load(type==='cut'?'已采用本镜，新剪点同步到音频中心。':'已保存音轨，可同步试听。');
    }
  }
  async function run(fn) {
    if (busy || !active()) return;
    busy=true;
    host.setAttribute('aria-busy','true');
    host.inert=true;
    monitor?.pause();
    try { await fn(); }
    catch(err) { if (active()) note('未完成 · '+err.message); }
    finally {
      host.inert=false;
      host.removeAttribute('aria-busy');
      busy=false;
    }
  }
  function modify() {
    mark(true);
    if (state.tab==='titles') {
      const c=cues[state.cue];
      if (!c) return;
      Object.assign(c,{start_ms:value('first'),end_ms:value('last'),text:input('text').value});
      timeline();
    } else if (state.tab==='cut') length();
    else timeline();
    remember();
    note('保存后会更新工作版，已有成片保持原样。');
    find('[data-sync-tools]')?.dispatchEvent(new Event('sync'));
  }
  bindTrackDrag(host, '[aria-pressed=true]:is([data-sound],[data-cue])', button=>{
    const total=desk.total_ms;
    if (button.hasAttribute('data-sound')) {
      const c=clip();
      if (!store.can('audio:write') || !c || !input('offset')?.validity.valid) return;
      return {total,start:value('offset'),min:0,max:Math.min(3600000,total-1-c.start_ms+c.offset_ms)};
    }
    const cue=cues[state.cue];
    if (store.can('job:submit') && cue && cue.end_ms>cue.start_ms)
      return {total,start:cue.start_ms,min:0,max:total-(cue.end_ms-cue.start_ms)};
  },(button,start)=>{
    if (button.hasAttribute('data-sound')) input('offset').value=start;
    else {
      const c=cues[state.cue];
      input('first').value=start;
      input('last').value=start+c.end_ms-c.start_ms;
    }
    modify();
    note('已平移片段，请核对时间后保存。');
  },signal);
  host.oninput = e=>{
    if (busy || !active()) return;
    const source=e.target;
    if (source.matches('[data-inspector] [name]')) modify();
    if (!source.matches('[data-edge]') || !store.can('doc:write')) return;
    const first=source.dataset.edge==='in';
    const limit=shot().raw_duration_ms;
    const next=boundedTrim(source.dataset.edge,source.valueAsNumber,value('first'),value('last'),limit);
    const ms=first?next:next||limit;
    input(first?'first':'last').value=ms;
    modify();
    monitor.pause();
    // 出点不包含本帧，停在最后一个有效毫秒。
    seekMedia(find('[data-monitor] video'),(first?ms:ms-1)/1000,signal);
  };
  host.onchange = async e=>{
    const el=e.target;
    if (!el.matches('[data-library],[data-choose-cue],[data-choose-clip],[data-import]')) return;
    const v=el.value, file=el.files?.[0];
    if (!file) el.value=el.querySelector('[selected]')?.value || '';
    if (!busy && dirty && active() && state.tab==='titles' && el.matches('[data-choose-cue]')) return selectCue(Number(v));
    if (busy || !(await guardEdit({})) || !active()) return;
    if (file) return run(async()=>library(await api.uploadCompositionSubtitle(pid,file)));
    if (el.matches('[data-library]')) return run(()=>library({generated_path:v}));
    if (el.matches('[data-choose-clip]')) selectClip(Number(v));
    if (el.matches('[data-choose-cue]')) selectCue(Number(v));
  };
  host.onclick = async e=>{
    if (busy || store.switchingProject || !active()) return;
    if (e.target.matches('.film-lane,.film-bed,[data-time]')) {
      const rect=e.target.getBoundingClientRect();
      const ms=e.target.hasAttribute('data-time') ? Number(e.target.dataset.time) :
        Math.round(desk.total_ms*(e.clientX-rect.left)/rect.width);
      const pos=Math.min(desk.total_ms-1,Math.max(0,ms));
      if (at(pos)===shot() && monitor.seek(pos)) return;
      if (await guardEdit({}) && active()) jump(pos);
      return;
    }
    const button=e.target.closest('button');
    if (!button) return;
    const d=button.dataset;
    if (button.matches('[aria-pressed=true]:is([data-sound],[data-cue])') && dirty) return;
    if (d.filmTarget) {
      find(d.filmTarget)?.scrollIntoView({block:'start'});
      return;
    }
    if (d.orderToggle!=null) {
      const box=find('[data-order-box]');
      box.hidden=!box.hidden;
      button.setAttribute('aria-expanded',String(!box.hidden));
      if (!box.hidden) {
        const input=find('[data-order-slot]');
        input.value=desk.shots.indexOf(shot())+1;
        find('[data-order-from]').textContent=`第 ${shot().seq} 镜`;
        input.focus({preventScroll:true});
        input.select();
      }
      return;
    }
    if (d.applyOrder!=null) {
      if (dirty) return note('未完成 · 调序前请先保存或还原修改。');
      const field=find('[data-order-slot]');
      if (field.reportValidity()) await run(()=>reorder(field.valueAsNumber-1));
      return;
    }
    if (d.skip || d.nextGap!=null) {
      const rows=desk.shots, i=rows.indexOf(shot());
      const target=d.skip ? rows[i+Number(d.skip)] : rows.slice(i+1).concat(rows.slice(0,i+1)).find(s=>!s.review_id);
      if (target && target!==shot() && await guardEdit({}) && active()) {
        state.shot=target.shot_id;
        state.tab='cut';
        focus();
      }
      return;
    }
    if (d.panel===state.tab && d.panel) return;
    if (d.shot) {
      const selected=desk.shots.find(s=>s.shot_id===Number(d.shot));
      if (!selected) return;
      let ms=selected.start_ms;
      if (button.closest('[data-beds]') && e.detail>0) {
        const rect=button.getBoundingClientRect();
        ms+=Math.min(selected.duration_ms-1,Math.max(0,Math.round(selected.duration_ms*(e.clientX-rect.left)/rect.width)));
      }
      if (selected===shot() && state.tab==='cut') { monitor.seek(ms);return; }
      if (await guardEdit({}) && active()) {
        state.shot=selected.shot_id;
        state.tab='cut';
        focus(ms);
      }
      return;
    }
    if (state.tab==='titles' && dirty && d.cue!=null) return selectCue(Number(d.cue));
    if (d.write) return run(()=>save(d.write));
    if (d.to) {
      monitor?.pause();
      if (d.to==='audio') {
        const cursor=monitor.audioCursor();
        return gotoEntry({module:'audio',project_id:pid,episode_id:eid,shot_id:state.shot,sub:0,
          onEnter:()=>{const p=localPosition('audio'); delete p.review; p.film=cursor;}});
      }
      if (d.to==='shot') {
        const s=shot(), b=s.binding;
        const fileMs=monitor.fileMs();
        const choice=b && {jobId:b.job_id,index:b.index,version:b.version,time:fileMs/1000};
        return gotoEntry({module:'shot',sub:0,project_id:pid,episode_id:eid,shot_id:s.shot_id,job_id:b?.job_id,
          focus:choice?'review':'cut',strictChoice:!!choice,
          reviewReturn:{origin:'film-work',projectId:pid,episodeId:eid,shotId:s.shot_id,
            jobId:b?.job_id,artifactChoice:choice},
          onEnter:()=>{state.filmShot={...choice,fileMs,shotId:s.shot_id};}});
      }
      const b=shot().binding;
      if (d.to==='review' && b) return gotoEntry({module:'review',sub:1,project_id:pid,episode_id:eid,
        job_id:b.job_id,reviewReturn:{origin:'film-work',projectId:pid,fromDesktop:true,episode:eid,shot:state.shot,
          artifactChoice:{jobId:b.job_id,index:b.index,version:b.version,time:monitor.fileMs()/1000}}});
    }
    if (d.zoom) {
      state.zoom=Math.max(1,Math.min(6,state.zoom+Number(d.zoom)));
      find('[data-scale]').textContent=state.zoom+'×';
      timeline();
      revealTime(host,true);
      return;
    }
    if (d.revert!=null) { revert(); panel(); note('已还原到上次保存。'); return; }
    if (d.set) {
      const which=d.set;
      const t=state.tab==='titles'?monitor.position():monitor.fileMs();
      if (t==null) return note('请先定位到剪辑段内。');
      const next=state.tab==='titles'?t:boundedTrim(which,t,value('first'),value('last'),shot().raw_duration_ms);
      const field=input(which==='in'?'first':'last');
      field.value=which==='out' && state.tab==='cut' && !next?shot().raw_duration_ms:next;
      return modify();
    }
    if (d.add!=null) {
      const time=monitor.position()??shot().start_ms;
      cues.push({start_ms:time,end_ms:Math.min(time+2000,desk.total_ms),text:''});
      state.cue=cues.length-1;
      mark(true);
      panel();
      remember();
      input('text').focus();
      return;
    }
    if (d.remove!=null) {
      if (cues.length===1) return note('仅剩一条，请直接修改，或切回自动生成。');
      cues.splice(state.cue,1);
      state.cue=Math.min(state.cue,cues.length-1);
      mark(true);
      panel();
      remember();
      return;
    }
    if (!button.matches('[data-refresh-film],[data-build],[data-sound],[data-cue],[data-panel]')) return;
    if (!(await guardEdit({})) || !active()) return;
    if (d.refreshFilm!=null) return run(()=>load());
    if (d.build!=null) return run(async()=>library(await api.generateAutoSubtitles(pid,eid,false)));
    if (d.sound) selectClip(Number(d.sound));
    else if (d.cue!=null) selectCue(Number(d.cue));
    else if (d.panel) {
      state.tab=d.panel;
      if (d.panel==='sound') state.clip=desk.tracks.find(c=>c.shot_id===state.shot)?.clip_id ?? state.clip;
      panel();
    }
  };
  const resize=new ResizeObserver(()=>{ if (active()) revealShot(host); });
  resize.observe(host);
  signal.addEventListener('abort',()=>resize.disconnect(),{once:true});
  void run(()=>load());
  return {path:id=>id===eid?path:null,ready:()=>{
    if (dirty || (busy && desk)) { note(busy?'正在核对工作版，请稍候。':'请先保存或还原当前编辑再合成。');return false; }
    monitor?.pause();
    return true;
  }};
}
