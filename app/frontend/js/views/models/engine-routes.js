/** 每种能力的默认后端。仅投影表单，保存时仍按服务端十行和各自版本提交。 */
import {escapeHtml as esc} from '../../util.js';

export function routeStrip(rows) {
  const caps = new Map(rows.map(r => [r.capability,r.capability_label]));
  return `<div class="er-routes" role="group" aria-label="默认路由与能力筛选">
    <button type="button" data-route-cap="" aria-pressed="true"><b>全部能力</b><small>${rows.length} 条配置</small></button>
    ${[...caps].map(([cap,label])=>`<button type="button" data-route-cap="${esc(cap)}" aria-pressed="false">
      <b>${esc(label)}<span></span></b><small></small></button>`).join('')}
    </div><div class="er-notice" role="status" hidden></div>`;
}

function stored(r) {
  return {id:r.id,provider:r.provider,model:r.model,enabled:r.enabled,is_default:r.is_default,
    key_env:r.key_env_custom ?? r.key_env ?? '',notes:r.notes ?? '',seen_version:r.version || ''};
}

export function editValues(r,tr,detail,selected) {
  const row = stored(r);
  // 未配置的默认后端没有单选钮。另一行选中后仍需同时撤销它的默认标记。
  if (!tr) return {...row, is_default:row.is_default && !selected.has(r.capability)};
  return {...row,
    provider:tr.querySelector('[data-f=provider]').value.trim(),
    model:tr.querySelector('[data-f=model]').value.trim(),
    enabled:tr.querySelector('[data-f=enabled]').checked,
    is_default:tr.querySelector('[data-f=default]').checked,
    key_env:detail?.querySelector('[data-f=key_env]')?.value.trim() ?? row.key_env,
    notes:detail?.querySelector('[data-n=notes]')?.value.trim() ?? row.notes,
  };
}

export const routeChanged = (saved,value) => saved.provider !== value.provider || saved.model !== value.model ||
  stored(saved).key_env !== value.key_env;
export const edited = (saved,value) => routeChanged(saved,value) || saved.enabled !== value.enabled ||
  saved.is_default !== value.is_default || (saved.notes || '') !== value.notes;

export function routeProblem(value) {
  if (!/^[a-zA-Z0-9._-]{0,40}$/.test(value.provider)) return ['provider','引擎标识最多 40 字符，仅限字母、数字、点、横线或下划线。'];
  if (Array.from(value.model).length>120) return ['model','模型标识最多 120 字符。'];
  if (value.key_env && !/^[a-zA-Z_][a-zA-Z0-9_]{0,63}$/.test(value.key_env)) return ['key_env','请填写密钥变量名。仅用字母、数字和下划线，不能以数字开头。'];
  if (Array.from(value.notes).length>500) return ['notes','备注最多 500 字。'];
}

export function paintStrip(root, rows, editedCaps, selected) {
  for (const b of root.querySelectorAll('[data-route-cap]')) {
    const cap = b.dataset.routeCap;
    b.setAttribute('aria-pressed',String(selected===cap));
    if (!cap) continue;
    const d = rows.find(r=>r.capability===cap && r.is_default);
    const changed = editedCaps.has(cap);
    const detail = !d ? '未选默认' : !d.provider ? '未配置' : !d.enabled ? '未启用' : d.provider;
    b.querySelector('span').textContent = changed ? '待存' : d?.backend_label || '';
    b.querySelector('small').textContent = detail;
    b.dataset.phase = changed ? 'dirty' : !d?.enabled || !d.provider ? 'off' : 'normal';
    b.title = [d?.capability_label,'默认',d?.backend_label,detail,d?.model,changed?'尚未保存':''].filter(Boolean).join(' · ');
    b.setAttribute('aria-label',b.title);
  }
}
