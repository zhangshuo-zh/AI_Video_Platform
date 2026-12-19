/** 没有可靠帧率时只展示单镜时间。精确跳转和时间尺共用同一播放器。 */
import { bindModalDismiss, closeModal, openModal, composingKey } from '../util.js';

export function mountSeekDialog(host, button, player, seek) {
  const modal = document.createElement('div');
  modal.className = 'modal ui-dialog';
  modal.hidden = true;
  modal.innerHTML = `<form class="modal-box" role="dialog" aria-modal="true" aria-labelledby="ws-time-title" novalidate>
    <div class="modal-head neutral" id="ws-time-title">定位到单镜时间</div>
    <div class="modal-body">
      <label>从本镜开头起算（秒）<input type="text" class="ctl" inputmode="decimal" autocomplete="off"
        aria-describedby="ws-time-range ws-time-error" required></label>
      <p class="hint" id="ws-time-range"></p>
      <p class="ws-warn" id="ws-time-error" role="alert"></p>
    </div>
    <div class="modal-actions"><button type="button" class="btn">取消</button>
      <button type="submit" class="btn primary">定位</button></div>
  </form>`;
  host.append(modal);
  const input = modal.querySelector('input');
  const error = modal.querySelector('[role=alert]');
  const close = () => closeModal(modal);
  bindModalDismiss(modal, close);
  modal.querySelector('button').onclick = close;
  const reset = () => { error.textContent = ''; input.removeAttribute('aria-invalid'); };
  button.onclick = () => {
    if (!Number.isFinite(player.duration)) return;
    player.pause();
    reset();
    input.value = player.currentTime.toFixed(3);
    modal.querySelector('#ws-time-range').textContent = `范围 0 至 ${player.duration.toFixed(3)} 秒。`;
    openModal(modal, input, button);
    input.select();
  };
  input.addEventListener('input', reset);
  input.addEventListener('keydown', e => {
    if (composingKey(e) && e.key === 'Enter') e.preventDefault();
  });
  modal.addEventListener('submit', e => {
    e.preventDefault();
    const value = input.value.trim();
    if (!/^(?:[0-9]+\.?[0-9]*|\.[0-9]+)$/.test(value) || Number(value) > player.duration) {
      input.setAttribute('aria-invalid', 'true');
      error.textContent = '请输入本镜时长内的秒数。';
      input.focus();
      return;
    }
    seek(Number(value));
    close();
  });
}
