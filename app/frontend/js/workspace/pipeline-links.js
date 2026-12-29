/** 产线往返只交接编号。以已切换成功的账号、项目、分集为界，重读运行和节点状态。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { getParam, getSub } from '../navstate.js';
import { navigationCheckpoint } from '../router.js';
import { store } from '../store.js';
import { localPosition } from './preparation.js';

const links = () => localPosition('pipelineLinks');
const valid = n => Number.isSafeInteger(n) && n > 0;
const available = () => store.can('job:read') && !store.switchingProject && !store.pendingEpisodeWrite;
const current = ref => ref && ref.project_id === store.currentId && ref.episode_id === store.currentEpisodeId;

export function openPipelineRun({ project_id, episode_id, id, node_key, season_id }, onEnter) {
  if (!available() || project_id !== store.currentId || !valid(episode_id) || (id != null && !valid(id))) return;
  return gotoEntry({ module:'pipeline', sub:0, project_id, episode_id, onEnter() {
    const state = links();
    state.pending = { project_id, episode_id, id, node_key, season_id, returning:id && state.back?.id === id };
    onEnter?.();
  } });
}

export function requestedPipelineRun() {
  const ref = links().pending;
  return current(ref) ? ref.id : undefined;
}

// 工作台的「本集」优先未结束的运行；作业、整季的精确定位不可退回其他运行。
export function takePipelineRun(list, position, prior) {
  const state = links();
  const ref = state.pending;
  if (!ref) {
    if (prior) delete position.pipelineMiss;
    if (state.reveal?.id !== prior) delete state.reveal;
    if (state.season?.id !== prior) delete state.season;
    return prior;
  }
  delete state.pending;
  delete state.reveal;
  delete state.season;
  delete position.pipelineMiss;
  const matches = list.filter(row => current(row) && current(ref));
  const selected = ref.id ? matches.find(r => r.id === ref.id)
    : matches.find(r => !r.finished_at && !r.cancelled) || matches[0];
  // 只在原路返回同一条运行时延续搜索。主动查另一集或跳到历史节点时要让目标卡片可见。
  if (!ref.returning || !selected || selected.id !== prior) {
    Object.assign(position, {filter:'all', query:'', scroll:0, horizontal:0});
  }
  if (!selected) {
    position.pipelineMiss = ref.id
      ? '找不到本集的指定运行，请核对分集或刷新。'
      : '最近的运行记录中没有本集。' + (store.can('job:submit')
        ? '可发起新运行，或选择其他分集查看。' : '请选择其他分集查看。');
    return null;
  }
  if (ref.node_key) {
    position.nodes ??= {};
    position.nodes[selected.id] = ref.node_key;
  }
  state.reveal = { ...ref, id:selected.id };
  if (valid(ref.season_id)) state.season = state.reveal;
  return selected.id;
}

export function fromPipeline(detail, target, nodeKey) {
  const { id, project_id, episode_id } = detail;
  if (!available() || project_id !== store.currentId || !valid(episode_id) || !valid(id)) return;
  const season = links().season;
  const season_id = season?.id === id ? season.season_id : undefined;
  gotoEntry({ ...target, project_id, episode_id, onEnter() {
    links().back = { id, project_id, episode_id, node_key:nodeKey, season_id,
      module:target.module, job:target.job_id };
  } });
}

export function pipelineLinks(detail) {
  const season = links().season;
  return `<nav class="pl-links" aria-label="关联工作区">
    ${season?.id === detail.id ? `<button class="btn sm" type="button" data-pl-to="season">返回批次 #${season.season_id}</button>` : ''}
    ${store.can('project:read') ? '<button class="btn sm" type="button" data-pl-to="production"><svg aria-hidden="true"><use href="#ic-board"/></svg>本集待办</button>' : ''}
    <button class="btn sm" type="button" data-pl-to="monitor"><svg aria-hidden="true"><use href="#ic-sub-pulse"/></svg>平台监控</button>
  </nav>`;
}

export function revealPipelineRun(host, detail, position) {
  const state = links();
  host.querySelector('.pl-links')?.addEventListener('click', event => {
    const module = event.target.closest('[data-pl-to]')?.dataset.plTo;
    if (!module || !host.isConnected || state !== links() || !available()) return;
    if (module === 'season') {
      const season = state.season;
      if (season?.id !== detail.id) return;
      return gotoEntry({module:'pipeline', sub:2, project_id:detail.project_id, onEnter() {
        localPosition('pipeline').seasonId = season.season_id;
      }});
    }
    const node = host.querySelector('[data-current-node]')?.dataset.currentNode || position.nodes?.[detail.id];
    fromPipeline(detail, {module, param:module === 'production' ? 'tasks' : undefined}, node);
  });
  const target = state.reveal;
  if (!target || target.id !== detail.id || !current(detail)) return;
  delete state.reveal;
  const node = target.node_key && [...host.querySelectorAll('[data-pl-key]')]
    .find(row => row.dataset.plKey === target.node_key && row.getClientRects().length);
  const item = node || host.querySelector('#pl-detail');
  if (!item) return;
  item.tabIndex = -1;
  item.focus({ preventScroll:true });
  if (node) item.scrollIntoView({ block:'nearest' });
  else if (item.getBoundingClientRect().top > innerHeight / 2) item.scrollIntoView({ block:'start' });
}

export function pipelineBack(module) {
  const ref = links().back;
  return ref?.module === module && current(ref) && store.can('job:read') ? ref : null;
}

export function mountPipelineLinks(root, id) {
  const state = links();
  if (id !== 'pipeline' || getSub(id)) {
    delete state.pending;
    delete state.reveal;
    delete state.season;
  }
  if (state.back?.module !== id || (id === 'generate' && getParam(id) !== state.back?.job)
      || (id === 'production' && root.querySelector('[data-project-desk]'))) delete state.back;
  if (id !== 'production' || !store.can('job:read')) return;
  const back = pipelineBack(id);
  const button = root.querySelector('#pb-pipeline');
  if (button && back) {
    button.dataset.returnPipeline = back.id;
    button.textContent = '返回产线 #' + back.id;
  }
  // 跨集的逐行入口由工作台列表委托处理，筛选或换阶段后不再沿用旧按钮。
  button?.addEventListener('click', () => {
    if (!button.isConnected || state !== links() || button.closest('[hidden]')) return;
    if (back) return openPipelineRun(back);
    const episode_id = store.currentEpisodeId;
    if (!episode_id) return gotoEntry({module:'pipeline',sub:0});
    openPipelineRun({project_id:store.currentId, episode_id});
  });
}

// 来自运行详情的作业即使读取失败也能返回。从队列独立打开时，input_refs 只是线索，
// 还要再用该运行的节点或重试事件核对绑定，防止误认同名节点或变更过的输入引用。
export function mountPipelineJob(root, id, job, signal) {
  const prior = root.querySelector('#gen-drawer [data-return-pipeline]');
  if (!job) prior?.remove();
  if (!store.can('job:read')) return;
  const source = pipelineBack('generate');
  const back = source?.job === id ? source : null;
  const hint = job?.project_id === store.currentId && valid(job?.episode_id)
    && job.input_refs?.find(ref => valid(ref?.pipeline_run_id) && typeof ref.node_key === 'string' && ref.node_key);
  if (!back && !hint) { prior?.remove(); return; }
  if (job && prior?.dataset.pipelineJob === String(id)) return;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn sm';
  btn.dataset.pipelineJob = id;
  btn.dataset.returnPipeline = back?.id || hint.pipeline_run_id;
  btn.textContent = (back ? '返回产线 #' : '定位产线 #') + btn.dataset.returnPipeline;
  const state = links();
  btn.onclick = async () => {
    const here = navigationCheckpoint();
    const live = () => !signal?.aborted && btn.isConnected && !btn.closest('[hidden]') && state === links() && available() && here();
    if (!live()) return;
    if (back) return openPipelineRun(back);
    btn.disabled = true;
    const title = btn.textContent;
    btn.textContent = '核对来源…';
    btn.setAttribute('aria-busy','true');
    try {
      const run = await api.pipelineRun(hint.pipeline_run_id, {signal});
      if (!live()) return;
      if (run.id !== hint.pipeline_run_id || run.project_id !== job.project_id || run.episode_id !== job.episode_id
          || !run.nodes.some(n => n.node_key === hint.node_key && (n.job_id === id ||
            run.events.some(e => e.node_id === n.id && e.event_type === 'node_retried' && e.payload?.old_job_id === id)))) {
        throw new Error('作业与产线记录不匹配，请核对来源。');
      }
      openPipelineRun({ id:run.id, project_id:run.project_id, episode_id:run.episode_id, node_key:hint.node_key });
    } catch (err) {
      if (live()) window.dispatchEvent(new CustomEvent('app:toast',
        {detail:{kind:'err',text:err?.message || '未能核对产线来源，请重试。'}}));
    } finally {
      btn.disabled = false;
      btn.textContent = title;
      btn.removeAttribute('aria-busy');
    }
  };
  root.querySelector('#gen-drawer-title')?.parentElement.append(btn);
}
