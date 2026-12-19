import { escapeHtml } from './util.js';

const names = { prop: '道具', outfit: '衣料', identity: '面部匹配', camera: '固定机位', av_sync: '原声口型' };
const states = { risk: '建议回放', unclear: '证据不足', clear: '未见异常', na: '跳过' };
const esc = x => escapeHtml(String(x ?? ''));
const seconds = x => (x / 1000).toFixed(2);

export function detailHtml(detail, editable) {
  const items = Object.entries(detail?.checks ?? {});
  return `${items.length ? '<h4>局部与动作细查</h4>' : ''}
    ${items.map(([code, r]) => `<div data-detail-code="${esc(code)}" data-qc-state="${esc(r.state)}">
      <strong>${esc(names[code])}<span>${esc(states[r.state])}</span></strong>
      <div>${esc(r.evidence)}
        ${code === 'av_sync' && r.end_ms > r.start_ms ?
          `<button type="button" class="btn xs" data-detail-listen>听看 ${seconds(r.start_ms)}–${seconds(r.end_ms)} 秒</button>` : ''}
      </div></div>`).join('')}
    ${detail?.note ? `<p>${esc(detail.note)}</p>` : ''}
    ${detail?.samples ? `<p class="hint">画面细查 ${seconds(detail.start_ms)}–${seconds(detail.end_ms)} 秒 · 每秒 8 次。特征变化需排除遮挡、转身和光效。</p>` : ''}
    ${editable ? `<details class="sd-detail-edit"><summary>框选衣料、道具或检查对白</summary>
      <p class="hint">暂停在清晰的一帧，取帧后拖框。每类各留一个区域，尽量避开返工段。随下方检查保存，最多查剪入后 12 秒。</p>
      <label>原声对白 <select data-detail-dialogue aria-label="原声对白口型检查">
        <option value="">按分镜判断</option>
        <option value="1" ${detail?.dialogue === true ? 'selected' : ''}>检查单人对白</option>
        <option value="0" ${detail?.dialogue === false ? 'selected' : ''}>跳过口型</option></select></label>
      <div class="actions"><select data-detail-kind aria-label="跟踪目标"><option value="prop">道具</option>
        <option value="outfit">衣料</option></select>
        <button type="button" class="btn xs" data-detail-grab>取当前帧</button>
        <button type="button" class="btn xs" data-detail-clear>清除此类选框</button></div>
      <canvas data-detail-canvas hidden aria-label="在本帧拖动框选局部"></canvas>
      <p class="hint" role="status" data-detail-boxes></p>
    </details>` : ''}`;
}

export function bindDetail(panel, video, detail, signal, select) {
  const get = name => panel.querySelector(`[data-detail-${name}]`);
  get('listen')?.addEventListener('click', () => {
    const r = detail.checks.av_sync;
    select({ start: r.start_ms / 1000, end: r.end_ms / 1000 }, false);
  }, { signal });
  const canvas = get('canvas');
  if (!canvas) return () => ({});
  const boxes = new Map((detail?.regions || []).map(r => [r.kind, r]));
  const ctx = canvas.getContext('2d');
  const kind = get('kind');
  const still = document.createElement('canvas');
  let drag = null, at = null;
  function redraw(rect) {
    if (at === null) return;
    const { width, height } = canvas;
    ctx.drawImage(still, 0, 0);
    for (const r of [...boxes.values(), rect]) {
      if (!r || at !== r.at_ms) continue;
      ctx.strokeStyle = r.kind === 'outfit' ? '#ffe388' : '#43ffe3';
      ctx.lineWidth = 4;
      ctx.strokeRect(r.x * width, r.y * height, r.width * width, r.height * height);
    }
  }
  function summary(note) {
    const marks = [...boxes.values()].map(b => `${names[b.kind]} ${seconds(b.at_ms)} 秒`);
    get('boxes').textContent = [note, marks.join(' · ') || '暂无选框'].filter(Boolean).join('　');
    redraw();
  }
  summary('');
  get('grab').addEventListener('click', () => {
    if (!video?.videoWidth || video.readyState < 2 || video.seeking) return summary('请先播放并暂停在要检查的画面。');
    video.pause();
    drag = null;
    canvas.width = still.width = Math.round(960 * video.videoWidth / Math.max(video.videoWidth, video.videoHeight));
    canvas.height = still.height = Math.round(960 * video.videoHeight / Math.max(video.videoWidth, video.videoHeight));
    still.getContext('2d').drawImage(video, 0, 0, still.width, still.height);
    at = Math.floor(video.currentTime * 1000);
    canvas.hidden = false;
    summary(`已取 ${seconds(at)} 秒，请拖框。`);
  }, { signal });
  get('clear').addEventListener('click', () => {
    boxes.delete(kind.value);
    summary('检查后生效。');
  }, { signal });
  function point(e) {
    const r = canvas.getBoundingClientRect();
    const unit = x => Math.min(1, Math.max(x, 0));
    return { x: unit((e.clientX - r.left) / r.width), y: unit((e.clientY - r.top) / r.height) };
  }
  function box(e) {
    const p = point(e);
    return { kind: kind.value, at_ms: at, x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y),
      width: Math.abs(drag.x - p.x), height: Math.abs(drag.y - p.y) };
  }
  canvas.addEventListener('pointerdown', e => {
    if (!e.isPrimary || e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    drag = { ...point(e), id: e.pointerId };
  }, { signal });
  canvas.addEventListener('pointermove', e => {
    if (drag?.id === e.pointerId) redraw(box(e));
  }, { signal });
  canvas.addEventListener('pointerup', e => {
    if (drag?.id !== e.pointerId) return;
    const rect = box(e);
    drag = null;
    if (Math.min(rect.width * canvas.width, rect.height * canvas.height) < 21) return summary('选框过小，请重新拖框。');
    boxes.set(rect.kind, rect);
    summary('请点击下方检查。');
  }, { signal });
  canvas.addEventListener('lostpointercapture', () => { drag = null; redraw(); }, { signal });
  return () => {
    const choice = get('dialogue').value;
    return { regions: [...boxes.values()], dialogue: choice === '' ? null : choice === '1' };
  };
}
