import { generationCheckpoint, precheckProblem, workbenchSource } from './workbench-generation.js';
import { fluteAction, loadBoard } from './flute-board.js';
import { api, get, send } from './api.js';
import { readReworkDraft } from './episode-work.js';
import { confirmDanger } from './util.js';
import { editorHtml, previewText } from './shot-workflow-view.js';
export { workflowCard } from './shot-workflow-view.js';

function selectPreset(item) {
  const definition = structuredClone(item.definition);
  const video = definition.stages.findIndex(s => ['wan', 'ltx'].includes(s.model));
  return { definition, index: Math.max(0, video), overrides: definition.stages.map(() => ({})),
    builtin: item.id ? null : definition.style, saved: item.id ? item : null, name: item.id ? item.name : '',
    sourceId: '', dirty: false };
}

function move(list, from, to) {
  list.splice(to, 0, list.splice(from, 1)[0]);
}

export function bindShotWorkflow(root, data, { current, signal, go }) {
  const host = root.querySelector('#sw-workflows');
  if (!host) return;
  const editor = host.querySelector('[data-wf-editor]');
  const status = host.querySelector('[data-wf-status]');
  const { project_id: projectId, episode_id: episodeId, shot_id: shotId } = data;
  const url = `/api/shots/${shotId}/workflows`;
  const presets = `/api/projects/${projectId}/shot-workflows`;
  let lib, state, busy = false;
  const active = () => current() && host.isConnected;
  const stage = () => state.definition.stages[state.index];
  const notice = (message, error = false) => {
    status.textContent = message;
    status.classList.toggle('wf-error', error);
  };
  const render = () => {
    editor.innerHTML = editorHtml(lib, state, data);
    const panel = editor.querySelector('.wf-flute');
    if (panel) panel.ontoggle = () => { if (panel.isConnected) lib.board.open = panel.open; };
  };
  const setPreset = async next => {
    const board = await loadBoard(url, next.definition.style, signal);
    if (active()) { state = next; lib.board = board; }
  };
  const askWorkflowChange = (title, body, okText) => confirmDanger({ title, body, okText, scope: host });
  async function run(task) {
    if (busy || !active()) return;
    busy = true;
    editor.inert = true;
    notice('处理中…');
    try {
      await task();
    } catch (err) {
      if (active()) notice(err.message || '操作失败，请稍后重试', true);
    } finally {
      if (active()) {
        if (status.textContent === '处理中…') notice('');
        editor.inert = false;
      }
      busy = false;
    }
  }
  host.addEventListener('toggle', () => {
    if (!host.open || lib) return;
    run(async () => {
      const result = await get(url, { signal });
      if (!active()) return;
      if (result.revision !== data.setting.revision) throw new Error('镜头已更新，请刷新再编辑工作流。');
      result.board = await loadBoard(url, result.builtins[0].definition.style, signal);
      if (!active()) return;
      lib = result;
      state = selectPreset(lib.builtins[0]);
      render();
    });
  }, { signal });

  async function save(action) {
    const id = state.saved?.id;
    const revision = state.saved?.revision;
    if (action === 'delete') {
      if (!await askWorkflowChange('删除项目预设？', '只移除该预设，保留已生成的作业与签字。', '删除') || !active()) return;
      await send('DELETE', `${presets}/${id}?revision=${revision}`, undefined, { signal });
      if (!active()) return;
      lib.presets = lib.presets.filter(p => p.id !== id);
      await setPreset(selectPreset(lib.builtins[0]));
      if (!active()) return;
      notice('已删除项目预设。');
    } else {
      if (!state.name.trim()) throw new Error('请填写项目预设名。');
      const body = { name: state.name.trim(), definition: state.definition };
      const result = action === 'save' ? await send('POST', presets, body, { signal })
        : await send('PUT', `${presets}/${id}`, { ...body, revision }, { signal });
      if (!active()) return;
      lib.presets = [...lib.presets.filter(p => p.id !== result.id), result];
      Object.assign(state, { saved: result, name: result.name, dirty: false });
      notice(`已保存「${result.name}」v${result.revision}，其他镜头可直接载入。`);
    }
    render();
  }

  async function apply(previewOnly) {
    const mayNavigate = generationCheckpoint(active);
    if (lib.board.dirty) throw new Error('请先保存状态图，再预览或送单');
    const body = { style: state.definition.style, stage: stage(), revision: data.setting.revision,
      board_version: lib.board.version,
      overrides: state.overrides[state.index] };
    const plan = await send('POST', url + '/preview', body, { signal });
    if (!active()) return;
    const preview = editor.querySelector('.wf-preview');
    preview.textContent = previewText(plan, lib, stage());
    preview.hidden = false;
    if (previewOnly) {
      notice('仅预览本模块，尚未提交。');
      return;
    }
    const { route, params, prompt } = plan;
    const check = await api.precheckShot(shotId, route);
    if (!mayNavigate()) return;
    const problem = precheckProblem(check);
    if (problem) throw new Error(problem);
    const id = Number(state.sourceId);
    if (id && readReworkDraft(projectId, episodeId, shotId, id, null, true)) {
      throw new Error('这次返工已有本机草稿。请先在生成中心继续或删除草稿，再带入新方案。');
    }
    go({ module: 'generate', jobPrefill: { projectId, episodeId, shotId, capability: route.capability,
      shotSource: id ? null : workbenchSource(data.setting),
      sceneKey: route.capability === 'video' ? 'shot_video' : '', requireReferenceImage: route.capability === 'video',
      requireLastFrame: Boolean(params.last_frame_image), prompt, params, template: { ...route, params },
      rework: id ? { id, workflow: true, note: '组合工作流 · ' + stage().title, inputRefs: [] } : null } });
  }

  editor.addEventListener('input', event => {
    const el = event.target;
    if (busy || el.tagName === 'SELECT' || !active()) return;
    if (el.id === 'wf-name') state.name = el.value;
    if (el.id === 'wf-title') stage().title = el.value;
    if (el.id === 'wf-negative') stage().negative = el.value;
    if (el.id === 'wf-inherit') stage().inherit_negative = el.checked;
    if (el.hasAttribute('data-value')) stage().blocks[el.dataset.value].value = el.value;
    if (el.hasAttribute('data-number')) stage()[el.dataset.number] = el.value === '' ? null : Number(el.value);
    state.dirty = true;
    editor.querySelector('.wf-preview').hidden = true;
    notice('');
  }, { signal });

  editor.addEventListener('change', event => {
    const el = event.target;
    if (el.tagName !== 'SELECT' || el.id === 'wf-block') return;
    const value = el.value;
    run(async () => {
      const i = state.index;
      if (el.hasAttribute('data-leg')) {
        lib.board.picks[el.dataset.leg] = value;
        return;
      }
      if (el.hasAttribute('data-flute-ref')) {
        const b = lib.board, key = el.dataset.fluteRef;
        if (value) b.slots[key] = value;
        else delete b.slots[key];
        b.invalid = b.invalid.filter(k => k !== key);
        b.dirty = b.open = true;
        b.picks = [];
        render();
        notice('状态图已改动，请先保存。');
        return;
      }
      if ((el.id === 'wf-preset' || el.id === 'wf-style') && lib.board.dirty) {
        render();
        throw new Error('请先保存状态图，再切换工作流或画风。');
      }
      if (el.id === 'wf-preset') {
        if ((state.dirty || state.overrides.some(o => Object.keys(o).length))
            && !await askWorkflowChange('载入其他工作流？', '会丢弃未保存的调整和本镜临时替换。', '载入')) {
          if (active()) el.value = state.saved?.id || state.builtin;
          return;
        }
        if (!active()) return;
        await setPreset(selectPreset(lib.presets.find(p => String(p.id) === value) ||
          lib.builtins.find(p => p.definition.style === value)));
        if (!active()) return;
      } else if (el.id === 'wf-rework') {
        state.sourceId = value;
      } else if (el.hasAttribute('data-image')) {
        if (value) state.overrides[i][el.dataset.image] = value;
        else delete state.overrides[i][el.dataset.image];
      } else {
        if (el.id === 'wf-model') {
          const before = stage();
          const next = structuredClone(lib.defaults[value]);
          const fewer = before.refs.length > next.refs.length;
          if (fewer && !await askWorkflowChange('切换为单图模型？', '保留第一张参考图、种子与提示模块。额外参考图和负面词会移除，采样与尺寸使用新模型默认值。', '切换')) {
            if (active()) el.value = before.model;
            return;
          }
          if (!active()) return;
          next.refs[0] = before.refs[0];
          state.overrides[i] = state.overrides[i][0] ? { 0: state.overrides[i][0] } : {};
          state.definition.stages[i] = { ...next, seed: before.seed, blocks: before.blocks, title: before.title };
          notice('已应用新模型默认参数，请核对参考图、尺寸和采样设置。');
        }
        if (el.id === 'wf-style') {
          const board = await loadBoard(url, value, signal);
          if (!active()) return;
          lib.board = board;
          state.definition.style = value;
          notice('仅切换画风与状态图。若要同时切换模型，请重新载入对应方案。');
        }
        if (el.hasAttribute('data-source')) {
          stage().refs[el.dataset.source] = value;
          delete state.overrides[i][el.dataset.source];
        }
        if (el.hasAttribute('data-value')) stage().blocks[el.dataset.value].value = value;
        state.dirty = true;
      }
      render();
    });
  }, { signal });

  editor.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button || button.disabled) return;
    const action = button.dataset.wf;
    run(async () => {
      if (button.dataset.flute) return fluteAction(button.dataset.flute,
        { lib, state, data, url, editor, signal, render, notice, active });
      if (action === 'delete' && lib.board.dirty) throw new Error('请先保存状态图');
      if (['save', 'update', 'delete'].includes(action)) return save(action);
      if (['preview', 'apply'].includes(action)) return apply(action === 'preview');
      const { stages } = state.definition;
      const i = state.index;
      const blocks = stage().blocks;
      const b = Number(button.closest('[data-block]')?.dataset.block);
      if (button.hasAttribute('data-stage')) state.index = Number(button.dataset.stage);
      else {
        if (action === 'add') {
          const kind = editor.querySelector('#wf-block').value;
          blocks.push({ kind, value: kind === 'motion' ? 'auto' : '' });
        }
        if (action === 'remove') blocks.splice(b, 1);
        if (['up', 'down'].includes(action)) move(blocks, b, b + (action === 'up' ? -1 : 1));
        if (action === 'drop') {
          stages.splice(i, 1);
          state.overrides.splice(i, 1);
          state.index = Math.min(i, stages.length - 1);
        }
        if (['left', 'right'].includes(action)) {
          state.index += action === 'left' ? -1 : 1;
          for (const list of [stages, state.overrides]) move(list, i, state.index);
        }
        if (['copy', 'addImage', 'addVideo'].includes(action)) {
          const src = action === 'copy' ? stage() : lib.defaults[action === 'addImage' ? 'klein' : 'wan'];
          stages.splice(i + 1, 0, structuredClone(src));
          state.overrides.splice(i + 1, 0, action === 'copy' ? { ...state.overrides[i] } : {});
          state.index++;
        }
        state.dirty = true;
      }
      if (state.index !== i || action === 'drop') state.sourceId = '';
      render();
    });
  }, { signal });
}
