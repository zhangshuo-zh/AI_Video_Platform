import { api } from '../api.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { CAPS } from '../enums.js';
import { loadComfyCheckpoints, checkpointOptionsMarkup } from '../comfyui.js';
import { bindModalDismiss, confirmDanger, escapeHtml, run, skeleton, errorBox, withBusy } from '../util.js';

export function bindJobProfiles({
  root, state, profileModal, jobModal, optionsFor, refreshTemplateSelect, openJobModal, applyProfile,
}) {
  let editingProfile = null;
  let profileProjectId = null;
  let loadRevision = 0;
  let session = 0;

  /* ---------- 参数模板 ---------- */
  function profileScope() {
    const id = root.querySelector('#pf-scope').value;
    if (id === 'global') return null;
    return Number(id) || null;
  }

  function refreshProfileRoute() {
    const cap = root.querySelector('#pf-capability').value;
    const sel = root.querySelector('#pf-route');
    const opts = optionsFor(cap, null);
    sel.innerHTML = '<option value="">不绑定（参数留空）</option>' + opts.map((o, i) =>
      `<option value="${i}">${escapeHtml(o.backend_label)} · ${escapeHtml(o.provider)} / ${escapeHtml(o.model)}</option>`).join('');
    void syncProfileComfyTools();
  }

  async function syncProfileComfyTools() {
    const tools = root.querySelector('#pf-comfy-tools');
    const ckptSel = root.querySelector('#pf-comfy-ckpt');
    if (!tools || !ckptSel) return;
    const cap = root.querySelector('#pf-capability').value;
    const idx = root.querySelector('#pf-route').value;
    const chosen = idx !== '' ? optionsFor(cap, null)[Number(idx)] : null;
    const show = ['image', 'video'].includes(cap) && chosen?.provider === 'comfyui';
    tools.hidden = !show;
    ckptSel.hidden = cap === 'video';
    if (!show || ckptSel.hidden) return;
    let parsed = {};
    try {
      const raw = JSON.parse(root.querySelector('#pf-params').value || '{}');
      if (raw && typeof raw === 'object' && !Array.isArray(raw)) parsed = raw;
    } catch { /* ignore invalid draft json */ }
    const data = await loadComfyCheckpoints();
    if (!ckptSel.isConnected) return;
    ckptSel.innerHTML = checkpointOptionsMarkup(data, parsed.checkpoint || '');
  }

  function mergeProfileParamJson(patch) {
    const box = root.querySelector('#pf-params');
    const errEl = root.querySelector('#pf-error');
    let obj = {};
    try {
      const current = JSON.parse(box.value.trim() || '{}');
      if (!current || typeof current !== 'object' || Array.isArray(current)) {
        errEl.textContent = '当前参数框不是合法 JSON 对象，请先修正后再联动写入。';
        return false;
      }
      obj = current;
    } catch {
      errEl.textContent = '当前参数框不是合法 JSON 对象，请先修正后再联动写入。';
      return false;
    }
    errEl.textContent = '';
    for (const [k, v] of Object.entries(patch)) {
      if (v === '' || v === null || v === undefined) delete obj[k];
      else obj[k] = v;
    }
    box.value = JSON.stringify(obj, null, 2);
    return true;
  }

  function clearValidation() {
    profileModal.querySelectorAll('[aria-invalid]').forEach(field => field.removeAttribute('aria-invalid'));
    root.querySelector('#pf-error').textContent = '';
  }
  for (const field of profileModal.querySelectorAll('#pf-name,#pf-params')) {
    field.setAttribute('aria-describedby', 'pf-error');
    field.addEventListener('input', () => {
      if (field.hasAttribute('aria-invalid')) clearValidation();
    });
  }

  function resetProfileForm() {
    editingProfile = null;
    clearValidation();
    root.querySelector('#pf-form-title').textContent = '新建模板';
    root.querySelector('#pf-name').value = '';
    root.querySelector('#pf-params').value = '{}';
    root.querySelector('#pf-default').checked = false;
    root.querySelector('#pf-reset').hidden = true;
    root.querySelector('#pf-scope').disabled = false;
    root.querySelector('#pf-capability').disabled = false;
    root.querySelector('#pf-route').disabled = false;
    refreshProfileRoute();
  }

  function profileListHtml() {
    if (!state.profiles.length) {
      return '<p class="hint">还没有模板。填写模板名和常用参数后保存，下次提交时就可以直接套用。</p>';
    }
    return state.profiles.map((p) => `
      <div class="pf-row" data-profile="${p.id}">
        <div class="pf-main">
          <b>${escapeHtml(p.name)}</b>
          <div class="pf-meta">
            <span class="chip plain">${escapeHtml(p.capability_label)}</span>
            <span class="chip ${p.project_id === null ? 'blue' : 'gray'}">${p.project_id === null
              ? '全局' : escapeHtml(projectLabel(store.projects.find(x => x.id === p.project_id), store.projects)
                || p.project_name || '本项目')}</span>
            ${p.is_default ? '<span class="chip green">默认</span>' : ''}
            <span class="t-dim">${p.provider_code
              ? `${escapeHtml(p.provider_code)} / ${escapeHtml(p.model_code)}`
              : '不绑定槽位'}</span>
          </div>
          <code class="pf-params">${escapeHtml(JSON.stringify(p.params))}</code>
        </div>
        <div class="pf-actions">
          <button class="btn xs" data-pf-apply="${p.id}">应用</button>
          <button class="btn xs" data-pf-edit="${p.id}">编辑</button>
          <button class="btn xs danger" data-pf-del="${p.id}">删除</button>
        </div>
      </div>`).join('');
  }

  async function reloadProfiles(receipt = '') {
    const revision = ++loadRevision;
    const list = root.querySelector('#pf-list');
    const current = () => revision === loadRevision && !profileModal.hidden && list.isConnected;
    list.innerHTML = (receipt ? `<p class="bar ok" role="status">${escapeHtml(receipt)}</p>` : '') + skeleton(3, 'card');
    let profiles;
    try {
      profiles = await api.generationProfiles(profileProjectId || undefined);
    } catch (err) {
      if (!current()) return;
      list.innerHTML = errorBox('参数模板', err);
      if (receipt) {
        list.insertAdjacentHTML('afterbegin', `<p class="bar ok" role="status">${escapeHtml(receipt)}，仅列表刷新失败。</p>`);
        list.scrollIntoView({ block: 'nearest' });
      }
      list.querySelector('[data-retry]').addEventListener('click', () => {
        if (current()) void reloadProfiles(receipt);
      });
      return;
    }
    if (!current()) return;
    state.profiles = profiles;
    list.innerHTML = profileListHtml();
    if (receipt) window.dispatchEvent(new CustomEvent('app:toast', { detail: { kind: 'ok', text: receipt } }));
    refreshTemplateSelect();
  }

  async function openProfiles() {
    session++;
    profileModal.hidden = false;
    resetProfileForm();
    // 列表跟着这一轮打开时的项目走；保存/删除后也回到同一个项目，
    // 不拿"当前顶栏项目"去重拉——那会把刚建的模板从列表里洗掉。
    profileProjectId = store.currentId || store.activeProjects[0]?.id || null;
    const pid = profileProjectId || '';
    root.querySelector('#pf-capability').innerHTML = Object.entries(CAPS)
      .map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
    const scopes = store.projects.map((p) =>
      `<option value="${p.id}" ${String(p.id) === String(pid) ? 'selected' : ''}>${escapeHtml(projectLabel(p, store.projects))}</option>`);
    if (store.isManager) scopes.unshift('<option value="global">全局（所有项目可见）</option>');
    root.querySelector('#pf-scope').innerHTML = scopes.join('');
    refreshProfileRoute();
    await reloadProfiles();
  }

  function closeProfiles() {
    loadRevision += 1;
    profileModal.hidden = true;
  }

  function editProfile(p) {
    editingProfile = p;
    clearValidation();
    root.querySelector('#pf-form-title').textContent = `编辑：${p.name}`;
    root.querySelector('#pf-name').value = p.name;
    root.querySelector('#pf-capability').value = p.capability;
    root.querySelector('#pf-scope').value = p.project_id === null ? 'global' : String(p.project_id);
    root.querySelector('#pf-scope').disabled = true;
    root.querySelector('#pf-capability').disabled = true;
    root.querySelector('#pf-route').disabled = true;
    refreshProfileRoute();
    if (p.provider_code) {
      const opts = optionsFor(p.capability, null);
      const idx = opts.findIndex((o) => o.provider === p.provider_code
        && o.model === p.model_code
        && (!p.execution_mode || o.backend === p.execution_mode));
      if (idx >= 0) root.querySelector('#pf-route').value = String(idx);
    }
    root.querySelector('#pf-params').value = JSON.stringify(p.params, null, 2);
    void syncProfileComfyTools();
    root.querySelector('#pf-default').checked = p.is_default;
    root.querySelector('#pf-reset').hidden = false;
    root.querySelector('#pf-name').focus();
  }

  async function saveProfile() {
    const opened = session;
    const current = () => opened === session && !profileModal.hidden && profileModal.isConnected;
    const errEl = root.querySelector('#pf-error');
    errEl.textContent = '';
    const name = root.querySelector('#pf-name').value.trim();
    const invalid = (id, message) => {
      const field = root.querySelector(id);
      field.setAttribute('aria-invalid', 'true');
      field.focus();
      errEl.textContent = message;
      errEl.scrollIntoView({ block: 'nearest' });
    };
    if (!name) return invalid('#pf-name', '请填写模板名，方便下次查找。');
    let params;
    try {
      params = JSON.parse(root.querySelector('#pf-params').value || '{}');
    } catch {
      return invalid('#pf-params', '参数格式有误，请检查双引号、逗号和括号。没有参数时可填写 {}。');
    }
    if (!params || typeof params !== 'object' || Array.isArray(params)) {
      return invalid('#pf-params', '请用 JSON 对象填写参数，最外层使用花括号 {}。');
    }
    const isDefault = root.querySelector('#pf-default').checked;
    const draft = () => JSON.stringify([editingProfile?.id, ...Array.from(profileModal.querySelectorAll('.pf-edit input,.pf-edit textarea,.pf-edit select'),
      field => field.type === 'checkbox' ? field.checked : field.value)]);
    const submitted = draft();

    try {
      if (editingProfile) {
        await api.updateGenerationProfile(editingProfile.id, { name, params, is_default: isDefault });
      } else {
        const capability = root.querySelector('#pf-capability').value;
        const route = root.querySelector('#pf-route').value;
        const option = route === '' ? null : optionsFor(capability, null)[Number(route)];
        if (route !== '' && !option) {
          errEl.textContent = '绑定的槽位已经不在了。'; return;
        }
        const scope = profileScope();
        // 模板建在哪个项目，列表就切到哪个项目；建全局模板则留在当前项目
        if (scope !== null) profileProjectId = scope;
        await api.createGenerationProfile({
          project_id: scope, name, capability,
          execution_mode: option?.backend || '',
          provider_code: option?.provider || '',
          model_code: option?.model || '',
          params, is_default: isDefault,
        });
      }
    } catch (err) {
      if (current()) {
        errEl.textContent = err.message || '模板未保存，请检查参数后重试。';
        errEl.scrollIntoView({ block: 'nearest' });
      }
      return;
    }
    if (!current()) return;
    // 写入期间可能已开始编辑下一份模板，不要用旧回执清除新输入。
    if (draft() === submitted) resetProfileForm();
    await reloadProfiles(`模板「${name}」已保存`);
  }

  root.querySelector('#gen-profiles').addEventListener('click', openProfiles);
  root.querySelector('#pf-close').addEventListener('click', closeProfiles);
  root.querySelector('#pf-reset').addEventListener('click', resetProfileForm);
  const save = root.querySelector('#pf-save');
  save.addEventListener('click', () => withBusy(save, '保存中…', saveProfile));
  root.querySelector('#pf-capability').addEventListener('change', refreshProfileRoute);
  root.querySelector('#pf-route').addEventListener('change', () => { void syncProfileComfyTools(); });
  root.querySelector('#pf-comfy-ckpt')?.addEventListener('change', (e) => {
    mergeProfileParamJson({ checkpoint: e.target.value.trim() });
  });
  root.querySelector('#pf-comfy-import')?.addEventListener('click', () => {
    root.querySelector('#pf-comfy-file')?.click();
  });
  root.querySelector('#pf-comfy-file')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    const errEl = root.querySelector('#pf-error');
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        errEl.textContent = '导入失败：文件不是有效的 ComfyUI API JSON 对象。';
        return;
      }
      const wfStr = JSON.stringify(parsed);
      if (!mergeProfileParamJson({ workflow_json: wfStr })) return;
      try {
        const pf = await api.comfyuiPreflight({
          workflow_json: wfStr,
          checkpoint: root.querySelector('#pf-comfy-ckpt:not([hidden])')?.value?.trim() || '',
        });
        if (pf.ok) {
          const ph = (pf.placeholders || []).length ? `，识别占位符：${pf.placeholders.join(', ')}` : '';
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `已导入工作流（${pf.node_count} 个节点预检通过${ph}）`, kind: 'ok' },
          }));
        } else {
          const parts = [pf.error, pf.missing_nodes?.length ? `缺节点：${pf.missing_nodes.join(', ')}` : '',
            pf.missing_models?.length ? `缺模型：${pf.missing_models.join(', ')}` : ''].filter(Boolean);
          errEl.textContent = `工作流已导入，但当前 ComfyUI 实例预检提示：${parts.join('；')}`;
        }
      } catch { /* ignore preflight error during offline edit */ }
    } catch {
      errEl.textContent = '导入失败：无法解析所选 JSON 文件。';
    }
  });
  root.querySelector('#pf-list').addEventListener('click', async (e) => {
    const apply = e.target.closest('[data-pf-apply]');
    if (apply) {
      const p = state.profiles.find((x) => String(x.id) === apply.dataset.pfApply);
      if (!p) return;
      closeProfiles();
      if (jobModal.hidden) await openJobModal({ template: p, capability: p.capability });
      else applyProfile(p);
      return;
    }
    const edit = e.target.closest('[data-pf-edit]');
    if (edit) {
      const p = state.profiles.find((x) => String(x.id) === edit.dataset.pfEdit);
      if (p) editProfile(p);
      return;
    }
    const del = e.target.closest('[data-pf-del]');
    if (del) {
      const p = state.profiles.find((x) => String(x.id) === del.dataset.pfDel);
      if (!p) return;
      const opened = session;
      const ok = await confirmDanger({
        title: '删除模板？', body: `「${escapeHtml(p.name)}」会被删掉；已经提交的作业不受影响。`,
        okText: '删除', danger: true,
      });
      if (!ok || opened !== session || profileModal.hidden) return;
      if (await run('删除模板', () => api.deleteGenerationProfile(p.id)) && opened === session && !profileModal.hidden) {
        await reloadProfiles('模板已删除');
      }
    }
  });

  bindModalDismiss(profileModal, closeProfiles);
}
