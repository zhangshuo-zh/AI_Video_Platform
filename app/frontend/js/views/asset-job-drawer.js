import { api } from '../api.js';
import { store } from '../store.js';
import { confirmDanger, duration, errorBox, escapeHtml, formatMoney, run, skeleton } from '../util.js';
import { jobTone, publicStatus } from '../validation.js';
import { diagnosisHtml } from './diagnosis.js';
import { openComfyGraphModal } from '../comfyui-graph.js';

export function bindAssetJobDrawer(root, refresh) {
  const jobDrawer = root.querySelector('#ad-job-drawer');
  const jobDrawerBody = root.querySelector('#ad-job-drawer-body');
  const jobDrawerTitle = root.querySelector('#ad-job-drawer-title');
  const jobDrawerSub = root.querySelector('#ad-job-drawer-sub');
  const kv = (label, value) => `<div class="kv"><span>${label}</span><b>${value}</b></div>`;
  let openAdJobId = null;
  const closeAdJobDrawer = () => {
    openAdJobId = null;
    if (jobDrawer) jobDrawer.hidden = true;
  };
  const renderAdJobArtifacts = (jobId, arts) => (arts || []).length ? arts.map((art, i) => {
    const name = art.path.split('/').pop() || art.path;
    const url = api.jobArtifactUrl(jobId, i);
    const ext = name.split('.').pop().toLowerCase();
    let preview = '';
    if (art.exists && /^(mp4|webm|mov|m4v)$/.test(ext)) {
      preview = `<video class="artifact-video" controls preload="metadata" src="${url}"></video>`;
    } else if (art.exists && /^(png|jpg|jpeg|webp|gif)$/.test(ext)) {
      preview = `<img class="artifact-image" src="${url}" alt="${escapeHtml(name)}" loading="lazy">`;
    } else if (art.exists && /^(mp3|wav|m4a|flac|ogg)$/.test(ext)) {
      preview = `<audio class="artifact-audio" controls preload="metadata" src="${url}"></audio>`;
    }
    return `<div class="artifact-item">
      <a class="artifact" href="${url}" target="_blank" rel="noopener">
        <span>${escapeHtml(name)}</span>
        <i>${art.exists ? `${(art.size / 1024).toFixed(1)} KB` : '文件已不在'}</i>
      </a>
      ${preview}
    </div>`;
  }).join('') : '<p class="hint">还没有产物。</p>';

  const openAdJobDrawer = async (jobId) => {
    if (!jobDrawer || !jobDrawerBody) return;
    openAdJobId = jobId;
    jobDrawer.hidden = false;
    jobDrawer.focus();
    if (jobDrawerTitle) jobDrawerTitle.textContent = `作业 #${jobId}`;
    if (jobDrawerSub) jobDrawerSub.innerHTML = '';
    jobDrawerBody.innerHTML = skeleton(3, 'text');
    try {
      const [job, artsRes, diag] = await Promise.all([
        api.job(jobId),
        api.jobArtifacts(jobId).catch(() => ({ items: [] })),
        api.jobDiagnosis(jobId).catch(() => null),
      ]);
      if (openAdJobId !== jobId || !jobDrawer.isConnected) return;
      const arts = artsRes?.items || [];
      if (jobDrawerSub) {
        jobDrawerSub.innerHTML = `
          <span class="chip ${jobTone(job.status)}">${escapeHtml(publicStatus(job.status))}</span>
          <span class="t-dim">${escapeHtml(job.capability || '')} · ${escapeHtml(job.provider_code || '')}/${escapeHtml(job.model_code || '')}</span>`;
      }
      const params = job.params || {};
      const errHtml = job.error_code ? `<div class="drawer-err">
        <b>${escapeHtml(job.error_label || job.error_code)}</b>
        <span class="t-dim">${escapeHtml(job.error_code)}</span>
        ${job.error_message ? `<p>${escapeHtml(job.error_message)}</p>` : ''}
      </div>` : '';
      const canRetryJob = (typeof job.retryable === 'boolean'
        ? job.retryable
        : ['failed', 'cancelled', 'needs_attention'].includes(job.status)) && store.can('job:submit');
      const actions = [];
      if (canRetryJob) {
        const retryTip = job.retry_hint ? ` title="${escapeHtml(job.retry_hint)}"` : '';
        actions.push(`<button type="button" class="btn sm primary" data-ad-retry-job${retryTip}>↻ 重试</button>`);
      }
      if (job.provider_code === 'comfyui') {
        actions.push(`<button type="button" class="btn sm" data-ad-open-comfy-graph>🧩 工作流节点图</button>`);
      }
      actions.push(`<a class="btn sm" href="#generate/0/a${job.id}">去生成中心查看完整队列</a>`);
      jobDrawerBody.innerHTML = `
        <div class="drawer-actions">${actions.join('')}</div>
        ${diag ? diagnosisHtml(diag) : ''}
        <div class="kv-grid">
          ${kv('状态', `<span class="chip ${jobTone(job.status)}">${escapeHtml(publicStatus(job.status))}</span>`)}
          ${kv('执行', `${job.execution_mode === 'cloud' ? '云端' : '本地'} · ${escapeHtml(job.provider_code || '')} / ${escapeHtml(job.model_code || '')}`)}
          ${params.checkpoint ? kv('权重', escapeHtml(String(params.checkpoint))) : ''}
          ${params.lora ? kv('风格', escapeHtml(String(params.lora))) : ''}
          ${kv('入队', escapeHtml(String(job.created_at || '—').slice(0, 16).replace('T', ' ')))}
          ${kv('开始', escapeHtml(job.started_at ? String(job.started_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('结束', escapeHtml(job.finished_at ? String(job.finished_at).slice(0, 16).replace('T', ' ') : '—'))}
          ${kv('耗时', job.elapsed_ms == null ? '—' : duration(job.elapsed_ms))}
          ${kv('成本', job.execution_mode === 'cloud'
            ? (job.cost_micros == null ? '待补价' : formatMoney(job.cost_micros, job.currency))
            : '本地作业不计费（记 0 元）')}
        </div>
        ${errHtml}
        <h3 class="drawer-h">产物（${arts.length}）</h3>
        ${renderAdJobArtifacts(job.id, arts)}
        ${job.prompt_snapshot ? `<h3 class="drawer-h">提示词快照</h3><pre class="code-block">${escapeHtml(job.prompt_snapshot)}</pre>` : ''}`;
      jobDrawerBody.querySelector('[data-ad-retry-job]')?.addEventListener('click', async (ev) => {
        const retryBtn = ev.currentTarget;
        let preview;
        const ready = await run('读取重试预览', async () => { preview = await api.retryPreview(job.id); }, { btn: retryBtn });
        if (!ready || !jobDrawer.isConnected) return;
        closeAdJobDrawer();
        const ok = await confirmDanger({
          title: preview?.may_charge_again
            ? '重试会再走一次云端调用'
            : (preview?.submission_uncertain ? `已核对 ComfyUI 队列，确认重新提交作业 #${job.id}？` : `重试作业 #${job.id}？`),
          body: `
            ${preview?.warning ? `<p>${escapeHtml(preview.warning)}</p>` : ''}
            <p class="t-dim">${escapeHtml(preview?.provider_code || job.provider_code || '')} / ${escapeHtml(preview?.model_code || job.model_code || '')}${preview?.prompt_preview ? ` · ${escapeHtml(preview.prompt_preview)}` : ''}</p>
            <p>重试会<b>新建一条作业</b>并继承原参数快照，原行的日志、耗时与错误记录保持不变。</p>`,
          okText: preview?.may_charge_again
            ? '仍要重试（可能再计费）'
            : (preview?.submission_uncertain ? '已核对，确认重新提交' : '确认重试'),
          danger: !!(preview?.may_charge_again || preview?.submission_uncertain),
        });
        if (!ok || !jobDrawer.isConnected) return;
        let created;
        await run('重试', async () => {
          created = await api.retryJob(job.id, { confirmUncertain: !!preview?.submission_uncertain });
        }, { btn: retryBtn });
        if (!created) return;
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
      if (openAdJobId === jobId && jobDrawer.isConnected) {
        jobDrawerBody.innerHTML = errorBox('作业详情', err, false);
      }
    }
  };
  const gensFoldEl = root.querySelector('[data-ad-gens-fold]');
  gensFoldEl?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ad-job-open]');
    if (btn) void openAdJobDrawer(Number(btn.dataset.adJobOpen));
  });
  root.querySelector('#ad-job-drawer-close')?.addEventListener('click', closeAdJobDrawer);
  jobDrawer?.addEventListener('click', (e) => { if (e.target === jobDrawer) closeAdJobDrawer(); });
  jobDrawer?.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAdJobDrawer(); });
}
