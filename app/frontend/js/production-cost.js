/** 生产工作台、成片中心共用。导入只提交显式核对过的本集镜号和版本。 */
import { get, send } from './api.js';
import { store } from './store.js';
import { bindModalDismiss } from './util.js';
import { ledger, overview, receiptPreview } from './production-cost-view.js';

export function openProductionCost(root, { episodeId, compositionId = null, signal } = {}) {
  if (!episodeId || !store.can('job:read') || signal?.aborted || !root.isConnected ||
      document.querySelector('.pcost-dialog')) return;
  const projectId = store.currentId, writable = store.can('job:submit');
  const url = `/api/episodes/${episodeId}/production-cost`;
  const page = root.closest('.view') || root;
  page.querySelectorAll('video').forEach(el => el.pause());
  const modal = document.createElement('div');
  modal.className = 'modal pcost-dialog';
  modal.hidden = true;
  modal.innerHTML = `<div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="pcost-title">
    <div class="modal-head neutral"><strong id="pcost-title">制作成本</strong>
      <div class="pcost-line"><button class="btn sm" type="button" id="pcost-refresh">刷新</button>
      <button class="btn sm" type="button" id="pcost-close">关闭</button></div></div>
    <div class="modal-body">
      <div id="pcost-overview"></div>
      <div class="pcost-line" id="pcost-add" hidden>
        <input type="file" accept=".json,application/json" hidden id="pcost-file">
        <button class="btn sm" type="button" id="pcost-open">导入云端回执</button>
        <span>cost.json · 逐条登记执行与等待耗时</span>
      </div>
      <div id="pcost-preview"></div><div id="pcost-ledger"></div>
    </div>
    <div id="pcost-status" role="status" aria-live="polite"></div></div>`;
  page.append(modal);
  const q = selector => modal.querySelector(selector);
  const status = q('#pcost-status'), preview = q('#pcost-preview'), table = q('#pcost-ledger');
  const controller = new AbortController(), opts = { signal: controller.signal };
  let data, pending, filter = 'all', limit = 40, busy = false, writing = false, rate = '';
  const active = () => modal.isConnected && store.currentId === projectId && !controller.signal.aborted;

  function close() {
    if (writing && !signal?.aborted) return;
    controller.abort();
    modal.hidden = true;
    modal.remove();
    signal?.removeEventListener('abort', close);
  }
  function note(value, error = false) {
    status.textContent = value;
    status.classList.toggle('pcost-warn', error);
  }
  async function task(fn, write = false) {
    if (!active() || busy) return;
    busy = true;
    writing = write;
    q('.modal-body').inert = true;
    q('#pcost-refresh').disabled = true;
    note(write ? '正在登记…' : '读取中…');
    try {
      const message = await fn();
      if (active()) note(message || '');
    } catch (e) {
      if (active()) note(e.outcomeUnknown ? '提交结果待确认，请刷新核对。重复导入会自动去重。' : e.message, true);
    } finally {
      busy = writing = false;
      q('.modal-body').inert = false;
      q('#pcost-refresh').disabled = false;
    }
  }
  function render() {
    table.innerHTML = ledger(data, writable, filter, limit);
  }
  function clearPreview() {
    preview.replaceChildren();
    pending = null;
  }
  async function load(version = compositionId, trial = rate) {
    const params = new URLSearchParams();
    if (version) params.set('composition_id', version);
    if (trial !== '') params.set('hourly_rate', trial);
    const result = await get(`${url}?${params}`, opts);
    if (!active() || result.project_id !== projectId || result.episode_id !== episodeId) return;
    data = result;
    compositionId = data.chosen?.id;
    rate = trial;
    q('#pcost-title').textContent = `制作成本 · 第 ${data.episode_seq} 集`;
    q('#pcost-overview').innerHTML = overview(data);
    q('#pcost-rate').value = rate;
    q('#pcost-add').hidden = !writable;
    clearPreview();
    render();
  }
  function importFile(file) {
    if (!file || !writable) return;
    clearPreview();
    task(async () => {
      if (file.size > 2 * 1024 * 1024) throw new Error('回执大小不能超过 2 MB。');
      let report;
      try { report = JSON.parse(await file.text()); }
      catch { throw new Error('请检查文件是否为有效的 JSON 回执。'); }
      if (!active()) return;
      const result = receiptPreview(report, data.shots);
      pending = { project_id: projectId, episode_seq: data.episode_seq, shots: result.shots, report };
      preview.innerHTML = result.html;
      preview.scrollIntoView({ block: 'nearest' });
    });
  }
  function saveLink(id) {
    const value = q(`[data-pcost-link="${id}"]`).value;
    const row = data.rows.find(r => r.receipt_id === Number(id));
    if (value === '' || !row || !writable) return;
    task(async () => {
      await send('PATCH', `${url}/receipts/${id}`, { revision: row.revision, job_id: Number(value) || null }, opts);
      if (!active()) return;
      await load();
      return '素材关联已更新。';
    }, true);
  }
  function recalculate() {
    const input = q('#pcost-rate');
    if (input.reportValidity()) task(() => load(compositionId, input.value));
  }
  modal.addEventListener('change', ({ target }) => {
    if (busy) return;
    if (target.id === 'pcost-file') {
      importFile(target.files?.[0]);
      target.value = '';
    } else if (target.id === 'pcost-version') {
      const version = Number(target.value);
      target.value = compositionId;
      task(() => load(version));
    } else if (target.id === 'pcost-filter') {
      filter = target.value;
      limit = 40;
      render();
      q('#pcost-filter').focus();
    } else if (target.dataset.pcostLink) {
      q(`[data-pcost-save="${target.dataset.pcostLink}"]`).disabled = !target.value;
    }
  });
  modal.addEventListener('click', ({ target }) => {
    if (target.id === 'pcost-close') return close();
    if (busy) return;
    if (target.id === 'pcost-refresh') task(() => load(data ? compositionId : null));
    if (target.id === 'pcost-open') q('#pcost-file').click();
    if (target.id === 'pcost-cancel') clearPreview();
    if (target.id === 'pcost-apply') recalculate();
    if (target.id === 'pcost-more') { limit += 40; render(); }
    if (target.dataset.pcostSave) saveLink(target.dataset.pcostSave);
    if (target.id === 'pcost-confirm' && pending && writable) task(async () => {
      const result = await send('POST', `${url}/receipts`, pending, opts);
      if (!active()) return;
      filter = 'external';
      await load();
      q('.modal-body').scrollTop = 0;
      return `新增 ${result.added} 条，复用 ${result.reused} 条。`;
    }, true);
  });
  modal.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.id === 'pcost-rate') recalculate();
  });
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', close, { once: true });
  modal.hidden = false;
  task(() => load());
}
