import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { formEstimate } from '../model-submission.js';
import { bindGenerationTools } from './generation-tools.js';
import { dispatchPlan, plannedCost, verifyShots } from './generation-dispatch.js';

function composeLayout(modal) {
  const q = sel => modal.querySelector(sel);
  const form = q('.gen-form');
  modal.classList.add('gp-modal');
  form.insertAdjacentHTML('beforebegin', `<aside class="gp-shots">
    <strong>任务范围</strong><div id="gp-project"></div>
    <select id="gp-episode" aria-label="浏览分集" class="ctl"></select>
    <p class="hint" id="gp-count"></p><div id="gp-list"></div>
    <div role="status" id="gp-receipts"></div></aside>`);
  form.insertAdjacentHTML('afterend','<aside class="gp-tools"></aside>');
  q('#gp-project').append(q('[for="jm-project"]'),q('#jm-project'));
  const prompt = q('[for="jm-prompt"]');
  form.prepend(prompt,prompt.nextElementSibling);
  q('#jm-prompt').placeholder = '写下画面、动作和运镜。每镜可单独编辑。';
  const footer = q('.modal-actions');
  footer.prepend(q('#jm-error'));
  footer.insertAdjacentHTML('afterbegin','<span role="status" id="gp-cost"></span>');
  form.append(q('#jm-link'),q('#jm-hint'));
}

export function bindGenerationPlan(modal, signal, hooks) {
  if (!modal.closest('.gen-desk')) return;
  composeLayout(modal);
  const q = id => modal.querySelector('#' + id);
  const tools = bindGenerationTools(modal,signal,hooks);
  const project = q('jm-project'), episode = q('gp-episode'), prompt = q('jm-prompt');
  const list = q('gp-list'), receipts = q('gp-receipts');
  const err = q('jm-error'), hint = q('gp-count');
  const canRead = store.can('doc:read');
  let request, epoch = 0, rows, selected, locked, activeId, submitted, pending;
  const drafts = new Map();
  const active = () => request && !request.signal.aborted && !modal.hidden && !signal.aborted;
  const invalidate = () => { const c = q('jm-confirm'); if (c) c.checked = false; };
  function cost() {
    if (!active()) return;
    const count = selected.length || 1;
    q('jm-submit').textContent = count > 1 ? `预检 ${count} 镜` : '提交';
    q('gp-cost').textContent = hooks.selectedOption() ? plannedCost(count, hooks.isCloud(),
      hooks.isCloud() && q('jm-qty') ? formEstimate(modal) : null) : '请选择可用模型';
  }
  const sync = () => { if (active()) { tools.sync(); cost(); } };
  const close = () => { request?.abort(); drafts.clear(); epoch++; };
  signal.addEventListener('abort', close, { once:true });
  function paint() {
    hint.textContent = locked ? '来源已固定 · 不改写分镜'
      : selected.length ? `已选 ${selected.length} 镜 · 按勾选顺序提交，点镜头编辑提示词`
        : '未勾选时提交独立作业。勾选可按镜头编排。';
    list.innerHTML = rows.map(s => {
      const index = selected.findIndex(t => s.id === t.id);
      const disabled = locked || submitted.has(s.id);
      return `<div class="gp-shot" data-current="${s.id === activeId}">
        <input type="checkbox" data-gp-check="${s.id}" aria-label="选择第 ${s.seq} 镜" ${index < 0 ? '' : 'checked'} ${disabled ? 'disabled' : ''}>
        <button type="button" data-gp-edit="${s.id}" ${disabled ? 'disabled' : ''}>
          <strong>第 ${s.seq} 镜</strong><small>${submitted.has(s.id) ? '已处理' : index < 0 ? '' : '顺序 ' + (index+1)}</small>
          <span>${esc((s.summary || s.prompt || '待补充提示词').slice(0,80))}</span></button></div>`;
    }).join('') || '<p class="hint">暂无可用镜头</p>';
    cost();
  }
  function focus(row, shotInHeading = false) {
    activeId = row?.id || 0;
    invalidate();
    if (!locked) {
      hooks.link(row ? { episodeId:row.episode_id, shotId:row.id } : null);
      q('jm-link').textContent = selected.length > 1 ? '逐镜提示词 · 模型、参数和已填写的参考图由整组共用。' : '';
      prompt.value = drafts.get(activeId) ?? (row?.prompt || row?.summary || '');
      prompt.dispatchEvent(new Event('input', { bubbles:true }));
    }
    modal.querySelector('[for="jm-prompt"]').textContent = row && !shotInHeading ? `第 ${row.seq} 镜提示词` : '提示词';
    tools.related(row);
    paint();
  }
  prompt.addEventListener('input', () => {
    if (active() && !locked) drafts.set(activeId,prompt.value);
    invalidate();
  });
  for (const name of ['input','change']) q('jm-cost').addEventListener(name,cost);
  list.onclick = e => {
    const btn = e.target.closest('[data-gp-check],[data-gp-edit]');
    if (!btn || btn.disabled || locked) return;
    const row = rows.find(s => s.id === Number(btn.dataset.gpCheck || btn.dataset.gpEdit));
    if (!row || submitted.has(row.id)) return;
    if (btn.dataset.gpCheck && !btn.checked) {
      selected = selected.filter(s => s.id !== row.id);
      focus(selected.find(s => s.id === activeId) || selected[0]);
    } else {
      if (!selected.some(s => s.id === row.id)) selected.push(row);
      focus(row);
    }
    list.querySelector(`[${btn.dataset.gpCheck ? 'data-gp-check' : 'data-gp-edit'}="${row.id}"]`)?.focus({ preventScroll:true });
  };

  async function loadShots(source) {
    const eid = Number(episode.value);
    const version = ++epoch;
    rows = selected = [];
    if (!locked) focus(null);
    list.textContent = '正在读取分镜…';
    if (!eid) { list.textContent = '暂无分镜'; return; }
    try {
      const shots = await api.shots(eid, { signal:request.signal });
      if (!active() || epoch !== version) return;
      rows = locked ? shots.filter(s => s.id === source?.shotId) : shots;
      if (locked && source?.shotSource && rows[0]?.revision !== source.shotSource.revision) {
        list.textContent = '分镜已变化，请返回原镜重新核对。';
        return;
      }
      if (locked) { selected = rows.slice(); focus(rows[0], !!source?.shotSource); }
      else paint();
    } catch { if (active() && epoch === version) list.textContent = '分镜暂时不可用，请重新选择分集。'; }
  }
  episode.onchange = () => loadShots();

  async function start(source) {
    close();
    request = new AbortController();
    const version = epoch;
    const pid = Number(project.value);
    locked = Boolean(source?.modelTrial || source?.shotId || source?.episodeId || source?.rework || source?.segmentSource);
    project.disabled = locked;
    episode.disabled = locked || !canRead;
    activeId = 0;
    rows = selected = [];
    submitted = new Set();
    pending = false;
    receipts.textContent = '';
    modal.querySelector('[for="jm-prompt"]').textContent = '提示词';
    episode.replaceChildren();
    drafts.set(0,prompt.value);
    tools.reset(request.signal, Boolean(source?.segmentSource));
    if (source?.copied) q('jm-hint').textContent = `复用 #${source.copied} 的提示词和普通参数。请重新核对图片、模型和费用。`;
    invalidate();
    cost();
    hint.textContent = '';
    if (source?.modelTrial) {
      episode.hidden=true;
      hint.textContent='模型试用 · 不关联分镜';
      list.textContent='提交后可回模型中心刷新记录，比较本项目的实际输出。';
      return;
    }
    episode.hidden=false;
    list.textContent = canRead ? '正在读取分集…' : '当前权限仅可提交独立作业。';
    if (!canRead || !pid) return;
    try {
      const all = await api.episodes(pid, { signal:request.signal });
      if (!active() || epoch !== version) return;
      const target = source?.episodeId || (pid === store.currentId && store.currentEpisodeId);
      episode.innerHTML = all.map(ep => `<option value="${ep.id}" ${ep.id === target ? 'selected' : ''}>第 ${ep.seq} 集 · ${esc(ep.title)}</option>`).join('');
      await loadShots(source);
    } catch { if (active() && epoch === version) list.textContent = '分集读取失败，关闭后重试。'; }
  }

  function changeProject() {
    if (locked) return;
    hooks.clearInputs();
    prompt.value = '';
    err.textContent = q('jm-hint').textContent = '';
    hooks.link(null);
    q('jm-template').value = '';
    void start();
  }

  async function beforeSubmit(body) {
    if (hooks.invalidRoute()) throw new Error('原模型已不可用，请重新选择模型。');
    if (locked || !selected.length) return false;
    if (selected.length === 1) {
      await verifyShots(body.episode_id,selected);
      body.expected_shot_revision = selected[0].revision;
      return !active();
    }
    // 默认模型在确认时解析成显式路线，避免下一镜跟随变化中的系统设置。
    const option = hooks.selectedOption();
    if (!body.execution_mode && option) {
      body.execution_mode = option.backend;
      body.provider_code = option.provider;
      body.model_code = option.model;
      const instance = Number(q('jm-comfy-instance')?.value);
      if (option.provider === 'comfyui' && instance > 0) body.engine_instance_id = instance;
    }
    if (!body.model_code || !body.provider_code || !body.execution_mode) {
      throw new Error('批量提交前，请在「模型比选」中明确选定路线。');
    }
    const shots = selected.map(s => ({ ...s, prompt:drafts.get(s.id) ?? (s.prompt || s.summary) }));
    const events = [];
    const progress = text => { if (active()) err.textContent = text; };
    try {
      await dispatchPlan({ body, shots, scope:modal, active, progress, receipt(shot, job, error) {
        if (job || error.outcomeUnknown) submitted.add(shot.id);
        pending = Boolean(error?.outcomeUnknown);
        const label = job ? '已入队 #' + job.id : pending ? '结果不明，先核对原单' : '提交失败 · ' + error.message;
        events.push(`第 ${shot.seq} 镜 · ${label}`);
        receipts.textContent = events.join('\n');
      }});
    } finally {
      progress('');
      if (events.length && active()) {
        selected = selected.filter(s => !submitted.has(s.id));
        focus(selected[0]);
        if (pending || !selected.length) {
          modal.querySelector('.gen-form').inert = true;
          modal.querySelector('.gp-shots').inert = true;
          modal.querySelector('.gp-tools').inert = true;
          q('jm-submit').hidden = true;
          q('jm-cancel').textContent = '返回队列';
          q('gp-cost').textContent = pending ? '已停止 · 核对结果后再继续' : `已提交 ${shots.length} 项`;
        } else progress('已停止，已入队的镜头不会再次提交。');
        await hooks.refresh();
      }
    }
    return true;
  }
  return { start(source) {
    for (const child of modal.querySelectorAll('.modal-body > *')) child.inert = false;
    q('jm-submit').hidden = false;
    void start(source);
  }, sync, close, changeProject, beforeSubmit, blocked:() => pending || q('jm-submit').hidden };
}
