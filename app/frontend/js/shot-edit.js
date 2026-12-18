/** 分镜表、单镜弹窗和工作台都以打开时的快照做差异和版本检查。 */
import { api } from './api.js';
import { withBusy } from './util.js';

export async function patchShot(original, fields) {
  if (!original?.id || !Number.isInteger(original.revision) || original.revision < 1) {
    throw new Error('缺少镜头版本，请刷新后再保存。');
  }
  // 只遍历本次操作拥有的字段。空串和空数组都能主动清除旧值。
  const patch = {};
  for (const [key, value] of Object.entries(fields)) {
    if (value === undefined || value === original[key]) continue;
    if (typeof value === 'string' && value === original[key]?.replace(/\r\n?/g, '\n').trim()) continue;
    if (Array.isArray(value) && JSON.stringify(value) === JSON.stringify(original[key])) continue;
    patch[key] = value;
  }
  if (!Object.keys(patch).length) return null;
  return api.patchShot(original.id, { ...patch, expected_revision: original.revision });
}

// 不用新读到的版本替用户重放旧表单。冲突时保留输入，允许复制后再刷新。
export async function saveShotForm(original, fields, btn, error, isCurrent) {
  error.textContent = '';
  return withBusy(btn, '保存中…', async () => {
    const form = btn.closest('.modal')?.querySelector('.modal-body') || btn.closest('#sw-trim-scrubber');
    if (form) form.inert = true;
    try {
      await patchShot(original, fields);
      return isCurrent();
    } catch (err) {
      if (isCurrent() && err.status !== 401) error.textContent = err.message || '镜头保存失败';
      return false;
    } finally {
      if (form) form.inert = false;
    }
  });
}
