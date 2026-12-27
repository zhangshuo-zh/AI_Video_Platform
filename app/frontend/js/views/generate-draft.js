/** 独立作业与关联分镜使用不同的草稿。附件、工作流、授权和计费确认始终重新选择。 */
import { watchUnload } from '../edit-session.js';
import { tabDraft, textDraft, offerDraft, draftNotice } from '../studio/drafts.js';

// 原镜更新后仍可手动找回编辑过的文字。版本、参考图、参数与费用确认不随草稿恢复。
export function shotPromptDraft(modal, { projectId, episodeId, shotId }, signal) {
  const prompt = modal.querySelector('#jm-prompt');
  const box = tabDraft('shot-prompt', projectId, episodeId, shotId);
  const draft = textDraft({
    box, fields: [prompt], host: modal.querySelector('.gen-form'), signal,
    restored() {
      const check = modal.querySelector('#jm-confirm');
      if (check) check.checked = false;
      prompt.dispatchEvent(new Event('input', { bubbles: true }));
    },
  });
  return {
    close: draft.close,
    submitted() {
      // 提交新版本原文时，不删除尚未采用的旧稿。
      if (box.read()?.[prompt.id] === prompt.value) draft.clear();
      else draft.dispose();
    },
  };
}

function safeField(el) {
  return ['int', 'float', 'number', 'bool'].includes(el.dataset.type)
    || el.dataset.param === 'negative_prompt'
    || (el.tagName === 'SELECT' && !/image|workflow|token|secret|key|path/i.test(el.dataset.param));
}

export function jobDraft(modal, { selectedOption, applyProfile, refreshRouteSelect, renderParams, renderCostSection, linked, signal }) {
  const q = id => modal.querySelector('#jm-' + id);
  const box = tabDraft('job', Number(q('project').value));
  const fields = () => [...modal.querySelectorAll('#jm-params [data-param]')].filter(safeField);
  const snapshot = () => {
    const option = selectedOption();
    return {
      capability: q('capability').value, execution_mode: q('mode').value,
      provider_code: option?.provider || '', model_code: option?.model || '',
      prompt: q('prompt').value,
      params: Object.fromEntries(fields().map(el => [el.dataset.param, el.type === 'checkbox' ? el.checked : el.value])),
    };
  };
  const initial = JSON.stringify(snapshot());
  const saved = box.read();
  let offer, changed = false, persisted = false;
  function save() {
    if (linked() || modal.hidden) return;
    const data = snapshot();
    if (!changed && JSON.stringify(data) === initial) return;
    offer?.remove();
    changed = JSON.stringify(data) !== initial;
    persisted = box.write(changed ? data : null);
  }
  function resume() {
    if (linked()) {
      draftNotice('请先取消分镜选择，再恢复独立作业。');
      return false;
    }
    const caps = [...q('capability').options];
    if (!caps.some(opt => opt.value === saved.capability)) {
      draftNotice('原能力已不可用，请核对提示词和当前模型。');
    } else {
      applyProfile({ capability: saved.capability, execution_mode: saved.execution_mode,
        provider_code: saved.execution_mode === 'default' ? '' : saved.provider_code,
        model_code: saved.model_code });
      if (saved.execution_mode === 'default') {
        q('mode').value = 'default';
        refreshRouteSelect();
      }
      const current = snapshot();
      if (current.provider_code === saved.provider_code && current.model_code === saved.model_code
          && current.execution_mode === saved.execution_mode) {
        const params = {};
        for (const el of fields()) {
          const value = saved.params?.[el.dataset.param];
          if (el.type === 'checkbox' ? typeof value !== 'boolean' : typeof value !== 'string') continue;
          if (el.tagName === 'SELECT' && ![...el.options].some(opt => opt.value === value)) continue;
          params[el.dataset.param] = value;
        }
        renderParams(params);
      } else draftNotice('原模型已变化，仅恢复提示词，请重新核对模型和参数。');
    }
    q('prompt').value = saved.prompt;
    q('prompt').dispatchEvent(new Event('input', { bubbles:true }));
    renderCostSection();
    const confirm = q('confirm');
    if (confirm) confirm.checked = false;
    q('hint').textContent = '草稿已恢复，请重新核对模型、参考图、工作流和费用。';
    q('prompt').focus();
  }
  if (typeof saved?.prompt === 'string') {
    offer = offerDraft(modal.querySelector('.gen-form'), resume, () => { box.write(null); }, '有未提交的独立作业，可恢复提示词和常用参数。');
  }
  const stop = watchUnload(() => changed, signal);
  return {
    save,
    submitted() {
      if (changed && !linked()) box.write(null);
      changed = false;
    },
    close() {
      stop();
      offer?.remove();
      if (changed && persisted) draftNotice('独立作业已暂存，重新打开可恢复。', 'ok');
    },
  };
}
