/** 单集编排草稿。勾选决定制作范围，镜号只切换检查对象。 */
import { escapeHtml as esc } from '../util.js';
import { dependencyIndex } from '../ui/dependency-graph.js';

export const editorDraft = () => ({
  plan: { shot_ids: null, shot_dependencies: {}, hourly_fen: null, seconds_per_job: {} },
  mode: 'parallel', info: {}, query: '', invalid: new Map(),
});

export const included = ({ plan, info }) => {
  const ids = plan.shot_ids && new Set(plan.shot_ids);
  return info.available_shots.filter(s => !ids || ids.has(s.id));
};

function sequenceEditor(draft, selected, current) {
  const { mode, plan } = draft;
  const waits = plan.shot_dependencies;
  const graph = dependencyIndex(selected, s => s.id, s => waits[s.id]);
  const downstream = graph.reachable(current.id);
  const links = (waits[current.id] || []).map(id => graph.byKey.get(id)?.seq);
  const first = selected[0].seq;
  const modes = {
    parallel: ['并行', '各镜独立排队，实际并发取决于执行机。'],
    proof: ['首镜先行', `第 ${first} 镜走完逐镜流程后，其余镜头并行。`],
    serial: ['逐镜串行', `从第 ${first} 镜开始，逐一完成后再派下一镜。`],
    custom: ['', '自定义等待。选用预设将替换这些关系。'],
  };
  const summary = links.length
    ? `等待第 ${links.slice(0, 3).join('、')} 镜${links.length > 3 ? '等 ' + links.length + ' 镜' : ''}`
    : '无跨镜等待';
  return `<div class="flow-modes" role="group" aria-label="跨镜顺序">
    ${Object.entries(modes).map(([key, [name]]) => name
      ? `<button type="button" class="btn sm" data-sequence="${key}" aria-pressed="${mode===key}">${name}</button>` : '').join('')}
    <span>${modes[mode][1]}</span>
  </div>
  <details class="flow-waits" ${(draft.waitOpen ?? selected.length <= 8) ? 'open' : ''}>
    <summary>第 ${current.seq} 镜 · ${summary}<span>自定义等待</span></summary>
    <small>点选前置镜头，再点解除。下游镜头会形成循环，已禁选。仅改变顺序，素材仍各自独立。</small>
    <div class="flow-rail" role="group" aria-label="第 ${current.seq} 镜等待">
      ${selected.filter(s => s !== current).map(s =>
        `<button type="button" class="btn sm" data-wait-for="${s.id}" aria-pressed="${(waits[current.id] || []).includes(s.id)}"
          ${downstream.has(s.id) ? 'disabled title="此镜已依赖当前镜头，反向连接会造成循环"' : ''}>第 ${s.seq} 镜${downstream.has(s.id) ? ' · 下游' : ''}</button>`).join('')}
    </div>
  </details>`;
}

export function shotEditor(draft) {
  const { info } = draft;
  const all = info.available_shots || [];
  if (!all.length) return '';
  const selected = included(draft);
  const current = selected.find(s => s.id === draft.target) || selected[0];
  draft.target = current.id;
  const active = new Set(selected);
  return `<section class="flow-edit">
    <header><b>镜头编排 · ${selected.length}/${all.length} 镜</b>
      ${info.allow_subset ? `<div class="flow-scope">
        <button class="btn sm" data-scope-one ${selected.length===1 ? 'disabled' : ''}>仅做第 ${current.seq} 镜</button>
        <button class="btn sm" data-scope-all ${selected.length===all.length ? 'disabled' : ''}>全选本集</button></div>`
        : '<span>整集交付，保留全部镜头</span>'}
      ${all.length > 8 ? `<input class="ctl" type="search" placeholder="镜号或画面摘要" value="${esc(draft.query)}" data-find-shot aria-label="按镜号或画面摘要查找">` : ''}
    </header>
    <div class="flow-rail multi-check" data-scope-rail>${all.map(s => {
      const on = active.has(s);
      return `<span class="flow-shot" title="${esc(s.summary || '')}">
        ${info.allow_subset ? `<input type="checkbox" aria-label="制作第 ${s.seq} 镜" data-include="${s.id}" ${on ? 'checked' : ''} ${on && selected.length===1 ? 'disabled' : ''}>` : ''}
        <button type="button" data-target-shot="${s.id}" ${on ? '' : 'disabled'} aria-pressed="${s===current}">第 ${s.seq} 镜</button></span>`;
    }).join('')}
      <small data-empty-rail hidden>没有匹配镜头，清空搜索可查看全部。</small>
    </div>
    <div class="flow-focus"><b>第 ${current.seq} 镜</b><span>${esc(current.summary || '暂无摘要')}</span>
      ${info.allow_subset ? '<small>勾选参与制作，点镜号查看</small>' : ''}</div>
    ${info.nodes?.some(n => n.shot_id) && selected.length > 1 ? sequenceEditor(draft, selected, current) : ''}
  </section>`;
}

export function filterRail(rail, draft) {
  const term = draft.query.trim().toLowerCase();
  const number = /^(?:#|第)?\s*(\d+)\s*镜?$/.exec(term);
  let found = false;
  rail.querySelectorAll('.flow-shot').forEach((el, i) => {
    const s = draft.info.available_shots[i];
    el.hidden = number ? s.seq !== Number(number[1]) : !(s.summary || '').toLowerCase().includes(term);
    if (!el.hidden) found = true;
  });
  rail.querySelector('[data-empty-rail]').hidden = found;
}

const reviews = {
  human_gate: '需要在审核中心签署剧本或小说正文。',
  image_review: '需要在审核中心签署本镜关键帧。',
  shot_review: '需要在审核中心签署本镜画面。',
  export_review: '需要在审核中心签署整片。',
};
const checks = {
  project_input: '读取项目名称与状态。', episode_input: '读取本集信息和本次制作范围。',
  document_input: '需要可读取的剧本或小说正文。', shot_validate: '核对所选镜头的提示词与时长。',
  asset_validate: '核对镜头引用的资产是否可用。', artifact_validate: '核对上游产物文件是否存在且非空。',
  audio_prepare: '统计本集音频就绪情况，配音仍在音频中心制作。',
  export_prepare: '旧模板中的占位步骤，运行时跳过。', export_validate: '核对成片文件、大小和校验值。',
};

export function nodeFacts(node, budget) {
  if (!node) return '';
  const unit = budget?.items.find(i => i.key === node.node_key.replace(/#s\d+$/, ''));
  const review = reviews[node.node_type];
  const role = unit ? '本地作业' : review ? '人工审核' : '自动检查';
  const note = unit ? `${unit.model ? unit.provider + ' / ' + unit.model : '默认模型未就绪'} · 同一节点共 ${unit.count} 次，参数由模板固定。`
    : review || checks[node.node_type] || '按模板执行。';
  return `<div class="flow-facts" data-node-kind="${esc(node.node_type)}">
    <div><b>${esc(node.label)}</b> · ${role}<small>${esc(note)}</small></div>
    ${unit ? `<button class="btn sm" data-set-unit="${esc(unit.key)}">试算耗时</button>` : ''}
  </div>`;
}
