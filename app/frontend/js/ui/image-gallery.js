/** 同源图库。缩略带只取预览，原图按当前选择加载。 */
import { escapeHtml as esc } from '../util.js';
import { mediaThumb } from './collection.js';
import { frameUrl } from './media-url.js';

export function openImageGallery(title, images, selected, signal) {
  const frames = images.filter(image => frameUrl(image.path));
  if (!frames.length || signal?.aborted) return;
  let index = Math.max(0, frames.indexOf(selected));
  const opener = document.activeElement;
  const dialog = document.createElement('dialog');
  dialog.className = 'asset-reference-dialog image-gallery';
  dialog.setAttribute('aria-label', title + ' · 参考图');
  const many = frames.length > 1;
  dialog.innerHTML = `<header><h2>${esc(title)}</h2>
    <a class="btn sm" data-original target="_blank" rel="noopener noreferrer">打开原图</a>
    <a class="btn sm" download>下载原图</a><button class="btn sm" data-dismiss autofocus>关闭</button>
    </header><div class="ig-stage">
    <button class="btn" data-prev aria-label="上一张" ${many ? '' : 'hidden'}>‹</button>
    <div data-picture></div>
    <button class="btn" data-next aria-label="下一张" ${many ? '' : 'hidden'}>›</button></div>
    <div class="ig-caption"><span role="status"></span>
      <button class="btn sm" data-compare hidden>对照基础图</button></div>
    <div class="ig-strip" ${many ? '' : 'hidden'}>${frames.map((f, i) =>
      `<button type="button" data-index="${i}" aria-label="${esc(f.name + ' · ' + f.label)}">
        ${mediaThumb(frameUrl(f.path, true), '')}</button>`).join('')}</div>`;
  const q = sel => dialog.querySelector(sel);
  const compare = q('[data-compare]');
  function show(next, comparing = false) {
    index = (next + frames.length) % frames.length;
    const current = frames[index];
    const base = current.id && current.key && frames.find(f => !f.id && f.key === current.key);
    const url = frameUrl(current.path);
    q('[data-original]').href = q('[download]').href = url;
    q('[role=status]').textContent = `${index + 1} / ${frames.length}　${current.name} · ${current.label}`;
    compare.hidden = !base;
    compare.setAttribute('aria-pressed', String(comparing));
    compare.textContent = comparing ? '只看当前图' : '对照基础图';
    const picture = q('[data-picture]');
    picture.innerHTML = (comparing && base ? [base, current] : [current]).map(f =>
      `<figure><img src="${esc(frameUrl(f.path))}" alt="${esc(f.label)}">
        <figcaption ${comparing ? '' : 'hidden'}>${esc(f.name)}</figcaption></figure>`).join('');
    q('[aria-current]')?.removeAttribute('aria-current');
    const active = q('[data-index="' + index + '"]');
    active.setAttribute('aria-current', 'true');
    active.scrollIntoView({ block:'nearest', inline:'nearest' });
  }
  dialog.addEventListener('error', e => {
    if (e.target.closest('[data-picture]')) e.target.replaceWith('原图加载失败，请检查文件或切换图片。');
  }, true);
  const dismiss = () => dialog.close();
  q('[data-dismiss]').onclick = dismiss;
  q('[data-prev]').onclick = () => show(index - 1);
  q('[data-next]').onclick = () => show(index + 1);
  compare.onclick = () => show(index, compare.getAttribute('aria-pressed') !== 'true');
  dialog.addEventListener('click', e => {
    if (e.target === dialog) dismiss();
    const item = e.target.closest('[data-index]');
    if (item) show(Number(item.dataset.index));
  });
  dialog.addEventListener('keydown', e => {
    if (!many || e.metaKey || e.ctrlKey || e.altKey || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    show(index + (e.key === 'ArrowLeft' ? -1 : 1));
    if (e.target.closest('.ig-strip')) q('[aria-current]').focus({ preventScroll:true });
  });
  dialog.addEventListener('close', () => {
    signal?.removeEventListener('abort', dismiss);
    dialog.remove();
    if (opener?.isConnected && !signal?.aborted) opener.focus({ preventScroll:true });
  }, { once: true });
  signal?.addEventListener('abort', dismiss, { once: true });
  document.body.append(dialog);
  dialog.showModal();
  show(index);
  return dialog;
}
