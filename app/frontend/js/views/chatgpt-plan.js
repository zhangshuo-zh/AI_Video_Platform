import { chatgptUsageHtml, mountChatGPTUsage } from './chatgpt-usage.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { newSubmissionKey } from '../submission.js';
import { tabDraft, textDraft } from '../studio/drafts.js';
import { applyPicks } from '../pick.js';

/**
 * 默认折叠成一行（方案 A，2026-11-24）：这张卡是「发起一次运行」之外的可选起草方式，
 * 原来整块摊在「运行与审批」最上面，把运行列表与待审批挤到了下面。
 * 收起时那一行仍念连接状态；有未取回的草案时默认展开，免得人以为结果丢了。
 */
export function chatgptPlanCard() {
  if (!store.can('job:submit')) return '';
  let pending = false;
  try { pending = !!sessionStorage.getItem(`fv.chatgpt.draft.${store.user?.id}.${store.current?.id}`); }
  catch { /* 读不到就按收起处理 */ }
  return `<details class="card mb-card cg-fold" data-chatgpt-plan${pending ? ' open' : ''}>
    <summary class="card-head"><h2>ChatGPT 制作计划草案</h2><span class="sub">个人套餐 · 可选的起草方式</span>
      <span class="t-desc" data-cg-account role="status">正在读取连接状态…</span>
      <span class="right cg-fold-hint" aria-hidden="true"></span></summary>
    <div class="card-body chatgpt-plan-body" data-fluid-picks>
      <div class="chatgpt-plan-conn" data-cg-conn-bar data-cg-state="idle">
        <div class="chatgpt-conn-info">
          <div class="chatgpt-conn-badge">
            <i class="chatgpt-conn-dot" aria-hidden="true"></i>
            <span class="chatgpt-conn-title" data-cg-conn-label>个人 ChatGPT 套餐</span>
          </div>
          <p class="chatgpt-conn-sub">使用个人 ChatGPT 额度拆解工具与步骤，预览草案并确认后再创建运行。</p>
          <p class="chatgpt-conn-sub t-bad" data-cg-connection-error role="alert" hidden></p>
        </div>
        <div class="chatgpt-conn-actions">
          <button class="btn primary sm" data-cg-connect data-oai-siwc-button>Continue with ChatGPT</button>
          <button class="btn sm" data-cg-switch hidden>更换账号</button>
          <button class="btn sm" data-cg-status>刷新连接</button>
          <button class="btn ghost sm" data-cg-disconnect hidden>断开连接</button>
        </div>
      </div>
      <a class="chatgpt-auth-link" data-cg-authorize target="_blank" rel="noopener noreferrer" hidden>打开 ChatGPT 授权页面 →</a>
      <div class="chatgpt-plan-composer">
        <div class="chatgpt-plan-fields">
          <label><span class="chatgpt-field-label">推理模型</span><select class="ctl" data-cg-model aria-label="ChatGPT 模型"><option value="">连接后选择</option></select></label>
          <label><span class="chatgpt-field-label">作用范围</span><select class="ctl" data-cg-episode aria-label="计划范围"><option value="">整个项目</option></select></label>
        </div>
        <label><span class="chatgpt-field-label field-required">制作目标（4 至 2000 个字符）</span><textarea class="ctl" data-cg-goal id="ag-cg-goal" aria-required="true" minlength="4" rows="3"
          placeholder="例：盘点当前集缺少的资产，并安排人物履历与分镜准备步骤"></textarea></label>
        <label class="chatgpt-plan-consent"><input type="checkbox" data-cg-consent aria-required="true">
          <span>同意发送目标、集号、镜头数和平台工具清单给 OpenAI，并使用个人 ChatGPT 套餐额度。</span></label>
        <div class="chatgpt-plan-actions">
          <div class="chatgpt-action-left">
            <button class="btn primary" data-cg-generate disabled>生成计划草案</button>
            <button class="btn ghost sm" data-cg-recover hidden>查询上次结果</button>
          </div>
          <a class="chatgpt-usage-ext" href="https://chatgpt.com/settings/usage" target="_blank" rel="noopener noreferrer">查看套餐用量 ↗</a>
        </div>
      </div>
      <p class="note chatgpt-notice" data-cg-notice role="status"></p>
      <div class="chatgpt-draft-box" data-cg-result hidden tabindex="-1"></div>
      <button class="btn primary" data-cg-accept hidden>确认计划，创建暂停的运行</button>
      ${chatgptUsageHtml()}
    </div></details>`;
}

// 局域网 HTTP 页面也能生成合法的随机 UUID。查询和确认只使用已展示草案的请求号。
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const hex = newSubmissionKey();
  const variant = ((parseInt(hex[16], 16) & 3) | 8).toString(16);
  return `${hex.slice(0,8)}-${hex.slice(8,12)}-4${hex.slice(13,16)}-${variant}${hex.slice(17,20)}-${hex.slice(20)}`;
}

function planDetail(draft, episodes) {
  const scope = draft.episode_id
    ? episodes.find(e => e.id === draft.episode_id) || { id: draft.episode_id }
    : null;
  const range = !scope ? '整个项目' : scope.seq
    ? `第 ${scope.seq} 集${scope.title ? ' · ' + scope.title : ''}` : `分集 ID ${scope.id}`;
  const approvals = draft.steps.filter(step => step.risk !== 'read').length;
  return `<div class="ae-summary">
      <strong>${escapeHtml(range)}</strong>
      <span class="chip gray">${escapeHtml(draft.model)}</span>
      <span class="chip gray">${draft.steps.length} 步</span>
      <span class="chip ${approvals ? 'amber' : 'green'}">${approvals ? approvals+' 步需审批' : '全部只读'}</span>
    </div>
    <p class="ae-goal">${escapeHtml(draft.goal)}</p>
    <ol class="chatgpt-plan-steps">${draft.steps.map(step => `<li>
      <b>${escapeHtml(step.tool_label || step.tool)}</b><span class="chip ${step.risk === 'read' ? 'gray' : 'amber'}">${escapeHtml(step.risk_label || step.risk)}</span>
      <p>${escapeHtml(step.why || '')}</p><details><summary>查看参数</summary><pre>${escapeHtml(JSON.stringify(step.args, null, 2))}</pre></details>
    </li>`).join('')}</ol>`;
}

export function mountChatGPTPlan(root, onAccepted, signal) {
  const card = root.querySelector('[data-chatgpt-plan]');
  if (!card || !store.can('job:submit')) return;
  const projectId = store.current.id;
  const owner = store.user;
  const active = () => card.isConnected && !signal?.aborted && store.user === owner
    && store.currentId === projectId && store.can('job:submit');
  const refreshUsage = mountChatGPTUsage(card, projectId);
  const $ = name => card.querySelector(`[data-cg-${name}]`);
  const note = text => { if (active()) $('notice').textContent = text; };
  const key = `fv.chatgpt.draft.${owner.id}.${projectId}`;
  let lastId = null;
  try { lastId = sessionStorage.getItem(key); } catch { /* 本次会话仍可工作 */ }
  let connected = false, reading = false, busy = false, loaded = false;
  let current = null, episodes = null, consentFor = null;
  const goal = $('goal'), episode = $('episode'), model = $('model'), consent = $('consent');
  const generate = $('generate'), accept = $('accept'), result = $('result');
  const saved = tabDraft('agent-chatgpt', projectId, store.currentEpisodeId || '');
  const draft = textDraft({
    box: saved, fields: [goal], signal, host: card.querySelector('.chatgpt-plan-composer'),
    restored: changed,
  });

  const target = () => JSON.stringify([goal.value.trim(), episode.value, model.value]);
  function ready() {
    const count = [...goal.value.trim()].length;
    const enabled = !busy && !reading && connected && loaded && model.value && count >= 4 && count <= 2000;
    if (!enabled || consentFor !== target()) consent.checked = false;
    generate.disabled = !enabled || !consent.checked;
    consent.disabled = !enabled;
    goal.disabled = busy;
    model.disabled = busy || reading || !connected || !loaded;
    episode.disabled = busy || reading || !episodes;
    $('recover').hidden = !lastId;
    $('recover').disabled = busy;
    accept.disabled = busy || !current;
    for (const el of card.querySelectorAll('[data-draft-action]')) el.disabled = busy;
    for (const name of ['connect','switch','status','disconnect']) $(name).disabled = busy || reading;
  }

  function hideResult() {
    current = null;
    result.hidden = accept.hidden = true;
    result.replaceChildren();
  }
  function changed() {
    consent.checked = false;
    hideResult();
    note([...goal.value.trim()].length > 2000 ? '目标超过 2000 个字符，请缩短后再提交。'
      : lastId ? '仍可查询上次结果，重新生成会再次使用套餐额度。' : '');
    ready();
  }
  function accepted(id, run) {
    if (!active() || !Number.isSafeInteger(run) || run <= 0) throw Error('未收到运行编号，请查询上次结果。');
    try { if (sessionStorage.getItem(key) === id) sessionStorage.removeItem(key); }
    catch { /* 存储不可用时仍可打开运行 */ }
    lastId = null;
    if (saved.read()?.[goal.id]?.trim() === current.goal && (Number(episode.value) || null) === current.episode_id) draft.clear();
    hideResult();
    onAccepted(run);
  }
  function paintDraft(out, id) {
    if (!active() || id !== lastId) return;
    if (out.request_id !== id || out.project_id !== projectId) {
      note('本次结果与请求编号或项目不一致，已阻止导入，请重新查询。');
      return;
    }
    if (out.state !== 'ready' || !out.steps?.length) {
      note(out.error || '尚未收到完整草案，稍后可查询上次结果。');
      return;
    }
    result.innerHTML = planDetail(out, episodes || store.episodes);
    current = out;
    accept.hidden = result.hidden = false;
    accept.textContent = out.run_id ? `查看已有运行 #${out.run_id}` : '确认计划，创建暂停的运行';
    note(out.run_id ? '这份草案已导入，可直接查看运行。' : '请核对下方草案的目标、范围和步骤。确认后先创建暂停的运行，手动恢复后才执行。');
  }

  async function request(generateNew = false) {
    if (busy || !active()) return;
    // 无需依赖每次回填都正确派发 change。发出请求前再核对一次当前选择。
    ready();
    if (generateNew ? generate.disabled : !lastId) return;
    const id = generateNew ? requestId() : lastId;
    busy = true;
    if (generateNew) {
      lastId = id;
      try { sessionStorage.setItem(key, id); } catch { /* 仅记录非敏感请求编号 */ }
    }
    consent.checked = false;
    hideResult();
    ready();
    note(generateNew ? '正在生成计划草案…' : '正在查询上次结果…');
    try {
      const out = generateNew ? await api.chatgptGenerate({
        request_id: id, project_id: projectId, episode_id: Number(episode.value) || null,
        goal: goal.value.trim(), model: model.value, confirmed: true,
      }) : await api.chatgptDraft(id);
      paintDraft(out, id);
    } catch (e) {
      note(`${e.message}。可查询上次结果，重新生成会再次使用套餐额度。`);
    } finally {
      busy = false;
      if (active()) {
        ready();
        if (generateNew) refreshUsage();
      }
    }
  }

  accept.onclick = async () => {
    if (!active() || busy || !current || current.request_id !== lastId || result.hidden) return;
    busy = true;
    ready();
    const id = current.request_id;
    try {
      const run = current.run_id || (await api.chatgptAccept(id)).run_id;
      if (active() && current?.request_id === id) accepted(id, run);
    } catch (e) { note(`${e.message}。可查询上次结果，核对运行是否已创建。`); }
    finally { busy = false; if (active()) ready(); }
  };

  function error(reason, message) {
    $('account').textContent = reason + '，请展开后刷新连接';
    $('conn-label').textContent = reason;
    $('conn-bar').dataset.cgState = 'idle';
    $('connection-error').textContent = message;
    $('connection-error').hidden = false;
  }
  async function loadFields() {
    if (!card.open || loaded || reading || !active()) return;
    reading = true;
    ready();
    try {
      if (!episodes) {
        episodes = await api.episodes(projectId, {signal});
        if (!active()) return;
        for (const e of episodes) episode.add(new Option(`第 ${e.seq} 集${e.title ? ' · '+e.title : ''}`, e.id));
        if (episodes.some(e => e.id === store.currentEpisodeId)) episode.value = String(store.currentEpisodeId);
      }
      if (connected && card.open) {
        const { items } = await api.chatgptModels();
        if (!active()) return;
        const selected = model.value;
        model.replaceChildren(new Option('请选择模型',''), ...items.map(m => new Option(m.name, m.id)));
        if (items.some(m => m.id === selected)) model.value = selected;
        if (!items.length) error('无可用模型','请检查账号授权与套餐，再刷新连接。');
        loaded = !!items.length;
      }
      applyPicks(card);
    } catch (e) {
      if (active()) error(episodes ? '模型列表暂不可用' : '分集列表暂不可用', e.message);
    } finally { reading = false; if (active()) ready(); }
  }

  async function connection(action = 'status') {
    if (busy || reading || !active()) return;
    reading = true;
    consent.checked = false;
    connected = loaded = false;
    ready();
    $('account').textContent = '正在读取连接状态…';
    $('connection-error').hidden = true;
    try {
      if (action === 'disconnect') note((await api.chatgptDisconnect()).note);
      if (action === 'connect' || action === 'switch') {
        const out = await api.chatgptAuthorize({new_account: action === 'switch'});
        if (!active()) return;
        $('authorize').href = out.url;
        $('authorize').hidden = false;
        note('请点击授权链接，在部署平台的电脑上完成登录，然后刷新连接。');
      }
      if (!active()) return;
      const state = await api.chatgptConnection();
      if (!active()) return;
      if (!state.pending) {
        $('authorize').hidden = true;
        $('authorize').removeAttribute('href');
      }
      connected = state.connected && state.sharing && !state.pending && !state.error;
      const accountText = state.error || (state.pending ? '等待授权，请完成后刷新连接'
        : connected ? `已连接 ${state.account || 'ChatGPT'}` : state.connected ? '已登录，请重新授权使用套餐' : '尚未连接');
      $('account').textContent = $('conn-label').textContent = accountText;
      $('conn-bar').dataset.cgState = connected ? 'connected' : state.pending ? 'pending' : 'idle';
      $('connect').hidden = !!connected;
      $('disconnect').hidden = !state.connected;
      $('switch').hidden = !state.registered;
      if (!connected || action !== 'status') model.replaceChildren(new Option('连接后选择',''));
    } catch (e) {
      if (active()) error('连接状态暂不可用',e.message);
    } finally {
      reading = false;
      if (active()) { ready(); void loadFields(); }
    }
  }

  for (const name of ['connect','switch','status','disconnect']) $(name).onclick = () => connection(name);
  goal.addEventListener('input', changed);
  episode.addEventListener('change', changed);
  model.addEventListener('change', changed);
  consent.onchange = () => {
    consentFor = consent.checked ? target() : null;
    ready();
  };
  generate.onclick = () => request(true);
  $('recover').onclick = () => request();
  card.addEventListener('toggle', loadFields);
  void connection();
  if (lastId) void request();
}
