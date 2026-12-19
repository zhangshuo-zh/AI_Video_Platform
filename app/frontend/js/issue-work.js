/** 审核、生产和单镜工作台共用同一份返工记录。所有跨页入口只传身份，回到页面时重新读取。 */
import { api } from './api.js';
import { store } from './store.js';
import { gotoEntry } from './goto.js';
import { issueReworkPrefill, loadIssueWork } from './episode-work.js';
import { bindModalDismiss, escapeHtml as esc, run } from './util.js';
import { activeIssue, issueCard, issueState, iwButton, shotIssueBanner } from './issue-work-view.js';
import { mountIssueCompare } from './issue-compare.js';
import { fileChoice } from './review-media.js';

export function canTrackIssues(episodeId) {
  return !!episodeId && store.pilotEnabled('review_issues') && store.can('review:read') && store.can('job:read');
}

export function issueWorkButton(id, name) {
  return canTrackIssues(id) ? `<button type="button" class="btn sm" aria-haspopup="dialog"
    data-episode="${id}" id="${name}">本集问题返工</button>` : '';
}

export function openIssueWork(host, { episodeId, jobId, issueId, signal, onChange, taskOrigin } = {}) {
  if (!canTrackIssues(episodeId) || signal?.aborted || !host.isConnected || document.querySelector('.iw-dialog')) return;
  const projectId = store.currentId;
  const scope = { project_id: projectId, episode_id: episodeId };
  const writable = store.can('review:sign'), submit = store.can('job:submit');
  const modal = document.createElement('div');
  modal.className = 'modal iw-dialog ui-panel';
  modal.hidden = true;
  const episode = store.episodes.find(e => e.id === episodeId);
  modal.innerHTML = `<div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="iw-title">
    <div class="modal-head neutral">
      <strong id="iw-title">问题返工 · 第 ${episode?.seq ?? '—'} 集</strong>
      <div class="iw-actions">${iwButton('refresh','刷新')}${iwButton('close','关闭')}</div>
    </div>
    <div class="modal-body"><div class="iw-filters"></div><div class="iw-list"></div></div>
    <div class="iw-status" role="status" aria-live="polite"></div></div>`;
  const page = host.closest('.view') || host;
  page.querySelectorAll('video').forEach(v => v.pause());
  page.append(modal);
  const q = sel => modal.querySelector(sel);
  const body = q('.modal-body'), status = q('.iw-status'), filters = q('.iw-filters'), list = q('.iw-list');
  let rows = [], reading, comparing, busy = false, filter = 'active', specific = issueId;
  const active = () => !modal.hidden && modal.isConnected && !signal?.aborted && store.currentId === projectId;
  function endCompare() {
    comparing?.controller.abort();
    comparing = null;
  }
  function close() {
    if (busy && !signal?.aborted) return;
    reading?.abort();
    endCompare();
    signal?.removeEventListener('abort', close);
    modal.hidden = true;
    modal.remove();
  }
  function report(text, error = false) {
    status.textContent = text;
    status.classList.toggle('iw-error', error);
  }
  function go(entry) {
    if (page.querySelector('.ri-editor:not(:empty)')) {
      report('请先保存或取消正在编辑的画面问题，再切换页面。', true);
      return;
    }
    if (gotoEntry({ ...scope, taskOrigin, ...entry })) close();
  }
  function render(focusId) {
    endCompare();
    const groups = {
      active: rows.filter(activeIssue),
      mine: rows.filter(r => activeIssue(r) && r.issue.assignee_id === store.user?.id),
      verify: rows.filter(r => issueState(r) === 'verify'),
      all: rows,
    };
    if (focusId && !groups[filter].some(r => r.issue.id === focusId)) filter = 'all';
    filters.hidden = false;
    filters.innerHTML = Object.entries({ active: '未解决', mine: '指派给我', verify: '待复核', all: '全部' })
      .map(([key, name]) => `<button type="button" class="btn xs${key === filter ? ' primary' : ''}"
        aria-pressed="${key === filter}" data-iw-filter="${key}">${name} ${groups[key].length}</button>`).join('') +
      (jobId ? iwButton('episode','查看本集全部') : '');
    const visible = groups[filter];
    list.innerHTML = visible.map((row, i) => issueCard(row, { writable, submit,
      expanded: focusId ? row.issue.id === focusId : i === 0 })).join('') ||
      '<p class="hint">这里暂无问题。可从审核画面选择位置并保存问题。</p>';
    body.scrollTop = 0;
    const target = q('.iw-card[open]');
    if (target && focusId) {
      target.querySelector('summary').focus({ preventScroll: true });
      if (target.offsetTop > body.clientHeight / 2) target.scrollIntoView({ block: 'nearest' });
    }
  }
  function back() {
    const id = comparing?.row.issue.id;
    report('');
    render(id);
    q(`[data-iw-item="${id}"] [data-iw-compare]`)?.focus();
  }
  async function refresh(success = '') {
    reading?.abort();
    endCompare();
    const session = reading = new AbortController();
    body.inert = true;
    report('正在核对问题与版本…');
    try {
      const next = await loadIssueWork(projectId, episodeId, jobId, session.signal);
      if (!active() || session.signal.aborted) return;
      rows = next;
      body.inert = false;
      render(specific);
      report(success);
    } catch (e) {
      if (!active() || session.signal.aborted) return;
      rows = [];
      list.replaceChildren();
      filters.replaceChildren();
      report(`${success} ${e.message}，请刷新进度。`, true);
    } finally {
      if (active() && !session.signal.aborted) body.inert = false;
    }
  }
  async function update(row, action, fields = {}) {
    const { issue } = row;
    busy = true;
    body.inert = true;
    q('[data-iw-refresh]').disabled = q('[data-iw-close]').disabled = true;
    report('正在保存…');
    try {
      const next = await api.updateReviewIssue(issue.job_id, issue.id, { revision: issue.revision, action, ...fields });
      if (!active()) return;
      onChange?.(issue.job_id, next);
      specific = issue.id;
      const done = { dispatch: '已派发，可进入镜头工作台。', verify: '已复核解决。原版与新版签字均未改变。',
        cancel_dispatch: '已撤销派发，原问题仍待处理。', reopen: '已重新打开问题。' };
      await refresh(done[action]);
    } catch (e) {
      if (!active()) return;
      if (e.status === 409) await refresh('版本或进度已变化，请重新核对。');
      else report(e.message, true);
    } finally {
      busy = false;
      body.inert = false;
      q('[data-iw-refresh]').disabled = q('[data-iw-close]').disabled = false;
    }
  }
  async function compare(row) {
    const controller = new AbortController();
    comparing = { row, controller };
    list.replaceChildren();
    filters.hidden = true;
    report('正在读取原版与复核版…');
    try {
      await mountIssueCompare(list, row, { projectId, episodeId, writable, signal: controller.signal });
      if (!active() || controller.signal.aborted) return;
      body.scrollTop = 0;
      q('[data-iw-back]').focus();
      report('');
    } catch (e) {
      if (controller.signal.aborted || !active()) return;
      back();
      report(e.message, true);
    }
  }
  const selection = card => [...card.querySelectorAll('[data-iw-shot]:checked:enabled')].map(el => Number(el.dataset.iwShot));
  modal.onchange = event => {
    const card = event.target.closest('[data-iw-item]');
    if (!card || !event.target.matches('[data-iw-shot]')) return;
    const n = selection(card).length, dispatch = card.querySelector('[data-iw-dispatch]');
    dispatch.disabled = n === 0;
    dispatch.textContent = `派发 ${n} 镜`;
  };
  modal.onclick = event => {
    const b = event.target.closest('button');
    if (!b || !active() || busy || b.disabled) return;
    const has = key => b.hasAttribute('data-iw-' + key);
    if (has('close')) return close();
    if (has('refresh')) return refresh();
    if (has('back')) return back();
    if (has('episode')) { jobId = undefined; return refresh(); }
    if (has('filter')) {
      filter = b.dataset.iwFilter;
      specific = null;
      report('');
      render();
      q(`[data-iw-filter="${filter}"]`)?.focus();
      return;
    }
    const card = b.closest('[data-iw-item]');
    const row = comparing?.row || rows.find(r => r.issue.id === Number(card?.dataset.iwItem));
    if (!row) return;
    const { issue, verification } = row;
    if (has('compare') && verification) return compare(row);
    if (has('locate') || has('verified')) {
      const id = has('locate') ? issue.job_id : row.verified_job_id;
      return go({ module: 'review', sub: 1, job_id: id, reviewReturn: {
        origin: 'issue-location', projectId, jobId: id, issueId: has('locate') ? issue.id : null,
        artifactChoice: has('locate') ? fileChoice(issue) : null } });
    }
    if (has('open') || has('candidate')) {
      const t = row.targets.find(t => t.shot_id === Number(b.dataset.iwOpen || b.dataset.iwCandidate));
      if (!t?.available) return;
      const id = has('open') ? t.job_id : t.candidate?.job_id;
      if (id) go({ module: 'shot', shot_id: t.shot_id, job_id: id,
        reviewReturn: { origin: 'issue', projectId, episodeId, issueId: issue.id, jobId: issue.job_id,
          artifactChoice: fileChoice(has('open') ? issue : t.candidate) } });
      return;
    }
    if (has('compose')) return go({ module: 'composition', sub: 0, reviewReturn: {
      origin: 'issue-compose', projectId, episodeId, issueId: issue.id, compositionId: row.composition_id,
      jobId: issue.job_id, revision: issue.revision } });
    if (!writable) return;
    if (has('dispatch')) return update(row, 'dispatch', { shot_ids: selection(card) });
    if (has('cancel')) {
      b.textContent = '确认撤销派发';
      b.removeAttribute('data-iw-cancel');
      b.dataset.iwConfirm = '';
      return;
    }
    if (has('confirm')) return update(row, 'cancel_dispatch');
    if (has('reopen')) return update(row, 'reopen');
    if (has('verify') && comparing && verification) {
      return update(row, 'verify', { verification_job_id: verification.job_id,
        verification_base_version: verification.base_version });
    }
  };
  bindModalDismiss(modal, () => { if (!busy) comparing ? back() : close(); });
  signal?.addEventListener('abort', close, { once: true });
  modal.hidden = false;
  refresh();
}

export function bindShotIssueWork(root, context, shot, signal) {
  const host = root.querySelector('#sw-issue-work');
  if (!host || !shot || context?.origin !== 'issue' || !canTrackIssues(shot.episode_id)) return;
  const { projectId, episodeId, issueId, jobId } = context;
  if (shot.project_id !== projectId || shot.episode_id !== episodeId) return;
  let row, target, attempt = 0;
  const active = () => host.isConnected && !signal.aborted && store.currentId === projectId && store.currentEpisodeId === episodeId;
  async function reload() {
    const request = ++attempt;
    host.textContent = '正在核对返工来源…';
    try {
      const rows = await loadIssueWork(projectId, episodeId, jobId, signal);
      if (!active() || request !== attempt) return;
      row = rows.find(r => r.issue.id === issueId);
      if (!row) throw new Error('找不到原问题。');
      target = row.targets.find(t => t.shot_id === shot.shot_id);
      host.innerHTML = shotIssueBanner(row, target, store.can('job:submit'));
    } catch (e) {
      if (active() && request === attempt) host.innerHTML = `${esc(e.message)} ${iwButton('retry','重试')}`;
    }
  }
  host.onclick = async e => {
    const button = e.target.closest('button');
    if (!button || !active()) return;
    if (button.hasAttribute('data-iw-retry')) return reload();
    if (button.hasAttribute('data-iw-track')) return openIssueWork(root, { episodeId, jobId, issueId, signal, onChange: reload });
    if (button.hasAttribute('data-iw-import')) return root.querySelector('#sw-import-media')?.click();
    if (button.dataset.iwGenerate) {
      let prefill;
      const ok = await run('准备返工草稿', async () => {
        prefill = await issueReworkPrefill(projectId, episodeId, shot.shot_id, target.job_id, issueId, row.issue.revision, jobId);
      }, { btn: button });
      if (ok && active() && button.isConnected) gotoEntry({ module: 'generate', project_id: projectId,
        episode_id: episodeId, jobPrefill: prefill });
    }
  };
  reload();
  return reload;
}
