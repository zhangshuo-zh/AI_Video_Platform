/** 剧本校对沿用抽取 API。候选序号只说明导入顺序，实际镜头号以写入回执为准。 */
import { escapeHtml as esc } from '../util.js';
import { gotoEntry } from '../goto.js';
import { localPosition } from '../workspace/preparation.js';
import { store } from '../store.js';

// 只认本次回执的首个新镜头。候选序号、导入前的镜头数都不能用于推断落点。
export function importedShotsTarget(run, receipt, doc) {
  if (!Array.isArray(receipt?.created_shot_ids)) return null;
  const first = receipt.created_shot_ids[0];
  if (!Number.isSafeInteger(first) || first <= 0 || !Number.isSafeInteger(receipt.episode_id)
      || receipt.episode_id <= 0 || !Number.isSafeInteger(doc?.id) || doc.id <= 0 || !run || run.project_id !== store.currentId
      || run.doc_id !== doc.id || !run.base_version || !['script', 'novel'].includes(doc.kind)
      || (doc.episode_id != null && doc.episode_id !== receipt.episode_id)
      || !store.can('doc:read')) return null;
  return {
    first, episode: receipt.episode_id, project: run.project_id,
    source: { id: doc.id, kind: doc.kind, episode: doc.episode_id, version: run.base_version },
  };
}

export function openImportedShots(target, close) {
  if (!target || target.project !== store.currentId || !store.can('doc:read')) return;
  gotoEntry({ module: 'writing', sub: 2, project_id: target.project, episode_id: target.episode, onEnter() {
    // 共用稿可能导入到另一集，等路由完成分集切换和离开确认后再记位置。
    localPosition('editShots').imported = target;
    close?.();
  } });
}

export function sameSource(state, run) {
  return run.project_id === state.pid && run.doc_id === state.docId && !run.stale
    && run.base_version === state.doc.base_version && run.current_version === run.base_version;
}

// 对齐服务端 _import_shot_candidates。模型给出的 index 可能跳号、重复或缺失。
export function orderedShots(items) {
  return items.slice().sort((a, b) =>
    (Number(a.payload.index) || 0) - (Number(b.payload.index) || 0) || a.id - b.id);
}

function shotRow(state, item, index) {
  const p = item.payload;
  const receipt = state.receipt;
  const skipped = receipt?.skipped_item_ids?.includes(item.id);
  const pending = item.status === 'pending';
  const eligible = pending && item.evidence?.quote?.trim();
  const lines = p.dialogue || [];
  const refs = p.asset_refs || [];
  const { start, end } = item.evidence || {};
  const position = Number.isInteger(start) && Number.isInteger(end) ? ` title="原文 ${start}–${end}"` : '';
  const meta = [p.scene, p.shot_size, p.camera_move, (p.duration_hint || 5) + ' 秒'].filter(Boolean);
  return `<article class="ex-card ss-row" data-ex-card="${item.id}">
    <label class="ss-label">
      ${eligible ? `<input type="checkbox" class="ex-shot-chk" value="${item.id}" ${state.omitted.has(item.id) ? '' : 'checked'}>` : ''}
      <span class="ss-no">${String(index + 1).padStart(2, '0')}</span>
      <strong>${esc(p.summary)}</strong>
      ${skipped ? '<span class="chip amber">上次跳过</span>' : pending ? ''
        : `<span class="chip plain">${esc(item.status_label)}</span>`}
    </label>
    <div class="ss-meta">${esc(meta.join('  ·  '))}
      ${item.confidence == null ? '' : `<small>把握 ${esc(String(item.confidence))}</small>`}</div>
    ${lines.length ? `<div class="ss-lines">${esc(lines.join('\n'))}</div>` : ''}
    ${refs.length ? `<div class="ss-refs">引用 · ${esc(refs.join('、'))}</div>` : ''}
    ${item.evidence?.quote?.trim() ? `<blockquote class="ex-quote"><b${position}>剧本原句</b> ${esc(item.evidence.quote)}</blockquote>`
      : '<span class="modal-err">缺少剧本原句，无法导入这条镜头。请重新提取。</span>'}
  </article>`;
}

function receiptLinks(r) {
  if (!r) return '';
  const links = (kind, ids, label) => (ids || []).map((id, i) =>
    `<button type="button" class="btn xs" data-ss-${kind}="${id}">${label} #${id}
      <span>${esc(r[kind]?.[i] || '')}</span></button>`).join('');
  const targets = links('shot', r.created_shot_ids, '镜头') + links('asset', r.created_asset_ids, '资产');
  return targets ? `<div class="ss-receipt"><strong>本次新增 · 点击查看</strong>
    <div class="row u-wrap u-gap-6">${targets}</div></div>` : '';
}

export function shotBoard(state, shots, controls) {
  const links = receiptLinks(state.receipt);
  if (!shots.length && !links) return '<div class="ex-list"><p class="hint">本批没有镜头，可继续校对资产。</p></div>';
  return `<div class="ss-board">
    <aside class="ss-destination" tabindex="-1">
      ${links}
      <button type="button" class="btn xs ss-jump" data-ss-list>看镜头 ↓</button>
      ${controls || (shots.length ? '<p class="hint">没有可导入的待处理镜头。</p>' : '')}
    </aside>
    <section class="ss-candidates" aria-label="按导入顺序校对镜头" tabindex="-1">
      <div class="ss-search">
        <input type="search" id="ss-query" class="ctl sm" aria-label="查找镜头" placeholder="查找场景、人物、对白或原句">
        <button type="button" class="btn xs ss-jump" data-ss-back>导入设置 ↑</button>
        <span data-ss-found role="status"></span>
      </div>
      <div class="ex-list">${shots.map((row, i) => shotRow(state, row, i)).join('')}</div>
    </section>
  </div>`;
}

export function bindShotBoard(body, state, close) {
  const field = body.querySelector('#ss-query');
  if (!field) return;
  const list = body.querySelector('.ex-list');
  function locate(selector) {
    const el = body.querySelector(selector);
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'start' });
  }
  body.querySelector('[data-ss-list]').onclick = () => locate('.ss-candidates');
  body.querySelector('[data-ss-back]').onclick = () => locate('.ss-destination');
  const rows = Array.from(list.children, el => ({ el, text: el.textContent.toLowerCase() }));
  const found = body.querySelector('[data-ss-found]');
  function filter() {
    const term = field.value.trim().toLowerCase();
    let n = 0, hidden = 0;
    for (const row of rows) {
      row.el.hidden = !row.text.includes(term);
      if (!row.el.hidden) n++;
      else if (row.el.querySelector('input:checked')) hidden++;
    }
    found.textContent = term
      ? `匹配 ${n} 镜${hidden ? `，另有 ${hidden} 镜已选` : ''}`
      : `共 ${rows.length} 镜`;
  }
  field.oninput = () => { list.scrollTop = 0; filter(); };
  filter();
  body.querySelector('#ex-shot-bar')?.addEventListener('click', filter);
  body.querySelector('.ss-receipt')?.addEventListener('click', e => {
    const button = e.target.closest('button');
    if (!button || !state.modal.isConnected || state.modal.hidden) return;
    const shot = Number(button.dataset.ssShot);
    const target = shot ? { module:'shot', shot_id:shot, episode_id:state.receipt.episode_id }
      : { module:'assets', sub:0, asset_id:Number(button.dataset.ssAsset) };
    gotoEntry({ ...target, project_id:state.pid, onEnter:close });
  });
}
