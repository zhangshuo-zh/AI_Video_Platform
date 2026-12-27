/** 将服务端落点、逐镜清单、变更与画面问题编排成一次只做一件事的操作。
 * 不推断签字、费用或工作版有效性，不把阶段数字再算成一组待办。
 */
import { gotoEntry } from './goto.js';
import { SHOT_TASK_GROUPS, shotTasks, openShotTask, episodeDrafts } from './episode-work.js';
import { activeIssue, issueLabels, issueState, originLabel } from './issue-work-view.js';

/** 项目阶段入口和制作待办使用同一份读取权限。文本提取还需要读原文。 */
export function canOpenProductionEntry(entry, can) {
  const permission = { delivery: 'job:read', composition: 'job:read', generate: 'job:read', writing: 'doc:read',
    assets: 'asset:read', audio: 'audio:read', review: 'review:read' }[entry.module];
  return (!permission || can(permission))
    && (entry.module !== 'assets' || entry.sub !== 2 || can('doc:read'));
}

const shotActions = {
  failed: [10, '查看作业', 'video'], rework: [17, '查看返工', 'review'],
  review: [20, '审核此镜', 'review'], assets: [32, '进入资产准备', 'assets'],
  storyboard: [33, '补分镜', 'storyboard'], video: [34, '制作此镜', 'video'],
};

function shotItem(task, can) {
  const { group, job_id: job } = task;
  const [rank, action, stage] = shotActions[group];
  const label = task.optional ? '查看素材' : task.replacement_ready ? '对比新版'
    : task.can_review && !can('review:sign') ? '查看版本' : action;
  return { group, lane: task.optional ? 'optional' : 'action', category: SHOT_TASK_GROUPS[group],
    rank: task.optional ? 95 : rank, stage, task, action: label,
    title: `第 ${task.seq} 镜${job ? ' · #' + job : ''}`, note: task.optional ? '本镜已签，可稍后补齐 · ' + task.note : task.note };
}

const audio = { dialogue: ['对白', 0], narration: ['旁白', 0], music: ['配乐', 1], sfx: ['音效', 3] };

function linkItem(t, can) {
  const { kind, job_id: job, composition_id: comp } = t;
  const submit = can('job:submit');
  const base = { group: kind, note: t.note };
  const jobEntry = { module: 'generate', job_id: job };
  const cut = { module: 'composition', param: comp || undefined, sub: 0 };
  const delivery = { ...base, stage: 'deliver', category: '成片交付', entry: cut };
  const review = job && can('review:read') ? { module: 'review', sub: 1, job_id: job } : cut;
  const title = job ? `作业 #${job}` : '内容解析';
  switch (kind) {
    case 'script': return { ...base, category: '开始创作', title: '准备原稿', rank: 25, stage: kind,
      action: can('doc:write') ? '导入原稿' : '查看文稿', entry: { module: 'writing', sub: 0 } };
    case 'novel': return { ...base, category: '原稿准备', title: '核对小说原文', rank: 25, stage: 'parse',
      action: '打开小说', entry: { module: 'writing', sub: 0 } };
    case 'parse': return { ...base, category: '内容解析', title: '核对提取结果', rank: 26, stage: kind,
      action: '查看提取', entry: { module: 'assets', sub: 2 } };
    case 'storyboard': return { ...base, category: '分镜制作', title: '建立分镜', rank: 27, stage: kind,
      action: '打开分镜表', entry: { module: 'writing', sub: 2 } };
    case 'attention':
      if (t.attention_kind === 'billing') return { ...base, group: 'billing', category: '费用待对账',
        title, rank: 55, stage: 'review', action: '查看账单', entry: jobEntry };
      return { ...base, category: '结果待核对', title, rank: 0, stage: 'review',
        action: '核对作业', entry: jobEntry };
    case 'running': return { ...base, category: '排队与执行', lane: 'wait', rank: 80,
      title: (t.seq ? `第 ${t.seq} 镜 · ` : '') + title, action: '查看进度',
      stage: job ? 'video' : 'parse', entry: job ? jobEntry : { module: 'assets', sub: 2 } };
    case 'audio_running':
    case 'audio': {
      const [name, sub] = audio[t.audio_kind];
      const wait = kind === 'audio_running';
      return { ...base, category: wait ? '音频排队中' : '音频素材', title: name, stage: 'audio',
        rank: wait ? 82 : 36, lane: wait ? 'wait' : 'action',
        action: '查看' + name, entry: { module: 'audio', sub } };
    }
    case 'compose': return { ...base, category: '成片合成', title: '检查取片与混音', rank: 40, stage: kind,
      action: submit ? '打开合成预检' : '查看成片', entry: cut, precheck: submit && t.mode };
    case 'composing': return { ...delivery, title: '合成中', stage: 'compose', lane: 'wait', rank: 81,
      action: '查看进度' };
    case 'diagnose': return { ...delivery, title: '检查合成异常', stage: 'compose', rank: 9, action: '检查版本' };
    case 'quality': return { ...delivery, category: '交付质检', title: '成片质检待处理',
      rank: 13, action: '查看质检', quality: true };
    case 'returned': return { ...delivery, title: '成片需返工', entry: review, rank: 16, action: '查看意见' };
    case 'sign': return { ...delivery, title: '成片待审', entry: review, rank: 24,
      action: can('review:sign') ? '审核成片' : '查看成片' };
    case 'delivered': return { ...delivery, title: t.package_revision ? '核对出包记录' : '核对打包条件',
      entry: { module: 'delivery', param: comp }, lane: 'done', rank: 100,
      action: t.package_revision ? '查看出包记录' : '进入交付中心' };
  }
}

function issueItem(row, userId) {
  const { issue } = row;
  const state = issueState(row);
  const mine = issue.assignee_id === userId;
  const action = { pending: '查看派发', dispatched: '跟进返工', compose: '核对替换镜头', verify: '对照复核' }[state];
  const range = row.dispatched ? ` · ${row.targets.filter(t => t.candidate?.approved).length}/${row.targets.length} 镜通过` : '';
  return { group: 'issues', category: '画面问题', rank: mine ? 11 : 14, action, mine,
    title: `问题 #${issue.id} · ${issueLabels[state]}${mine ? ' · 指派给我' : ''}`,
    note: `${originLabel(row)}${range} · ${issue.note}`, issueId: issue.id };
}

export function productionPlan(board, { issues, changes, drafts, can, userId }) {
  const rows = [];
  for (const t of board.handoffs || []) {
    if (t.shot_id && ['video', 'storyboard'].includes(t.kind)) continue;
    const item = linkItem(t, can);
    if (!item) continue;
    if (canOpenProductionEntry(item.entry, can)) rows.push(item);
  }
  for (const t of shotTasks(board)) {
    // 逐镜建议也会出现在首页。缺引用时不能让仅有项目读取权限的账号看到资产操作。
    if (t.group === 'assets' && !can('asset:read')) continue;
    if (t.job_id && !can('job:read')) continue;
    rows.push(shotItem(t, can));
  }
  for (const row of issues.filter(activeIssue)) rows.push(issueItem(row, userId));
  const reviews = new Set(rows.filter(r => r.task?.can_review).map(r => r.task.job_id));
  for (const change of changes) {
    const reasons = [...(change.changes || []), ...change.edits];
    // 签字失效与未签视频已有明确的逐镜入口，仅在存在独立变化时另列。
    if (!reasons.length && change.block_reason && reviews.has(change.selection?.job_id)) continue;
    rows.push({ group: 'changes', category: '本集变更', rank: 18, change,
      title: `第 ${change.seq} 镜`, action: '核对变更', note: reasons.join(' · ') || change.block_reason });
  }
  if (drafts && can('job:submit')) rows.push({ group: 'drafts', category: '本机草稿', rank: 50,
    title: `返工草稿（${drafts}）`, action: '找回草稿', note: '核对来源和参数后再提交', entry: { module: 'generate' } });
  return rows.sort((a, b) => a.rank - b.rank);
}

/** 待办与首页共用推荐顺序。签字后，可选补图不挤掉质检和打包入口。 */
export function recommendedStep(selected, delivered) {
  return selected.find(row => row.lane !== 'optional') || delivered || selected[0];
}

/** 地图和全项目总览只用这次读取的分集快照。问题指派、变更等由本集待办另行核实。 */
export function boardLead(board, projectId, can) {
  if (!board?.episode_id || board.error) return;
  const rows = productionPlan(board, { can, issues: [], changes: [],
    drafts: can('job:submit') ? episodeDrafts(projectId, board.episode_id).length : 0 });
  return recommendedStep(rows.filter(r => r.lane !== 'done'), rows.find(r => r.lane === 'done'));
}

export function openPlanStep(row, projectId, episodeId, filter = 'all') {
  if (row.task) return openShotTask(row.task, projectId, episodeId, filter);
  if (!row.entry) return;
  const entry = { ...row.entry, project_id: projectId, episode_id: episodeId,
    taskOrigin: row.category + ' · ' + row.title, productionTab: 'tasks' };
  if (row.quality) entry.reviewReturn = { origin: 'quality', projectId, episodeId, compositionId: entry.param };
  if (row.precheck) entry.reviewReturn = { origin: 'production-check', projectId, episodeId, mode: row.precheck };
  gotoEntry(entry);
}

/** 阶段表优先与主操作指向同一份清单。创作阶段仍保留整张分镜表。 */
export function stageTarget(rows, stage) {
  if (stage === 'storyboard') return null;
  return rows.find(r => r.stage === stage) ||
    (stage === 'compose' ? rows.find(r => r.stage === 'deliver' && r.entry?.module !== 'delivery') : null);
}
