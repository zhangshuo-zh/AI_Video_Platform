/** 同一个待补项可从卡片、形态面板或清单进入，写入仍由资产详情处理。 */
import { escapeHtml as esc } from '../util.js';
import { gotoEntry } from '../goto.js';
import { setAssetFormTarget, setAssetGapTarget } from '../views/asset-entry.js';
import { canChangeAsset, shotLabel } from '../views/asset-readiness.js';
import { referenceDialog } from '../views/asset-reference-actions.js';

export function taskButton(id, task) {
  const label = [task.label, shotLabel(task)].filter(Boolean).join(' · ');
  const attr = task.purpose
    ? `data-gap-asset="${id}" data-gap-purpose="${esc(task.purpose)}" data-gap-variant="${task.form || ''}"`
    : `data-manage-asset="${id}" data-manage-form="${task.form}"`;
  return `<button type="button" class="ac-task" ${attr} title="${esc(label)}">${esc(label)}</button>`;
}

export function followTask(button) {
  const id = Number(button.dataset.gapAsset || button.dataset.manageAsset);
  const form = button.dataset.manageForm;
  gotoEntry({ module: 'assets', sub: 0, asset_id: id, onEnter: () => {
    if (form) setAssetFormTarget(id, form === 'new' ? form : Number(form));
    else setAssetGapTarget(id, button.dataset.gapPurpose, Number(button.dataset.gapVariant) || null);
  } });
}

const singleLine = text => String(text).replace(/[\r\n\t]+/g, ' ');

export function checklistText(items, scope) {
  const lines = [singleLine(scope), ''];
  for (const a of items) {
    const g = a.readiness;
    lines.push(`【${a.kind_label}】${singleLine(a.name)}  #${a.id}  基础图 ${g.filled}/${g.total}  形态 ${g.forms.length}  共 ${g.images.length} 图`);
    if (!g.incomplete) lines.push('  已检查项无缺失');
    if (g.noPrompt) lines.push('  □ 补一致性提示词');
    for (const task of g.tasks) {
      lines.push('  □ ' + [task.name, task.purpose || '未配图', shotLabel(task)].filter(Boolean).map(singleLine).join(' · '));
    }
    lines.push('');
  }
  return lines.join('\n');
}

export function showChecklist(items, scope, signal) {
  if (!items.length || signal.aborted) return;
  const total = items.reduce((n,a) => n + a.readiness.tasks.length + Number(a.readiness.noPrompt), 0);
  const dialog = referenceDialog(`素材清单 · ${items.length} 项资产 · ${total} 项待补`, `
    <p class="hint">${esc(scope)}</p>
    <div class="ac-checklist">${items.map(a => `<section>
      <b>${esc(a.kind_label)} · ${esc(a.name)}</b>
      <span>基础图 ${a.readiness.filled}/${a.readiness.total} · ${a.readiness.forms.length} 个形态</span>
      <div>${a.readiness.tasks.map(t => taskButton(a.id, t)).join('')}
      ${a.readiness.noPrompt ? `<button type="button" class="ac-task" data-prompt="${a.id}">补一致性提示词</button>` : ''}
      ${a.readiness.incomplete ? '' : '已检查项无缺失'}</div></section>`).join('')}</div>
    <p><a class="btn primary" download="资产待补清单.txt">导出清单</a></p>`);
  const url = URL.createObjectURL(new Blob(['\uFEFF', checklistText(items, scope)], { type: 'text/plain;charset=utf-8' }));
  dialog.querySelector('[download]').href = url;
  const close = () => dialog.close();
  signal.addEventListener('abort', close, { once:true });
  dialog.addEventListener('close', () => {
    URL.revokeObjectURL(url);
    signal.removeEventListener('abort', close);
  }, { once:true });
  dialog.addEventListener('click', e => {
    const task = e.target.closest('.ac-task');
    if (!task || signal.aborted) return;
    close();
    if (task.dataset.prompt) {
      const assetId = Number(task.dataset.prompt);
      const a = items.find(item => item.id === assetId);
      if (!a) return;
      if (canChangeAsset(a)) gotoEntry({module:'assets', sub:1, studioTarget:{assetId}});
      else gotoEntry({module:'assets', sub:0, asset_id:assetId});
    } else followTask(task);
  });
}
