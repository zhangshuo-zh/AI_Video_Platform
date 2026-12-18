/** 本集变更清单只消费服务端判定。处理变更不提交生成任务。 */
import { api } from './api.js';
import { clipSeconds } from './cut-player.js';
import { gotoEntry } from './goto.js';
import { canTrackIssues, openIssueWork } from './issue-work.js';
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';

export function changePanel(id) {
  return id && store.can('job:read') && store.can('review:read')
    ? `<section class="card mb-card change-panel" data-changes="${id}" aria-label="本集变更">
         <div class="card-head"><h2>本集变更</h2><span data-change-brief class="sub" role="status">正在核对工作版…</span>
           <button class="btn xs" data-change-refresh>刷新</button></div>
         <div data-change-list></div></section>` : '';
}

function row(item, episodeId) {
  const { selection, decision, unknown, changes = [], edits, cuts } = item;
  const writable = store.can('review:sign');
  const canReuse = writable && item.can_reuse;
  const canQueue = writable && item.can_rework && canTrackIssues(episodeId);
  const foldSource = unknown && !changes.length && edits.length && !item.block_reason && !decision;
  const status = decision?.action === 'reuse' ? '已沿用' : decision ? (item.issue_resolved ? '返工已核对' : '返工中')
    : item.block_reason ? '选片异常' : changes.length ? '输入已变' : unknown && !foldSource ? '来源待确认' : '剪辑复核';
  const notes = [...changes, ...edits];
  for (const [key, pair] of Object.entries(item.trim || {})) {
    const end = key === 'trim_out_ms';
    const times = pair.map(ms => end && !ms ? '片尾' : clipSeconds(ms));
    notes.push((end ? '出点 ' : '入点 ') + times.join(' → '));
  }
  if (unknown && !foldSource) notes.push('缺少完整的历史输入记录');
  if (item.block_reason) notes.push(item.block_reason);
  const proof = item.evidence?.map(e => `${e.label} ${e.sha256.slice(0, 8)}${e.members.length ? ' · ' + e.members.join('、') : ''}`);
  const detail = decision ? `<div class="hint">${decision.action === 'reuse' ? '沿用理由' : '返工说明'} · ${esc(decision.reason)}</div>` : '';
  const actions = `${canReuse ? '<button class="btn xs" data-choose="reuse">沿用并记录理由</button>' : ''}
    ${canQueue ? '<button class="btn xs" data-choose="rework">加入返工</button>' : ''}`;
  return `<article class="change-item" tabindex="-1" data-change-seq="${item.seq}" data-change-shot="${item.shot_id || ''}">
    <div class="change-line"><strong>第 ${item.seq} 镜</strong>
      <span class="chip ${decision ? 'gray' : changes.length || item.block_reason ? 'amber' : 'plain'}">${status}</span>
      ${selection ? `<span class="hint">${item.capability === 'image' ? '关键帧' : '工作版'} #${selection.job_id}</span>` : ''}
      <span class="change-summary">${esc(item.summary)}</span></div>
    <div>${esc(notes.join(' · '))}</div>
    ${proof?.length ? `<div class="hint">生成输入 · ${esc(proof.join('　'))}</div>` : ''}
    ${edits.length ? `<div class="hint">请核对字幕、对白、拟音${cuts.length ? '和切点 ' + cuts.map(pair => pair.join(' → ')).join('、') : ''}</div>` : ''}
    ${detail}
    <div class="change-line">
      ${item.shot_id ? '<button class="btn xs" data-change-go>定位原因</button>' : ''}
      ${foldSource ? '' : actions}
      ${decision?.issue_id && canTrackIssues(episodeId) ? `<button class="btn xs" data-change-work>查看返工 #${decision.issue_id}</button>` : ''}
    </div>
    ${foldSource ? `<details class="change-history"><summary>来源待确认 · 缺少历史输入记录</summary>
      <div class="hint">剪辑不影响原片签字。若还需处理原片来源，请单独核对画面。</div>
      <div class="change-line">${actions}</div><div data-change-form hidden></div></details>`
      : '<div data-change-form hidden></div>'}
  </article>`;
}

export function bindChanges(root, signal, onItems) {
  const panel = root.querySelector('[data-changes]');
  if (!panel) return;
  const pid = store.currentId, eid = Number(panel.dataset.changes);
  const list = panel.querySelector('[data-change-list]');
  const brief = panel.querySelector('[data-change-brief]');
  const refresh = panel.querySelector('[data-change-refresh]');
  let busy = false;
  const active = () => panel.isConnected && !signal.aborted && pid === store.currentId && (store.currentEpisodeId == null || eid === store.currentEpisodeId);
  async function load() {
    if (busy) return;
    busy = refresh.disabled = list.inert = true;
    try {
      const { items, baseline } = await api.changeImpact(eid, signal);
      if (!active()) return;
      const pending = [], unverified = [], done = [];
      const byShot = new Map();
      for (const item of items) {
        if (item.shot_id) byShot.set(item.shot_id, item);
        if (item.decision && !item.edits.length) done.push(item);
        else if (item.unknown && !item.changes.length && !item.edits.length && !item.block_reason) unverified.push(item);
        else pending.push(item);
      }
      brief.textContent = (baseline ? `对照已签第 ${baseline.version} 版` : '暂无已签版 · 核对生成输入')
        + (pending.length ? ` · ${pending.length} 镜待核对` : unverified.length ? '' : ' · 暂无待核对');
      const rows = batch => batch.map(r => row(r, eid)).join('');
      const group = (label, batch) => batch.length
        ? `<details><summary>${label} ${batch.length} 镜</summary>${rows(batch)}</details>` : '';
      list.innerHTML = rows(pending) + group('来源待确认', unverified) + group('已处理', done);
      onItems?.(pending);
      for (const card of list.querySelectorAll('[data-change-shot]')) {
        const item = byShot.get(Number(card.dataset.changeShot));
        if (!item) continue;
        const go = card.querySelector('[data-change-go]');
        go.onclick = () => gotoEntry({ module: 'shot', project_id: pid, episode_id: eid, shot_id: item.shot_id,
          taskOrigin: '核对本集变更', job_id: item.selection?.job_id, focus: item.changes?.length ? 'assets' : item.edits.length ? 'preview' : 'review' });
        const work = card.querySelector('[data-change-work]');
        if (work) work.onclick = () => openIssueWork(root, { episodeId: eid, jobId: item.selection.job_id,
          issueId: item.decision.issue_id, signal, onChange: load });
        for (const btn of card.querySelectorAll('[data-choose]'))
          btn.onclick = () => edit(card, item, btn.dataset.choose);
      }
    } catch (err) {
      if (active()) { list.replaceChildren(); brief.textContent = err.message; onItems?.([], err); }
    } finally { busy = refresh.disabled = list.inert = false; }
  }
  function edit(card, item, action) {
    const form = card.querySelector('[data-change-form]');
    const keep = action === 'reuse';
    form.hidden = false;
    form.innerHTML = `<label>${keep ? '说明这次变化为何不影响画面' : '说明要返工的内容'}
      <textarea class="ctl" rows="2" maxlength="450" required></textarea></label>
      <div class="hint">${keep ? '仅沿用当前输入和签字文件。后续变化会再次提醒。' : '创建本集返工问题，不启动模型。'}</div>
      <div class="change-line"><button class="btn sm primary" data-change-confirm disabled>${keep ? '确认沿用' : '登记返工'}</button>
      <button class="btn sm" data-change-cancel>取消</button><span role="alert"></span></div>`;
    const input = form.querySelector('textarea'), ok = form.querySelector('[data-change-confirm]');
    input.focus();
    input.oninput = () => { ok.disabled = !input.value.trim(); };
    form.querySelector('[data-change-cancel]').onclick = () => { form.hidden = true; };
    ok.onclick = async () => {
      if (busy || !input.value.trim()) return;
      busy = refresh.disabled = list.inert = true;
      try {
        await api.decideChange(eid, { shot_id: item.shot_id, token: item.token, action, reason: input.value.trim() });
        if (active()) window.dispatchEvent(new CustomEvent('app:refresh'));
      } catch (err) {
        if (active()) form.querySelector('[role=alert]').textContent = err.message;
      } finally { busy = refresh.disabled = list.inert = false; }
    };
  }
  refresh.onclick = load;
  load();
}
