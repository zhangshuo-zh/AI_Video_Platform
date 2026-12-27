/** 核对、试点确认和经典直接应用共用同一份镜头快照、增量与校验。 */
import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { patchShot } from '../shot-edit.js';
import { fieldError } from '../ui/form-feedback.js';
import { store } from '../store.js';
import { gotoEntry } from '../goto.js';
import { publicStatus } from '../validation.js';
import { bindModalDismiss, confirmDanger, escapeHtml as esc, mergeShotSpecsToPrompt, openModal } from '../util.js';

const labels = { style: '批量设风格', asset: '批量追加资产', prompt: '批量并入提示词' };

function changeFor(kind, shot, { style, asset }) {
  if (kind === 'style') {
    if ([...style].length > 60) return { error: '风格超过 60 字' };
    return shot.style === style ? { skip: '风格未改变' }
      : { fields: { style }, note: (shot.style || '未设风格') + ' → ' + style };
  }
  if (kind === 'asset') {
    const ids = shot.asset_ids || [];
    return ids.includes(asset.id) ? { skip: '已经绑定' }
      : { fields: { asset_ids: [...ids, asset.id] }, note: '追加绑定 · ' + asset.name };
  }
  const current = (shot.prompt || '').trim();
  const merged = mergeShotSpecsToPrompt(current, shot);
  if (merged === current) return { skip: '提示词无新增内容' };
  // 服务端按 Unicode 码点计数，不能按 UTF-16 长度误拦 emoji，也不截断原文。
  const length = [...merged].length;
  const note = merged.slice(current.length).replace(/^；/, '');
  if (length > 2000) return { note, error: `并入后 ${length} 字，超出 ${length - 2000} 字，请先编辑缩短` };
  return { fields: { prompt: merged }, note };
}

function batchPreview(kind, plan, scope, returnFocus) {
  const count = plan.filter(p => p.fields).length;
  const invalid = plan.filter(p => p.error).length;
  return confirmDanger({
    scope, returnFocus, title: labels[kind] + ' · 核对范围', danger: false,
    okText: count ? '应用到 ' + count + ' 镜' : '知道了',
    body: `<p>选中 ${plan.length} 镜，更新 ${count} 镜，跳过 ${plan.length - count - invalid} 镜${invalid ? `，需修改 ${invalid} 镜` : ''}。</p>
      <ol class="prep-impact" data-shot-plan>${plan.map(({ shot, note, skip, error }) => `
        <li>第 ${shot.seq} 镜 · ${esc(shot.summary)}
          <strong>${esc(error || (skip ? '跳过 · ' + skip : kind === 'prompt' ? '新增 · ' + note : note))}</strong>
        </li>`).join('')}</ol>`,
  }).then(ok => ok && count > 0);
}

// 编辑和生成委托给原行操作，避免复制预填、参考帧、权限及计费处理。
function reviewSelection(root, shots, assets, input, source, active) {
  const rows = shots.map(shot => ({ shot, ...changeFor('prompt', shot, input) }));
  const names = new Map(assets.map(a => [a.id, a.name]));
  const seconds = shots.reduce((sum, s) => sum + s.duration, 0);
  const filters = [
    ['all', '已选', () => true], ['add', '可并入', r => r.fields],
    ['over', '超长', r => r.error], ['blank', '空提示词', r => !r.shot.prompt?.trim()],
  ];
  const draft = (kind, shot) => {
    const { note, skip, error } = changeFor(kind, shot, input);
    return `<span>${kind === 'style' ? '风格' : '资产'} · ${esc(error || skip || note)}</span>`;
  };
  function card({ shot, error, note, skip }) {
    const latest = store.can('job:read') && shot.job_summary?.latest;
    const bindings = shot.asset_ids.map(id => names.get(id) || '#' + id);
    const brief = bindings.length ? bindings.slice(0, 3).join('、') +
      (bindings.length > 3 ? ` 等 ${bindings.length} 项` : '') : '未关联资产';
    return `<li data-plan-id="${shot.id}">
      <div class="sb-plan-no"><b class="mono">${String(shot.seq).padStart(3, '0')}</b>${shot.duration} 秒</div>
      <div class="sb-plan-info">
        <strong>${esc(shot.summary)}</strong>
        <div class="sb-plan-meta">${esc([shot.shot_size, shot.camera_move, shot.style].filter(Boolean).join(' · ') || '未填镜头设定')} · ${esc(brief)}</div>
        ${error ? `<span class="sb-plan-alert">${esc(error)}</span>` : ''}
        ${note ? `<div class="sb-plan-add">拟新增 · ${esc(note)}</div>` : `<span>${skip}</span>`}
        ${input.style || input.asset ? `<div class="sb-plan-draft">${input.style ? draft('style', shot) : ''}${input.asset ? draft('asset', shot) : ''}</div>` : ''}
        ${shot.prompt?.trim() ? `<details><summary>查看原提示词</summary><div>${esc(shot.prompt)}</div></details>`
          : '<span class="sb-plan-alert">空提示词 · 去生成时带入画面描述</span>'}
      </div>
      <div class="sb-plan-actions">
        <button type="button" class="btn sm" data-plan-action="edit" aria-label="编辑第 ${shot.seq} 镜">编辑</button>
        ${store.can('job:submit') ? `<button type="button" class="btn sm" data-plan-action="gen" aria-label="第 ${shot.seq} 镜去生成中心">去生成</button>` : ''}
        ${latest ? `<button type="button" class="btn sm" data-plan-action="job">最近 #${latest.id} · ${esc(publicStatus(latest.status))}</button>` : ''}
      </div></li>`;
  }
  const modal = document.createElement('div');
  modal.id = 'shot-plan';
  modal.className = 'modal';
  modal.hidden = true;
  modal.setAttribute('aria-labelledby', 'shot-plan-title');
  modal.innerHTML = `<div class="modal-box wide">
    <div class="modal-head neutral"><span id="shot-plan-title">核对所选 · ${+seconds.toFixed(2)} 秒</span>
      <button type="button" class="btn sm" data-plan-close>返回设置</button></div>
    <div class="sb-plan-filter">${filters.map(([key, title, match]) => {
      const count = rows.filter(match).length;
      return count ? `<button type="button" class="btn sm" data-plan-filter="${key}" aria-pressed="${key === 'all'}">${title} ${count}</button>` : '';
    }).join('')}</div>
    <div class="modal-body">
      <p>各项需分别应用。「并入提示词」读取已保存的景别、运镜和风格。「去生成」只预填已保存的内容，不会提交。</p>
      <ol>${rows.map(card).join('')}</ol>
    </div></div>`;
  const close = () => { modal.hidden = true; modal.remove(); };
  bindModalDismiss(modal, close);
  modal.onclick = event => {
    if (event.target === modal || event.target.closest('[data-plan-close]')) return close();
    const button = event.target.closest('button');
    if (!button || !active()) return;
    const { planFilter, planAction } = button.dataset;
    if (planFilter) {
      const match = filters.find(([key]) => key === planFilter)[2];
      modal.querySelectorAll('[data-plan-filter]').forEach(b => b.setAttribute('aria-pressed', b === button));
      modal.querySelectorAll('[data-plan-id]').forEach((li, i) => { li.hidden = !match(rows[i]); });
      modal.querySelector('.modal-body').scrollTop = 0;
    }
    if (!planAction) return;
    const shot = shots.find(s => s.id === Number(button.closest('[data-plan-id]').dataset.planId));
    close();
    if (planAction === 'job' && store.can('job:read')) {
      gotoEntry({ module: 'generate', project_id: store.currentId, sub: 0, job_id: shot.job_summary.latest.id });
    } else if (planAction === 'edit' || (planAction === 'gen' && store.can('job:submit'))) {
      root.querySelector(`[data-${planAction}-shot="${shot.id}"]`)?.click();
    }
  };
  root.append(modal);
  openModal(modal, modal.querySelector('[data-plan-close]'), source);
}

export function bindStoryboardBatch(root, cache, selected, refresh, signal) {
  const bar = root.querySelector('#shot-batch-bar');
  if (!bar) return;
  const owner = preparationScope();
  const active = () => !signal?.aborted && !store.pendingEpisodeWrite && !store.switchingProject
    && bar.isConnected && owner === preparationScope()
    && store.currentEpisodeId === cache.episodeId && store.can('doc:write');
  const targets = () => cache.shots.filter(shot => selected.has(shot.id));
  const style = bar.querySelector('#shot-batch-style');
  const asset = bar.querySelector('#shot-batch-asset');
  const input = () => ({
    style: style.value.trim(), asset: cache.assets.find(a => a.id === Number(asset.value)),
  });
  const state = localPosition('storyboardBatch');
  let busy = false;
  if (state.batchReport) {
    const { failures, summary, styleValue, assetValue } = state.batchReport;
    const currentSeq = new Map(cache.shots.map(s => [s.id, s.seq]));
    const message = document.createElement('div');
    message.id = 'shot-batch-report';
    message.className = 'bar warn';
    message.setAttribute('role', 'alert');
    message.innerHTML = `<details ${failures.length < 4 ? 'open' : ''}>
      <summary>${esc(summary)} · 已重读本集，仅勾选仍可见的失败镜头</summary>
      ${failures.map(({ id, seq, reason }) => {
        const now = currentSeq.get(id);
        if (now == null) return `<div>原第 ${seq} 镜已移出本集</div>`;
        return `<div>第 ${now} 镜${now !== seq ? '（原第 ' + seq + ' 镜）' : ''} · ${esc(reason)}
          <button type="button" class="btn sm" data-fix-shot="${id}" aria-label="编辑第 ${now} 镜">编辑</button></div>`;
      }).join('')}
      </details>`;
    message.onclick = event => {
      const id = Number(event.target.closest('[data-fix-shot]')?.dataset.fixShot);
      if (active() && !busy && id) root.querySelector(`[data-edit-shot="${id}"]`)?.click();
    };
    bar.after(message);
    style.value = styleValue;
    asset.value = assetValue;
    delete state.batchReport;
  }
  if (!cache.assets.length) {
    asset.disabled = bar.querySelector('#shot-batch-add-asset').disabled = true;
    asset.options[0].text = !store.can('asset:read') ? '无权读取资产' : cache.assetError ? '资产加载失败' : '暂无可追加资产';
  }
  bar.querySelector('#shot-batch-preview').onclick = e => {
    if (!busy && active() && selected.size) reviewSelection(root, targets(), cache.assets, input(), e.currentTarget, active);
  };
  async function run(kind, button) {
    const shots = targets();
    const params = input();
    const list = root.querySelector('[data-shot-list]');
    if (busy || !active() || !shots.length || list.hasAttribute('aria-busy')) return;
    if (kind === 'style' && !params.style) return fieldError(style, '请填写要应用的风格。');
    if (kind === 'style' && [...params.style].length > 60) return fieldError(style, '风格最多 60 字。');
    if (kind === 'asset' && !params.asset) return fieldError(asset, '请选择要追加的资产。');

    const plan = shots.map(shot => ({ shot, ...changeFor(kind, shot, params) }));
    // 确认框自行防重入。取消后同一轮即可再核对，不等待上一轮 Promise 的 finally 解锁。
    if (preparation() && !await batchPreview(kind, plan, bar, button)) return;
    if (busy || !active() || list.hasAttribute('aria-busy') || selected.size !== shots.length
        || shots.some(s => !selected.has(s.id))) return;
    busy = true;
    const caption = button.textContent;
    const controls = [...root.querySelectorAll(`#shot-batch-bar :is(button,input,select),
      [data-pick-shot], #shot-pick-all, #prep-query, #shot-filter,
      [data-query-clear], [data-shot-view], #shot-batch-report button`)].filter(el => !el.disabled);
    try {
      controls.forEach(el => { el.disabled = true; });
      list.inert = true;
      list.setAttribute('aria-busy', 'true');
      button.setAttribute('aria-busy', 'true');
      const failures = [];
      const retry = new Set();
      let changed = 0;
      let skipped = 0;
      for (const [i, { shot, fields, error }] of plan.entries()) {
        if (!active()) return;
        button.textContent = `处理 ${i + 1}/${plan.length}`;
        try {
          if (error) throw new Error(error);
          if (fields && await patchShot(shot, fields)) changed++;
          else skipped++;
        } catch (err) {
          if (err.status === 401) return;
          retry.add(shot.id);
          failures.push({ id: shot.id, seq: shot.seq, reason: err.status === 409 ?
            '镜头版本冲突，请核对最新内容后再应用' : err.message || '保存失败' });
        }
      }
      if (!active()) return;
      const summary = `${labels[kind]} · 已更新 ${changed} 镜，跳过 ${skipped} 镜，失败 ${retry.size} 镜`;
      selected.clear();
      retry.forEach(id => selected.add(id));
      if (retry.size) {
        state.batchReport = { summary, failures, styleValue: style.value, assetValue: asset.value };
      } else {
        const saved = localPosition('editShots');
        // 风格和资产需分别应用。并入提示词只读已保存的镜头设定，两个输入都保留。
        if (kind === 'style' || kind === 'asset') delete saved[kind];
      }
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: summary, kind: retry.size ? 'warn' : 'ok' },
      }));
      // 重读结束前 DOM 仍展示旧版本与旧勾选，不能让它提前恢复操作。
      button.textContent = '重读中…';
      await refresh();
    } finally {
      controls.forEach(el => { el.disabled = false; });
      list.inert = false;
      list.removeAttribute('aria-busy');
      button.removeAttribute('aria-busy');
      button.textContent = caption;
      busy = false;
    }
  }
  bar.querySelector('#shot-batch-apply-style').onclick = e => run('style', e.currentTarget);
  bar.querySelector('#shot-batch-add-asset').onclick = e => run('asset', e.currentTarget);
  bar.querySelector('#shot-batch-merge-spec').onclick = e => run('prompt', e.currentTarget);
}
