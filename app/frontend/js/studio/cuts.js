import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { shelf } from './memory.js';

// 以现版的真实相邻关系遍历一次，同时覆盖删镜后产生的新邻接和叠化全段。
export function changedWindows(blocks, diff, original) {
  const changed = new Set(diff.shots.map(r => r.shot_id));
  const prior = new Set(original.slice(1).map((s,i) => original[i].shot_id + '/' + s.shot_id));
  const ranges = [];
  for (let i = 0; i < blocks.length; i++) {
    const {shot,start,end} = blocks[i], left = blocks[i-1];
    const id = shot.shot_id;
    if (left) {
      const key = left.shot.shot_id + '/' + id;
      if (changed.has(left.shot.shot_id) || changed.has(id) || !prior.has(key)) {
        ranges.push({key, label:left.shot.seq+' → '+shot.seq,
          start:Math.max(left.start,start - 850),end:Math.min(end,Math.max(start,left.end) + 850)});
      }
    }
    if (changed.has(id)) ranges.push({key:'s'+id,label:'第 '+shot.seq+' 镜',start,end});
  }
  return ranges;
}

export function cutChecks(host, d, blocks, video, play, signal) {
  const uid = store.user.id;
  const valid = () => !signal.aborted && host.isConnected && uid === store.user?.id && store.currentId === d.project_id;
  const options = new Map();
  const sourceId = d.timeline.rework?.source_id || d.params?.cut_copy?.base_id;
  if (sourceId && sourceId !== d.id) options.set(sourceId,'原始版');
  const page = host.closest('.view') || document;
  for (const row of page.querySelectorAll('tr[data-cut-episode]')) {
    const v = Number(row.dataset.cutVersion), id = Number(row.dataset.cutId);
    if (Number(row.dataset.cutEpisode) === d.episode_id && v < d.version && id !== d.id)
      options.set(id, (sourceId === id ? '原始版 · ' : '')+'V'+v);
  }
  if (!options.size) { host.textContent = '暂无可对照的同集历史版本。'; return; }
  host.innerHTML = `<div class="r4-controls"><label>对照起点 <select>${[...options].map(([id,t]) =>
    `<option value="${id}">${t}</option>`).join('')}</select></label>
    <button class="btn sm" data-diff>列出变化镜头与切点</button><span class="hint">→ 本版 V${d.version} · 只影响私人进度</span></div><div data-windows></div>`;
  const select = host.querySelector('select'), out = host.querySelector('[data-windows]');
  let epoch = 0, dispose;
  function reset() {
    ++epoch;
    dispose?.();
    dispose = null;
    out.replaceChildren();
  }
  signal.addEventListener('abort',reset,{once:true});
  select.onchange = reset;
  host.querySelector('[data-diff]').onclick = async () => {
    reset();
    const id = Number(select.value), sequence = epoch;
    out.textContent = '读取两版快照…';
    try {
      const [base,diff] = await Promise.all([api.composition(id,{signal}),api.compareComposition(id,{other_id:d.id},{signal})]);
      if (epoch !== sequence || !valid()) return;
      if (base.id !== id || base.status !== 'succeeded' || base.episode_id !== d.episode_id ||
          base.project_id !== d.project_id || base.version !== diff.version || !base.timeline?.shots?.length ||
          diff.blocking?.length) throw new Error('历史版不可对照，请选择本集其他成功版本。');
      const ranges = changedWindows(blocks,diff,base.timeline.shots);
      const fields = [diff.audio_changed && '音轨',diff.subtitles_changed && '字幕',diff.mix_changed && '混音',diff.output_changed && '输出参数'].filter(Boolean);
      const removed = diff.shots.filter(r => !r.after).map(r => r.before.seq);
      const extra = fields.length ? ' · 另须核对'+fields.join('、') : '';
      out.innerHTML = `<p>${diff.shots.length} 镜变化 · ${ranges.filter(r => r.key.includes('/')).length} 处切点${extra}
        ${removed.length ? ' · 已删原镜 '+removed.join('、') : ''}</p>`;
      if (!ranges.length) return;
      const box = shelf('diff',[uid,d.project_id,d.episode_id,id,base.sha256,d.id,d.sha256],{limit:30});
      const stable = !!base.sha256 && !!d.sha256;
      const old = stable ? box.read() : null;
      const checked = new Set(Array.isArray(old?.checked) ? old.checked : []);
      let index = Math.max(0,ranges.findIndex(r => !checked.has(r.key)));
      let chain = false, playing = null;
      out.insertAdjacentHTML('beforeend',`<div class="r4-controls"><select aria-label="变化复核顺序" data-walk></select>
        <button class="btn sm" data-single>播放这段</button><button class="btn sm" data-all>从此处连播</button>
        <button class="btn sm" data-done></button><output role="status"></output></div>
        <small>播放不会自动确认，复核进度独立于跨镜检查和问题销项。</small>`);
      const q = s => out.querySelector(s), walk = q('[data-walk]'), all = q('[data-all]');
      function update() {
        walk.innerHTML = ranges.map((r,i) => `<option value="${i}">${checked.has(r.key) ? '✓ ' : ''}${esc(r.label)}</option>`).join('');
        walk.selectedIndex = index;
        q('[data-done]').textContent = checked.has(ranges[index].key) ? '重新复核' : '我已复核，下一段';
        const good = stable && box.write({checked:[...checked]});
        q('output').value = ranges.filter(r => checked.has(r.key)).length + ' / ' + ranges.length + (good ? ' · 本机 7 天' : ' · 本次');
        all.textContent = chain ? '停止连播' : '从此处连播';
      }
      function stop(pause) {
        chain = false;
        const prior = playing;
        playing = null;
        prior?.cancel?.();
        if (prior && pause) video.pause();
        all.textContent = '从此处连播';
      }
      const detail = host.closest('.r4-film');
      function start() {
        const r = ranges[index];
        if (!valid() || video.error || !(r.end > r.start)) { stop(true); return; }
        const segment = playing = { started:false };
        segment.cancel = play(r.start,r.end, completed => {
          if (playing !== segment) return;
          playing = null;
          if (!completed || !chain || !valid() || index+1 >= ranges.length ||
              document.hidden || !document.hasFocus() || detail?.open === false) return stop(false);
          index++;
          start();
        });
        update();
      }
      const events = new AbortController();
      const opts = {signal:events.signal};
      video.addEventListener('playing', () => {
        if (playing && !video.seeking) playing.started = true;
      },opts);
      video.addEventListener('seeking', () => {
        if (playing?.started) stop(false);
      },opts);
      video.addEventListener('error',() => stop(false),opts);
      document.addEventListener('visibilitychange',() => { if (document.hidden) stop(true); },opts);
      window.addEventListener('blur',() => stop(true),opts);
      detail?.addEventListener('toggle',() => { if (!detail.open) stop(true); },opts);
      dispose = () => { events.abort(); stop(true); };
      walk.onchange = () => { stop(true); index = walk.selectedIndex; update(); };
      // 长时间线下方的复核按钮可在画面完全滚走后点击。只在主动点播时带回画面。
      function begin(continuous) {
        const rect = video.getBoundingClientRect();
        if (rect.top < 56 || rect.bottom > window.innerHeight) {
          video.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
        }
        chain = continuous;
        start();
      }
      q('[data-single]').onclick = () => begin(false);
      all.onclick = () => {
        if (chain) return stop(true);
        begin(true);
      };
      q('[data-done]').onclick = () => {
        stop(true);
        const {key} = ranges[index];
        if (!checked.delete(key)) {
          checked.add(key);
          const next = ranges.findIndex((r,i) => i>index && !checked.has(r.key));
          const first = ranges.findIndex(r => !checked.has(r.key));
          if (first !== -1) index = next < 0 ? first : next;
        }
        update();
      };
      update();
    } catch (error) {
      if (valid() && sequence === epoch) out.textContent = error.message || '版本读取失败，请重新对照。';
    }
  };
}
