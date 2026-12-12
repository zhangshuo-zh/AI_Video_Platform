import { store } from '../store.js';
import { escapeHtml, formatMoney as fmtMoney } from '../util.js';

/**
 * 候选网格。抽出来是因为轮询只该重画这一格：
 * 整页重绘会把人正在敲的提示词框连光标一起换掉（纪律 5）。
 * 绑事件也一起抽到 `bindCandidates`，两处共用同一份，不会出现"渲染改了、绑定没改"。
 */
export function candidateReviewFor(d) {
  const key = `${d.targetId}/${d.candidates?.job_id}`;
  d.candidateReviews ??= new Map();
  if (!d.candidateReviews.has(key)) {
    d.candidateReviews.set(key, {
      key, state: 'idle', marks: {}, selected: new Set(), filter: 'active', target: '', busy: false, statusText: '',
    });
  }
  d.candidateReview = d.candidateReviews.get(key);
  return d.candidateReview;
}

export function candidatesHtml(d) {
  const cand = d.candidates;
  const history = (d.imageHistory || []).filter((job) => job.status === 'succeeded');
  const historyPicker = history.length ? `<label class="as-tb-item">批次 <select class="ctl xs" data-candidate-history>
    <option value="">选择批次</option>${history.map((job) =>
      `<option value="${job.job_id}"${job.job_id === cand?.job_id ? ' selected' : ''}>
        #${job.job_id} · ${escapeHtml(String(job.finished_at || job.created_at || '').slice(5, 16))}</option>`).join('')}
    </select></label>` : '';
  if (!cand) {
    return `<div class="as-cand-toolbar">${historyPicker}</div>`
      + '<p class="t-desc">选择历史批次，或生成新的图像候选。</p>';
  }
  const items = cand.items || [];
  if (!items.length) {
    return `<div class="as-cand-toolbar">${historyPicker}</div>`
      + '<p class="t-desc">该批次产物清单为空，可切换其他批次或重新生成。</p>';
  }
  const meta = d.jobMeta || {};
  const head = `<p class="t-dim as-cand-meta">作业 #${cand.job_id}｜${escapeHtml(
    `${meta.execution_mode_label || ''} ${meta.provider_code || ''}/${meta.model_code || ''}`.trim())
    || '档位未知'}｜完成 ${escapeHtml(meta.finished_at || '—')}`
    + `${meta.cost_micros ? `｜成本 ${fmtMoney(meta.cost_micros, meta.currency)}` : ''}`
    + `｜<a href="#generate/0" class="plain">去生成中心</a></p>`;
  const canSave = d.targetId > 0 && store.can('asset:write')
    && (d.baseReference?.project_id != null || store.isManager);
  const review = candidateReviewFor(d);
  const groupOptions = `<option value="">存进哪儿…</option><option value="base">基础参考图</option>
    ${d.variants.map((v) => `<option value="${v.id}">形态 · ${escapeHtml(v.name)}</option>`).join('')}`;
  const selectedSize = review.selected.size;
  const targetLabel = review.target === 'base' ? '基础参考图'
    : (d.variants.find((v) => String(v.id) === String(review.target))?.name || '');
  const controls = `<div class="as-cand-toolbar${selectedSize ? ' has-selection' : ''}">
    ${historyPicker}
    ${canSave ? `
      <label class="as-tb-item">筛选 <select class="ctl xs" data-candidate-filter>
        ${[['active', '待选及收藏'], ['favorite', '仅收藏'], ['archived', '已淘汰']]
          .map(([k, label]) => `<option value="${k}"${review.filter === k ? ' selected' : ''}>${label}</option>`).join('')}
      </select></label>
      ${review.state === 'error' ? '<button class="btn xs" data-reload-candidates>重读审选</button>' : ''}
      ${review.state === 'loading' ? '<span class="t-dim" role="status">读取审选…</span>' : ''}
      ${review.state === 'ready' ? `
        <span class="chip ${selectedSize ? 'blue' : 'plain'}" data-candidate-count>已选 ${selectedSize} 张</span>
        <span class="t-dim as-cand-scope" data-candidate-scope>${selectedSize ? `范围：#${cand.job_id}` : ''}</span>
        <div class="as-tb-actions">
          <button class="btn xs" data-candidate-mark="favorite">收藏</button>
          <button class="btn xs" data-candidate-mark="archived">淘汰</button>
          <button class="btn xs" data-candidate-mark="pending">恢复</button>
        </div>
        <div class="as-tb-import">
          <select class="ctl xs" data-candidate-target aria-label="批量存入位置">${groupOptions}</select>
          <button class="btn xs primary" data-candidate-import>${selectedSize && targetLabel ? `存入 ${selectedSize} 张到${escapeHtml(targetLabel)}` : '批量存入'}</button>
        </div>` : ''}
    ` : ''}
  </div>`;
  const statusLine = `<p class="as-cand-status t-dim" role="status" data-candidate-status>${escapeHtml(review.statusText || '')}</p>`;
  const grid = items.map((a, i) => {
    const mark = review.marks[i];
    if ((review.filter === 'archived' && mark !== 'archived')
        || (review.filter === 'favorite' && mark !== 'favorite')
        || (review.filter === 'active' && mark === 'archived')) return '';
    const image = a.exists && /\.(png|jpe?g|webp)$/i.test(a.path || '');
    const isSel = review.selected.has(i);
    const cls = ['as-cand', isSel && 'is-selected', mark === 'favorite' && 'is-favorite', mark === 'archived' && 'is-archived']
      .filter(Boolean).join(' ');
    return `
      <figure class="${cls}" data-cand-card="${i}">
        <div class="as-cand-media">
          <img src="${escapeHtml(`/api/jobs/${cand.job_id}/artifacts/${i}?thumb=true`)}" alt="候选 ${i + 1}"
               loading="lazy" data-preview-img="${escapeHtml(`/api/jobs/${cand.job_id}/artifacts/${i}`)}"
               ${a.exists ? '' : 'style="opacity:.35"'}>
          ${mark === 'favorite' ? '<span class="as-cand-badge fav">★ 已收藏</span>'
            : mark === 'archived' ? '<span class="as-cand-badge arch">已淘汰</span>' : ''}
        </div>
        <figcaption>
          ${image && canSave && review.state === 'ready' && i < 64
            ? `<label class="as-cand-tick"><input type="checkbox" data-candidate-tick="${i}" ${isSel ? 'checked' : ''}> 选中</label>` : ''}
          ${image && d.jobMeta?.prompt_snapshot
            ? `<button class="btn xs" data-candidate-continue="${i}">沿用生成参数</button>` : ''}
          ${a.exists && canSave ? `<button class="btn xs" data-compare-candidate="${i}"
            data-compare-job="${cand.job_id}" data-compare-variant="${cand.variant_id || 0}">对比已存参考图</button>` : ''}
          <span class="t-dim">#${i + 1}${a.exists ? ` · ${Math.round((a.size || 0) / 1024)}KB`
            : ' · 文件不在'}</span>
          ${a.exists && canSave && mark !== 'archived' ? `
            <select class="ctl xs" data-save-target="${i}">
              <option value="">存进哪儿…</option>
              <option value="base">人物／场景基础参考图（追加为最后一张）</option>
              ${d.variants.map((v) => `<option value="${v.id}">形态：${escapeHtml(v.name)}</option>`).join('')}
            </select>
            <button class="btn xs" data-confirm-img="${i}">存入</button>` : ''}
        </figcaption>
      </figure>`;
  }).join('');
  const note = canSave ? ''
    : '<p class="t-desc">还没保存成资产，先保存基本信息后再存图。</p>';
  return `${controls}${statusLine}${head}${note}
    <div class="as-cands">${grid || '<p class="t-dim">当前筛选下没有候选，可切换筛选或更换批次。</p>'}</div>
    <p class="t-dim">存进去是「追加」，已有参考图与封面不变。</p>`;
}
