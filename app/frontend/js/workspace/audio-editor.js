import { tabDraft, textDraft } from '../studio/drafts.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { openModal, bindModalDismiss, escapeHtml as esc, withBusy } from '../util.js';

// 对话框只保留本次编辑的表单，写入前再核对当前用户所在的项目与分集。
export function audioEditor(root, signal, active, refresh) {
  let modal, draft;
  function close() {
    if (!modal || modal.querySelector('[aria-busy]')) return;
    draft?.close();
    draft = null;
    modal.hidden = true;
    modal.remove();
    modal = null;
  }
  signal.addEventListener('abort', () => modal?.remove(), { once:true });
  return (title, body, save, identity) => {
    if (modal || !active()) return;
    modal = document.createElement('div');
    modal.className = 'modal ui-panel au-modal';
    modal.hidden = true;
    modal.innerHTML = `<form class="modal-box" role="dialog" aria-modal="true" aria-labelledby="au-title">
      <div class="modal-head neutral" id="au-title">${esc(title)}</div>
      <div class="modal-body">${body}<p class="modal-err" role="alert"></p></div>
      <div class="modal-actions"><button class="btn" type="button" data-dismiss>${save?'取消':'关闭'}</button>
        ${save?'<button class="btn primary" type="submit">保存</button>':''}</div></form>`;
    root.append(modal);
    bindModalDismiss(modal, close);
    const form = modal.querySelector('form');
    const panel = form.querySelector('.modal-body');
    if (save && identity) draft = textDraft({
      box: tabDraft('audio-settings', store.currentId, ...identity),
      fields: [...panel.querySelectorAll('input[name]')], host: panel, signal,
      restored:()=>form.dispatchEvent(new Event('input')),
    });
    const cancel = form.querySelector('[data-dismiss]');
    cancel.onclick = close;
    form.onsubmit = async e => {
      e.preventDefault();
      const button = form.querySelector('button[type=submit]');
      if (!save || !active() || !button || button.disabled) return;
      panel.inert = cancel.disabled = true;
      try {
        await withBusy(button,'保存中…',() => save(new FormData(form)));
        draft?.clear();
        draft = null;
        if (active()) { close(); refresh(); }
      } catch (err) {
        const error=form.querySelector('.modal-err');
        error.textContent = err.message;
        error.scrollIntoView({block:'nearest'});
      } finally { panel.inert = cancel.disabled = false; }
    };
    openModal(modal, form.querySelector('input:not(:disabled)') || cancel);
    return form;
  };
}

export async function editVoice(open, voice, signal, current) {
  const data = await api.assetProfile(voice.asset_id,{signal});
  if (!current()) return;
  if (data.asset_id!==voice.asset_id || !data.version)
    throw Error('角色档案与当前声线不符，请刷新后重试。');
  // 全局角色会影响多个项目，继续由有全局写权限的资产中心维护。
  const writable = store.can('asset:write') && !voice.shared;
  const disabled = writable ? '' : 'disabled';
  const access=voice.shared?'共享角色 · 请在资产中心修改':writable?'本项目角色 · 与资产中心同步':'本项目角色 · 只读';
  open(`角色声线 · ${voice.asset_name}`,`
    <div class="au-cast-profile"><b>#${voice.asset_id}</b><span>${access}</span></div>
    <label>声线描述<input name="voice" class="ctl" maxlength="80" value="${esc(data.tts_voice)}" ${disabled}
      placeholder="例如，年轻女声，声音清亮"></label>
    <label>表演情绪<input name="mood" class="ctl" maxlength="200" value="${esc(data.tts_mood)}" ${disabled}
      placeholder="例如，压低声音，语气警觉"></label>
    <label>语速倍率 <small>0.5 至 2 倍，1 为原速</small>
      <input name="rate" class="ctl" type="number" min="0.5" max="2" step="0.01"
        inputmode="decimal" value="${data.tts_rate}" required ${disabled}></label>
    <p class="hint">新配音会使用这份档案，已有录音不受影响。</p>`,
    writable ? values => {
      if (!current() || !store.can('asset:write')) throw Error('角色或权限已变化，请重新打开档案。');
      return api.saveAssetProfile(voice.asset_id, {
        biography:data.biography, personality:data.personality, growth_arc:data.growth_arc, text_prompt:data.text_prompt,
        tts_voice:values.get('voice').trim(), tts_mood:values.get('mood').trim(),
        tts_rate:Number(values.get('rate')), seen_version:data.version,
      });
    } : null, ['voice', voice.asset_id, data.version]);
}

export function levelChange(c, enabled, offset = c.offset_ms, gain = c.clip_gain_db) {
  return { clip_id:c.clip_id ?? c.id, revision:c.mix_revision ?? c.revision, enabled, offset_ms:offset, gain_db:gain };
}

export async function saveLevels(ctx,changes) {
  const result=await api.saveMix(ctx.pid,ctx.episode.id,changes);
  if (!Array.isArray(result) || result.length!==changes.length || changes.some((change,index)=>{
    const saved=result[index];
    return saved?.id!==change.clip_id || saved.project_id!==ctx.pid ||
      saved.episode_id!==ctx.episode.id || saved.mix_revision!==change.revision+1 ||
      saved.offset_ms!==change.offset_ms || saved.clip_gain_db!==change.gain_db || saved.mix_enabled!==change.enabled;
  })) throw Error('返回的混音设置与当前片段不符，请刷新后核对。');
}
