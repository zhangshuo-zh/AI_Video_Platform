import { ASSET_KIND_LABELS } from '../enums.js';
import { api } from '../api.js';
import { escapeHtml } from '../util.js';

const describe = c => `${ASSET_KIND_LABELS[c.kind]} · ${c.name} · ${c.id < 0 ? '本批新建' : c.scope === 'project' ? '本项目' : '公共'} ${c.id > 0 ? '#' + c.id : ''}（${c.via === 'alias' ? '别名' : '名称'}）`;
const location = hit => `第 ${hit.seq || '?'} 镜 · ${hit.token}`;

export function matchPreview(panel, runId, active, update) {
  let plan, request, timer;
  const chosen = new Map();
  const conflicts = () => plan?.matches.filter(h => h.candidates.length > 1) || [];
  const ready = () => Boolean(plan) && conflicts().every((h, i) =>
    h.candidates.some(c => c.id === Number(panel.querySelector(`[data-match="${i}"]`)?.value)));
  function render() {
    const many = conflicts(), single = plan.matches.filter(h => h.candidates.length === 1);
    panel.innerHTML = `${many.length ? `<strong>${many.length} 处重名，请选择要关联的资产</strong>` : ''}
      ${many.map((h, i) => `<label class="match-row">${escapeHtml(location(h))}
        <select class="ctl sm" data-match="${i}" required>
        <option value="">请选择</option>
        ${h.candidates.map(c => `<option value="${c.id}">${escapeHtml(describe(c))}</option>`).join('')}
        </select></label>`).join('')}
      ${single.length ? `<details><summary>自动匹配 ${single.length} 处</summary>
        ${single.map(h => `<div class="hint">${escapeHtml(location(h))} → ${escapeHtml(describe(h.candidates[0]))}</div>`).join('')}
      </details>` : many.length ? '' : '<small>当前所选镜头没有命中已有资产</small>'}`;
    panel.querySelectorAll('[data-match]').forEach((el, i) => {
      const key = JSON.stringify(many[i]);
      el.value = chosen.get(key) || '';
      el.onchange = () => { chosen.set(key, el.value); update(); };
    });
    update();
  }
  function scan(payload) {
    request?.abort();
    clearTimeout(timer);
    plan = null;
    panel.textContent = payload.item_ids.length ? '正在核对资产…' : '';
    if (!payload.item_ids.length) return;
    request = new AbortController();
    const { signal } = request;
    timer = setTimeout(async () => {
      if (!active() || !panel.isConnected) return;
      try {
        const data = await api.extractMatches(runId, payload, signal);
        if (signal.aborted || !panel.isConnected || !active()) return;
        plan = data;
        render();
      } catch (err) {
        if (signal.aborted || !panel.isConnected) return;
        panel.innerHTML = `${escapeHtml(err.message)} <button type="button" class="btn xs">重新匹配</button>`;
        panel.querySelector('button').onclick = () => scan(payload);
      }
    }, 90);
  }
  return { ready, scan, fields: () => ({
    match_digest: plan.digest,
    bindings: conflicts().map(({ item_id, token, kind }, i) =>
      ({ item_id, token, kind, asset_id: Number(panel.querySelector(`[data-match="${i}"]`).value) })),
  }) };
}
