import { escapeHtml as esc } from '../util.js';
import { store } from '../store.js';
import { clipSeconds } from '../cut-player.js';
import { shotReference } from './writing-shot-jobs.js';

// 阅读游标与批量勾选相互独立。只保存当前用户在当前集最后看过的镜头 ID。
let bookmark;
const code = n => String(n).padStart(2, '0');
const shotCode = seq => String(seq).padStart(3, '0');
const clock = ms => code(Math.floor(ms / 60000)) + ':' + code(Math.floor(ms / 1000) % 60)
  + '.' + String(ms % 1000).padStart(3, '0');

export function cutReader(shots) {
  const arrow = '<svg aria-hidden="true" viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 4l-6 6 6 6"/></svg>';
  return `<aside class="cs-reader" aria-label="镜头定位">
    <div class="cs-preview" aria-live="polite" aria-atomic="true"></div>
    <div class="cs-seek" data-fluid-picks>
      <button type="button" data-cs-step="-1" aria-label="定位上一镜">${arrow}</button>
      <select aria-label="跳到指定镜头" class="ctl cs-address">${shots.map(s =>
        `<option value="${s.id}">${shotCode(s.seq)} · ${esc(s.summary || '未命名')}</option>`).join('')}</select>
      <button type="button" data-cs-step="1" aria-label="定位下一镜">${arrow}</button>
    </div>
    <div class="cs-cuts" role="group" aria-label="按脚本时长定位"></div>
    <div class="cs-scale"><span></span><span>脚本时长</span><span></span></div>
  </aside>`;
}

export function bindCutReader(root, { shots, episodeId, project }, signal) {
  const reader = root.querySelector('.cs-reader');
  const list = root.querySelector('[data-shot-list]');
  if (!reader || !list || !shots.length) return;
  const user = store.user?.id;
  const rows = new Map(Array.from(list.querySelectorAll('[data-sid]'), row => [Number(row.dataset.sid), row]));
  const indices = new Map(shots.map((shot, i) => [shot.id, i]));
  const starts = [0];
  let elapsed = 0;
  for (const shot of shots) {
    elapsed += Math.max(0, Number(shot.duration) || 0);
    starts.push(Math.round(elapsed * 1000));
  }
  const preview = reader.querySelector('.cs-preview');
  const seek = reader.querySelector('.cs-address');
  const cuts = reader.querySelector('.cs-cuts');
  const scale = reader.querySelector('.cs-scale');
  const [back, next] = reader.querySelectorAll('[data-cs-step]');
  // 筛选只改变前后导航和按钮集合。时码始终按整集累计。
  let visible = shots.map((_, index) => index);
  let current = -1, page = -1;
  let step = -1;
  function show(index, jump = false) {
    const shot = shots[index];
    const row = rows.get(shot?.id);
    if (!row || row.hidden || signal?.aborted) return;
    if (index !== current) {
      rows.get(shots[current]?.id)?.classList.remove('cs-current');
      current = index;
      bookmark = { user, projectId: project.id, episodeId, id: shot.id };
      row.classList.add('cs-current');
      seek.value = String(shot.id);
      step = visible.indexOf(index);
      back.disabled = step === 0;
      next.disabled = step === visible.length - 1;
      const ref = shotReference(shot);
      const details = [shot.shot_size, shot.camera_move, clipSeconds(shot.duration * 1000)];
      preview.innerHTML = `<div class="cs-still">
        <span class="cs-mark">${shotCode(shot.seq)} · ${ref.url ? ref.label + '参考' : '未设参考帧'}</span>
        <strong>${esc(shot.summary || '未命名镜头')}</strong>
      </div>
      <div class="cs-data">
        <div class="cs-spec">${details.filter(Boolean).map(s => `<span>${esc(s)}</span>`).join('')}</div>
        <div class="cs-time">${clock(starts[index])} <span>—</span> ${clock(starts[index+1])}</div>
      </div>`;
      if (ref.url) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.decoding = 'async';
        img.alt = `第 ${shot.seq} 镜${ref.label}参考`;
        img.onerror = () => {
          if (!img.isConnected) return;
          img.remove();
          preview.querySelector('.cs-mark').textContent = '参考图暂不可用';
        };
        img.src = ref.url;
        preview.firstElementChild.prepend(img);
      }
      // 每组至多六段，避免长集生成几百个按钮。总览按脚本原始时长，不推断成片剪点。
      const first = Math.floor(step / 6) * 6;
      if (first !== page) {
        page = first;
        const slice = visible.slice(first, first + 6);
        cuts.innerHTML = slice.map(i => {
          const s = shots[i];
          const name = esc(`第 ${s.seq} 镜 · ${s.summary || '未命名'} · ${clock(starts[i])}`);
          return `<button type="button" data-cs-index="${i}" title="${name}" aria-label="${name}">${shotCode(s.seq)}</button>`;
        }).join('');
        Array.from(cuts.children).forEach((btn, j) => {
          const i = slice[j];
          btn.style.flexGrow = String(starts[i + 1] - starts[i] || 1);
        });
        scale.firstElementChild.textContent = clock(starts[slice[0]]);
        scale.lastElementChild.textContent = clock(starts[slice.at(-1)+1]);
        scale.children[1].textContent = visible.length === shots.length ? '脚本时长' : '原始时码';
      }
      for (const btn of cuts.children) btn.setAttribute('aria-current', String(Number(btn.dataset.csIndex) === index));
    }
    if (jump) row.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
  }
  list.addEventListener('shots:filter', ({ detail: ids }) => {
    if (ids.size === shots.length && visible.length === shots.length) return;
    visible = [];
    Array.from(seek.options).forEach((option, i) => {
      option.hidden = option.disabled = !ids.has(shots[i].id);
      if (!option.hidden) visible.push(i);
    });
    seek.disabled = !visible.length;
    rows.get(shots[current]?.id)?.classList.remove('cs-current');
    page = current = step = -1;
    if (!visible.length) {
      preview.replaceChildren();
      cuts.replaceChildren();
      seek.selectedIndex = -1;
      back.disabled = next.disabled = true;
      for (const child of scale.children) child.textContent = '';
      scale.children[1].textContent = '没有匹配的镜头';
      return;
    }
    show(ids.has(bookmark?.id) ? indices.get(bookmark.id) : visible[0]);
  }, {signal});
  const remembered = bookmark?.user === user && bookmark?.projectId === project.id && bookmark?.episodeId === episodeId;
  show(remembered ? indices.get(bookmark.id) ?? 0 : 0);
  reader.addEventListener('click', event => {
    const btn = event.target.closest('[data-cs-step],[data-cs-index]');
    if (btn) show(btn.dataset.csStep ? visible[step + Number(btn.dataset.csStep)] : Number(btn.dataset.csIndex), true);
  }, {signal});
  seek.addEventListener('change', () => show(indices.get(Number(seek.value)), true), {signal});
  const follow = event => {
    const row = event.target.closest('[data-sid]');
    if (row && !list.hasAttribute('data-dragging')) show(indices.get(Number(row.dataset.sid)));
  };
  list.addEventListener('shots:locate', follow, {signal});
  list.addEventListener('focusin', follow, {signal});
  list.addEventListener('click', follow, {signal});
}
