/** 一次打开对应一个独立草稿。编辑后必须等本次预演成功才能发起。 */
import { newSubmissionKey } from '../submission.js';
import { api } from '../api.js';
import { bindModalDismiss, escapeHtml as esc } from '../util.js';
import { gotoEntry } from '../goto.js';
import { dependencyIndex } from '../ui/dependency-graph.js';
import { bindFlowMap, flowMap } from './pipeline-map.js';
import { pipelineBudget } from './pipeline-budget.js';

const sequences = { parallel: '并行', proof: '首镜先审', serial: '逐镜串行' };
const blank = () => ({ shot_ids: null, shot_dependencies: {}, hourly_fen: null, seconds_per_job: {} });

function setSequence(plan, mode, shots) {
  const ids = shots.filter(s => !plan.shot_ids || plan.shot_ids.includes(s.id)).map(s => s.id);
  const waits = {};
  if (mode !== 'parallel') {
    ids.slice(1).forEach((id,i) => { waits[id] = [mode === 'proof' ? ids[0] : ids[i]]; });
  }
  plan.shot_dependencies = waits;
}

function shotEditor(info, draft) {
  const { plan, mode } = draft;
  const all = info.available_shots || [];
  if (!all.length) return '';
  const selected = all.filter(s => !plan.shot_ids || plan.shot_ids.includes(s.id));
  const current = selected.find(s => s.id === draft.target) || selected[0];
  draft.target = current.id;
  const waits = plan.shot_dependencies;
  const graph = dependencyIndex(selected, s => s.id, s => waits[s.id]);
  const downstream = graph.reachable(current.id);
  const possible = info.nodes?.some(n => n.shot_id);
  return `<section class="flow-edit">
    <header><b>镜头编排 · ${selected.length}/${all.length} 镜</b>
      <span>${info.allow_subset ? '勾选参与制作的镜头' : '整集交付，保留全部镜头'}</span></header>
    <div class="flow-rail">${all.map(s => {
      const on = selected.includes(s);
      return `<span class="flow-shot" title="${esc(s.summary || '')}">
        ${info.allow_subset ? `<input type="checkbox" aria-label="制作第 ${s.seq} 镜" data-include="${s.id}" ${on ? 'checked' : ''} ${on && selected.length===1 ? 'disabled' : ''}>` : ''}
        <button type="button" data-target-shot="${s.id}" ${on ? '' : 'disabled'} aria-pressed="${s===current}">第 ${s.seq} 镜</button></span>`;
    }).join('')}</div>
    ${possible && selected.length > 1 ? `<div class="flow-modes">
      ${Object.entries(sequences).map(([k,label]) =>
        `<button type="button" class="btn sm" data-sequence="${k}" aria-pressed="${mode===k}">${label}</button>`).join('')}
      <span>${mode === 'custom' ? '自定义 · ' : ''}前镜末节点通过后才派发，素材各自独立</span></div>
    <div class="flow-rail"><b>第 ${current.seq} 镜等待</b>
      ${selected.filter(s => s !== current).map(s =>
        `<button type="button" class="btn sm" data-wait-for="${s.id}" aria-pressed="${(waits[current.id] || []).includes(s.id)}"
          ${downstream.has(s.id) ? 'disabled title="此镜已依赖当前镜头，反向连接会造成循环"' : ''}>第 ${s.seq} 镜${downstream.has(s.id) ? ' · 下游' : ''}</button>`).join('')}
      <small>${waits[current.id]?.length ? '点击已选镜头可解除等待' : '无跨镜等待'}</small></div>` : ''}
  </section>`;
}

export function pipelineDialog(epOptions, tplOptions) {
  return `<div class="modal flow-dialog" id="pl-modal" hidden role="dialog" aria-modal="true" aria-label="编排生产运行" data-fluid-picks>
    <div class="modal-box">
      <div class="modal-head neutral"><strong>编排生产运行</strong>
        <label>分集<select id="pl-ep" class="ctl">${epOptions || '<option value="">尚未创建分集</option>'}</select></label>
        <label>流程<select id="pl-tpl" class="ctl">${tplOptions || '<option value="">没有可用模板</option>'}</select></label>
      </div>
      <div class="modal-body"><div class="flow-editor-grid">
        <div><div data-shot-editor></div><div data-flow="draft"></div></div>
        <aside><div data-estimate></div><div class="pl-pre" id="pl-pre"></div></aside>
      </div></div>
      <div class="modal-actions">
        <div role="status" id="pl-modal-err"></div>
        <button class="btn" data-preview-again>刷新预演</button>
        <button class="btn" data-pl-cancel>取消</button>
        <button class="btn primary" disabled data-pl-ok>开始生产</button>
      </div>
    </div></div>`;
}

export function mountPipelineEditor(root, pid, currentEpisode, preflightHtml, created, signal) {
  const modal = root.querySelector('#pl-modal');
  if (!modal) return;
  const q = s => modal.querySelector(s);
  const ep = q('#pl-ep'), tpl = q('#pl-tpl'), ok = q('[data-pl-ok]'), status = q('#pl-modal-err');
  const body = q('.modal-body');
  let draft, request = 0, accepted = null, timer, sending = false;
  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle('pl-err', error);
  }
  function invalidate() {
    clearTimeout(timer);
    accepted = null;
    ok.disabled = true;
    request++;
  }
  function drawEditor() {
    const rail = q('.flow-rail')?.scrollLeft || 0;
    q('[data-shot-editor]').innerHTML = shotEditor(draft.info, draft);
    if (q('.flow-rail')) q('.flow-rail').scrollLeft = rail;
  }
  function focusShot(id) {
    draft.target = id;
    drawEditor();
    const selected = draft.info.nodes?.find(n => n.shot_id === id);
    draft.key = selected?.node_key;
    q('[data-flow]').innerHTML = flowMap(draft.info.nodes, draft.key);
  }
  const valid = index => request === index && !signal?.aborted && modal.isConnected && !modal.hidden;
  async function preview(reset = false) {
    if (sending) return;
    invalidate();
    if (reset) {
      draft = { plan: blank(), mode: 'parallel', info: {}, idem: newSubmissionKey() };
      for (const sel of ['[data-shot-editor]', '[data-flow]', '[data-estimate]', '#pl-pre']) q(sel).replaceChildren();
      body.scrollTop = 0;
    }
    const index = request;
    const episode_id = Number(ep.value), template_id = Number(tpl.value);
    if (!episode_id || !template_id || ep.selectedOptions[0]?.disabled) {
      return message('请选择可生产的分集和模板。已有运行可回监控查看。', true);
    }
    if (q('input:invalid')) return message('耗时需为 1 至 86400 秒的整数，时租需为 0.01 至 100000 元。', true);
    message('正在校验依赖和预算…');
    const payload = { episode_id, template_id, plan: draft.plan };
    try {
      const data = await api.pipelinePreview(pid, payload);
      if (!valid(index)) return;
      const { info } = data;
      draft.info = info;
      const position = body.scrollTop;
      const active = document.activeElement;
      const activeField = active?.matches('[data-unit],[data-rate]') ? active : null;
      drawEditor();
      if (!info.nodes?.some(n => n.node_key === draft.key)) {
        draft.key = info.nodes?.find(n => n.shot_id === draft.target)?.node_key;
      }
      q('[data-flow]').innerHTML = flowMap(info.nodes, draft.key);
      const oldInputs = [...modal.querySelectorAll('[data-unit],[data-rate]')];
      const newBudget = document.createElement('div');
      newBudget.innerHTML = pipelineBudget(info.budget, draft.plan);
      // 使用者可能正在输入小数，不用服务端格式化后的值改写输入框。
      if (activeField) {
        newBudget.querySelectorAll('input').forEach((el,i) => {
          if (oldInputs[i]) el.replaceWith(oldInputs[i]);
        });
      }
      q('[data-estimate]').replaceChildren(newBudget);
      q('#pl-pre').innerHTML = preflightHtml(data);
      if (activeField?.isConnected) activeField.focus({preventScroll:true});
      body.scrollTop = position;
      if (data.can_start && info.preview_version) {
        accepted = { ...payload, preview_version: info.preview_version, idempotency_key: draft.idem };
        ok.disabled = false;
        message(`${info.shots} 镜 · ${info.budget.jobs} 次作业 · ${data.warnings.length} 项提醒 · 仅走本地，按依赖执行`);
      } else message(data.blocking[0] || '请先处理预检问题', true);
    } catch (e) {
      if (!valid(index)) return;
      q('[data-flow]').replaceChildren();
      q('#pl-pre').replaceChildren();
      message(e.message || '预演失败，请刷新预演', true);
    }
  }
  function close() {
    if (sending) return;
    invalidate();
    modal.hidden = true;
  }
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', invalidate, { once: true });
  bindFlowMap(q('[data-flow]'), () => draft.info.nodes, item => {
    draft.key = item.node_key;
    if (item.shot_id) { draft.target = item.shot_id; drawEditor(); }
  });
  root.querySelectorAll('[data-new-run]').forEach(button => button.addEventListener('click', () => {
    const options = [...ep.options].filter(o => !o.disabled);
    ep.value = options.find(o => Number(o.value) === currentEpisode)?.value || options[0]?.value || '';
    tpl.value = button.dataset.newRun || root.querySelector('[data-flow-template][aria-pressed=true]')?.dataset.flowTemplate
      || tpl.options[0]?.value || '';
    modal.hidden = false;
    preview(true);
  }));
  modal.addEventListener('change', e => {
    if (e.target === ep || e.target === tpl) return preview(true);
    if (!e.target.matches('[data-include]')) return;
    const ids = [...modal.querySelectorAll('[data-include]:checked')].map(n => Number(n.dataset.include));
    if (!ids.length) { e.target.checked = true; return; }
    const { plan, mode, info } = draft;
    plan.shot_ids = ids;
    if (mode !== 'custom') setSequence(plan, mode, info.available_shots);
    else {
      for (const [id, deps] of Object.entries(plan.shot_dependencies)) {
        const retained = deps.filter(d => ids.includes(d));
        if (!ids.includes(Number(id)) || !retained.length) delete plan.shot_dependencies[id];
        else plan.shot_dependencies[id] = retained;
      }
    }
    drawEditor();
    preview();
  });
  modal.addEventListener('input', e => {
    const el = e.target;
    if (!el.matches('[data-unit],[data-rate]')) return;
    invalidate();
    if (el.hasAttribute('data-rate')) draft.plan.hourly_fen = el.value ? Math.round(Number(el.value)*100) : null;
    else if (el.value) draft.plan.seconds_per_job[el.dataset.unit] = Number(el.value);
    else delete draft.plan.seconds_per_job[el.dataset.unit];
    message('正在重新估算…');
    timer = setTimeout(() => preview(), 300);
  });
  modal.addEventListener('click', e => {
    const button = e.target.closest('button');
    if (sending) return;
    if (e.target === modal || button?.hasAttribute('data-pl-cancel')) return close();
    if (!button) return;
    const d = button.dataset;
    if ('previewAgain' in d) return preview();
    if (d.goto) { close(); gotoEntry(JSON.parse(d.goto)); return; }
    if (d.targetShot) return focusShot(Number(d.targetShot));
    const { plan, info, target } = draft;
    if (d.sequence) {
      draft.mode = d.sequence;
      setSequence(plan, d.sequence, info.available_shots);
    } else if (d.waitFor) {
      const id = Number(d.waitFor);
      const deps = new Set(plan.shot_dependencies[target]);
      if (id === target || !info.available_shots.some(n => n.id === id)) return;
      if (deps.has(id)) deps.delete(id); else deps.add(id);
      if (deps.size) plan.shot_dependencies[target] = [...deps];
      else delete plan.shot_dependencies[target];
      draft.mode = 'custom';
    } else return;
    focusShot(target);
    preview();
  });
  ok.addEventListener('click', async () => {
    if (!accepted || sending || ok.disabled) return;
    const submission = accepted;
    const index = request;
    sending = true;
    ok.disabled = true;
    modal.querySelector('.modal-box').inert = true;
    message('正在发起…');
    try {
      const view = await api.createPipelineRun(pid, submission);
      if (!valid(index)) return;
      sending = false;
      close();
      created(view);
    } catch (e) {
      if (!valid(index)) return;
      invalidate();
      message(e.message || '未能确认运行，请刷新预演或查看运行记录。', true);
    } finally {
      sending = false;
      modal.querySelector('.modal-box').inert = false;
    }
  });
}
