/** 工作版只编辑已选分集。镜头与混音分别使用服务端修订号；字幕另存为新文件。 */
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
import { localPosition } from './preparation.js';
import { filmTracks } from './film-tracks.js';
import { filmInspector } from './film-inspector.js';
import { filmMonitor } from './film-monitor.js';

export function filmHeader(project,episodes,list,selected,tools) {
  const eid = selected?.episode_id || store.currentEpisodeId;
  const versions = list.filter(item=>item.episode_id===eid);
  return `<div class="page-head">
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
  if (!eid || Number(episode.value)!==eid) {
    host.innerHTML = '<div class="card card-body">请先选择工作分集，或从下方打开历史版本。</div>';
    return;
  }
  if (!['job:read','audio:read','doc:read'].every(p=>store.can(p))) {
    host.innerHTML = '<div class="card card-body">多轨编辑需要分镜、作业和声音的读取权限。可从下方查看授权版本。</div>';
    return;
  }
  let desk, monitor, dirty=false, busy=false, files=[], cues=[], stored=[], path=null;
  const find = sel=>host.querySelector(sel);
  const active = ()=>!signal.aborted && host.isConnected && pid===store.currentId && eid===store.currentEpisodeId;
  const shot = ()=>desk.shots.find(s=>s.shot_id===state.shot);
  const clip = ()=>desk.tracks.find(c=>c.clip_id===state.clip);
  const at = time=>desk.shots.findLast(s=>s.start_ms<=time) || desk.shots[0];
  const input = name=>find(`[name="${name}"]`);
  const value = name=>input(name).valueAsNumber;
  function note(message) {
    const status = find('[data-note]');
    if (status) status.textContent = message;
  }
  function mark(next) {
    dirty=next;
    if (next) monitor?.reset();
    if (find('[data-pending]')) find('[data-pending]').hidden=!dirty;
  }
  function revert() {
    cues=stored.map(c=>({...c}));
    state.cue=Math.max(0,Math.min(state.cue||0,cues.length-1));
    mark(false);
  }
  setEditSession({dirty:()=>dirty || busy,matches:()=>false,discard:revert,
    confirmDiscard:()=>busy ? Promise.resolve(false) : confirmDanger({title:'放弃尚未保存的剪辑？',
      body:'这次修改还没有保存。继续切换会放弃改动，已保存的素材和版本不受影响。',okText:'放弃改动'})},signal);
  const trim = ()=>state.tab==='cut' && input('first')?[value('first'),value('last')]:
    [shot().trim_in_ms,shot().trim_in_ms+shot().duration_ms];
  function length() {
    const hint = find('[data-cut-length]');
    if (!hint) return;
    const [a,b]=trim();
    const i=desk.shots.indexOf(shot());
    const overlap = i ? Math.min(300,Math.floor((b-a)/4),Math.floor(desk.shots[i-1].duration_ms/4)) : 0;
    const text = input('transition').value==='crossfade' ?
      overlap>=80 ? `叠化 ${overlap} ms · 整片重算` : '不足 80 ms，按直切处理' :
      input('transition').value==='fade_black'?'淡黑 · 整片重算':'直切';
    hint.textContent = b-a>=100 ? `保留 ${timeLabel(b-a)} · ${i || input('transition').value==='fade_black'?text:'首镜无叠化'}`:'保留时长至少 100 ms';
  }
  function timeline() {
    const current=state.tab==='sound' && clip();
    const delta=current && input('offset') ? value('offset')-current.offset_ms : 0;
    const data = Number.isFinite(delta) && delta ? {...desk,tracks:desk.tracks.map(t=>
      t===current ? {...t,start_ms:t.start_ms+delta} : t)} : desk;
    find('[data-beds]').innerHTML=filmTracks(data,cues,state);
    monitor?.draw();
  }
  function panel() {
    find('[data-inspector]').innerHTML=filmInspector(desk,shot(),state,cues,files,path);
    length();
    timeline();
  }
  function focus(ms=shot().start_ms) {
    monitor?.destroy();
    monitor=null;
    for (const el of host.querySelectorAll('[data-lenses] [data-shot]'))
      el.setAttribute('aria-pressed',String(Number(el.dataset.shot)===state.shot));
    panel();
    monitor=filmMonitor(find('[data-monitor]'),{pid,eid,desk,shot:shot(),start:ms,signal,note,
      cues:()=>cues,trim,dirty:()=>dirty||busy});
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
    note(path?'已为本集选定随包字幕，合成前可继续校时。':'已恢复自动随包字幕。');
  }
  async function load(message='') {
    monitor?.destroy();
    monitor=null;
    host.innerHTML='<div class="card card-body" role="status">正在核对本集剪点与音轨…</div>';
    let warning='';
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
      host.innerHTML=`<div class="film-layout">
        <div class="card film-reel"><header><strong>镜头序列</strong><span>已签 ${ready} / ${desk.shots.length}</span></header>
          <div data-lenses>${desk.shots.map(s=>`<button data-shot="${s.shot_id}">
            <b>${String(s.seq).padStart(2,'0')}</b><strong>${esc(s.summary||'未命名镜头')}</strong>
            <span class="${s.review_id?'':'film-warning'}">${s.review_id?'已签':s.binding?'待审':'缺片'} · ${timeLabel(s.duration_ms)}</span></button>`).join('')}</div>
        </div>
        <div class="card film-monitor" data-monitor></div>
        <aside class="card" data-inspector aria-label="剪辑属性"></aside></div>
        <div class="card film-timeline">
          <header><strong>工作时间线</strong><span>${timeLabel(desk.total_ms)} · ${desk.tracks.filter(c=>c.enabled && c.status==='ready').length} 条入混</span>
            <span class="film-warning" data-pending hidden>尚未保存</span>
            <span role="status" data-note></span>
            <div class="film-actions"><button class="btn xs" data-zoom="-1" aria-label="缩小时间线">−</button>
            <span data-scale>${state.zoom}×</span><button class="btn xs" data-zoom="1" aria-label="放大时间线">＋</button>
            <button class="btn xs" data-refresh-film>刷新</button></div></header>
          <div data-beds></div></div>`;
      revert();
      focus();
      const list=find('[data-lenses]'), current=list.querySelector('[aria-pressed=true]');
      if (current.offsetTop + current.offsetHeight>list.clientHeight) list.scrollTop=current.offsetTop;
      note(warning || message || (ready<desk.shots.length?`${desk.shots.length-ready} 镜待补片或审核`:'点片段定位，转场效果以合成版为准'));
    } catch (err) {
      if (active()) host.innerHTML=`<div class="card card-body">工作版暂不可用 · ${esc(err.message)} <button class="btn sm" data-refresh-film>重试</button></div>`;
    }
  }
  async function save(type) {
    for (const field of host.querySelectorAll('[data-inspector] :is(input,textarea)')) if (!field.reportValidity()) return;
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
    note('保存后会更新工作版，已有成片保持原样。');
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
  host.oninput = e=>{ if (e.target.matches('[data-inspector] [name]')) modify(); };
  host.onchange = async e=>{
    const el=e.target;
    if (!el.matches('[data-library],[data-choose-cue],[data-choose-clip],[data-import]')) return;
    const v=el.value, file=el.files?.[0];
    if (!file) el.value=el.querySelector('[selected]')?.value || '';
    if (busy || !(await guardEdit({})) || !active()) return;
    if (file) return run(async()=>library(await api.uploadCompositionSubtitle(pid,file)));
    if (el.matches('[data-library]')) return run(()=>library({generated_path:v}));
    if (el.matches('[data-choose-clip]')) selectClip(Number(v));
    if (el.matches('[data-choose-cue]')) selectCue(Number(v));
  };
  host.onclick = async e=>{
    if (e.target.matches('.film-lane,.film-bed') && !busy) {
      const rect=e.target.getBoundingClientRect();
      const ms=Math.round(desk.total_ms*(e.clientX-rect.left)/rect.width);
      if (await guardEdit({}) && active()) jump(ms);
      return;
    }
    const button=e.target.closest('button');
    if (!button || busy || !active()) return;
    const d=button.dataset;
    if (button.matches('[aria-pressed=true]:is([data-sound],[data-cue])') && dirty) return;
    if (d.write) return run(()=>save(d.write));
    if (d.to) {
      monitor?.pause();
      return gotoEntry({module:d.to,project_id:pid,episode_id:eid,shot_id:state.shot,
        job_id:d.to==='review'?shot().binding?.job_id:undefined,focus:'cut'});
    }
    if (d.zoom) {
      state.zoom=Math.max(1,Math.min(6,state.zoom+Number(d.zoom)));
      find('[data-scale]').textContent=state.zoom+'×';
      timeline();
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
      input('text').focus();
      return;
    }
    if (d.remove!=null) {
      if (cues.length===1) return note('仅剩一条，请直接修改，或切回自动生成。');
      cues.splice(state.cue,1);
      state.cue=Math.min(state.cue,cues.length-1);
      mark(true);
      panel();
      return;
    }
    if (!button.matches('[data-refresh-film],[data-build],[data-shot],[data-sound],[data-cue],[data-time],[data-panel]')) return;
    if (!(await guardEdit({})) || !active()) return;
    if (d.refreshFilm!=null) return run(()=>load());
    if (d.build!=null) return run(async()=>library(await api.generateAutoSubtitles(pid,eid,false)));
    if (d.shot) { state.shot=Number(d.shot);state.tab='cut';focus(); }
    else if (d.sound) selectClip(Number(d.sound));
    else if (d.cue!=null) selectCue(Number(d.cue));
    else if (d.time!=null) jump(Number(d.time));
    else if (d.panel) {
      state.tab=d.panel;
      if (d.panel==='sound') state.clip=desk.tracks.find(c=>c.shot_id===state.shot)?.clip_id ?? state.clip;
      panel();
    }
  };
  void run(()=>load());
  return {path:id=>id===eid?path:null,ready:()=>{
    if (dirty || busy) { note(busy?'正在核对工作版，请稍候。':'请先保存或还原当前编辑再合成。');return false; }
    monitor?.pause();
    return true;
  }};
}
