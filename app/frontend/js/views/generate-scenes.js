import { api } from '../api.js';
import { escapeHtml } from '../util.js';

export function bindJobScenes({
  root, state, modeChoices, refreshRouteSelect, optionsFor, renderParams, renderCostSection, readParams,
}) {
  /* ---------- 任务场景：候选、挡路原因，以及"按场景预填" ---------- */
  /**
   * 为什么要有这一块：`/model-policies/resolve` 早就回答得了"这个场景谁可能行、
   * 别的为什么不行"，但它只长在模型中心·调用策略那一页。于是人在提交框前面
   * 根本不知道自己要的那一档在不在候选里——只能凭记忆翻另一页，
   * 或者提交之后吃一句"连接失败"再回头查。
   *
   * 第二步（2026-11-07）加了**预填**：选场景后把第一档候选摆进「执行路线／槽位」。
   * 但它与裁定 MC1 的关系必须说准——MC1 禁的是**平台自己换路**
   * （`resolve_provider()` 不看 `model_policy`、备用轨不自动顶上），
   * 不是禁"人点了一下、界面把人选的东西填好"。这里的预填全部发生在
   * **人显式选了场景**（或从分镜／镜头工作台带着场景进来）之后：
   *   ① 填的是**界面上的两个下拉**，不是 `provider_config` 的默认轨——
   *      关掉弹窗、换个人提交，走的路一点没变；
   *   ② 每一次预填都**留痕**（谁改的、从哪条改成哪条）并给一键撤销；
   *   ③ **绝不勾「确认按供应商计费」**：云端候选可以预填路线，
   *      但计费确认仍必须人自己勾（`user_confirmed_cloud` 那道闸门原样不动）；
   *   ④ 服务端 `resolve_provider()` 一个字节没改。
   * 所以准确说法是：**人点的场景，平台替人把格子填好，并且把"我填过"写在脸上。**
   */
  let sceneSeq = 0;
  /** 最近一次预填的撤销信息；人手动改过任一相关下拉就作废（他接管了）。 */
  let scenePrefill = null;
  let manualRevision = 0;
  /** 当前面板上这批候选（「用它」按钮按行号回查它）。 */
  let sceneCandidates = [];

  /** 场景下拉按当前能力过滤：场景有能力的归属，选错能力再选场景只会得到 0 候选。 */
  function refreshSceneSelect(keepKey, allowAuto = true) {
    const cap = root.querySelector('#jm-capability').value;
    const sel = root.querySelector('#jm-scene');
    if (!sel) return;
    const pool = state.scenes.filter((s) => s.capability === cap);
    const keep = keepKey !== undefined ? keepKey : sel.value;
    // "不按场景"永远是第一项：不用场景的人不该被逼着选一个。
    sel.innerHTML = '<option value="">（不按场景）</option>' + pool.map((s) =>
      `<option value="${escapeHtml(s.scene_key)}">${escapeHtml(s.scene_label)}`
      + `${s.required_producible ? '' : '（清单缺能力）'}</option>`).join('');
    sel.value = pool.some((s) => s.scene_key === keep) ? keep : '';
    renderScenePanel(allowAuto);
  }

  /** 撤销/接管时收起预填留痕那一行。 */
  function clearScenePrefillTrace() {
    manualRevision++;
    scenePrefill = null;
    const el = root.querySelector('#jm-scene-prefill');
    if (el) { el.hidden = true; el.innerHTML = ''; }
  }

  /**
   * 把一条候选摆进「执行路线／槽位」两个下拉，并留撤销信息。
   * 只动界面上的两个下拉——`provider_config` 的默认轨、服务端
   * `resolve_provider()` 都不经过这里。云端候选**不碰计费勾选**：
   * `#jm-confirm` 保持人自己勾，提交路径上 `user_confirmed_cloud`
   * 那道闸门原样不动。
   * 返回 false＝这一档在提交槽位池里找不到（未启用或没填 provider），
   * 调用方要把话说清而不是假装成功。
   */
  function scenePrefillTo(cand, sceneLabel) {
    const cap = root.querySelector('#jm-capability').value;
    const modeSel = root.querySelector('#jm-mode');
    const routeSel = root.querySelector('#jm-route');
    // 已有留痕时保留**最初**的 before：连续换场景预填两次，撤销要回到
    // 人打开弹窗时的那一格，而不是上一次的预填结果。
    const before = scenePrefill ? scenePrefill.before
      : { mode: modeSel.value, provider:root.querySelector('#jm-engine')?.value,
          route:routeSel.value, params:readParams?.({rawValues:true}) };
    if (modeSel.disabled || routeSel.disabled) return false;
    if (!modeChoices(cap).some((c) => c.value === cand.backend)) return false;
    const opts = optionsFor(cap, cand.backend);
    const idx = opts.findIndex((o) => o.provider === cand.provider
      && o.model === cand.model_code);
    if (idx < 0) return false;
    modeSel.value = cand.backend;
    refreshRouteSelect(cand.provider);
    routeSel.value = String(idx);
    renderParams();
    renderCostSection();
    scenePrefill = {
      before, cap, sceneLabel, cloud: cand.backend === 'cloud',
      candLabel: `${cand.provider} / ${cand.model_code}`,
    };
    renderScenePrefillTrace();
    return true;
  }

  function renderScenePrefillTrace() {
    const el = root.querySelector('#jm-scene-prefill');
    if (!el || !scenePrefill) return;
    const modeLabel = (root.querySelector('#jm-mode').selectedOptions[0] || {}).textContent || '';
    const routeLabel = (root.querySelector('#jm-route').selectedOptions[0] || {}).textContent || '';
    el.hidden = false;
    el.innerHTML = `
      <p class="hint">已按场景「${escapeHtml(scenePrefill.sceneLabel)}」预填：
        <b>${escapeHtml(modeLabel.trim())}</b> ·
        <b class="mono">${escapeHtml(routeLabel.trim())}</b>。
        <button type="button" class="btn ghost sm" id="jm-scene-undo">撤销预填</button></p>
      <p class="hint">这只改了这个弹窗里的两个下拉——能力轨的默认配置一个字没动，
        关掉弹窗或换人提交都不受影响。${scenePrefill.cloud
          ? '<b class="t-bad">这一档是云端：预填不会替你勾「确认按供应商计费」，提交前仍要你自己勾。</b>'
          : ''}</p>`;
  }

  function undoScenePrefill() {
    if (!scenePrefill) return;
    const modeSel = root.querySelector('#jm-mode');
    const routeSel = root.querySelector('#jm-route');
    modeSel.value = scenePrefill.before.mode;
    // 这一句不能省：撤销把路线改回上一档时，槽位里的**选项**也得跟着重挂，
    // 否则 mode 回到默认轨、route 还停在预填那一档（断言由
    // `tools/generate_scene_check.py` 的"一键撤销"那条钉住，
    // 去掉这一句它当场红）。
    refreshRouteSelect(scenePrefill.before.provider);
    if ([...routeSel.options].some((o) => o.value === scenePrefill.before.route)) {
      routeSel.value = scenePrefill.before.route;
      renderParams(scenePrefill.before.params);
      renderCostSection();
    }
    clearScenePrefillTrace();
  }

  /** 读一次这个场景的候选，画出来。`allowAuto`＝允许单候选自动预填。 */
  async function renderScenePanel(allowAuto = true) {
    const panel = root.querySelector('#jm-scene-panel');
    if (!panel) return;
    const key = root.querySelector('#jm-scene')?.value || '';
    // 切场景时只还原仍由预填控制的值，手动编辑过的参数或模板保持不动。
    if (scenePrefill) undoScenePrefill();
    const revision = manualRevision;
    const wanted = ++sceneSeq;
    const current = () => wanted===sceneSeq && panel.isConnected
      && !panel.closest('#job-modal[hidden], #job-modal.closing');
    if (!key) { panel.hidden = true; panel.innerHTML = ''; sceneCandidates = []; clearScenePrefillTrace(); return; }
    const scene = state.scenes.find((s) => s.scene_key === key);
    panel.hidden = false;
    // 请求序号：连着换几个场景时，后到的那条未必是后点的。
    panel.innerHTML = '<p class="hint">正在按能力匹配……</p>';
    let out;
    try {
      out = await api.resolveScene(key);
    } catch (err) {
      if (!current()) return;
      // 读不到不拦人：这一段只是提示，提交路径上还有同一套服务端判据兜底。
      panel.innerHTML = `<p class="hint">候选读不到（${escapeHtml(err.message || '未知错误')}）；
        仍可直接在下两格显式选执行路线与槽位。</p>`;
      return;
    }
    if (!current()) return;
    sceneCandidates = out.candidates || [];
    const recProv = out.slot_provider ?? scene?.slot_provider ?? '';
    const recModel = out.slot_model ?? scene?.slot_model ?? '';
    const mode = out.suggested_mode ?? scene?.suggested_mode ?? '';
    const policyEnabled = out.enabled ?? Boolean(scene?.enabled);
    const configured = Boolean(policyEnabled && (recProv || recModel));
    const matches = sceneCandidates.filter(c=>c.provider===recProv && c.model_code===recModel
      && (!mode || c.backend===mode));
    const preferred = configured && matches.length===1
      && matches[0].backend!=='remote' && matches[0].role!=='fallback' ? matches[0] : null;
    const cand = sceneCandidates.map((c, i) => {
      const isRec = c===preferred;
      return `<tr>
      <td><b>${escapeHtml(c.label)}</b>${isRec ? ' <span class="chip blue">建议轨</span>' : ''}
        ${c.role==='fallback' ? '<span class="chip">备用 · 仅手选</span>' : ''}
        <div class="hint mono">${escapeHtml(c.provider)}/${escapeHtml(c.model_code)}</div></td>
      <td><span class="chip ${c.status === 'available' ? 'green' : 'amber'}">${
        escapeHtml(c.status_label || c.status)}</span></td>
      <td>${c.needs_cloud_confirm
        ? '<span class="chip amber">要逐次确认计费</span>'
        : c.backend==='remote' ? '<span class="hint">远程自建</span>' : '<span class="hint">本地</span>'}</td>
      <td>${c.backend==='remote' ? '<span class="hint">无独立提交轨</span>'
        : `<button type="button" class="btn ghost sm" data-scene-use="${i}">用它</button>`}</td>
    </tr>`;
    }).join('');
    const blockers = (out.blockers || [])
      .map((b) => `<li>${escapeHtml(b)}</li>`).join('');
    const impossible = (out.impossible_tags || []);
    panel.innerHTML = `
      <p class="hint gen-scene-lede">
        场景「${escapeHtml(scene?.scene_label || key)}」要的能力：
        ${(out.required || []).map(escapeHtml).join('、') || '（没写）'}。
        优先预填已启用的建议轨。未指定时，只有一档候选且可直接提交、未设为备用才会预填。预填可撤销，云端仍须确认计费。
        ${configured && !preferred ? '建议轨已失效或存在同名候选，请手动选择。' : ''}
      </p>
      ${impossible.length
        ? `<p class="t-bad gen-scene-warn">这几项必需能力在清单里没有任何来源：
           ${impossible.map(escapeHtml).join('、')}。要让它有解得先在 <code>adapters.py</code>
           补这一档规格，或者在「调用策略」里把这一项从「必需」降下来——点这里没用。</p>`
        : ''}
      <h3 class="drawer-h">满足必需能力的候选（${sceneCandidates.length}）</h3>
      ${sceneCandidates.length
        ? `<div class="table-wrap"><table class="gen-scene-table">
             <thead><tr><th>模型</th><th>状态</th><th>计费</th><th></th></tr></thead>
             <tbody>${cand}</tbody></table></div>`
        : '<p class="hint">一条都没有。</p>'}
      ${blockers
        ? `<details class="gen-scene-more"><summary>为什么别的不行（${
            (out.blockers || []).length}）</summary><ul class="hint">${blockers}</ul></details>`
        : ''}`;
    // 历史建议缺少位置时必须唯一。手动接管后，迟到的候选只更新列表。
    const single = !configured && sceneCandidates.length===1 && sceneCandidates[0].role!=='fallback'
      ? sceneCandidates[0] : null;
    if (allowAuto && revision===manualRevision && (preferred || single)) {
      if (!scenePrefillTo(preferred || single, scene?.scene_label || key)) {
        panel.insertAdjacentHTML('beforeend','<p class="hint">候选无法在当前任务中预填，请手动核对执行路线与槽位。</p>');
      }
    }
  }


  // 注意别把 change 事件本身传进去——renderScenePanel 的头一个参数
  // 是 allowAuto（布尔），事件对象是 truthy 会把"允许自动"变成巧合成立。
  root.querySelector('#jm-scene').addEventListener('change', () => renderScenePanel(true));
  // 「用它」与「撤销预填」都是动态渲染出来的，走委托。
  //
  // **委托不能挂在 root（#view-root）上**：那个 div 由 index.html 提供，
  // router.js:146 每次重绘只换 innerHTML，元素本身一直在，于是挂在它身上的
  // 监听器不随 DOM 消失。而 mount() 每次重绘都会跑（切页、保存、轮询、
  // app:refresh 都走 router 的同一个渲染点），刷新 N 次就叠 N 个历史闭包，
  // 一次点击会把 scenePrefillTo／撤销执行 N 遍——它们各自都读-改-写
  // #jm-mode 与 scenePrefill，叠起来就是"点一下弹窗里的下拉跳了两次"。
  // 挂到 .modal-box 上：它在每次 render 里都是新节点，监听器随它一起回收。
  // （#jm-scene-panel 与 #jm-scene-prefill 都在这个 .modal-box 内。）
  const sceneHost = root.querySelector('#job-modal .modal-box') || root;
  // 慢请求完成时，用户可能早已选择模板、切换项目或编辑模型参数。
  const manualEdit = event => {
    if (event.target.closest('#jm-params, #jm-template, #jm-project')) clearScenePrefillTrace();
  };
  sceneHost.addEventListener('input', manualEdit);
  sceneHost.addEventListener('change', manualEdit);
  sceneHost.addEventListener('click', (e) => {
    const use = e.target.closest('[data-scene-use]');
    if (use) {
      const c = sceneCandidates[Number(use.dataset.sceneUse)];
      if (!c) return;
      const key = root.querySelector('#jm-scene').value;
      const label = (state.scenes.find((s) => s.scene_key === key) || {}).scene_label || key;
      if (!scenePrefillTo(c, label)) {
        root.querySelector('#jm-hint').textContent =
          `这一档（${c.provider}/${c.model_code}）不在提交槽位池里——`
          + '它可能没启用或没填 provider，请到模型仓库看这一行。';
      }
      return;
    }
    if (e.target.closest('#jm-scene-undo')) undoScenePrefill();
  });

  return { refreshSceneSelect, clearScenePrefillTrace };
}
