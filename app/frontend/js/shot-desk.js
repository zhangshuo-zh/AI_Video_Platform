/** 单镜工作区只负责视图切换、选镜和短期草稿。任务推进、审核签字仍由各自入口处理。 */
import { store } from './store.js';
import { escapeHtml } from './util.js';

// 意见随产物版本，粗剪随分镜修订号。不同账号和项目不共享草稿。
const drafts = new Map();
export function shotDraft(userId, d, job = null) {
  const key = JSON.stringify([userId, d.project_id, d.episode_id, d.shot_id,
    job ? ['review', job.job_id, job.artifact_version, job.media_index] : ['trim', d.setting.revision]]);
  return {
    read: () => drafts.get(key),
    write(value) {
      drafts.delete(key);
      if (value) drafts.set(key, value);
      if (drafts.size > 100) drafts.delete(drafts.keys().next().value);
    },
  };
}

export function deskHtml(d, { review, preview, ready, reviewing, pending }) {
  const tab = (key, label, active) => `<button type="button" data-panel="${key}"
    aria-pressed="${active}" aria-controls="sw-panel-${key}">${label}</button>`;
  return `<div class="sd-tools">
    <div class="sd-mode" role="group" aria-label="工作区">
      ${tab('preview', '预览与粗剪', !reviewing)}
      ${tab('review', '审核版本' + (pending ? ` · ${pending}` : ''), reviewing)}
    </div>
    <span class="sd-meta">${[d.setting.shot_size, d.setting.camera_move, d.setting.aspect,
      d.setting.duration ? d.setting.duration + ' 秒' : ''].filter(Boolean).map(escapeHtml).join('　·　')}</span>
    ${store.can('audio:read') ? `<button type="button" class="btn sm" id="sw-episode-audio"
      data-goto='${escapeHtml(JSON.stringify({ module: 'audio', sub: 0, project_id: d.project_id, episode_id: d.episode_id }))}'>本集声音 →</button>` : ''}
  </div>
  <div id="sw-panel-preview" class="sd-columns" ${reviewing ? 'hidden' : ''}>${preview}${ready}</div>
  <div id="sw-panel-review" ${reviewing ? '' : 'hidden'}>${review}</div>`;
}

export function mountDesk(page, d, signal, onSelect) {
  const rail = page.querySelector('.sd-rail');
  const modes = page.querySelectorAll('[data-panel]');
  modes.forEach((button) => button.addEventListener('click', () => {
    modes.forEach((choice) => {
      const panel = page.querySelector('#' + choice.getAttribute('aria-controls'));
      if (choice !== button) panel.querySelectorAll('video').forEach((v) => v.pause());
      panel.hidden = choice !== button;
      choice.setAttribute('aria-pressed', String(!panel.hidden));
    });
  }));

  if (!rail) return;
  const shots = d.shot_index;
  const index = shots?.findIndex((s) => s.id === d.shot_id) ?? -1;
  if (index < 0) {
    rail.hidden = true;
    return;
  }
  const arrow = (s, dir, label) => `<button type="button" class="btn sm sd-step" aria-label="${label}"
    title="${label}（${dir === 'prev' ? '←' : '→'}）" data-step="${dir}" ${s ? `data-jump="${s.id}"` : 'disabled'}>
    <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
    <path stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M12 4l-6 6 6 6"/></svg></button>`;
  const buttons = shots.map((s, i) => {
    const title = escapeHtml(`第 ${s.seq} 镜 · ${s.summary || '未填摘要'}`);
    return `<button type="button" data-jump="${s.id}" title="${title}" aria-label="${title}"
      ${i === index ? 'aria-current="step"' : ''}>${String(s.seq).padStart(2, '0')}</button>`;
  });
  rail.innerHTML = `${arrow(shots[index - 1], 'prev', '上一镜')}
    <div class="sd-track">${buttons.join('')}</div>
    ${arrow(shots[index + 1], 'next', '下一镜')}
    <span class="sd-count">${index + 1} / ${shots.length}</span>`;
  const track = rail.querySelector('.sd-track');
  const current = track.querySelector('[aria-current]');
  track.scrollLeft = current.offsetLeft - (track.clientWidth - current.offsetWidth) / 2;
  rail.addEventListener('click', (event) => {
    const target = event.target.closest('[data-jump]');
    if (!signal.aborted && page.isConnected && target && !target.hasAttribute('aria-current')) onSelect(Number(target.dataset.jump));
  });
  document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.isComposing || event.repeat || event.metaKey || event.ctrlKey
        || event.altKey || event.shiftKey || !['ArrowLeft', 'ArrowRight'].includes(event.key)
        || (event.target !== document.body && !page.contains(event.target))
        || event.target.isContentEditable || event.target.closest('input,select,textarea,video,audio,[role=slider],[role=menu],[role=tablist]')
        || document.querySelector('.modal:not([hidden]),dialog[open],button[aria-haspopup][aria-expanded=true]')) return;
    const step = rail.querySelector(event.key === 'ArrowLeft' ? '[data-step=prev]' : '[data-step=next]');
    if (!step.disabled) {
      event.preventDefault();
      step.click();
    }
  }, { signal });
}
