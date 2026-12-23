import { api } from '../api.js';
import { store } from '../store.js';
import { openModal, bindModalDismiss, escapeHtml as esc, withBusy } from '../util.js';
import { timeLabel } from '../ui/track-layout.js';

// 对话框只保留本次编辑的表单，写入前再核对当前用户所在的项目与分集。
export function audioEditor(root, signal, active, refresh) {
  let modal;
  function close() {
    if (!modal || modal.querySelector('[aria-busy]')) return;
    modal.hidden = true;
    modal.remove();
    modal = null;
  }
  signal.addEventListener('abort', () => modal?.remove(), { once:true });
  return (title, body, save) => {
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
    const cancel = form.querySelector('[data-dismiss]');
    cancel.onclick = close;
    form.onsubmit = async e => {
      e.preventDefault();
      const button = form.querySelector('button[type=submit]');
      if (!save || !active() || !button || button.disabled) return;
      cancel.disabled = true;
      try {
        await withBusy(button,'保存中…',() => save(new FormData(form)));
        if (active()) { close(); refresh(); }
      } catch (err) {
        form.querySelector('.modal-err').textContent = err.message;
      } finally { cancel.disabled = false; }
    };
    openModal(modal, form.querySelector('input:not(:disabled)') || cancel);
  };
}

export async function editVoice(open, voice) {
  const data = await api.assetProfile(voice.asset_id);
  // 全局角色会影响多个项目，继续由有全局写权限的资产中心维护。
  const writable = store.can('asset:write') && !voice.shared;
  const disabled = writable ? '' : 'disabled';
  open(`角色音色 · ${voice.asset_name}`,`
    <label>声线描述<input name="voice" class="ctl" maxlength="80" value="${esc(data.tts_voice)}" ${disabled}
      placeholder="例如，年轻女声，声音清亮"></label>
    <label>表演情绪<input name="mood" class="ctl" maxlength="200" value="${esc(data.tts_mood)}" ${disabled}
      placeholder="例如，压低声音，语气警觉"></label>
    <label>语速倍率<input name="rate" class="ctl" type="number" min="0.5" max="2" step="0.01"
      value="${data.tts_rate}" required ${disabled}></label>
    <p class="hint">${voice.shared ? '全局角色请在资产中心修改。' : '与资产中心共用人物档案。'}提交新配音时读取配置，已录制的声音不会改变。</p>`,
    writable ? values => api.saveAssetProfile(voice.asset_id, {
      biography:data.biography, personality:data.personality, growth_arc:data.growth_arc, text_prompt:data.text_prompt,
      tts_voice:values.get('voice').trim(), tts_mood:values.get('mood').trim(),
      tts_rate:Number(values.get('rate')), seen_version:data.version,
    }) : null);
}

export function levelChange(c, enabled, offset = c.offset_ms, gain = c.clip_gain_db) {
  return { clip_id:c.clip_id ?? c.id, revision:c.mix_revision ?? c.revision, enabled, offset_ms:offset, gain_db:gain };
}

export function editLevel(open, c, ctx) {
  const disabled = ctx.canWrite ? '' : 'disabled';
  const anchor = c.kind !== 'music' && c.shot_id ? `第 ${c.shot_seq} 镜起点` : '片头';
  const base = c.start_ms - c.offset_ms;
  const total = ctx.desk.total_ms;
  const maxOffset = Math.min(3600000, Math.max(0,total-base-1));
  open(`${c.kind_label} · #${c.id} ${c.speaker}`,`
    <p>${esc(c.text)}</p>
    <label class="au-check"><input name="enabled" type="checkbox" ${c.mix_enabled?'checked':''} ${disabled}>
      参与混音</label>
    <label>相对${anchor}延迟（秒）<input name="delay" class="ctl" type="number" min="0" max="3600" step="0.001"
      value="${c.offset_ms/1000}" required ${disabled}></label>
    <label>片段增益（dB）<input name="gain" class="ctl" type="number" min="-60" max="12" step="any"
      value="${c.clip_gain_db}" required ${disabled}></label>
    <p class="hint">锚点 ${timeLabel(base)} · 原长 ${c.duration_ms?timeLabel(c.duration_ms):'待确认'} · 片尾 ${timeLabel(total)}。取消参与将保留原件。更改仅影响后续合成。</p>`,
    ctx.canWrite ? values => {
      const offset = Math.round(Number(values.get('delay'))*1000);
      if (values.has('enabled') && total && offset > maxOffset) throw Error('声音入点需要早于片尾');
      return api.saveMix(ctx.pid,ctx.episode.id,[levelChange(c,values.has('enabled'),offset,Number(values.get('gain')))]);
    } : null);
}
