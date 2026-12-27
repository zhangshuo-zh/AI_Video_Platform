/** 以分镜为定位点，音色和混音都编辑原有业务对象。 */
import { coverage } from './audio-coverage.js';
import { fromAudio } from './audio-links.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { setAudioShot, syncAddress } from '../navstate.js';
import { confirmDanger, escapeHtml as esc } from '../util.js';
import { episodePosition } from '../ui/shot-time.js';
import { timeLabel, trackLayout } from '../ui/track-layout.js';
import { clipUrl } from '../ui/audio-playback.js';
import { localPosition } from './preparation.js';
import { voices, bindCast } from './audio-cast.js';
import { listening, bindListening } from './audio-compare.js';
import { audioEditor } from './audio-editor.js';
import { audioTimeline, bindAudioTimeline, editLevel } from './audio-timeline.js';

const spoken = c => ['dialogue','narration'].includes(c.kind);
const tabFor = kind => ({dialogue:0,narration:0,music:1,sfx:3})[kind];

export function deskModel({ selection, ledger, desk, tab, info, canWrite, canSubmit }) {
  const {episode, shots, shot} = selection;
  if (![desk.tracks, desk.shots, desk.voices].every(Array.isArray)) return null;
  const meta = new Map(desk.tracks.map(t=>[t.clip_id,t]));
  const current = ledger.clips.filter(c=>c.episode_id===episode.id);
  const stale = new Set(current.map(c=>c.id)).size!==current.length || desk.shots.length !== shots.length ||
    desk.shots.some((r,i)=>r.shot_id!==shots[i].id || r.seq!==shots[i].seq) ||
    desk.tracks.length!==meta.size || current.length!==meta.size || current.some(c=> {
    const t=meta.get(c.id);
    return !t || c.mix_revision!==t.revision || t.status!==c.status ||
      t.shot_id!==c.shot_id || t.speaker!==c.speaker || t.kind!==c.kind ||
      t.enabled!==!!c.mix_enabled || t.offset_ms!==c.offset_ms || t.gain_db!==c.clip_gain_db;
  });
  if (stale) return null;
  const sounds = current.map(c=>({...c,...meta.get(c.id)}))
    .sort((a,b)=>(a.shot_seq-b.shot_seq)||(a.id-b.id));
  const selected = sounds.filter(c=>info.kinds.includes(c.kind));
  const playable = selected.filter(c=>clipUrl(c) && (!c.job_id || store.can('job:read')));
  const focus = shot || null;
  return { desk, pid:episode.project_id, episode, shots, sounds, selected, playable,
    focus, canWrite, canSubmit, tab, listen:store.can('job:read') };
}

function rail(ctx) {
  const {sounds, desk, shots} = ctx;
  const byShot = new Map(shots.map(s=>[s.id,[]]));
  for (const c of sounds) if (spoken(c) && c.mix_enabled) byShot.get(c.shot_id)?.push(c);
  let gaps = 0;
  const items = desk.shots.map((s,i)=>{
    const cues = byShot.get(s.shot_id);
    const n = cues.filter(c=>c.status==='ready' && !c.error).length;
    const missing = s.line && !cues.some(c=>c.kind==='dialogue');
    const state = missing?'缺对白':cues.length ? `${n}/${cues.length} 就绪`
      : store.can('asset:read')?'无台词':'未登记';
    if (missing || n<cues.length) gaps++;
    return `<button data-cue="${s.shot_id}" data-missing="${!!(missing || n<cues.length)}">
      <span><b>第 ${s.seq} 镜</b><small>${timeLabel(s.start_ms)}</small></span>
      <strong>${esc(s.line?.text || shots[i].summary || '未填写分镜描述')}</strong>
      <span><small>${s.measured?'实测':'计划'} ${(s.duration_ms/1000).toFixed(2)} 秒</small>
        <em>${state}</em></span></button>`;
  });
  return `<aside class="card au-rail"><header><h2>本集分镜</h2><span>${items.length} 镜 · ${gaps} 处待配</span></header>
    <div class="au-tools"><button class="btn sm" data-cue="0">整集</button>
      <button class="btn sm" aria-pressed="false" data-gaps>只看缺口</button>
      <button class="btn sm" data-next-gap ${gaps?'':'disabled'}>下一缺口</button></div>
    <div class="au-lenses">${items.join('')}<p hidden data-no-gaps>当前没有配音缺口</p>
      ${items.length?'':'尚未创建分镜'}</div></aside>`;
}

export function clipCard(c, ctx, status, actions) {
  const v = ctx.desk.voices.find(p=>p.asset_id===c.role);
  return `<article class="au-clip" data-take="${c.status!=='ready'||c.error?'pending':c.mix_enabled?'in':'out'}" data-record="${c.id}" data-owner="${c.shot_id||0}">
    <div><strong>${esc(c.speaker||c.kind_label)}</strong><span>${c.shot_id?`第 ${c.shot_seq} 镜`:'整集'} · ${esc(c.kind_label)} #${c.id}</span>
      ${status}${c.status==='ready'?`<span class="au-mixed">${c.mix_enabled?'入混':'备选'} · ${c.clip_gain_db} dB</span>`:''}</div>
    <div><div class="audio-text">${esc(c.text)}</div>
      ${c.ambiguous?'<small class="au-alert">同名角色，请核对镜头绑定</small>':v?`<small>当前声线 · ${esc(v.tts_voice||'默认')} · ${v.tts_rate}×</small>`:''}
      ${c.notes?`<small>${esc(c.notes)}</small>`:''}
      ${c.duration_ms?`<small>入点 ${timeLabel(c.start_ms)} · 时长 ${timeLabel(c.duration_ms)}</small>`:''}
      ${c.error?`<small class="au-alert">${esc(c.error)}</small>`:''}</div>
    <div class="au-tools">
      ${clipUrl(c) && (!c.job_id || ctx.listen)?`<button class="btn sm" data-solo="${c.id}">试听</button>${ctx.playable.length>1?`<button class="btn sm" data-compare="${c.id}">对比</button>`:''}`:''}
      ${c.status==='ready'?`<button class="btn sm" data-level="${c.id}">混音设置</button>`:''}
      ${c.job_id && ctx.listen?`<button class="btn sm" data-job-link="${c.job_id}">查看作业</button>`:''}
      ${actions}</div></article>`;
}

export function audioWorkspace(ctx, form, cards, archive) {
  const { tab, selected } = ctx;
  const jumps = [['rail','分镜'],...(form?[['new','登记']]:[]),['find','素材'],['side','试听'],
    ...([0,2].includes(tab) && ctx.desk.voices.length?[['cast','声线']]:[]),...(ctx.desk.total_ms?[['timeline','混音']]:[])];
  return `<nav class="au-jump" aria-label="音频工作区定位">${jumps.map(([key,name])=>
    `<button type="button" data-au-jump="${key}">${name}</button>`).join('')}</nav>
    <div class="au-layout">
    ${rail(ctx)}
    <div class="au-main card${selected.length?' au-populated':''}">
      <header><h2 data-scope></h2><div class="au-tools">
        <button class="btn sm" data-reload>刷新</button>
        <button class="btn sm" data-return-review hidden>返回审片</button>
        <button class="btn sm" data-au-script>分镜脚本</button>
        <button class="btn sm" data-work>镜头工作台</button>
        ${store.can('job:submit')?'<button class="btn sm" data-video>视频生成 →</button>':''}</div></header>
      <div class="au-direction" data-direction></div>
      <div class="au-note" data-review-cursor hidden></div>
      ${tab===2?'<div class="au-note">用已选台词和本镜画面生成音画合成作业。FFmpeg 只合并声音和画面，不改变人物嘴型。</div>':''}
      ${form}
      <div class="au-find">
        <input class="ctl sm" type="search" aria-label="搜索当前范围的素材" placeholder="搜名称、内容、编号" data-au-search>
        <div role="group" aria-label="按素材状态筛选">${[['all','全部'],['pending','待处理'],['in','入混'],['out','备选']].map(([k,n])=>
          `<button class="btn sm" data-take-filter="${k}" aria-pressed="${k==='all'}">${n}</button>`).join('')}</div>
      </div>
      <div class="au-records">${cards}
        <p class="au-note" data-no-match hidden>没有匹配的素材。<button class="btn sm" data-au-reset>清除筛选</button></p>
        <p class="au-note" data-blank>这个范围还没有素材。${tab===2?'请先在配音管理登记台词。':'可登记描述后导入文件。'}</p></div>
      <footer><b data-au-count role="status"></b>本集本类 · ${selected.filter(c=>c.status==='ready').length} / ${selected.length} 条已就绪 · ${selected.filter(c=>c.status==='queued').length} 条排队中</footer>
    </div>
    <aside class="au-side card">${listening(ctx)}
      ${[0,2].includes(tab)?voices(ctx):coverage(ctx)}
    </aside>
    ${audioTimeline(ctx)}
    ${archive}
  </div>`;
}

export function bindAudioWorkspace(root, signal, ctx, target, refresh) {
  const q = sel=>root.querySelector(sel), all=sel=>[...root.querySelectorAll(sel)];
  const {pid,episode,desk,tab,sounds}=ctx;
  const active = () => !signal.aborted && store.currentId===pid && store.currentEpisodeId===episode.id && !!target();
  const open = audioEditor(root,signal,active,refresh);
  const message = text=>{q('[data-audio-message]').textContent=text;};
  const shot = q('#audio-shot'), start=q('#au-start');
  const chosen = ()=>desk.shots.find(s=>s.shot_id===ctx.focus);
  const find = id=>sounds.find(c=>c.id===Number(id));
  const remember = localPosition('audio');
  function cursor(ms) {
    if (!start) return;
    q('.au-headline i').style.left=trackLayout(desk.total_ms).pct(ms);
  }
  const audition=bindListening(root,signal,ctx,{active,message,refresh,cursor});
  const updateCast=bindCast(root,signal,ctx,{active,message,open});
  const syncTimeline=bindAudioTimeline(root,signal,ctx);
  const lenses=q('.au-lenses'), search=q('[data-au-search]');
  const rows=all('[data-record]').map((el,i)=>{
    const c=ctx.selected[i];
    return {el, owner:c.shot_id, index:[`#${c.id}`, c.kind_label,c.text,c.speaker,c.notes,c.error].join(' ').toLowerCase()};
  });
  let filter='all';
  function filterRecords() {
    let count=0, total=0;
    const term=search.value.trim().toLowerCase();
    for(const {el,owner,index} of rows) {
      const here=!ctx.focus || owner===ctx.focus || tab===1 || (tab===3 && !owner);
      if(here) total++;
      el.hidden=!here || (filter!=='all' && el.dataset.take!==filter) || !index.includes(term);
      if(!el.hidden) count++;
    }
    q('[data-blank]').hidden=!!total;
    q('[data-no-match]').hidden=!total || !!count;
    q('[data-au-count]').textContent=`当前 ${count}/${total} 条`;
    q('.au-records').scrollTop=0;
  }
  function centerCue() {
    const btn=lenses.querySelector('[aria-pressed=true]:not([hidden])');
    if(!btn) return;
    const panel=lenses.getBoundingClientRect(), cell=btn.getBoundingClientRect();
    if(cell.left<panel.left || cell.right>panel.right)
      lenses.scrollLeft+=cell.left-panel.left+(cell.width-lenses.clientWidth)/2;
    if(cell.top<panel.top || cell.bottom>panel.bottom)
      lenses.scrollTop+=cell.top-panel.top+(cell.height-lenses.clientHeight)/2;
  }
  const resize=new ResizeObserver(centerCue);
  resize.observe(lenses);
  signal.addEventListener('abort',()=>resize.disconnect(),{once:true});
  search.oninput=filterRecords;
  q('[data-au-reset]').onclick=()=>{
    search.value='';
    q('[data-take-filter=all]').click();
    search.focus();
  };
  for(const button of all('[data-take-filter]')) button.onclick=()=>{
    filter=button.dataset.takeFilter;
    for(const b of all('[data-take-filter]')) b.setAttribute('aria-pressed',String(b===button));
    filterRecords();
  };
  for(const button of all('[data-au-jump]')) button.onclick=()=>{
    const dest=button.dataset.auJump==='new' ? q('.audio-new') : q('.au-'+button.dataset.auJump);
    if(!dest)return;
    dest.tabIndex=-1;
    dest.focus({preventScroll:true});
    dest.scrollIntoView({block:'start'});
  };
  function focus(id, change=true) {
    ctx.focus=id||null;
    const item=chosen(), row=ctx.shots.find(s=>s.id===id);
    if (shot && change) {
      shot.value=id?String(id):'';
      shot.dispatchEvent(new CustomEvent('change',{bubbles:true,detail:{browse:true}}));
      return;
    }
    if (!shot && change) {
      setAudioShot(id||undefined,pid,episode.id);
      syncAddress('audio');
    }
    all('[data-cue]').forEach(b=>b.setAttribute('aria-pressed', String(Number(b.dataset.cue)===(id||0))));
    centerCue();
    updateCast(item);
    q('[data-au-script]').disabled=!item;
    q('[data-scope]').textContent=(item?`第 ${item.seq} 镜`:'整集')+' · '+['配音','配乐','音画对齐','音效'][tab];
    q('[data-work]').disabled=!item || !store.can('project:read');
    q('[data-return-review]').hidden=!item || remember.review?.shot!==id || !store.can('review:read');
    if(q('[data-video]')) q('[data-video]').disabled=!item;
    const lead=item?.line;
    const fill=tab===0 && lead && ctx.canWrite;
    q('[data-direction]').innerHTML= item
      ? `<span>${esc(lead? [lead.speaker,lead.text].filter(Boolean).join(' · '):row?.summary || '暂无台词')}</span>
         ${fill?'<button class="btn sm" data-fill>带入台词</button>':''}`
      : ['点左侧分镜查看台词，或按本集批量建立配音草稿。','配乐以片头为起点。登记音乐描述后，可导入本地文件。','选择就绪的台词，检查对应镜头的画面。','整集环境音从片头起算，动作音效可选镜头。'][tab];
    filterRecords();
    const preview=q('[data-review-cursor]');
    const choice=remember.review?.artifactChoice;
    preview.hidden=q('[data-return-review]').hidden || !start;
    let at=preview.hidden ? null : episodePosition(item,choice,Math.round(choice.time*1000));
    if (!preview.hidden) preview.textContent = at==null
      ? '审片来源不在本镜当前剪辑范围，时间线从镜头开头显示。'
      : '来自审片 #'+choice.jobId+' · 已定位到本集 '+(at/1000).toFixed(3)+' 秒';
    const film = remember.film;
    if (preview.hidden && item && film?.shotId===id && film.pid===pid && film.eid===episode.id && start) {
      preview.hidden=false;
      at=episodePosition(item,film,film.fileMs);
      preview.textContent = at==null ? '原片或剪点已变，已定位到镜头开头。'
        : '来自工作版 · 第 '+item.seq+' 镜 · 试听从本集 '+(at/1000).toFixed(3)+' 秒开始';
    }
    if (start) {
      const ms=at ?? (item?.start_ms || 0);
      start.value=String(ms/1000);
      cursor(ms);
    }
    syncTimeline();
    audition.focus(ctx.focus);
  }
  shot?.addEventListener('change',()=>{if(shot.value!=='missing')focus(Number(shot.value),false)});
  focus(ctx.focus,false);
  q('[data-next-gap]').onclick=()=>{
    const cues=all('[data-missing]');
    const i=cues.findIndex(b=>Number(b.dataset.cue)===ctx.focus);
    const next=cues.slice(i+1).concat(cues.slice(0,i+1)).find(b=>b.dataset.missing==='true');
    next?.click();
  };
  const gaps=q('[data-gaps]');
  gaps.onclick=()=>{
    const show=gaps.getAttribute('aria-pressed')!=='true';
    gaps.setAttribute('aria-pressed',String(show));
    all('[data-missing]').forEach(b=>b.hidden=show && b.dataset.missing!=='true');
    q('[data-no-gaps]').hidden=!show || !!q('[data-missing=true]');
    centerCue();
  };
  root.addEventListener('click',async e=>{
    const b=e.target.closest('button');
    if(!b || b.disabled || !root.contains(b))return;
    const d=b.dataset;
    if('reload' in d) return refresh();
    if('cue' in d && !signal.aborted && !store.pendingEpisodeWrite && store.currentId===pid && store.currentEpisodeId===episode.id)
      return focus(Number(d.cue));
    if(!active())return;
    const entry={project_id:pid,episode_id:episode.id,shot_id:ctx.focus};
    try {
      if('auAt' in d && start) {
        start.value=String(Number(d.auAt)/1000);
        start.dispatchEvent(new Event('input',{bubbles:true}));
        q('[data-mix-ruler]').focus({preventScroll:true});
        q('.au-timeline').scrollIntoView({block:'start'});
      }
      if(d.switch) {
        remember.kind=d.switch;
        gotoEntry({...entry,module:'audio',sub:tabFor(d.switch)});
      }
      if ('returnReview' in d && remember.review?.shot===ctx.focus) {
        const ref=remember.review;
        return gotoEntry({...entry,module:'review',sub:1,job_id:ref.jobId,
          reviewReturn:{...ref,fromDesktop:true},onEnter:()=>{delete remember.review;}});
      }
      const origin={tab,shot:ctx.focus};
      if('auScript' in d)fromAudio({module:'writing',sub:2},origin);
      if('work' in d)fromAudio({...entry,module:'shot'},origin);
      if(d.jobLink)fromAudio({module:'generate',sub:0,job_id:Number(d.jobLink)},
        {...origin,clip:Number(b.closest('[data-record]').dataset.record)});
      if('video' in d){
        const s=ctx.shots.find(s=>s.id===ctx.focus);
        if(s)gotoEntry({module:'generate',sub:0,jobPrefill:{projectId:pid,episodeId:episode.id,
          shotId:s.id,capability:'video',sceneKey:'shot_video',prompt:s.prompt||s.summary,
          params:{},requireReferenceImage:true}});
      }
      if('fill' in d) {
        const line=chosen()?.line;
        if(line){
          const values = ()=>['#audio-text','#audio-speaker','#audio-kind'].map(sel=>q(sel).value);
          const before=values();
          const [typed,name,kind]=before.map(s=>s.trim());
          if ((typed && typed!==line.text) || (name && name!==line.speaker) || (kind!=='dialogue' && (typed || name))) {
            const replace = await confirmDanger({title:'换成本镜台词？', body:'将替换当前未登记的正文、说话人和素材类型。',
              okText:'替换台词', danger:false, scope:b});
            if (!replace || !active() || chosen()?.line!==line || values().some((s,i)=>s!==before[i])) return;
          }
          q('#audio-speaker').value=line.speaker;
          q('#audio-text').value=line.text;
          q('#audio-kind').value='dialogue';
          q('#audio-kind').dispatchEvent(new Event('change',{bubbles:true}));
          q('#audio-text').dispatchEvent(new Event('input',{bubbles:true}));
          q('#audio-text').focus();
        }
      }
      if(d.level) editLevel(open,find(d.level),ctx);
    } catch(err) {if(!signal.aborted)message(err.message);}
  },{signal});
  if(q('#audio-kind') && tabFor(remember.kind)===tab && !q('#audio-text').value && !q('#audio-speaker').value) {
    q('#audio-kind').value=remember.kind;
    q('#audio-kind').dispatchEvent(new Event('change',{bubbles:true}));
  }
  delete remember.kind;
}
