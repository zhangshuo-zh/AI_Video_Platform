import { canChangeAsset } from './asset-readiness.js';
import { store } from '../store.js';
import { escapeHtml, formatMoney as fmtMoney } from '../util.js';

// 按批次记住勾选、筛选和每张图的存入位置，避免在批次之间串用。
export function candidateReviewFor(d) {
  const key = `${d.targetId}/${d.candidates?.job_id}`;
  d.candidateReviews ??= new Map();
  if (!d.candidateReviews.has(key)) {
    d.candidateReviews.set(key, {
      key, targets: new Map(), state: 'idle', marks: {}, selected: new Set(), filter: 'active', target: '', busy: false, statusText: '',
    });
  }
  return d.candidateReviews.get(key);
}


const esc = escapeHtml;
export const usableCandidate = item => item?.exists && /\.(png|jpe?g|webp)$/i.test(item.path || '');
export const candidateUrl = (job, index) => `/api/jobs/${job}/artifacts/${index}`;

export function candidateTarget(d, value) {
  return value === 'base' ? '基础参考图' : d.variants.find(v => String(v.id) === value)?.name;
}

function targetOptions(d, value) {
  const option = (id,name) => `<option value="${id}"${String(id) === value ? ' selected' : ''}>${esc(name)}</option>`;
  return option('','选择存入位置') + option('base','基础参考图')
    + d.variants.map(v => option(v.id,'形态 · ' + v.name)).join('');
}

function historyPicker(d) {
  const history = (d.imageHistory || []).filter(j => j.status === 'succeeded');
  if (d.candidates && !history.some(j => j.job_id === d.candidates.job_id)) {
    history.push({job_id:d.candidates.job_id, created_at:d.jobMeta?.created_at});
  }
  if (!history.length) return '';
  return `<label class="as-tb-item">批次 <select class="ctl sm" data-candidate-history>
    <option value="" disabled>选择批次</option>${history.map(j =>
      `<option value="${j.job_id}"${j.job_id === d.candidates?.job_id ? ' selected' : ''}>
        #${j.job_id} · ${esc(String(j.finished_at || j.created_at || '').slice(5,16))}</option>`).join('')}
  </select></label>`;
}

export function candidatesHtml(d) {
  if (!store.can('job:read')) return '<p class="bar info">查看候选需要作业读取权限。</p>';
  const cand = d.candidates;
  const items = cand?.items || [];
  const history = historyPicker(d);
  if (!items.length) {
    return `<div class="card empty">${history}<p>${cand ? '该批次没有产物。' : '选择历史批次，或在生成设置中准备图像候选。'}</p>
      <p role="status" data-candidate-status></p></div>`;
  }
  const meta = d.jobMeta;
  const canSave = d.targetId > 0 && d.baseReference && canChangeAsset(d.baseReference);
  const review = candidateReviewFor(d);
  const ready = canSave && review.state === 'ready';
  const scope = !cand.variant_id ? '基础设定' : candidateTarget(d,String(cand.variant_id)) || '原形态不可用';
  const count = state => items.filter((_,i) => review.marks[i] === state).length;
  const filters = [['active','待选及收藏',items.length-count('archived')],['favorite','仅收藏',count('favorite')],
    ['archived','已淘汰',count('archived')]];
  const header = `<div class="as-cand-toolbar">
    ${history}
    ${canSave ? `<label class="as-tb-item">筛选 <select class="ctl sm" data-candidate-filter>
      ${filters.map(([id,name,n]) => `<option value="${id}"${review.filter === id ? ' selected' : ''}>${name} · ${n}</option>`).join('')}
    </select></label>` : ''}
    <div class="as-cand-meta"><b>原目标 · ${esc(scope)}</b>
      <span>${esc(meta?.model_code || '档位未知')}${meta?.cost_micros != null ? ' · ' + esc(fmtMoney(meta.cost_micros,meta.currency)) : ''}</span>
      <button class="btn sm" type="button" data-studio-job="${cand.job_id}" title="${esc([meta?.execution_mode_label,meta?.provider_code,meta?.finished_at].filter(Boolean).join(' · '))}">作业 #${cand.job_id} ↗</button>
    </div>
    ${canSave && review.state === 'error' ? '<button class="btn sm" data-reload-candidates>重读审选</button>' : ''}
    ${ready ? `<div class="pick-actions">
      <span role="status" data-candidate-count></span>
      <button class="btn xs" data-candidate-pair>对照两张</button>
      <div class="as-tb-actions">
        ${review.filter === 'archived' ? '' : '<button class="btn xs" data-candidate-mark="favorite">收藏</button><button class="btn xs" data-candidate-mark="archived">淘汰</button>'}
        <button class="btn xs" data-candidate-mark="pending">${review.filter === 'archived' ? '恢复待选' : '取消收藏'}</button>
        <button class="btn xs ghost" data-candidate-clear>清空选择</button>
      </div>
      ${review.filter !== 'archived' ? `<div class="as-tb-import"><select class="ctl sm" data-candidate-target aria-label="批量存入位置">${targetOptions(d,review.target)}</select>
        <button class="btn sm primary" data-candidate-import>批量存入</button></div>` : ''}
    </div>` : ''}
    <p class="as-cand-status" role="status" data-candidate-status></p></div>`;
  const grid = items.map((a,i) => {
    const mark = review.marks[i];
    if (ready && ((review.filter === 'archived' && mark !== 'archived')
        || (review.filter === 'favorite' && mark !== 'favorite')
        || (review.filter === 'active' && mark === 'archived'))) return '';
    const ok = usableCandidate(a);
    const selected = review.selected.has(i);
    const url = candidateUrl(cand.job_id,i);
    const label = mark === 'favorite' ? '已收藏' : mark === 'archived' ? '已淘汰' : '';
    return `<figure class="as-cand${selected ? ' is-selected' : ''}${label ? ' is-'+mark : ''}" data-cand-card="${i}">
      <div class="as-cand-media">
        ${ok ? `<button type="button" data-preview-img="${url}" aria-label="查看候选 ${i+1} 原图">
          <img src="${url}?thumb=true" alt="候选 ${i+1}" loading="lazy" decoding="async"></button>`
          : `<span class="pick-missing">${a.exists ? '非图片产物' : '原文件已缺失'}</span>`}
        ${ok && ready && i<64 ? `<label class="as-cand-tick"><input type="checkbox" data-candidate-tick="${i}" aria-label="选择候选 ${i+1}"${selected ? ' checked' : ''}>#${i+1}</label>` : ''}
        ${label ? `<span class="as-cand-badge ${mark==='favorite' ? 'fav' : 'arch'}">${label}</span>` : ''}
      </div>
      <figcaption>
        ${ready ? `<button type="button" class="btn sm pick-jump" data-batch-jump="${i}" hidden></button>` : ''}
        <span class="pick-size">#${i+1}${a.exists ? ` · ${Math.round((a.size || 0)/1024)} KB` : ''}</span>
        ${ok && d.baseReference ? `<button class="btn xs" data-compare-candidate="${i}" data-compare-job="${cand.job_id}"
          data-compare-variant="${cand.variant_id || 0}">对照参考图</button>` : ''}
        ${ok && ready && mark !== 'archived' ? `<div class="pick-save">
          <select class="ctl sm" data-save-target="${i}" aria-label="候选 ${i+1} 存入位置">${targetOptions(d,review.targets.get(i))}</select>
          <button class="btn sm" data-confirm-img="${i}">存入</button>
        </div>` : ''}
      </figcaption></figure>`;
  }).join('');
  return `${header}<div class="as-cands">${grid || '<p class="t-dim">当前筛选没有候选，请切换筛选或批次。</p>'}</div>
    <div class="pick-foot"><span>${canSave ? '存入会追加图片，已有封面保持不变。' : d.targetId ? '当前资产只可查看。' : '先保存资产，再存图。'}</span>
      ${meta?.prompt_snapshot && store.can('job:submit') ? '<button class="btn sm" data-candidate-continue>沿用本批生成参数</button>' : ''}
    </div>`;
}
