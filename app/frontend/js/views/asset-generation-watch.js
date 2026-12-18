import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml, run } from '../util.js';
import { jobLabel, publicStatus } from '../validation.js';
import { gotoEntry } from '../goto.js';

const ACTIVE_GEN_STATUSES = new Set(['queued', 'starting', 'running', 'cancel_requested']);
const importingTurnaroundJobIds = new Set(); // 跨挂载实例防止重复入槽

export function watchAssetGenerations({
  root, projectId, a, cache, saveBtn, isNew, refresh, isActive,
  pendingJobs, saveTurnaroundPending, trackTurnaroundJobs, rememberTurnaroundJobLabels,
  renderRecentGensMarkup, formatRecentGensCount, countUnsubmittedSteps,
}) {
  const gensFoldEl = root.querySelector('[data-ad-gens-fold]');
  const gensCountEl = root.querySelector('[data-ad-gens-count]');
  const timers = new Map();
  function pause(ms) {
    return new Promise(resolve => {
      const timer = setTimeout(() => {
        timers.delete(timer);
        resolve();
      }, ms);
      timers.set(timer, resolve);
    });
  }

  const durableWatches = [...root.querySelectorAll('[data-ad-durable-watch]')];
  if (durableWatches.length && projectId && store.can('job:read')) {
    let steps = Array.isArray(cache.steps) ? cache.steps : [];
    let stepsError = cache.stepsError || '';
    const variantNames = new Map((cache.variants || []).map((variant) => [variant.id, variant.name]));
    const labels = {
      waiting: '待提交', blocked: '等待首图重试', pending_import: '待入槽', imported: '已入槽', failed: '待处理',
      superseded: '已有更新的参考图',
    };
    const settledStep = (step) => ['imported', 'failed', 'blocked', 'superseded'].includes(step.status);
    const paintDurableSteps = () => {
      rememberTurnaroundJobLabels(steps.map((step) => ({ jobId: step.job_id, label: step.label })));
      const renderStepRow = (step, hasVariant) => {
        const vName = hasVariant && variantNames.has(step.variant_id) ? variantNames.get(step.variant_id) : '';
        const title = vName && vName !== step.label ? `${vName} · ${step.label}` : step.label;
        return `<div>${escapeHtml(title)} · ${escapeHtml(jobLabel(step.status, labels[step.status]))}
        ${step.template ? ` · 补侧背面 v${Number(step.template.version)}` : ''}
        ${step.error ? ` · ${escapeHtml(step.error)}` : ''}
        ${step.retryable && saveBtn && store.can('job:submit')
          ? `<button type="button" class="btn xs" data-retry-asset-step="${step.id}">重试这一步</button>`
          : (step.status === 'failed' && step.job_id
            ? `<button type="button" class="btn xs" data-asset-step-job="${step.job_id}">处理作业 #${step.job_id}</button>` : '')}
      </div>`;
      };
      for (const box of durableWatches) {
        const hasVariant = box.dataset.adDurableWatch === 'variant';
        const matching = steps.filter((step) => Boolean(step.variant_id) === hasVariant);
        const batchIds = [];
        for (const step of matching) {
          if (!batchIds.includes(step.batch_id)) batchIds.push(step.batch_id);
        }
        const activeBatchIds = batchIds.filter((bid) => matching.some(
          (step) => step.batch_id === bid && !['imported', 'superseded'].includes(step.status),
        ));
        const primaryBatchId = activeBatchIds[0] ?? null;
        const primarySteps = primaryBatchId == null ? [] : matching.filter((step) => step.batch_id === primaryBatchId);
        const olderActiveBatchIds = activeBatchIds.slice(1);
        const shown = primarySteps;
        box.hidden = !shown.length && !stepsError;
        box.classList.toggle('bad', Boolean(stepsError) || shown.some((step) => step.status === 'failed'));
        box.classList.toggle('info', !box.classList.contains('bad'));
        const warning = stepsError ? `<div role="status">后台进度读取失败：${escapeHtml(stepsError)}</div>` : '';
        const olderHtml = olderActiveBatchIds.length
          ? `<details style="margin-top:6px"><summary class="t-dim" style="cursor:pointer">另有 ${olderActiveBatchIds.length} 个旧批次正在后台收尾</summary>${olderActiveBatchIds.map((bid) => {
            const oldSteps = matching.filter((step) => step.batch_id === bid);
            return `<div style="margin-top:4px"><span class="t-dim">旧批次 #${bid}（已入槽 ${oldSteps.filter((step) => step.status === 'imported').length}/${oldSteps.length}）</span>${oldSteps.map((step) => renderStepRow(step, hasVariant)).join('')}</div>`;
          }).join('')}</details>`
          : '';
        const progress = shown.length ? `
          <b>${hasVariant ? '形态图' : '设定图'}后台进度（已入槽 ${shown.filter((step) => step.status === 'imported').length}/${shown.length}）</b>
          ${shown.map((step) => renderStepRow(step, hasVariant)).join('')}${olderHtml}` : '';
        box.innerHTML = warning + progress;
      }
    };
    for (const box of durableWatches) {
      box.addEventListener('click', async (event) => {
        const job = event.target.closest('[data-asset-step-job]');
        if (job) {
          gotoEntry({ module: 'generate', job_id: Number(job.dataset.assetStepJob) });
          return;
        }
        const btn = event.target.closest('[data-retry-asset-step]');
        if (!btn) return;
        const ok = await run('重试生成步骤',
          () => api.retryAssetGenerationStep(projectId, a.id, Number(btn.dataset.retryAssetStep)), { btn });
        if (ok && isActive()) refresh();
      });
    }
    paintDurableSteps();
    if (stepsError || steps.some((step) => !settledStep(step))) {
      void (async () => {
        while (isActive()) {
          await pause(2200);
          if (!isActive()) return;
          if (document.hidden) continue;
          let next;
          try { next = await api.assetGenerationSteps(projectId, a.id); } catch { continue; }
          if (!isActive() || !Array.isArray(next)) return;
          const imported = new Set(steps.filter((step) => step.status === 'imported').map((step) => step.id));
          if (next.some((step) => step.status === 'imported' && !imported.has(step.id))) {
            refresh();
            return;
          }
          if (stepsError || JSON.stringify(steps) !== JSON.stringify(next)) {
            steps = next;
            cache.steps = next;
            stepsError = '';
            paintDurableSteps();
          }
          if (steps.every(settledStep)) return;
        }
      })();
    }
  }

  // 兼容升级前仍保存在本机的批次，新批次由服务端推进。
  if (pendingJobs().some((j) => j.imported)) {
    saveTurnaroundPending(pendingJobs().filter((j) => !j.imported));
  }
  const activeWatchJobs = !isNew && projectId
    ? pendingJobs().filter((j) => j.assetId === a.id && !j.imported)
    : [];
  if (activeWatchJobs.length) {
    const terminal = new Set(['failed', 'cancelled', 'needs_attention']);
    const importing = new Set();
    const currentJobs = () => activeWatchJobs.filter((item) => pendingJobs().includes(item));
    const importSlot = async (item) => {
      if (importing.has(item) || importingTurnaroundJobIds.has(item.jobId) || item.imported || !pendingJobs().includes(item)) return false;
      importing.add(item);
      importingTurnaroundJobIds.add(item.jobId);
      try {
        const imported = await api.assetImportImage(a.id, {
          job_id: item.jobId,
          ...(item.variantId ? { variant_id: item.variantId } : {}),
          replace_purpose: item.purpose,
        });
        if (!imported?.path) throw new Error('未返回导入路径');
        const followups = item.followupSpecs || [];
        const submitted = [];
        let firstError = '';
        for (const [index, spec] of followups.entries()) {
          try {
            const job = await api.assetGenerationSubmit(projectId, {
              operation: 'asset_image',
              target_asset_id: a.id,
              image_prompt: spec.prompt,
              execution_mode: spec.execution_mode,
              provider_code: spec.provider_code,
              model_code: spec.model_code,
              ...(spec.engine_instance_id ? { engine_instance_id: spec.engine_instance_id } : {}),
              params: { ...spec.params, image: imported.path },
              estimate: spec.estimate || null,
              user_confirmed_cloud: spec.execution_mode === 'cloud',
              idempotency_key: `ad-tv-fu-${item.jobId}-${index}`,
            });
            submitted.push({
              assetId: a.id, jobId: job.job_id, purpose: spec.purpose, label: spec.label,
              status: job.status || 'queued', imported: false, importError: '', error: '',
            });
          } catch (err) {
            firstError ||= err?.message || '提交失败';
          }
        }
        if (submitted.length) trackTurnaroundJobs(submitted);
        if (firstError) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `接力生图已提交 ${submitted.length}/${followups.length} 条：${firstError}`, kind: 'err' },
          }));
        }
        item.imported = true;
        item.importError = '';
        return true;
      } catch (err) {
        item.importError = err?.message || '入槽失败';
        return false;
      } finally {
        importing.delete(item);
        importingTurnaroundJobIds.delete(item.jobId);
      }
    };

    const bars = [
      { element: root.querySelector('[data-ad-base-watch]'), variant: false, title: '设定图进度' },
      { element: root.querySelector('[data-ad-variant-watch]'), variant: true, title: '形态生图进度' },
    ];
    const paintWatchBars = () => {
      for (const { element, variant, title } of bars) {
        if (!element?.isConnected) continue;
        const jobs = currentJobs().filter((j) => Boolean(j.variantId) === variant
          && (!j.dismissed || j.importError || (terminal.has(j.status) && !j.imported)));
        element.hidden = jobs.length === 0;
        if (!jobs.length) continue;
        const errors = jobs.filter((j) => j.importError || terminal.has(j.status));
        const retryable = jobs.filter((j) => j.importError && !importing.has(j));
        const done = jobs.filter((j) => j.imported).length;
        const summary = jobs.map((j) => {
          const status = j.imported ? '已入槽' : (j.importError || j.error || (
            j.status === 'succeeded' ? '待入槽' : publicStatus(j.status)));
          return `${j.label} ${status}`;
        }).join(' · ');
        element.className = `bar ${errors.length ? 'bad' : 'info'} ad-tv-watch`;
        element.innerHTML = `${title}（已入槽 ${done}/${jobs.length}）：${escapeHtml(summary)}
          ${retryable.length ? '<button type="button" class="btn xs" data-retry-watch>重试补入槽</button>' : ''}
          <a href="#generate/0">去生成中心查看</a>
          <button type="button" class="btn xs ghost" data-dismiss-watch title="关闭此进度提示">×</button>`;
        element.querySelector('[data-dismiss-watch]').addEventListener('click', () => {
          const failed = new Set(errors);
          for (const job of jobs) job.dismissed = true;
          saveTurnaroundPending(pendingJobs().filter((j) => !failed.has(j)));
          paintWatchBars();
        });
        element.querySelector('[data-retry-watch]')?.addEventListener('click', async (event) => {
          event.currentTarget.disabled = true;
          let importedAny = false;
          for (const item of retryable) {
            if (await importSlot(item)) importedAny = true;
          }
          saveTurnaroundPending(pendingJobs());
          if (importedAny && isActive()) refresh();
          else paintWatchBars();
        });
      }
    };
    paintWatchBars();
    void (async () => {
      for (let round = 0; round < 180 && isActive(); round += 1) {
        let changed = false;
        let importedAny = false;
        for (const item of currentJobs()) {
          if (!isActive()) return;
          if (item.imported || item.importError || (round > 0 && terminal.has(item.status))) continue;
          if (item.status !== 'succeeded') {
            let gen;
            try { gen = await api.assetGeneration(projectId, item.jobId); } catch { continue; }
            if (!isActive()) return;
            if (!pendingJobs().includes(item)) continue;
            if (gen.superseded_by_job_id && gen.superseded_by_job_id !== item.jobId) {
              item.jobId = gen.superseded_by_job_id;
              item.status = 'queued';
              item.error = '';
              changed = true;
              continue;
            }
            const error = terminal.has(gen.status) ? (gen.error_message || publicStatus(gen.status)) : '';
            changed ||= item.status !== gen.status || item.error !== error;
            item.status = gen.status;
            item.error = error;
          }
          if (item.status === 'succeeded') {
            if (await importSlot(item)) importedAny = true;
            if (!isActive()) return;
            changed = true;
          }
        }
        if (changed) saveTurnaroundPending(pendingJobs());
        if (importedAny && isActive()) {
          refresh();
          return;
        }
        if (changed) paintWatchBars();
        if (currentJobs().every((j) => j.imported || j.importError || terminal.has(j.status))) return;
        await pause(2500);
      }
    })();
  }

  // 进行中的最近生成记录自动轮询刷新（含后台批次刚创建、尚未由 Worker 派单出 job_id 的窗口期），2.5s 检查一次直到全部终态
  const hasActiveSteps = () => (cache.steps || []).some((s) => !['imported', 'failed', 'blocked', 'superseded'].includes(s.status));
  if (!isNew && projectId && gensFoldEl && ((cache.gens || []).some((j) => ACTIVE_GEN_STATUSES.has(j.status)) || hasActiveSteps())) {
    const buildGensSig = (gens) => `${(gens || []).map((j) => `${j.job_id}:${j.status}:${j.superseded_by_job_id || ''}`).join(',')}|${(cache.steps || []).map((s) => `${s.id}:${s.status}:${s.job_id || ''}`).join(',')}`;
    let prevSig = buildGensSig(cache.gens);
    void (async () => {
      for (let round = 0; round < 180 && isActive(); round += 1) {
        await pause(2500);
        if (!isActive()) return;
        if (document.hidden) continue;
        let nextGens;
        try {
          nextGens = await api.assetGenerations(projectId, a.id);
        } catch {
          continue;
        }
        if (!isActive() || !Array.isArray(nextGens)) return;
        const nextSig = buildGensSig(nextGens);
        if (nextSig !== prevSig) {
          prevSig = nextSig;
          cache.gens = nextGens;
          const oldWasOpen = Boolean(gensFoldEl.querySelector('[data-ad-old-gens]')?.open);
          gensFoldEl.innerHTML = renderRecentGensMarkup(nextGens, a.id, cache.steps);
          if (oldWasOpen) {
            const innerOld = gensFoldEl.querySelector('[data-ad-old-gens]');
            if (innerOld) innerOld.open = true;
          }
          if (gensCountEl) gensCountEl.textContent = formatRecentGensCount(nextGens.length, a.id, cache.steps);
          const usageTabCnt = root.querySelector('[data-ad-tab="usage"] .ad-sec-cnt');
          if (usageTabCnt) {
            usageTabCnt.textContent = String(nextGens.length + countUnsubmittedSteps(a.id, cache.steps) + (cache.shots || []).length);
          }
        }
        if (!nextGens.some((j) => ACTIVE_GEN_STATUSES.has(j.status)) && !hasActiveSteps()) return;
      }
    })();
  }

  return () => {
    for (const [timer, resolve] of timers) {
      clearTimeout(timer);
      resolve();
    }
    timers.clear();
  };
}
