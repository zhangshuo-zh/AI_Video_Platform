import { clipSeconds } from './cut-player.js';
/** 单镜工作区只负责视图切换、选镜和短期草稿。任务推进、审核签字仍由各自入口处理。 */
import { store } from './store.js';
import { escapeHtml } from './util.js';
import { takeFrame } from './take.js';
import { frameUrl } from './ui/media-url.js';
import { shotReel } from './shot-reel.js';
import { followsField, revealField, watchVisualArea } from './ui/visual-area.js';

export { shotDraft } from './studio/memory.js';

export function deskHtml(d, { review, preview, ready, reviewing, pending }) {
  const tab = (key, label, active) => `<button type="button" data-panel="${key}"
    aria-pressed="${active}" aria-controls="sw-panel-${key}">${label}</button>`;
  return `<div class="sd-tools">
    <div class="sd-mode" role="group" aria-label="工作区">
      ${tab('preview', '预览与粗剪', !reviewing)}
      ${tab('review', '审核版本' + (pending ? ` · ${pending}` : ''), reviewing)}
    </div>
    <span class="sd-meta">${[d.setting.shot_size, d.setting.camera_move, d.setting.aspect,
      d.setting.duration ? clipSeconds(d.setting.duration * 1000) : ''].filter(Boolean).map(escapeHtml).join('　·　')}</span>
    ${store.can('audio:read') ? `<button type="button" class="btn sm" id="sw-episode-audio"
      data-goto='${escapeHtml(JSON.stringify({ module: 'audio', sub: 0, project_id: d.project_id, episode_id: d.episode_id }))}'>本集声音 →</button>` : ''}
  </div>
  <div id="sw-panel-preview" class="sd-columns" ${reviewing ? 'hidden' : ''}>${preview}${ready}</div>
  <div id="sw-panel-review" ${reviewing ? '' : 'hidden'}>${review}</div>`;
}

export function mountDesk(page, d, signal, onSelect) {
  page.addEventListener('focusout', event => {
    if (event.target.id === 'sw-review-note') page.style.removeProperty('--note-space');
  }, { signal });
  watchVisualArea((area, previous) => {
    const field = document.activeElement;
    if (!page.contains(field) || field.id !== 'sw-review-note' || area.scale !== 1) return;
    const follow = followsField(field, previous, area);
    const covered = Math.max(0, innerHeight - area.bottom);
    if (covered) page.style.setProperty('--note-space', covered + 'px');
    else page.style.removeProperty('--note-space');
    if (follow) revealField(field, area, {
      header: document.querySelector('.topbar')?.getBoundingClientRect().bottom,
      actions: covered ? field.nextElementSibling : null,
    });
  }, signal);
  const summary = page.querySelector('.sd-summary');
  if (summary) {
    const text = summary.firstElementChild;
    const update = () => {
      const fits = summary.getAttribute('aria-expanded') !== 'true' && text.scrollHeight <= text.clientHeight + 1;
      if (summary.disabled === fits) return;
      summary.disabled = fits;
      summary.title = fits ? '' : '展开或收起镜头摘要';
    };
    summary.addEventListener('click', () => {
      summary.setAttribute('aria-expanded', String(summary.getAttribute('aria-expanded') !== 'true'));
      update();
    });
    // 两行截断后，正文从恰好两行变为溢出时，盒子尺寸不变。
    // 只观察摘要正文，避免按钮自身的展开/禁用变化重复触发。
    const content = new MutationObserver(update);
    content.observe(text, { childList: true, characterData: true, subtree: true });
    signal.addEventListener('abort', () => content.disconnect(), { once: true });
    update();
    if (window.ResizeObserver) {
      const observer = new ResizeObserver(update);
      observer.observe(text);
      signal.addEventListener('abort', () => observer.disconnect(), { once: true });
    }
  }
  const rail = page.querySelector('.sd-rail');
  const modes = page.querySelectorAll('[data-panel]');
  const review = page.querySelector('#sw-panel-review');
  const version = page.querySelector('.sd-version');
  const tools = page.querySelector('.sd-tools');
  // 选片后可能多出历史与回退控件。桌面借用右栏，避免挤走画面下方的选镜带。
  const stage = page.querySelector('#sw-panel-preview .wb-spotlight-stage');
  const ready = page.querySelector('#sw-panel-preview > .card:last-child');
  if (stage && ready && rail) {
    const header = stage.querySelector('.wb-spotlight-head');
    const actions = stage.querySelector('.cut-tools');
    const desktop = matchMedia('(min-width:961px) and (pointer:fine)');
    const arrange = () => {
      const host = desktop.matches ? ready : stage;
      if (actions.parentElement === host) return;
      const focus = actions.contains(document.activeElement) && document.activeElement;
      host.prepend(header, actions);
      if (focus) focus.focus({ preventScroll: true });
    };
    arrange();
    desktop.addEventListener('change', arrange, { signal });
  }
  const form = review.querySelector('#sw-checks')?.closest('.sd-inspector');
  if (form && review.querySelector('.sw-review-preview')) {
    // 跳到原控件，不复制播放器或签字按钮。用 tabindex=-1 接续键盘阅读顺序。
    const seek = (dest) => {
      dest.tabIndex = -1;
      dest.focus({ preventScroll: true });
      dest.scrollIntoView({ block: 'start' });
    };
    const jump = document.createElement('button');
    jump.className = 'btn xs sd-check-jump';
    jump.type = 'button';
    jump.textContent = '核对 ↓';
    jump.setAttribute('aria-controls', 'sw-checks');
    jump.addEventListener('click', () => seek(form));
    tools.append(jump);
    form.addEventListener('click', event => {
      if (event.target.closest('.sd-to-picture')) seek(tools);
    });
  }
  if (version && page.classList.contains('sd-screen-first')) {
    tools.querySelector('.sd-mode').after(version);
  }
  const header = page.querySelector('.sd-head');
  const actions = header.querySelector('#sw-create');
  const box = ready.querySelector('.swi-box');
  const narrow = matchMedia('(max-width: 960px)');
  const jump = document.createElement('button');
  jump.type = 'button';
  jump.className = 'btn sm swi-toggle';
  jump.setAttribute('aria-controls', 'sw-create');
  header.append(jump);
  // 同一个配置面板在宽屏紧贴播放器，窄屏及签审模式从镜头标题就地展开。
  let expanded = false;
  const arrange = () => {
    const mobile = narrow.matches;
    const docked = !mobile && review.hidden;
    jump.hidden = docked;
    if (docked) expanded = false;
    jump.textContent = expanded ? '收起配置 ↑' : '本镜配置 ↓';
    jump.setAttribute('aria-expanded', String(expanded));
    if (mobile && !expanded) review.after(actions);
    else if (mobile) header.after(actions);
    else header.insertBefore(actions, jump);
    if (docked) ready.querySelector('.swi-ready').before(box);
    else (mobile ? actions : header).after(box);
    box.hidden = !docked && !expanded;
  };
  jump.addEventListener('click', () => {
    expanded = !expanded;
    arrange();
    if (expanded) {
      actions.querySelector('button')?.focus({ preventScroll:true });
      header.scrollIntoView({ block:'nearest' });
    }
  });
  narrow.addEventListener('change', arrange, { signal });
  // 两个面板共享同一条选镜带。播放器不搬动，保留时间、音量与草稿。
  const stacked = matchMedia('(max-width: 729px)');
  const positionRail = () => {
    if (version) version.hidden = review.hidden;
    arrange();
    if (!rail || rail.hidden) return;
    // 竖排签审按看画面、核对、签字、翻镜的顺序走，不必签完再往上找分镜带。
    const inspector = !review.hidden && stacked.matches && form;
    const screen = page.querySelector(!review.hidden ? (review.querySelector('.sc-deck') ? '.sc-deck' : '.sw-review-preview')
      : '#sw-stage-player, .sd-still, .wb-spotlight-empty');
    const focus = rail.contains(document.activeElement) && document.activeElement;
    (inspector || screen || tools).after(rail);
    if (focus) focus.focus({ preventScroll: true });
  };
  modes.forEach((button) => button.addEventListener('click', () => {
    modes.forEach((choice) => {
      const panel = page.querySelector('#' + choice.getAttribute('aria-controls'));
      if (choice !== button) panel.querySelectorAll('video').forEach((v) => v.pause());
      panel.hidden = choice !== button;
      choice.setAttribute('aria-pressed', String(!panel.hidden));
    });
    positionRail();
  }));

  positionRail();
  if (!rail) return;
  stacked.addEventListener('change', positionRail, { signal });
  const shots = d.shot_index;
  const index = shots?.findIndex((s) => s.id === d.shot_id) ?? -1;
  if (index < 0) {
    rail.hidden = true;
    return;
  }
  const selected = Number(page.querySelector('#sw-review-target')?.dataset.reviewJob)
    || d.preview.formal_video?.job_id;
  const frameFor = shotReel(d, signal, selected);
  const illustrated = shots.some(s => frameFor?.(s));
  rail.classList.toggle('sd-illustrated', illustrated);
  const arrow = (s, dir, label) => `<button type="button" class="btn sm sd-step" aria-label="${label}"
    title="${label}（${dir === 'prev' ? '←' : '→'}）" data-step="${dir}" ${s ? `data-jump="${s.id}"` : 'disabled'}>
    <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
    <path stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M12 4l-6 6 6 6"/></svg></button>`;
  const buttons = shots.map((s, i) => {
    const frame = frameFor?.(s);
    const title = escapeHtml(`第 ${s.seq} 镜 · ${s.summary || '未填摘要'}${frame ? ' · 本批导入 #' + frame.job : ''}`);
    return `<button type="button" data-jump="${s.id}" title="${title}" aria-label="${title}"
      ${i === index ? 'aria-current="step"' : ''}>
      <span class="sd-cell">${frame ? `<img src="${escapeHtml(frame.src)}" alt="" decoding="async" loading="lazy">` : ''}
        <b>${String(s.seq).padStart(2, '0')}</b>${Number.isFinite(frame?.duration)
          ? `<small>${frame.duration.toFixed(2)} s</small>` : ''}</span>
      <span class="sd-caption">${escapeHtml(s.summary || '未填摘要')}</span></button>`;
  });
  rail.innerHTML = `<div class="sd-reel-title"><strong>本集分镜</strong>
    ${illustrated ? '<span>本批导入预览</span>' : ''}
    <span>${index + 1} / ${shots.length}</span></div>
    ${arrow(shots[index - 1], 'prev', '上一镜')}
    <div class="sd-track">${buttons.join('')}</div>
    ${arrow(shots[index + 1], 'next', '下一镜')}`;
  const track = rail.querySelector('.sd-track');
  // 工作台的短集首帧与镜号来自同一查询快照，保存后跟随当前工作台更新。
  // 旧服务端没有独立索引时，沿用当前镜和下一镜的已有交接信息。
  if (!illustrated && page.closest('.take') && shots.length <= 96 && store.can('doc:read')
      && d.project_id === store.currentId && d.episode_id === store.currentEpisodeId) {
    const frames = d.shot_frame_refs ?? {
      [d.shot_id]: d.setting.first_frame_image, [d.next_shot_id]: d.next_shot_first_frame_image,
    };
    let any = false;
    for (const btn of track.querySelectorAll('button[data-jump]')) {
      const url = frameUrl(frames[btn.dataset.jump], true);
      if (!url) continue;
      any = true;
      takeFrame(btn.querySelector('.sd-cell'), {url}, '首帧参考');
      btn.title += ' · 分镜首帧参考';
    }
    if (any) {
      const label = document.createElement('span');
      label.textContent = '分镜首帧参考';
      rail.querySelector('.sd-reel-title strong').after(label);
      rail.classList.add('take-frames');
    }
  }
  const current = track.querySelector('[aria-current]');
  const locate = () => { track.scrollLeft = current.offsetLeft - (track.clientWidth - current.offsetWidth) / 2; };
  locate();
  if (window.ResizeObserver) {
    const observer = new ResizeObserver(locate);
    observer.observe(track);
    signal.addEventListener('abort', () => observer.disconnect(), { once: true });
  }
  rail.addEventListener('click', (event) => {
    const target = event.target.closest('[data-jump]');
    if (!signal.aborted && page.isConnected && target && !target.hasAttribute('aria-current')) onSelect(Number(target.dataset.jump));
  });
  document.addEventListener('keydown', (event) => {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.repeat || event.metaKey || event.ctrlKey
        || event.altKey || event.shiftKey || !['ArrowLeft', 'ArrowRight'].includes(event.key)
        || (event.target !== document.body && !page.contains(event.target))
        || event.target.isContentEditable || event.target.closest('input,select,textarea,video,audio,[role=slider],[role=menu],[role=tablist],[role=combobox]')
        || document.querySelector('.modal:not([hidden]),dialog[open],.palette:not([hidden]),button[aria-haspopup][aria-expanded=true]')) return;
    const step = rail.querySelector(event.key === 'ArrowLeft' ? '[data-step=prev]' : '[data-step=next]');
    if (!step.disabled) {
      event.preventDefault();
      step.click();
    }
  }, { signal });
}
