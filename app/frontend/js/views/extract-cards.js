import { escapeHtml as esc } from '../util.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { store } from '../store.js';
import { canChangeAsset } from './asset-readiness.js';
import { excerpt } from '../ui/text-evidence.js';
import { candidateTone, itemsOf, mergePlan } from './extract-review.js';

export const kinds = ['character', 'scene', 'prop', 'shot'];
export const label = kind => kind === 'shot' ? '镜头' : ASSET_KIND_LABELS[kind];
export const scopeName = asset => (asset.project_id === null ? '全局' : '本项目') + ' #' + asset.id;
const statuses = { pending: '待校对', accepted: '已入库', merged: '已合并', rejected: '已驳回' };
const line = (title, value) => value ? `<p><span>${title}</span>${esc(value)}</p>` : '';

export function targets(assets, selected, showScope = true) {
  return '<option value="">选择目标资产</option>' + assets.map(asset =>
    `<option value="${asset.id}" ${selected === asset.id ? 'selected' : ''}>${esc(asset.name)}${showScope ? ' · ' + scopeName(asset) : ''}</option>`
  ).join('');
}

export function handoff(asset, id) {
  if (!asset) return '<span class="hint">对应资产已移除或不可见</span>';
  return `<button class="btn sm" data-library="${id}">查看资产</button>${canChangeAsset(asset)
    ? `<button class="btn sm primary" data-create="${id}">${asset.kind === 'character' ? '去定妆' : '去创作'} →</button>` : ''}`;
}

function actions(row, info, desk) {
  const { matches } = info;
  const id = row.id;
  const selected = matches.length === 1 && matches[0].exact && canChangeAsset(matches[0].asset) ? matches[0].asset.id : null;
  const writable = desk.writable[row.kind];
  const usable = desk.fresh && info.evidence && store.can('asset:write');
  const merge = usable && writable.length ? `<div class="xc-merge">
    ${writable.length > 50 ? `<input type="search" data-find-target="${id}" placeholder="搜名称或别名" aria-label="搜索合并目标">` : ''}
    <select data-merge-sel="${id}" aria-label="${esc(itemsOf(row).name)}的合并目标">${targets(
      writable.length > 50 ? writable.filter(a => matches.some(hit => hit.asset.id === a.id)) : writable,
      selected, matches.length > 1 || desk.ambiguous[row.kind])}</select>
    <span class="sr-only" id="xc-merge-rule-${id}">选择目标资产后可预览合并。</span>
    <button class="btn sm" data-merge="${id}" aria-describedby="xc-merge-rule-${id}" ${selected ? '' : 'disabled'}>预览合并</button></div>` : '';
  return `<div class="xc-ops">${matches.length ? merge : ''}
    ${usable ? `<button class="btn sm ${info.duplicate ? '' : 'primary'}" data-accept="${id}">${info.draft && !info.draft.variantMode ? '继续校对' : '校对入库'}</button>
      ${row.kind === 'character' && writable.length ? `<button class="btn sm" data-accept-variant="${id}">${info.draft?.variantMode ? '继续存形态' : '存为形态'}</button>` : ''}` : ''}
    ${!matches.length && merge ? `<details><summary>手动合并</summary>${merge}</details>` : ''}
    ${store.can('doc:write') ? `<button class="btn sm ghost" data-reject="${id}">驳回</button>` : ''}</div>`;
}

export function candidateCard(row, desk) {
  const f = itemsOf(row), id = row.id, info = desk.review.get(id);
  const { matches, related } = info;
  const done = row.status !== 'pending', shot = row.kind === 'shot';
  const asset = desk.library.get(row.asset_id);
  const choice = matches[0];
  const reason = choice ? `像是已有的「${esc(choice.asset.name)}」 · ${choice.reason}${matches.length > 1 ? ' · 共 ' + matches.length + ' 个目标' : ''}` : '';
  const hint = [reason, related.length ? `同批关联 · ${esc(itemsOf(related[0]).name)}${related.length > 1 ? ' 等 ' + related.length + ' 条' : ''}` : ''].filter(Boolean);
  const state = !Object.hasOwn(statuses, row.status) ? '状态未知'
    : shot && !done ? '分镜候选' : shot && row.status === 'accepted' ? '已导入分镜'
    : info.draft ? '有草稿' : !done && info.duplicate ? '疑似重复' : statuses[row.status];
  return `<article id="as-item-${id}" data-item="${id}" class="as-item xc-item${done ? ' is-decided' : ''}">
    <div class="as-item-head">
      ${info.safe ? `<input type="checkbox" aria-label="选中${esc(f.name)}" data-pick="${id}" ${desk.picks.has(id) ? 'checked' : ''}>` : ''}
      <b>${esc(f.name)}</b><span class="chip ${candidateTone(row.status)}">${state}</span>
      ${Number.isFinite(row.confidence) ? `<span class="xc-rate" title="提取置信度">${Math.round(row.confidence * 100)}%</span>` : ''}
      ${f.aliases.length ? `<span class="xc-alias">别名 · ${esc(f.aliases.join('、'))}</span>` : ''}
      ${row.status === 'rejected' ? '' : `<button class="btn xs" data-proof-for="${id}" aria-pressed="${id === desk.active}">核对原文</button>`}
    </div>
    ${f.summary ? `<p class="xc-summary">${esc(f.summary)}</p>` : ''}

    ${row.kind === 'character' ? line('建议归属', [row.payload.identity_name, row.payload.variant_name].filter(Boolean).join(' · ')) : ''}
    ${hint.length ? `<p class="xc-hits">${hint.join('　')}</p>` : ''}
    ${f.quote ? `<blockquote class="as-quote">「${esc(f.quote)}」${Number.isInteger(f.start) && Number.isInteger(f.end) ? `<span class="t-dim" title="按原文偏移量标注，从 0 开始，不含结束位">原文第 ${f.start}—${f.end} 字</span>` : ''}</blockquote>`
      : '<p class="xc-hits">这一条没有原文证据，服务端不会让它进资产</p>'}
    ${!done && !shot && f.quote && desk.fresh && !info.evidence ? '<p class="xc-hits">无法在正文中核实引文，请重新提取。</p>' : ''}
    ${done ? line('处理记录',[row.decided_by_name,row.decided_at].filter(Boolean).join(' · ')) : ''}
    ${shot ? '' : !done ? actions(row, info, desk) : row.status === 'rejected' ? ''
      : `<div class="xc-ops"><strong>${esc(asset?.name || '')}</strong>${handoff(asset, id)}</div>`}
  </article>`;
}

export function proofCard(row, desk, range) {
  const f = itemsOf(row), { matches, related } = desk.review.get(row.id);
  const sub = ['novel','script'].indexOf(desk.doc?.kind);
  const warning = desk.fresh ? '引文位置无法精确定位，请核对原文。' : '当前版本无法定位原文。';
  return `<header><strong>${esc(f.name)}</strong><span>${label(row.kind)} · #${row.id}</span></header>
    <div class="xc-proof-block">
      <div class="xc-line"><h3>原文对照</h3>${sub >= 0 ? '<button class="btn sm" data-proof-link="source">打开原文 ↗</button>' : ''}</div>
      ${range ? excerpt(desk.content, range) : `<p role="alert">${warning}</p>`}
      ${line('候选别名', f.aliases.join('、'))}${line('简介', f.summary)}${line('一致性提示词', f.consistency)}${line('候选标签', f.tags.join('、'))}
    </div>
    ${!matches.length && !related.length ? '' : `<div class="xc-proof-block">
    <h3>重复核对 · ${matches.length + related.length}</h3>
    ${matches.map(({asset,reason}) => `<div class="xc-match">
      <strong>${esc(asset.name)}</strong> · ${scopeName(asset)} · ${reason}
      ${line('别名', (asset.aliases || []).join('、'))}${line('简介', asset.summary)}${line('提示词', asset.consistency_prompt)}
      ${canChangeAsset(asset) && desk.fresh && desk.review.get(row.id).evidence
        ? `<button class="btn sm" data-compare="${asset.id}">与此资产合并…</button>` : '<p>只读对照</p>'}
    </div>`).join('')}
    ${related.length ? `<div data-related-characters><p>同批候选可以先入库一条，再将另一条合并。</p>
      ${related.map(other => `<div class="xc-match"><button class="btn sm" data-related="${other.id}">核对 ${esc(itemsOf(other).name)}</button>
        <p>${esc(itemsOf(other).quote)}</p></div>`).join('')}</div>` : ''}</div>`}`;
}

export function mergePreview(row, asset) {
  const plan = mergePlan(row, asset);
  return `<div class="xc-preview">
    <strong>${esc(itemsOf(row).name)} → ${esc(asset.name)} · ${scopeName(asset)}</strong>
    <p>${plan.fills.length ? '会补：' + plan.fills.join('、') : '没有空格子可补'}</p>
    <p>${plan.aliases.length ? '别名追加：' + esc(plan.aliases.join('、')) : '别名不追加'}</p>
    ${plan.keeps.length ? `<p>不动：${plan.keeps.join('、')}</p>` : ''}
    <p>保留已有标签，不追加候选标签。</p>
    ${line('合并后简介', plan.summary)}${line('合并后提示词', plan.consistency)}
    ${plan.warnings.map(w => `<p>${w}</p>`).join('')}</div>`;
}
