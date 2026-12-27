/** 原音与混音共用播放器。可跨句试听，但一键选用只能互换同一段的两个版本。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc, withBusy } from '../util.js';
import { timeLabel } from '../ui/track-layout.js';
import { bindAudition, clipUrl } from '../ui/audio-playback.js';
import { levelChange, saveLevels } from './audio-editor.js';
import { stamp } from './audio-level.js';
import { localPosition } from './preparation.js';

const label = c => `#${c.id} · ${c.shot_id?'镜 '+c.shot_seq:'整集'} · ${c.speaker || c.kind_label} · ${c.text.slice(0,36)}`;
const letter = i => i ? 'B' : 'A';

function difference(a,b) {
  if (!a || !b) return '选另一条素材可同位置试听。';
  if (a.id===b.id) return 'A 和 B 是同一条，请更换一条。';
  if (a.shot_id!==b.shot_id || a.kind!==b.kind) return '镜头或类型不同，仅供试听。';
  if (a.speaker!==b.speaker || a.role!==b.role || a.ambiguous || b.ambiguous)
    return '说话人、名称不同或角色待核对，仅供试听。';
  if (a.text!==b.text) return '台词或描述不同，仅供试听。';
  if (a.offset_ms!==b.offset_ms) return '入点不同，请在混音设置里分别调整。';
  if (a.error || b.error) return '素材异常，请先检查文件与入点。';
  return '';
}

export function listening(ctx) {
  return `<section class="au-compare" aria-label="对比试听" data-fluid-picks>
    <header><h2>对比试听</h2><span data-ab-count></span></header>
    <div class="au-listen">
      <small data-ab-empty>本镜暂无可试听的原音。</small>
      ${[0,1].map(i=>`<div class="au-version" data-ab-slot="${i}" hidden>
        <select class="ctl sm" data-option="${i}" aria-label="候选 ${letter(i)}"></select>
        <button type="button" class="btn sm" data-hear="${i}">听 ${letter(i)}</button>
        <small data-ab-meta></small>
      </div>`).join('')}
      <label class="au-check" hidden><input type="checkbox" data-align checked> 切换时保持播放位置</label>
      ${ctx.canWrite?`<div class="au-choice" hidden>
        <button type="button" class="btn sm" data-keep="0">选用 A</button>
        <button type="button" class="btn sm" data-keep="1">选用 B</button>
      </div>`:''}
      <small data-pair-note></small>
      <div class="au-now" hidden>
        <b aria-live="polite" data-listener-label></b>
        <button type="button" class="btn xs" data-ab-stop>停止</button>
      </div>
      <audio controls hidden preload="none" aria-label="音频试听" data-listener></audio>
      <small role="status" data-audio-message></small>
    </div>
  </section>`;
}

export function bindListening(root,signal,ctx,{active,message,refresh,cursor}) {
  const q=s=>root.querySelector(s);
  const {pid,episode,desk,tab}=ctx;
  const owner=store.user?.id;
  const panel=q('.au-compare'), player=q('[data-listener]'), start=q('#au-start');
  const {play,release}=bindAudition(root,signal,message);
  const slots=[...panel.querySelectorAll('[data-ab-slot]')];
  const choices=slots.map(s=>s.querySelector('select'));
  const keep=[...panel.querySelectorAll('[data-keep]')];
  const mixButton=q('[data-mix-listen]'), status=q('[data-mix-status]');
  const mixLabel=mixButton?.textContent;
  const memory=localPosition('audio-compare');
  const valid=()=>active() && panel.isConnected && store.user?.id===owner && store.can('audio:read');
  const playable=ctx.playable.filter(c=>c.project_id===pid && c.episode_id===episode.id && (!c.job_id || ctx.listen));
  let current, sources=[], pair=[], clip, mixStart, pending, saving=false;
  const find=id=>sources.find(c=>c.id===Number(id));
  const remember=()=>{ memory[tab]={scope:current, ids:pair.map(c=>c?.id)}; };

  function draw() {
    if (signal.aborted || !panel.isConnected) return;
    const [a,b]=pair, reason=difference(a,b);
    const canCompare=sources.length>1;
    q('[data-ab-count]').textContent=`原音 · ${sources.length} 条`;
    q('[data-ab-empty]').hidden=!!a;
    q('[data-ab-empty]').textContent=current?'本镜暂无可试听的原音。':'导入或生成就绪后，可在这里试听。';
    slots.forEach((slot,i)=>{
      const c=pair[i], button=slot.querySelector('[data-hear]');
      slot.hidden=!a || (i===1 && !canCompare);
      slot.classList.toggle('au-selected',!!c && c===clip);
      const value=c?String(c.id):'';
      if (choices[i].value!==value) choices[i].value=value;
      choices[i].title=c?label(c):'';
      choices[i].disabled=saving;
      button.disabled=!c || (i===1 && a===b);
      const on=!!c && c===clip && !player.paused;
      button.setAttribute('aria-pressed',String(on));
      button.textContent=(on?'暂停 ':'听 ')+letter(i);
      slot.querySelector('[data-ab-meta]').textContent=c ?
        [c.kind_label,c.duration_ms?timeLabel(c.duration_ms):'时长待核对',c.mix_enabled?'入混':'备选'].join(' · ') : '';
    });
    q('[data-align]').parentElement.hidden=!canCompare;
    if(keep.length) {
      q('.au-choice').hidden=!canCompare;
      keep.forEach((btn,i)=>{
        const used=!reason && pair[i].mix_enabled && !pair[1-i].mix_enabled;
        btn.disabled=saving || !!reason || used;
        if (!btn.hasAttribute('aria-busy')) btn.textContent=used?letter(i)+' 已选用':'选用 '+letter(i);
      });
    }
    q('[data-pair-note]').textContent=!canCompare?'':reason || (keep.length?'只切换这两条，另一条保留为备选。':'仅可试听，不修改入混状态。');
    q('.au-now').hidden=player.hidden;
    if (mixButton && !mixButton.hasAttribute('aria-busy')) {
      const loaded=mixStart!=null && !player.error && !player.ended;
      mixButton.textContent=loaded?mixLabel.replace('试听',player.paused?'继续':'暂停'):mixLabel;
      if (status && mixStart!=null) {
        const state=player.error?'无法播放，请重试':player.ended?'试听结束':player.paused?'已暂停':'试听中';
        status.textContent='本集混音 · '+stamp(mixStart)+' 起 · '+state;
      }
    }
    for(const btn of root.querySelectorAll('[data-solo]')){
      const on=clip?.id===Number(btn.dataset.solo) && !player.paused;
      if (btn.getAttribute('aria-pressed')===String(on)) continue;
      btn.setAttribute('aria-pressed',String(on));
      btn.textContent=on?'暂停':'试听';
    }
  }

  function stop() {
    pending?.abort();
    pending=null;
    if (mixStart!=null && start.validity.valid && Number.isFinite(start.valueAsNumber)) cursor(start.valueAsNumber*1000);
    mixStart=clip=undefined;
    release();
    if (status) status.textContent='';
    message('');
    draw();
  }
  function choose(a,b) {
    pair=[a, b || sources.find(c=>!difference(a,c))];
    remember();
    draw();
  }
  function focus(id) {
    const next=id||null;
    if (next===current) return;
    if (current!==undefined) stop();
    current=next;
    sources=playable.filter(c=>!current || c.shot_id===current || tab===1 || (tab===3 && !c.shot_id));
    for (const button of root.querySelectorAll('.au-clip [data-compare]')) button.hidden=sources.length<2;
    const options=sources.map(c=>`<option value="${c.id}">${esc(label(c))}</option>`).join('');
    choices.forEach((el,i)=>{el.innerHTML=(i?'<option value="">选择 B 对比</option>':'')+options;});
    const prior=memory[tab];
    const [a,b]=prior?.scope===current ? prior.ids.map(find) : [];
    const local=sources.find(c=>c.shot_id===current && c.mix_enabled);
    choose(a || local || sources.find(c=>c.mix_enabled) || sources[0],a && b);
  }
  function compare(c) {
    const source=find(c?.id);
    if (!source || !valid() || saving) return;
    stop();
    choose(source);
    panel.scrollIntoView({block:'nearest'});
    q('[data-hear="0"]').focus({preventScroll:true});
  }
  choices.forEach((el,i)=>el.onchange=()=>{
    if (!valid() || saving) return;
    const item=find(el.value);
    if (clip) stop();
    if (i) pair[1]=item;
    else if (item) {
      if (item===pair[1]) pair[1]=pair[0];
      pair[0]=item;
    }
    remember();
    draw();
  });

  function toggle() {
    if (player.error || player.ended || !player.hasAttribute('src')) return false;
    if (!player.paused) player.pause();
    else {
      const source=player.src;
      message('');
      player.play().catch(err=>{
        if (valid() && player.src===source && err.name!=='AbortError') message('请点播放器的播放键试听。');
      });
    }
    return true;
  }
  function hear(c,align=false) {
    if (!valid() || !c || !sources.includes(c) || (c.job_id && !store.can('job:read'))) return;
    if (clip===c && toggle()) return;
    const offset=align && clip && pair.includes(clip) && !player.ended ? player.currentTime : 0;
    stop();
    clip=c;
    const index=pair.indexOf(c);
    play(clipUrl(c),(index<0?'单听':letter(index))+' · '+label(c),offset);
    draw();
  }

  async function listenMix(){
    if (!valid() || pending || !ctx.listen || !store.can('job:read') || !store.can('doc:read')) return;
    const ms=Math.round(start.valueAsNumber*1000);
    if (!start.validity.valid || !Number.isFinite(ms) || ms<0 || ms>=desk.total_ms) {
      const text='试听起点应在本集范围内。';
      if(status)status.textContent=text;
      message(text);
      start.focus();
      return;
    }
    if (ms===mixStart && toggle()) return;
    stop();
    const request=pending=new AbortController();
    if(status)status.textContent='正在准备混音…';
    try {
      const blob=await withBusy(mixButton,'准备混音…',()=>api.audition(pid,episode.id,
        {start_ms:ms,revision:desk.revision},request.signal));
      if (request!==pending || !valid()) return;
      mixStart=ms;
      play(blob,'本集混音 · 从 '+stamp(ms)+' 开始');
      draw();
    } catch(err) {
      if (request===pending && valid()) {
        message(err.message);
        if(status)status.textContent=err.message;
      }
    } finally { if (request===pending) pending=null; }
  }
  signal.addEventListener('abort',()=>pending?.abort(),{once:true});
  start?.addEventListener('input',()=>{if(pending || mixStart!=null) stop();},{signal});
  q('#audio-ep')?.addEventListener('change',stop,{signal});
  player.addEventListener('timeupdate',()=>{if(mixStart!=null && valid()) cursor(mixStart+player.currentTime*1000);},{signal});
  player.addEventListener('play',draw,{signal});
  player.addEventListener('pause',draw,{signal});
  player.addEventListener('ended',draw,{signal});
  player.addEventListener('error',draw,{signal});
  root.addEventListener('play',e=>{if(e.target!==player && e.target.tagName==='AUDIO')stop();},{capture:true,signal});

  async function select(btn,i) {
    if (saving || !ctx.canWrite || !store.can('audio:write') || difference(...pair)) return;
    const changes=pair.map((c,index)=>levelChange(c,index===i));
    saving=true;
    stop();
    try {
      await withBusy(btn,'保存中…',()=>saveLevels(ctx,changes));
      if (valid()) refresh();
    } catch (err) {
      saving=false;
      if(valid()) { draw();message(err.message); }
    }
  }
  root.addEventListener('click',e=>{
    const b=e.target.closest('button');
    if(!b || b.disabled || !valid())return;
    const d=b.dataset;
    if (d.compare) compare(find(d.compare));
    if (d.solo) hear(find(d.solo));
    if (d.hear) hear(pair[Number(d.hear)],q('[data-align]').checked);
    if (keep.includes(b)) select(b,Number(d.keep));
    if ('abStop' in d) stop();
    if (b===mixButton) listenMix();
  },{signal});
  return {focus,hear,compare,stop};
}
