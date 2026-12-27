/** 智能体跨页只交接定位编号。签字、作业与产线仍由各自的页面读取和核验。 */
import { gotoEntry } from '../goto.js';
import { getParam, getSub } from '../navstate.js';
import { store } from '../store.js';
import { localPosition } from './preparation.js';
import { openPipelineRun } from './pipeline-links.js';

const links = () => localPosition('agentLinks');
const valid = id => Number.isSafeInteger(id) && id > 0;
const available = () => store.can('project:read') && !store.switchingProject && !store.pendingEpisodeWrite;
const link = (to, icon, text) => `<button type="button" class="btn sm" data-agent-to="${to}">
  <svg aria-hidden="true"><use href="#ic-${icon}"/></svg>${text}</button>`;

export function agentLinks(run) {
  if (!valid(run.id) || run.project_id !== store.currentId || !store.can('project:read')) return '';
  const episode = valid(run.episode_id) ? run.episode_id : '';
  const jobs = store.can('job:read');
  return `<nav class="pl-links" aria-label="关联工作区" data-agent-links data-run-id="${run.id}"
    data-project-id="${run.project_id}" data-episode-id="${episode}">
    ${link('production', 'board', episode ? '本集待办' : '生产工作台')}
    ${jobs && episode ? link('pipeline', 'pipeline', '本集产线') : ''}
    ${jobs ? link('generate', 'generate', '生成队列') : ''}
    ${link('monitor', 'sub-pulse', '平台监控')}
  </nav>`;
}

export function bindAgentLinks(root, signal) {
  const owner = store.user;
  const pid = store.currentId;
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-agent-to],[data-goto-review],[data-goto-job]');
    if (!button?.isConnected || button.disabled || button.closest('[hidden]') || signal.aborted
        || owner !== store.user || pid !== store.currentId || !available()) return;
    const data = button.closest('[data-agent-links]')?.dataset || button.dataset;
    const run = Number(data.runId);
    const project = Number(data.projectId || pid);
    const episode = Number(data.episodeId) || undefined;
    const { agentTo, gotoReview, gotoJob, stepId } = button.dataset;
    const module = gotoReview === '2' ? 'review' : gotoJob ? 'generate' : agentTo;
    // 平台监控自己记住来源页及其参数，含未展开运行时的工作台入口。
    if (module === 'monitor') return gotoEntry({module});
    if (!valid(run) || !valid(project) || (module !== 'review' && project !== pid)) return;
    const job = gotoJob ? Number(gotoJob) : undefined;
    const step = Number(stepId);
    const onEnter = () => {
      if (owner === store.user && project === store.currentId) {
        links().back = { module, run, project, job, step };
      }
    };
    if (module === 'review' && valid(step) && store.can('review:read')) {
      return gotoEntry({module, sub:2, project_id:project, switchProject:project !== pid,
        episode_id:project !== pid ? episode : undefined, onEnter});
    }
    if (module === 'production') {
      return gotoEntry({module, project_id:pid, episode_id:episode, param:episode ? 'tasks' : undefined, onEnter});
    }
    if (!store.can('job:read')) return;
    if (module === 'pipeline') return openPipelineRun({ project_id:pid, episode_id:episode }, onEnter);
    if (module === 'generate' && (!gotoJob || valid(job))) {
      return gotoEntry({module, sub:0, project_id:pid, job_id:job, onEnter});
    }
  }, {signal});
}

export function agentApprovalTarget() {
  const ref = links().back;
  return ref?.module === 'review' && ref.project === store.currentId && store.can('review:read') ? ref : null;
}

export function mountAgentReturn(root, id, job) {
  if (job) root.querySelector('#gen-drawer [data-back-agent]')?.remove();
  const state = links();
  const ref = state.back;
  if (!ref) return;
  if (ref.module !== id || ref.project !== store.currentId || !store.can('project:read')
      || (id === 'review' && (getSub(id) !== 2 || !store.can('review:read')))
      || (id === 'pipeline' && getSub(id))
      || (id === 'generate' && ref.job && getParam(id) !== ref.job)) {
    delete state.back;
    return;
  }
  if (id === 'generate' && ref.job !== job) return;
  const head = job ? root.querySelector('#gen-drawer-title')?.parentElement
    : root.querySelector('.page-head .right') || root.querySelector('.page-head');
  if (!head || head.querySelector('[data-back-agent]')) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn sm';
  button.dataset.backAgent = ref.run;
  button.textContent = '返回智能体 #' + ref.run;
  button.onclick = () => {
    if (!button.isConnected || button.closest('[hidden]') || ref !== links().back || !available()) return;
    gotoEntry({ module:'agents', sub:0, param:ref.run, project_id:ref.project });
  };
  head.append(button);
}
