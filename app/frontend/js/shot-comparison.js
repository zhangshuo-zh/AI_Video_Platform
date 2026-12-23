import { seekMedia, shotWindow } from './media-playback.js';
import { api, send } from './api.js';
import { getShotEntry, setShotEntry } from './navstate.js';
import { store } from './store.js';
import { bindModalDismiss, escapeHtml, confirmDanger } from './util.js';
import { videoArtifactIndex, mediaLabel } from './review-media.js';
import { boundedTrim, clipControls, clipSeconds, clipSource, sequencePlayer } from './cut-player.js';
import { shotDraft } from './shot-desk.js';

function candidatesFor(d, target) {
  return d.videos.jobs.map(j => j.job_id === target?.job_id ? target : j)
    .filter(j => videoArtifactIndex(j) >= 0);
}

function historyControls(d) {
  const list = d.videos.cut_history || [];
  if (!list.length || !store.can('doc:write')) return '';
  return `<div class="cut-row cut-history">
    <label>选片历史 <select class="ctl sm" data-cut-history>${list.map(h => {
      const part = h.selection ? '#' + h.selection.job_id + ' · 第 ' + (h.selection.artifact_index + 1) + ' 件' : '自动选片';
      const end = h.trim_out_ms ? clipSeconds(h.trim_out_ms) : '片尾';
      return `<option value="${h.id}">v${h.revision}　${part}　${clipSeconds(h.trim_in_ms)} → ${end}</option>`;
    }).join('')}</select></label>
    <button type="button" class="btn sm" data-cut-restore>回退到此版</button>
  </div>`;
}

export function cutToolbar(d, target) {
  const picked = d.videos.adopted;
  const count = candidatesFor(d, target).length;
  const issue = d.videos.adoption_invalid;
  return `<div class="cut-row cut-tools">
    <span class="chip ${issue ? 'amber' : picked ? 'green' : 'plain'}">${picked
      ? `本集采用 #${picked.job_id} · 第 ${picked.artifact_index + 1} 件${issue ? ' · 已失效' : ''}`
      : '自动选片 · 最新成功版'}</span>
    ${count ? `<button class="btn sm" data-open-cut>${count > 2 ? '多候选对比与采用' : count > 1 ? 'A/B 对比与采用' : '选片与连播'}</button>` : ''}
    ${picked && store.can('doc:write') ? '<button class="btn xs" data-cut-clear>撤回采用</button>' : ''}
    ${historyControls(d)}
    <span class="hint" data-cut-note role="status">${issue ? '请重新选择已签文件，合成已暂停' :
      picked ? '新试拍不会替换本片' : '新试拍成功后需通过审核才能合成'}</span>
  </div>`;
}

export function comparisonHtml(d, target) {
  const candidates = candidatesFor(d, target);
  if (!candidates.length) return '';
  const first = candidates.find(j => j.job_id === target?.job_id) || candidates[0];
  const others = candidates.filter(j => j.job_id !== first.job_id);
  const second = others.find(j => j.job_id === first.rework_of_job_id)
    || others.find(j => j.job_id === d.videos.adopted?.job_id) || others[0];
  const extra = others.filter(j => j !== second).slice(0, 2);
  const pane = (side, initial) => `<div class="wb-ab-pane" data-pane="${side}">
    <div class="cut-row">
      <label for="sw-ab-sel-${side}">候选 ${side.toUpperCase()}</label>
      <span data-cut-label></span>
    </div>
    <select class="ctl sm" id="sw-ab-sel-${side}">${candidates.map(j =>
      `<option value="${j.job_id}" data-index="${videoArtifactIndex(j)}"${j.job_id === initial.job_id ? ' selected' : ''}>#${j.job_id}${mediaLabel(j)} · ${escapeHtml(j.provider)}/${escapeHtml(j.model)}${j.review_id && !j.block_reason && j.media_index === (j.original ?? j.media_index) ? ' · 已通过' : ''}</option>`
    ).join('')}</select>
    <div class="cut-inspect"><video id="sw-ab-vid-${side}" controls muted playsinline preload="none"
      src="${api.jobArtifactUrl(initial.job_id, videoArtifactIndex(initial))}"></video></div>
    <div class="cut-row">
      <button class="btn sm" data-cut-focus>剪辑 ${side.toUpperCase()}</button>
      ${store.can('doc:write') ? '<button class="btn sm primary" data-adopt disabled>设为本集采用版</button>' : ''}
    </div>
  </div>`;
  return `<div class="modal" id="sw-ab-modal" hidden data-compares-source="${Boolean(second && first.rework_of_job_id === second.job_id)}">
    <div class="modal-box wb-ab-box" role="dialog" aria-modal="true" aria-labelledby="sw-ab-title">
      <div class="modal-head neutral" id="sw-ab-title">第 ${d.setting.seq} 镜 · ${extra.length ? '多候选同步对比 · 最多四路' : second ? '同镜 A/B 对比' : '选片与连播'}</div>
      <div class="modal-body">
        <div class="wb-ab-grid${second ? '' : ' cut-single'}">${pane('a', first)}${second ? pane('b', second) : ''}
          ${extra.map((job,i) => pane(i ? 'd' : 'c', job)).join('')}</div>
        <div class="wb-ab-bar">
          <button class="btn sm primary" id="sw-ab-toggle">${second ? '同步播放' : '播放'}</button>
          <button class="btn sm" id="sw-ab-reset">归零</button>
          <button class="btn sm" id="sw-ab-zoom" aria-pressed="false">手部放大 2×</button>
          <input type="range" aria-label="对比进度" id="sw-ab-seek" min="0" max="10" step="0.01" value="0">
          <span class="mono hint" id="sw-ab-time"></span>
          <select aria-label="播放速度" class="ctl sm" id="sw-ab-rate">
            <option value="0.5">0.5×</option><option value="1" selected>1×</option><option value="1.5">1.5×</option>
          </select>
        </div>
        ${clipControls()}
      </div>
      <div class="modal-actions">
        <span class="hint" role="status" data-cut-status></span>
        <button class="btn sm" data-cut-undo hidden>撤销上次采用</button>
        <button class="btn" id="sw-ab-close">关闭</button>
      </div>
    </div>
  </div>`;
}

const source = job => api.jobArtifactUrl(job.job_id, videoArtifactIndex(job));
const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

export function bindComparison(root, d, target, signal, autoCompare) {
  const modal = root.querySelector('#sw-ab-modal');
  const clear = root.querySelector('[data-cut-clear]');
  const note = root.querySelector('[data-cut-note]');
  const drafts = shotDraft(store.user?.id, d);
  let saving = false;
  let changed = false;
  let adopted = d.videos.adopted;
  let revision = d.setting.revision;
  const restore = root.querySelector('[data-cut-restore]');
  const restoreEntry = id => send('POST', '/api/shots/' + d.shot_id + '/cut/history/' + id + '/restore',
    { expected_revision: revision }, { signal });
  if (restore) restore.onclick = async () => {
    if (saving) return;
    if (drafts.read()) { note.textContent = '请先保存或还原粗剪草稿'; return; }
    const id = Number(root.querySelector('[data-cut-history]').value);
    const entry = d.videos.cut_history.find(h => h.id === id);
    const label = entry.selection ? '作业 #' + entry.selection.job_id + '，并复核原签字与文件'
      : '自动选片，按当前最新成功作业取片';
    if (!await confirmDanger({title:'回退到选片历史 v'+entry.revision+'？',
      body:'将恢复'+label+'。剪点和转场一并恢复，当前版本也会保留在历史中。',okText:'确认回退',scope:root})
        || signal.aborted || saving) return;
    saving = restore.disabled = true;
    try {
      await restoreEntry(id);
      if (!signal.aborted) refresh();
    } catch (err) { note.textContent = err.message; }
    finally { saving = restore.disabled = false; }
  };
  const save = async (selection, cut, historyId) => {
    const result = historyId ? await restoreEntry(historyId) : await api.saveShotCut(d.shot_id, { expected_revision: revision, selection, ...cut });
    revision = result.revision;
    adopted = result.adopted;
    changed = true;
    drafts.write(null);
    return result.history?.[0];
  };
  if (clear) clear.onclick = async () => {
    if (saving) return;
    if (drafts.read()) { note.textContent = '请先保存或还原粗剪草稿'; return; }
    saving = clear.disabled = true;
    try {
      await save(null);
      if (!signal.aborted) refresh();
    } catch (err) {
      note.textContent = err.message;
    } finally { saving = clear.disabled = false; }
  };
  if (!modal) return;
  const q = sel => modal.querySelector(sel);
  const status = msg => { q('[data-cut-status]').textContent = msg; };
  const preview = sequencePlayer(modal, status, signal);
  const candidates = candidatesFor(d, target);
  const sides = [...modal.querySelectorAll('[data-pane]')].map(el => ({
    el, video: el.querySelector('video'), select: el.querySelector('select'), button: el.querySelector('[data-adopt]'),
    get job() { return candidates.find(j => j.job_id === Number(this.select.value)); },
    get total() { return Math.round((this.video.duration || 0) * 1000); },
  }));
  const cuts = new Map();
  const cut = s => {
    if (!cuts.has(s.job.job_id)) {
      const [start, end, transition] = drafts.read() || [d.setting.trim_in_ms, d.setting.trim_out_ms, d.setting.transition];
      cuts.set(s.job.job_id, { trim_in_ms: Number(start), trim_out_ms: Number(end), transition });
    }
    return cuts.get(s.job.job_id);
  };
  const start = q('[data-cut-in]'), end = q('[data-cut-out]');
  const toggle = q('#sw-ab-toggle'), seek = q('#sw-ab-seek'), rate = q('#sw-ab-rate');
  const undo = q('[data-cut-undo]');
  q('#sw-ab-zoom').onclick = event => {
    const zoom = modal.classList.toggle('cut-zoom');
    event.currentTarget.setAttribute('aria-pressed', String(zoom));
    for (const s of sides) s.video.controls = !zoom;
  };
  let active = sides[0], previous = null;
  let savedCut = { trim_in_ms: d.setting.trim_in_ms, trim_out_ms: d.setting.trim_out_ms, transition: d.setting.transition };
  const pausedLabel = sides.length > 1 ? '同步播放' : '播放';
  const stop = () => {
    preview.stop();
    sides.forEach(s => s.video.pause());
    toggle.textContent = pausedLabel;
  };
  const seekTo = t => {
    for (const s of sides) if (s.total) seekMedia(s.video, t, signal);
  };
  const clock = () => {
    seek.max = Math.max(...sides.map(s => s.total), 100) / 1000;
    seek.value = active.video.currentTime;
    q('#sw-ab-time').textContent = `${Number(seek.value).toFixed(2)} / ${Number(seek.max).toFixed(2)} s`;
  };
  const valid = s => {
    const item = cut(s);
    return s.total >= 100 && item.trim_out_ms <= s.total && (item.trim_out_ms || s.total) - item.trim_in_ms >= 100;
  };
  const eligible = s => {
    const original = d.videos.jobs.find(j => j.job_id === s.job.job_id);
    return original.review_id && !original.block_reason && original.media_index === videoArtifactIndex(s.job);
  };
  function paint() {
    for (const s of sides) {
      const picked = adopted?.job_id === s.job.job_id && adopted.artifact_index === videoArtifactIndex(s.job)
        && adopted.artifact_version === s.job.artifact_version && adopted.review_id === s.job.review_id;
      s.el.classList.toggle('cut-active', s === active);
      s.el.querySelector('[data-cut-focus]').setAttribute('aria-pressed', String(s === active));
      s.el.querySelector('[data-cut-label]').textContent = picked ? '本集采用' : eligible(s) ? '已签候选' : '试拍 · 待复核';
      if (s.button) {
        s.button.disabled = saving || !eligible(s) || !valid(s);
        s.button.textContent = picked ? '保存采用版剪点' : '设为本集采用版';
      }
    }
    const { trim_in_ms: a, trim_out_ms: b } = cut(active);
    const total = active.total || 1;
    start.max = end.max = total;
    start.value = a;
    end.value = b || total;
    const bar = q('[data-cut-window]');
    bar.style.left = percent(a, total);
    bar.style.right = percent(total - Number(end.value), total);
    q('[data-cut-title]').textContent = `剪辑 ${active.el.dataset.pane.toUpperCase()} · #${active.job.job_id}`;
    q('[data-cut-time]').textContent = !active.total ? '正在读取素材…' : !valid(active)
      ? '剪点越界或不足 100 毫秒，请调整' : `${clipSeconds(a)} → ${b ? clipSeconds(b) : '片尾'} · 净长 ${clipSeconds((b || total) - a)}`;
    start.disabled = end.disabled = !active.total || saving;
    q('[data-cut-play]').disabled = q('[data-cut-context]').disabled = !valid(active);
    undo.disabled = saving;
    clock();
  }

  function edit(which) {
    stop();
    const item = cut(active);
    const key = which === 'in' ? 'trim_in_ms' : 'trim_out_ms';
    item[key] = boundedTrim(which, Number(which === 'in' ? start.value : end.value),
      item.trim_in_ms, item.trim_out_ms, active.total);
    seekTo((which === 'out' ? Math.max(0, (item[key] || active.total) - 35) : item[key]) / 1000);
    paint();
  }
  start.oninput = () => edit('in');
  end.oninput = () => edit('out');
  q('[data-cut-reset]').onclick = () => {
    stop();
    Object.assign(cut(active), { trim_in_ms: 0, trim_out_ms: 0 });
    paint();
  };

  async function apply(selection, item, reverting = false) {
    if (saving) return;
    saving = true;
    stop();
    paint();
    status('正在核对签字与源文件…');
    const before = { selection: adopted && clipSource(adopted, adopted.artifact_index), item: savedCut };
    try {
      const snapshot = { ...item };
      const itemBefore = await save(selection, snapshot, reverting ? previous?.historyId : null);
      previous = reverting ? null : { ...before, historyId: itemBefore?.id };
      undo.hidden = !previous;
      if (selection || reverting) savedCut = snapshot;
      if (reverting && selection) cuts.set(selection.job_id, snapshot);
      status(adopted ? `已采用 #${adopted.job_id} · 第 ${adopted.artifact_index + 1} 件，后续试拍不影响本片`
        : '已恢复自动选片和原剪点');
    } catch (err) { status(err.message); }
    finally { saving = false; paint(); }
  }
  undo.onclick = () => previous && apply(previous.selection, previous.item, true);
  for (const s of sides) {
    if (s.button) s.button.onclick = () => {
      active = s;
      apply(clipSource(s.job, videoArtifactIndex(s.job)), cut(s));
    };
    s.el.querySelector('[data-cut-focus]').onclick = () => { stop(); active = s; paint(); };
    s.select.onchange = () => {
      const t = active.video.currentTime;
      stop();
      active = s;
      s.video.src = source(s.job);
      s.video.onloadedmetadata = () => { seekTo(t); paint(); };
      s.video.load();
      s.video.playbackRate = Number(rate.value);
      paint();
    };
    s.video.addEventListener('loadedmetadata', paint);
    s.video.addEventListener('error', () => status('素材无法播放，请检查源文件'));
    s.video.onended = () => { if (sides.every(other => other.video.paused || other.video.ended)) stop(); };
    s.video.ontimeupdate = () => {
      if (s !== active && !active.video.ended) return;
      if (s !== active && !s.video.paused) {
        seek.value = s.video.currentTime;
        q('#sw-ab-time').textContent = `${Number(seek.value).toFixed(2)} / ${Number(seek.max).toFixed(2)} s`;
      } else clock();
      if (!s.video.paused) for (const other of sides) {
        if (other !== s && !other.video.paused && Math.abs(other.video.currentTime - s.video.currentTime) > 0.14)
          seekMedia(other.video, s.video.currentTime, signal);
      }
    };
  }

  toggle.onclick = async () => {
    if (sides.some(s => !s.video.paused)) { stop(); return; }
    preview.stop();
    seekTo(Number(seek.value) >= Number(seek.max) - 0.02 ? 0 : Number(seek.value));
    try {
      await Promise.all(sides.map(s => s.video.play()));
      toggle.textContent = '暂停';
    } catch { stop(); status('播放失败，请检查素材'); }
  };
  seek.oninput = () => { preview.stop(); seekTo(Number(seek.value)); clock(); };
  rate.onchange = () => sides.forEach(s => { s.video.playbackRate = Number(rate.value); });
  q('#sw-ab-reset').onclick = () => { stop(); seekTo(0); clock(); };

  const showClip = context => {
    stop();
    const idx = d.shot_index.findIndex(s => s.id === d.shot_id);
    const part = shotWindow(d.shot_index, idx, context);
    if (!part.length) return status('该镜头已不在本集，请刷新后再试');
    status(context ? '正在读取相邻镜头…' : '');
    preview.play(async () => {
      const list = await Promise.all(part.map(async shot => {
        if (shot.id === d.shot_id) return { ...cut(active), job: active.job, label: ' · 候选 ' + active.el.dataset.pane.toUpperCase() };
        const neighbor = await api.shotWorkbench(shot.id, null, { signal });
        const job = neighbor.preview.formal_video;
        if (!neighbor.compose_ready.can_compose || job?.job_id !== neighbor.compose_ready.job_id)
          throw new Error(`第 ${shot.seq} 镜缺少可用工作版，请先核对签字和来源`);
        return { ...neighbor.setting, job, label: ' · 工作版' };
      }));
      status('');
      return list.map((c, i) => ({ start: c.trim_in_ms, end: c.trim_out_ms, url: source(c.job),
        title: `第 ${part[i].seq} 镜${c.label} · #${c.job.job_id}` }));
    }, Number(rate.value));
  };
  q('[data-cut-context]').onclick = () => showClip(true);
  q('[data-cut-play]').onclick = () => showClip(false);

  const close = () => {
    if (saving) return;
    stop();
    modal.hidden = true;
    if (changed && !signal.aborted) {
      const player = sides.find(s => s.job.job_id === adopted?.job_id)?.video;
      setShotEntry({ ...getShotEntry(), shotId: d.shot_id, focus: 'preview',
        cutTime: player?.currentTime ?? null, cutJob: adopted?.job_id });
      refresh();
    }
  };
  const open = () => {
    root.querySelectorAll('video').forEach(v => v.pause());
    modal.hidden = false;
    for (const s of sides) if (!s.video.readyState) { s.video.preload = 'auto'; s.video.load(); }
    paint();
  };
  root.querySelectorAll('#sw-ab-compare,#sw-ab-review,[data-open-cut]').forEach(btn => { btn.onclick = open; });
  q('#sw-ab-close').onclick = close;
  modal.onclick = e => { if (e.target === modal) close(); };
  bindModalDismiss(modal, close);
  signal.addEventListener('abort', stop, { once: true });
  if (autoCompare === 'cut' || (autoCompare === 'compare' && modal.dataset.comparesSource === 'true')) open();
}

function percent(ms, total) { return (100 * Math.max(0, Math.min(1, ms / total))) + '%'; }
