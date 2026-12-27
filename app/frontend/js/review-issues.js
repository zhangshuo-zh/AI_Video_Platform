import { bindMarkerTools, markerTools } from './review-markers.js';
import { cueLabel, spatial } from './ui/review-cues.js';
import { seekMedia } from './media-playback.js';
import { pictureBox } from './video-frames.js';
/** 单镜与审核详情共用。坐标只属于当前作业、清单摘要和实际播放的那件产物。 */
import { tabDraft, textDraft } from './studio/drafts.js';
import { api } from './api.js';
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';
import { artifactPreview, fileChoice, reviewMediaIndex } from './review-media.js';
import { canTrackIssues, openIssueWork } from './issue-work.js';

const seconds = ms => String(ms / 1000);
const clamp = n => Math.max(0, Math.min(1, n));
const unavailable = Object.freeze({ openAt: () => false, canEdit: () => false, hasDraft: () => false });

export function issuePanelHtml(job, { preview = false, expanded = false } = {}) {
  if (!store.pilotEnabled('review_issues') || !store.can('review:read')
    || !['image', 'video'].includes(job?.capability) || reviewMediaIndex(job) < 0) return '';
  return `<details class="ri-panel" ${expanded ? 'open' : ''}>
    <summary>${expanded || job.capability === 'video' ? '问题批注' : '画面问题'} <span class="ri-count">加载中…</span></summary>
    ${preview ? `<div data-issue-screen>${artifactPreview(job, true)}</div>` : ''}
    <div class="ri-toolbar"><button type="button" class="btn sm" data-ri-add hidden><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg>标记问题</button>
      <button type="button" class="btn sm" data-ri-back hidden>退出定位</button>
      <span class="hint">解决问题不会改变签字</span></div>
    ${markerTools}
    <div class="ri-editor"></div>
    <div role="status" class="ri-message"></div>
    <div class="ri-list"></div>
  </details>`;
}

function options(names, id) {
  return '<option value="">待指派</option>' + Object.entries(names).map(([key, name]) =>
    `<option value="${key}" ${Number(key) === id ? 'selected' : ''}>${esc(name)} · #${key}</option>`).join('');
}

function issueRow(item, { names, video, source, canLocate, writable, tracking, replay }) {
  const time = video ? `${seconds(item.start_ms)}${item.end_ms ? '–' + seconds(item.end_ms) : ''} 秒` : '静帧';
  const status = item.resolved_at ? (item.verified_job_id ? `已复核 #${item.verified_job_id}` : '已解决')
    : item.dispatched ? '已派发' : '待处理';
  const title = item.current ? status : '历史版本';
  const action = item.resolved_at ? 'reopen' : 'resolve';
  const canEdit = writable && !source && canLocate;
  return `<article class="ri-row" data-state="${item.resolved_at ? 'done' : item.dispatched ? 'work' : 'open'}" data-ri-id="${item.id}">
    <div class="ri-toolbar ri-meta">
      ${canLocate ? `<button type="button" class="btn xs" data-ri-locate>${source ? '看原版' : '定位'} · ${time}</button>`
        : `<span>${time} · 产物 ${item.artifact_index + 1}</span>`}
      ${replay && canLocate && !source && item.end_ms ? `<button type="button" class="btn xs" data-rv-replay="${item.id}">回放区间</button>` : ''}
      <span class="chip plain">${cueLabel(item)}</span>
      <span class="chip ${item.resolved_at ? 'green' : item.dispatched ? 'blue' : 'amber'}">${title}</span>
      <span class="hint">${esc(item.creator || '已注销')} · #${item.id}${item.source_issue_id ? ' ← #' + item.source_issue_id : ''}</span>
    </div>
    <p>${esc(item.note)}</p>
    <div class="ri-toolbar ri-actions">
      ${canEdit ? `<select class="ri-owner" aria-label="问题 ${item.id} 处理人" data-ri-owner>
        ${item.assignee_id && !(item.assignee_id in names) ? `<option selected disabled>${esc(item.assignee || '原处理人')}（已离开）</option>` : ''}
        ${options(names, item.assignee_id)}</select>
        ${!item.dispatched || item.resolved_at ? `<button type="button" class="btn xs" data-ri-state="${action}">${item.resolved_at ? '重新打开' : '解决'}</button>` : ''}`
        : `<span class="hint">${esc(item.assignee || '待指派')}</span>`}
      ${tracking && canLocate && !source && !item.resolved_at && (item.dispatched || canEdit)
        ? `<button type="button" class="btn xs primary" data-ri-work aria-haspopup="dialog">${item.dispatched ? '跟进返工' : '派发返工'}</button>` : ''}
      ${source && writable ? '<button type="button" class="btn xs" data-ri-copy>在新版重标</button>' : ''}
      ${item.resolved_at ? `<span class="hint">${esc(item.resolver || '已注销')} · ${esc(item.resolved_at)}</span>` : ''}
    </div>
  </article>`;
}

export function bindReviewIssues(host, job, { signal, selectReviewVersion, initialId, onLocate,
  episodeId = job.episode_id, onWorkChange, onItems, onDraft, annotationSource, replay=false } = {}) {
  const panel = host.querySelector('.ri-panel');
  const screen = host.querySelector('[data-issue-screen]');
  const media = screen?.querySelector('video,img');
  if (!panel || !media) return unavailable;
  const video = job.capability === 'video';
  const index = reviewMediaIndex(job);
  const version = job.artifact_version || job.base_version;
  const project = store.currentId, user = store.user?.id;
  const here = item => !!item && item.current && item.job_id === job.job_id && item.artifact_index === index;
  const writable = () => !conflict && store.can('review:sign') && job.can_sign !== false && !!version && data?.base_version === version;
  const active = () => panel.isConnected && media.isConnected && !signal?.aborted
    && project === store.currentId && user === store.user?.id && store.can('review:read') && store.pilotEnabled('review_issues');
  const list = panel.querySelector('.ri-list');
  const editor = panel.querySelector('.ri-editor');
  const count = panel.querySelector('.ri-count');
  const message = panel.querySelector('.ri-message');
  const add = panel.querySelector('[data-ri-add]');
  const back = panel.querySelector('[data-ri-back]');
  let data, point, selected, busy = false, needsPoint = true, conflict = false;
  const finder = bindMarkerTools(panel, { here, locate, clearSelection });
  const hasDraft = () => !!editor.childElementCount;
  const canEdit = () => active() && !busy && writable() && !hasDraft();
  const pin = document.createElement('span');
  pin.className = 'ri-pin';
  pin.hidden = true;
  const layer = document.createElement('button');
  layer.type = 'button';
  layer.className = 'ri-layer';
  layer.hidden = true;
  layer.setAttribute('aria-label', '在画面点选位置，或按方向键移动，回车确认');
  screen.append(layer, pin);
  function clearSelection() {
    selected = null;
    finder.select(null);
    draw();
  }
  function draw() {
    back.hidden = !selected;
    // 暂停定位时移开浏览器的控制条，便于检查靠近画面下沿的细节。
    if (video) media.controls = !screen.closest('.rv-wipe')
      && (!panel.open || (!selected || !spatial(selected)) && (!hasDraft() || !needsPoint));
    if (!panel.open || (!point && !selected)) { pin.hidden = true; return; }
    const box = pictureBox(media);
    const p = editor.childElementCount ? point : selected;
    const now = video ? Math.round(media.currentTime * 1000) : 0;
    const outside = selected && (now < selected.start_ms - 40 || now > (selected.end_ms ?? selected.start_ms) + 40);
    pin.hidden = !box || !panel.open || !p || !spatial(p) || !!outside;
    if (pin.hidden) return;
    const bounds = screen.getBoundingClientRect();
    pin.style.left = `${box.left - bounds.left + p.x * box.width}px`;
    pin.style.top = `${box.top - bounds.top + p.y * box.height}px`;
    pin.textContent = selected ? String(selected.id) : '+';
  }
  const observer = new ResizeObserver(draw);
  observer.observe(media);
  signal?.addEventListener('abort', () => observer.disconnect(), { once: true });
  media.addEventListener(video ? 'loadedmetadata' : 'load', draw);
  if (video) {
    media.addEventListener('timeupdate', () => { if (selected) draw(); });
    media.addEventListener('play', () => {
      if (selected) clearSelection();
      if (hasDraft()) media.pause();
    });
  }
  panel.addEventListener('toggle', () => {
    if (!panel.open && panel.contains(media) && video) media.pause();
    if (!panel.open && selected) clearSelection();
    layer.hidden = !panel.open || !needsPoint || !hasDraft();
    draw();
  });
  let issueDraft;
  function closeEditor() {
    issueDraft?.clear();
    issueDraft = null;
    point = null;
    layer.hidden = true;
    editor.replaceChildren();
    onDraft?.(false);
    add.hidden = !writable();
    list.hidden = false;
    draw();
  }
  function locate(item) {
    if (!active() || conflict || hasDraft() || !item?.current || data.base_version !== version) return;
    if (item.job_id !== job.job_id) {
      selectReviewVersion?.(item.job_id, { issueId: item.id }, fileChoice(item));
      return;
    }
    if (item.artifact_index !== index) return;
    selected = item;
    message.textContent = '';
    panel.open = true;
    onLocate?.(item);
    if (video) {
      media.pause();
      seekMedia(media, item.start_ms / 1000, signal);
    }
    finder.select(item);
    const viewer = screen.closest('[data-rv-screen]');
    if (viewer) {
      const detail = viewer.parentElement.querySelector('.ri-locator');
      if (viewer.getBoundingClientRect().top < 68 || detail?.getBoundingClientRect().bottom > innerHeight)
        viewer.scrollIntoView({ block: 'start' });
    } else screen.scrollIntoView({ block: 'nearest' });
    draw();
  }
  function render(next) {
    data = next;
    const fresh = next.base_version === version;
    const editable = writable();
    const current = next.items.filter(row => row.current);
    const local = current.filter(here);
    const pending = local.filter(row => !row.resolved_at).length;
    count.textContent = fresh ? (pending ? `本件 ${pending} 待处理` : local.length ? '本件已处理' : '暂无') : '画面已更新';
    if (current.length > local.length) count.textContent += ` · 其他件 ${current.length - local.length}`;
    if (next.items.length > current.length) count.textContent += ` · 历史 ${next.items.length - current.length}`;
    if (next.source.length) count.textContent += ` · 原版 ${next.source.length}`;
    const row = (item, source) => issueRow(item, {
      names: next.assignees, video, source, replay, writable: editable, tracking: canTrackIssues(episodeId),
      canLocate: fresh && (source ? item.current && !!selectReviewVersion : here(item)),
    });
    add.hidden = !editable || hasDraft();
    onItems?.(fresh ? current : [], editable, fresh);
    list.innerHTML = next.items.map(item => row(item, false)).join('') +
      (next.source.length ? `<h4>原版 #${next.source[0].job_id} · 只读</h4>${next.source.map(item => row(item, true)).join('')}` : '');
    if (selected) selected = local.find(item => item.id === selected.id);
    finder.update(next, fresh, selected);
    draw();
    if (!fresh) {
      clearSelection();
      message.textContent = '产物已变更，请重新打开此版本。';
    }
  }
  async function request(send, saved = false) {
    if (busy || !active()) return;
    busy = true;
    editor.inert = list.inert = panel.querySelector('.ri-finder').inert = true;
    panel.setAttribute('aria-busy', 'true');
    message.textContent = '';
    try {
      const next = await send();
      if (!active()) return;
      conflict = false;
      if (saved) {
        selected = null;
        finder.reset();
        closeEditor();
        message.textContent = '问题已保存';
        add.focus({ preventScroll: true });
      }
      render(next);
      if (initialId) {
        locate(next.items.find(row => row.id === initialId));
        initialId = null;
      }
    } catch (error) {
      if (!active()) return;
      if (error.status === 409) conflict = true;
      if (data) render(data);
      else count.textContent = '读取失败';
      message.innerHTML = `${esc(error.message)} <button type="button" class="btn xs" data-ri-reload>刷新问题</button>`;
    } finally {
      busy = false;
      editor.inert = list.inert = panel.querySelector('.ri-finder').inert = false;
      panel.removeAttribute('aria-busy');
    }
  }
  function setPoint(p) {
    point = p;
    const position = editor.querySelector('.ri-position');
    position.textContent = `横 ${Math.round(p.x * 100)}% · 纵 ${Math.round(p.y * 100)}%`;
    draw();
  }
  function edit(source, { startMs, endMs, note = source?.note || '', subject = source?.subject || 'picture' } = {}) {
    if (!canEdit()) return false;
    // 新版重标沿用原意见文字，声音证据必须取自这次实际监听的版本。
    let mixRevision = null;
    if (video && annotationSource) {
      try { mixRevision = annotationSource(subject,startMs ?? Math.round(media.currentTime*1000),endMs); }
      catch (err) {
        if (!source) throw err;
        message.textContent = err.message;
        return false;
      }
    }
    panel.open = true;
    needsPoint = spatial({subject});
    point = null;
    clearSelection();
    onLocate?.();
    if (video) {
      media.pause();
      if (startMs != null) seekMedia(media, startMs / 1000, signal);
    }
    message.textContent = '';
    list.hidden = add.hidden = true;
    editor.innerHTML = `<form>
      <div class="ri-toolbar"><strong>${cueLabel({subject, mix_revision:mixRevision})}</strong>
        <span class="ri-position" role="status">${needsPoint ? '在画面上点选位置，或用方向键移动' : '按时间定位，无需点选画面'}</span>
        ${needsPoint ? '<button type="button" class="btn xs" data-ri-adjust>调整位置</button>' : ''}</div>
      <textarea class="ctl" name="note" maxlength="500" required rows="2" placeholder="描述这里需要修改的地方" aria-label="问题描述">${esc(note)}</textarea>
      <div class="ri-toolbar">
        ${video ? `<label>起点（秒）<input class="ctl" type="number" required min="0" step="0.001" name="start" value="${startMs != null ? seconds(startMs) : media.currentTime.toFixed(3)}"></label>
        <label>终点（可选）<input class="ctl" type="number" min="0" step="0.001" name="end" placeholder="秒" value="${endMs != null ? seconds(endMs) : ''}"></label>` : ''}
        <label>处理人<select name="owner" class="ri-owner">${options(data.assignees)}</select></label>
      </div>
      <div class="ri-toolbar"><span class="hint ri-limit"></span>
      <button type="submit" class="btn sm primary">保存问题</button>
      <button type="button" class="btn sm" data-ri-cancel>取消</button></div>
    </form>`;
    const text = editor.querySelector('textarea');
    const length = editor.querySelector('.ri-limit');
    const countNote = () => { length.textContent = `${text.value.length} / ${text.maxLength}`; };
    text.oninput = countNote;
    countNote();
    if (needsPoint) {
      editor.querySelector('[data-ri-adjust]').onclick = () => {
        layer.scrollIntoView({ block: 'center' });
        layer.focus({ preventScroll: true });
      };
      if (video) {
        const start = editor.querySelector('[name=start]');
        start.onchange = () => {
          if (start.validity.valid && start.valueAsNumber <= media.duration)
            seekMedia(media, start.valueAsNumber, signal);
        };
      }
    }
    issueDraft = textDraft({
      box: tabDraft('issue', store.currentId, episodeId, job.job_id, index, version, subject, mixRevision, source?.id),
      fields: [text], host: editor.querySelector('form'), signal,
      restored: () => { countNote(); message.textContent = '已恢复描述，请核对定位、时间和处理人。'; },
    });
    layer.hidden = !needsPoint;
    onDraft?.(true);
    draw();
    (needsPoint ? layer : editor.querySelector('textarea')).focus({ preventScroll: true });
    if (needsPoint) screen.scrollIntoView({ block: 'nearest' });
    else editor.scrollIntoView({ block: 'nearest' });
    editor.querySelector('form').onsubmit = e => {
      e.preventDefault();
      if (busy || !active() || conflict) return;
      if (!writable()) {
        message.textContent = '权限或产物版本已变化，请先保留描述，再重新打开审核。';
        return;
      }
      if (needsPoint && !point) {
        message.textContent = '请先在画面内标出位置。';
        layer.focus();
        return;
      }
      const inputs = e.target.elements;
      const payload = {
        base_version: version, artifact_index: index, subject, mix_revision: mixRevision, ...point, note: inputs.note.value,
        start_ms: video ? Math.round(inputs.start.valueAsNumber * 1000) : 0,
        end_ms: video && inputs.end.value ? Math.round(inputs.end.valueAsNumber * 1000) : null,
        assignee_id: Number(inputs.owner.value) || null, source_issue_id: source?.id || null,
      };
      if (!payload.note.trim()) {
        message.textContent = '请简要描述需要修改的地方。';
        inputs.note.focus();
        return;
      }
      if (video && payload.end_ms != null && payload.end_ms <= payload.start_ms) {
        message.textContent = '终点应晚于起点。单帧问题可留空终点。';
        inputs.end.focus();
        return;
      }
      if (video && Number.isFinite(media.duration) && (payload.end_ms ?? payload.start_ms) > Math.round(media.duration * 1000)) {
        message.textContent = `时间超出视频长度（${media.duration.toFixed(3)} 秒）。`;
        (payload.start_ms > media.duration * 1000 ? inputs.start : inputs.end).focus();
        return;
      }
      // 手动修改秒数后也要留在这一次实际试听的窗口内。
      if (video && annotationSource) {
        try {
          if (annotationSource(subject,payload.start_ms,payload.end_ms) !== mixRevision)
            throw Error('试听来源已变化，请重新核对后再标注。');
        } catch (err) { message.textContent = err.message; return; }
      }
      request(() => api.createReviewIssue(job.job_id, payload), true);
    };
    return true;
  }
  // 连续性对照与质检只提供时间和提示。画面坐标与处理人必须在目标视频上重新选择。
  function openAt({ startMs, endMs, note = '', subject } = {}) {
    if (!video || media.error || !Number.isFinite(media.duration)
      || !Number.isSafeInteger(startMs) || startMs < 0 || startMs > media.duration * 1000
      || typeof note !== 'string' || note.length > 500) return false;
    const stop = Number.isSafeInteger(endMs) ? Math.min(endMs, Math.floor(media.duration * 1000)) : null;
    return edit(null, { startMs, subject, endMs: stop > startMs ? stop : null, note });
  }
  layer.onclick = event => {
    if (busy || conflict || !active()) return;
    const box = pictureBox(media);
    if (!box) { message.textContent = '媒体尚未就绪，请稍后再试。'; return; }
    const x = (event.clientX - box.left) / box.width, y = (event.clientY - box.top) / box.height;
    if (!event.detail) setPoint(point || { x: 0.5, y: 0.5 });
    else if (x >= 0 && x <= 1 && y >= 0 && y <= 1) setPoint({ x, y });
    else { message.textContent = '请点在画面内，黑边不参与定位。'; return; }
    message.textContent = '';
    const text = editor.querySelector('textarea');
    text.focus({ preventScroll: true });
    if (text.getBoundingClientRect().bottom > innerHeight) editor.scrollIntoView({ block: 'nearest' });
  };
  layer.onkeydown = event => {
    const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[event.key];
    if (!delta) return;
    event.preventDefault();
    if (busy || conflict || !active() || !pictureBox(media)) return;
    setPoint({ x: clamp((point?.x ?? 0.5) + delta[0] / 100), y: clamp((point?.y ?? 0.5) + delta[1] / 100) });
  };
  const cancel = () => { closeEditor(); if (!conflict) message.textContent = ''; add.focus(); };
  host.addEventListener('keydown', event => {
    if (busy || event.defaultPrevented || event.key !== 'Escape') return;
    if (hasDraft()) { event.preventDefault(); cancel(); }
    else if (selected) { event.preventDefault(); clearSelection(); }
  });
  const load = () => request(() => api.reviewIssues(job.job_id, { signal }));
  const find = target => {
    const id = Number(target.closest('[data-ri-id]')?.dataset.riId);
    return data && [...data.items, ...data.source].find(item => item.id === id);
  };
  function patch(item, action, params = {}) {
    if (!canEdit() || !here(item) || (action === 'resolve' && item.dispatched)) return;
    request(() => api.updateReviewIssue(job.job_id, item.id, { revision: item.revision, action, ...params }));
  }
  panel.addEventListener('change', event => {
    if (event.target.matches('[data-ri-owner]') && !busy) {
      patch(find(event.target), 'assign', { assignee_id: Number(event.target.value) || null });
    }
  });
  panel.addEventListener('click', event => {
    const btn = event.target.closest('button');
    if (busy || !btn || !active()) return;
    if (btn.hasAttribute('data-ri-reload')) return load();
    if (btn === back) { clearSelection(); media.focus(); return; }
    if (btn.hasAttribute('data-ri-cancel')) return cancel();
    if (btn === add) {
      try { edit(); } catch (error) { message.textContent = error.message; }
      return;
    }
    const item = find(btn);
    if (!item) return;
    if (btn.hasAttribute('data-ri-work') && !hasDraft() && here(item) && data.base_version === version) {
      openIssueWork(host, { episodeId, issueId: item.id, jobId: job.job_id, signal,
        onChange: (id, next) => {
          if (active() && !busy && !hasDraft() && id === job.job_id) render(next);
          onWorkChange?.();
        } });
      return;
    }
    if (btn.hasAttribute('data-ri-copy')) edit(item);
    if (btn.hasAttribute('data-ri-locate')) locate(item);
    if (btn.dataset.riState) patch(item, btn.dataset.riState);
  });
  const ready = load();
  return { ready, openAt, canEdit, hasDraft, cancel,
    locateId: id => { if (!busy && !hasDraft()) locate(data?.items.find(item => item.id === id)); },
    reload: () => { if (!hasDraft()) load(); } };
}
