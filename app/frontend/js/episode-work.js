import { api } from './api.js';
import { gotoEntry } from './goto.js';
import { store } from './store.js';
import { subjects } from './ui/review-cues.js';
import { issueTime } from './issue-work-view.js';

export const SHOT_TASK_GROUPS = {
  assets: '缺素材', storyboard: '补分镜', video: '待做视频', review: '待审核', rework: '返工', failed: '作业异常',
};

/** 工作台、刷新恢复和“继续下一镜”只在可处理的同一组里移动。 */
export function shotTasks(board) {
  const links = board.handoffs || [];
  const tracked = new Set(links.filter(t => ['attention', 'running'].includes(t.kind)).map(t => t.job_id));
  const tasks = (board.shot_tasks || []).filter(t =>
    !(tracked.has(t.job_id) && (t.group === 'failed' || (t.group === 'rework' && !t.can_review))));
  for (const t of links) {
    if (t.shot_id && ['storyboard', 'video'].includes(t.kind)) tasks.push({ ...t, group: t.kind });
  }
  return tasks;
}

// 本机浏览器内按登录账号、项目与集分隔。存储被禁用时仍可在当前页面往下处理。
const memory = new Map();
function prefix(projectId, episodeId) {
  return `fv-episode-work:v1:${store.user?.id}:${projectId}:${episodeId}:`;
}

function read(key) {
  if (memory.has(key)) return memory.get(key);
  try {
    const value = localStorage.getItem(key);
    return value ? JSON.parse(value) : null;
  } catch {
    return memory.get(key) ?? null;
  }
}

function write(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    memory.delete(key);
    return true;
  } catch {
    memory.set(key, value);
    return false;
  }
}

export function taskCursor(projectId, episodeId) {
  return read(prefix(projectId, episodeId) + 'cursor');
}

export function taskAtCursor(tasks, cursor, { next = false } = {}) {
  if (!cursor) return null;
  const group = tasks.filter(item => item.group === cursor.group &&
    (cursor.filter === 'optional' ? item.optional : cursor.filter !== 'action' || !item.optional));
  if (next) return group.find((item) => item.seq > cursor.seq) ?? null;
  return group.find((item) => item.shot_id === cursor.shot_id)
    ?? group.find((item) => item.seq >= cursor.seq)
    ?? group[0] ?? null;
}

export function shotTaskFocus(task) {
  if (['assets', 'storyboard'].includes(task.group)) return 'assets';
  if (task.group === 'video') return 'preview';
  if (task.replacement_ready) return 'compare';
  return task.can_review ? 'review' : 'job';
}

export function openShotTask(task, projectId, episodeId, filter = 'all') {
  if (!task || store.currentId !== projectId || (store.currentEpisodeId != null && store.currentEpisodeId !== episodeId)) return;
  const work = { projectId, episodeId, filter, group: task.group, seq: task.seq, shot_id: task.shot_id };
  gotoEntry({
    project_id: projectId, onEnter: () => write(prefix(projectId, episodeId) + 'cursor', work),
    module: 'shot', taskOrigin: `${SHOT_TASK_GROUPS[task.group]} · 第 ${task.seq} 镜`, shot_id: task.shot_id, episode_id: episodeId, job_id: task.job_id,
    focus: shotTaskFocus(task),
    work,
  });
}

export function reworkDraftKey(projectId, episodeId, shotId, sourceJobId, issue, workflow = false) {
  const key = prefix(projectId, episodeId) + `draft:${shotId}:${sourceJobId}`;
  // 一镜可能同时有整条退回和多条画面问题。撤销后重派也不能复用旧的提交键。
  if (workflow && !issue) return key + ':workflow';
  return issue ? `${key}:issue:${issue.id}:${issue.revision}` : key;
}

export function readReworkDraft(projectId, episodeId, shotId, sourceJobId, issue, workflow = false) {
  return read(reworkDraftKey(projectId, episodeId, shotId, sourceJobId, issue, workflow));
}

export function writeReworkDraft(key, draft) {
  return write(key, draft);
}

export function episodeDrafts(projectId, episodeId) {
  if (!store.user || !projectId || !episodeId) return [];
  const start = prefix(projectId, episodeId) + 'draft:';
  const keys = new Set([...memory.keys()].filter((key) => key.startsWith(start)));
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key?.startsWith(start)) keys.add(key);
    }
  } catch { /* 浏览器关闭存储时，使用当前页草稿 */ }
  return [...keys].map((key) => ({ key, draft: read(key) }))
    .filter(({ draft }) => draft)
    .sort((a, b) => b.draft.updatedAt - a.draft.updatedAt);
}

async function reworkSource(projectId, episodeId, shotId, jobId) {
  const source = await api.job(jobId);
  if (source.id !== jobId || source.status !== 'succeeded'
      || source.project_id !== projectId || source.shot_id !== shotId
      || (source.episode_id != null && source.episode_id !== episodeId)) {
    throw new Error('请重新选择当前镜头已成功的来源作业。');
  }
  return source;
}

export async function workflowDraftPrefill(projectId, episodeId, draft) {
  const { shotId, jobId, route, params, prompt } = draft;
  const source = await reworkSource(projectId, episodeId, shotId, jobId);
  if (!['image', 'video'].includes(source.capability) || !route) throw new Error('返工路线已失效，请重新组合。');
  return { projectId, episodeId, shotId, capability: source.capability, prompt, params,
    template: { ...route, capability: source.capability, params },
    requireReferenceImage: source.capability === 'video', requireLastFrame: draft.requireLastFrame,
    rework: { id: jobId, workflow: true, note: '组合工作流', inputRefs: [] } };
}

export async function reworkPrefill(projectId, episodeId, shotId, jobId) {
  const [source, review] = await Promise.all([reworkSource(projectId, episodeId, shotId, jobId), api.jobReview(jobId)]);
  const sign = review.signatures.find((item) => ['returned', 'rejected'].includes(item.decision));
  if (!sign || review.signatures.some((item) => item.decision === 'approved')) {
    throw new Error('该版本当前没有有效的退回意见。');
  }
  return {
    projectId, episodeId, shotId, capability: source.capability, prompt: source.prompt_snapshot,
    params: source.params, template: source,
    rework: { id: jobId, note: sign.note, inputRefs: source.input_refs },
  };
}

/** 审核、镜头工作台和生成页都要核对项目、分集及原问题作业。 */
export async function loadIssueWork(projectId, episodeId, jobId, signal) {
  const data = await api.issueWork(episodeId, { jobId, signal });
  if (data.project_id !== projectId || data.episode_id !== episodeId ||
      (jobId && data.items.some(row => row.issue.job_id !== jobId))) {
    throw new Error('问题归属已变动，请刷新。');
  }
  return data.items;
}

/** 成片派发的问题属于成片作业，返工来源则是当版使用的镜头作业。 */
export async function checkIssueTarget(projectId, episodeId, shotId, jobId, issue) {
  const rows = await loadIssueWork(projectId, episodeId, issue.originJobId);
  const row = rows.find(r => r.issue.id === issue.id);
  const target = row?.targets.find(t => t.shot_id === shotId && t.job_id === jobId);
  if (!target?.available || !row.dispatched || !row.issue.current || row.issue.resolved_at
      || row.issue.revision !== issue.revision) {
    throw new Error('画面问题或派发范围已变更，请回到原问题核对后重新打开返工。');
  }
  return { row, target };
}

export function reusableParams(params) {
  return Object.fromEntries(Object.entries(params || {}).filter(([key, value]) =>
    !/(image|path|file|url|ref|workflow|token|password|secret|api_key)/i.test(key) && (typeof value === 'boolean' || Number.isFinite(value)
      || (typeof value === 'string' && !/[\\/]/.test(value)))));
}

export async function issueReworkPrefill(projectId, episodeId, shotId, jobId, issueId, revision, originJobId) {
  const [source, { row, target }] = await Promise.all([
    reworkSource(projectId, episodeId, shotId, jobId),
    checkIssueTarget(projectId, episodeId, shotId, jobId, { id: issueId, revision, originJobId }),
  ]);
  if (target.capability !== source.capability || !['image', 'video'].includes(source.capability)) {
    throw new Error('返工来源与目标镜头的画面类型不符。');
  }
  const imported = source.provider_code === 'local-import';
  const { capability, execution_mode, provider_code, model_code } = source;
  // 只复用模型普通参数。导入文件的宽高、时长等是媒体信息，不能当作模型输入。
  const params = imported ? {} : reusableParams(source.params);
  const issue = { id: issueId, revision, originJobId: row.issue.job_id };
  const origin = row.composition_id ? `成片 v${row.composition_version} #${issue.originJobId} · ` : '';
  return {
    projectId, episodeId, shotId, capability, params,
    prompt: (!imported && source.prompt_snapshot) || target.summary || '',
    template: { capability, execution_mode, provider_code, model_code, params },
    rework: {
      id: jobId, issue, note: row.issue.note,
      title: `${subjects[row.issue.subject] || '画面'}问题 #${issueId} · ${origin}${issueTime(row)} → 第 ${target.seq} 镜 · 来源作业 #${jobId}`,
    },
  };
}
