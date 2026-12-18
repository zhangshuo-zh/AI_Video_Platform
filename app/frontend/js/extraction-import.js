/** 本地拆解和在线抽取共用同一组候选审阅交互。 */
import { api } from './api.js';
import { store } from './store.js';
import { readUtf8File } from './text-file.js';

export function extractionImportHtml() {
  return `<button type="button" class="btn sm" id="ex-import-file" aria-describedby="ex-file-hint">载入已有拆解</button>
    <input hidden type="file" id="ex-file" accept=".json,application/json">
    <span id="ex-file-hint" class="hint">JSON ≤ 1 MiB · 仅载入能与本文核对的候选，不调用模型</span>`;
}

export function bindExtractionImport(host, doc, onImported) {
  const pid = store.currentId;
  const input = host.querySelector('#ex-file');
  const button = host.querySelector('#ex-import-file');
  const error = host.querySelector('[data-existing-error]');
  const active = () => input.isConnected && !host.hidden && !host.closest('[hidden]') && store.currentId === pid;
  button.onclick = () => input.click();
  input.onchange = async () => {
    const file = input.files?.[0];
    input.value = '';
    if (!file || button.disabled || !active()) return;
    error.textContent = '';
    button.disabled = true;
    button.textContent = '正在核对原文…';
    try {
      if (file.size > 1024 * 1024) throw new Error('拆解文件最大为 1 MiB，请按分集拆分。');
      const raw = await readUtf8File(file);
      try { JSON.parse(raw); }
      catch { throw new Error('请选择 UTF-8 编码的有效 JSON 拆解文件。'); }
      if (!active()) return;
      const run = await api.extractImportFile(pid, { doc_id: doc.id, base_version: doc.base_version, raw });
      if (active()) await onImported(run);
    } catch (err) {
      if (active()) error.textContent = err.message;
    } finally {
      button.disabled = false;
      button.textContent = '载入已有拆解';
    }
  };
}
