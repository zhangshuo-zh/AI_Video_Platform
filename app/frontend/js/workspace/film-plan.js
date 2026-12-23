/** 试算只在弹窗里运行。过期响应、改过的表单或不同集都不能沿用旧摘要。 */
import { api } from '../api.js';
import { renderSummary } from '../composition-playback.js';
import { escapeHtml as esc } from '../util.js';
import { timeLabel } from '../ui/track-layout.js';

export const filmPlanControls = `<section class="film-plan">
  <header><strong>本次合成范围</strong>
    <label><input type="checkbox" data-force-full> 整片重算</label>
    <button type="button" class="btn xs" data-replan>重新核对</button></header>
  <div data-film-plan role="status"></div>
</section>`;

export function bindFilmPlan(modal, pid, draft, signal) {
  const box = modal.querySelector('[data-film-plan]');
  if (!box) return null;
  let timer, controller, snapshot;
  function clear() {
    clearTimeout(timer);
    controller?.abort();
    snapshot = null;
  }
  signal.addEventListener('abort', clear, {once:true});
  function update() {
    clear();
    if (signal.aborted || modal.hidden) return;
    const body = draft();
    if (body.cut_copy) {
      box.textContent = '复制已签版本时按下方副本差异核对，实际重算范围以完成回执为准。';
      return;
    }
    if (!body.episode_id) { box.textContent = '请选择分集'; return; }
    const key = JSON.stringify(body);
    controller = new AbortController();
    const own = controller.signal;
    box.textContent = '正在核对镜头、声音和字幕…';
    timer = setTimeout(async () => {
      try {
        const plan = await api.compositionPlan(pid, body, own);
        if (own.aborted || modal.hidden) return;
        const titles = {burn:'字幕烧进画面', package:body.sidecar_path?'选定 SRT 随工程包':'自动字幕随工程包',none:'无字幕'};
        box.innerHTML = renderSummary(plan.render,true) + `<p>${plan.shots} 镜 · ${timeLabel(plan.duration_ms)}
          · ${plan.width}×${plan.height} / ${plan.fps} fps · ${plan.audio} 条声音 · ${titles[plan.titles]}</p>
          <small>只读预估。执行时会复验源文件，无法复用时自动整片重算。</small>`;
        snapshot = {key,digest:plan.digest};
      } catch (err) {
        if (!own.aborted) box.innerHTML = `<span class="film-warning">范围待核对 · ${esc(err.message)}</span>`;
      }
    }, 160);
  }
  modal.querySelector('[data-replan]').onclick = update;
  return {clear,update, digest:body => snapshot?.key === JSON.stringify(body) ? snapshot.digest : null};
}
