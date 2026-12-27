import { draftNotice } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { trialMatch } from '../workspace/model-selection.js';
import { precheckQuery } from '../workspace/generation-dispatch.js';
import { formEstimate, modelSpec, paramIssue, takeCloudQuote } from '../model-submission.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { HEALTH_LABEL } from '../validation.js';
import { checkIssueTarget, writeReworkDraft } from '../episode-work.js';
import { attemptFor } from '../studio/attempts.js';


export function createJobSubmit({
  root, readParams, selectedOption, isCloud, alive, closeJobModal, paintDrafts,
  refresh, openDrawer, context, clearDraft, budgetReady, plan,
}) {
    let submitBusy = false;
    async function submitJob() {
      // **入口就置 busy，不是等预检回来才 disabled**（2026-11-10 审计修的真 bug）。
      //
      // 原来 `btn.disabled = true` 在下面 `await api.precheckShot(...)` **之后**，
      // 也就是从点击到按钮变灰之间隔着一整趟网络往返。窗口期内连点两下，
      // 两趟都跑到底：两次 `api.submitJob`，云端就是**两条计费作业**——
      // 而这里恰恰是"云端要勾选确认按供应商计费"的那条路径，重复提交＝重复花钱。
      // 本地轨重复提交只是多一条没用的作业，云端轨是钱。
      //
      // `submitBusy` 是模块变量而不是按钮属性：`paint()` 每 3 秒重画队列，
      // 按钮本身不会重建（它在弹窗里，弹窗不在重画范围内），但用变量更稳——
      // 也顺手挡住"按钮还没禁用但事件已经排在队列里"的第二下。
      // 形状照 `writing.js` 的 `applyAi`（入口 `if (ai.busy) return; ai.busy = true;`）。
      if (submitBusy) return;
      if (plan?.blocked()) return;
      submitBusy = true;
      const submitBtn = root.querySelector('#jm-submit');
      const form = root.querySelector('#job-modal .modal-body');
      if (submitBtn) submitBtn.disabled = true;
      try {
        const { linked, rework, draftState, requireReferenceImage, requireLastFrame, modelTrial } = context();
        // 防止预检等待期间新输入的内容被较早的提交结果清除。
        if (form) form.inert = true;
        const errEl = root.querySelector('#jm-error');
        errEl.textContent = '';
        const projectId = Number(root.querySelector('#jm-project').value);
        const capability = root.querySelector('#jm-capability').value;
        const mode = root.querySelector('#jm-mode').value;
        const prompt = root.querySelector('#jm-prompt').value.trim();
        const invalid = (selector, message) => fieldError(root.querySelector(selector), message, errEl);
        const paramField = name => [...root.querySelectorAll('#jm-params [data-param]')]
          .find(el => el.dataset.param === name) || root.querySelector('#jm-route');
        if (!projectId) return invalid('#jm-project', '先选一个项目。');
        if (!prompt) return invalid('#jm-prompt', '提示词不能为空。');

        const params = readParams();
        if (requireReferenceImage && (capability !== 'video'
            || !root.querySelector('#jm-params [data-param="image"][data-type="image"]')
            || !params.image)) {
          return fieldError(paramField('image'), '请选择支持首帧的图生视频模型，并填写首帧。', errEl);
        }
        if (requireLastFrame && (!root.querySelector('#jm-params [data-param="last_frame_image"][data-type="image"]')
            || !params.last_frame_image)) {
          return fieldError(paramField('last_frame_image'), '请选择支持尾帧的模型，并填写尾帧。', errEl);
        }
        const problem = paramIssue(modelSpec(selectedOption?.()), params);
        if (problem) return fieldError(paramField(problem.name), problem.message, errEl);
        const body = {
          project_id: projectId, capability, prompt,
          params, input_refs: rework?.inputRefs || [],
        };
        if (rework) {
          if (rework.needsRoute) { errEl.textContent = '请选择返工的执行路线和模型。'; return; }
          body.rework_of_job_id = rework.id;
        }
        if (linked?.episodeId) body.episode_id = linked.episodeId;
        if (linked?.segment) {
          const length = linked.segment.end_frame - linked.segment.start_frame;
          if (mode === 'default' || !Number.isInteger(params.frames) || params.frames < length || params.frames > length + 4) {
            errEl.textContent = `请明确选择支持首尾帧的模型，帧数设为 ${length} 至 ${length + 4}。`;
            return;
          }
          body.segment_source = linked.segment;
        }
        if (linked?.shotId) body.shot_id = linked.shotId;
        const shotChanged = () => linked?.shotSource && (linked !== context().linked
          || projectId !== linked.projectId || projectId !== store.currentId || linked.episodeId !== store.currentEpisodeId
          || store.switchingProject || store.pendingEpisodeWrite);
        if (linked?.shotSource) {
          const { revision } = linked.shotSource;
          if (shotChanged() || !Number.isSafeInteger(revision) || revision <= 0) {
            errEl.textContent = '镜头来源已变化，请返回原镜重新核对。';
            errEl.scrollIntoView({ block: 'nearest' });
            return;
          }
          body.expected_shot_revision = revision;
        }
        if (mode !== 'default') {
          const option = selectedOption();
          if (!option) { errEl.textContent = '这一轨没有可用槽位。'; return; }
          body.execution_mode = mode;
          body.provider_code = option.provider;
          body.model_code = option.model;
          const comfyInstId = Number(root.querySelector('#jm-comfy-instance')?.value || 0);
          if (option.provider === 'comfyui' && comfyInstId > 0) {
            body.engine_instance_id = comfyInstId;
          }
          // 健康不是门禁：本地权重没装也能提交，worker 会以 adapter_not_ready 失败，
          // 这条失败比"界面上不让点"更容易查——但要把话说在前面。
          if (option.health_state !== 'ok') {
            root.querySelector('#jm-hint').textContent =
              `提醒：这个槽位当前是「${HEALTH_LABEL[option.health_state] || option.health_state}」——${option.health_detail}`;
          }
        }

        if (modelTrial?.nodeId && body.provider_code!=='comfyui') body.engine_instance_id=modelTrial.nodeId;
        if (!trialMatch(modelTrial,body)) {
          errEl.textContent=modelTrial?.release?'请保持正式版 LoRA、训练底模和实例不变，使用默认工作流。':'试用模型、项目或实例不匹配，请返回模型中心重新选择。';
          return;
        }
        if (isCloud()) {
          const estimate = formEstimate(root, (key, message) => invalid('#jm-' + key, message));
          if (!estimate) return;
          const accepted = takeCloudQuote(root.querySelector('#jm-confirm'), estimate);
          if (!accepted) {
            return invalid('#jm-confirm', '请先勾选确认按供应商计费。');
          }
          Object.assign(body, accepted);
        }

        if (capability === 'video' && selectedOption()?.provider === 'comfyui' && !(await budgetReady())) return;

        if (plan) {
          if (!alive()) return;
          try {
            if (await plan.beforeSubmit(body)) return;
          } catch (err) {
            errEl.textContent = err.message || '分镜预检失败，请重新检查。';
            return;
          }
        }

        // 0037：提交前跑一次统一预检（有镜头才跑——纯文本/资产生成没有"这一镜"可查）。
        // 规则只有一份：`precheck.py` 用的就是 `resolve_provider`／`validate_params`／
        // `health` 这些服务端原判据，所以这里拦下的，提交也一定拦；这里放行的，
        // 提交不会再因为同一类原因失败。警告不拦人，只把话说在前面。
        if (linked?.shotId) {
          try {
            const q = precheckQuery(body, isCloud());
            const check = await api.precheckShot(linked.shotId, q);
            const blockers = (check.items || []).filter((i) => i.level === '阻塞');
            if (blockers.length) {
              errEl.textContent = '预检阻塞：' + blockers.map((b) => b.text).join('；');
              if (store.can('system:config') && blockers.some((b) => b.locate?.module === 'models' && b.locate.sub === 1)) {
                const link = document.createElement('a');
                link.className = 'btn xs';
                link.href = '#models/1';
                link.target = '_blank';
                link.rel = 'noopener';
                link.textContent = '在新标签页查看引擎';
                errEl.append(' ', link);
              }
              return;
            }
            const warns = (check.items || []).filter((i) => i.level === '警告');
            if (warns.length) {
              root.querySelector('#jm-hint').textContent =
                '预检提醒：' + warns.map((w) => w.text).join('；');
            }
          } catch (err) {
            // 预检自己读不到时不拦提交：提交路径上还有同一套服务端判据兜底，
            // 为了"检查工具坏了"就把人锁在门外是另一种不公平
            root.querySelector('#jm-hint').textContent =
              `预检没跑成（${err.message || '未知错误'}），仍会由服务端在提交时把关。`;
          }
        }

        // 按钮在这里**已经**灰了（入口处），不必再 disabled 一次。
        try {
          if (!alive() || (plan && context().linked !== linked)) return;
          const submittingDraft = draftState;
          if (rework?.issue) {
            // 预检可能耗时，派发可在此期间被撤销。无法复查时保留草稿。
            await checkIssueTarget(projectId, body.episode_id, body.shot_id, rework.id, rework.issue);
            if (!alive() || context().draftState !== submittingDraft || context().linked !== linked
                || store.currentId !== projectId || store.currentEpisodeId !== body.episode_id) return;
            body.rework_issue_id = rework.issue.id;
            body.rework_issue_revision = rework.issue.revision;
          }
          const attempt = submittingDraft?.data.attemptKey
            ? { key: submittingDraft.data.attemptKey } : await attemptFor(body);
          body.idempotency_key = attempt.key;
          if (!alive() || (modelTrial && context().modelTrial !== modelTrial)) return;
          if (shotChanged()) throw new Error('预检期间已切换项目或分集，请重新选择镜头。');
          const job = await api.submitJob(body);
          if (!job?.id) throw Object.assign(new Error('未收到作业号'), { outcomeUnknown: true });
          attempt.clear?.();
          modelTrial?.onSubmitted?.(job.id);
          if (submittingDraft) writeReworkDraft(submittingDraft.key, null);
          if (!alive()) return;
          clearDraft();
          closeJobModal();
          paintDrafts();
          try {
            await refresh();
            if (alive()) openDrawer(job.id);
          } catch {
            draftNotice(`作业 #${job.id} 已提交，列表刷新失败，请稍后刷新查看。`);
          }
        } catch (err) {
          errEl.textContent = err.outcomeUnknown
            ? '提交结果尚未确认，服务端可能已创建作业。请先关闭弹窗，在作业列表核对本次任务，避免重复提交。'
            : (err.message || '提交失败');
          if (alive() && linked?.shotSource) errEl.scrollIntoView({ block: 'nearest' });
        }
      } finally {
        // **必须在这里复位**：上面有 6 处提前 return（没选项目、没写提示词、
        // 没有可用槽位、云端数量/单价/来源没填、没勾确认、预检阻塞），
        // 任何一条把 busy 留在 true，这个弹窗的提交按钮就**永久变灰**，
        // 人只能刷新整页才能再提交一次。外层 try/finally 就是为这个兜的。
        submitBusy = false;
        if (form) form.inert = false;
        if (submitBtn) submitBtn.disabled = false;
      }
    }

    return { submitJob, busy: () => submitBusy };
}
