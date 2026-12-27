/** 生成中心的筛选条件、分页游标与返回位置。不保存列表内容和批量操作选择。 */
import { recoveryKey } from './job-recovery.js';

export const ORPHAN = '__orphan__';
export const ACTIVE_PROJECTS = '__active__';

export function queueQuery(state, includeHistory) {
  const orphan = state.projectId === ORPHAN;
  const active = state.projectId === ACTIVE_PROJECTS;
  const recovery = recoveryKey(state.status);
  return {
    project_id: orphan || active ? undefined : state.projectId,
    orphan_only: orphan || undefined,
    active_only: active || undefined,
    status: recovery ? undefined : state.status, recovery,
    capability: state.capability, execution_mode: state.mode,
    q: state.q, limit: state.pageSize,
    offset: Math.max(0, (state.page - 1) * state.pageSize),
    before_id: state.page > 1 && state.anchorId ? state.anchorId : undefined,
    hide_superseded: (!recovery && !state.q && !includeHistory) ? 'true' : undefined,
  };
}

const fields = { projectId: 'project', status: 'status', capability: 'capability', mode: 'mode', q: 'q' };

export function rememberQueue(state, showHistory, showOrphans) {
  const { page, pageSize, anchorId } = state;
  const filters = Object.fromEntries(Object.keys(fields).map(key => [key, state[key]]));
  return { filters: { ...filters, page, pageSize, anchorId }, showHistory, showOrphans };
}

export function reflectQueue(root, state, showHistory) {
  for (const [key, field] of Object.entries(fields)) root.querySelector('#gen-' + field).value = state[key];
  root.querySelector('#gen-show-superseded').checked = showHistory;
}
