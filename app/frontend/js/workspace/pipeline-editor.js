/** 一次打开对应一组独立草稿。编辑后必须等本次预演成功才能发起。 */
import { attemptFor } from '../studio/attempts.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { bindModalDismiss } from '../util.js';
import { gotoEntry } from '../goto.js';
import { bindFlowMap, flowMap } from './pipeline-map.js';
import { renderBudget } from './pipeline-budget.js';
import { editorDraft, filterRail, included, nodeFacts, shotEditor } from './pipeline-plan.js';

function applySequence(draft, mode) {
  const ids = included(draft).map(s => s.id);
  const waits = {};
  if (mode !== 'parallel') {
    ids.slice(1).forEach((id, i) => { waits[id] = [mode === 'proof' ? ids[0] : ids[i]]; });
  }
  draft.mode = mode;
  draft.plan.shot_dependencies = waits;
}

function selectShots(draft, ids) {
  const { plan, mode } = draft;
  plan.shot_ids = ids;
  if (mode !== 'custom') return applySequence(draft, mode);
  const keep = new Set(included(draft).map(s => s.id));
  for (const [id, deps] of Object.entries(plan.shot_dependencies)) {
    const retained = deps.filter(d => keep.has(d));
    if (!keep.has(Number(id)) || !retained.length) delete plan.shot_dependencies[id];
    else plan.shot_dependencies[id] = retained;
  }
}

function toggleWait(draft, id) {
  const { plan, target } = draft;
  const waits = plan.shot_dependencies;
  const deps = new Set(waits[target]);
  if (deps.has(id)) deps.delete(id); else deps.add(id);
  if (deps.size) waits[target] = [...deps];
  else delete waits[target];
  draft.mode = 'custom';
}

export function pipelineDialog(epOptions, tplOptions) {
  return `<div class="modal flow-dialog" id="pl-modal" hidden role="dialog" aria-modal="true" aria-label="编排生产运行" data-fluid-picks>
    <div class="modal-box">
      <div class="modal-head neutral"><strong>编排生产运行</strong>
        <label>分集<select id="pl-ep" class="ctl">${epOptions || '<option value="">尚未创建分集</option>'}</select></label>
        <label>流程<select id="pl-tpl" class="ctl">${tplOptions || '<option value="">没有可用模板</option>'}</select></label>
      </div>
      <nav class="flow-jumps" aria-label="定位编排区域">
        <button data-plan-jump="shots">镜头</button><button data-plan-jump="nodes">节点</button>
        <button data-plan-jump="cost">估算</button><button data-plan-jump="issues">预检</button>
      </nav>
      <div class="modal-body"><div class="flow-editor-grid">
        <div><div data-shot-editor data-plan-part="shots" tabindex="-1"></div>
          <div data-plan-part="nodes" tabindex="-1"><div data-node-facts></div><div data-flow="draft"></div></div>
        </div>
        <aside><div data-estimate data-plan-part="cost" tabindex="-1"></div>
          <div class="pl-pre" id="pl-pre" data-plan-part="issues" tabindex="-1"></div>
        </aside>
      </div></div>
      <div class="modal-actions">
        <div role="status" id="pl-modal-err"></div>
        <button class="btn" data-preview-again>刷新预演</button>
        <button class="btn" data-pl-cancel>取消</button>
        <button class="btn primary" disabled data-pl-ok>开始生产</button>
      </div>
    </div></div>`;
}

function restoreFocus(host, before) {
  if (!before) return;
  const el = host.querySelector('[data-find-shot]');
  if (before.hasAttribute('data-find-shot') && el) {
    const { selectionStart, selectionEnd } = before;
    el.focus({preventScroll:true});
    el.setSelectionRange(selectionStart, selectionEnd);
    return;
  }
  const attr = ['data-include','data-wait-for','data-target-shot','data-sequence','data-graph-key']
    .find(name => before.hasAttribute(name));
  if (attr) {
    const value = CSS.escape(before.getAttribute(attr));
    const next = host.querySelector(`[${attr}="${value}"]:not(:disabled)`);
    if (next) return next.focus({preventScroll:true});
  }
  host.querySelector('[data-target-shot][aria-pressed=true], .flow-step[aria-pressed=true]')?.focus({preventScroll:true});
}

export function mountPipelineEditor(root, pid, currentEpisode, preflightHtml, created, signal) {
  const modal = root.querySelector('#pl-modal');
  if (!modal) return;
  const q = s => modal.querySelector(s);
  const ep = q('#pl-ep'), tpl = q('#pl-tpl'), ok = q('[data-pl-ok]'), status = q('#pl-modal-err');
  const body = q('.modal-body'), shots = q('[data-shot-editor]'), map = q('[data-flow]');
  const facts = q('[data-node-facts]'), nodes = q('[data-plan-part=nodes]'), estimate = q('[data-estimate]');
  const checks = q('#pl-pre'), issueJump = q('[data-plan-jump=issues]');
  const drafts = new Map();
  let draft, request = 0, accepted = null, timer, sending = false;
  const valid = index => request === index && !signal?.aborted && store.currentId === pid && modal.isConnected && !modal.hidden;

  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle('pl-err', error);
  }
  function invalidBudget(input) {
    message(input.hasAttribute('data-rate')
      ? '模拟时租需为 0.01 至 100000 元，最多两位小数。'
      : `${input.getAttribute('aria-label')}需为 1 至 86400 的整数。`, true);
  }
  function invalidate() {
    clearTimeout(timer);
    accepted = null;
    ok.disabled = true;
    request++;
    // 旧图与旧试算不再代表当前编排，保留输入框供修改。
    nodes.inert = checks.inert = true;
    modal.toggleAttribute('data-edit-stale', true);
    issueJump.textContent = '预检';
    delete issueJump.dataset.level;
    q('[data-plan-jump=nodes]').disabled = issueJump.disabled = true;
  }
  function drawEditor(reveal = false) {
    const focused = shots.contains(document.activeElement) && document.activeElement;
    const scroll = Array.from(shots.querySelectorAll('.flow-rail'), list => list.scrollTop);
    const waits = q('.flow-waits');
    if (waits) draft.waitOpen = waits.open;
    shots.innerHTML = shotEditor(draft);
    const rail = q('[data-scope-rail]');
    if (!rail) return;
    filterRail(rail, draft);
    shots.querySelectorAll('.flow-rail').forEach((list, i) => { list.scrollTop = scroll[i] || 0; });
    if (reveal) {
      const selected = rail.querySelector('[aria-pressed=true]');
      if (selected) rail.scrollTop = selected.offsetTop - (rail.clientHeight - selected.offsetHeight) / 2;
    }
    restoreFocus(shots, focused);
  }
  function describe(item) {
    facts.innerHTML = nodeFacts(item, draft.info.budget);
    draft.key = item?.node_key;
    const unit = q('[data-set-unit]')?.dataset.setUnit;
    estimate.querySelectorAll('[data-unit]').forEach(input =>
      input.closest('.flow-line').toggleAttribute('data-current-unit', input.dataset.unit === unit));
  }
  function drawMap() {
    const rows = draft.info.nodes || [];
    const focused = map.contains(document.activeElement) && document.activeElement;
    const item = rows.find(n => n.node_key === draft.key) || rows.find(n => n.shot_id === draft.target) || rows[0];
    describe(item);
    map.innerHTML = flowMap(rows, draft.key);
    restoreFocus(map, focused);
  }
  function editPlan() {
    drawEditor();
    preview();
  }
  async function preview(reset = false) {
    if (sending || !valid(request)) return;
    invalidate();
    if (reset) {
      if (draft) draft.info = {};
      const key = ep.value + '/' + tpl.value;
      if (!drafts.has(key)) drafts.set(key, editorDraft());
      draft = drafts.get(key);
      for (const el of [shots, map, facts, estimate, checks]) el.replaceChildren();
      body.scrollTop = 0;
    }
    const index = request;
    const episode_id = Number(ep.value), template_id = Number(tpl.value);
    if (!episode_id || !template_id || ep.selectedOptions[0]?.disabled) {
      return message('请选择可生产的分集和模板。已有运行可回监控查看。', true);
    }
    const invalid = q('input:invalid, input[aria-invalid=true]');
    if (invalid) return invalidBudget(invalid);
    message('正在校验依赖和预算…');
    const payload = { episode_id, template_id, plan: structuredClone(draft.plan) };
    try {
      const data = await api.pipelinePreview(pid, payload);
      if (!valid(index)) return;
      const { info } = data;
      draft.info = info;
      const position = body.scrollTop;
      // 别处新加或调序的镜头，可能让服务端认可的旧依赖不再符合所选预设。
      if (info.available_shots && ['proof','serial'].includes(draft.mode)) {
        applySequence(draft, draft.mode);
        if (JSON.stringify(payload.plan.shot_dependencies) !== JSON.stringify(draft.plan.shot_dependencies)) {
          drawEditor(true);
          map.replaceChildren();
          facts.replaceChildren();
          return message('镜头顺序或范围已变化，已按新镜号重排。请刷新预演后再确认。', true);
        }
      }
      drawEditor(reset);
      renderBudget(estimate, info.budget, draft.plan);
      // 切回同一份草稿时恢复尚未修正的数字，不允许旧的合法值代替它发起。
      if (draft.invalid.size) {
        for (const [key, value] of draft.invalid) {
          const field = key === null ? q('[data-rate]') : q(`[data-unit="${CSS.escape(key)}"]`);
          if (!field) continue;
          field.value = value;
          field.setAttribute('aria-invalid', 'true');
        }
        const problem = q('input[aria-invalid=true]');
        if (problem) return invalidBudget(problem);
      }
      drawMap();
      checks.innerHTML = preflightHtml(data);
      const issues = data.blocking.length + data.warnings.length;
      issueJump.textContent = issues ? `预检 ${issues}` : '预检';
      issueJump.dataset.level = data.blocking.length ? 'block' : issues ? 'warn' : 'ok';
      nodes.inert = checks.inert = false;
      q('[data-plan-jump=nodes]').disabled = !info.nodes?.length;
      issueJump.disabled = !checks.childElementCount;
      modal.removeAttribute('data-edit-stale');
      body.scrollTop = position;
      if (data.can_start && !data.blocking.length && info.preview_version && info.budget) {
        accepted = { ...payload, preview_version: info.preview_version };
        ok.disabled = false;
        message(`${info.shots} 镜 · ${info.budget.jobs} 次作业 · ${data.warnings.length} 项提醒 · 仅走本地，按依赖执行`);
      } else message(data.blocking[0] || '请先处理预检问题', true);
    } catch (e) {
      if (!valid(index)) return;
      checks.replaceChildren();
      message(e.message || '预演失败，请刷新预演', true);
    }
  }
  function close() {
    if (sending) return;
    invalidate();
    modal.hidden = true;
    drafts.clear();
  }
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', invalidate, { once: true });
  bindFlowMap(map, () => draft.info.nodes, item => {
    describe(item);
    if (item.shot_id) {
      draft.target = item.shot_id;
      draft.query = '';
      drawEditor(true);
    }
  });
  root.querySelectorAll('[data-new-run]').forEach(button => button.addEventListener('click', () => {
    if (!modal.hidden || sending) return;
    const options = [...ep.options].filter(o => !o.disabled);
    ep.value = options.find(o => Number(o.value) === currentEpisode)?.value || options[0]?.value || '';
    tpl.value = button.dataset.newRun || root.querySelector('[data-flow-template][aria-pressed=true]')?.dataset.flowTemplate
      || tpl.options[0]?.value || '';
    modal.hidden = false;
    preview(true);
  }));
  modal.addEventListener('change', e => {
    if (sending) return;
    if (e.target === ep || e.target === tpl) return preview(true);
    if (!e.target.matches('[data-include]')) return;
    const ids = [...shots.querySelectorAll('[data-include]:checked')].map(n => Number(n.dataset.include));
    if (!ids.length) { e.target.checked = true; return; }
    selectShots(draft, ids);
    editPlan();
  });
  modal.addEventListener('input', e => {
    if (sending) return;
    const el = e.target;
    if (el.matches('[data-find-shot]')) {
      draft.query = el.value;
      return filterRail(q('[data-scope-rail]'), draft);
    }
    if (!el.matches('[data-unit],[data-rate]')) return;
    invalidate();
    el.setAttribute('aria-invalid', String(!el.validity.valid));
    const key = el.dataset.unit ?? null;
    if (!el.validity.valid) draft.invalid.set(key, el.value);
    else {
      draft.invalid.delete(key);
      if (el.hasAttribute('data-rate')) draft.plan.hourly_fen = el.value ? Math.round(Number(el.value)*100) : null;
      else if (el.value) draft.plan.seconds_per_job[el.dataset.unit] = Number(el.value);
      else delete draft.plan.seconds_per_job[el.dataset.unit];
    }
    message('正在重新估算…');
    timer = setTimeout(() => preview(), 300);
  });
  modal.addEventListener('click', e => {
    const button = e.target.closest('button');
    if (sending) return;
    if (e.target === modal || button?.hasAttribute('data-pl-cancel')) return close();
    if (!button || button.disabled) return;
    const d = button.dataset;
    if ('previewAgain' in d) return preview();
    if (d.goto) { close(); gotoEntry(JSON.parse(d.goto)); return; }
    if (d.planJump || d.setUnit) {
      const el = d.setUnit ? q(`[data-unit="${CSS.escape(d.setUnit)}"]`)
        : (d.planJump==='cost' && q('input:invalid, input[aria-invalid=true]')) || q(`[data-plan-part="${d.planJump}"]`);
      if (!el || el.inert) return;
      el.focus({preventScroll:true});
      el.scrollIntoView({block:d.setUnit ? 'center' : 'start', behavior:'instant'});
      return;
    }
    if (d.targetShot) {
      draft.target = Number(d.targetShot);
      draft.key = undefined;
      drawEditor();
      drawMap();
      return;
    }
    if ('scopeOne' in d) {
      draft.query = '';
      selectShots(draft, [draft.target]);
    }
    else if ('scopeAll' in d) selectShots(draft, null);
    else if (d.sequence) applySequence(draft, d.sequence);
    else if (d.waitFor) toggleWait(draft, Number(d.waitFor));
    else return;
    editPlan();
  });
  ok.addEventListener('click', async () => {
    if (!accepted || sending || ok.disabled || !valid(request)) return;
    const submission = accepted;
    const index = request;
    sending = true;
    ok.disabled = true;
    modal.querySelector('.modal-box').inert = true;
    message('正在发起…');
    try {
      const { episode_id, template_id, plan } = submission;
      const attempt = await attemptFor({ project_id: pid, episode_id, template_id, plan }, 'pipeline');
      if (!valid(index)) return;
      const view = await api.createPipelineRun(pid, { ...submission, idempotency_key: attempt.key });
      if (!view?.id || view.project_id !== pid || view.episode_id !== episode_id || view.template_id !== template_id) {
        throw new Error('运行回执与本次编排不符，请先核对运行记录。');
      }
      attempt.clear();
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
