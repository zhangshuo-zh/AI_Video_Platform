import { escapeHtml as esc } from '../util.js';
import { dependencyIndex, dependencyLens } from '../ui/dependency-graph.js';

const alerts = ['failed', 'attention', 'waiting_review'];
const priority = [...alerts, 'running', 'ready', 'blocked'];
const done = n => ['completed', 'skipped'].includes(n.status);
const stage = n => n.node_key.replace(/#s\d+$/, '');
const rank = n => priority.includes(n.status) ? priority.indexOf(n.status) : priority.length;
const urgent = nodes => nodes.reduce((a,b) => rank(a) <= rank(b) ? a : b);
const name = n => (n.label || n.node_key).replace(/ · 镜 \d+$/, '');
const tag = n => n.shot_seq ? `第 ${n.shot_seq} 镜` : n.fan_out === 'shot' ? '逐镜' : '整集';
const describe = n => `<b>${esc(name(n))}</b><span>${tag(n)}${n.status_label ? ' · ' + esc(n.status_label) : ''}</span>`;

export function templateNodes(template) {
  return template.nodes.map(n => ({ ...n, node_key: n.key, node_type: n.type }));
}

export function flowMap(nodes, selected, live = false) {
  if (!nodes?.length) return '';
  const graph = dependencyIndex(nodes);
  const chosen = graph.byKey.get(selected) || (live ? urgent(nodes)
    : nodes.find(n => n.shot_id || n.fan_out === 'shot') || nodes[0]);
  const stages = new Map();
  for (const n of nodes) {
    if (!stages.has(stage(n))) stages.set(stage(n), []);
    stages.get(stage(n)).push(n);
  }
  const clusters = [];
  for (const group of stages.values()) {
    const kind = group[0].shot_id || group[0].fan_out === 'shot' ? '逐镜制作'
      : clusters.some(g => g.kind === '逐镜制作') ? '汇合交付' : '制作准备';
    if (clusters.at(-1)?.kind !== kind) clusters.push({ kind, groups: [] });
    clusters.at(-1).groups.push(group);
  }
  const buttons = group => {
    const target = group.find(n => chosen.shot_id && n.shot_id === chosen.shot_id) || urgent(group);
    const on = stage(target) === stage(chosen);
    const top = urgent(group);
    return `<button type="button" data-graph-key="${esc(target.node_key)}" aria-pressed="${on}" class="flow-step" data-state="${esc(top.status || '')}">
      <b>${esc(name(target))}</b>${live ? `<small>${group.length > 1 ? group.filter(done).length + '/' + group.length + ' · ' : ''}${esc(top.status_label)}</small>` : ''}</button>`;
  };
  const peers = stages.get(stage(chosen));
  const affected = graph.reachable(chosen.node_key);
  const waiting = [...affected].filter(k => graph.byKey.get(k).status === 'blocked').length;
  const concerned = nodes.filter(n => alerts.includes(n.status));
  return `<section class="flow-map" data-current-node="${esc(chosen.node_key)}">
    ${live && concerned.length ? `<div class="flow-alerts"><b>待处理 · ${concerned.length}</b>
      <div>${concerned.slice().sort((a,b) => rank(a)-rank(b)).map(n =>
        `<button type="button" class="btn sm" data-graph-key="${esc(n.node_key)}" data-state="${esc(n.status)}" aria-pressed="${chosen===n}">${esc(n.label)} · ${esc(n.status_label)}</button>`).join('')}</div></div>` : ''}
    <div class="flow-stages">${clusters.map(c =>
      `<div><span>${c.kind}</span><div>${c.groups.map(buttons).join('')}</div></div>`).join('')}</div>
    ${live && peers.length > 1 ? `<div class="flow-peers" aria-label="选择镜头">${peers.map(n =>
      `<button type="button" class="btn sm" data-graph-key="${esc(n.node_key)}" data-state="${esc(n.status || '')}" aria-pressed="${chosen===n}">${tag(n)}${live ? ' · ' + esc(n.status_label) : ''}</button>`).join('')}</div>` : ''}
    ${dependencyLens(graph, chosen.node_key, describe)}
    <div class="flow-foot"><span>影响后续 ${affected.size} 个节点${live ? ' · 其中 ' + waiting + ' 个等待前置' : ''}</span>
      <span>${chosen.depends_on.length > 1 ? '全部前置通过后继续' : '点选节点查看依赖'}</span></div>
  </section>`;
}

export function bindFlowMap(host, entries, update) {
  host.addEventListener('click', e => {
    const button = e.target.closest('[data-graph-key]');
    if (!button) return;
    const key = button.dataset.graphKey;
    const box = button.closest('[data-flow]');
    const rows = entries(box.dataset.flow);
    const item = rows?.find(n => n.node_key === key);
    if (!item) return;
    const live = !!item.status;
    box.innerHTML = flowMap(rows, key, live);
    const current = box.querySelector('.flow-peers [aria-pressed=true], .flow-step[aria-pressed=true]');
    const shot = box.querySelector('.flow-peers [aria-pressed=true]');
    (shot || current)?.focus({ preventScroll: true });
    if (shot) shot.parentNode.scrollLeft = shot.offsetLeft - shot.parentNode.clientWidth / 2;
    update?.(item);
  });
}
