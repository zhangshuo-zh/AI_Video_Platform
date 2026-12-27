/** 编排目标、模型预览及一次性授权。模板仅提供文字，路线和审批档位以服务端为准。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { takeAgentPrefill } from '../navstate.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { attemptFor } from '../studio/attempts.js';
import { offerDraft, tabDraft, textDraft } from '../studio/drafts.js';
import { bindModalDismiss, escapeHtml as esc, openModal } from '../util.js';

function createModal(episodes, policies, title) {
  return `<div class="modal ui-dialog ui-form" id="ag-modal" hidden role="dialog" aria-modal="true"
    aria-labelledby="ag-title">
    <div class="modal-box" tabindex="-1">
      <div class="modal-head neutral" id="ag-title">新建编排任务
        <span>${esc([projectLabel(store.current, store.projects) || '当前项目', title].filter(Boolean).join(' · '))}</span></div>
      <div class="modal-body">
        <div class="ae-label"><label class="field-required modal-label" for="ag-goal">任务目标</label>
          <span class="modal-meta" id="ag-count"></span></div>
        <textarea class="ctl" id="ag-goal" aria-required="true" aria-describedby="ag-count" minlength="4" rows="3"
          placeholder="例：盘点当前集缺少的角色，并为每个角色起草一段履历"></textarea>
        <div class="ae-grid">
          <div><label class="modal-label" for="ag-ep">作用范围</label>
            <select class="ctl" id="ag-ep">
              <option value="">整个项目</option>
              ${episodes.map(e=>`<option value="${e.id}">第 ${e.seq} 集${e.title?' · '+esc(e.title):''}</option>`).join('')}
            </select>
          </div>
          <div><label class="modal-label" for="ag-scene">生产场景</label>
            <select class="ctl" id="ag-scene">
              <option value="">默认文本通道</option>
              ${policies.map(p=>`<option value="${esc(p.scene_key)}">${esc(p.scene_label)}${p.enabled?'':'（待配置）'}</option>`).join('')}
            </select>
          </div>
          <div><label class="modal-label" for="ag-valid">审批有效期</label>
            <select class="ctl" id="ag-valid"></select>
          </div>
        </div>
        <div class="ae-preview">
          <div class="ae-label"><strong>规划路线</strong><button type="button" class="btn sm" id="ag-retry" hidden>重新读取</button></div>
          <p id="ag-route" role="status"></p>
          <label id="ag-cloud-line" for="ag-cloud" hidden>
            <input type="checkbox" id="ag-cloud" aria-describedby="ag-route">
            <span>已核对数据和费用，同意本次云端规划。</span>
          </label>
        </div>
        <p class="modal-meta ae-note">发起后先在生成中心创建规划作业。计划就绪后，只读步骤自动执行，付费或写入步骤需在审核中心审批。</p>
        <p class="bar bad" id="ag-modal-err" role="alert" hidden></p>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn ghost" data-ag-close>取消</button>
        <button type="button" class="btn primary" data-ag-submit disabled>发起任务</button>
      </div>
    </div>
  </div>`;
}

function selectScope(range, episode) {
  range.value = episode ? String(episode) : '';
  if (episode && !range.value) {
    // 已删除的分集不能悄悄扩大为整个项目。
    const missing = new Option('原分集不可用，请另选范围', 'missing');
    missing.disabled = true;
    range.add(missing, 0);
    range.value = 'missing';
  }
}

export function mountAgentEditor(root, signal, projectId, templates) {
  const slot = root.querySelector('#ag-modal-slot');
  const owner = store.user;
  const prefill = takeAgentPrefill();
  const valid = () => slot?.isConnected && !signal?.aborted && projectId === store.currentId &&
    owner === store.user && store.can('job:submit');
  if (!valid()) return;

  let opening = false;
  async function open(preset, source) {
    if (!valid() || opening || slot.querySelector('#ag-modal')) return;
    opening = true;
    slot.innerHTML = '<p class="ae-wait" role="status">正在读取分集和规划路线…</p>';
    source?.setAttribute('aria-busy', 'true');
    const {goal = '', episode_id: episode, id, title} = preset;
    const qs = queryFor(projectId, episode, goal, '');
    try {
      const [episodes, policies, options] = await Promise.all([
        api.episodes(projectId, {signal}),
        store.can('system:config') ? api.modelPolicies({signal}) : {items: []},
        api.agentPlanOptions(qs, {signal}),
      ]);
      if (!valid()) return;
      slot.innerHTML = createModal(episodes, policies.items || [], title);
      const modal = slot.querySelector('#ag-modal');
      modal.querySelector('#ag-goal').value = goal;
      selectScope(modal.querySelector('#ag-ep'), episode);
      const kind = id || (goal ? 'preset' : 'new');
      bindModal(modal, {projectId, signal, valid, options, initialQuery: qs, kind, source});
    } catch (e) {
      if (!valid()) return;
      slot.innerHTML = `<div class="ae-wait" role="alert">准备编排失败。${esc(e.message)}
        <button type="button" class="btn sm">重新准备</button></div>`;
      slot.querySelector('button').onclick = () => open(preset, source);
      slot.scrollIntoView({block: 'nearest'});
    } finally {
      opening = false;
      source?.removeAttribute('aria-busy');
    }
  }

  root.addEventListener('click', event => {
    const source = event.target.closest('[data-ag-new],[data-ag-tpl],[data-ag-replan]');
    if (!source || source.disabled) return;
    if (source.hasAttribute('data-ag-replan')) {
      const run = Number(source.closest('#ag-run-detail')?.dataset.runId);
      if (!Number.isSafeInteger(run) || run <= 0) return;
      const episode = source.dataset.agEpisode ?? store.currentEpisodeId;
      open({goal: source.dataset.agReplan, episode_id: episode, title: `重新规划 · 任务 #${run}`, id: `replan-${run}`}, source);
      return;
    }
    const tpl = templates.find(t => t.id === source.dataset.agTpl);
    if (tpl || source.hasAttribute('data-ag-new')) open({...tpl, episode_id: store.currentEpisodeId}, source);
  }, {signal});
  if (prefill) {
    const tpl = templates.find(t => t.goal === prefill.goal);
    open({...tpl, ...prefill});
  }
}

function queryFor(projectId, episode, goal, scene) {
  const qs = new URLSearchParams({project_id: String(projectId), goal: goal.trim(), scene_key: scene});
  if (episode) qs.set('episode_id', String(episode));
  return qs.toString();
}

function bindModal(modal, {projectId, signal, valid, options, initialQuery, kind, source}) {
  const field = id => modal.querySelector('#ag-' + id);
  const goal = field('goal'), episode = field('ep'), scene = field('scene'), period = field('valid');
  const line = field('route'), cloud = field('cloud'), cloudLine = field('cloud-line');
  const submit = modal.querySelector('[data-ag-submit]'), cancel = modal.querySelector('[data-ag-close]');
  const error = field('modal-err'), retry = field('retry');
  const active = () => valid() && modal.isConnected && !modal.hidden;
  const query = () => queryFor(projectId, episode.value, goal.value, scene.value);
  let preview, timer, request, busy = false;

  // 保留模板各自的文字与范围，恢复时路线重新预览，绝不保存授权。
  const originalGoal = goal.value;
  const saved = tabDraft('agent-goal', projectId, episode.value, kind);
  function restoreScope(value) {
    if (value?.episode !== undefined) selectScope(episode, value.episode);
    for (const [el, target] of [[scene, value?.scene], [period, value?.valid]]) {
      if ([...el.options].some(o => o.value === target)) el.value = target;
    }
  }
  const draft = textDraft({
    box: {
      read: saved.read,
      write: value => saved.write(value && {...value, episode: episode.value, scene: scene.value, valid: period.value}),
    },
    fields: [goal], signal, host: modal.querySelector('.modal-body'),
    restored() {
      restoreScope(saved.read());
      update(180);
    },
  });
  // 旧版模板、重新规划均未区分来源。保留手动恢复入口，不自动归到某条任务。
  const replan = kind.startsWith('replan-');
  if ((kind === 'new' || replan) && !saved.read()) {
    const legacy = tabDraft('agent-goal', projectId, episode.value, replan ? 'replan' : 'preset');
    const previous = legacy.read();
    const text = previous?.[goal.id];
    if (typeof text === 'string' && text) {
      const message = replan
        ? '旧版重新规划草稿来源任务不明。恢复后请核对目标、分集和审批时限。'
        : '本标签页有旧版模板的文字，恢复后请重新核对作用范围。';
      const offer = offerDraft(modal.querySelector('.modal-body'), () => {
        if (replan) restoreScope(previous);
        goal.value = text;
        goal.dispatchEvent(new Event('input'));
        if (saved.read()?.[goal.id] === text) legacy.write(null);
        goal.focus();
      }, () => { legacy.write(null); }, message);
      goal.addEventListener('input', () => offer.remove(), {once: true});
    }
  }

  function setPeriods(data) {
    if (!data.approval_choices?.length) return;
    const selected = period.value;
    period.replaceChildren(...data.approval_choices.map(r => new Option(r.label, r.seconds)));
    period.value = [...period.options].some(o => o.value === selected) ? selected : String(data.default_valid_seconds);
    if (!period.value) period.selectedIndex = 0;
  }
  function setBusy(flag) {
    busy = flag;
    submit.textContent = flag ? '正在发起…' : '发起任务';
    submit.disabled = flag || !preview;
    const fields = [goal, episode, scene, period, cloud, cancel, retry, ...modal.querySelectorAll('[data-draft-action]')];
    for (const el of fields) el.disabled = flag;
  }
  function cancelRead() {
    clearTimeout(timer);
    request?.abort();
  }
  function close() {
    if (busy && active()) return;
    draft.dispose();
    cancelRead();
    signal?.removeEventListener('abort', close);
    modal.hidden = true;
    modal.remove();
  }
  function problem(message, target = error) {
    error.textContent = message;
    error.hidden = false;
    target.scrollIntoView({block: 'nearest'});
    if (target === cloud) cloud.focus({preventScroll: true});
  }

  async function read(qs, data) {
    const own = new AbortController();
    request = own;
    try {
      const out = data || await api.agentPlanOptions(qs, {signal: own.signal});
      if (!active() || own.signal.aborted || qs !== query()) return;
      const r = out.route || {};
      if (!data) setPeriods(out);
      if (!r.ok || !period.value) {
        line.textContent = !r.ok ? (r.reason || '暂未找到可用的文本通道。') : '审批有效期读取失败。';
        retry.hidden = false;
        return;
      }
      const name = [r.provider, r.model].filter(Boolean).join(' / ');
      const needsCloud = !!(r.needs_cloud_confirm || out.needs_cloud_confirm || r.backend === 'cloud');
      line.innerHTML = `算这次计划会走 <b>${needsCloud ? '云端' : '本地'} · ${esc(name)}</b>
        <span>${esc(r.data_out || '')}</span><span>${esc(r.cost_note || '')}</span>
        ${r.suggestion ? `<span>场景建议 ${esc(r.suggestion)}，实际沿用默认文本通道。</span>` : ''}`;
      cloudLine.hidden = !needsCloud;
      preview = {qs, needsCloud, period: period.value};
    } catch (e) {
      if (own.signal.aborted || !active()) return;
      line.textContent = '路线读取失败。' + e.message;
      retry.hidden = false;
    } finally {
      if (!own.signal.aborted && active()) submit.disabled = busy || !preview;
    }
  }

  function update(delay = 0, data) {
    cancelRead();
    preview = null;
    cloud.checked = false;
    cloudLine.hidden = error.hidden = retry.hidden = true;
    submit.disabled = true;
    const length = [...goal.value.trim()].length;
    field('count').textContent = `${length} / 2000 字符`;
    if (episode.value === 'missing') {
      line.textContent = '原分集不可用，请重新选择作用范围。';
    } else if (length < 4) {
      line.textContent = '请用至少 4 个字符写清楚任务目标，填写后将显示可用的执行路线。';
    } else if (length > 2000) {
      line.textContent = '目标超过 2000 个字符，请缩短后再提交。';
    } else {
      line.textContent = '正在核对规划路线与费用…';
      const qs = query();
      if (delay) timer = setTimeout(() => read(qs), delay);
      else void read(qs, data);
    }
  }

  setPeriods(options);
  signal?.addEventListener('abort', close, {once: true});
  cancel.onclick = close;
  bindModalDismiss(modal, close);
  openModal(modal, matchMedia('(pointer:coarse)').matches ? modal.querySelector('.modal-box') : goal, source);
  goal.addEventListener('input', () => update(180));
  for (const el of [episode, scene, period]) el.addEventListener('change', () => {
    if (goal.value !== originalGoal) draft.save();
    update();
  });
  retry.onclick = () => update();
  cloud.onchange = () => { error.hidden = true; };
  submit.onclick = async () => {
    if (busy || !active()) return;
    if (!preview || preview.qs !== query() || preview.period !== period.value) {
      update();
      return;
    }
    if (preview.needsCloud && !cloud.checked) {
      problem('请先确认本次云端规划的数据范围和费用。', cloud);
      return;
    }
    setBusy(true);
    error.hidden = true;
    try {
      const body = {
        project_id: projectId, episode_id: Number(episode.value) || null, goal: goal.value.trim(),
        scene_key: scene.value, approval_valid_seconds: Number(period.value),
        user_confirmed_cloud: preview.needsCloud && cloud.checked,
      };
      const attempt = await attemptFor(body, 'agent');
      if (!active()) return;
      const out = await api.createAgentRun({...body, idempotency_key: attempt.key});
      if (!out?.run?.id) throw Error('未收到运行编号，请先核对智能体运行列表。');
      attempt.clear();
      if (!active()) return;
      // 用户直接提交原模板时，保留尚未选择恢复的文字。
      if (!modal.querySelector('.draft-offer')) draft.clear();
      busy = false;
      close();
      gotoEntry({module: 'agents', sub: 0, param: out.run.id});
    } catch (e) {
      if (!active()) return;
      setBusy(false);
      update();
      problem(e.message);
    }
  };
  update(0, query() === initialQuery ? options : null);
}
