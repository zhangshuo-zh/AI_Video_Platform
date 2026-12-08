import { api } from '../api.js';
import { confirmDanger, escapeHtml, run } from '../util.js';
import { referenceDialog } from './asset-reference-actions.js';

export async function deleteNamedVariant(variant, variants, btn) {
  let impact;
  const loaded = await run('查看形态影响', async () => { impact = await api.assetVariantImpact(variant.id); }, { btn });
  if (!loaded || !btn.isConnected) return false;

  const body = `「${escapeHtml(variant.name)}」及其 ${variant.image_count} 张参考图将从图库移除。资产本体和基础参考图会保留。`;
  const formatFrames = (row) => row.frames.map((field) => field === 'first_frame_image' ? '首帧' : '尾帧').join('和');
  const frameNotes = impact.frame_only.map((row) =>
    `<li>${escapeHtml(row.project_name)} · 第 ${row.episode_seq} 集 · 第 ${row.seq} 镜 · 保留${formatFrames(row)}</li>`).join('');
  if (!impact.shots.length && !impact.presets.length && !impact.hidden_count) {
    const details = frameNotes ? `<ul>${frameNotes}</ul>` : '';
    const ok = await confirmDanger({ title: '删除这个形态', body: body + details, okText: '删除形态' });
    return ok && btn.isConnected && await run('删除形态', () => api.deleteAssetVariant(variant.id), { btn });
  }
  const alternatives = variants.filter((item) => item.id !== variant.id);
  const canReplace = impact.can_replace && alternatives.length;
  const location = (row) => `${escapeHtml(row.project_name)} · 第 ${row.episode_seq} 集`;
  const dialog = referenceDialog('删除形态前查看影响', `
    <p>${body}</p>
    <ul class="asset-preparation-list">
      ${impact.shots.map((row) => `<li>${location(row)} · 第 ${row.seq} 镜
        ${row.frames.length ? ` · 保留${formatFrames(row)}` : ''}</li>`).join('')}
      ${frameNotes}
      ${impact.presets.map((row) => `<li>${location(row)} · 搭配「${escapeHtml(row.name)}」</li>`).join('')}
    </ul>
    ${impact.hidden_count ? `<p>另有 ${impact.hidden_count} 条当前不可见的引用。</p>` : ''}
    <p>替换会更新分镜与搭配中的形态及用途要求。已指定的首尾帧和历史作业用图继续保留。</p>
    ${canReplace ? `<label>替代形态 <select class="ctl" data-replacement>
      <option value="">请选择同一资产的其他形态</option>
      ${alternatives.map((item) => `<option value="${item.id}">${escapeHtml(item.name)}</option>`).join('')}
    </select></label>` : `<p>${impact.can_replace ? '请先创建替代形态。' : '需有所有受影响项目的分镜编辑权限。'}</p>`}
    <div class="row">
      <button type="button" class="btn" data-variant-cancel>取消</button>
      ${canReplace ? '<button type="button" class="btn danger" data-variant-replace disabled>替换引用并删除</button>' : ''}
    </div>`);
  return new Promise((resolve) => {
    let busy = false;
    dialog.addEventListener('close', () => { if (!busy) resolve(false); }, { once: true });
    dialog.querySelector('[data-variant-cancel]').onclick = () => dialog.close();
    const select = dialog.querySelector('[data-replacement]');
    const replace = dialog.querySelector('[data-variant-replace]');
    if (!replace) return;
    select.onchange = () => { replace.disabled = !select.value; };
    replace.onclick = async () => {
      const replacement = Number(select.value);
      if (!replacement || !btn.isConnected) return;
      busy = true;
      const deleted = await run('替换引用并删除', () =>
        api.deleteAssetVariant(variant.id, replacement, impact.version), { btn: replace });
      busy = false;
      if (deleted || !dialog.open) resolve(deleted);
      if (deleted && dialog.open) dialog.close();
    };
  });
}
