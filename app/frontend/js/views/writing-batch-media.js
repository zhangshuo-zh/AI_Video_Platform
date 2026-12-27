/** 从本地目录核对一集分镜。文件和待导入选择只属于这次打开的弹窗。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { previewMedia, videoThumbnail } from '../media-preview.js';
import { rememberReel } from '../shot-reel.js';
import { changeTarget, mediaEntries, pickMedia, planMedia } from '../shot-media-plan.js';
import { store } from '../store.js';
import { bindModalDismiss, escapeHtml as esc } from '../util.js';

const PAGE_SIZE = 12;

function rowHtml({ entry: e, shot, available, block, warnings, selected }, canRead, showPath, stale) {
  const name = esc(e.file.name);
  const v = e.preview;
  const result = e.result;
  const tag = result ? `<span class="chip green">${result.reused ? '已复用' : '已导入'} #${result.job_id}</span>
    ${canRead ? `<button type="button" class="btn xs" data-bm-review="${result.job_id}">查看审核</button>` : ''}`
    : block === '本批该镜已完成' ? '<span class="chip gray">已选其他版本</span>'
    : e.failure || block ? `<span class="modal-warn">${esc(e.failure || block)}</span>`
    : warnings.length ? warnings.map(t => `<span class="chip amber">${esc(t)}</span>`).join('')
    : '<span class="chip blue">匹配</span>';
  const target = shot ? `第 ${shot.seq} 镜 · ${shot.duration} 秒` : '未匹配';
  return `<article class="bm-row" data-bm-row="${e.id}" data-seq="${shot?.seq ?? ''}">
    <input type="checkbox" data-bm-pick="${e.id}" aria-label="选择 ${name}，${target}"
      ${selected ? 'checked' : ''} ${available && !stale ? '' : 'disabled'}>
    ${v ? `<button type="button" class="bm-thumb" data-bm-play="${e.id}" aria-label="播放 ${name}">
      <img src="${v.thumbnail}" alt=""></button>` : '<span class="bm-thumb">无预览</span>'}
    <div class="bm-file"><strong title="${esc(e.path)}">${name}</strong>
      ${v ? `<small>${v.duration.toFixed(2)} 秒 · ${v.width} × ${v.height}</small>` : ''}
      ${showPath && e.path.includes('/') ? `<small class="bm-path">${esc(e.path.slice(0, e.path.lastIndexOf('/')))}</small>` : ''}
    </div>
    <div class="bm-shot">${!stale && !result && !e.invalid && !e.foreign && !e.unknown
      ? `<button type="button" class="btn xs" data-bm-map="${e.id}" aria-label="为 ${name} 指定镜号">${shot ? target + ' ▾' : '指定镜号 ▾'}</button>`
      : `<strong>${target}</strong>`}
      ${shot ? `<small title="${esc(shot.summary)}">${esc(shot.summary)}</small>` : ''}</div>
    <div class="bm-status">${tag}</div>
  </article>`;
}

export function bindBatchMedia(root, { project, episode, shots }, refresh) {
  const open = root.querySelector('#shot-batch-media');
  if (!open) return;
  const modal = document.createElement('div');
  modal.id = 'batch-media';
  modal.className = 'modal';
  modal.hidden = true;
  modal.setAttribute('aria-labelledby', 'bm-title');
  modal.innerHTML = `<div class="modal-box wide">
    <div class="modal-head neutral">
      <div><span id="bm-title">批量匹配视频</span>
        <small>${esc(project.name)} / 第 ${episode.seq} 集 · ${esc(episode.title)} · 全集 ${shots.length} 镜</small></div>
      <div class="bm-controls">
        <button type="button" id="bm-folder" class="btn sm">选择目录</button>
        <button type="button" id="bm-add" class="btn sm">选择视频</button>
        <input type="file" id="bm-dir" hidden webkitdirectory multiple>
        <input type="file" id="bm-files" hidden multiple accept=".mp4,video/mp4">
      </div>
    </div>
    <div id="bm-overview" hidden></div>
    <div class="modal-body" id="bm-body"></div>
    <div id="bm-pages" hidden></div>
    <div class="modal-actions">
      <div id="bm-message" role="status"></div>
      <button type="button" class="btn" id="bm-close">关闭</button>
      <button type="button" class="btn" id="bm-retry" hidden>仅重试失败</button>
      <button type="button" class="btn primary" id="bm-submit" hidden></button>
    </div>
  </div>`;
  root.append(modal);
  const q = selector => modal.querySelector(selector);
  const body = q('#bm-body'), overview = q('#bm-overview'), pages = q('#bm-pages');
  const message = q('#bm-message'), submit = q('#bm-submit'), retry = q('#bm-retry');
  const folder = q('#bm-folder'), add = q('#bm-add'), exit = q('#bm-close');
  let controller, player, entries, ignored, tab, page, busy, pause, stale, attempted;

  function release() {
    controller?.abort();
    player?.abort();
    player = null;
    entries = [];
    modal.hidden = true;
    body.replaceChildren();
  }
  function close() {
    if (player) return back();
    if (busy === 'upload') {
      pause = true;
      exit.textContent = '正在暂停…';
      exit.disabled = true;
      return;
    }
    release();
    if (attempted || stale) refresh();
  }
  bindModalDismiss(modal, close);
  exit.onclick = close;
  open.onclick = () => {
    controller = new AbortController();
    ignored = page = 0;
    entries = [];
    busy = stale = attempted = false;
    tab = 'all';
    modal.hidden = false;
    render();
  };

  function render(note = '', follow = null, picksOnly = false) {
    const { rows, selected, issues, missing, duplicates, done } = planMedia(shots, entries);
    const failed = rows.filter(r => r.entry.failure).length;
    const reused = rows.filter(r => r.entry.result?.reused).length;
    const active = !!busy || !!player;
    const locked = active || stale;
    const hasFiles = !!rows.length;
    const dir = entries[0]?.path.split('/').slice(0, -1).join('/');
    const commonDir = dir && entries.every(e => e.path === dir + '/' + e.file.name);
    folder.hidden = !('webkitdirectory' in q('#bm-dir')) || attempted;
    folder.textContent = hasFiles ? '重选目录' : '选择目录';
    folder.classList.toggle('primary', !hasFiles);
    add.textContent = hasFiles ? '补充视频' : '选择视频';
    folder.disabled = add.disabled = locked;
    submit.hidden = !hasFiles || !!player || stale || done.size === shots.length;
    submit.disabled = !selected.length || locked;
    submit.textContent = `确认导入 ${selected.length} 镜`;
    retry.hidden = locked || !selected.some(r => r.entry.failure);
    exit.textContent = busy === 'upload' ? '本镜完成后暂停' : player ? '返回匹配' : stale ? '刷新分镜' : '关闭';
    exit.disabled = false;
    message.textContent = note || (stale ? '已停止，请核对提示并刷新分镜。' : attempted
      ? `新建 ${done.size - reused} · 复用 ${reused} · 失败 ${failed}，导入后仍须逐镜审核`
      : '确认前仅在本机预览，导入后仍须逐镜审核');
    overview.hidden = !hasFiles || !!player;
    body.inert = !!busy;
    overview.inert = !!busy;
    const canToggle = !locked && (selected.length || rows.some(r => r.available && !r.entry.failure && !r.warnings.length));
    const toggleLabel = selected.length ? '清空勾选' : '勾选无异常项';
    // 勾选不改变分组、排序或分页。仍核对全批（同镜可跨页），原地更新可见项。
    if (picksOnly && !body.querySelector('[data-bm-target]')) {
      const ids = new Set(selected.map(r => r.entry.id));
      for (const box of body.querySelectorAll('[data-bm-pick]')) {
        box.checked = ids.has(Number(box.dataset.bmPick));
      }
      const toggle = q('#bm-toggle');
      toggle.hidden = !canToggle;
      toggle.textContent = toggleLabel;
      return;
    }
    pages.hidden = true;
    if (player) return;
    if (!hasFiles) {
      body.innerHTML = `<div class="bm-empty"><strong>按镜号匹配本集视频</strong>
        <p>匹配范围为本集全部 ${shots.length} 镜，不限于分镜表里已勾选的镜头。</p>
        <p>选择一个目录，或一次选择多个 H.264 MP4 文件。每段最多 128 MiB。</p>
        <div><code>01.mp4</code> <code>第2镜.mp4</code> <code>EP${episode.seq}_Shot003_v2.mp4</code></div>
        <p>重号、时长偏差大或已有视频作业的镜头，留给你确认。</p></div>`;
      return;
    }
    const groups = { all: rows, issues, missing, done: rows.filter(r => r.entry.result) };
    const labels = { all: '全部', issues: '需核对', missing: '缺镜', done: '已完成' };
    if (follow) {
      if (!groups[tab].some(r => r.entry === follow)) tab = 'all';
      page = Math.floor(groups[tab].findIndex(r => r.entry === follow) / PAGE_SIZE);
    }
    const list = groups[tab];
    const toggle = `<button type="button" class="btn xs" id="bm-toggle" ${canToggle ? '' : 'hidden'}>${toggleLabel}</button>`;
    overview.innerHTML = Object.entries(groups).map(([id, group]) =>
      `<button type="button" class="chip ${tab === id ? 'blue' : 'plain'}" data-bm-tab="${id}"
        aria-pressed="${tab === id}">${labels[id]} ${group.length}</button>`).join('') +
      toggle + `<span>${commonDir ? esc(dir) + ' · ' : ''}${duplicates ? `重号 ${duplicates} 镜 · ` : ''}忽略 ${ignored} 个非 MP4 文件</span>`;
    const total = Math.ceil(list.length / PAGE_SIZE);
    page = Math.max(0, Math.min(page, total - 1));
    if (total > 1) {
      pages.hidden = false;
      pages.inert = !!busy;
      pages.innerHTML = `<button type="button" class="btn xs" data-bm-page="-1" ${page ? '' : 'disabled'}>上一页</button>
        ${page + 1} / ${total}
        <button type="button" class="btn xs" data-bm-page="1" ${page + 1 === total ? 'disabled' : ''}>下一页</button>`;
    }
    const items = list.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
    body.innerHTML = items.map(r => tab === 'missing'
      ? `<div class="bm-missing"><b>第 ${r.seq} 镜 · ${r.duration} 秒</b> ${esc(r.summary)}</div>`
      : rowHtml(r, store.can('job:read'), !commonDir, stale)).join('') ||
      `<div class="bm-empty">${tab === 'missing' ? '每镜都有候选视频' : tab === 'done' ? '尚未导入视频' : '没有需要核对的文件'}</div>`;
  }

  async function scan(input, replace) {
    if (busy || stale || modal.hidden || !input.files.length) return;
    const { signal } = controller;
    const added = mediaEntries(input.files, episode.seq, replace ? 0 : entries.length);
    const skipped = input.files.length - added.length;
    input.value = '';
    if (!added.length) return render(`没有找到 MP4，已跳过 ${skipped} 个文件，请重新选择。`);
    busy = 'scan';
    render();
    let next = 0, read = 0;
    message.textContent = `正在本机预览 0 / ${added.length}`;
    async function readFiles() {
      while (!signal.aborted && next < added.length) {
        const e = added[next++];
        if (!e.foreign) {
          try { e.preview = await videoThumbnail(e.file, signal); }
          catch (err) { e.invalid = err.message || '预览失败'; }
        }
        if (!signal.aborted) message.textContent = `正在本机预览 ${++read} / ${added.length}`;
      }
    }
    await Promise.all([readFiles(), readFiles()]);
    if (signal.aborted) return;
    entries = replace ? added : entries.concat(added);
    ignored = (replace ? 0 : ignored) + skipped;
    busy = false;
    tab = 'all';
    page = body.scrollTop = 0;
    render();
  }
  folder.onclick = () => q('#bm-dir').click();
  add.onclick = () => q('#bm-files').click();
  q('#bm-dir').onchange = e => scan(e.target, true);
  q('#bm-files').onchange = e => scan(e.target, false);

  function back() {
    player.abort();
    const id = player.entryId;
    player = null;
    render();
    q(`[data-bm-play="${id}"]`)?.focus();
  }
  function play(e) {
    player = new AbortController();
    player.entryId = e.id;
    render(e.file.name);
    body.innerHTML = '<div class="bm-player"></div>';
    previewMedia(e.file, player.signal, { host: q('.bm-player'),
      ready: () => q('video')?.focus(),
      fail: err => { if (err.name !== 'AbortError') message.textContent = err.message; } });
  }

  modal.addEventListener('click', event => {
    if (busy || modal.hidden || player) return;
    const button = event.target.closest('button');
    if (!button) return;
    const { bmTab, bmPage, bmMap, bmReview, bmPlay } = button.dataset;
    if (button.id === 'bm-toggle') {
      const { rows, selected } = planMedia(shots, entries);
      for (const r of rows) {
        if (r.available) r.entry.choice = selected.length || r.entry.failure ? false : null;
      }
      render('', null, true);
      (q('#bm-toggle:not([hidden])') || q('[data-bm-tab][aria-pressed="true"]'))?.focus({ preventScroll: true });
    }
    if (bmTab || bmPage) {
      tab = bmTab || tab;
      page = bmTab ? 0 : page + Number(bmPage);
      body.scrollTop = 0;
      render();
      const control = q(bmTab ? `[data-bm-tab="${tab}"]` : `[data-bm-page="${bmPage}"]:enabled`);
      (control || q('[data-bm-page]:enabled'))?.focus();
    }
    if (bmPlay != null) play(entries[bmPlay]);
    if (bmMap != null && !stale) {
      const e = entries[bmMap];
      const select = document.createElement('select');
      select.setAttribute('aria-label', `为 ${e.file.name} 指定镜号`);
      select.dataset.bmTarget = bmMap;
      select.add(new Option('暂不分配', ''));
      for (const s of shots) select.add(new Option(`第 ${s.seq} 镜 · ${s.summary}`, String(s.seq)));
      select.value = String(e.seq || '');
      button.replaceWith(select);
      select.focus();
      if (event.isTrusted && navigator.userActivation?.isActive) {
        try { select.showPicker?.(); } catch { /* 内嵌页面可直接操作原生下拉框 */ }
      }
    }
    if (bmReview) {
      const entry = entries.find(e => e.result?.job_id === Number(bmReview));
      const shot = shots.find(s => s.seq === entry?.seq);
      if (!shot) return;
      // 只交接本次已收到回执的作业编号。预览图、未完成的上传和用户文件均不参与审核定位。
      const batchReview = !stale && store.can('review:sign') ? {
        userId: store.user.id, generation: store.contextGeneration,
        rows: planMedia(shots, entries).rows
          .filter(r => r.shot && r.entry.result?.capability === 'video')
          .map(r => ({ seq: r.shot.seq, shotId: r.shot.id, jobId: r.entry.result.job_id })),
      } : null;
      rememberReel(project.id, episode.id, shots, entries);
      release();
      gotoEntry({ module: 'shot', project_id: project.id, episode_id: episode.id,
        shot_id: shot.id, job_id: Number(bmReview), focus: 'review', batchReview });
    }
  });
  body.onchange = event => {
    if (busy || stale) return;
    const { bmPick, bmTarget } = event.target.dataset;
    if (bmPick != null) pickMedia(entries, entries[bmPick], event.target.checked);
    else if (bmTarget != null) changeTarget(entries[bmTarget], Number(event.target.value) || null);
    else return;
    render('', entries[bmTarget], bmPick != null);
    if (bmPick != null) q(`[data-bm-pick="${bmPick}"]`)?.focus({ preventScroll: true });
    else q(`[data-bm-map="${bmTarget}"]`)?.focus();
  };

  async function upload(onlyFailed) {
    if (busy || stale || player || modal.hidden) return;
    const queue = planMedia(shots, entries).selected.filter(r => !onlyFailed || r.entry.failure);
    if (!queue.length) return;
    const { signal } = controller;
    busy = 'upload';
    pause = false;
    attempted = true;
    render();
    exit.focus();
    let index = 0, stopReason = '';
    for (const { entry: e, shot } of queue) {
      if (signal.aborted) return;
      if (pause) break;
      if (store.currentId !== project.id || store.currentEpisodeId !== episode.id || store.pendingEpisodeWrite) {
        stale = true;
        break;
      }
      message.textContent = `导入 ${++index} / ${queue.length} · 第 ${shot.seq} 镜`;
      const target = { shotSeq: shot.seq, episodeId: episode.id, episodeSeq: episode.seq };
      try {
        e.result = await api.importShotMedia(shot.id, shot.revision, e.file, e.key, { target, signal });
        e.failure = '';
        e.unknown = false;
      } catch (err) {
        if (signal.aborted) return;
        e.unknown ||= !!err.outcomeUnknown || [502, 503, 504].includes(err.status);
        e.failure = e.unknown ? '结果未确认，请重试核实' : err.message || '导入失败';
        if ([401, 403, 404, 409].includes(err.status)) {
          stale = true;
          stopReason = e.failure;
          break;
        }
      }
    }
    if (signal.aborted) return;
    busy = false;
    tab = 'all';
    page = body.scrollTop = 0;
    render(stale ? `已停止 · ${stopReason || '当前分集已变化，请刷新分镜'}`
      : pause && index < queue.length ? '已暂停，确认后继续导入剩余勾选项。' : '');
  }
  submit.onclick = () => upload(false);
  retry.onclick = () => upload(true);
  return release;
}
