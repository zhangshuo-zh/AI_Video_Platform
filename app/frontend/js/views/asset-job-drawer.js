import { kv, jobCostsHtml, jobErrorHtml, confirmJobRetry } from '../job-detail.js';
import { canRetry } from '../job-recovery.js';
import { statusChip } from './generate-job-display.js';
import { readJobArtifacts, artifactSection, bindArtifactRetry } from '../job-artifacts.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { duration, errorBox, escapeHtml, run, setDrawerOpen, skeleton } from '../util.js';
import { diagnosisHtml } from './diagnosis.js';
import { openComfyGraphModal } from '../comfyui-graph.js';

export function bindAssetJobDrawer(root, refresh) {
  const jobDrawer = root.querySelector('#ad-job-drawer');
  const jobDrawerBody = root.querySelector('#ad-job-drawer-body');
  const jobDrawerTitle = root.querySelector('#ad-job-drawer-title');
  const jobDrawerSub = root.querySelector('#ad-job-drawer-sub');
  let openAdJobId = null, source;
  const closeAdJobDrawer = () => {
    openAdJobId = null;
    if (jobDrawer) setDrawerOpen(jobDrawer, false);
    if (source?.isConnected) source.focus({ preventScroll: true });
    source = null;
  };
  bindArtifactRetry(jobDrawerBody, () => openAdJobId);
  let request = 0;
  const openAdJobDrawer = async (jobId) => {
    if (!jobDrawer || !jobDrawerBody) return;
    const ticket = ++request;
    openAdJobId = jobId;
    jobDrawerBody.scrollTop = 0;
    setDrawerOpen(jobDrawer, true);
    if (jobDrawerTitle) jobDrawerTitle.textContent = `作业 #${jobId}`;
    if (jobDrawerSub) jobDrawerSub.innerHTML = '';
    jobDrawerBody.innerHTML = skeleton(3, 'text');
    try {
      const [job, artsRes, diag] = await Promise.all([
        api.job(jobId),
        readJobArtifacts(jobId),
        api.jobDiagnosis(jobId).catch(() => null),
      ]);
      if (request !== ticket || openAdJobId !== jobId || !jobDrawer.isConnected) return;
      if (jobDrawerSub) {
        jobDrawerSub.innerHTML = `
          ${statusChip(job.status, job.status_label, true)}
          <span class="t-dim">${escapeHtml(job.capability || '')} · ${escapeHtml(job.provider_code || '')}/${escapeHtml(job.model_code || '')}</span>`;
      }
      const params = job.params || {};
      const canRetryJob = canRetry(job) && store.can('job:submit');
      const actions = [];
      if (canRetryJob) {
        const retryTip = job.retry_hint ? ` title="${escapeHtml(job.retry_hint)}"` : '';
        actions.push(`<button type="button" class="btn sm primary" data-ad-retry-job${retryTip}>↻ 重试</button>`);
      }
      if (job.provider_code === 'comfyui') {
        actions.push(`<button type="button" class="btn sm" data-ad-open-comfy-graph><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-network"/></svg>工作流节点图</button>`);
      }
      actions.push(`<a class="btn sm" href="#generate/0/a${job.id}">去生成中心查看完整队列</a>`);
      jobDrawerBody.innerHTML = `
        <div class="drawer-actions">${actions.join('')}</div>
        ${diag ? diagnosisHtml(diag) : ''}
        <div class="kv-grid">
          ${kv('状态', statusChip(job.status, job.status_label, true))}
          ${kv('执行', `${job.execution_mode === 'cloud' ? '云端' : '本地'} · ${escapeHtml(job.provider_code || '')} / ${escapeHtml(job.model_code || '')}`)}
          ${params.checkpoint ? kv('权重', escapeHtml(String(params.checkpoint))) : ''}
          ${params.lora ? kv('风格', escapeHtml(String(params.lora))) : ''}
          ${kv('入队', escapeHtml(String(job.queued_at || job.created_at || '—').slice(0, 16).replace('T', ' ')))}
          ${kv('开始', escapeHtml(job.started_at ? String(job.started_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('结束', escapeHtml(job.finished_at ? String(job.finished_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('耗时', job.elapsed_ms == null ? '—' : duration(job.elapsed_ms))}
          ${jobCostsHtml(job, { compact: true })}
        </div>
        ${jobErrorHtml(job)}
        ${artifactSection(job.id, artsRes)}
        ${job.prompt_snapshot ? `<h3 class="drawer-h">提示词快照</h3><pre class="code-block">${escapeHtml(job.prompt_snapshot)}</pre>` : ''}`;
      jobDrawerBody.querySelector('[data-ad-retry-job]')?.addEventListener('click', async (ev) => {
        const retryBtn = ev.currentTarget;
        let preview;
        const ready = await run('读取重试预览', async () => { preview = await api.retryPreview(job.id); }, { btn: retryBtn });
        if (!ready || ticket !== request || openAdJobId !== job.id || !jobDrawer.isConnected) return;
        const ok = await confirmJobRetry(preview, jobDrawer, retryBtn);
        if (!ok || ticket !== request || openAdJobId !== job.id || !jobDrawer.isConnected
          || !store.can('job:submit')) return;
        let created;
        await run('重试', async () => {
          created = await api.retryJob(job.id, { confirmUncertain: !!preview?.submission_uncertain });
        }, { btn: retryBtn });
        if (!created || ticket !== request || openAdJobId !== job.id || !jobDrawer.isConnected) return;
        closeAdJobDrawer();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `已提交重试作业${created.id ? ` #${created.id}` : ''}`, kind: 'ok' },
        }));
        if (root.isConnected) refresh();
      });
      jobDrawerBody.querySelector('[data-ad-open-comfy-graph]')?.addEventListener('click', () => {
        void openComfyGraphModal(job, {
          onRerunCreated: async (created) => {
            if (created?.id) void openAdJobDrawer(created.id);
          },
        });
      });
    } catch (err) {
      if (request === ticket && openAdJobId === jobId && jobDrawer.isConnected) {
        jobDrawerBody.innerHTML = errorBox('作业详情', err);
        jobDrawerBody.querySelector('[data-retry]').addEventListener('click', () => {
          if (ticket === request && openAdJobId === jobId) void openAdJobDrawer(jobId);
        });
      }
    }
  };
  const gensFoldEl = root.querySelector('[data-ad-gens-fold]');
  gensFoldEl?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ad-job-open]');
    if (!btn) return;
    source = btn;
    void openAdJobDrawer(Number(btn.dataset.adJobOpen));
  });
  root.querySelector('#ad-job-drawer-close')?.addEventListener('click', closeAdJobDrawer);
  jobDrawer?.addEventListener('click', (e) => { if (e.target === jobDrawer) closeAdJobDrawer(); });
  jobDrawer?.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAdJobDrawer(); });
}
