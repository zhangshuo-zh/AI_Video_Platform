/**
 * 模型中心 · 2 调用策略（九个任务场景 → 必需能力／建议轨／偏好／备用轨）。
 *
 * 本文件由 models.js（2277 行）按子页拆出。共享底座见 ./shared.js：
 * 缓存、常量、跨子页的纯函数都在那边，这里只管本子页的渲染与交互。
 */
import { api } from '../../api.js';
import { alertInfo, closeModal, confirmDanger, escapeHtml } from '../../util.js';
import { setEditSession } from '../../edit-session.js';
import { openModelTarget } from '../../workspace/model-links.js';
import { candidatesMarkup, defaultRoutes, selectedRoute, slotOptions } from './route-details.js';
import { cache, bumpResolveSeq, getResolveSeq } from './shared.js';

/* ================= 工作区 2 · 调用策略 ================= */
/**
 * 场景那一格的徽章：**「配不出来」与「待配置」不是一件事**。
 *
 * 前者是清单里这一轴压根没有能产出那项能力的来源（例如 image 轴没有任何一档
 * 登记过图片输入参数，而某个场景要「图生图」）——下一步是写适配器，点界面没用。
 * 后者只是还没人登记、还没人点探测——下一步是去配。
 * 两种都写成"待配置"，人就会对着一个永远点不亮的场景反复点（2026-11-07 审查里
 * 4 个场景正是这样）。判据来自后端（`impossible_required`），界面不自己推。
 */
export function policyStateChip(p) {
  if (p.required_producible === false) {
    const missing = (p.impossible_required || []).join('、');
    return `<span class="chip red" title="这些必需能力在清单里没有任何来源：${
      escapeHtml(missing)}；要让它有解得先写适配器，或者把这一项从「必需」降下来">
      清单缺能力</span>`;
  }
  return p.enabled ? '<span class="chip green">已启用</span>'
                   : '<span class="chip gray">未启用</span>';
}
export function pagePolicies() {
  const items = cache.policies.items;
  // 清单给出可选能力，另保留已保存但当前无来源的要求。
  const requiredPicker = (p) => [...new Set([...(p.producible || []), ...p.required])].map((tag) => {
    const on = p.required.includes(tag);
    const impossible = (p.impossible_required || []).includes(tag);
    return `<label class="mc-req-tag ${impossible ? 'impossible' : ''}" title="${escapeHtml(
      impossible ? '清单里没有任何一档能产出它；勾了也不会有候选' : '作为这一场景的必需能力')}">
      <input type="checkbox" data-req="${escapeHtml(tag)}" ${on ? 'checked' : ''}>
      <span class="mc-req-pill">${escapeHtml(tag)}${impossible ? '（缺来源）' : ''}</span>
    </label>`;
  }).join('') || '<span class="hint">无可选标签</span>';

  const enabledCount = items.filter((x) => x.enabled).length;
  const totalCount = items.length;
  const configText = `${totalCount} 个场景 · ${enabledCount} 已启用 · ${totalCount - enabledCount} 未启用`;

  const rows = items.map((p) => {
    return `<tr class="policy" data-key="${escapeHtml(p.scene_key)}">
      <td class="policy-scene-cell" title="底层标识：${escapeHtml(p.scene_key)}"><b>${escapeHtml(p.scene_label || p.scene_key)}</b></td>
      <td><span class="chip cap-${escapeHtml(p.capability)}">${escapeHtml(p.capability_label)}</span></td>
      <td data-field="必需能力"><div class="mc-req-group">${requiredPicker(p)}</div></td>
      <td class="policy-slot-col" data-field="场景预选（建议轨）"><select aria-label="${escapeHtml(p.scene_label || p.scene_key)} 场景预选" class="ctl sm policy-slot-pick" data-f="slot">
          ${slotOptions(p)}</select></td>
      <td class="c" data-field="启用">
        <label class="switch-ui switch-green" title="${p.enabled ? '已启用该策略' : '未启用该策略'}">
          <input type="checkbox" aria-label="启用${escapeHtml(p.scene_label || p.scene_key)}" data-f="on" ${p.enabled ? 'checked' : ''}>
          <span class="switch-slider"></span>
        </label>
      </td>
      <td class="policy-act-col">
        <div class="policy-status-wrap">
          ${policyStateChip(p)}
          <button class="btn xs btn-resolve" aria-label="查看${escapeHtml(p.scene_label || p.scene_key)}候选" data-resolve="${escapeHtml(p.scene_key)}" title="查看符合该场景能力约束的候选模型">
            <svg class="i-eye" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>
            </svg>
            <span>看候选</span>
          </button>
        </div>
      </td>
    </tr>`;
  }).join('');

  return `
  <div class="card" id="mc-policies">
    <div class="card-head">
      <div class="mc-route-heading">
        <h2>任务调用策略</h2>
        <span class="chip plain mono">${configText}</span>
        <span class="help-tip">
          <span class="help-icon">?</span>
          <span class="tip-pop tip-right">
            <span class="tip-title">任务调用策略运行规范</span>
            <div class="tip-desc">按任务场景设置能力门槛和提交时的建议模型。</div>
            <ul class="tip-list">
              <li><b>保存只改配置</b>：保存仅更新场景能力要求与场景预选，绝不会启动推理任务。</li>
              <li><b>建议轨用于弹窗场景预选</b>：启用后，生成中心会优先预填唯一匹配的候选模型。云端模型仍须逐次确认计费。</li>
              <li><b>不改写默认轨</b>：策略配置绝不会覆盖「引擎管理」能力轨默认打勾项。</li>
              <li><b>备用轨不会自动顶上</b>：<code>no_auto_fallback = ${String(cache.policies.no_auto_fallback)}</code>。默认轨不可用时，绝不悄悄转路线扣费，须通过「看候选」人工改选。</li>
              <li><b>候选范围限定</b>：候选仅从「模型仓库」已登记的档位中筛选，未登记的不是可选项。</li>
            </ul>
          </span>
        </span>
      </div>
      <span class="right"><span role="status" class="mc-policy-edits"></span><button class="btn primary" id="save-policies">保存策略</button></span>
    </div>
    <div class="mc-route-guide">
      <div class="mc-route-guide-text mc-route-defaults"><b>默认轨</b><span>由引擎管理配置</span>
        <button class="btn xs" type="button" aria-controls="mc-default-routes" aria-expanded="false" data-show-routes>展开默认轨</button>
      </div>
      <div class="mc-routes" id="mc-default-routes">${defaultRoutes()}</div>
      <div class="mc-route-guide-text"><b>场景预选</b><span>只影响提交时的预填。保存不会切换默认轨或启动生成，备用轨需手动改选。</span></div>
    </div>
    <p class="modal-err" id="policy-error" role="alert"></p>
    <div class="table-wrap">
      <table class="policy-table" data-ops="wide" aria-label="任务调用策略">
        <colgroup>
          <col style="width:15%">
          <col style="width:9%">
          <col style="width:24%">
          <col style="width:25%">
          <col style="width:10%">
          <col style="width:17%">
        </colgroup>
        <thead><tr><th>任务场景</th><th>能力</th><th>必需能力</th><th class="policy-slot-col">场景预选（建议轨）</th>
          <th class="c">启用</th><th class="policy-act-col">状态</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    <div class="mc-save-foot" hidden>
      <span class="mc-policy-edits"></span><button class="btn primary" data-save-changes>保存策略</button>
    </div>
  </div>`;
}

function policyValue(tr, p) {
  return {
    scene_key: p.scene_key, scene_label: p.scene_label, capability: p.capability,
    required: [...tr.querySelectorAll('[data-req]:checked')].map(c => c.dataset.req),
    ...selectedRoute(p, tr.querySelector('[data-f="slot"]')),
    preference: p.preference || 'any',
    fallback_mode: p.fallback_mode || '',
    fallback_provider: p.fallback_provider || '', fallback_model: p.fallback_model || '',
    resource_limit: p.resource_limit || {},
    cloud_confirm_required: Boolean(p.cloud_confirm_required),
    enabled: tr.querySelector('[data-f="on"]').checked,
  };
}

export function mountPolicies(root, signal) {
  const card = root.querySelector('#mc-policies');
  const table = card.querySelector('.policy-table');
  const error = card.querySelector('#policy-error');
  const saveButtons = card.querySelectorAll('#save-policies, [data-save-changes]');
  const entries = [...table.querySelectorAll('tr.policy')].map(tr => {
    const p = cache.policies.items.find(x => x.scene_key === tr.dataset.key);
    const read = () => policyValue(tr, p);
    const original = JSON.stringify(read());
    return { tr, p, read, changed: () => JSON.stringify(read()) !== original };
  });
  let saving = false;
  let done = false;
  const changes = () => entries.filter(e => e.changed());
  const update = () => {
    const edited = new Set(changes().map(e => e.tr));
    const count = edited.size;
    for (const el of card.querySelectorAll('.mc-policy-edits')) {
      el.textContent = saving ? '正在保存…' : done ? '已保存' : count ? `${count} 个场景未保存` : '';
    }
    card.querySelector('.mc-save-foot').hidden = !count || done;
    for (const b of saveButtons) b.disabled = saving || done || !entries.length;
    table.inert = saving || done;
    for (const { tr, p } of entries) {
      const sel = tr.querySelector('[data-f=slot]');
      sel.classList.toggle('is-blank', !sel.value);
      sel.closest('.fv-pick')?.querySelector('.fv-pick-btn')?.classList.toggle('is-blank', !sel.value);
      const chk = tr.querySelector('[data-f=on]');
      chk.closest('label').title = chk.checked ? '已启用该策略' : '未启用该策略';
      if (tr.classList.contains('is-edited') !== edited.has(tr)) {
        tr.classList.toggle('is-edited', edited.has(tr));
        tr.querySelector('.policy-status-wrap .chip').outerHTML = edited.has(tr)
          ? '<span class="chip amber">待保存</span>' : policyStateChip(p);
      }
    }
  };
  setEditSession({
    dirty: () => !done && (saving || !!changes().length),
    matches: () => false,
    confirmDiscard: () => saving ? Promise.resolve(false) : confirmDanger({
      title: '调用策略尚未保存', okText: '放弃并离开',
      body: `还有 ${changes().length} 个场景的改动未保存，离开将丢失这些改动。`,
    }),
    discard: () => { done = true; },
  }, signal);

  table.addEventListener('change', e => {
    const tr = e.target.closest('tr.policy');
    if (!tr) return;
    const on = tr.querySelector('[data-f=on]');
    if (!tr.querySelector('[data-f=slot]').value && on.checked) {
      on.checked = false;
      if (e.target === on) alertInfo({
        title: '启用前需要预选模型',
        body: `请先为「${escapeHtml(tr.querySelector('.policy-scene-cell b').textContent)}」选择建议轨。`,
      });
    }
    update();
  });
  update();

  card.querySelector('[data-show-routes]').addEventListener('click', e => {
    const expanded = e.currentTarget.getAttribute('aria-expanded') === 'true';
    e.currentTarget.setAttribute('aria-expanded', String(!expanded));
    e.currentTarget.textContent = expanded ? '展开默认轨' : '收起默认轨';
  });

  const save = async () => {
    if (saving || done) return;
    const rows = changes().map(e => e.read());
    if (!rows.length) {
      card.querySelector('.mc-policy-edits').textContent = '没有更改';
      return;
    }
    error.textContent = '';
    saving = true;
    update();
    try {
      const out = await api.saveModelPolicies(rows);
      if (!card.isConnected || signal?.aborted) return;
      if (out?.saved !== rows.length) throw new Error('保存结果与场景数量不符，请核对后重试。');
      done = true;
      saving = false;
      update();
      window.dispatchEvent(new CustomEvent('app:refresh'));
    } catch (err) {
      if (!card.isConnected || signal?.aborted) return;
      saving = false;
      update();
      error.textContent = err.message || '保存失败，改动已保留，请重试。';
      error.scrollIntoView({ block: 'center' });
    }
  };
  for (const b of saveButtons) b.addEventListener('click', save);
  card.querySelectorAll('[data-default-cap]').forEach(b => b.addEventListener('click', () =>
    openModelTarget({ sub: 1, capability: b.dataset.defaultCap, backend: b.dataset.backend })));

  for (const { tr, p, changed } of entries) {
    tr.querySelector('[data-resolve]').addEventListener('click', async () => {
      const modal = root.querySelector('#mc-resolve');
      const body = root.querySelector('#mc-resolve-body');
      modal.hidden = false;
      modal.querySelector('#mc-resolve-title').textContent = `${p.scene_label || p.scene_key} · 场景候选`;
      body.innerHTML = '<p class="hint">正在按能力匹配……</p>';
      const wanted = bumpResolveSeq();
      const current = () => body.isConnected && !signal?.aborted && wanted === getResolveSeq();
      try {
        const out = await api.resolveScene(p.scene_key);
        if (!current()) return;
        if (!out?.found || out.scene_key !== p.scene_key || out.capability !== p.capability) {
          throw new Error('场景与当前策略不一致，请刷新后重试。');
        }
        body.innerHTML = candidatesMarkup(p, out, changed());
        body.querySelectorAll('[data-evidence]').forEach(b => b.addEventListener('click', () => {
          const c = out.candidates[Number(b.dataset.evidence)];
          closeModal(modal);
          openModelTarget({ sub: 3, capability: out.capability, backend: c.backend, provider: c.provider, model: c.model_code });
        }));
        const sel = tr.querySelector('[data-f=slot]');
        body.querySelectorAll('[data-use-candidate]').forEach(b => {
          const option = [...sel.options].find(o => o.value === b.dataset.useCandidate && !o.disabled);
          if (!option) { b.remove(); return; }
          b.addEventListener('click', () => {
            sel.value = option.value;
            sel.dispatchEvent(new Event('change', { bubbles: true }));
            closeModal(modal);
            tr.scrollIntoView({ block: 'center' });
          });
        });
      } catch (err) {
        if (!current()) return;
        body.innerHTML = `<p class="t-bad">候选读不到：${escapeHtml(err.message)}</p>`;
      }
    });
  }
}
