/** 角色档案以资产 ID 区分，台词只保存姓名。填入前按服务端规则排除同名误选。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc, withBusy } from '../util.js';
import { editVoice } from './audio-editor.js';

const key = name => name.trim().toLowerCase();
const voiceName = v => v.tts_voice || '默认声线';

function byName(people) {
  const index=new Map();
  for (const voice of people) {
    const name=key(voice.asset_name);
    if (!index.has(name)) index.set(name,[]);
    index.get(name).push(voice);
  }
  return index;
}

export function voices(ctx) {
  const people=ctx.desk.voices;
  if (!people.length) return `<div class="au-note">${store.can('asset:read')
    ? '可在资产中心建立角色，再来设置声线。' : '当前账号没有角色档案的读取权限。'}</div>`;
  const names=byName(people);
  return `<section class="au-cast" aria-label="角色声线">
    <header><h2>角色声线</h2><span data-cast-count>${people.length} 位</span>
      <button type="button" class="btn sm" data-cast-bound aria-pressed="false" hidden>仅本镜</button></header>
    ${people.length>3?`<input type="search" class="ctl sm" data-cast-search
      placeholder="查角色、声线或情绪" aria-label="查角色、声线或情绪">`:''}
    <div class="au-voices">${people.map(v=>{
      const duplicate=names.get(key(v.asset_name)).length>1;
      return `<div data-person="${v.asset_id}">
        <button type="button" data-voice="${v.asset_id}" aria-haspopup="dialog"
          title="${esc([v.asset_name, voiceName(v), v.tts_mood, '打开角色声线'].filter(Boolean).join(' · '))}">
          <b>${esc(v.asset_name)}${duplicate?` · #${v.asset_id}`:''}${v.shared?' · 共享':''}<span data-cast-tag hidden>本镜</span></b>
          <small>${esc(voiceName(v))} · ${v.tts_rate}×${v.tts_mood?' · '+esc(v.tts_mood):''}</small></button>
        ${ctx.canWrite?`<button type="button" class="btn sm" data-cast="${v.asset_id}"
          aria-label="填入${esc(v.asset_name)}${duplicate?` #${v.asset_id}`:''}">填入</button>`:''}</div>`;
    }).join('')}</div>
    <div data-cast-empty hidden><span></span><button type="button" class="btn sm ghost" data-cast-reset>查看全部</button></div>
    <small data-cast-note role="status"></small>
  </section>`;
}

// 与 services.audio._resolve_character_voice 一致。两个角色同名且本镜未绑定时，优先本项目角色。
// 声线列表不含别名，只有本镜还绑定其他角色时才需要进一步核对别名。
async function resolveName(ctx, voice, names, roles, signal) {
  const name=key(voice.asset_name);
  const same=names.get(name);
  const bound=new Set(same.filter(v=>roles.has(v.asset_id)).map(v=>v.asset_id));
  if (bound.size>1) return null;
  if (roles.size>bound.size) {
    const assets=await api.assets(ctx.pid,'character','all',{signal});
    for (const asset of assets) {
      if (roles.has(asset.id) && asset.aliases?.some(alias=>key(alias)===name)) bound.add(asset.id);
    }
  }
  if (bound.size) return bound.size===1 ? [...bound][0] : null;
  const local=same.filter(v=>!v.shared);
  const preferred=local.length ? local : same;
  return preferred.length===1 ? preferred[0].asset_id : null;
}

export function bindCast(root, signal, ctx, {open, active}) {
  const panel=root.querySelector('.au-cast');
  if (!panel) return ()=>{};
  const q=s=>panel.querySelector(s);
  const search=q('[data-cast-search]'), narrow=q('[data-cast-bound]'), list=q('.au-voices');
  const empty=q('[data-cast-empty]'), note=q('[data-cast-note]');
  const speaker=root.querySelector('#audio-speaker'), text=root.querySelector('#audio-text');
  const names=byName(ctx.desk.voices);
  const rows=[...list.children].map((el,i)=>{
    const v=ctx.desk.voices[i];
    const cast=el.querySelector('[data-cast]');
    if (cast && (!text || !speaker)) cast.remove();
    return {el,v,words:key([v.asset_name,voiceName(v),v.tts_mood,'#'+v.asset_id].join(' '))};
  });
  let roles=new Set(), intent=0;
  const user=store.user?.id;
  function filter() {
    const term=key(search?.value || '');
    const bound=narrow.getAttribute('aria-pressed')==='true';
    let count=0;
    for (const {el,v,words} of rows) {
      el.hidden=(bound && !roles.has(v.asset_id)) || !words.includes(term);
      if (!el.hidden) count++;
    }
    list.scrollTop=0;
    q('[data-cast-count]').textContent=count===rows.length?`${count} 位`:`${count} / ${rows.length} 位`;
    empty.hidden=count>0;
    empty.querySelector('span').textContent=bound && !roles.size?'本镜尚未绑定角色':'未找到角色';
    note.textContent='';
  }
  search?.addEventListener('input',filter);
  narrow.onclick=()=>{
    narrow.setAttribute('aria-pressed',String(narrow.getAttribute('aria-pressed')!=='true'));
    filter();
  };
  q('[data-cast-reset]').onclick=()=>{
    narrow.setAttribute('aria-pressed','false');
    if (search) search.value='';
    filter();
    search?.focus({preventScroll:true});
  };
  panel.addEventListener('click',async e=>{
    const btn=e.target.closest('[data-voice],[data-cast]');
    if (!btn || btn.disabled || !active()) return;
    const id=Number(btn.dataset.voice || btn.dataset.cast);
    const voice=ctx.desk.voices.find(v=>v.asset_id===id);
    if (!voice || !store.can('asset:read')) return;
    const ticket=++intent;
    const current=()=>ticket===intent && user===store.user?.id && active() && store.can('asset:read');
    note.textContent='';
    try {
      if (btn.dataset.voice) {
        await withBusy(btn,'读取…',()=>editVoice(open,voice,signal,current));
        return;
      }
      if (!speaker || !text || !ctx.canWrite || !store.can('audio:write')) return;
      const prior=speaker.value;
      const winner=await withBusy(btn,'核对…',()=>resolveName(ctx,voice,names,roles,signal));
      if (!current() || !store.can('audio:write') || prior!==speaker.value || speaker.disabled || text.disabled) return;
      if (winner!==id) {
        const other=ctx.desk.voices.find(v=>v.asset_id===winner);
        note.textContent=other ? `此姓名会匹配「${other.asset_name}」#${winner}，请核对镜头绑定或使用唯一别名。`
          : '存在同名角色，请在分镜中只绑定一位，或手动填写唯一别名。';
        return;
      }
      if (!voice.asset_name.trim() || (speaker.maxLength>0 && voice.asset_name.length>speaker.maxLength)) {
        note.textContent='姓名为空或过长，请手动填写唯一别名。';
        return;
      }
      speaker.value=voice.asset_name;
      speaker.dispatchEvent(new Event('input',{bubbles:true}));
      text.focus();
    } catch (err) {
      if (current()) note.textContent=err.message || '读取失败，请稍后重试。';
    }
  },{signal});
  return item=>{
    intent++;
    roles=new Set(item?.roles || []);
    narrow.hidden=!item || rows.length===1;
    if (!item) narrow.setAttribute('aria-pressed','false');
    const first=[], rest=[];
    for (const {el,v} of rows) {
      const bound=roles.has(v.asset_id);
      el.classList.toggle('au-bound',bound);
      el.querySelector('[data-cast-tag]').hidden=!bound;
      (bound ? first : rest).push(el);
    }
    // 键盘移动和视觉顺序保持一致，切镜时复用按钮。
    list.replaceChildren(...first,...rest);
    filter();
  };
}
