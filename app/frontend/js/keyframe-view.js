import { escapeHtml as esc } from './util.js';

const options = (count, value, offset = 1) => Array.from({ length: count }, (_, i) =>
  `<option value="${i + offset}" ${i + offset === value ? 'selected' : ''}>${i + 1}</option>`).join('');

export function designBody(shots, plan, jobs, canSubmit) {
  return `<div class="kb-layout">
    <section class="kb-side">
      <div class="kb-row"><strong>选择分镜</strong><span class="chip blue" id="kb-count"></span>
        <button type="button" id="kb-clear" class="btn xs">清空选择</button></div>
      <div class="kb-shots">${shots.map(s => `<label>
        <input type="checkbox" data-kb-shot="${s.id}" ${plan.targets.some(t => t.shot_id === s.id) ? 'checked' : ''}>
        <span>第 ${s.seq} 镜${s.first_frame_image ? ' · 已有首帧' : ''}
          <small>${esc(s.summary || s.prompt || '暂无描述')}</small></span></label>`).join('')}</div>
      <label for="kb-guide"><strong>全组统一设定</strong></label>
      <textarea id="kb-guide" rows="4" maxlength="2000" placeholder="例如，雨夜冷蓝逆光，女主穿黄雨衣，右手握铜钥匙，表盘朝外。">${esc(plan.guide)}</textarea>
      <details class="kb-details">
        <summary>查看统一提示词 <small id="kb-length"></small></summary>
        <textarea id="kb-prompt" rows="6" readonly aria-label="统一提示词"></textarea>
      </details>
      <div class="kb-row"><button type="button" class="btn sm" id="kb-copy">复制提示词</button>
        ${canSubmit ? '<button type="button" class="btn sm" id="kb-generate">保存并去生图</button>' : ''}</div>
      <small>每集保留一份设计。生图前请核对画幅和模型，跳转只预填提示词。</small>
    </section>
    <section class="kb-main">
      <div class="kb-row"><strong>图板切分</strong>
        <label>列 <select id="kb-columns">${options(4, plan.columns)}</select></label>
        <label>行 <select id="kb-rows">${options(4, plan.rows)}</select></label>
        <label>左右内缩 <input type="number" id="kb-inset" min="0" max="128" value="${plan.inset}"> px</label>
        <label>上下内缩 <input type="number" id="kb-inset-y" min="0" max="128" value="${plan.inset_y}"> px</label></div>
      <div class="kb-row">
        <input id="kb-file" type="file" hidden accept="image/png,image/jpeg,image/webp">
        <button type="button" class="btn sm" id="kb-browse">选择本地图板</button>
        ${jobs.length ? `<select id="kb-job" aria-label="本集最近的生图作业">
          <option value="">或选本集作业的首张图</option>${jobs.map(j =>
            `<option value="${j.id}">#${j.id} · ${esc(j.prompt_preview)}</option>`).join('')}</select>` : ''}
      </div>
      <small id="kb-source">静态 PNG、JPEG、WebP，限 20 MB、2400 万像素以内。</small>
      <small>按行从左到右等分，右侧和底部余数舍去。改格号可交换位置。</small>
      <div id="kb-grid"></div>
    </section>
  </div>`;
}

export function tileHtml(cell, plan, shots, hasImage) {
  const target = plan.targets.find(t => t.cell === cell);
  if (!target) return `<article class="kb-empty">格 ${cell + 1} · 留空</article>`;
  const s = shots.get(target.shot_id);
  return `<article data-kb-id="${s.id}">
    <div class="kb-row">
      <strong>第 ${s.seq} 镜</strong>
      <label>格 <select data-kb-cell="${s.id}" aria-label="第 ${s.seq} 镜格号">
        ${options(plan.columns * plan.rows, cell, 0)}</select></label>
    </div>
    ${hasImage ? `<canvas data-kb-preview="${cell}" aria-label="第 ${s.seq} 镜新首帧"></canvas><small class="kb-size"></small>` : ''}
    <div class="kb-caption">${esc(s.summary || s.prompt || '暂无描述')}</div>
    <textarea rows="2" maxlength="500" data-kb-direction="${s.id}" aria-label="第 ${s.seq} 镜设计要求"
      placeholder="首帧姿势、视线与动作衔接">${esc(target.direction)}</textarea>
    ${s.first_frame_image ? `<div class="kb-old">
      <img src="/files/${esc(encodeURI(s.first_frame_image))}?thumb=true" loading="lazy" alt="原首帧">
      ${hasImage ? `<label><input type="checkbox" data-kb-replace="${s.id}" ${target.replace ? 'checked' : ''}>替换原首帧</label>` : '已有首帧'}
    </div>` : ''}
  </article>`;
}
