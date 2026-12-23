import { bindShotWorkflow, workflowCard } from '../shot-workflows.js';
import { basis, gpuUsage } from '../production-cost-view.js';
import { money, seconds } from '../production-units.js';
import { bindPlayback, bindRangeMark, restorePosition, seekMedia, versionPosition } from '../media-playback.js';
import { bindComparison, comparisonHtml, cutToolbar } from '../shot-comparison.js';
import { boundedTrim } from '../cut-player.js';
import { bindShotMedia, importedMediaLabel, shotMediaDialog } from '../shot-media.js';
import { lazyModule } from '../lazy-module.js';
import { artifactPreview, fileChoice, mediaLabel, mediaNotice, mediaPicker, reviewChecklist, reviewSelection,
  matchesVideoChoice, videoArtifactIndex } from '../review-media.js';
import { bindMotion, planHtml } from '../motion-workbench.js';
import { bindContinuity, continuityHtml } from '../shot-continuity.js';
import { shotQuality } from '../shot-quality.js';
import { issuePanelHtml, bindReviewIssues } from '../review-issues.js';
import { bindShotIssueWork } from '../issue-work.js';
import { saveShotForm } from '../shot-edit.js';
import { shotContext, videoPrompt } from '../shot-context.js';
import { bindFrameCapture, frameCaptureControls } from '../shot-frames.js';
import { openShotTask, readReworkDraft, reworkPrefill, SHOT_TASK_GROUPS, shotTaskFocus, shotTasks, taskAtCursor, taskCursor } from '../episode-work.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { bindModalDismiss, escapeHtml, mergeShotSpecsToPrompt, run } from '../util.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { getParam, getShotEntry, setShotEntry } from '../navstate.js';
import { renderView } from '../router.js';
import { jobLabel, jobTone, publicStatus } from '../validation.js';
import { gotoEntry } from '../goto.js';
import { checklistHtml } from './review-checklist.js';
import { deskHtml, mountDesk, shotDraft } from '../shot-desk.js';
import { bindSpliceTasks } from '../splice-tasks.js';

let pendingShotData = null;
const segmentDialog = lazyModule(new URL('../segment-rework.js', import.meta.url));

/**
 * 单镜头生产工作台（0037，任务书 `6）。这是本次改造的业务闭环：
 * 一镜从设定、引用、关键帧、视频、音频到审核与"能不能进合成"，
 * 在一屏里看完并做完该做的跳转，不需要在六个模块之间来回找。
 *
 * 四条纪律：
 * 1. 正式预览展示最近有可用媒体且当版通过的作业。本集采用后预览与手动合成都固定到选定文件。
 * 2. **模型不支持的能力不出现**。首尾帧、运镜参数这类只有在清单里
 *    登记过对应参数时才允许显示为可提交，否则连下拉都不给（任务书 `6.1 第四阶段）。
 * 3. **写动作一律交回各模块**：提交给生成中心、签字给审核中心、素材给音频中心。
 *    设定、引用和粗剪通过公共分镜编辑接口保存，截帧交接另校验视频与目标镜版本。
 * 4. 生成预检与合成条件分别展示，均读取工作台给出的结论。
 */

function chip(tone, text, title = '') {
  return `<span class="chip ${tone}"${title ? ` title="${escapeHtml(title)}"` : ''}>${escapeHtml(text)}</span>`;
}

// 素材状态只有四个取值（0019 的 CHECK），但界面要说人话：
// queued 显示"排队中"而不是"queued"，和作业那一列同一套词
const CLIP_LABEL = { draft: '草稿', queued: '排队中', ready: '已就绪', failed: '失败' };

function jobChip(job) {
  if (!job) return '<span class="hint">没有记录</span>';
  return chip(jobTone(job.status), jobLabel(job.status, job.status), job.error_message || '');
}

function shotMeter(j) {
  const m = j.meter;
  if (!m) return escapeHtml([j.elapsed_ms != null ? fmtMsSec(j.elapsed_ms) : '—',
    j.cost_micros != null ? money(j.cost_micros) + (j.currency || '') : ''].filter(Boolean).join(' · '));
  const cost = m.cost_micros == null ? '' : ` · ${escapeHtml(m.currency)} ${money(m.cost_micros)}`;
  return `<div data-video-meter>${m.workflow ? '引擎' : '执行'} ${seconds(m.execution_us)}
    ${m.workflow ? `<div>${gpuUsage(m.gpu)}</div>` : ''}
    <div>${basis[m.basis]}${cost}</div>
    <details><summary>计量明细</summary>整单 ${j.elapsed_ms == null ? '—' : fmtMsSec(j.elapsed_ms)}
    · 平台等待 ${seconds(m.wait_us)} · 回传 ${seconds(m.transfer_us)}
    ${m.hourly_micros ? ` · ${money(m.hourly_micros)} ${escapeHtml(m.currency || m.frozen_currency || '')}/时` : ''}
    ${m.gpu ? `<div>${escapeHtml(m.gpu.device)} · 含设备上其他进程</div>` : ''}</details></div>`;
}

function jobRows(jobs, formalId) {
  if (!jobs.length) return '<p class="hint">这一镜还没有生成记录。</p>';
  return `<div class="table-wrap"><table>
    <thead><tr><th>作业</th><th>状态</th><th>对外</th><th>模型</th><th>产物</th><th>签字</th><th>耗时／成本</th></tr></thead>
    <tbody>${jobs.map((j) => `<tr${j.job_id === formalId ? ' class="on"' : ''}>
      <td class="mono">#${j.job_id}${j.job_id === formalId ? ' ' + chip('green', '正式') : ''}</td>
      <td>${jobChip(j)}</td>
      <td><span class="hint">${escapeHtml(publicStatus(j.status))}</span></td>
      <td class="hint">${escapeHtml(j.meter?.workflow || importedMediaLabel(j) || `${j.provider}／${j.model}`)}
        <div class="hint">${escapeHtml(j.execution_mode)}</div></td>
      <td>${artifactPreview(j)}${mediaLabel(j)}</td>
      <td>${j.block_reason && j.sign?.decision === 'approved' ? chip('amber', '需复核', j.block_reason)
        : j.sign ? chip(j.sign.decision === 'approved' ? 'green' : 'red',
        j.sign.decision === 'approved' ? '通过' : '未通过',
        `${j.sign.signed_by} · ${j.sign.signed_at}`) : '<span class="hint">当版未签</span>'}</td>
      <td class="hint">${shotMeter(j)}</td>
    </tr>`).join('')}</tbody></table></div>`;
}

const TRANSITION_LABELS = {
  cut: '硬切 (Cut)',
  crossfade: '叠化 (Crossfade)',
  fade_black: '黑场渐变 (Fade Black)',
};
const CAMERA_MOVE_OPTIONS = ['固定', '推镜', '拉镜', '摇镜', '移镜', '环绕', '跟随', '升降'];

function frameSrc(val) {
  const s = String(val || '').trim();
  if (!s) return '';
  if (s.startsWith('/') || s.startsWith('http://') || s.startsWith('https://')) return s;
  return `/files/${s}`;
}

function fmtMsSec(ms) {
  return `${(Math.max(0, Number(ms) || 0) / 1000).toFixed(2)}s`;
}

function shotToast(text, kind = 'warn') {
  window.dispatchEvent(new CustomEvent('app:toast', { detail: { text, kind } }));
}

function stageVideoIndex(d) {
  return d.preview.formal_video ? videoArtifactIndex(d.preview.formal_video) : -1;
}

function previewStageHtml(d, target) {
  const s = d.setting;
  const formal = d.preview.formal_video;
  const videoIndex = stageVideoIndex(d);
  const still = d.preview.formal_keyframe;
  const reference = s.first_frame_image || s.last_frame_image;
  const plannedMs = Math.max(1000, Math.round((Number(s.duration) || 5) * 1000));
  const trimIn = Math.max(0, Number(s.trim_in_ms) || 0);
  const trimOut = Math.max(0, Number(s.trim_out_ms) || 0);
  const trans = s.transition || 'cut';
  const transOpts = Object.entries(TRANSITION_LABELS).map(([k, lbl]) =>
    `<option value="${k}"${k === trans ? ' selected' : ''}>${lbl}</option>`).join('');

  return `<div class="wb-spotlight-stage">
    <div class="wb-spotlight-head">
      <span>${formal
        ? `${d.videos.adopted ? '本集采用' : '已签预览'} · 作业 #${formal.job_id}${mediaLabel(formal)} · ${escapeHtml(importedMediaLabel(formal) || `${formal.provider}／${formal.model} · 第 ${formal.attempt} 次尝试`)}`
        : '尚无正式视频'}</span>
      <span class="chip blue">${escapeHtml(TRANSITION_LABELS[trans] || trans)}</span>
    </div>
    ${cutToolbar(d, target)}
    ${videoIndex >= 0
      ? `<video id="sw-stage-player" class="wb-spotlight-player" controls preload="metadata" src="${api.jobArtifactUrl(formal.job_id, videoIndex)}"></video>`
      : formal ? '<div class="wb-spotlight-empty">正式视频文件不可播放。</div>'
      : still ? `<figure class="sd-still">${artifactPreview(still)}<figcaption>已通过的关键帧 #${still.job_id}${mediaLabel(still)} · 仅作画面参考</figcaption></figure>`
      : reference ? `<figure class="sd-still"><img src="${escapeHtml(frameSrc(reference))}" alt="参考帧"><figcaption>${s.first_frame_image ? '首帧' : '尾帧'}参考图</figcaption></figure>`
      : `<div class="wb-spotlight-empty"><div>
          <svg aria-hidden="true" width="44" height="38" viewBox="0 0 44 38" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round">
            <rect x="3" y="5" width="38" height="28" rx="4"/><path d="M18 13l10 6-10 6zM9 5v28M35 5v28M3 14h6M3 24h6M35 14h6M35 24h6"/>
          </svg>
          <strong>还没有签过通过的正式视频</strong>
          ${store.can('doc:write') ? '<button type="button" class="btn sm" data-add-frame="first">添加首帧参考图</button>' : '审核通过后即可预览'}
        </div></div>`}
    ${formal ? `<details><summary>参数快照${formal.retry_of_job_id ? ` · 重试自 #${formal.retry_of_job_id}` : ''}</summary>
      <p class="mono t-desc">${escapeHtml(formal.params || '{}')}</p></details>` : ''}
    <div class="wb-trim-scrubber" id="sw-trim-scrubber" data-planned-ms="${plannedMs}">
      <div class="wb-trim-bar">
        <span id="sw-trim-readout">入点 ${fmtMsSec(trimIn)} · 出点 ${trimOut > 0 ? fmtMsSec(trimOut) : '至片尾'}</span>
        ${formal ? `<div class="row u-gap-6">
          ${videoIndex >= 0 ? '<button type="button" class="btn xs" id="sw-trim-play">▶ 试播剪辑段</button>' : ''}
          ${frameCaptureControls(d, 'stage', formal)}
        </div>` : ''}
      </div>
      <div class="wb-trim-track">
        <div class="wb-trim-window" id="sw-trim-win"></div>
        <div class="wb-trim-playhead" id="sw-trim-playhead" hidden></div>
      </div>
      <div class="wb-trim-ranges">
        <label class="wb-trim-field">入点游标 (In)
          <input type="range" class="wb-trim-range" id="sw-trim-in-range" min="0" max="${plannedMs}" step="1" value="${Math.min(trimIn, plannedMs)}">
        </label>
        <label class="wb-trim-field">出点游标 (Out, 拉满=至片尾)
          <input type="range" class="wb-trim-range" id="sw-trim-out-range" min="0" max="${plannedMs}" step="1" value="${trimOut > 0 ? Math.min(trimOut, plannedMs) : plannedMs}">
        </label>
      </div>
      <div class="wb-trim-controls">
        <label class="wb-trim-field">入点 (ms)
          <input class="ctl sm" id="sw-trim-in-num" type="number" min="0" step="100" value="${trimIn}">
        </label>
        <label class="wb-trim-field">出点 (ms, 0=至片尾)
          <input class="ctl sm" id="sw-trim-out-num" type="number" min="0" step="100" value="${trimOut}">
        </label>
        <label class="wb-trim-field">入镜转场
          <select class="ctl sm" id="sw-trim-trans">${transOpts}</select>
        </label>
      </div>
      <div class="row">
        ${store.can('doc:write') ? '<button type="button" class="btn sm primary" id="sw-trim-save">保存粗剪与转场</button>' : ''}
        <span class="modal-err" id="sw-trim-err"></span>
      </div>
    </div>
  </div>`;
}

function settingForm(d) {
  const s = d.setting;
  const row = (label, key, hint) => `
    <div class="kv"><dt>${label}</dt><dd>${escapeHtml(s[key] || '未填')}
      ${hint ? `<div class="hint">${hint}</div>` : ''}</dd></div>`;
  const trimText = `${fmtMsSec(s.trim_in_ms)} → ${Number(s.trim_out_ms) > 0 ? fmtMsSec(s.trim_out_ms) : '片尾'}`;
  const transText = TRANSITION_LABELS[s.transition] || s.transition || '硬切 (Cut)';
  const firstImg = String(s.first_frame_image || '').trim();
  const lastImg = String(s.last_frame_image || '').trim();
  const slotBox = (label, val, field) => !val
    ? (store.can('doc:write')
      ? `<button type="button" class="btn sm" data-add-frame="${field.startsWith('first') ? 'first' : 'last'}">添加${label}</button>`
      : `<span class="hint">${label}未指定</span>`)
    : `
    <div class="wb-frame-slot">
      <div class="wb-frame-head">
        <span>${label}</span>
        ${store.can('doc:write') ? `<button type="button" class="btn xs ghost" data-clear-frame="${field}">清空</button>` : ''}
      </div>
      <div class="wb-frame-thumb"><img loading="lazy" src="${escapeHtml(frameSrc(val))}" alt="${label}"></div>
      <span class="hint mono">${escapeHtml(val)}</span>
    </div>`;
  return `
  <div class="kv-grid">
    ${row('镜头编号', 'seq')}
    ${row('时长（秒）', 'duration')}
    ${row('景别', 'shot_size', '今天只有工作台在显示它，执行器不读；填了不会改变画面')}
    ${row('运镜', 'camera_move')}
    ${row('画面比例', 'aspect')}
    ${row('镜头风格', 'style')}
    <div class="kv"><dt>粗剪区间</dt><dd class="mono">${trimText}</dd></div>
    <div class="kv"><dt>入镜转场</dt><dd>${escapeHtml(transText)}</dd></div>
  </div>
  <div class="wb-frame-bridge${firstImg || lastImg ? '' : ' sd-empty-frames'}">
    ${slotBox('首帧', firstImg, 'first_frame_image')}
    <span class="wb-frame-arrow" aria-hidden="true">→</span>
    ${slotBox('尾帧', lastImg, 'last_frame_image')}
    ${!firstImg && !lastImg ? '<span class="hint">可选，未指定时可使用关键帧或引用图</span>' : ''}
  </div>
  <h3 class="drawer-h">画面描述与提示词</h3>
  <div class="kv-grid">
    <div class="kv"><dt>内容摘要</dt><dd class="t-desc">${escapeHtml(s.summary)}</dd></div>
    <div class="kv"><dt>生成提示词</dt><dd class="t-desc">${escapeHtml(s.prompt || '未填')}</dd></div>
    <div class="kv"><dt>负面提示词</dt><dd class="t-desc">${escapeHtml(s.negative_prompt || '未填')}</dd></div>
  </div>`;
}

function promptDialog(context) {
  const { styleSource, style, missing } = context;
  return `<div class="modal" id="sw-prompt-modal" hidden>
    <div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="sw-prompt-title">
      <div class="modal-head neutral" id="sw-prompt-title">预览 Flow / Sora 提示词</div>
      <div class="modal-body">
        <p class="modal-meta">仅复制文字，参考图需在目标平台另行上传。</p>
        ${style ? `<p class="hint">画风来自${styleSource} · ${escapeHtml(style)}</p>` : ''}
        ${missing.length ? `<p class="modal-err">未包含已缺失的引用 · ${escapeHtml(missing.join('、'))}</p>` : ''}
        <textarea readonly class="ctl" id="sw-prompt-preview" rows="11"
          aria-label="将复制的提示词">${escapeHtml(videoPrompt(context))}</textarea>
        <p role="status" class="hint" id="sw-copy-result"></p>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-close="sw-prompt-modal">关闭</button>
        <button type="button" class="btn primary" id="sw-confirm-copy">复制提示词</button>
      </div>
    </div>
  </div>`;
}

function bindPromptCopy(root) {
  const modal = root.querySelector('#sw-prompt-modal');
  if (!modal) return;
  const preview = modal.querySelector('#sw-prompt-preview');
  const result = modal.querySelector('#sw-copy-result');
  const close = () => { modal.hidden = true; };
  bindModalDismiss(modal, close);
  modal.querySelector('[data-close]').addEventListener('click', close);
  root.querySelector('#sw-copy-video-prompt').addEventListener('click', () => {
    result.textContent = '';
    modal.hidden = false;
  });
  modal.querySelector('#sw-confirm-copy').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await navigator.clipboard.writeText(preview.value);
      result.textContent = '已复制提示词。';
    } catch {
      if (!modal.isConnected || modal.hidden) return;
      preview.focus();
      preview.select();
      result.textContent = '无法写入剪贴板，已选中全部文字，请手动复制。';
    } finally {
      button.disabled = false;
    }
  });
}

function refsBlock(r) {
  const assets = r.assets.length ? r.assets.map((a) => `
    <div class="kv"><dt>${escapeHtml(a.name)}
      <div class="hint">${escapeHtml(a.kind)}</div></dt>
    <dd>${a.images ? chip('plain', `${a.images} 张参考图`) : chip('amber', '没有参考图')}
      ${a.consistency_prompt ? '' : chip('amber', '没有一致性提示词')}
      <button class="btn xs" data-asset="${a.id}">看这条资产</button></dd></div>`).join('')
    : '<p class="hint">这一镜没有引用任何资产——人物与场景一致性没有依据。</p>';
  const vs = r.variants.length ? r.variants.map((v) => `
    <div class="kv"><dt>${escapeHtml(v.parent_name || '形态')} · ${escapeHtml(v.name)}
      <div class="hint">${escapeHtml(v.variant_type)}</div></dt>
    <dd>${v.images ? chip('plain', `${v.images} 张形态图`) : chip('amber', '形态没有图')}</dd></div>`).join('')
    : '<p class="hint">未指定资产形态。</p>';
  return `
  ${store.can('doc:write') ? '<div class="actions"><button type="button" class="btn sm" id="sw-edit-refs">编辑引用资产</button></div>' : ''}
  <h3 class="drawer-h">人物／场景／道具</h3>${assets}
  ${r.missing.length ? `<p class="modal-err">引用缺失，生成前请核对 ${escapeHtml(r.missing.join('、'))}</p>` : ''}
  <h3 class="drawer-h">形态</h3>${vs}`;
}

/** 音频这条腿"现在到底能不能出声"——按后端给的三个事实说，不硬编码。
 *
 *  这里曾经写死"配音与音乐今天只能登记，不能真出声……执行器还没接线"。
 *  那句话在 2026-11-05 早于配音接线（`runners._voxcpm`），接线之后它就成了
 *  对用户说的假话：明明能提交配音，界面还在说不能。更麻烦的是没人会去试，
 *  所以这种"把能用的说成不能用"能活很久。
 *
 *  `runner_wired` 由服务端问 `runners.has_branch()` 得到（`production._audio_wired`），
 *  前端只负责把它翻译成人话——两边不各写一份真相。
 */
function audioWiringNote(engines) {
  const tts = engines?.tts || {};
  const music = engines?.music || {};
  const ok = (e) => Boolean(e.provider) && Boolean(e.runner_wired);
  if (ok(tts) && ok(music)) {
    return `<b>配音与音乐都能提交执行。</b>口型（Rhubarb）仍未接入，这一页不给口型按钮。`;
  }
  if (ok(tts)) {
    return `<b>配音能提交执行</b>（默认轨 ${escapeHtml(tts.provider)}）；
      音乐这一格${music.provider ? '执行器没有这一条分支' : '默认轨还没配'}，暂时只能登记素材。
      口型（Rhubarb）未接入。`;
  }
  if (tts.provider) {
    return `<b>配音默认轨配了，但执行器没有这一条分支</b>，只能登记素材。口型（Rhubarb）未接入。`;
  }
  return `<b>音频执行这一腿还没接线</b>：能登记台词与素材归属，暂时不能真出声。口型（Rhubarb）也未接入。`;
}

function audioBlock(d) {
  const clips = d.audio.clips;
  const engines = d.audio.engines;
  const rows = clips.length ? `<div class="table-wrap"><table>
    <thead><tr><th>类型</th><th>说话人</th><th>文本</th><th>状态</th><th>时长</th></tr></thead>
    <tbody>${clips.map((c) => `<tr><td>${escapeHtml(c.kind)}</td>
      <td>${escapeHtml(c.speaker || '—')}</td>
      <td><span class="t-desc">${escapeHtml((c.text || '').slice(0, 60))}</span></td>
      <td>${chip(c.status === 'ready' ? 'green' : c.status === 'failed' ? 'red' : 'gray',
        CLIP_LABEL[c.status] || c.status)}</td>
      <td class="hint">${c.duration_ms ? Math.round(c.duration_ms / 100) / 10 + 's' : '—'}</td></tr>`).join('')}
    </tbody></table></div>` : '<p class="hint">这一镜还没有台词／旁白素材。</p>';
  return `
  <p class="note">${audioWiringNote(engines)}</p>
  <p><button class="btn xs" data-goto='${escapeHtml(JSON.stringify({
    module: 'audio', sub: 0, project_id: d.project_id, episode_id: d.episode_id, shot_id: d.shot_id,
  }))}'>去音频中心登记素材</button></p>
  ${rows}`;
}


function reviewNoteHtml(note, sign) {
  const marks = /\[(?:v#(\d+)\s+)?(\d+(?:\.\d+)?)s(?:\s*[-–]\s*(\d+(?:\.\d+)?)s)?\]/g;
  let html = '';
  let cursor = 0;
  for (const match of note.matchAll(marks)) {
    const [token, job, start, end] = match;
    if (!Number.isFinite(Number(start)) || (end && (!Number.isFinite(Number(end)) || Number(end) <= Number(start)))) continue;
    html += escapeHtml(note.slice(cursor, match.index));
    html += `<button type="button" class="chip plain" data-note-play="${start}" data-note-index="${sign?.anchor?.match(/^artifact:(\d+)$/)?.[1] || ''}"
      ${end ? `data-note-end="${end}"` : ''}${job ? ` data-note-job="${job}" title="视频版本 #${job}"` : ''}>▶ ${start}s${end ? `–${end}s` : ''}</button>`;
    cursor = match.index + token.length;
  }
  return html + escapeHtml(note.slice(cursor));
}

/** ⑦ 审核这一段：待签作业、就地签字、以及共用的质量清单面板。 */
function reviewBlock(d, target, checklist, missing, comparisons) {
  const candidates = [...d.videos.jobs, ...d.keyframes.jobs].filter((job) => job.status === 'succeeded');
  const note = target ? shotDraft(store.user?.id, d, target).read() || '' : '';
  const canSign = store.can('review:sign');
  const sign = target?.sign;
  const playable = target?.capability === 'video' && videoArtifactIndex(target) >= 0;
  const history = (d.review.signs || []).filter((item) => item.current === false
    || !(item.job_id === target?.job_id && item.anchor === sign?.anchor && item.signed_at === sign?.signed_at));
  const decisions = { approved: '通过', returned: '退回', rejected: '驳回' };
  const rework = ['returned', 'rejected'].includes(sign?.decision) && store.can('job:submit');
  const savedDraft = rework && readReworkDraft(d.project_id, d.episode_id, d.shot_id, target.job_id);
  const sourceUnavailable = target?.rework_of_job_id && target.capability === 'video'
    && !d.videos.jobs.some((job) => job.job_id === target.rework_of_job_id && videoArtifactIndex(job) >= 0);
  return `
    ${missing ? '<p class="bar warn">指定版本已不在该镜头，未选择其他版本。</p>' : ''}
    <div class="sd-version">
    ${candidates.length ? `<label>审核版本 <select class="ctl" id="sw-review-version">
      <option value="" disabled ${target ? '' : 'selected'}>选择一个版本</option>
      ${candidates.map((j) => `<option value="${j.job_id}" ${target?.job_id === j.job_id ? 'selected' : ''}
        ${j.capability === 'video' && videoArtifactIndex(j) >= 0 ? 'data-playable' : ''}>
        #${j.job_id} · ${j.capability === 'image' ? '关键帧' : '视频'} · ${escapeHtml(j.meter?.workflow || importedMediaLabel(j) || j.model)}</option>`).join('')}
    </select></label>` : '<p class="hint">还没有可审核的产物。</p>'}
    ${mediaPicker(target)}
    ${target?.anchor ? chip(sign?.decision === 'approved' && !target.block_reason ? 'green' : 'amber',
      (target.multi ? `第 ${target.itemIndex + 1} 件 · ` : '') + (decisions[sign?.decision] || '待审核')) : ''}
    ${target?.block_reason && target.current.length && store.can('review:read') ? `<button type="button" class="btn xs"
      data-goto="${escapeHtml(JSON.stringify({ module: 'review', sub: 1, job_id: target.job_id }))}">核对全部签字</button>` : ''}
    </div>
    ${mediaNotice(target)}
    ${target && !target.anchor ? '<p class="hint">选择文件后可预览、标记问题和单件签字。</p>' : ''}
    ${target?.anchor ? `<div id="sw-review-target" class="sd-columns" data-review-job="${target.job_id}">
      <div class="sd-screen">
      <div class="sw-review-preview" data-issue-screen>${artifactPreview(target, true)}</div>
      ${playable ? continuityHtml(target, store.can('job:submit') && store.can('job:read')) : ''}
      ${playable ? shotQuality(target) : ''}
      ${issuePanelHtml(target)}
      ${playable ? frameCaptureControls(d, 'review', target, stageVideoIndex(d) >= 0 ? '-review' : '') : ''}
      ${sign?.note ? `<p class="sw-review-note">审核意见 · ${reviewNoteHtml(sign.note, sign)}</p>` : ''}
      ${sourceUnavailable ? '<p class="hint">返工来源视频不可播放，可继续审核新版。</p>' : ''}
      <div class="actions">
        ${playable && store.can('job:submit') && store.can('job:read')
          ? '<button type="button" class="btn" aria-haspopup="dialog" id="sw-segment">局部返工</button>' : ''}
        ${playable && comparisons.length > 1 ? '<button type="button" class="btn" id="sw-ab-review">对比这一版</button>' : ''}
        ${rework ? `<button type="button" class="btn primary" id="sw-rework">${savedDraft ? '继续返工草稿' : '按此意见返工'}</button>` : ''}
      </div>
      </div>
      <div class="sd-inspector">
      ${canSign ? `${target.multi ? `<strong>仅签第 ${target.itemIndex + 1} 件</strong>
          <span class="hint">同一作业共用人工清单。请核对当前画面，只保留一件通过。</span>` : ''}
        <label for="sw-review-note">审核意见</label>
        <textarea class="ctl" id="sw-review-note" maxlength="500" rows="2">${escapeHtml(note)}</textarea>
        <div class="actions">
          ${playable ? `<button class="btn xs" type="button" id="sw-note-time">插入当前播放时间</button>
            <button class="btn xs" type="button" id="sw-note-range">设为起点</button>
            <span class="hint" id="sw-note-range-status" role="status"></span>` : ''}
        </div>
        <div class="actions sd-decisions">
          <button class="btn sm primary" data-jsign="approved" ${checklist?.can_approve ? '' : 'disabled'}>通过</button>
          <button class="btn sm" data-jsign="returned">退回</button>
          <button class="btn sm danger" data-jsign="rejected">驳回</button>
        </div>
        <div id="sw-checks">${checklist ? checklistHtml(checklist, { compact: true })
          : '<p class="bar warn">清单读取失败，暂时无法通过。<button class="btn xs" id="sw-check-retry">重试</button></p>'}</div>`
        : '<p class="hint">当前账号可查看版本，无签字权限。</p>'}
      </div>
    </div>` : ''}
    ${history.length ? `<details id="sw-review-history"><summary>审核记录（${history.length}）</summary>${history.map((item) =>
      `<p class="sw-review-note"><span class="hint">#${item.job_id}
        · ${item.anchor === 'artifact' ? '整条' : `第 ${Number(item.anchor?.split(':')[1]) + 1} 件`}
        · ${item.current === false ? '历史版本，已失效' : '当前版本'} · ${decisions[item.decision] || '已签'}
        · ${escapeHtml(item.signed_by)} · ${escapeHtml(item.signed_at)}</span>
        ${item.current === false ? escapeHtml(item.note || '') : reviewNoteHtml(item.note || '', item)}</p>`).join('')}</details>` : ''}`;
}

function readyBlock(d) {
  const r = d.compose_ready;
  const blockers = (items) => (items || []).map((b) => `<li>${escapeHtml(b.text)}
    ${b.locate && b.locate.module
      && !(b.locate.module === 'shot' && Number(b.locate.shot_id) === Number(d.shot_id))
      ? `<button class="btn xs" data-goto="${escapeHtml(JSON.stringify(b.locate))}">去处理</button>`
      : ''}</li>`).join('');
  return `
    <div class="kv-grid">
      <div class="kv"><dt>现有视频</dt><dd>
        <span id="sw-compose-status">${r.can_compose ? chip('green', '可合成') : chip('amber', '暂不可合成')}</span>
        ${r.job_id ? `${d.videos.adopted ? '本集采用' : '最新成功作业'} #${r.job_id}` : ''}
        ${r.blockers?.length ? `<ul class="hint">${blockers(r.blockers)}</ul>` : ''}
      </dd></div>
      <div class="kv"><dt>生成新版本</dt><dd>
        <span id="sw-generate-status">${r.can_generate ? chip('green', '可生成') : chip('amber', '暂不可生成')}</span>
        ${r.generation_blockers?.length ? `<ul class="hint">${blockers(r.generation_blockers)}</ul>` : ''}
      </dd></div>
    </div>
    ${!r.audio_ok ? `<p class="hint">音频 · ${escapeHtml(r.audio_note)}</p>` : ''}
    <p class="note">${d.videos.adopted ? '合成使用本集采用版。' : '合成取最新成功视频。'}整集提交前还会检查媒体能否解码、剪辑范围、音频和字幕。</p>`;
}

function picker(shots, currentId) {
  return `<div class="card"><div class="card-head"><h2>选一个镜头</h2>
    <span class="sub">工作台按集列镜头；点一行进去就是那一镜的生产档案</span></div>
    <div class="table-wrap"><table>
      <thead><tr><th>镜号</th><th>内容</th><th>时长</th><th></th></tr></thead>
      <tbody>${shots.map((s) => `<tr>
        <td class="t-strong">${s.seq}</td>
        <td><span class="t-desc">${escapeHtml((s.summary || '').slice(0, 60))}</span></td>
        <td class="hint">${s.duration}s</td>
        <td><button class="btn xs" data-open-shot="${s.id}">打开工作台</button></td></tr>`).join('')}
      </tbody></table></div></div>`;
}

export default {
  async render({ signal, initialShot } = {}) {
    pendingShotData = null;
    const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="page-head"><h1>镜头工作台</h1>
        <p>先选项目</p></div><div class="card"><div class="empty">
        <div class="empty-t">还没有项目</div>
        <p>在「项目中心」新建一个项目，镜头工作台才有可排的对象。</p></div></div></section>`;
    }
    const shotId = getParam('shot');
    if (!shotId) {
      let shots = [];
      if (store.currentEpisodeId) {
        try { shots = await api.shots(store.currentEpisodeId, { signal }); } catch { shots = []; }
      }
      return `<section class="view on"><div class="page-head"><h1>镜头工作台</h1>
        <p>${escapeHtml(project.name)}${store.currentEpisode ? ` · 第 ${store.currentEpisode.seq} 集` : ''}</p></div>
        ${store.currentEpisodeId ? picker(shots, shotId)
          : '<div class="card"><div class="empty"><div class="empty-t">还没选集</div><p>在顶栏或项目工作台选一集，这里才列镜头。</p></div></div>'}
        </section>`;
    }
    let d;
    let entry = getShotEntry()?.shotId === Number(shotId) ? getShotEntry() : null;
    if (!entry) {
      const episodeId = store.currentEpisodeId;
      const cursor = taskCursor(project.id, episodeId);
      if (cursor?.shot_id === Number(shotId)) {
        try {
          const { board } = await api.production(project.id, episodeId, true, { signal });
          if (!signal?.aborted && getParam('shot') === shotId && store.currentId === project.id
              && store.currentEpisodeId === episodeId && !getShotEntry()) {
            const current = shotTasks(board).find((task) => task.group === cursor.group
              && task.shot_id === cursor.shot_id);
            entry = { shotId: Number(shotId), work: cursor, jobId: current?.job_id,
              focus: current ? shotTaskFocus(current) : '', pendingFocus: true };
            setShotEntry(entry);
          }
        } catch { /* 工作台其余部分独立可读 */ }
      }
    }
    try {
      d = initialShot?.shot_id === Number(shotId) && !entry?.jobId
        ? initialShot : await api.shotWorkbench(shotId, entry?.jobId, { signal });
      if (signal?.aborted) return '';
      if (d.project_id !== store.currentId || d.episode_id !== store.currentEpisodeId || d.shot_id !== Number(shotId)) {
        throw new Error('镜头与当前项目或集不符，请回分镜表重新选择。');
      }
    } catch (err) {
      return `<section class="view on"><div class="page-head"><h1>镜头工作台</h1></div>
        <div class="card"><div class="empty"><div class="empty-t">读不到这一镜</div>
        <p>${escapeHtml(err.message || '')}</p>
        <button class="btn" id="sw-back">回到分镜列表</button></div></div></section>`;
    }
    // ⑦ 就地审核（任务书 `12.1「视频结果直接提交审核」）：
    // 待签的产物就摆在镜头详情里，不用再跑一趟审核中心。清单读不到时只少一块面板，
    // 不挡住这一镜的其余七段。
    const work = entry?.work?.episodeId === d.episode_id && entry.work.projectId === d.project_id
      && d.project_id === store.currentId && d.episode_id === store.currentEpisodeId ? entry.work : null;
    const wanted = entry?.jobId ?? d.review.pending[0]?.job_id;
    const wantedJob = [...d.videos.jobs, ...d.keyframes.jobs]
      .find((job) => job.job_id === wanted && job.status === 'succeeded');
    const choice = fileChoice(entry?.segmentReturn) || entry?.artifactChoice || entry?.reviewReturn?.artifactChoice;
    const reviewTarget = reviewSelection(wantedJob, choice, d.review.signs);
    if (entry?.fromDesktop && choice && !matchesVideoChoice(reviewTarget, choice)) {
      return `<section class="view on"><div class="card"><div class="empty" role="alert">
        <p>原工作台文件已变化，请回到分镜重新核对。</p>
        <button class="btn" id="sw-back">回到分镜列表</button></div></div></section>`;
    }
    const comparisons = d.videos.jobs.map(j => j === wantedJob ? reviewTarget : j)
      .filter(j => videoArtifactIndex(j) >= 0);
    const reviewing = ['review', 'compare'].includes(entry?.focus);
    const directed = entry?.focus === 'assets' || entry?.focus === 'job';
    const currentJob = entry?.focus === 'job' ? d.videos.jobs.find((job) => job.job_id === entry.jobId) : null;
    let cl = null;
    if (reviewTarget?.anchor && store.can('review:sign')) {
      try { cl = await reviewChecklist(reviewTarget, signal); } catch { cl = null; }
    }

    // 每个已挂载的页面保留自己的版本，迟到的请求不能替换正在编辑的快照。
    if (signal?.aborted) return '';
    pendingShotData = { d, reviewTarget };
    const head = `<div class="page-head sd-head">
      <button class="btn sm" id="sw-back">‹ ${work ? '返回本集待办' : entry?.reviewReturn?.origin === 'issue'
        ? '返回问题返工' : entry?.reviewReturn?.origin === 'composition'
        ? '返回成片' : entry?.reviewReturn?.compositionJobId ? '返回成片审核' : entry?.reviewReturn ? '返回审核队列' : '分镜表'}</button>
      <h1>第 ${d.setting.seq} 镜</h1>
      <p title="${escapeHtml(d.setting.summary)}">${escapeHtml(d.setting.summary)}</p>
      <div class="right">
        <button class="btn sm" id="sw-copy-video-prompt" aria-haspopup="dialog">预览并复制提示词</button>
        ${store.can('doc:write') ? '<button class="btn sm" id="sw-edit">编辑设定</button>' : ''}
        ${store.can('job:submit') ? '<button type="button" class="btn sm" id="sw-import-media" aria-haspopup="dialog">导入素材</button>' : ''}
        <button class="btn sm primary" id="sw-generate">提交生成</button>
      </div></div>
      ${!directed && !work && !entry?.reviewReturn ? '<nav class="sd-rail" aria-label="本集镜头"><span class="hint">正在读取本集镜头…</span></nav>' : ''}`;

    const section = (title, body) => `<div class="card u-mb-12">
      <div class="card-head"><h2>${title}</h2></div>
      <div class="card-body">${body}</div></div>`;

    const review = section('审核版本', reviewBlock(d, reviewTarget, cl, entry?.jobId && !reviewTarget, comparisons));
    const context = shotContext(d, store.projects.find((p) => p.id === d.project_id));
    const references = section('资产引用', refsBlock(context));
    const desk = deskHtml(d, {
      review, reviewing: reviewing || (!['preview', 'cut'].includes(entry?.focus) && Boolean(reviewTarget && (!reviewTarget.sign || !d.preview.formal_video))),
      pending: d.review.pending.length,
      preview: section('预览与粗剪', previewStageHtml(d, reviewTarget)),
      ready: section('生产完成条件', readyBlock(d)
        + (store.can('doc:write') ? '<button class="btn sm" data-open-refs>编辑引用资产</button>' : '')),
    });
    return `<section class="view on shot-desk" data-shot-project="${d.project_id}" data-shot-episode="${d.episode_id}">${head}
      ${entry?.reviewReturn?.origin === 'issue' ? '<div id="sw-issue-work" class="card u-mb-12"></div>' : ''}
      ${work ? `<div class="actions sw-task-actions">
        <strong>${SHOT_TASK_GROUPS[work.group]} · 第 ${work.seq} 镜</strong>
        <button type="button" class="btn primary" id="sw-next-task">继续下一镜</button>
        <span role="status" id="sw-task-status"></span></div>` : ''}
      ${!entry?.reviewReturn && !reviewing && store.can('job:submit') && store.can('job:read') ? workflowCard() : ''}
      ${!entry?.reviewReturn && !reviewing ? planHtml(d.video_plan) : ''}
      ${currentJob ? section('当前作业', `<p>#${currentJob.job_id} · ${jobChip(currentJob)}</p>
        <button type="button" class="btn" data-task-job="${currentJob.job_id}">查看作业与诊断</button>`) : ''}
      ${store.can('job:submit') && store.can('job:read')
        ? '<section class="card sw-splices" aria-label="局部返工任务" hidden></section>' : ''}
      ${!directed ? desk : ''}
      ${entry?.focus === 'assets' ? references + section('首尾帧与镜头设定', settingForm(d)) : ''}
      <details class="sw-other-sections"><summary>完整镜头档案 · 设定、引用、生成记录与音频</summary>
      ${directed ? desk : ''}
      ${entry?.focus !== 'assets' ? section('镜头设定', settingForm(d)) + references : ''}
      ${section(`关键帧（${d.keyframes.jobs.length} 条记录）`, jobRows(d.keyframes.jobs, d.keyframes.formal_job_id)
        + '<p class="hint">「正式」＝最新一条签过通过的关键帧作业。要换正式结果，去审核中心签另一条。</p>')}
      ${section(`视频（${d.videos.jobs.length} 条记录）`, (() => {
        const candidates = comparisons;
        const abToolbar = candidates.length >= 2
          ? `<div class="actions"><button class="btn sm primary" type="button" id="sw-ab-compare">🎬 同镜${candidates.length > 2 ? "多候选" : " A/B "}同步对比（${candidates.length} 候选）</button></div>`
          : '';
        return abToolbar
          + jobRows(d.videos.jobs, d.videos.formal_job_id)
          + (d.videos.source_stale ? '<p class="modal-err">这一镜的分镜或资产在生成之后改过，最新产物可能已过期。</p>' : '');
      })())}
      ${section('音频', audioBlock(d))}
      </details>
      ${promptDialog(context)}
      ${store.can('job:submit') ? shotMediaDialog(d.setting) : ''}
      <div class="modal" id="sw-modal" hidden><div class="modal-box">
        <div class="modal-head neutral">编辑镜头设定</div>
        <div class="modal-body"><div class="form-grid">
          <label for="sw-summary">内容摘要</label>
          <textarea class="ctl" id="sw-summary" rows="2" maxlength="500">${escapeHtml(d.setting.summary)}</textarea>
          <label for="sw-prompt">生成提示词</label>
          <div>
            <textarea class="ctl" id="sw-prompt" rows="2" maxlength="2000">${escapeHtml(d.setting.prompt)}</textarea>
            <div class="row u-gap-6 u-mt-6">
              <button type="button" class="btn xs" id="sw-merge-spec"
                      title="把下方填写的景别、运镜与镜头风格拼入提示词">把景别/运镜/风格并进提示词</button>
            </div>
          </div>
          <label for="sw-duration">时长（秒）</label>
          <input class="ctl" id="sw-duration" type="number" min="1" max="60" step="0.5" value="${d.setting.duration}">
          <label for="sw-size">景别</label>
          <input class="ctl" id="sw-size" maxlength="40" value="${escapeHtml(d.setting.shot_size)}">
          <label for="sw-move">运镜</label>
          <input class="ctl" id="sw-move" list="sw-camera-moves" maxlength="40" value="${escapeHtml(d.setting.camera_move)}" placeholder="如：推镜 / 环绕">
          <datalist id="sw-camera-moves">${CAMERA_MOVE_OPTIONS.map((m) => `<option value="${m}">`).join('')}</datalist>
          <label for="sw-aspect">画面比例</label>
          <input class="ctl" id="sw-aspect" maxlength="20" value="${escapeHtml(d.setting.aspect)}">
          <label for="sw-style">镜头风格</label>
          <input class="ctl" id="sw-style" maxlength="60" value="${escapeHtml(d.setting.style)}">
          <label for="sw-neg">负面提示词</label>
          <textarea class="ctl" id="sw-neg" rows="2" maxlength="2000">${escapeHtml(d.setting.negative_prompt)}</textarea>
          <label for="sw-first-frame">首帧参考路径</label>
          <input class="ctl" id="sw-first-frame" maxlength="300" value="${escapeHtml(d.setting.first_frame_image || '')}" placeholder="如 shots/1/xxx.png（可截上一镜尾帧自动写入）">
          <label for="sw-last-frame">尾帧参考路径</label>
          <input class="ctl" id="sw-last-frame" maxlength="300" value="${escapeHtml(d.setting.last_frame_image || '')}" placeholder="可选，图生视频双帧首尾控制">
          <label for="sw-trim-in">入点 (ms)</label>
          <input class="ctl" id="sw-trim-in" type="number" min="0" step="100" value="${Number(d.setting.trim_in_ms || 0)}">
          <label for="sw-trim-out">出点 (ms, 0=至片尾)</label>
          <input class="ctl" id="sw-trim-out" type="number" min="0" step="100" value="${Number(d.setting.trim_out_ms || 0)}">
          <label for="sw-transition">入镜转场</label>
          <select class="ctl" id="sw-transition">${Object.entries(TRANSITION_LABELS).map(([k, lbl]) =>
            `<option value="${k}"${k === (d.setting.transition || 'cut') ? ' selected' : ''}>${lbl}</option>`).join('')}</select>
        </div>
        <p class="modal-meta">景别／运镜／比例／风格／负面提示词这几栏今天只是生产语言：
          执行器不读它们，改了也不会让已生成的产物判过期；可通过「把景别/运镜/风格并进提示词」一键写入提示词。</p>
        <p class="modal-err" id="sw-error"></p></div>
        <div class="modal-actions"><button class="btn" data-close="sw-modal">取消</button>
          <button class="btn primary" id="sw-save">保存设定</button></div>
      </div></div>
      ${store.can('doc:write') ? `
      <div class="modal" id="sw-refs-modal" hidden><div class="modal-box wide">
        <div class="modal-head neutral">编辑本镜引用资产与形态</div>
        <div class="modal-body">
          <div class="shot-pick">
            <input id="swr-q" class="ctl" placeholder="搜名字、标签或别名">
            <div id="swr-assets" class="asset-pick"></div>
            <div id="swr-variants" class="variant-pick"></div>
          </div>
          <p class="modal-err" id="swr-error"></p>
        </div>
        <div class="modal-actions">
          <button class="btn" type="button" id="swr-cancel">取消</button>
          <button class="btn primary" type="button" id="swr-save">保存引用</button>
        </div>
      </div></div>` : ''}
      ${comparisonHtml(d, reviewTarget)}
    </section>`;
  },

  mount(root, signal) {
    const go = (entry) => { if (!signal.aborted) gotoEntry(entry); };
    const entry = getShotEntry();
    if (entry?.pendingFocus && entry.shotId === Number(getParam('shot'))) {
      setShotEntry({ ...entry, pendingFocus: false });
      const page = root.firstElementChild;
      requestAnimationFrame(() => {
        if (!page?.isConnected) return;
        root.scrollTop = 0;
        window.scrollTo(0, 0);
      });
    }
    const page = root.firstElementChild;
    const { d: currentShotData, reviewTarget } = pendingShotData || {};
    pendingShotData = null;
    const projectId = Number(page?.dataset.shotProject);
    const episodeId = Number(page?.dataset.shotEpisode);
    const current = () => !signal.aborted && page.isConnected && projectId === store.currentId
      && episodeId === store.currentEpisodeId && Number(getParam('shot')) === currentShotData?.shot_id;
    const openShot = (shotId) => go({ module: 'shot', project_id: projectId || store.currentId,
      episode_id: episodeId || store.currentEpisodeId, shot_id: shotId, pendingFocus: true });
    // 切集后的选镜列表与读取失败页都没有镜头快照，不挂载剪辑、审核和返工。
    if (!currentShotData) {
      root.querySelectorAll('[data-open-shot]').forEach((b) => b.addEventListener('click', () => {
        openShot(Number(b.dataset.openShot));
      }));
      root.querySelector('#sw-back')?.addEventListener('click', () => go({ module: 'writing', sub: 2 }));
      return;
    }
    mountDesk(page, currentShotData, signal, openShot);
    root.querySelector('#sw-next-task')?.addEventListener('click', async (event) => {
      const btn = event.currentTarget;
      const work = getShotEntry()?.work;
      if (!work || work.projectId !== store.currentId || work.episodeId !== store.currentEpisodeId) return;
      let board;
      const ok = await run('刷新本集待办', async () => {
        ({ board } = await api.production(work.projectId, work.episodeId, true, { signal }));
      }, { btn });
      if (!ok || !btn.isConnected || work.projectId !== store.currentId
          || work.episodeId !== store.currentEpisodeId) return;
      const next = taskAtCursor(shotTasks(board), work, { next: true });
      if (next) openShotTask(next, work.projectId, work.episodeId, work.filter);
      else {
        root.querySelector('#sw-task-status').textContent = '已到这组末尾，可返回本集待办查看剩余项。';
      }
    });
    root.querySelector('[data-task-job]')?.addEventListener('click', (event) => {
      go({ module: 'generate', job_id: Number(event.currentTarget.dataset.taskJob) });
    });
    const reviewHost = root.querySelector('#sw-review-target');
    const reviewVersions = root.querySelector('#sw-review-version');
    const jobId = reviewTarget?.job_id;
    const reviewVideo = reviewHost?.querySelector('video');
    const stageVideo = root.querySelector('#sw-stage-player');
    if (stageVideo && entry?.cutTime != null && entry.cutJob === currentShotData?.preview.formal_video?.job_id) {
      seekMedia(stageVideo, entry.cutTime, signal);
      setShotEntry({ ...getShotEntry(), cutTime: null });
    }
    const playbackControls = bindPlayback([reviewVideo, stageVideo], signal, shotToast);
    const playSegment = playbackControls.play;
    const scope = `shot/${currentShotData?.shot_id}`;
    if (entry?.reviewPosition) {
      if (!entry.playback) restorePosition(reviewVideo, entry.reviewPosition, scope, jobId, signal);
      setShotEntry({ ...getShotEntry(), reviewPosition: null });
    }
    const playReviewMark = (player, start, end) => {
      const details = player?.closest('details');
      if (details) details.open = true;
      playSegment(player, start, end);
      player?.scrollIntoView({ block: 'nearest' });
    };
    const selectReviewVersion = (version, playback = null, artifactChoice = null, reviewPosition = null) => {
      if (!current()) return;
      setShotEntry({ ...getShotEntry(), shotId: currentShotData.shot_id,
        focus: 'review', jobId: version, playback, artifactChoice, reviewPosition });
      renderView('shot');
    };
    bindShotMedia(root, currentShotData, signal, selectReviewVersion);
    const refreshSplices = bindSpliceTasks(root.querySelector('.sw-splices'), currentShotData.shot_id, signal, selectReviewVersion);
    const segment = root.querySelector('#sw-segment');
    let markedRange = entry?.playback;
    const openSegment = (resume) => run('打开局部返工', async () => {
      const { openSegmentRework } = await segmentDialog.load();
      if (current() && segment?.isConnected) openSegmentRework(root, {
        shot: currentShotData, job: reviewTarget, index: videoArtifactIndex(reviewTarget),
        time: reviewVideo?.currentTime || 0, playback: markedRange, resume, signal, refreshSplices,
      });
    });
    segment?.addEventListener('click', () => openSegment());
    bindContinuity(reviewHost, currentShotData, reviewTarget, signal, (mark, repair) => {
      markedRange = mark;
      if (repair) openSegment();
      else playReviewMark(reviewVideo, mark.start, mark.end);
    }, () => selectReviewVersion(jobId, null, { jobId, version: reviewTarget.artifact_version, index: reviewTarget.media_index }));
    if (segment && entry?.segmentReturn && entry.jobId === jobId) {
      setShotEntry({ ...getShotEntry(), segmentReturn: null, artifactChoice: fileChoice(entry.segmentReturn) });
      void openSegment(entry.segmentReturn);
    }
    root.querySelectorAll('[data-note-play]').forEach((pill) => pill.addEventListener('click', () => {
      const version = Number(pill.dataset.noteJob);
      const index = pill.dataset.noteIndex ? Number(pill.dataset.noteIndex) : null;
      const start = Number(pill.dataset.notePlay);
      const end = pill.dataset.noteEnd ? Number(pill.dataset.noteEnd) : null;
      const target = currentShotData.videos.jobs.find(j => j.job_id === (version || jobId));
      if (version && !target) return shotToast('这条意见对应的视频已不可用。');
      if (target && (target.job_id !== jobId || (index != null && index !== reviewTarget.media_index))) {
        selectReviewVersion(target.job_id, { start, end }, index == null ? null
          : { jobId: target.job_id, version: target.artifact_version, index });
      } else {
        markedRange = { start, end };
        playReviewMark(reviewVideo, start, end);
      }
    }));
    const refreshWork = bindShotIssueWork(root, entry?.reviewReturn, currentShotData, signal);
    const issues = reviewHost && bindReviewIssues(reviewHost, reviewTarget, {
      signal, selectReviewVersion, initialId: entry?.playback?.issueId, episodeId, onWorkChange: refreshWork,
      onLocate: item => {
        playbackControls.clear();
        markedRange = item && { start: item.start_ms / 1000, end: item.end_ms / 1000 };
      },
    });
    if (entry?.playback && entry.shotId === Number(getParam('shot'))) {
      setShotEntry({ ...getShotEntry(), playback: null });
      const { start, end } = entry.playback;
      if (!entry.playback.issueId) playSegment(reviewVideo, start, end);
      requestAnimationFrame(() => {
        if (reviewVideo?.isConnected) reviewVideo.scrollIntoView({ block: 'nearest' });
      });
    }
    const note = reviewHost?.querySelector('#sw-review-note');
    const draft = reviewTarget && shotDraft(store.user?.id, currentShotData, reviewTarget);
    const saveDraft = () => draft.write(note.value);
    note?.addEventListener('input', saveDraft);
    const changeReview = (event, file) => {
      const control = event.target;
      if (!control.value) return;
      if (saving || issues?.hasDraft()) {
        control.value = file ? reviewTarget.itemIndex ?? '' : jobId ?? '';
        control.dispatchEvent(new Event('input'));
        shotToast(saving ? '正在保存审核结果，请稍候。' : '请先保存或取消画面问题。');
        return;
      }
      if (reviewHost) reviewHost.inert = true;
      const target = file ? jobId : Number(control.value);
      const choice = file ? { jobId, version: reviewTarget.artifact_version, index: Number(control.value) } : null;
      selectReviewVersion(target, null, choice, versionPosition(reviewVideo, scope, target));
    };
    reviewVersions?.addEventListener('change', event => changeReview(event, false));
    root.querySelector('[data-review-file]')?.addEventListener('change', event => changeReview(event, true));
    const insertMark = (start, end = '') => {
      const mark = `[v#${jobId} ${start}s${end ? `-${end}s` : ''}] `;
      if (note.value.length + mark.length > note.maxLength) {
        shotToast('审核意见空间不足，请缩短后再插入时间标记');
        return false;
      }
      note.setRangeText(mark, 0, 0, 'end');
      saveDraft();
      note.focus();
      return true;
    };
    root.querySelector('#sw-note-time')?.addEventListener('click', () => {
      insertMark(reviewVideo.currentTime.toFixed(2));
    });
    const rangeStatus = root.querySelector('#sw-note-range-status');
    bindRangeMark(root.querySelector('#sw-note-range'), rangeStatus, reviewVideo, (start, end) => {
      if (!insertMark(start, end)) return false;
      markedRange = { start: Number(start), end: Number(end) };
      return true;
    });
    // 只刷新清单，播放位置、未提交意见和正在标记的区间都属于当前版本。
    const checks = reviewHost?.querySelector('#sw-checks');
    let saving = false;
    checks?.addEventListener('click', async (event) => {
      const btn = event.target.closest('[data-check], #sw-check-retry');
      if (!btn || saving || !current()) return;
      const { check, state } = btn.dataset;
      let next;
      saving = true;
      checks.setAttribute('aria-busy', 'true');
      const ok = await run('更新清单', async () => {
        next = await reviewChecklist(reviewTarget, signal, check, state);
      }, { btn });
      saving = false;
      checks.removeAttribute('aria-busy');
      if (!ok || !current()) return;
      const focus = document.activeElement === btn || document.activeElement === document.body;
      const expanded = checks.querySelector('details')?.open;
      checks.innerHTML = checklistHtml(next, { compact: true });
      if (expanded) checks.querySelector('details').open = true;
      reviewHost.querySelector('[data-jsign=approved]').disabled = !next.can_approve;
      if (focus) [...checks.querySelectorAll('[data-check]')]
        .find((b) => b.dataset.check === check && b.dataset.state === state)?.focus({ preventScroll: true });
    });
    reviewHost?.querySelectorAll('[data-jsign]').forEach((b) => b.addEventListener('click', async () => {
      if (saving || !current()) return;
      saving = true;
      reviewHost.inert = true;
      const ok = await run('签字', () => api.jobReviewSign(jobId, {
        base_version: reviewTarget.artifact_version,
        anchor: reviewTarget.anchor, decision: b.dataset.jsign, note: note?.value.trim() || '',
      }), { btn: b });
      reviewHost.inert = false;
      saving = false;
      if (ok) draft.write(null);
      if (ok && current()) {
        setShotEntry({ ...getShotEntry(), shotId: currentShotData.shot_id, focus: 'review', jobId });
        renderView('shot');
      }
    }));
    root.querySelector('#sw-rework')?.addEventListener('click', async (event) => {
      const btn = event.currentTarget;
      const shotId = currentShotData.shot_id;
      let prefill;
      const ok = await run('打开返工草稿', async () => {
        prefill = await reworkPrefill(projectId, episodeId, shotId, jobId);
      }, { btn });
      if (!ok || !current()) return;
      go({ module: 'generate', jobPrefill: prefill });
    });
    root.querySelectorAll('[data-goto]').forEach((b) => b.addEventListener('click', () => {
      let entry;
      try { entry = JSON.parse(b.dataset.goto); } catch { return; }
      go(entry);
    }));
    root.querySelectorAll('[data-asset]').forEach((b) => b.addEventListener('click', () => {
      go({ module: 'assets', sub: 0, asset_id: Number(b.dataset.asset) });
    }));
    root.querySelector('#sw-back')?.addEventListener('click', () => {
      if (root.querySelector('#sw-next-task')) { go({ module: 'production', param: 'tasks' }); return; }
      const returnContext = getShotEntry()?.reviewReturn;
      if (returnContext?.origin === 'issue') go({ module: 'review', sub: 1, episode_id: returnContext.episodeId,
        job_id: returnContext.jobId, reviewReturn: returnContext });
      else if (returnContext?.origin === 'composition') go({ module: 'composition', sub: 0,
        param: returnContext.compositionId, reviewReturn: returnContext });
      else if (returnContext) go({ module: 'review', sub: 1, job_id: returnContext.compositionJobId,
        reviewReturn: returnContext });
      else go({ module: 'writing', sub: 2 });
    });
    bindShotWorkflow(root, currentShotData, { signal, go, current });
    const readMotion = bindMotion(root, currentShotData, signal);
    root.querySelector('#sw-apply-plan')?.addEventListener('click', async event => {
      const shotId = currentShotData.shot_id, plan = readMotion();
      if (!plan?.ready) return;
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const check = await api.precheckShot(shotId, plan.route);
        if (!current()) return;
        if (check.status === '阻塞') {
          shotToast(check.items.filter(i => i.level === '阻塞').map(i => i.text).join(' · '));
          return;
        }
        const { params, prompt } = plan;
        if (plan.workflow === 'ltx-av') params.workflow_json = JSON.stringify(await api.comfyuiLtxWorkflow());
        if (!current()) return;
        go({ module: 'generate', jobPrefill: { projectId, episodeId, shotId: Number(shotId),
          capability: 'video', sceneKey: 'shot_video', requireReferenceImage: true,
          requireLastFrame: Boolean(params.last_frame_image), prompt, params,
          template: { ...plan.route, params } } });
      } catch (err) {
        if (current()) shotToast('无法预填推荐方案，' + err.message, 'err');
      } finally {
        if (current()) button.disabled = false;
      }
    });
    root.querySelector('#sw-generate')?.addEventListener('click', async () => {
      const shotId = currentShotData.shot_id;
      // 提交前先跑一次统一预检：阻塞就不把人送去生成中心，
      // 因为那边同样会拦——让人白跑一趟比在这里多说一句贵得多。
      let check;
      try { check = await api.precheckShot(shotId); } catch (err) {
        if (!current()) return;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '预检没跑成：' + (err.message || '未知错误'), kind: 'err' } }));
        return;
      }
      if (!current()) return;
      if (check.status === '阻塞') {
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `预检阻塞 ${check.blocking} 项：` + check.items
            .filter((i) => i.level === '阻塞').map((i) => i.text).join('；'),
            kind: 'warn' } }));
        return;
      }
      const { first_frame_image: firstFrameVal, last_frame_image: lastFrameVal, prompt } = currentShotData.setting;
      const prefillParams = {};
      if (firstFrameVal) prefillParams.image = firstFrameVal;
      if (lastFrameVal) prefillParams.last_frame_image = lastFrameVal;
      go({ module: 'generate', jobPrefill: { projectId, episodeId,
        shotId: Number(shotId), capability: 'video',
        // 同一镜的生成入口，场景键与分镜页那一处一致（`shot_video`）。
        sceneKey: 'shot_video',
        requireReferenceImage: Boolean(firstFrameVal || lastFrameVal),
        requireLastFrame: Boolean(lastFrameVal),
        prompt,
        params: Object.keys(prefillParams).length ? prefillParams : undefined } });
    });
    const editBtn = root.querySelector('#sw-edit');
    root.querySelectorAll('[data-add-frame]').forEach((b) => b.addEventListener('click', () => {
      editBtn?.click();
      requestAnimationFrame(() => page.querySelector(`#sw-${b.dataset.addFrame}-frame`)?.focus());
    }));
    root.querySelector('[data-open-refs]')?.addEventListener('click', () => root.querySelector('#sw-edit-refs')?.click());
    bindPromptCopy(root);
    const modal = root.querySelector('#sw-modal');
    if (modal) {
      const closeSettings = () => { if (!modal.querySelector('[aria-busy="true"]')) modal.hidden = true; };
      modal.querySelector('[data-close]').addEventListener('click', closeSettings);
      bindModalDismiss(modal, closeSettings);
    }
    editBtn?.addEventListener('click', () => {
      if (!modal) return;
      for (const input of modal.querySelectorAll('input, textarea')) input.value = input.defaultValue;
      modal.querySelector('#sw-transition').value = currentShotData.setting.transition;
      modal.querySelector('#sw-error').textContent = '';
      modal.hidden = false;
    });
    const saveShotFields = async (errEl, fields, btn, closeModal = false) => {
      const d = currentShotData;
      const original = { id: d.shot_id, ...d.setting,
        asset_ids: d.refs.assets.map((a) => a.id), variant_ids: d.refs.variants.map((v) => v.id) };
      if (fields.summary === '') {
        errEl.textContent = '内容摘要不能为空。';
        return false;
      }
      const { trim_in_ms: start, trim_out_ms: end } = { ...d.setting, ...fields };
      if (end > 0 && end <= start) {
        errEl.textContent = '出点必须大于入点（或填 0 表示保留到片尾）。';
        return false;
      }
      const ok = await saveShotForm(original, fields, btn, errEl,
        () => page.isConnected && Number(getParam('shot')) === d.shot_id);
      if (ok) {
        if ('trim_in_ms' in fields) shotDraft(store.user?.id, d).write(null);
        if (closeModal) root.querySelector('#sw-modal').hidden = true;
        window.dispatchEvent(new CustomEvent('app:refresh'));
      }
      return ok;
    };

    root.querySelector('#sw-merge-spec')?.addEventListener('click', () => {
      const promptEl = root.querySelector('#sw-prompt');
      if (!promptEl) return;
      promptEl.value = mergeShotSpecsToPrompt(promptEl.value, {
        shot_size: root.querySelector('#sw-size')?.value || '',
        camera_move: root.querySelector('#sw-move')?.value || '',
        style: root.querySelector('#sw-style')?.value || '',
      });
      promptEl.focus();
    });

    const refsModal = root.querySelector('#sw-refs-modal');
    if (refsModal) {
      let refEdit = null;
      const closeRefs = () => {
        if (refsModal.querySelector('[aria-busy="true"]')) return;
        refEdit = null;
        refsModal.hidden = true;
      };

      const paintRefVariants = async () => {
        const box = root.querySelector('#swr-variants');
        if (!box || !refEdit) return;
        const edit = refEdit;
        const req = (edit.variantReq || 0) + 1;
        edit.variantReq = req;
        const selectedAssets = [...edit.selected]
          .map((id) => edit.assets.find((a) => a.id === id))
          .filter(Boolean);
        if (!selectedAssets.length) {
          edit.variantsLoading = false;
          edit.sel.clear();
          box.innerHTML = '';
          return;
        }
        edit.variantsLoading = true;
        for (const a of selectedAssets) {
          if (edit.variants[a.id] === undefined) {
            try {
              edit.variants[a.id] = await api.assetVariants(a.id);
            } catch (e) {
              edit.variants[a.id] = null;
              edit.variantErr[a.id] = e.message || String(e);
            }
          }
        }
        if (refEdit !== edit || edit.variantReq !== req) return;
        edit.variantsLoading = false;
        const all = selectedAssets.flatMap((a) => edit.variants[a.id] || []);
        const loadedIds = new Set(all.map((v) => v.id));
        const allLoaded = selectedAssets.every((a) => Array.isArray(edit.variants[a.id]));
        for (const v of all) edit.variantOwners.set(v.id, v.asset_id);
        for (const id of edit.sel) {
          const owner = edit.variantOwners.get(id);
          if ((owner && !edit.selected.has(owner)) || (allLoaded && !loadedIds.has(id))) edit.sel.delete(id);
        }
        box.innerHTML = selectedAssets.map((a) => {
          const list = edit.variants[a.id];
          if (list === null) {
            return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
              <span class="t-desc">读不到：${escapeHtml(edit.variantErr[a.id] || '未知错误')}</span></div>`;
          }
          if (!list.length) {
            return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
              <span class="t-desc">暂无形态</span></div>`;
          }
          const chips = list.map((v) => `<button type="button" class="chip ${edit.sel.has(v.id) ? 'blue' : 'plain'}"
            data-swr-variant="${v.id}">${escapeHtml(v.name)}</button>`).join('');
          return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
            <div class="pick-row">${chips}</div></div>`;
        }).join('');
        box.querySelectorAll('[data-swr-variant]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const id = Number(btn.dataset.swrVariant);
            if (edit.sel.has(id)) edit.sel.delete(id);
            else edit.sel.add(id);
            void paintRefVariants();
          });
        });
      };

      const paintRefAssets = () => {
        const box = root.querySelector('#swr-assets');
        if (!box || !refEdit) return;
        const edit = refEdit;
        const q = edit.query.trim().toLowerCase();
        const match = (a) => !q || [a.name, a.kind_label, a.summary, ...(a.aliases || []), ...(a.tags || [])]
          .join(' ').toLowerCase().includes(q);
        const blocks = [];
        Object.entries(ASSET_KIND_LABELS).forEach(([kind, label]) => {
          const list = edit.assets.filter((a) => a.kind === kind && match(a));
          if (!list.length) return;
          const chips = list.map((a) => `<button type="button" class="chip ${edit.selected.has(a.id) ? 'blue' : 'plain'}"
            data-swr-asset="${a.id}">${escapeHtml(a.name)}</button>`).join('');
          blocks.push(`<div class="pick-block"><div class="pick-grp">${label}</div><div class="pick-row">${chips}</div></div>`);
        });
        const picked = [...edit.selected].map((id) => {
          const a = edit.assets.find((x) => x.id === id);
          return `<button type="button" class="chip green" data-swr-unpick="${id}">${escapeHtml(a ? a.name : `#${id}`)} ×</button>`;
        });
        box.innerHTML = `${picked.length ? `<div class="pick-picked"><span class="grp">已选 ${picked.length}</span>${picked.join(' ')}</div>` : ''}
          <div class="pick-list">${blocks.length ? blocks.join('') : '<span class="t-dim">没有匹配的资产。</span>'}</div>`;
        const toggleAsset = (id) => {
          if (edit.selected.has(id)) {
            edit.selected.delete(id);
            for (const [vid, owner] of edit.variantOwners) {
              if (owner === id) edit.sel.delete(vid);
            }
          } else {
            edit.selected.add(id);
          }
          paintRefAssets();
          void paintRefVariants();
        };
        box.querySelectorAll('[data-swr-asset]').forEach((btn) =>
          btn.addEventListener('click', () => toggleAsset(Number(btn.dataset.swrAsset))));
        box.querySelectorAll('[data-swr-unpick]').forEach((btn) =>
          btn.addEventListener('click', () => toggleAsset(Number(btn.dataset.swrUnpick))));
      };

      root.querySelector('#sw-edit-refs')?.addEventListener('click', async () => {
        const r = currentShotData?.refs || { assets: [], variants: [] };
        refEdit = {
          selected: new Set((r.assets || []).map((a) => a.id)),
          sel: new Set((r.variants || []).map((v) => v.id)),
          assets: [],
          variants: {},
          variantErr: {},
          variantOwners: new Map((r.variants || []).map((v) => [v.id, v.asset_id])),
          query: '',
          variantsLoading: false,
        };
        const errEl = root.querySelector('#swr-error');
        if (errEl) errEl.textContent = '';
        const qEl = root.querySelector('#swr-q');
        if (qEl) {
          qEl.value = '';
          qEl.oninput = () => { if (refEdit) { refEdit.query = qEl.value; paintRefAssets(); } };
        }
        const edit = refEdit;
        const save = root.querySelector('#swr-save');
        save.disabled = true;
        root.querySelector('#swr-assets').replaceChildren();
        root.querySelector('#swr-variants').replaceChildren();
        refsModal.hidden = false;
        try {
          const assets = await api.assets(projectId);
          if (refEdit !== edit || !page.isConnected) return;
          edit.assets = assets;
          save.disabled = false;
        } catch (err) {
          if (refEdit === edit && errEl) errEl.textContent = err.message || '读取资产清单失败';
          return;
        }
        paintRefAssets();
        void paintRefVariants();
      });

      root.querySelector('#swr-save')?.addEventListener('click', async (e) => {
        if (!refEdit) return;
        const errEl = root.querySelector('#swr-error');
        if (refEdit.variantsLoading) {
          if (errEl) errEl.textContent = '请等形态读取完成。';
          return;
        }
        const selectedIds = [...refEdit.selected];
        const variantIds = [...refEdit.sel];
        const ok = await saveShotFields(errEl, { asset_ids: selectedIds, variant_ids: variantIds }, e.currentTarget);
        if (ok) closeRefs();
      });
      root.querySelector('#swr-cancel')?.addEventListener('click', closeRefs);
      refsModal.addEventListener('click', (e) => { if (e.target === refsModal) closeRefs(); });
      bindModalDismiss(refsModal, closeRefs);
    }

    root.querySelector('#sw-save')?.addEventListener('click', (e) => saveShotFields(
      root.querySelector('#sw-error'),
      {
        summary: root.querySelector('#sw-summary').value.trim(),
        prompt: root.querySelector('#sw-prompt').value.trim(),
        duration: Number(root.querySelector('#sw-duration').value),
        shot_size: root.querySelector('#sw-size').value.trim(),
        camera_move: root.querySelector('#sw-move').value.trim(),
        aspect: root.querySelector('#sw-aspect').value.trim(),
        style: root.querySelector('#sw-style').value.trim(),
        negative_prompt: root.querySelector('#sw-neg').value.trim(),
        trim_in_ms: Math.max(0, Math.round(Number(root.querySelector('#sw-trim-in')?.value) || 0)),
        trim_out_ms: Math.max(0, Math.round(Number(root.querySelector('#sw-trim-out')?.value) || 0)),
        transition: root.querySelector('#sw-transition')?.value || 'cut',
        first_frame_image: root.querySelector('#sw-first-frame')?.value.trim() || '',
        last_frame_image: root.querySelector('#sw-last-frame')?.value.trim() || '',
      }, e.currentTarget, true,
    ));

    root.querySelectorAll('[data-clear-frame]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const field = btn.dataset.clearFrame;
        if (field !== 'first_frame_image' && field !== 'last_frame_image') return;
        saveShotFields(root.querySelector('#sw-trim-err'), { [field]: '' }, btn);
      });
    });

    bindFrameCapture(root, currentShotData, { stage: stageVideo, review: reviewVideo },
      () => renderView('shot'), shotToast);

    // M2: 双游标粗剪滑轨与暗场播放器实时联动
    const scrubber = root.querySelector('#sw-trim-scrubber');
    if (scrubber) {
      const inRange = root.querySelector('#sw-trim-in-range');
      const outRange = root.querySelector('#sw-trim-out-range');
      const inNum = root.querySelector('#sw-trim-in-num');
      const outNum = root.querySelector('#sw-trim-out-num');
      const winEl = root.querySelector('#sw-trim-win');
      const readout = root.querySelector('#sw-trim-readout');
      const player = stageVideo;
      const playhead = root.querySelector('#sw-trim-playhead');
      const trim = shotDraft(store.user?.id, currentShotData);
      const transition = scrubber.querySelector('#sw-trim-trans');
      const previous = trim.read();
      const saveDraft = () => {
        const saved = currentShotData.setting;
        const changed = Number(inNum.value) !== saved.trim_in_ms || Number(outNum.value) !== saved.trim_out_ms
          || transition.value !== saved.transition;
        trim.write(changed ? [inNum.value, outNum.value, transition.value] : null);
        scrubber.querySelector('#sw-trim-err').textContent = changed ? '粗剪尚未保存' : '';
      };
      if (previous) {
        [inNum.value, outNum.value, transition.value] = previous;
        inRange.value = inNum.value;
        outRange.value = Number(outNum.value) || outRange.max;
        saveDraft();
      }
      scrubber.addEventListener('input', (event) => {
        if (event.target.matches('input, #sw-trim-trans')) saveDraft();
      });
      let totalMs = Math.max(1000, Number(scrubber.dataset.plannedMs) || 5000);

      const paintTrimWindow = () => {
        const tin = Math.max(0, Math.round(Number(inNum?.value) || 0));
        const tout = Math.max(0, Math.round(Number(outNum?.value) || 0));
        const effOut = tout > 0 ? Math.min(tout, totalMs) : totalMs;
        const leftPct = Math.min(100, (tin / totalMs) * 100);
        const rightPct = Math.max(leftPct, Math.min(100, (effOut / totalMs) * 100));
        if (winEl) {
          winEl.style.left = `${leftPct.toFixed(2)}%`;
          winEl.style.width = `${Math.max(1, rightPct - leftPct).toFixed(2)}%`;
        }
        const netMs = Math.max(0, effOut - tin);
        if (readout) {
          readout.textContent = `入点 ${fmtMsSec(tin)} · 出点 ${tout > 0 ? fmtMsSec(tout) : '至片尾'} · 净长 ${fmtMsSec(netMs)}`;
        }
      };

      const syncRangesMax = (ms) => {
        totalMs = Math.max(100, Math.round(ms));
        if (inRange) inRange.max = String(totalMs);
        if (outRange) outRange.max = String(totalMs);
        if (outRange && Number(outNum?.value || 0) === 0) outRange.value = String(totalMs);
        paintTrimWindow();
      };

      inRange?.addEventListener('input', () => {
        const val = boundedTrim('in', Number(inRange.value), 0, Number(outNum.value), totalMs);
        inRange.value = val;
        if (inNum) inNum.value = String(val);
        paintTrimWindow();
      });
      outRange?.addEventListener('input', () => {
        const val = boundedTrim('out', Number(outRange.value), Number(inNum.value), 0, totalMs) || totalMs;
        outRange.value = val;
        if (outNum) outNum.value = val >= totalMs ? '0' : String(val);
        paintTrimWindow();
      });
      inNum?.addEventListener('input', () => {
        if (inRange) inRange.value = String(Math.min(totalMs, Math.max(0, Number(inNum.value) || 0)));
        paintTrimWindow();
      });
      outNum?.addEventListener('input', () => {
        const val = Math.max(0, Number(outNum.value) || 0);
        if (outRange) outRange.value = String(val === 0 ? totalMs : Math.min(totalMs, val));
        paintTrimWindow();
      });
      paintTrimWindow();

      if (player) {
        const loaded = () => {
          if (Number.isFinite(player.duration) && player.duration > 0) syncRangesMax(player.duration * 1000);
        };
        player.addEventListener('loadedmetadata', loaded);
        loaded();
        player.addEventListener('timeupdate', () => {
          const curMs = (player.currentTime || 0) * 1000;
          if (playhead && totalMs > 0) {
            playhead.hidden = false;
            playhead.style.left = `${Math.min(100, Math.max(0, (curMs / totalMs) * 100)).toFixed(2)}%`;
          }
        });
        root.querySelector('#sw-trim-play')?.addEventListener('click', () => {
          const tin = Math.max(0, Number(inNum?.value) || 0) / 1000;
          const tout = Math.max(0, Number(outNum?.value) || 0) / 1000;
          playSegment(player, tin, tout > tin ? tout : null);
        });
      }

      root.querySelector('#sw-trim-save')?.addEventListener('click', (e) => saveShotFields(
        root.querySelector('#sw-trim-err'),
        {
          trim_in_ms: Math.max(0, Math.round(Number(inNum?.value) || 0)),
          trim_out_ms: Math.max(0, Math.round(Number(outNum?.value) || 0)),
          transition: root.querySelector('#sw-trim-trans')?.value || 'cut',
        }, e.currentTarget,
      ));
    }

    const autoCompare = getShotEntry()?.focus;
    if (autoCompare === 'compare' || autoCompare === 'cut')
      setShotEntry({ ...getShotEntry(), focus: autoCompare === 'cut' ? '' : 'review' });
    if (currentShotData) bindComparison(page, currentShotData, reviewTarget, signal, autoCompare);
  },
};
