/** 分镜页和生产工作台共用。读取按弹窗取消，未确认前图片只在浏览器里预览。 */
import { api } from './api.js';
import { store } from './store.js';
import { gotoEntry } from './goto.js';
import { bindModalDismiss, confirmDanger } from './util.js';
import { readGuide, saveGuide, writeBoard, boardJobs, boardFromJob } from './keyframe-api.js';
import { initialPlan, boardPrompt, previewTile } from './keyframe-plan.js';
import { designBody, tileHtml } from './keyframe-view.js';

export function openKeyframeBoard(root, { episodeId, signal, shotIds = [] } = {}) {
  if (!episodeId || !store.can('doc:read') || !store.can('doc:write') || signal?.aborted
      || !root.isConnected || document.querySelector('.kb-dialog')) return;
  const projectId = store.currentId;
  const controller = new AbortController();
  const modal = document.createElement('div');
  modal.className = 'modal kb-dialog';
  modal.hidden = true;
  modal.innerHTML = `<div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="kb-title">
    <div class="modal-head neutral"><strong id="kb-title">统一关键帧 · 第 ${store.episodes.find(e => e.id === episodeId)?.seq ?? '—'} 集</strong>
      <button type="button" class="btn sm" id="kb-close">关闭</button></div>
    <div class="modal-body">正在读取本集设计…</div>
    <div class="kb-foot">
      <span id="kb-status" role="status" aria-live="polite"></span>
      <button class="btn sm" type="button" id="kb-save" disabled>保存设计</button>
      <button class="btn sm primary" type="button" id="kb-apply" disabled>写入首帧</button>
    </div>
  </div>`;
  const host = root.closest('.view') || root;
  host.querySelectorAll('video').forEach(v => v.pause());
  host.append(modal);
  const q = sel => modal.querySelector(sel);
  const body = q('.modal-body'), status = q('#kb-status');
  let busy = false, dirty = false, image, file, plan, shots, assets, jobs, gridError;
  const active = () => !controller.signal.aborted && modal.isConnected && store.currentId === projectId;
  function report(text, error = false) {
    status.textContent = text;
    status.classList.toggle('kb-error', error);
  }
  function close() {
    controller.abort();
    signal?.removeEventListener('abort', close);
    modal.hidden = true;
    modal.remove();
  }
  async function dismiss() {
    if (busy) return;
    if (dirty && !await confirmDanger({ title: '放弃未保存的设计？',
      body: '关闭后会丢失这次改动。可先保存设计，下次重新选择图板。', okText: '放弃改动' })) return;
    close();
  }
  function refresh() {
    const count = plan.targets.length;
    q('#kb-count').textContent = `${count} / ${plan.columns * plan.rows}`;
    q('#kb-prompt').value = boardPrompt(plan, shots, assets);
    const length = q('#kb-prompt').value.length;
    q('#kb-length').textContent = `${length} / 8000`;
    const blocked = !count || !!gridError;
    const protectedShot = plan.targets.some(t => shots.get(t.shot_id).first_frame_image && !t.replace);
    q('#kb-copy').disabled = blocked;
    if (q('#kb-generate')) q('#kb-generate').disabled = blocked || length > 8000;
    q('#kb-save').disabled = busy || blocked;
    q('#kb-apply').disabled = busy || blocked || !image || protectedShot;
    q('#kb-apply').textContent = count ? `确认写入 ${count} 镜首帧` : '写入首帧';
    if (busy) return;
    if (gridError) report(gridError, true);
    else if (!count) report('请选择本集镜头，最多 16 镜。');
    else if (image && protectedShot) report('请逐镜确认替换原首帧，或取消勾选已有首帧的镜头。');
    else if (image) report('请核对每格与镜号，确认后保存设计和首帧，保留尾帧。');
    else if (length > 8000) report('提示词超过 8000 字，请精简后再去生图。', true);
    else report(dirty ? '设计尚未保存。' : '选择图板后可逐镜预览，写入前不会改变镜头。');
  }
  function grid() {
    const count = plan.columns * plan.rows;
    const area = q('#kb-grid');
    area.className = `kb-cols-${plan.columns}`;
    area.replaceChildren();
    gridError = '';
    if ([q('#kb-inset'), q('#kb-inset-y')].some(el => !el.value || !el.checkValidity())) gridError = '内缩为 0 至 128 的整数。';
    else if (plan.targets.some(t => t.cell >= count)) gridError = '现有格号超出网格，请增大行列或先移走末格的镜头。';
    if (!gridError) {
      area.innerHTML = Array.from({ length: count }, (_, i) => tileHtml(i, plan, shots, !!image)).join('');
      for (const canvas of area.querySelectorAll('canvas')) {
        const size = previewTile(canvas, image, plan, Number(canvas.dataset.kbPreview));
        if (!size) gridError = '裁切后每格至少需要 32 × 32 像素，请减少内缩或调整网格。';
        canvas.nextElementSibling.textContent = size || '尺寸太小';
      }
    }
    refresh();
  }
  function resetConsent() {
    for (const t of plan.targets) t.replace = false;
  }
  async function execute(task, message) {
    if (!active() || busy) return;
    busy = body.inert = true;
    q('#kb-save').disabled = q('#kb-apply').disabled = q('#kb-close').disabled = true;
    report(message);
    let error;
    try {
      await task();
    } catch (err) {
      error = err.outcomeUnknown ? '未收到写入结果，请关闭后重新打开核对。' : err.message;
    } finally {
      busy = body.inert = false;
      if (active()) {
        q('#kb-close').disabled = false;
        const feedback = status.textContent;
        refresh();
        if (error) report(error, true);
        else if (feedback !== message && !gridError) report(feedback);
      }
    }
  }
  function preview(source, label) {
    execute(async () => {
      file = image = null;
      q('#kb-source').textContent = '请选择图板';
      resetConsent();
      grid();
      const blob = await source();
      if (!active()) return;
      if (!blob.size || blob.size > 20 * 1024 ** 2) throw new Error('请使用不超过 20 MB 的静态图板。');
      const frame = new Image();
      frame.src = URL.createObjectURL(blob);
      try {
        await frame.decode();
      } catch {
        throw new Error('无法解码图板，请检查图片格式。');
      } finally {
        URL.revokeObjectURL(frame.src);
      }
      if (!active()) return;
      if (frame.naturalWidth * frame.naturalHeight > 24000000
          || Math.max(frame.naturalWidth, frame.naturalHeight) > 16384) {
        throw new Error('图板不得超过 2400 万像素，最长边 16384 像素。');
      }
      file = blob;
      image = frame;
      q('#kb-source').textContent = `${label} · ${image.naturalWidth} × ${image.naturalHeight} · 仅本地预览`;
      grid();
    }, '正在读取图板…');
  }
  function change(event) {
    const el = event.target;
    if (el.id === 'kb-file') {
      const blob = el.files?.[0];
      if (!blob) return;
      el.value = '';
      if (q('#kb-job')) q('#kb-job').value = '';
      return preview(() => blob, blob.name);
    }
    if (el.id === 'kb-job') {
      const id = Number(el.value);
      if (jobs.some(j => j.id === id)) preview(() => boardFromJob(id, controller.signal), `作业 #${id}`);
      return;
    }
    if (el.dataset.kbReplace) {
      plan.targets.find(t => t.shot_id === Number(el.dataset.kbReplace)).replace = el.checked;
      return refresh();
    }
    if (el.dataset.kbShot) {
      const id = Number(el.dataset.kbShot);
      const s = shots.get(id);
      if (el.checked) {
        const cell = Array.from({ length: plan.columns * plan.rows }, (_, i) => i)
          .find(i => !plan.targets.some(t => t.cell === i));
        if (cell == null) {
          el.checked = false;
          report('网格已满，请先增加行列或取消勾选其他镜头。', true);
          return;
        }
        plan.targets.push({ shot_id: id, seq: s.seq, expected_revision: s.revision,
          cell, direction: '', replace: false });
      } else plan.targets = plan.targets.filter(t => t.shot_id !== id);
    } else if (el.dataset.kbCell) {
      const target = plan.targets.find(t => t.shot_id === Number(el.dataset.kbCell));
      const other = plan.targets.find(t => t.cell === Number(el.value));
      if (other) other.cell = target.cell;
      target.cell = Number(el.value);
      resetConsent();
    } else if (el.id === 'kb-rows' || el.id === 'kb-columns') {
      plan[el.id.slice(3)] = Number(el.value);
      resetConsent();
    } else return;
    dirty = true;
    grid();
    if (el.dataset.kbCell) q(`[data-kb-cell="${el.dataset.kbCell}"]`)?.focus();
  }
  function input(event) {
    const el = event.target;
    if (el.id === 'kb-guide') plan.guide = el.value;
    else if (el.dataset.kbDirection) plan.targets.find(t => t.shot_id === Number(el.dataset.kbDirection)).direction = el.value;
    else if (el.id === 'kb-inset' || el.id === 'kb-inset-y') {
      plan[el.id === 'kb-inset' ? 'inset' : 'inset_y'] = Number(el.value);
      resetConsent();
      dirty = true;
      return grid();
    } else return;
    dirty = true;
    refresh();
  }
  function save(generate) {
    execute(async () => {
      const saved = await saveGuide(episodeId, plan, controller.signal);
      if (!active()) return;
      plan.version = saved.version;
      dirty = false;
      report(`已保存设计 · 版本 ${saved.version}。原图需在写入时重新选择。`);
      if (generate && gotoEntry({ module: 'generate', jobPrefill: { projectId, episodeId,
        capability: 'image', prompt: q('#kb-prompt').value } })) close();
    }, '正在保存设计…');
  }
  function apply() {
    execute(async () => {
      const result = await writeBoard(episodeId, plan, image, file, controller.signal);
      if (!active()) return;
      close();
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `已写入 ${result.frames.length} 镜首帧，生成视频时将自动沿用。` } }));
      window.dispatchEvent(new CustomEvent('app:refresh'));
    }, '正在逐镜核对并写入首帧…');
  }
  async function load() {
    const opts = { signal: controller.signal };
    try {
      const [list, saved, refs, recent] = await Promise.all([
        api.shots(episodeId, opts), readGuide(episodeId, controller.signal),
        store.can('asset:read') ? api.assets(projectId, null, 'all', opts) : [],
        store.can('job:read') ? boardJobs(projectId, episodeId, controller.signal).catch(() => null) : [],
      ]);
      if (!active()) return;
      if (!list.length) {
        body.textContent = '本集还没有分镜，请先在创作中心添加镜头。';
        return;
      }
      shots = new Map(list.map(s => [s.id, s]));
      assets = new Map(refs.map(a => [a.id, a]));
      jobs = recent || [];
      const initial = initialPlan(list, saved, shotIds);
      plan = initial.plan;
      body.innerHTML = designBody(list, plan, jobs, store.can('job:submit'));
      body.addEventListener('input', input);
      body.addEventListener('change', change);
      q('#kb-browse').onclick = () => q('#kb-file').click();
      q('#kb-clear').onclick = () => {
        body.querySelectorAll('[data-kb-shot]').forEach(el => { el.checked = false; });
        plan.targets = [];
        dirty = true;
        grid();
      };
      q('#kb-copy').onclick = async () => {
        try {
          await navigator.clipboard.writeText(q('#kb-prompt').value);
          if (active()) report('已复制统一提示词。');
        } catch {
          if (!active()) return;
          q('.kb-details').open = true;
          q('#kb-prompt').select();
          report('请手动复制已选中的提示词。');
        }
      };
      q('#kb-save').onclick = () => save(false);
      if (q('#kb-generate')) q('#kb-generate').onclick = () => save(true);
      q('#kb-apply').onclick = apply;
      grid();
      if (shotIds.length > 16) report('每次最多 16 镜，已按镜号选中前 16 镜。', true);
      else if (initial.stale) report('与已保存的镜头范围或版本不同，请核对格号和画面后再保存。', true);
      else if (!recent) report('暂时无法读取本集生图作业，仍可选择本地图板。', true);
    } catch (err) {
      if (active()) body.textContent = `读取设计失败，关闭后可重试。${err.message}`;
    }
  }
  q('#kb-close').onclick = dismiss;
  bindModalDismiss(modal, dismiss);
  signal?.addEventListener('abort', close, { once: true });
  modal.hidden = false;
  load();
}
