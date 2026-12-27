/** 将运行、分支、作业三个层级分开。展示服务端进度，不能按作业数推算节点完成率。 */
import { escapeHtml as esc } from '../util.js';

const priority = ['attention', 'failed', 'waiting_review', 'running', 'ready'];
const isIssue = node => ['attention','failed','waiting_review'].includes(node.status);
const unresolved = node => !['completed','skipped','cancelled'].includes(node.status);

function instruction(run, item, submit) {
  if (run.cancelled) return '取消已生效。已完成的产物和签字仍可查阅，未停止的作业请查看实际状态。';
  if (run.paused) return '已停止自动派发。恢复后先同步已有结果，再从满足依赖的节点继续。';
  if (run.status === 'completed_with_errors') return '运行已结束。请核对跳过和重试记录，再确认交付内容。';
  if (run.status === 'completed') return '全部节点已完成。可回到本集待办，核对后续交付。';
  if (!item) return '等待同步运行状态。';
  if (item.status === 'attention') return '先去生成中心核对结果与费用。结果未知时不会自动重投。';
  if (item.status === 'failed') {
    if (item.error_code === 'document_missing' && !run.document?.id &&
        run.nodes.some(n=>n.node_type==='human_gate')) return '启动时没有可签字的正文。请先补稿，再重新编排。';
    if (!item.retryable) return item.retry_hint || '请核对失败原因和处理建议。';
    if (!submit) return '请通知有提交权限的成员核查此节点。';
    return item.job_id ? '核对原作业和日志后，可按原参数单独重试。'
      : '修正问题后可重试此节点。若要改动冻结的输入，请重新编排。';
  }
  if (item.status === 'waiting_review') return item.node_type === 'human_gate'
    ? '等待当前版本的整份文稿签字。段落批注不会放行。'
    : '等待审核签字。签字通过后，满足依赖的分支会继续。';
  if (item.status === 'running') return '作业已交给生成中心。可查看执行日志，其他分支按依赖推进。';
  return '已满足前置条件，等待调度。长时间没有进展时请核对平台监控。';
}

export function checkpoint(run, submit) {
  const p = run.progress || {};
  const pct = Math.min(100, Math.max(0, Number(p.percent) || 0));
  const target = run.cancelled ? null : priority.map(s => run.nodes.find(n => n.status === s)).find(Boolean);
  const name = run.cancelled ? '已停止派发' : run.paused ? '暂停点' :
    target ? target.status_label : run.finished_at ? '执行小结' : '同步中';
  const paused = run.paused && target ? ` · ${esc(target.status_label)}` : '';
  const skipped = Number(run.counts?.skipped || 0);
  const reason = target?.status === 'failed' ? target.error_message?.trim() : '';
  const stats = [
    ['failed','失败',p.failed], ['attention','待核对',p.attention],
    ['waiting_review','待审核',p.waiting_review], ['running','执行中',run.counts?.running],
    ['blocked','等前置',run.nodes.filter(n=>n.status==='blocked').length],
    ['skipped','已跳过',skipped],
  ].filter(([, ,total])=>total>0);
  return `<div class="pl-checkpoint" data-condition="${esc(run.status)}">
    <div class="pl-fraction">
      <strong>${pct}<small>%</small></strong><span>${p.done ?? 0} / ${p.total ?? 0} 节点${skipped ? '（含跳过）' : ''}</span>
      <div role="progressbar" aria-label="节点进度" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div>
    </div>
    <div class="pl-next">
      <div><b>${esc(name)}${paused}</b>${target ? `
        <button type="button" data-pl-jump="${target.id}" title="定位此节点">${esc(target.label)} <span aria-hidden="true">↓</span></button>` : ''}</div>
      ${reason ? `<strong class="pl-why">${esc(reason.length>88 ? reason.slice(0,88)+'…' : reason)}</strong>` : ''}
      <p>${esc(instruction(run,target,submit))}</p>
      ${stats.length ? `<div class="pl-breakdown">${stats.map(([state,label,value])=>
        `<span data-state="${state}">${label} <b>${value}</b></span>`).join('')}</div>` : ''}
    </div>
  </div>`;
}

export function nodeBrowser(d, position) {
  const groups = [
    ['all','全部',()=>true],['issue','待处理',isIssue],['active','未完成',unresolved],
    ['retry','重试过',n=>n.retry_count>0],
  ];
  return `<details data-live-fold="allNodes" ${position.allNodes ? 'open' : ''}>
    <summary>全部节点 · ${d.nodes.length}</summary>
    <div class="pl-node-tools">
      <input class="ctl" type="search" placeholder="节点、镜号、作业 #" aria-label="查找节点" data-node-query>
      ${groups.map(([id,label,match])=>`<button type="button" class="btn sm" data-node-filter="${id}" aria-pressed="${id==='all'}">${label} ${d.nodes.filter(match).length}</button>`).join('')}
      <span role="status" data-node-count></span>
    </div>
    <ol class="pl-nodes" data-all-nodes></ol>
  </details>`;
}

export function bindNodeBrowser(host, detail, position, draw) {
  const fold = host.querySelector('[data-live-fold=allNodes]');
  if (!fold) return;
  const view = position.lookup?.id === detail.id ? position.lookup : (position.lookup = {id:detail.id});
  const search = fold.querySelector('[data-node-query]');
  search.value = view.query || '';
  const result = fold.querySelector('[data-all-nodes]');
  const filters = [...fold.querySelectorAll('[data-node-filter]')];
  const apply = () => {
    if (!fold.open) { result.replaceChildren(); return; }
    const group = view.group || 'all';
    filters.forEach(b=>b.setAttribute('aria-pressed',b.dataset.nodeFilter===group));
    const term = search.value.trim().toLowerCase();
    const match = n => {
      if (group === 'issue' && !isIssue(n)) return false;
      if (group === 'active' && !unresolved(n)) return false;
      if (group === 'retry' && !n.retry_count) return false;
      if (!term) return true;
      const ids = [n.job_id,n.review_job_id].filter(Boolean);
      if (/^#\d+$/.test(term)) return ids.includes(Number(term.slice(1)));
      if (/^\d+$/.test(term)) return n.shot_seq === Number(term);
      return [n.label,n.type_label,n.node_key,n.status_label,n.error_message,n.shot_seq && '第'+n.shot_seq+'镜']
        .some(s=>s && s.toLowerCase().includes(term));
    };
    const rows = draw(match);
    result.innerHTML = rows;
    fold.querySelector('[data-node-count]').textContent = rows ? `找到 ${result.childElementCount} 项` : '没有匹配的节点';
  };
  search.addEventListener('input', () => { view.query = search.value; apply(); });
  filters.forEach(b => b.addEventListener('click', () => { view.group = b.dataset.nodeFilter; apply(); }));
  fold.addEventListener('toggle', apply);
  apply();
}

export function eventHistory(detail, position, modern, describe) {
  if (!detail.events.length) return '';
  const failures = ['node_failed','node_attention','node_retried','run_failed','preflight_warning'];
  const specific = detail.events.some(e=>failures.includes(e.event_type));
  const events = detail.events.slice().reverse().map(e => `<li data-event-kind="${failures.includes(e.event_type) ? 'issue' : 'normal'}">
    <time>${esc(e.created_at)}</time>
    <span>${esc(describe(e))}</span>
    ${e.node_id ? `<button class="btn xs" type="button" data-pl-jump="${e.node_id}">定位节点</button>` : ''}
  </li>`).join('');
  const filtered = position.issueRun === detail.id && specific;
  return `<details data-live-fold="timeline" ${!modern || position.timeline ? 'open' : ''}>
    <summary>执行记录 · ${detail.events.length}</summary>
    ${specific ? `<button type="button" class="btn sm" data-event-issues aria-pressed="${filtered}">只看异常与重试</button>` : ''}
    <ol class="pl-events">${events}</ol></details>`;
}
