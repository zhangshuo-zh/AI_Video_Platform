import { continuityMemory } from './studio/continuity-memory.js';
import { seekMedia } from './media-playback.js';
/** 分镜预览和当版成片共用的对照窗。只读检查，正式标注交由审核页原有编辑器保存。 */
import { api } from './api.js';
import { store } from './store.js';
import { gotoEntry } from './goto.js';
import { assetKindLabel } from './enums.js';
import { bindModalDismiss, escapeHtml as esc } from './util.js';
import { storyboardShots, compositionShots, planContinuity, formLabel } from './continuity-plan.js';
import { sampleImageFrame, sampleVideoFrame } from './video-frames.js';

export const continuityButton = '<button type="button" class="btn sm" data-continuity aria-haspopup="dialog">跨镜检查</button>';
const sides = ['left', 'right'];
const label = p => `第 ${p.left.seq} 镜 → 第 ${p.right.seq} 镜`;
const tag = (a, ref) => `<span class="chip ${ref ? 'blue' : 'plain'}" title="${esc(assetKindLabel(a.kind))} #${a.id}">
  ${esc(a.name)}${a.variants?.length ? ' · ' + esc(formLabel(a)) : ''}</span>`;

function frameHtml(s, side, pair, focus, final, writable) {
  const assets = s.assets || [];
  const active = a => focus ? a.id === focus.id : pair.shared.some(b => a.id === b.id);
  const origin = s.missing ? '无可用画面' : s.image || s.still ? '静帧' : final ? '成片' : '视频';
  return `<article data-ct-side="${side}">
    <header><strong>第 ${s.seq} 镜</strong>
      <span class="hint">${origin}${s.jobId ? ` · 来源 #${s.jobId}` : ''}</span>
      ${s.stale ? '<span class="chip amber">来源已变</span>' : ''}</header>
    <div class="ct-screen" aria-live="polite"></div>
    <div class="ct-scrub">
      <input type="range" min="0" max="100" step="1" aria-label="调整第 ${s.seq} 镜取帧位置"
        ${s.missing || s.image ? 'disabled' : ''}>
      <output class="hint"></output>
    </div>
    <p class="ct-summary">${esc(s.summary || '暂无分镜描述')}</p>
    <div class="ct-refs">${assets.map(a => tag(a, active(a))).join('') ||
      `<span class="hint">${s.assets ? '此镜未绑定资产' : '没有可用的资产快照'}</span>`}</div>
    <div class="ct-actions">
      <button type="button" class="btn sm" data-ct-open>镜头工作台</button>
      ${final ? '<button type="button" class="btn sm" data-ct-seek disabled>定位成片</button>' : ''}
      ${writable ? '<button type="button" class="btn sm" data-ct-issue disabled>标记问题</button>' : ''}
    </div></article>`;
}

function panelHtml(plan) {
  return `<div class="ct-nav">
    <select id="ct-group" aria-label="选择核对范围">
      <option value="cuts">相邻切点 · ${plan.cuts.length}</option>
      <option value="attention" ${plan.attention.length ? '' : 'disabled'}>优先核对 · ${plan.attention.length}</option>
      ${plan.recurring.length ? `<optgroup label="按资产追踪">${plan.recurring.map(({ asset: a, pairs }) =>
        `<option value="${a.id}">${esc(assetKindLabel(a.kind))} · ${esc(a.name)} #${a.id} · ${pairs.length + 1} 镜</option>`).join('')}</optgroup>` : ''}
    </select>
    <select id="ct-pair" aria-label="选择对照镜头"></select>
    <div class="ct-step"><button type="button" class="btn sm" data-ct-step="-1">上一组</button>
      <span class="hint" id="ct-number"></span><button type="button" class="btn sm" data-ct-step="1">下一组</button></div>
  </div>
  <div class="ct-info"></div>
  <div class="ct-frames"></div>
  <div class="ct-inspect">
    <div class="ct-actions"><button type="button" class="btn xs" data-ct-edge>前尾 / 后首</button>
      <button type="button" class="btn xs" data-ct-mid>双侧中帧</button></div>
    <span class="hint" id="ct-light"></span>
  </div>
  <div id="ct-alert" role="alert"></div>`;
}

export function bindContinuity(host, { projectId, episodeId, episodeSeq, comp, review, player, issues,
  signal, resume } = {}) {
  const open = host.querySelector('[data-continuity]');
  if (!open) return;
  const final = !!comp;
  const writable = final && issues && store.can('review:sign') && review?.can_sign !== false
    && store.pilotEnabled('review_issues');
  const modal = document.createElement('div');
  modal.className = 'modal ct-dialog';
  modal.hidden = true;
  modal.setAttribute('aria-labelledby', 'ct-title');
  modal.innerHTML = `<div class="modal-box wide">
    <div class="modal-head neutral">
      <div><strong id="ct-title">跨镜连续性检查</strong>
        <span class="hint">第 ${episodeSeq} 集 · ${final ? `成片 v${comp.version} · #${comp.job_id}` : '分镜最新可用画面 · 未必已签字'}</span></div>
      <button class="btn sm" type="button" data-ct-close>关闭</button>
    </div>
    <div class="modal-body"></div>
    <div class="modal-actions"><span id="ct-status" class="hint" role="status"></span>
      <button type="button" class="btn sm" data-ct-redo hidden>重新核对本组</button>
      <button type="button" data-ct-seen class="btn sm primary" disabled>已核对，下一组</button></div>
    </div>`;
  host.append(modal);
  const q = sel => modal.querySelector(sel);
  const body = q('.modal-body'), status = q('#ct-status'), seen = q('[data-ct-seen]');
  let session, shots, plan, list, pair, group, focus, url, bridgeFrom;
  const owner = store.user?.id;
  let checked = new Set(), memory, persisted;
  const redo = q('[data-ct-redo]');
  const remember = () => { persisted = memory?.save(group, pair); };
  redo.onclick = () => {
    if (!pair || !active()) return;
    checked.delete(checkKey(pair));
    select(group, pair.key);
    q('#ct-pair').focus();
  };
  const checkKey = p => `${group}/${p.key}`;
  const isChecked = p => checked.has(checkKey(p));
  const frames = {}, readers = {};
  function cancel(side) {
    readers[side]?.abort();
    delete frames[side];
  }
  function close() {
    session?.abort();
    sides.forEach(cancel);
    modal.hidden = true;
    body.replaceChildren();
    body.removeAttribute('data-zoom');
    checked.clear();
    shots = plan = list = pair = bridgeFrom = null;
  }
  function zoom(side) {
    if (side) body.dataset.zoom = side;
    else delete body.dataset.zoom;
    for (const name of sides) {
      const button = q(`[data-ct-side="${name}"] [data-ct-zoom]`);
      button?.setAttribute('aria-pressed', String(side === name));
    }
  }
  bindModalDismiss(modal, () => body.dataset.zoom ? zoom(null) : close());
  q('[data-ct-close]').onclick = close;
  const dispose = () => { close(); modal.remove(); };
  signal?.addEventListener('abort', dispose, { once: true });
  const active = () => !modal.hidden && modal.isConnected && store.user?.id === owner && store.currentId === projectId && !signal?.aborted;

  function progress() {
    const ready = frames.left && frames.right;
    const count = list.filter(isChecked).length;
    redo.hidden = !isChecked(pair);
    const where = persisted ? '本机保留 7 天' : '仅当前页面';
    const changed = list.some(p => memory.pending.has(checkKey(p)));
    const restored = changed ? '素材已变，请复核 · ' : memory.restored ? '已续看 · ' : '';
    status.textContent = `${restored}核对 ${count} / ${list.length} 组 · ${where}，不改变签字`;
    seen.disabled = !ready || isChecked(pair);
    seen.textContent = isChecked(pair) ? '本次已核对' : count === list.length - 1 ? '标为已核对' : '已核对，下一组';
    const diff = ready ? Math.abs(frames.left.luma - frames.right.luma) : 0;
    const light = q('#ct-light');
    light.textContent = ready ? `画面平均亮度差 ${diff} / 255${diff >= 64 ? ' · 请核对明暗跳变' : ''}` : '';
    light.classList.toggle('ct-alert', diff >= 64);
  }

  async function sample(side, position) {
    cancel(side);
    const controller = readers[side] = new AbortController();
    const s = pair[side], card = q(`[data-ct-side="${side}"]`);
    const screen = card.querySelector('.ct-screen'), output = card.querySelector('output');
    const enable = ok => {
      for (const button of card.querySelectorAll('[data-ct-seek],[data-ct-issue]')) button.disabled = !ok;
    };
    card.querySelector('input').value = position * 100;
    output.textContent = '—';
    enable(false);
    progress();
    screen.textContent = s.missing ? '无可用画面，请核对素材' : '取帧中…';
    if (s.missing) return;
    try {
      const src = final ? url : api.jobArtifactUrl(s.jobId, s.mediaIndex);
      const result = s.image ? await sampleImageFrame(src, { signal: controller.signal })
        : await sampleVideoFrame(src, { signal: controller.signal, startMs: s.startMs, endMs: s.endMs, position });
      if (!active() || controller.signal.aborted) return;
      frames[side] = result;
      const image = new Image();
      image.alt = `第 ${s.seq} 镜对照画面`;
      image.src = result.thumbnail;
      const enlarge = document.createElement('button');
      enlarge.type = 'button';
      enlarge.dataset.ctZoom = side;
      enlarge.setAttribute('aria-label', `切换第 ${s.seq} 镜大图`);
      enlarge.setAttribute('aria-pressed', String(body.dataset.zoom === side));
      enlarge.append(image);
      screen.replaceChildren(enlarge);
      output.textContent = s.image ? '静帧' : `${(result.timeMs / 1000).toFixed(3)} 秒`;
      enable(true);
      progress();
    } catch (e) {
      if (!active() || controller.signal.aborted) return;
      screen.textContent = e.message;
      screen.insertAdjacentHTML('beforeend', '<button type="button" class="btn sm" data-ct-again>重试</button>');
    }
  }

  function show(next) {
    sides.forEach(cancel);
    zoom(null);
    pair = next;
    remember();
    const i = list.indexOf(pair);
    q('#ct-number').textContent = `${i + 1} / ${list.length}`;
    q('#ct-pair').value = pair.key;
    q('[data-ct-step="-1"]').disabled = i === 0;
    q('[data-ct-step="1"]').disabled = i === list.length - 1;
    const mid = pair.gap > 0 || !!focus;
    const info = q('.ct-info');
    const reasons = [...pair.reasons];
    if (!plan.complete) reasons.push('资产快照不完整，仅按可见资料对照');
    if (!pair.gap && pair.right.transition === 'crossfade') reasons.push(final ? '叠化 · 取帧避开重叠区' : '计划叠化');
    if ([pair.left, pair.right].some(s => s.transition === 'fade_black')) {
      reasons.push(final ? '淡黑 · 取帧避开渐变区' : '计划淡黑');
    }
    info.innerHTML = reasons.length
      ? reasons.map(t => `<span class="chip amber">${esc(t)}</span>`).join('')
      : `<span class="hint">${focus ? `追踪 ${esc(focus.name)}` : '查看动作衔接、人物造型、道具位置与光线变化'}</span>`;
    if (pair.gap) {
      info.insertAdjacentHTML('beforeend', `<label>查看中间切点
        <select id="ct-bridge" aria-label="查看中间切点"><option value="">选择切点</option>
        ${plan.cuts.slice(pair.i, pair.j).map(p => `<option value="${p.key}">${label(p)}</option>`).join('')}</select></label>`);
    } else if (bridgeFrom) {
      info.insertAdjacentHTML('beforeend', `<button type="button" class="btn xs" data-ct-back>返回 ${label(bridgeFrom.pair)} 对照</button>`);
    }
    q('#ct-alert').textContent = '';
    q('.ct-frames').innerHTML = sides.map(side => frameHtml(pair[side], side, pair, focus, final, writable)).join('');
    sample('left', mid ? .5 : 1);
    sample('right', mid ? .5 : 0);
  }

  function select(id, key) {
    const track = plan.recurring.find(t => String(t.asset.id) === id);
    group = (track || (id === 'attention' && plan.attention.length)) ? id : 'cuts';
    focus = track?.asset;
    list = track?.pairs || (group === 'attention' ? plan.attention : plan.cuts);
    q('#ct-group').value = group;
    q('#ct-pair').innerHTML = list.map(p => `<option value="${p.key}">${isChecked(p) ? '✓ ' : ''}${label(p)}${p.reasons.length ? ' · ' + esc(p.reasons[0]) : ''}</option>`).join('');
    show(list.find(p => p.key === key) || list[0]);
  }

  function inspect(side, button) {
    const alert = q('#ct-alert'), s = pair[side];
    if (issues?.hasDraft()) {
      alert.textContent = '当前画面问题正在编辑，请先保存或取消草稿。';
      return;
    }
    if (button.hasAttribute('data-ct-open')) {
      const entry = { module: 'shot', project_id: projectId, episode_id: episodeId, shot_id: s.id, job_id: s.jobId };
      if (final) {
        if (s.jobId) entry.sourceMedia = s.sourceMedia;
        entry.reviewReturn = { projectId, compositionJobId: comp.job_id, compositionId: comp.id,
          origin: issues ? 'review' : 'composition', group, key: pair.key };
      } else if (s.artifactVersion && s.jobId) {
        entry.sourceMedia = { job_id:s.jobId, artifact_version:s.artifactVersion,
          artifact_index:s.mediaIndex, media_kind:s.image ? 'image' : 'video' };
      }
      if (gotoEntry(entry)) close();
      return;
    }
    if (!frames[side] || !player?.isConnected || player.src !== url || player.readyState < 1) {
      alert.textContent = '成片还未加载好，请稍后重试。';
      return;
    }
    const startMs = Math.round(frames[side].timeMs);
    if (button.hasAttribute('data-ct-issue')) {
      const names = focus?.name || pair.shared.map(a => a.name).join('、');
      const note = `跨镜核对 · ${label(pair)}${names ? ' · ' + names : ''}（第 ${s.seq} 镜）`;
      if (!issues.openAt({ startMs, note: note.slice(0, 460) + ' ' })) {
        alert.textContent = '当前版本无法标记，请检查画面问题权限、版本和加载状态。';
        return;
      }
    } else {
      player.pause();
      seekMedia(player, startMs / 1000, signal);
    }
    close();
    requestAnimationFrame(() => {
      const target = button.hasAttribute('data-ct-issue') ? host.querySelector('.ri-layer') : player;
      if (target?.isConnected) { target.focus(); target.scrollIntoView({ block: 'nearest' }); }
    });
  }

  body.onchange = e => {
    const el = e.target;
    if (el.id === 'ct-group') { bridgeFrom = null; select(el.value); }
    if (el.id === 'ct-pair') show(list.find(p => p.key === el.value));
    if (el.id === 'ct-bridge' && el.value) {
      bridgeFrom = { group, pair };
      select('cuts', el.value);
      q('#ct-pair').focus();
    }
    if (el.type === 'range') sample(el.closest('article').dataset.ctSide, el.valueAsNumber / 100);
  };
  modal.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || !active()) return;
    if (b.hasAttribute('data-ct-reload')) return load();
    if (!pair) return;
    const side = b.closest('article')?.dataset.ctSide;
    if (b.dataset.ctZoom) {
      zoom(body.dataset.zoom === side ? null : side);
    } else if (b.hasAttribute('data-ct-back')) {
      const from = bridgeFrom;
      bridgeFrom = null;
      select(from.group, from.pair.key);
      q('#ct-pair').focus();
    } else if (b.dataset.ctStep) {
      show(list[list.indexOf(pair) + Number(b.dataset.ctStep)]);
      if (b.disabled) q('[data-ct-step]:enabled')?.focus();
    } else if (b.hasAttribute('data-ct-again')) {
      sample(side, b.closest('article').querySelector('input').valueAsNumber / 100);
    } else if (side) inspect(side, b);
    else if (b.hasAttribute('data-ct-edge')) { sample('left', 1); sample('right', 0); }
    else if (b.hasAttribute('data-ct-mid')) { sample('left', .5); sample('right', .5); }
    else if (b === seen) {
      memory.pending.delete(checkKey(pair));
      checked.add(checkKey(pair));
      const i = list.indexOf(pair);
      const next = list.slice(i + 1).concat(list.slice(0, i)).find(p => !isChecked(p));
      const option = q('#ct-pair').options[i];
      option.textContent = '✓ ' + option.textContent;
      if (next) show(next);
      else { remember(); progress(); }
      q('#ct-pair').focus();
    }
  });

  async function load() {
    session?.abort();
    const { signal: reading } = session = new AbortController();
    modal.hidden = false;
    player?.pause();
    status.textContent = '读取镜头…';
    seen.disabled = true;
    redo.hidden = true;
    let film;
    body.innerHTML = '';
    try {
      if (final) {
        const d = await api.composition(comp.id, { signal: reading });
        if (reading.aborted || !active()) return;
        if (d.id !== comp.id || d.project_id !== projectId || d.episode_id !== episodeId ||
            d.job_id !== comp.job_id || d.status !== 'succeeded' || !d.artifact_url ||
            player?.src !== new URL(d.artifact_url, location.href).href ||
            (review && (review.job_id !== d.job_id || review.episode_id !== episodeId || review.project_id !== projectId))) {
          throw new Error('成片版本与当前预览不符，请刷新后重试。');
        }
        film = d;
        url = player.src;
        shots = compositionShots(d);
      } else {
        const rows = await api.shots(episodeId, { includeJobs: true, signal: reading });
        if (reading.aborted || !active()) return;
        if (rows.some(s => s.episode_id !== episodeId)) throw new Error('分镜归属已变化，请刷新。');
        shots = storyboardShots(rows);
      }
      if (shots.length < 2) throw new Error('至少需要两个镜头才能对照。');
      plan = planContinuity(shots);
      body.innerHTML = panelHtml(plan);
      memory = continuityMemory(owner, projectId, episodeId, film, shots, plan);
      checked = memory.checked;
      if (resume) select(resume.group, resume.key);
      else select(memory.group, memory.key);
      resume = null;
    } catch (e) {
      if (reading.aborted || !active()) return;
      body.innerHTML = `<p>${esc(e.message)}</p><button type="button" class="btn sm" data-ct-reload>重新读取</button>`;
      status.textContent = '当前无法对照';
    }
  }
  open.onclick = () => load();
  if (resume?.compositionJobId === comp?.job_id && resume) load();
  return dispose;
}
