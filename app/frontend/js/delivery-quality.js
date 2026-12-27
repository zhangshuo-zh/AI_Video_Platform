/** 成片中心、审核和制作待办共享同一版报告。打开只读，扫描、复核、创建问题各自显式触发。 */
import { mountSamples } from './visual-samples.js';
import { mountVisual, visualSummary } from './visual-quality.js';
import { api } from './api.js';
import { store } from './store.js';
import { gotoEntry } from './goto.js';
import { seekMedia } from './media-playback.js';
import { bindModalDismiss, escapeHtml as esc, showStatus, fmtBytes } from './util.js';

const states = { pass: ['green', '正常'], warning: ['amber', '提示'], error: ['red', '异常'], skipped: ['gray', '跳过'] };
const sectionNames = { integrity:'文件', picture:'画面', sound:'声音', timing:'时长', subtitles:'字幕', cuts:'衔接', visual:'视觉' };
const drift = value => !Number.isFinite(value) ? '未测' : value===0 ? '对齐' : (value>0?'晚 ':'早 ') + Math.abs(value)+' ms';

// 使用交付接口已经核验过的快照，不额外查报告。音轨边界不代表对白口型。
export function inspectionSummary(desk) {
  const r = desk.quality;
  if (!r || !desk.proof) return '';
  const m = r.metrics || {};
  const result = [
    Number.isFinite(m.decoded_frames) ? `解码 ${m.decoded_frames} 帧` : '未取得解码帧数',
    ...(Number.isFinite(m.av_start_ms) || Number.isFinite(m.av_end_ms)
      ? [`声音起点${drift(m.av_start_ms)}`, `终点${drift(m.av_end_ms)}`]
      : [desk.sound ? '音轨边界未测' : '无音轨']),
    ...(Number.isFinite(m.max_db) ? [`峰值 ${m.max_db.toFixed(1)} dBFS`] : []),
  ];
  const warnings = Object.entries(r.sections || {}).filter(([,s]) => s==='error' || s==='warning');
  return `<div class="dq-strip" aria-label="本版质检数据">
    ${result.map(text=>`<span>${esc(text)}</span>`).join('')}
    ${warnings.map(([key,state])=>`<span class="dq-${state}">${esc(sectionNames[key]||key)}${states[state][1]}${state==='warning' && r.confirmed_at?'已复核':''}</span>`).join('')}
  </div>`;
}
const time = ms => `${Math.floor(ms / 60000)}:${(ms % 60000 / 1000).toFixed(3).padStart(6, '0')}`;

function summary(r, confirm) {
  const m = r.metrics;
  const title = r.truncated ? '报告已截断，修复后重检' : r.errors ? '请修复后重检' : r.confirmed_at ? '提示已复核' : r.warnings ? '需要人工复核'
    : r.visual?.unclear ? '部分画面需人工核对' : '已检查项未发现异常';
  const sound = m.av_end_ms == null ? '' :
    ` · 音频 ${(m.audio_duration_ms / 1000).toFixed(3)} 秒 · 音轨起点 ${m.av_start_ms} ms，终点 ${m.av_end_ms} ms`;
  return `<div class="dq-result"><div><strong>${title}</strong>
    <span class="hint">${esc(r.checked_at)} · ${r.errors} 项异常 · ${r.warnings} 项提示</span></div>
    <div class="dq-tools">
      ${r.findings.length ? '<button type="button" class="btn sm" data-dq-jump>查看问题</button>' : ''}
      ${confirm ? '<button type="button" class="btn sm" data-dq-write>填写复核</button>' : ''}
      <button class="btn sm" data-dq-download>下载报告</button>
    </div></div>
    <div class="dq-grid">${r.sections.map(s => {
      const [color, title] = states[s.status] || states.skipped;
      return `<div data-dq-section="${esc(s.key)}"><div class="dq-category"><b>${esc(s.label)}</b><span class="chip ${color}">${title}</span></div>
        <div class="hint">${esc(s.summary)}</div></div>`;
    }).join('')}</div>
    ${m.decoded ? `<div class="hint dq-data">${fmtBytes(m.bytes)} · ${esc(m.video_codec)} · ${m.decoded_frames || '—'} 帧 ·
      ${Number(m.fps?.toFixed(3)) || '—'} fps${sound}</div>` : ''}`;
}

function resultHtml(data, issues, mark, focus) {
  const r = data.report;
  if (!r) return `<div class="dq-intro"><strong>本版尚未检查</strong>
    <p>核对成片和冻结素材，逐帧检查黑场、静帧，分析声音和音画时长，检查字幕时间、排版及相邻镜头的资产形态。</p>
    <p>在本机解码，不发起模型作业。长片检查可能需要几分钟。</p></div>`;
  const confirm = store.can('review:sign') && r.warnings && !r.errors && !r.truncated && !r.confirmed_at && !r.visual_restricted;
  return summary(r, confirm) + visualSummary(r) + (r.confirmed_at ? `<div class="dq-note">${esc(r.confirmed_at)} 复核 · ${esc(r.reason || '已记录')}</div>` : '')
    + (r.truncated ? '<p role="alert">仅显示前 200 项。请先修复并重检，当前无法整份确认。</p>' : '')
    + (r.findings.length ? `<div class="dq-find">
      <div class="dq-tools" role="group" aria-label="显示等级">
        <button type="button" class="btn sm" data-dq-filter="" aria-pressed="true">全部</button>
        <button type="button" class="btn sm" data-dq-filter="error" aria-pressed="false">异常 ${r.errors}</button>
        <button type="button" class="btn sm" data-dq-filter="warning" aria-pressed="false">提示 ${r.warnings}</button>
      </div>
      <input type="search" class="ctl" data-dq-search placeholder="黑场、第 4 镜或说明" aria-label="查找质检项">
      <output data-dq-total></output>
      <button type="button" class="btn sm ghost" data-dq-reset>重置</button>
    </div>` : '')
    + r.findings.map((f, i) => {
      const timed = Number.isFinite(f.start_ms) && r.metrics.decoded;
      const visual = timed && ['picture', 'cuts', 'subtitles', 'visual'].includes(f.section);
      return `<div class="dq-row" data-dq-index="${i}" data-dq-code="${esc(f.code)}" ${focus === i ? 'data-dq-target' : ''}>
        <div><span class="dq-index">${String(i+1).padStart(2, '0')}</span><b>${esc(f.title)}</b>
          ${f.severity === 'error' ? '<span class="chip red">异常</span>' : '<span class="chip amber">提示</span>'}
          <div class="hint">${timed ? `${time(f.start_ms)}${Number.isFinite(f.end_ms) ? ` – ${time(f.end_ms)}` : ''} · ` : ''}
          ${f.shots.length ? `第 ${esc(f.shots.join('、'))} 镜 · ` : ''}${esc(f.detail)}</div></div>
        <div class="dq-tools">
          ${f.pair && !r.visual_restricted ? `<button class="btn sm" data-vq-open="${esc(f.pair)}">查看证据</button>` : ''}
          ${timed ? `<button class="btn sm" data-dq-seek="${i}">定位画面</button>` : ''}
          ${visual && mark ? `<button class="btn sm" data-dq-mark="${i}">${issues ? '标记问题' : '去审核标记'}</button>` : ''}
        </div></div>`;
    }).join('') + (r.findings.length ? '<p class="dq-no-match" data-dq-empty hidden>没有匹配项，试试其他关键词或重置筛选。</p>' : '')
    + (confirm ? `<p class="hint" data-dq-partial hidden>当前筛选隐藏了部分提示。请重置筛选，核对全部提示后再确认。</p><div class="dq-confirm">
      <label>已逐项看过，确认本版全部 ${r.warnings} 项提示可接受
        <input class="ctl" maxlength="300" placeholder="填写复核理由，例如片尾有意留黑" data-dq-reason></label>
      <button class="btn sm" data-dq-confirm>确认提示</button></div>` : '');
}

// 筛选只控制可见性，始终沿用报告原始的疑点编号与问题区间。
function filterReport(body, report) {
  const q = s => body.querySelector(s);
  const search = q('[data-dq-search]');
  if (!search) return;
  const rows = [...body.querySelectorAll('[data-dq-index]')];
  const buttons = body.querySelectorAll('[data-dq-filter]');
  const clean = value => value.toLowerCase().replaceAll(' ', '');
  const texts = report.findings.map(f => clean([f.title,f.detail,sectionNames[f.section] || f.section].join(' ')));
  const confirm = q('.dq-confirm');
  let severity = '';
  function apply() {
    const text = clean(search.value.trim());
    const seq = /^(?:第)?(\d+)(?:镜)?$/.exec(text);
    let count = 0;
    report.findings.forEach((f,i) => {
      const hit = seq ? f.shots.includes(Number(seq[1])) : texts[i].includes(text);
      rows[i].hidden = !hit || (!!severity && severity!==f.severity);
      if (!rows[i].hidden) count++;
    });
    buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.dqFilter===severity)));
    q('[data-dq-total]').textContent = `${count} / ${rows.length} 项`;
    q('[data-dq-empty]').hidden = count>0;
    if (confirm) {
      confirm.hidden = count!==rows.length;
      q('[data-dq-partial]').hidden = !confirm.hidden;
    }
  }
  function reset() {
    search.value = severity = '';
    apply();
  }
  buttons.forEach(b=>{ b.onclick=()=>{ severity=b.dataset.dqFilter; apply(); }; });
  search.oninput=apply;
  q('[data-dq-reset]').onclick=()=>{ reset();search.focus(); };
  q('[data-dq-jump]').onclick=()=>{ search.focus({preventScroll:true});q('.dq-find').scrollIntoView({block:'start'}); };
  if (confirm) q('[data-dq-write]').onclick=()=>{
    reset();
    q('[data-dq-reason]').focus({preventScroll:true});
    confirm.scrollIntoView({block:'center'});
  };
  apply();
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
  const owner = store.user;
  const active = () => !signal?.aborted && modal.isConnected && store.user===owner &&
    store.can('job:read') && store.currentId === comp.project_id;
  let current, pending, visual, marking, saved, closed = true;
  function cancelMark() {
    if (!marking) return;
    marking.abort();
    marking = null;
    showStatus(status, '可从本版提示再次选择标记问题。');
  }
  // 只在本次页面挂载期间保留。报告令牌变化时，理由和定位都不能带给新报告。
  function remember(index) {
    const token = current?.report?.token;
    if (!token || !active()) return;
    if (saved?.token!==token) saved={token};
    const field=q('[data-dq-reason]');
    if (field) saved.reason=field.value;
    if (index!=null) saved.index=index;
  }
  function leaveVisual() {
    visual?.abort();
    visual = null;
    q('[data-vq-back]').hidden = true;
    q('.modal-actions .dq-tools').hidden = false;
  }
  function accept(data) {
    if (data.composition_id !== comp.id || data.project_id !== comp.project_id ||
        data.episode_id !== comp.episode_id || data.job_id !== comp.job_id ||
        data.version !== comp.version || !comp.sha256 || data.sha256 !== comp.sha256) {
      throw new Error('版本不符，请刷新成片后再试。');
    }
    current = data;
    onQuality?.(data.report);
  }
  function inspect(initial, library = false) {
    if (pending || (!library && !current?.report) || visual) return;
    cancelMark();
    remember();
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
    body.innerHTML = '<section class="vq-panel" data-fluid-picks></section>';
    body.scrollTop = 0;
    mountVisual(body.firstChild, comp, { signal: visual.signal, data: current, canRun, mark,
      update: accept, initial, seek: ms => locate(null, false, ms) });
  }
  function close() {
    remember();
    closed = true;
    cancelMark();
    leaveVisual();
    modal.hidden = true;
    pending?.abort();
    pending = null;
  }
  bindModalDismiss(modal, close);
  signal?.addEventListener('abort', () => { close(); modal.remove(); }, { once: true });

  async function load(action, context) {
    if (!active() || pending) return;
    if (action==='confirm' && (!store.can('review:sign') || q('.dq-confirm')?.hidden!==false)) return;
    if (action==='run' && !store.can('job:submit') && !store.can('review:sign')) return;
    remember();
    const reason = q('[data-dq-reason]')?.value.trim();
    if (action === 'confirm' && !reason) {
      showStatus(status, '请先填写本版提示可接受的理由。', 'warn');
      q('[data-dq-reason]').focus();
      return;
    }
    cancelMark();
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
      if (saved?.token!==data.report?.token) saved=null;
      const source = context?.mark;
      const sameFile = !source || (source.episodeId === data.episode_id && source.jobId === data.job_id
        && source.version === data.version && source.sha256 === data.sha256);
      const focus = sameFile && context?.token && context.token === data.report?.token ? context.index : saved?.index;
      body.innerHTML = resultHtml(data, issues, mark, focus);
      filterReport(body, data.report);
      const field=q('[data-dq-reason]');
      if (field && saved?.reason) field.value=saved.reason;
      body.scrollTop = 0;
      if (run) run.textContent = data.report ? '重新检查' : '开始检查';
      showStatus(status, '复核不替代签字。口型、动作衔接和字幕安全区请看片确认。');
      if (data.report?.confirmed_at) status.textContent += ' 重检会替换本次复核。';
      else if (field?.value) showStatus(status,'已保留本版复核理由，核对后再确认。');
      if (!sameFile || (context?.token && context.token!==data.report?.token))
        showStatus(status,'质检报告已更换，未沿用旧定位。请重新核对本版问题。','warn');
      const target = q('[data-dq-target]');
      if (target) target.scrollIntoView({ block: 'center' });
      // 仅「去审核标记」携带本次点击意图。普通查报告、重读或重开都不代为编辑。
      if (source && sameFile && context.token && context.token === data.report?.token && issues) {
        const button = target?.querySelector('[data-dq-mark]');
        const back = source.delivery && host.querySelector('[data-go-delivery]');
        if (back) back.textContent = '返回交付中心 →';
        if (button) startDraft(button, true);
        else showStatus(status, '当前不能标记，请核对本版问题与审核权限。', 'warn');
      }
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
    if (draft && (!store.can('review:sign') || !store.can('review:read') || !store.pilotEnabled('review_issues')
        || store.pendingEpisodeWrite)) {
      showStatus(status, '当前不能标记，请核对分集与审核权限。', 'warn');
      return;
    }
    if (draft && !issues) {
      if (gotoEntry({ module: 'review', sub: 1, project_id: comp.project_id, episode_id: comp.episode_id,
        job_id: comp.job_id, reviewReturn: { origin: 'quality', projectId: comp.project_id,
          compositionId: comp.id, token: current.report.token, index,
          mark: { episodeId: comp.episode_id, jobId: comp.job_id, version: comp.version,
            sha256: comp.sha256, delivery: host.matches('.ship-desk') } } })) close();
      return;
    }
    if (!player?.isConnected || player.readyState < 1 || !comp.artifact_url ||
        player.src !== new URL(comp.artifact_url, location.href).href) {
      showStatus(status, '本版视频尚未就绪，请核对预览版本后重试。', 'warn');
      return;
    }
    if (!Number.isFinite(player.duration) || player.duration<=0) {
      showStatus(status, '尚未取得本版时长，请稍后重试。', 'warn');
      return;
    }
    // 问题编辑器需保留最短标记区间；回放应直达末帧内的实际时刻。
    let requested = f.start_ms;
    const fps = current?.report?.metrics?.fps;
    // FFmpeg 的帧起点按最近毫秒写入报告。24 fps 的 2083.333 ms 写为 2083，
    // 直接 seek 会显示上一帧。仅校准逐帧检测的回放，不改字幕、声音或问题标注。
    if (['black','freeze'].includes(f.code) && fps>0) {
      const frameMs = Math.round(requested * fps / 1000) * 1000 / fps;
      if (Math.round(frameMs)===requested) requested = Math.ceil(frameMs);
    }
    const durationMs = Math.floor(player.duration * 1000);
    const startMs = Math.min(requested, Math.max(0, durationMs - 1));
    remember(index);
    if (draft) {
      const note = f.pair ? `视觉质检 · 第 ${f.shots.join('、')} 镜 · ${f.title} · ${f.detail} `
        : `交付质检 · ${f.title} · ${f.detail} `;
      const annotationMs = Math.min(f.start_ms, Math.max(0, durationMs - 100));
      if (!issues.openAt({ startMs: annotationMs, endMs: f.end_ms, note })) {
        showStatus(status, '暂时无法标记，请核对权限、版本和画面加载状态。', 'bad');
        return;
      }
      // 编辑器按报告时间写入草稿。只校正播放器落在上一帧的情况，保留片尾最短区间。
      if (annotationMs === f.start_ms && requested !== f.start_ms) seekMedia(player, requested / 1000, signal);
    } else {
      player.pause();
      seekMedia(player, startMs / 1000, signal);
    }
    close();
    (draft ? host.querySelector('.ri-layer') : player)?.scrollIntoView({ block: 'center' });
    // 关闭弹窗后，等通用隔离逻辑移除背景 inert，键盘即可直接选点。
    if (draft) queueMicrotask(() => {
      if (active() && closed && issues.hasDraft()) host.querySelector('.ri-layer')?.focus({ preventScroll: true });
    });
  }

  async function startDraft(button, handoff = false) {
    if (!issues) return locate(+button.dataset.dqMark, true);
    // 问题列表与视频并行读取。换报告、关闭或再次操作都撤销前一次等待。
    cancelMark();
    const request = marking = new AbortController();
    const source = current;
    function finish() {
      if (request.signal.aborted) return;
      cancelMark();
      if (!active() || closed || current !== source || !modal.contains(button)) return;
      if (handoff && store.currentEpisodeId !== comp.episode_id) {
        showStatus(status, '分集已变化，请重新核对本版问题。', 'warn');
        return;
      }
      locate(+button.dataset.dqMark, true);
    }
    showStatus(status, '正在核对画面问题和审核版本…');
    await issues.ready;
    if (request.signal.aborted) return;
    if (player?.isConnected && !player.error && player.readyState < 1) {
      showStatus(status, '正在等待本版视频，可关闭报告取消标记。');
      player.addEventListener('loadedmetadata', finish, {signal: request.signal});
      player.addEventListener('error', finish, {signal: request.signal});
    } else finish();
  }

  modal.addEventListener('input', cancelMark);
  modal.addEventListener('click', event => {
    const b = event.target.closest('button');
    if (!b || closed || !active()) return;
    cancelMark();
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
  open.addEventListener('click', () => show(), {signal});
  if (resume?.origin === 'quality' && resume.compositionId === comp.id && resume.projectId === comp.project_id) {
    show(resume);
  }
}
