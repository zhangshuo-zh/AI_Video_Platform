/** Shared dependency lookup for a branch editor and a live execution inspector. */
import { escapeHtml as esc } from '../util.js';

export function dependencyIndex(rows, identify = n => n.node_key, dependencies = n => n.depends_on) {
  const byKey = new Map(rows.map(row => [identify(row), row]));
  const next = new Map(rows.map(row => [identify(row), []]));
  const previous = new Map();
  for (const row of rows) {
    const inputs = dependencies(row) || [];
    previous.set(identify(row), inputs);
    for (const key of inputs) next.get(key)?.push(identify(row));
  }
  function reachable(key, links = next) {
    const seen = new Set();
    const queue = [key];
    while (queue.length) {
      const current = queue.pop();
      for (const id of links.get(current) || []) {
        if (seen.has(id)) continue;
        seen.add(id);
        queue.push(id);
      }
    }
    return seen;
  }
  return { byKey, next, previous, reachable };
}

// Keep every predecessor selectable even when hundreds of branches rejoin.
export function dependencyLens(index, key, describe) {
  function links(keys, label, empty) {
    return `<div class="dep-neighbours"><small>${label} · ${keys.length}</small>
      <div>${keys.length ? keys.map(id => {
        const row = index.byKey.get(id);
        return row ? `<button type="button" data-graph-key="${esc(id)}">${describe(row)}</button>`
          : `<span>${esc(id)} · 未找到</span>`;
      }).join('') : `<span>${empty}</span>`}</div></div>`;
  }
  const inbound = index.previous.get(key) || [], outbound = index.next.get(key) || [];
  const arrow = count => `<svg class="dep-wire" aria-hidden="true" viewBox="0 0 40 24">
    ${count ? '<path d="M0 12H36 M30 6L36 12L30 18"/>' : ''}</svg>`;
  return `<div class="dep-lens" role="group" aria-label="节点依赖">
    ${links(inbound, '直接前置', '流程起点')}${arrow(inbound.length)}
    <div class="dep-core"><small>当前节点</small>${describe(index.byKey.get(key))}</div>
    ${arrow(outbound.length)}${links(outbound, '直接下游', '流程终点')}</div>`;
}
