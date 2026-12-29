import { escapeHtml as esc } from '../util.js';
import { projectLabel } from '../project-label.js';
import { store } from '../store.js';
import { reviewWhere } from './review-desk.js';

// 按勾选时看到的版本列出整批，不从当前播放器或 DOM 反推提交对象。
function group(key, label, rows) {
  const entries = rows.map(row => {
    const version = row.base_version;
    return `<li data-scope-job="${row.job_id}">
      <div><b>作业 #${row.job_id}</b><span>${esc(reviewWhere(row))}</span></div>
      <span class="rq-version" title="${esc(version)}">版本 ${esc(version.slice(0, 10))}${version.length > 10 ? '…' : ''}</span>
    </li>`;
  });
  return `<section data-scope-group="${key}"><h3>${label} · ${rows.length} 条</h3>
    ${entries.length ? `<ul>${entries.join('')}</ul>` : '<p>没有选中的匹配项。</p>'}</section>`;
}

export function confirmBatchScope({ matched, outside }, action, note, signal) {
  const approve = action === 'approved';
  const decision = approve ? '通过' : '驳回';
  const total = matched.length + outside.length;
  const dialog = document.createElement('dialog');
  dialog.setAttribute('data-batch-scope', '');
  dialog.setAttribute('aria-labelledby', 'rq-scope-title');
  dialog.setAttribute('aria-describedby', 'rq-scope-tip');
  dialog.innerHTML = `<header>
      <div><h2 id="rq-scope-title">核对批签范围</h2>
        <p>${esc(projectLabel(store.current, store.projects))}</p></div>
      <button type="button" class="btn sm" data-scope-cancel autofocus>取消</button>
    </header>
    <div class="rq-scope-list" tabindex="0" role="region" aria-label="本批作业与版本">
      <p id="rq-scope-tip">将${decision} <b>${total} 条</b>作业，其中 <b>${outside.length} 条</b>不符合当前筛选。</p>
      ${group('outside', '筛选外', outside)}
      ${group('matched', '当前匹配', matched)}
      ${note ? `<p class="rq-scope-note">本批备注　${esc(note)}</p>` : ''}
    </div>
    <footer>
      <p>${matched.length ? '仅保留匹配项会清空本批备注，不会提交。' : '若不处理筛选外作业，请取消并调整筛选。'}</p>
      <div>
        <button type="button" class="btn" data-scope-only ${matched.length ? '' : 'disabled'}>仅保留当前匹配</button>
        <button type="button" class="btn ${approve ? 'primary' : 'danger'}" data-scope-sign>确认${decision}全部 ${total} 条</button>
      </div>
    </footer>`;
  return new Promise(resolve => {
    const abort = () => finish('cancel');
    function finish(choice) {
      if (!dialog.isConnected) return;
      signal.removeEventListener('abort', abort);
      dialog.onclose = null;
      if (dialog.open) dialog.close();
      dialog.remove();
      resolve(choice);
    }
    dialog.querySelector('[data-scope-cancel]').onclick = abort;
    dialog.querySelector('[data-scope-only]').onclick = () => finish('only');
    dialog.querySelector('[data-scope-sign]').onclick = () => finish('all');
    dialog.oncancel = event => { event.preventDefault(); abort(); };
    dialog.onclose = abort;
    document.body.append(dialog);
    dialog.showModal();
    signal.addEventListener('abort', abort, { once:true });
  });
}
