import { api } from './api.js';
import { store } from './store.js';
import { confirmDanger } from './util.js';
import { renderView, navigationCheckpoint } from './router.js';
import { getShotEntry } from './navstate.js';

// 表单只带离开时已核实的版本。不能以随后异步读到的最新版本替旧提示词背书。
export function workbenchSource(setting) {
  return { from: 'shot', seq: setting.seq, revision: setting.revision, entry: getShotEntry() };
}

export function precheckProblem(check) {
  const items = check?.items;
  const blocked = Array.isArray(items) && items.filter(i => i?.level === '阻塞');
  if (blocked && (check.status === '阻塞' || check.blocking > 0 || blocked.length)) {
    return `预检阻塞 ${check.blocking || blocked.length} 项：` + blocked.map(i => i.text).join('；');
  }
  if (!blocked || !items.length || !['通过','警告'].includes(check.status) || check.blocking !== 0 ||
      items.some(i => !['通过','警告'].includes(i?.level)) || items.length !== check.total) {
    return '预检结果不完整，请重试。';
  }
  return '';
}

// 预填等待时可以继续查看画面。若已转到别处或进入编辑，不打断正在做的事。
export function generationCheckpoint(current) {
  const sameView = navigationCheckpoint();
  const user = store.user?.id;
  return () => sameView() && current() && !store.switchingProject && !store.pendingEpisodeWrite
    && store.user?.id === user && store.can('job:submit')
    && !document.querySelector('.modal:not([hidden]), dialog[open]');
}

// 预检只表明这镜当前能否生成。离开前还需核对使用者看到的设定和路线。
export function bindWorkbenchGeneration(page, d, { readMotion, signal, current, go, canLeaveReview, shotToast }) {
  const plain = page.querySelector('#sw-generate');
  const apply = page.querySelector('#sw-apply-plan');
  let busy = false;
  async function prepare(event) {
    const active = generationCheckpoint(current);
    if (busy || !active() || !canLeaveReview()) return;
    const button = event.currentTarget;
    const plan = button === apply ? readMotion() : null;
    if (button === apply && !plan?.ready) return;
    const shotId = d.shot_id;
    const label = button.textContent;
    busy = true;
    if (plain) plain.disabled = true;
    if (apply) apply.disabled = true;
    button.setAttribute('aria-busy', 'true');
    button.textContent = '核对中…';
    try {
      const check = await api.precheckShot(shotId, plan?.route);
      if (!active()) return;
      const problem = precheckProblem(check);
      if (problem) return shotToast(problem);
      const workflow = plan?.workflow === 'ltx-av' ? await api.comfyuiLtxWorkflow() : null;
      if (!active()) return;
      const latest = await api.shotWorkbench(shotId, undefined, { signal });
      if (!active() || !canLeaveReview()) return;
      if (latest.project_id !== d.project_id || latest.episode_id !== d.episode_id || latest.shot_id !== shotId ||
          !Number.isSafeInteger(d.setting.revision) || latest.setting.revision !== d.setting.revision ||
          latest.setting.seq !== d.setting.seq || (plan && JSON.stringify(latest.video_plan) !== JSON.stringify(d.video_plan))) {
        const refresh = await confirmDanger({ title:'镜头或生成方案已有更新',
          body:'请刷新本镜，核对镜号、提示词、首尾帧和生成参数后再继续。', okText:'刷新本镜',
          danger:false, returnFocus:button, scope:page });
        if (refresh && active() && canLeaveReview()) renderView('shot');
        return;
      }
      if (plan && JSON.stringify(plan) !== JSON.stringify(readMotion())) {
        return shotToast('预检期间参数有变化，请核对后重新预填。');
      }
      const s = latest.setting;
      const params = plan ? { ...plan.params } : {};
      if (workflow) params.workflow_json = JSON.stringify(workflow);
      if (!plan && s.first_frame_image) params.image = s.first_frame_image;
      if (!plan && s.last_frame_image) params.last_frame_image = s.last_frame_image;
      go({ module:'generate', jobPrefill: {
        projectId:d.project_id, episodeId:d.episode_id, shotId, capability:'video', sceneKey:'shot_video',
        shotSource:workbenchSource(s),
        requireReferenceImage:Boolean(plan || params.image || params.last_frame_image),
        requireLastFrame:Boolean(params.last_frame_image),
        prompt:plan ? plan.prompt : (s.prompt || '').trim() || s.summary,
        params:Object.keys(params).length ? params : undefined,
        ...(plan ? { template:{ ...plan.route, params } } : {}),
      } });
    } catch (err) {
      if (active()) shotToast('无法预填，请重试。' + (err.message || ''), 'err');
    } finally {
      busy = false;
      button.removeAttribute('aria-busy');
      if (button.textContent === '核对中…') button.textContent = label;
      if (plain) plain.disabled = false;
      if (apply) apply.disabled = !readMotion()?.ready;
    }
  }
  plain?.addEventListener('click', prepare);
  apply?.addEventListener('click', prepare);
}
