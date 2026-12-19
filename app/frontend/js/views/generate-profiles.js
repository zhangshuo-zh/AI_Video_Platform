import { api } from '../api.js';
import { store } from '../store.js';
import { CAPS } from '../enums.js';
import { loadComfyCheckpoints, checkpointOptionsMarkup } from '../comfyui.js';
import { bindModalDismiss, confirmDanger, escapeHtml, run, skeleton, errorBox } from '../util.js';

export function bindJobProfiles({
  root, state, profileModal, jobModal, optionsFor, refreshTemplateSelect, openJobModal, applyProfile,
}) {
  let editingProfile = null;
  let profileProjectId = null;
  let loadRevision = 0;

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

  function resetProfileForm() {
    editingProfile = null;
    root.querySelector('#pf-form-title').textContent = '新建模板';
    root.querySelector('#pf-name').value = '';
    root.querySelector('#pf-params').value = '{}';
    root.querySelector('#pf-default').checked = false;
    root.querySelector('#pf-error').textContent = '';
    root.querySelector('#pf-reset').hidden = true;
    root.querySelector('#pf-scope').disabled = false;
    root.querySelector('#pf-capability').disabled = false;
    root.querySelector('#pf-route').disabled = false;
    refreshProfileRoute();
  }

  function profileListHtml() {
    if (!state.profiles.length) {
      return '<p class="hint">还没有模板。下面建一个：下次提交同一类镜头就不用重填参数。</p>';
    }
    return state.profiles.map((p) => `
      <div class="pf-row" data-profile="${p.id}">
        <div class="pf-main">
          <b>${escapeHtml(p.name)}</b>
          <div class="pf-meta">
            <span class="chip plain">${escapeHtml(p.capability_label)}</span>
            <span class="chip ${p.project_id === null ? 'blue' : 'gray'}">${p.project_id === null
              ? '全局' : escapeHtml(p.project_name || '本项目')}</span>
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

  async function reloadProfiles() {
    const revision = ++loadRevision;
    const profiles = await api.generationProfiles(profileProjectId || undefined);
    if (revision !== loadRevision || profileModal.hidden) return;
    state.profiles = profiles;
    root.querySelector('#pf-list').innerHTML = profileListHtml();
    refreshTemplateSelect();
  }

  async function openProfiles() {
    profileModal.hidden = false;
    resetProfileForm();
    // 列表跟着这一轮打开时的项目走；保存/删除后也回到同一个项目，
    // 不拿"当前顶栏项目"去重拉——那会把刚建的模板从列表里洗掉。
    profileProjectId = state.projectId || store.currentId || store.projects[0]?.id || null;
    const pid = profileProjectId || '';
    root.querySelector('#pf-capability').innerHTML = Object.entries(CAPS)
      .map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
    const scopes = store.projects.map((p) =>
      `<option value="${p.id}" ${String(p.id) === String(pid) ? 'selected' : ''}>${escapeHtml(p.name)}</option>`);
    if (store.isManager) scopes.unshift('<option value="global">全局（所有项目可见）</option>');
    root.querySelector('#pf-scope').innerHTML = scopes.join('');
    root.querySelector('#pf-list').innerHTML = skeleton(3, 'card');
    refreshProfileRoute();
    try {
      await reloadProfiles();
    } catch (err) {
      root.querySelector('#pf-list').innerHTML = errorBox('参数模板', err, false);
    }
  }

  function closeProfiles() {
    loadRevision += 1;
    profileModal.hidden = true;
  }

  function editProfile(p) {
    editingProfile = p;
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
    const errEl = root.querySelector('#pf-error');
    errEl.textContent = '';
    const name = root.querySelector('#pf-name').value.trim();
    if (!name) { errEl.textContent = '模板名不能为空。'; return; }
    let params;
    try {
      params = JSON.parse(root.querySelector('#pf-params').value || '{}');
    } catch {
      errEl.textContent = '参数不是合法 JSON。'; return;
    }
    if (!params || typeof params !== 'object' || Array.isArray(params)) {
      errEl.textContent = '参数必须是一个对象。'; return;
    }
    const isDefault = root.querySelector('#pf-default').checked;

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
      resetProfileForm();
      await reloadProfiles();
    } catch (err) {
      errEl.textContent = err.message || '保存失败';
    }
  }

  root.querySelector('#gen-profiles').addEventListener('click', openProfiles);
  root.querySelector('#pf-close').addEventListener('click', closeProfiles);
  root.querySelector('#pf-reset').addEventListener('click', resetProfileForm);
  root.querySelector('#pf-save').addEventListener('click', saveProfile);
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
      const ok = await confirmDanger({
        title: '删除模板？', body: `「${escapeHtml(p.name)}」会被删掉；已经提交的作业不受影响。`,
        okText: '删除', danger: true,
      });
      if (!ok) return;
      if (await run('删除模板', () => api.deleteGenerationProfile(p.id))) {
        await reloadProfiles();
      }
    }
  });

  bindModalDismiss(profileModal, closeProfiles);
}
