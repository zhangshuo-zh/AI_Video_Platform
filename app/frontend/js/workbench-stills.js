import { api } from './api.js';
import { mediaFiles, reviewMediaIndex } from './review-media.js';
import { bindModalDismiss, escapeHtml, openModal } from './util.js';

// 候选按清单原件号标识。审核临时选件只改变排序，不能把相邻件的签字带过来。
export function stillCandidates(d, target) {
  const files = (d.keyframes?.jobs || []).flatMap(job =>
    job.capability === 'image' && job.status === 'succeeded'
      ? mediaFiles(job).filter(f => f.available).map(f => ({ ...f, job })) : []);
  if (files.length < 2) return files;
  const index = reviewMediaIndex(target);
  const current = files.findIndex(f => f.job.job_id === target?.job_id && f.index === index
    && f.job.artifact_version === target.artifact_version);
  if (current > 0) files.unshift(...files.splice(current, 1));
  const parent = files.findIndex(f => f.job.job_id === files[0].job.rework_of_job_id);
  if (parent > 1) files.splice(1, 0, ...files.splice(parent, 1));
  return files;
}

const key = f => f.job.job_id + ':' + f.index;
const title = f => '#' + f.job.job_id + ' · 第 ' + (f.index + 1) + ' 件';

export function stillComparison(d, target) {
  const files = stillCandidates(d, target);
  if (files.length < 2) return '';
  return `<div class="modal" id="sw-still-compare" hidden>
    <div class="modal-box wb-ab-box" role="dialog" aria-modal="true" aria-labelledby="sw-still-title">
      <div class="modal-head neutral" id="sw-still-title">第 ${d.setting.seq} 镜 · 关键帧对比</div>
      <div class="modal-body">
        <div class="still-tools cut-row">
          <button type="button" class="btn sm" data-still-mode="pair" aria-pressed="true">并排</button>
          <button type="button" class="btn sm" data-still-mode="wipe" aria-pressed="false">叠图滑动</button>
          <button type="button" class="btn sm" data-still-swap>交换 A / B</button>
        </div>
        <div class="still-grid" data-fluid-picks>
          ${['A', 'B'].map((side, n) => `<div class="still-picker">
            <label for="sw-still-${side}">${side}</label>
            <select class="ctl sm" id="sw-still-${side}">${files.map((f, i) =>
              `<option value="${key(f)}"${n === i ? ' selected' : ''}>${title(f)} · ${escapeHtml(f.name)}</option>`).join('')}</select>
            <span class="hint" data-still-info></span>
            <button type="button" class="btn sm" data-still-retry hidden>重新加载 ${side}</button>
          </div>`).join('')}
          <div class="still-screen" data-still-screen="A"></div>
          <div class="still-screen" data-still-screen="B"></div>
        </div>
        <label class="still-range" hidden>A<input type="range" min="0" max="100" value="50" aria-label="A 画面占比">B</label>
        <div class="hint" role="status" data-still-state></div>
      </div>
      <div class="modal-actions"><span class="hint">只读对比，不改变审核与首尾帧</span>
        <button type="button" class="btn" data-still-close>关闭</button></div>
    </div>
  </div>`;
}

// 弹窗打开期间从桌面切到窄屏时，原入口会随配置面板收起。
// 正常焦点还给 openModal 处理，只有原按钮已被收起时才回到展开键。
export function closeComparison(modal, opener, root) {
  modal.hidden = true;
  if (!opener?.closest('.swi-box[hidden]')) return;
  queueMicrotask(() => {
    if (!modal.hidden || !modal.isConnected) return;
    if (document.activeElement === document.body || modal.contains(document.activeElement)) {
      root.querySelector('.swi-toggle')?.focus({ preventScroll: true });
    }
  });
}

export function bindStills(root, d, target, signal) {
  const modal = root.querySelector('#sw-still-compare');
  if (!modal) return;
  const files = new Map(stillCandidates(d, target).map(f => [key(f), f]));
  const grid = modal.querySelector('.still-grid');
  const slider = modal.querySelector('.still-range');
  const range = slider.querySelector('input');
  const state = modal.querySelector('[data-still-state]');
  const modes = modal.querySelectorAll('[data-still-mode]');
  const panes = [...grid.querySelectorAll('.still-picker')].map((el, i) => ({
    select: el.querySelector('select'), retry: el.querySelector('[data-still-retry]'),
    info: el.querySelector('[data-still-info]'), screen: grid.querySelectorAll('.still-screen')[i],
  }));
  const [a, b] = panes;

  const update = () => {
    const ready = panes.every(p => p.ready);
    const failed = panes.some(p => !p.retry.hidden);
    const wipe = ready && !slider.hidden;
    grid.classList.toggle('still-wipe', wipe);
    range.disabled = !ready;
    state.textContent = failed ? '图片读取失败，请重新加载或切换版本。' : !ready ? '正在读取关键帧…'
      : wipe ? '拖动滑块核对构图，图片按各自比例完整显示。' : '';
  };
  const load = p => {
    p.key = p.select.value;
    const f = files.get(p.key);
    const j = f.job;
    const approved = j.review_id && !j.block_reason && j.media_index === f.index;
    const caption = [approved ? '已通过' : '未获有效签字', j.model, j.rework_of_job_id && '返工自 #' + j.rework_of_job_id]
      .filter(Boolean).join(' · ');
    p.ready = false;
    p.retry.hidden = true;
    p.info.textContent = caption;
    const img = new Image();
    img.alt = '候选 ' + p.screen.dataset.stillScreen + ' · ' + title(f);
    p.screen.replaceChildren(img);
    const finish = success => {
      if (signal.aborted || img.parentNode !== p.screen) return;
      p.ready = success;
      p.retry.hidden = success;
      img.hidden = !success;
      if (success) p.info.textContent = caption + ' · ' + img.naturalWidth + '×' + img.naturalHeight;
      update();
    };
    img.onload = () => finish(true);
    img.onerror = () => finish(false);
    img.src = api.jobArtifactUrl(j.job_id, f.index);
    update();
  };
  // 选中另一侧的同一文件时，把刚才的文件交换过去，避免两侧看似不同实为同一件。
  function swap() {
    const old = a.select.value;
    a.select.value = b.select.value;
    b.select.value = old;
    panes.forEach(load);
  }
  for (const p of panes) {
    const other = p === a ? b : a;
    p.select.onchange = () => {
      if (other.select.value === p.select.value) {
        other.select.value = p.key;
        load(other);
      }
      load(p);
    };
    p.retry.onclick = () => load(p);
  }
  modal.querySelector('[data-still-swap]').onclick = swap;
  range.oninput = () => {
    grid.style.setProperty('--still-split', range.value + '%');
    range.setAttribute('aria-valuetext', 'A 占 ' + range.value + '%');
  };
  for (const button of modes) button.onclick = () => {
    for (const mode of modes) mode.setAttribute('aria-pressed', String(mode === button));
    slider.hidden = button.dataset.stillMode !== 'wipe';
    update();
  };
  let opener;
  const close = () => {
    closeComparison(modal, signal.aborted ? null : opener, root);
    for (const p of panes) p.screen.replaceChildren();
  };
  for (const button of root.querySelectorAll('[data-open-stills]')) button.onclick = () => {
    root.querySelectorAll('video').forEach(v => v.pause());
    opener = button;
    openModal(modal, modal.querySelector('[aria-pressed="true"]'), button);
    panes.forEach(load);
  };
  modal.querySelector('[data-still-close]').onclick = close;
  modal.onclick = e => { if (e.target === modal) close(); };
  bindModalDismiss(modal, close);
  signal.addEventListener('abort', close, { once: true });
}
