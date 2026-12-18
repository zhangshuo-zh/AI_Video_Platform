/** 只修改未完成素材的说话人和文本，关联镜头、类型和备注保持原值。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { bindModalDismiss } from '../util.js';

export function bindAudioEdit(root, signal, refresh, clips) {
  const buttons = root.querySelectorAll('[data-audio-edit]');
  if (!buttons.length || !store.can('audio:write') || signal?.aborted) return;
  const editable = clip => clip?.project_id === store.currentId && ['draft', 'failed'].includes(clip.status);
  const byId = new Map(clips.filter(editable).map(clip => [clip.id, clip]));
  const modal = document.createElement('div');
  modal.id = 'audio-edit';
  modal.hidden = true;
  modal.className = 'modal';
  modal.innerHTML = `
    <form class="modal-box" role="dialog" aria-modal="true" aria-labelledby="audio-edit-title">
      <div class="modal-head neutral" id="audio-edit-title">编辑音频素材</div>
      <div class="modal-body">
        <label class="modal-label" for="audio-edit-speaker">说话人（可选）</label>
        <input class="ctl" id="audio-edit-speaker" maxlength="80" autocomplete="off" placeholder="填写角色名以匹配音色">
        <label class="modal-label" for="audio-edit-text">正文</label>
        <textarea class="ctl" id="audio-edit-text" rows="5" required maxlength="4000"></textarea>
        <p class="hint">保存只更新素材，不会提交配音或生成任务。</p>
        <p class="modal-err" role="alert" id="audio-edit-error"></p>
      </div>
      <div class="modal-actions">
        <button class="btn" type="button" id="audio-edit-cancel">取消</button>
        <button class="btn primary" type="submit" id="audio-edit-save">保存</button>
      </div>
    </form>`;
  root.append(modal);
  const speaker = modal.querySelector('#audio-edit-speaker');
  const body = modal.querySelector('#audio-edit-text');
  const error = modal.querySelector('#audio-edit-error');
  const cancel = modal.querySelector('#audio-edit-cancel');
  const save = modal.querySelector('#audio-edit-save');
  let current = null;
  const active = () => !signal?.aborted && modal.isConnected && editable(current);

  function close() {
    if (save.disabled) return;
    modal.hidden = true;
    current = null;
  }
  cancel.onclick = close;
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', () => modal.remove(), { once: true });

  for (const button of buttons) {
    const clip = byId.get(Number(button.dataset.audioEdit));
    if (!clip) continue;
    button.onclick = () => {
      if (current || !editable(clip) || !modal.isConnected) return;
      current = clip;
      const title = ['编辑' + clip.kind_label, clip.episode_id && `第 ${clip.episode_seq} 集`,
        clip.shot_id && `第 ${clip.shot_seq} 镜`];
      modal.querySelector('#audio-edit-title').textContent = title.filter(Boolean).join(' · ');
      speaker.value = clip.speaker || '';
      body.value = clip.text;
      error.textContent = '';
      modal.hidden = false;
    };
  }

  modal.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    if (!active() || save.disabled) return;
    const text = body.value.trim();
    if (!text) {
      error.textContent = '正文不能为空。';
      body.focus();
      return;
    }
    const { id, kind, notes } = current;
    save.disabled = cancel.disabled = speaker.readOnly = body.readOnly = true;
    save.textContent = '正在保存…';
    error.textContent = '';
    try {
      await api.updateAudioClip(id, { kind, notes, speaker: speaker.value.trim(), text });
    } catch (err) {
      if (active()) error.textContent = err.message;
      return;
    } finally {
      save.disabled = cancel.disabled = speaker.readOnly = body.readOnly = false;
      save.textContent = '保存';
    }
    if (active()) {
      close();
      refresh();
    }
  };
}
