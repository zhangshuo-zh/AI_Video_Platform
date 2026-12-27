/**
 * 角色形象质检弹窗：自动巡检项目角色的表情区分度、顶部发冠留白与关键视图完整性。
 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { frameUrl } from '../ui/media-url.js';
import { bindModalDismiss, escapeHtml, openModal } from '../util.js';
import { setAssetDetailSection } from './asset-entry.js';

const FILTER_TABS = [
  ['', '全部问题'],
  ['expression_too_similar', '表情区分度弱'],
  ['top_clipped', '顶部留白不足'],
  ['missing_slots', '缺少关键视图'],
];

const TONE = {
  expression_too_similar: 'amber',
  top_clipped: 'red',
  missing_slots: 'gray',
};

export async function openCharacterQaDialog({ projectId, signal, asset = null }) {
  const current = () => projectId && !signal?.aborted && !store.switchingProject
    && projectId === store.currentId && store.can('asset:read');
  if (!current() || (asset && (asset.project_id !== projectId || asset.kind !== 'character'))) return;
  const host = document.createElement('div');
  host.className = 'modal ui-panel';
  host.hidden = true;
  host.setAttribute('role', 'dialog');
  host.setAttribute('aria-modal', 'true');
  host.setAttribute('aria-labelledby', 'qa-title');
  host.innerHTML = `
    <div class="modal-box wide">
      <div class="modal-head neutral" id="qa-title"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-search"/></svg> ${asset ? escapeHtml(asset.name) + ' · 基础图质检' : '角色形象批量质检'}</div>
      <div class="modal-body">
        <div id="qa-summary" role="status" style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px"></div>
        <div id="qa-tabs" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px"></div>
        <div id="qa-list" style="display:flex;flex-direction:column;gap:10px"></div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" id="qa-refresh">重新扫描</button>
        <button type="button" class="btn primary" id="qa-close">关闭</button>
      </div>
    </div>`;
  document.body.appendChild(host);

  const summaryEl = host.querySelector('#qa-summary');
  const tabsEl = host.querySelector('#qa-tabs');
  const listEl = host.querySelector('#qa-list');
  let activeFilter = '';
  let report = null;

  const owner = new AbortController();
  const refresh = host.querySelector('#qa-refresh');
  const close = () => {
    signal?.removeEventListener('abort', close);
    owner.abort();
    host.hidden = true;
    host.remove();
  };
  signal?.addEventListener('abort', close, { once: true });
  bindModalDismiss(host, close);
  host.querySelector('#qa-close')?.addEventListener('click', close);
  openModal(host, host.querySelector('#qa-close'));

  function renderReport() {
    if (!report) return;
    const c = report.counts || {};
    const items = (report.items || []).filter(item => !asset || item.asset_id === asset.id);
    if (asset) {
      const count = items.reduce((sum, item) => sum + item.issues.length, 0);
      summaryEl.textContent = `仅列出当前角色的基础图问题（${count} 处），检查关键视图、顶部留白与表情区分度。形态与身份一致性需人工对照。`;
    } else {
      summaryEl.innerHTML = `
      <span class="chip">已扫描 ${report.scanned_characters} 个角色</span>
      <span class="chip ${report.issue_characters ? 'amber' : 'green'}">${report.issue_characters ? `待优化 ${report.issue_characters} 个角色（${report.total_issues} 处）` : '全部通过'}</span>
      <span class="chip amber">表情区分度弱 ${c.expression_too_similar || 0}</span>
      <span class="chip red">顶部留白不足 ${c.top_clipped || 0}</span>
      <span class="chip gray">缺少关键视图 ${c.missing_slots || 0}</span>`;
    }
    tabsEl.innerHTML = FILTER_TABS.map(([code, label]) =>
      `<button type="button" class="btn xs ${activeFilter === code ? 'primary' : ''}" data-qa-tab="${code}" aria-pressed="${activeFilter === code}">${label}</button>`).join('');

    const filtered = items.map((item) => ({
      ...item,
      issues: activeFilter ? item.issues.filter((x) => x.code === activeFilter) : item.issues,
    })).filter((item) => item.issues.length > 0);

    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty" style="padding:24px"><div class="empty-t">${asset ? '该分类下没有返回问题记录' : '该分类下没有待优化角色'}</div></div>`;
      return;
    }

    listEl.innerHTML = filtered.map((item) => {
      const issueRows = item.issues.map((iss) => {
        const thumbs = [iss.compare_path, iss.path].map(p => frameUrl(p, true)).filter(Boolean)
          .map(url => `<img src="${escapeHtml(url)}" alt="" loading="lazy" style="width:44px;height:44px;object-fit:cover;border-radius:6px;border:1px solid var(--line)">`).join('');
        return `<div style="display:flex;align-items:center;gap:10px;padding:6px 0;border-top:1px dashed var(--line)">
          ${thumbs ? `<div style="display:flex;gap:4px;flex-shrink:0">${thumbs}</div>` : ''}
          <div style="flex:1;min-width:0">
            <span class="chip ${TONE[iss.code] || 'gray'}">${escapeHtml(iss.label)}</span>
            <span style="margin-left:6px;font-size:var(--ui-size-dense)">${escapeHtml(iss.detail)}</span>
          </div>
        </div>`;
      }).join('');
      return `<div class="card" style="padding:10px 14px;margin:0">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px">
          <b>${escapeHtml(item.name)} <span class="t-dim">#${item.asset_id}</span></b>
          <button type="button" class="btn xs primary" data-qa-open="${item.asset_id}">核对参考图</button>
        </div>
        ${issueRows}
      </div>`;
    }).join('');
  }

  async function scan() {
    if (refresh.disabled || owner.signal.aborted || !current()) return;
    refresh.disabled = true;
    report = null;
    tabsEl.replaceChildren();
    summaryEl.innerHTML = '<span class="t-dim">正在扫描项目角色成图（表情撞脸 / 顶部留白 / 关键视图）…</span>';
    listEl.innerHTML = '';
    try {
      report = await api.characterQa(projectId, { signal: owner.signal });
      if (owner.signal.aborted || !current()) return;
      if (report.project_id != null && report.project_id !== projectId) throw new Error('质检项目已变化，请重新打开。');
      renderReport();
    } catch (err) {
      if (owner.signal.aborted) return;
      summaryEl.innerHTML = `<span class="t-bad">质检扫描失败：${escapeHtml(err?.message || '未知错误')}</span>`;
    } finally {
      refresh.disabled = false;
    }
  }

  tabsEl.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-qa-tab]');
    if (!btn) return;
    activeFilter = btn.dataset.qaTab || '';
    renderReport();
    tabsEl.querySelector('[aria-pressed="true"]')?.focus({ preventScroll:true });
  });
  listEl.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-qa-open]');
    if (!btn || !current()) return;
    const id = Number(btn.dataset.qaOpen);
    if (id && (!asset || id === asset.id) && gotoEntry({
      module:'assets', asset_id:id, project_id:projectId, onEnter:() => setAssetDetailSection('refs'),
    })) close();
  });
  refresh.addEventListener('click', scan);
  void scan();
  return host;
}
