/** 成片中心、审核和制作待办共享同一版报告。打开只读，扫描、复核、创建问题各自显式触发。 */
import { mountSamples } from './visual-samples.js';
import { mountVisual, visualSummary } from './visual-quality.js';
import { api } from './api.js';
import { store } from './store.js';
import { gotoEntry } from './goto.js';
import { seekMedia } from './media-playback.js';
import { bindModalDismiss, escapeHtml as esc, showStatus, fmtBytes } from './util.js';

const states = { pass: ['green', '正常'], warning: ['amber', '提示'], error: ['red', '异常'], skipped: ['gray', '跳过'] };
const time = ms => `${Math.floor(ms / 60000)}:${(ms % 60000 / 1000).toFixed(3).padStart(6, '0')}`;

function summary(r) {
  const m = r.metrics;
  const title = r.errors ? '请修复后重检' : r.confirmed_at ? '提示已复核' : r.warnings ? '需要人工复核'
    : r.visual?.unclear ? '部分画面需人工核对' : '已检查项未发现异常';
  const sound = m.av_end_ms == null ? '' :
    ` · 音频 ${(m.audio_duration_ms / 1000).toFixed(3)} 秒 · 音轨起点 ${m.av_start_ms} ms，终点 ${m.av_end_ms} ms`;
  return `<div class="dq-result"><div><strong>${title}</strong>
    <span class="hint">${esc(r.checked_at)} · ${r.errors} 项异常 · ${r.warnings} 项提示</span></div>
    <button class="btn sm" data-dq-download>下载报告</button></div>
    <div class="dq-grid">${r.sections.map(s => {
      const [color, title] = states[s.status];
      return `<div data-dq-section="${esc(s.key)}"><b>${esc(s.label)}</b><span class="chip ${color}">${title}</span>
        <div class="hint">${esc(s.summary)}</div></div>`;
    }).join('')}</div>
    ${m.decoded ? `<div class="hint dq-data">${fmtBytes(m.bytes)} · ${esc(m.video_codec)} ·
      ${Number(m.fps?.toFixed(3)) || '—'} fps${sound}</div>` : ''}`;
}

function resultHtml(data, issues, mark, focus) {
  const r = data.report;
  if (!r) return `<div class="dq-intro"><strong>本版尚未检查</strong>
    <p>核对成片和冻结素材，逐帧检查黑场、静帧，分析声音和音画时长，检查字幕时间、排版及相邻镜头的资产形态。</p>
    <p>在本机解码，不发起模型作业。长片检查可能需要几分钟。</p></div>`;
  const confirm = store.can('review:sign') && r.warnings && !r.errors && !r.truncated && !r.confirmed_at && !r.visual_restricted;
  return summary(r) + visualSummary(r) + (r.confirmed_at ? `<div class="dq-note">${esc(r.confirmed_at)} 复核 · ${esc(r.reason || '已记录')}</div>` : '')
    + (r.truncated ? '<p role="alert">仅显示前 200 项。请先修复并重检，当前无法整份确认。</p>' : '')
    + r.findings.map((f, i) => {
      const timed = Number.isFinite(f.start_ms) && r.metrics.decoded;
      const visual = timed && ['picture', 'cuts', 'subtitles', 'visual'].includes(f.section);
      return `<div class="dq-row" data-dq-code="${esc(f.code)}" ${focus === i ? 'data-dq-target' : ''}>
        <div><b>${esc(f.title)}</b>
          ${f.severity === 'error' ? '<span class="chip red">异常</span>' : '<span class="chip amber">提示</span>'}
          <div class="hint">${timed ? `${time(f.start_ms)} – ${time(f.end_ms)} · ` : ''}
          ${f.shots.length ? `第 ${f.shots.join('、')} 镜 · ` : ''}${esc(f.detail)}</div></div>
        <div class="dq-tools">
          ${f.pair && !r.visual_restricted ? `<button class="btn sm" data-vq-open="${esc(f.pair)}">查看证据</button>` : ''}
          ${timed ? `<button class="btn sm" data-dq-seek="${i}">定位画面</button>` : ''}
          ${visual && mark ? `<button class="btn sm" data-dq-mark="${i}">${issues ? '标记问题' : '去审核标记'}</button>` : ''}
        </div></div>`;
    }).join('') + (confirm ? `<div class="dq-confirm">
      <label>已逐项看过，确认本版所有提示可接受
        <input class="ctl" maxlength="300" placeholder="填写复核理由，例如片尾有意留黑" data-dq-reason></label>
      <button class="btn sm" data-dq-confirm>确认提示</button></div>` : '');
}

function download(data) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `交付质检-${data.composition_id}-v${data.version}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function qualityLink(id, report) {
  const label = !report ? '交付质检' : report.errors ? `质检 · ${report.errors} 异常`
    : report.confirmed_at ? '质检已复核' : report.warnings ? `质检 · ${report.warnings} 提示` : '质检报告';
  const title = report ? `上次检查 ${report.checked_at}，打开时重新核对成片文件` : '查看本版交付质量';
  return `<button class="btn sm" data-quality-cut="${id}" title="${esc(title)}">${label}</button>`;
}

export function bindDeliveryQuality(host, comp, { player, issues, signal, resume, review, onQuality } = {}) {
  const open = host.querySelector('[data-quality-open]');
  if (!open) return;
  const canRun = store.can('job:submit') || store.can('review:sign');
  const mark = store.pilotEnabled('review_issues') && store.can('review:read')
    && store.can('review:sign') && review?.can_sign !== false;
  const modal = document.createElement('div');
  modal.className = 'modal dq-dialog ui-panel';
  modal.hidden = true;
  modal.setAttribute('aria-labelledby', 'dq-title');
  modal.innerHTML = `<div class="modal-box wide">
    <div class="modal-head neutral"><div><strong id="dq-title">交付质量检查</strong>
      <div class="hint">第 ${comp.episode_seq} 集 · ${comp.params?.mode === 'animatic' ? '动态故事板' : '成片'} v${comp.version}
      · 作业 #${comp.job_id} · SHA-256 ${esc(comp.sha256?.slice(0, 12) || '—')}</div></div>
      <button type="button" class="btn sm" data-dq-close>关闭</button></div>
    <div class="modal-body"></div>
    <div class="modal-actions"><div role="status" class="hint"></div>
      <button class="btn sm" data-vq-back hidden>返回报告</button>
      <div class="dq-tools">
      ${store.can('asset:read') ? '<button class="btn sm" data-vs-open>样本库与评估</button>' : ''}
      ${host.querySelector('[data-continuity]') ? '<button class="btn sm" data-dq-cuts>跨镜对照</button>' : ''}
      ${canRun ? '<button class="btn primary sm" data-dq-run>开始检查</button>' : ''}</div>
    </div></div>`;
  host.append(modal);
  const q = s => modal.querySelector(s);
  const body = q('.modal-body'), status = q('[role=status]'), run = q('[data-dq-run]');
  const active = () => !signal?.aborted && modal.isConnected && store.currentId === comp.project_id;
  let current, pending, visual, marking, closed = true;
  function leaveVisual() {
    visual?.abort();
    visual = null;
    q('[data-vq-back]').hidden = true;
    q('.modal-actions .dq-tools').hidden = false;
  }
  function accept(data) {
    if (data.composition_id !== comp.id || data.project_id !== comp.project_id ||
        data.episode_id !== comp.episode_id || data.job_id !== comp.job_id || data.sha256 !== comp.sha256) {
      throw new Error('版本不符，请刷新成片后再试。');
    }
    current = data;
    onQuality?.(data.report);
  }
  function inspect(initial, library = false) {
    if (pending || (!library && !current?.report) || visual) return;
    visual = new AbortController();
    q('[data-vq-back]').hidden = false;
    q('.modal-actions .dq-tools').hidden = true;
    if (library) {
      showStatus(status, '移除样本只影响样本库，原始质检报告保持不变。');
      body.innerHTML = '<section class="vs-library"></section>';
      body.scrollTop = 0;
      mountSamples(body.firstChild, comp.project_id, visual.signal);
      return;
    }
    showStatus(status, '点击任一画面可回看成片。返回报告会停止后续组，当前组仍可能完成。');
    body.innerHTML = '<section class="vq-panel"></section>';
    body.scrollTop = 0;
    mountVisual(body.firstChild, comp, { signal: visual.signal, data: current, canRun, mark,
      update: accept, initial, seek: ms => locate(null, false, ms) });
  }
  function close() {
    closed = true;
    marking = null;
    leaveVisual();
    modal.hidden = true;
    pending?.abort();
    pending = null;
  }
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', () => { close(); modal.remove(); }, { once: true });

  async function load(action, context) {
    if (!active() || pending) return;
    const reason = q('[data-dq-reason]')?.value.trim();
    if (action === 'confirm' && !reason) {
      showStatus(status, '请先填写本版提示可接受的理由。', 'warn');
      q('[data-dq-reason]').focus();
      return;
    }
    const request = pending = new AbortController();
    const token = current?.report?.token;
    current = null;
    showStatus(status, action === 'run' ? '正在本机逐帧检查，关闭后后台仍可完成。' :
      action === 'confirm' ? '正在核对文件和提示…' : '正在读取本版报告…');
    body.innerHTML = '';
    if (run) run.disabled = true;
    try {
      const data = await (action === 'run' ? api.checkDelivery(comp.id, request.signal)
        : action === 'confirm' ? api.confirmQuality(comp.id, { token, reason }, request.signal)
        : api.deliveryQuality(comp.id, request.signal));
      if (pending !== request || !active()) return;
      accept(data);
      const focus = context?.token === data.report?.token ? context?.index : null;
      body.innerHTML = resultHtml(data, issues, mark, focus);
      body.scrollTop = 0;
      if (run) run.textContent = data.report ? '重新检查' : '开始检查';
      showStatus(status, '复核不替代签字。口型、动作衔接和字幕安全区请看片确认。');
      if (data.report?.confirmed_at) status.textContent += ' 重检会替换本次复核。';
      const target = q('[data-dq-target]');
      if (target) target.scrollIntoView({ block: 'nearest' });
    } catch (err) {
      if (pending !== request || !active()) return;
      showStatus(status, '未能取得最新结论，可重读报告或重新检查。', 'bad');
      body.innerHTML = `<p role="alert">${esc(err.message)}</p><button class="btn sm" data-dq-reload>重读报告</button>`;
    } finally {
      if (pending === request) {
        pending = null;
        if (run) run.disabled = false;
      }
    }
  }

  function locate(index, draft, ms) {
    const f = index == null ? { start_ms: ms } : current?.report?.findings[index];
    if (!f || !Number.isFinite(f.start_ms)) return;
    if (issues?.hasDraft()) {
      showStatus(status, '请先保存或取消正在编辑的画面问题。', 'warn');
      return;
    }
    if (draft && !issues) {
      if (gotoEntry({ module: 'review', sub: 1, project_id: comp.project_id, episode_id: comp.episode_id,
        job_id: comp.job_id, reviewReturn: { origin: 'quality', projectId: comp.project_id,
          compositionId: comp.id, token: current.report.token, index } })) close();
      return;
    }
    if (!player?.isConnected || player.readyState < 1 || !comp.artifact_url ||
        player.src !== new URL(comp.artifact_url, location.href).href) {
      showStatus(status, '本版视频尚未就绪，请核对预览版本后重试。', 'warn');
      return;
    }
    const startMs = Math.min(f.start_ms, Math.max(0, Math.floor(player.duration * 1000) - 100));
    if (draft) {
      const note = f.pair ? `视觉质检 · 第 ${f.shots.join('、')} 镜 · ${f.title} · ${f.detail} `
        : `交付质检 · ${f.title} · ${f.detail} `;
      if (!issues.openAt({ startMs, endMs: f.end_ms, note })) {
        showStatus(status, '暂时无法标记，请核对权限、版本和画面加载状态。', 'bad');
        return;
      }
    } else {
      player.pause();
      seekMedia(player, startMs / 1000, signal);
    }
    close();
    (draft ? host.querySelector('.ri-layer') : player)?.scrollIntoView({ block: 'center' });
  }

  async function startDraft(button) {
    // 审核视频和问题列表并行加载。仅保留当前报告内最后一次有效点击。
    if (issues?.ready) {
      const source = current;
      marking = button;
      showStatus(status, '正在核对画面问题和审核版本…');
      await issues.ready;
      if (!active() || closed || marking !== button || current !== source || !modal.contains(button)) return;
      marking = null;
    }
    locate(+button.dataset.dqMark, true);
  }

  modal.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (!b || closed || !active()) return;
    if (b.hasAttribute('data-dq-close')) close();
    else if (b.hasAttribute('data-vs-open')) inspect(null, true);
    else if (b.hasAttribute('data-vq-open')) inspect(b.dataset.vqOpen);
    else if (b.hasAttribute('data-vq-back')) { leaveVisual(); load('read'); }
    else if (b === run) load('run');
    else if (b.hasAttribute('data-dq-reload')) load('read');
    else if (b.hasAttribute('data-dq-confirm')) load('confirm');
    else if (b.hasAttribute('data-dq-download') && current) download(current);
    else if (b.hasAttribute('data-dq-cuts')) {
      close();
      host.querySelector('[data-continuity]')?.click();
    } else if (b.dataset.dqSeek != null) locate(+b.dataset.dqSeek, false);
    else if (b.dataset.dqMark != null) startDraft(b);
  });
  function show(context) {
    if (!active()) return;
    closed = false;
    player?.pause();
    modal.hidden = false;
    load('read', context);
  }
  open.addEventListener('click', () => show());
  if (resume?.origin === 'quality' && resume.compositionId === comp.id && resume.projectId === comp.project_id) {
    show(resume);
  }
}
