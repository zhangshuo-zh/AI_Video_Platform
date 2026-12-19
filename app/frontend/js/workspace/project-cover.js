/** 封面来自已有素材，保存引用和版本，不上传或复制图像。 */
import { api } from '../api.js';
import { escapeHtml as esc, openModal, bindModalDismiss } from '../util.js';
import { frameUrl } from '../ui/media-stage.js';
import { mediaThumb } from '../ui/collection.js';
import { projectMark } from './project-strip.js';

export function projectArt(project, writable) {
  const label = project.cover.missing ? '重选封面' : '封面';
  return `<div class="pc-art" title="${esc(project.cover.label || '暂无可用图片')}">
    ${projectMark(project)}
    ${writable ? `<button type="button" class="btn xs" data-project-cover="${project.id}"
      aria-label="${label} · ${esc(project.name)}">${label}</button>` : ''}
  </div>`;
}

export const coverDialog = `<div class="modal ui-dialog" id="pc-cover" hidden role="dialog"
  aria-labelledby="pc-title" aria-modal="true">
  <div class="modal-box"><div class="modal-head neutral" id="pc-title"></div>
    <div class="modal-body">
      <p class="hint">选择项目里的分镜或资产图。自动选图优先使用分镜首尾帧。</p>
      <p data-cover-state role="status"></p>
      <div class="pc-options" role="group" aria-label="可用封面"></div>
    </div>
    <div class="modal-actions"><button class="btn" data-cover-cancel>取消</button>
      <button class="btn primary" data-cover-save disabled>保存封面</button></div>
  </div></div>`;

export function bindProjectCover(root, projects, signal, refresh) {
  const dialog = root.querySelector('#pc-cover');
  if (!dialog) return;
  const save = dialog.querySelector('[data-cover-save]');
  const cancel = dialog.querySelector('[data-cover-cancel]');
  const state = dialog.querySelector('[data-cover-state]');
  const options = dialog.querySelector('.pc-options');
  let serial = 0;
  let project, path;
  const close = () => {
    if (cancel.disabled) return;
    serial++;
    dialog.hidden = true;
  };
  const active = request => request === serial && !signal.aborted && dialog.isConnected;
  bindModalDismiss(dialog, close);
  cancel.onclick = close;
  dialog.onclick = event => { if (event.target === dialog) close(); };
  root.querySelector('#proj-rows')?.addEventListener('click', async event => {
    const button = event.target.closest('[data-project-cover]');
    if (!button || !dialog.hidden) return;
    project = projects.find(p => p.id === Number(button.dataset.projectCover));
    if (!project?.cover || project.status !== 'active') return;
    const request = ++serial;
    dialog.querySelector('#pc-title').textContent = '项目封面 · ' + project.name;
    options.replaceChildren();
    save.disabled = true;
    state.textContent = '正在读取可用图片…';
    openModal(dialog, cancel, button);
    try {
      const images = await api.projectCovers(project.id, { signal });
      if (!active(request)) return;
      const { cover } = project;
      path = cover.pinned ? cover.path : '';
      state.textContent = cover.missing ? '原封面不可用，当前暂用自动选图。'
        : images.length ? `共 ${images.length} 张可选图片` : '暂无可用图片，将显示项目首字。';
      const choices = [{ path: '', label: '自动选图' }, ...images];
      options.innerHTML = choices.map(option =>
        `<button type="button" data-cover-path="${esc(option.path)}" aria-pressed="${path === option.path}">
          ${option.path ? mediaThumb(frameUrl(option.path, true), '') : '<span class="pc-auto">自动</span>'}
          <span>${esc(option.label)}</span>
        </button>`).join('');
      save.disabled = !cover.missing;
    } catch (error) {
      if (active(request)) state.textContent = '图片列表读取失败，请关闭后重试。' + error.message;
    }
  });
  options.onclick = event => {
    const choice = event.target.closest('[data-cover-path]');
    if (!choice || cancel.disabled) return;
    path = choice.dataset.coverPath;
    for (const el of options.children) el.setAttribute('aria-pressed', String(el === choice));
    const cover = project.cover;
    save.disabled = !cover.missing && path === (cover.pinned ? cover.path : '');
  };
  save.onclick = async () => {
    if (save.disabled) return;
    const request = serial;
    save.disabled = cancel.disabled = true;
    try {
      await api.setProjectCover(project.id, path, project.cover.revision);
      if (!active(request)) return;
      cancel.disabled = false;
      close();
      refresh();
    } catch (error) {
      if (!active(request)) return;
      cancel.disabled = save.disabled = false;
      state.textContent = error.message;
      state.scrollIntoView({ block: 'nearest' });
    }
  };
}
