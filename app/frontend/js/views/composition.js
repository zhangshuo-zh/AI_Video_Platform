/**
 * 成片中心（阶段 D，v0.91）：把已审核的镜头合成一集成片。
 *
 * 三条边界：
 *   * 合成是一条普通 Job（provider=ffmpeg），由生成中心那一个 worker 执行；
 *     这一页只读 Job 的结果，不显示成本、不重跑 FFmpeg。
 *   * 每次合成版本加一，旧版本不覆盖；时间线快照冻结在创建那一刻。
 *   * 只跟踪打开的活动版本。离开、切换版本或作业结束时停止。
 */
import { fieldError } from '../ui/form-feedback.js';
import { preparation } from '../workspace/preparation.js';
import { filmHeader, mountFilm } from '../workspace/film-desk.js';
import { bindFilmPlan, filmPlanControls } from '../workspace/film-plan.js';
import { trackLayout } from '../ui/track-layout.js';
import { bindPreview, bindSourceShots, episodeScope, previewControls } from '../composition-playback.js';
import { bindLibrary, bindReleasePanel, exportPosition, libraryFilters, libraryRow, positionMatches, releasePanel } from '../film-library.js';
import { seekMedia, versionPosition } from '../media-playback.js';
import { bindCompositionReceipt } from '../composition-receipt.js';
import { loadReworkSource, repeatEditor } from '../composition-rework.js';
import { copyEditor, mountVersions } from '../cut-versions.js';
import { compositionPurpose, playbackBlocks, timelineMedia } from '../timeline-media.js';
import { api } from '../api.js';
import { bindPollVisibility } from '../ui/visible-poll.js';
import { requestKey } from '../request-key.js';
import { bindCompositionSubtitles } from './composition-subtitles.js';
import { store } from '../store.js';
import { getParam, takeReviewReturn } from '../navstate.js';
import { qualityLink } from '../delivery-quality.js';
import { bindCompositionActions, compositionActions, sameVersion, signatureBadge } from '../composition-review.js';
import { canTrackIssues, issueWorkButton, openIssueWork } from '../issue-work.js';
import { bindProductionTools, productionTools } from '../production-tools.js';
import { fmtBytes, bindRetryButtons,
  bindModalDismiss, escapeHtml, errorBox,
} from '../util.js';
import { publicStatus } from '../validation.js';
import { bindPreflightLinks, gotoEntry } from '../goto.js';
import { foleyEditorHtml, mountFoleyEditor } from './foley-timeline.js';


/** 一条阻塞：原话 ＋ 一个能跳到问题所在处的按钮。
 *  单独抽成一个函数而不是三层模板套着写——嵌套模板字面量在这里把解析器绕晕过一次，
 *  可读性也一样：这一行的规则是「有 shot_id 就去那一镜，否则有 module 就去那个模块」。
 */
function blockerRow(b) {
  const locate = b.locate || {};
  const label = locate.shot_id ? '去这一镜' : (locate.module ? '去处理' : '');
  const gotoAttr = label
    ? ' <button class="btn xs" data-goto="' + escapeHtml(JSON.stringify(locate)) + '">'
      + label + '</button>'
    : '';
  return '<li><b>阻塞</b> ' + escapeHtml(b.text || '') + gotoAttr + '</li>';
}

const TONE = {
  draft: 'gray', queued: 'blue', starting: 'blue', running: 'blue',
  succeeded: 'green', failed: 'red', cancelled: 'gray',
  attention: 'amber', job_missing: 'gray',
};
const RES = [
  { label: '720p（1280×720）', width: 1280, height: 720 },
  { label: '1080p（1920×1080）', width: 1920, height: 1080 },
];
const KIND = { original: '视频原声', dialogue: '台词', narration: '旁白', music: '音乐', sfx: '音效' };

const active = new Set(['queued', 'starting', 'running', 'cancel_requested']);

function fmtDuration(ms) {
  if (!ms) return '—';
  const total = Math.round(ms / 1000);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}


function rowMeta(r, openId) {
  const tone = TONE[r.status] || 'gray';
  return `<tr class="${r.id === openId ? 'sel' : ''}" data-cut-episode="${r.episode_id}" data-cut-id="${r.id}" data-cut-version="${r.version}" ${libraryRow(r,active)}>
    <td><b>第 ${r.episode_seq ?? '—'} 集</b>
      ${r.episode_title && r.episode_title !== `第 ${r.episode_seq} 集`
        ? `<span class="t-desc">${escapeHtml(r.episode_title)}</span>` : ''}</td>
    <td><span class="mono">v${r.version}</span> <span class="t-desc">${compositionPurpose(r)}</span></td>
    <td><span class="chip ${tone}" title="${escapeHtml(r.status_label)}">${escapeHtml(publicStatus(r.job_status || r.status))}</span></td>
    <td class="num">${r.shot_count} 镜${r.audio_count ? ` · ${r.audio_count} 音频` : ''}</td>
    <td class="num">${fmtDuration(r.duration_ms || r.total_duration_ms)}</td>
    <td class="num">${r.width && r.height ? `${r.width}×${r.height}` : '—'}</td>
    <td class="num">${fmtBytes(r.bytes)}</td>
    <td class="num t-dim r">${escapeHtml(r.created_at)}</td>
    <td class="r">${r.status === 'succeeded' ? qualityLink(r.id, r.quality_summary) : ''}
      <button class="btn sm primary" data-open-comp="${r.id}">查看</button></td>
  </tr>`;
}

function shotDuration(s) {
  // 成片按素材实际时长拼接；计划时长只做对照，差得多时两个都显示，
  // 免得看到成片比预想短还以为漏了一镜。
  const actual = s.duration_ms || 0;
  const planned = s.planned_duration_ms || 0;
  if (planned && Math.abs(planned - actual) > 200) {
    return `${fmtDuration(actual)}（分镜计划 ${(planned / 1000).toFixed(1)}s）`;
  }
  return fmtDuration(actual);
}

function multitrackHtml(d) {
  const tlShots = d.timeline?.shots || [];
  if (!tlShots.length) return '';
  const playable = d.status === 'succeeded' && Boolean(d.artifact_url);
  const videoBlocks = playbackBlocks(d);
  const totalMs = Math.max(1, Number(d.total_duration_ms) || videoBlocks.at(-1).end);
  const { pct, place: position } = trackLayout(totalMs);

  const videoSegs = videoBlocks.map(({ shot, start, dur }) => {
    const media = timelineMedia(shot.video);
    const tip = `第 ${shot.seq} 镜 · ${media.label} · ${(dur / 1000).toFixed(1)}s · 点击进入镜头工作台`;
    return `<button type="button" class="cp-track-seg ${media.track}"
      data-jump-shot="${shot.shot_id}" style="left:${pct(start)};width:${pct(dur)}"
      title="${escapeHtml(tip)}">S${shot.seq}${media.track === 'animatic' ? ' 预演' : ''}</button>`;
  }).join('');

  const allAudio = d.audio || [];
  const voiceClips = allAudio.filter((a) => ['dialogue','narration'].includes(a.kind));
  const bgmClips = allAudio.filter((a) => a.kind === 'music');
  const segment = (label, start, duration, kind) => {
    const place = position(start, duration);
    const title = escapeHtml(`${label} · ${fmtDuration(start)} · ${duration} ms`);
    return playable
      ? `<button type="button" class="cp-track-seg ${kind} cp-timed-segment"
          data-seek-ms="${start}" style="${place}" aria-label="${title}" title="${title}"><span>${escapeHtml(label)}</span></button>`
      : `<span class="cp-track-seg ${kind}" style="${place}" title="${title}">${escapeHtml(label)}</span>`;
  };
  const timed = (clips, kind) => clips.filter((clip) => Number(clip.duration_ms) > 0)
    .map((clip) => segment(clip.speaker || KIND[clip.kind] || '音频',
      Number(clip.start_ms) || 0, Number(clip.duration_ms), kind)).join('');
  const originals = timed(allAudio.filter(a => a.kind === 'original'), 'voice');
  const effects = timed(allAudio.filter(a => a.kind === 'sfx'), 'bgm');
  const voiceSegs = timed(voiceClips, 'voice');
  const bgmSegs = timed(bgmClips, 'bgm');
  const subs = d.subtitles || [];
  const included = !subs.length && d.timeline?.package_cues?.length;
  const subSegs = (included ? d.timeline.package_cues : subs.flatMap((item) => item.cues || []))
    .filter((cue) => cue.start_ms < totalMs)
    .map((cue) => segment(cue.text || '字幕', cue.start_ms, cue.end_ms - cue.start_ms, 'sub')).join('');
  const unknownAudio = allAudio.filter((clip) => !(Number(clip.duration_ms) > 0)).length;

  return `<div class="cp-multitrack">
    <div class="cp-track-head">
      <b>多轨可视化时间线</b>
      <span>模式：${compositionPurpose(d)} · 总长 ${fmtDuration(totalMs)} · 点击镜号进入工作台，点击音频或字幕定位播放器</span>
    </div>
    <div class="cp-track-row"><span class="cp-track-label"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-film"/></svg> 视频镜号</span><div class="cp-track-lane">${videoSegs}</div></div>
    ${originals ? `<div class="cp-track-row"><span class="cp-track-label">视频原声</span><div class="cp-track-lane">${originals}</div></div>` : ''}
    ${effects ? `<div class="cp-track-row"><span class="cp-track-label">音效与拟音</span><div class="cp-track-lane">${effects}</div></div>` : ''}
    <div class="cp-track-row"><span class="cp-track-label"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-mic"/></svg> 对白配音</span><div class="cp-track-lane">${voiceSegs || '<span class="hint u-ml-8">暂无对白轨</span>'}</div></div>
    <div class="cp-track-row"><span class="cp-track-label">${included ? "随包字幕" : "字幕轨"}</span><div class="cp-track-lane">${subSegs || `<span class="hint u-ml-8">${subs.length ? '这一版没有可定位的字幕时间点' : '未挂载字幕'}</span>`}</div></div>
    <div class="cp-track-row"><span class="cp-track-label"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-music"/></svg> BGM 音乐</span><div class="cp-track-lane">${bgmSegs || '<span class="hint u-ml-8">未挂载 BGM</span>'}</div></div>
    ${playable ? '<div class="cp-playhead" aria-hidden="true" hidden></div>' : ''}
    ${unknownAudio ? `<p class="hint">${unknownAudio} 条音频时长待确认，详见音频清单。</p>` : ''}
  </div>`;
}

function detailHtml(d, review) {
  const tone = TONE[d.status] || 'gray';
  const shots = (d.timeline?.shots || []).map((s) => {
    const media = timelineMedia(s.video);
    return `<li class="cp-shot">
      <span class="pl-idx">${s.seq}</span>
      <div class="cp-shot-main">
        <div class="pl-title"><b>第 ${s.seq} 镜</b>
          <span class="chip ${media.tone}">${media.label}</span>
          ${Number.isInteger(s.video?.artifact_index) ? `<span class="hint">第 ${s.video.artifact_index + 1} 件</span>` : ''}
          <span class="t-desc">${shotDuration(s)}</span></div>
        ${s.video?.review_note ? `<p class="hint">${escapeHtml(s.video.review_note)}</p>` : ''}
        <div class="pl-meta">
          <span>${escapeHtml(s.summary || '')}</span>
          ${s.video?.job_id
            ? `<button class="btn xs" data-go-job="${s.video.job_id}">作业 #${s.video.job_id}</button>`
            : `<button class="btn xs" data-jump-shot="${s.shot_id}">去镜头工作台</button>`}
        </div>
      </div>
    </li>`;
  }).join('');
  const audio = (d.audio || []).map((a) => `<li class="cp-audio">
      <span class="chip plain">${escapeHtml(KIND[a.kind] || a.kind)}</span>
      <span>${escapeHtml(a.speaker || '')}${a.gain_db === undefined ? '' : ' · '+Number(a.gain_db)+' dB'}</span>
      <span class="t-desc">从 ${fmtDuration(a.start_ms)} 起 · ${Number(a.duration_ms) > 0 ? `${a.duration_ms} ms` : '时长待确认'}</span>
    </li>`).join('');
  const canSubmit = store.can('job:submit');
  return `<div class="card cp-detail" data-composition-id="${d.id}" data-status="${d.status}" data-fluid-picks>
    <div class="card-head cr-head"><h2>成片 v${d.version} · 第 ${d.episode_seq} 集</h2>
      <span class="sub">${escapeHtml(d.episode_title || '')}</span>
      <div class="right">
        <span class="chip ${tone}" title="${escapeHtml(d.status_label)}">${escapeHtml(publicStatus(d.job_status || d.status))}</span>
        <button class="btn sm" type="button" data-fc-work>回工作版</button>
        ${d.status==='succeeded'?'<button class="btn sm" data-fc-actions>审核与导出</button>':''}
        ${d.job_id && store.can('job:read') ? `<button class="btn sm" data-go-job="${d.job_id}">去生成中心</button>` : ''}
      </div></div>
    <div class="card-body">
      <div class="fc-layout">
      <div class="fc-screen">
      ${d.error_message ? `<div class="bar bad"><p>${escapeHtml(d.error_message)}</p></div>` : ''}
      ${d.status === 'succeeded' && d.artifact_url ? `
        <div class="fp-view"><video class="cp-video" controls playsinline preload="${preparation()?'auto':'metadata'}" src="${escapeHtml(d.artifact_url)}"></video></div>
        ${previewControls(d.timeline?.shots, d.render)}
        <div class="cp-meta">
          <span><b>${d.width}×${d.height}</b> · ${fmtDuration(d.duration_ms)} · ${fmtBytes(d.bytes)}</span>
          <span class="mono" title="sha256">${escapeHtml(d.sha256)}</span>
        </div>
        ` : active.has(d.status) ? `
        <div class="empty" role="status"><div class="empty-t">${escapeHtml(d.status_label)}</div>
          <p>正在跟踪这一版，完成后会自动显示播放器。</p></div>` : `
        <div class="empty"><div class="empty-t">${escapeHtml(d.status_label)}</div>
          <p>请核对关联作业，重新合成会保留原版本。</p>
          ${canSubmit ? '<div class="empty-form"><button class="btn primary" data-new-comp>重新发起一版</button></div>' : ''}
        </div>`}
      ${multitrackHtml(d)}
      </div>
      <aside class="fc-side" tabindex="-1" aria-label="本版审核与交付">
        <section class="fc-actions">
          <header><h3>审核与导出</h3>
            ${d.status==='succeeded' && store.can('review:read') ? signatureBadge(review) : ''}<button class="btn xs ghost" data-fc-preview>回到预览</button></header>
          ${d.status === 'succeeded' && d.timeline?.rework && canTrackIssues(d.episode_id)
            ? `<button class="btn sm primary" data-cp-issue>返回问题 #${Number(d.timeline.rework.issue_id)} 复核</button>` : ''}
          ${compositionActions(d, review, { badgeInHeader:true })}
          ${d.status==='succeeded' && d.job_id && store.can('review:read') && !review
            ? '<button type="button" class="btn sm" data-fc-review-retry>重新读取签字</button>' : ''}
        </section>
        ${releasePanel(d,review)}
        ${d.status === 'succeeded' && d.params?.mode === 'standard' ? '<section class="cut-compare" data-cut-compare aria-label="版本对照"></section>' : ''}
      </aside>
      </div>
      <details class="film-sources"><summary>镜头、声音和版本来源 · ${d.shot_count} 镜 · ${d.audio?.length || 0} 条声音</summary>
      <div class="cp-sub">时间线（${d.shot_count} 镜 · ${fmtDuration(d.total_duration_ms)}）</div>
      <ol class="pl-nodes">${shots || '<li class="t-desc">没有镜头</li>'}</ol>
      ${audio ? `<div class="cp-sub">音频（${d.audio.length}）</div><ul class="cp-audios">${audio}</ul>` : ''}
      ${(d.subtitles || []).length ? `<div class="cp-sub">字幕</div>
        <ul class="cp-audios"><li class="cp-audio">
          <span class="mono">${escapeHtml(d.subtitles[0].path || '')}</span>
          <span class="t-desc">${fmtBytes(d.subtitles[0].bytes || 0)} · 烧进画面</span>
        </li></ul>` : ''}
      <div class="cp-sub">版本与来源</div>
      <p class="cp-src">第 ${d.episode_seq} 集 · v${d.version} · 创建于 ${escapeHtml(d.created_at)}
        ${d.job_id ? ` · 关联作业 #${d.job_id}` : ''} · 输出分辨率 ${d.params?.width}×${d.params?.height} @ ${d.params?.fps}fps</p>
      </details>
    </div>
  </div>`;
}

function createModal(episodes, episodeId) {
  const options = episodes.map((e) => `<option value="${e.id}" ${e.id === episodeId ? 'selected' : ''}>
      第 ${e.seq} 集 · ${escapeHtml(e.title)}（${e.shot_count} 镜）</option>`).join('');
  return `<div class="modal" id="cp-modal" hidden>
    <div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="cp-modal-title">
      <div class="modal-head neutral" id="cp-modal-title">新建成片</div>
      <div class="modal-body">
        <p class="modal-meta">正式成片需逐镜通过视频审核。只有静帧时，可选择动态故事板预演。</p>
        <p class="hint" data-cp-repeat hidden></p>
        <section class="r4-replace" data-cp-replacements hidden></section>
        <div class="cut-copy" data-copy-form hidden></div>
        <div class="cp-options">
        <label class="field-required modal-label" for="cp-ep">集</label>
        <select class="ctl" id="cp-ep" aria-required="true">${options}</select>
        <label class="modal-label" for="cp-res">分辨率</label>
        <select class="ctl" id="cp-res">
          <option value="auto">自动 · 跟随多数镜头尺寸</option>
          ${RES.map((r, i) => `<option value="${i}">${r.label}</option>`).join('')}
        </select>
        <label class="modal-label" for="cp-fps">帧率</label>
        <select class="ctl" id="cp-fps">
          <option value="16">16 fps</option><option value="24" selected>24 fps</option><option value="30">30 fps</option>
        </select>
        </div>
        <label class="modal-label" for="cp-mode">合成模式与混音</label>
        <div class="cp-mode-row">
          <select class="ctl u-w-auto" id="cp-mode">
            <option value="standard">正式成片（全部镜头需有已签字视频）</option>
            <option value="animatic">动态故事板预演（可用关键帧或首帧）</option>
          </select>
          <label class="cp-check-opt"><input type="checkbox" id="cp-ducking" checked> 配乐在对白和旁白区间自动压低</label>
        </div>
        <label class="modal-label" for="cp-source-audio">视频原声</label>
        <select class="ctl" id="cp-source-audio">
          <option value="auto">自动保留，已有独立对白的镜头静音</option>
          <option value="mix">全部保留，与独立音轨混合</option>
          <option value="off">关闭原声，只使用独立音轨</option>
        </select>
        <p class="hint">原声跟随镜头裁剪和叠化。若视频已含配乐或拟音，请留意重复混音。</p>
        <label class="cp-check-opt"><input type="checkbox" id="cp-foley" disabled>
          叠加已保存的混合拟音 <span data-cp-foley-label></span></label>
        <fieldset class="cp-mode-row">
          <legend>成片音量（dB）</legend>
          ${[['original','原声'],['dialogue','对白'],['narration','旁白'],['music','配乐']].map(([kind,label]) =>
            `<label>${label} <input class="ctl u-w-auto" type="number" min="-60" max="12" step="0.5"
              value="0" data-cp-gain="${kind}" aria-label="${label}音量"></label>`).join('')}
        </fieldset>
        ${preparation() ? filmPlanControls : ""}
        <!-- 0037：合成前检查。数字与判据都来自服务端同一份规则（precheck.py），
             这一栏只负责摊开给人看并给跳转，不在界面重算一遍。 -->
        <div class="modal-label" data-precheck-label>正式成片合成前检查</div>
        <p class="hint" data-animatic-tip hidden>预演允许未签的静帧，跳过已退回或驳回的画面。下方会注明取用来源。</p>
        <div id="cp-pre" aria-live="polite"><p class="hint">正在检查这一集能不能拼…</p></div>
        <div id="cp-srt-wrap" class="cp-srt-wrap">
          <p class="hint">正在读这个项目的字幕文件…</p>
        </div>
      </div>
      <p class="cp-err" role="alert" id="cp-modal-err" hidden></p>
      <div class="modal-actions">
        <button class="btn" data-cp-cancel>取消</button>
        <button class="btn primary" data-cp-ok>开始合成</button>
      </div>
    </div>
  </div>`;
}

let nextPosition = null;

export default {
  subIndex: 0,

  async render({ signal, initialCompositions, clearDetail } = {}) {
    const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>成片按项目与集组织；去项目中心选一个再回来。</p>
        <p><button class="btn primary" id="composition-topick">去项目中心选</button></p>
      </div></div></section>`;
    }
    const openId = Number(getParam('composition')) || null;
    let list = [];
    let episodes = [];
    let err = null;
    try {
      if (initialCompositions?.error) throw initialCompositions.error;
      [list, episodes] = await Promise.all([
        initialCompositions ?? api.compositions(project.id, {}, { signal }), api.episodes(project.id),
      ]);
    } catch (e) { err = e; }
    const canSubmit = store.can('job:submit');
    const desktop = preparation();
    const selected = list.find(item => item.id===openId);
    const finished = selected?.status==='succeeded' ? selected : null;
    const tools = `${list.length ? `<button type="button" class="btn sm" data-fc-browse>版本库 · ${list.length}</button>` : ''}
            ${issueWorkButton(selected?.episode_id ?? store.currentEpisodeId, 'cp-issue-work')}
            ${productionTools(selected?.episode_id ?? store.currentEpisodeId, 'cp', finished?.id)}
            ${canSubmit ? `<button class="btn sm primary" data-new-comp ${err ? 'disabled title="请先重试读取成片列表"' : ''}>新建成片</button>`
              : '<span class="t-desc">发起合成需要 job:submit</span>'}`;
    const head = filmHeader(project,episodes,list,selected,tools);
    const missing = openId && !err && !list.some(item => item.id === openId);
    if (missing) clearDetail?.();
    const rows = list.map(item => rowMeta(item, openId)).join('');
    const detail = openId && !missing && !err ? `<div id="cp-detail-host" data-comp="${openId}" data-episode="${selected.episode_id}"><div class="card mt-card" ><div class="card-body"><p class="hint">正在读成片…</p></div></div></div>` : '';
    return `<section class="view on film-desk fc-desk">
      ${head}
      <div class="bar warn cut-row" data-cp-receipt hidden>
        <span data-receipt-status role="status"></span>
        <button class="btn sm primary" data-cp-recover>查找原提交</button>
        <button class="btn sm" data-cp-dismiss hidden>已核对列表，清除提示</button>
      </div>
      <div class="bar warn cut-row" data-cp-load-error hidden>
        <span role="alert"></span><button class="btn sm">重新读取原版</button>
      </div>
      ${missing ? '<div class="bar warn">当前项目未找到指定成片，请在下方选择版本。</div>' : ''}
      ${err ? errorBox('成片列表', err) : ''}
      ${detail || (!err ? '<div data-film></div>' : '')}
      ${desktop ? `<details class="film-history" data-fc-history ${missing || !list.length?'open':''}><summary>全部成片版本 · ${err ? '待读取' : list.length}</summary>`
        : '<section class="fc-history" data-fc-history>'}
      <div class="card">
        <div class="card-head"><h2>成片版本</h2>
          <span class="sub">打开进行中的版本可跟踪进度，旧版本会保留。</span>
          ${list.length ? '<div class="right"><button type="button" class="btn sm" data-fc-top>回到顶部</button></div>':''}</div>
        ${list.length ? libraryFilters() : ''}
        ${err ? '' : list.length ? `<div class="table-wrap"><table data-records="cuts">
          <thead><tr><th>集</th><th>版本</th><th>状态</th><th class="num">时间线</th>
            <th class="num">时长</th><th class="num">分辨率</th><th class="num">大小</th>
            <th class="r">创建</th><th class="r"></th></tr></thead>
          <tbody data-comp-list>${rows}</tbody></table></div>` : `<div class="empty">
          <div class="empty-t">还没有成片</div>
          <div class="finish-paths">
            <p><b>动态故事板预演</b>用关键帧或首帧检查节奏，仅供审看。</p>
            <p><b>正式成片</b>逐镜通过视频审核后，按分镜顺序拼接。</p>
          </div>
        </div>`}
      </div>
      ${desktop ? '</details>' : '</section>'}
      ${canSubmit ? foleyEditorHtml() : ''}
      ${createModal(episodes,selected?.episode_id ?? store.currentEpisodeId)}
    </section>`;
  },

  async mount(root, signal) {
    bindProductionTools(root, signal);
    // 空状态里的「去项目中心选」：一条直达，别让人自己去找侧栏
    root.querySelector('#composition-topick')?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;
    let foleyRevision = null;
    mountFoleyEditor(root.querySelector('[data-foley]'), store.current.id, (revision, label) => {
      foleyRevision = revision;
      const input = root.querySelector('#cp-foley');
      if (!input) return;
      input.disabled = !revision;
      if (!revision) input.checked = false;
      root.querySelector('[data-cp-foley-label]').textContent = label ?? '';
    }, signal);
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

    // 「成片列表」读失败那张卡（:262）上的重试原来点了没反应：`errorBox` 默认画
    // **可点**的 `[data-retry]`，全站没有容器级委托（2026-11-10 逐文件普查确认），
    // 而这一屏只在**详情**那个 catch 里绑过一次（:314），整页级的列表卡没人接。
    // 详情那张是异步画的、此刻还不存在，两处不会重复绑同一个节点。
    bindRetryButtons(root, refresh);

    const projectId = store.currentId;
    const film = mountFilm(root,projectId,signal);
    const updateLibrary = bindLibrary(root,signal);
    const work = root.querySelector('#cp-issue-work');
    work?.addEventListener('click', () => openIssueWork(root, { episodeId: Number(work.dataset.episode), signal }));
    const present = () => !signal.aborted && projectId === store.currentId;
    const position = nextPosition;
    nextPosition = null;
    let currentDetail = null;
    root.querySelector('[data-comp-list]')?.addEventListener('click', event => {
      const btn = event.target.closest('[data-open-comp],[data-quality-cut]');
      if (!btn) return;
      const target = Number(btn.dataset.openComp || btn.dataset.qualityCut);
      if (btn.dataset.qualityCut && currentDetail?.id === target) {
        host.querySelector('[data-quality-open]')?.click();
        return;
      }
      nextPosition = currentDetail && versionPosition(root.querySelector('.cp-video'), episodeScope(currentDetail), target);
      gotoEntry({ module: 'composition', sub: 0, param: target, project_id: projectId,
        reviewReturn: btn.dataset.qualityCut ? { origin: 'quality', projectId, compositionId: target } : undefined,
        episode_id: Number(btn.closest('[data-cut-episode]')?.dataset.cutEpisode) || undefined });
    });

    // 只替换选中版本的详情和对应行，不重建拟音编辑器或用户已打开的表单。
    const host = root.querySelector('#cp-detail-host');
    const returnTo = takeReviewReturn();
    const openId = Number(host?.dataset.comp);
    let timer, quickReads = 0, waiting = false;
    let lastStatus = '';
    // 短片常在头几秒完成。只在详情可见时做有限次数的快查，长任务沿用原间隔。
    // 上一轮读取返回后才会预约下一次。后台不轮询，回到本页补读一次。
    function resumeDetail() {
      if (!waiting || !present() || !host.isConnected || document.hidden) return;
      waiting = false;
      quickReads++;
      loadDetail();
    }
    if (host && openId) bindPollVisibility(signal, () => {
      clearTimeout(timer);
      resumeDetail();
    }, () => clearTimeout(timer));
    signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
    async function loadDetail() {
      try {
        const d = await api.composition(openId, { signal });
        if (!present() || !host.isConnected) return;
        if (d.id !== openId || d.project_id !== projectId || d.episode_id !== Number(host.dataset.episode)) {
          throw new Error('成片与当前项目或分集不符，请刷新列表');
        }
        if (active.has(d.status)) {
          waiting = true;
          if (!document.hidden) timer = setTimeout(resumeDetail, quickReads < 5 ? 600 : 1800);
        }
        if (lastStatus === d.status) return;
        const review = d.status === 'succeeded' && d.job_id && store.can('review:read')
          ? await api.jobReview(d.job_id, { signal }).catch(() => null) : null;
        if (!present() || !host.isConnected) return;
        if (review && !sameVersion(d,review)) throw new Error('审核来源不符，请重新读取');
        const row = root.querySelector(`[data-open-comp="${openId}"]`)?.closest('tr');
        if (row) {
          row.outerHTML = rowMeta(d, openId);
          updateLibrary?.();
        }
        const choice = root.querySelector(`[data-film-version] option[value="${openId}"]`);
        if (choice) {
          choice.textContent = `v${d.version} · ${d.status_label}`;
          choice.parentElement.dispatchEvent(new Event('input'));
        }
        host.innerHTML = detailHtml(d, review);
        const reloadReview = () => gotoEntry({
          module:'composition', sub:0, project_id:projectId, episode_id:d.episode_id, param:d.id,
          reviewReturn:exportPosition(d,host.querySelector('.cp-video')),
        });
        const invalidate = bindReleasePanel(host,d,signal,review,reloadReview);
        host.querySelector('[data-fc-review-retry]')?.addEventListener('click',reloadReview);
        host.querySelector('[data-fc-work]').onclick=()=>gotoEntry({module:'composition',sub:0,param:null,
          project_id:projectId, episode_id:d.episode_id});
        host.querySelector('[data-fc-actions]')?.addEventListener('click',()=>{
          const actions = host.querySelector('.fc-side');
          actions.focus({preventScroll:true});
          actions.scrollIntoView({block:'start'});
        });
        host.querySelector('[data-fc-preview]').onclick=()=>{
          host.querySelector('.cp-video')?.focus({preventScroll:true});
          host.scrollIntoView({block:'start'});
        };
        // 从队列轮询到完成后，费用和返工入口也要跟随当前版本。
        if (work) work.dataset.episode = d.episode_id;
        const cost = root.querySelector('#cp-production-cost');
        if (cost) {
          cost.dataset.episode = d.episode_id;
          cost.dataset.version = d.status === 'succeeded' ? d.id : '';
        }
        host.querySelector('[data-project-delivery]')?.addEventListener('click', () =>
          gotoEntry({module:'production', project_id:projectId, param:'deliver'}));
        mountVersions(root, d, signal, (source, changes) => {
          if (receipt.pending()) return showReceipt();
          copy.configure(source, changes);
          openModal();
        });
        bindCompositionActions(host, d, { signal, review, player: host.querySelector('.cp-video'),
          onQuality: report => {
            invalidate?.();
            const button = root.querySelector(`[data-quality-cut="${d.id}"]`);
            if (button) button.outerHTML = qualityLink(d.id, report);
          },
          resume: returnTo?.projectId === projectId && returnTo.compositionId === d.id ? returnTo : null });
        if (!lastStatus && !preparation()) root.querySelector('.page-head')?.scrollIntoView({ block: 'start' });
        lastStatus = d.status;
        currentDetail = d;
        host.querySelector('[data-cp-issue]')?.addEventListener('click', () =>
          openIssueWork(root, { episodeId: d.episode_id, issueId: d.timeline.rework.issue_id, signal }));
        bindPreview(host, d, returnTo ? null : position, signal, review, returnTo);
        host.querySelectorAll('[data-go-job]').forEach((b) => b.addEventListener('click', () => {
          gotoEntry({ module: 'generate', sub: 0, job_id: Number(b.dataset.goJob),
            project_id: d.project_id, episode_id: d.episode_id });
        }));
        if (positionMatches(d,returnTo)) seekMedia(host.querySelector('.cp-video'),returnTo.time,signal);
        bindSourceShots(host, d, signal);
      } catch (e) {
        if (!present() || !host.isConnected) return;
        clearTimeout(timer);
        waiting = false;
        lastStatus = '';
        host.innerHTML = errorBox('成片详情', e);
        host.querySelector('[data-retry]')?.addEventListener('click', loadDetail, { once: true });
      }
    }

    const modal = root.querySelector('#cp-modal');
    if (!modal) return;
    const receiptHost = root.querySelector('[data-cp-receipt]');
    const receipt = bindCompositionReceipt(receiptHost, store.user.id, projectId, signal);
    const showReceipt = () => {
      receiptHost.scrollIntoView({ block: 'center' });
      receiptHost.querySelector('[data-cp-recover]').focus();
    };
    const repeat = repeatEditor(modal, signal, () => closeModal());
    let idemKey = '';
    // 0037：合成前检查。界面只负责显示服务端给的那三档，不自己判。
    let preState = null;
    let preRequest = 0;
    const preBox = () => modal.querySelector('#cp-pre');
    const copy = copyEditor(modal, () => paintPre(Number(modal.querySelector('#cp-ep').value)));
    const draft = () => {
      const res = RES[Number(modal.querySelector('#cp-res').value)];
      return repeat.apply(copy.augment({
        episode_id: Number(modal.querySelector('#cp-ep').value),
        width: res?.width, height: res?.height,
        audio_gains_db: Object.fromEntries([...modal.querySelectorAll('[data-cp-gain]')]
          .map(input => [input.dataset.cpGain, Number(input.value)])),
        fps: Number(modal.querySelector('#cp-fps').value) || 24,
        mode: modal.querySelector('#cp-mode').value,
        source_audio: modal.querySelector('#cp-source-audio').value,
        bgm_ducking: modal.querySelector('#cp-ducking').checked,
        foley_revision: modal.querySelector('#cp-foley').checked ? foleyRevision : null,
        subtitle_path: subtitles.path(),
        ...(modal.querySelector('[data-force-full]')?.checked ? {force_full:true} : {}),
        ...(subtitles.sidecar() ? {sidecar_path:subtitles.sidecar()} : {}),
      }));
    };
    const planner = bindFilmPlan(modal,projectId,draft,signal);
    modal.addEventListener('change', e => {
      if (!copy.active() && e.target.matches('#cp-res,#cp-fps,#cp-source-audio,[data-cp-gain],#cp-ducking,#cp-foley,[data-force-full]'))
        planner?.update();
      if (copy.active() && e.target.matches('#cp-res,#cp-fps,#cp-source-audio,[data-cp-gain],#cp-ducking'))
        paintPre(Number(modal.querySelector('#cp-ep').value));
    });
    const paintPre = async (episodeId) => {
      planner?.update();
      const request = ++preRequest;
      const mode = modal.querySelector('#cp-mode').value;
      modal.querySelector('[data-precheck-label]').textContent = mode === 'animatic' ? '动态故事板预演检查' : '正式成片合成前检查';
      modal.querySelector('[data-animatic-tip]').hidden = mode !== 'animatic';
      preState = null;
      const box = preBox();
      if (!box) return;
      if (!episodeId) { box.innerHTML = '<p class="hint">先选一集。</p>'; preState = null; return; }
      box.innerHTML = '<p class="hint">正在检查这一集能不能拼…</p>';
      try {
        if (copy.active()) {
          const data = await api.compareComposition(openId, { draft: draft() }, { signal });
          if (!present() || request !== preRequest) return;
          box.innerHTML = copy.preview(data);
          preState = { digest: data.digest, status: data.blocking.length ? '阻塞' : '通过',
            items: data.blocking.map(text => ({ level: '阻塞', text })) };
          return;
        }
        const next = await api.compositionPrecheck(projectId, episodeId, subtitles.path(), mode);
        if (!present() || request !== preRequest) return;
        preState = next;
      } catch (err) {
        if (!present() || request !== preRequest) return;
        box.innerHTML = `<p class="hint">检查没跑成（${escapeHtml(err.message || '未知错误')}），`
          + '点「开始合成」时服务端仍会校验。</p><button type="button" class="btn sm" data-fc-precheck>重新检查</button>';
        box.querySelector('[data-fc-precheck]').onclick=()=>paintPre(Number(modal.querySelector('#cp-ep').value));
        return;
      }
      if (!modal.isConnected) return;
      const tone = { 阻塞: 'red', 警告: 'amber', 通过: 'green' }[preState.status] || 'gray';
      const bad = (preState.items || []).filter((i) => i.level === '阻塞');
      const warn = (preState.items || []).filter((i) => i.level === '警告');
      // 不填分辨率会按哪一档出：这句话由服务端算（`timeline.majority_size()`），
      // 弹窗只复述。原来这里什么都没说，人以为留空是"跟随源"，实际写死放大到 1280×720。
      const plan = preState.output_plan;
      const planLine = plan
        ? `<p class="hint">自动模式下宽高留空就与素材同尺寸：`
          + `${plan.width}×${plan.height}（${plan.same_as}/${plan.of} 镜是这一档）</p>`
        : '';
      box.innerHTML = `<p><span class="chip ${tone}">${escapeHtml(preState.status)}</span>
          <span class="hint">共 ${preState.total} 项 · 阻塞 ${bad.length} · 警告 ${warn.length}</span></p>
        ${bad.length ? `<ul class="hint">${bad.map(blockerRow).join('')}</ul>` : ''}
        ${warn.length ? `<ul class="hint">${warn.map((w) => `<li>提醒 ${escapeHtml(w.text)}</li>`).join('')}</ul>` : ''}
        ${planLine}`;
    };

    const subtitles = bindCompositionSubtitles(modal, projectId, present,
      () => paintPre(Number(modal.querySelector('#cp-ep').value) || null),
      planner ? id => copy.active() ? null : film?.path(id) : null,
      id => copy.active() ? null : film?.path(id));
    const openModal = () => {
      const err = modal.querySelector('#cp-modal-err');
      err.hidden = true;
      idemKey = requestKey('cp');
      modal.hidden = false;
      modal.querySelector('#cp-ep:enabled, #cp-res')?.focus();
      subtitles.open();
      paintPre(Number(modal.querySelector('#cp-ep')?.value) || null);
    };
    const closeModal = () => { preRequest++; planner?.clear();
      const force = modal.querySelector('[data-force-full]');
      if (force) force.checked=false;
       modal.hidden = true; copy.close(); repeat.close(); };
    bindPreflightLinks(modal, closeModal);
    bindModalDismiss(modal, closeModal);
    modal.querySelector('[data-cp-cancel]').addEventListener('click', () => {
      const issueId = repeat.issueId();
      const episodeId = Number(modal.querySelector('#cp-ep').value);
      closeModal();
      if (issueId && !receipt.pending()) openIssueWork(root, { episodeId, issueId, signal });
    });
    modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(); });
    root.querySelectorAll('[data-new-comp]').forEach((b) => b.addEventListener('click', () => {
      if (receipt.pending()) return showReceipt();
      if (!film || film.ready()) openModal();
    }));
    host?.addEventListener('click', event => {
      if (!event.target.closest('[data-new-comp]') || !currentDetail || !modal.hidden) return;
      if (receipt.pending()) return showReceipt();
      repeat.configure(currentDetail);
      openModal();
    });
    if (host && openId) loadDetail();

    const loadError = root.querySelector('[data-cp-load-error]');
    const resumeRework = async () => {
      const retry = loadError.querySelector('button');
      if (retry.disabled || !modal.hidden || !present()) return;
      if (receipt.pending()) return showReceipt();
      retry.disabled = true;
      try {
        const { source, row } = await loadReworkSource(returnTo, signal);
        if (!present() || !modal.hidden || receipt.pending() || source.episode_id !== store.currentEpisodeId) return;
        loadError.hidden = true;
        repeat.configure(source, row);
        openModal();
      } catch (error) {
        if (!present()) return;
        loadError.querySelector('span').textContent = error.message || '读取原版失败。';
        loadError.hidden = false;
      } finally { retry.disabled = false; }
    };
    if (['production-check','audio-mix'].includes(returnTo?.origin) && returnTo.projectId === projectId
        && returnTo.episodeId === store.currentEpisodeId && store.can('job:submit')) {
      if (receipt.pending()) showReceipt();
      else if (Number(modal.querySelector('#cp-ep').value) === returnTo.episodeId) {
        modal.querySelector('#cp-mode').value = returnTo.mode === 'animatic' ? 'animatic' : 'standard';
        openModal();
      }
    }
    if (returnTo?.origin === 'issue-compose' && returnTo.projectId === projectId
        && returnTo.episodeId === store.currentEpisodeId && store.can('job:submit')) {
      loadError.querySelector('button').onclick = resumeRework;
      void resumeRework();
    }
    // 换集要重跑检查：阻塞项是按集算的，留着上一集的结论会指错地方
    modal.querySelector('#cp-ep')?.addEventListener('change', (e) => {
      modal.querySelector('#cp-modal-err').hidden = true;
      subtitles.open();
      paintPre(Number(e.target.value) || null);
    });
    modal.querySelector('#cp-mode').addEventListener('change', () => {
      modal.querySelector('#cp-modal-err').hidden = true;
      paintPre(Number(modal.querySelector('#cp-ep').value) || null);
    });
    modal.querySelector('[data-cp-ok]').addEventListener('click', async () => {
      const err = modal.querySelector('#cp-modal-err');
      const episodeId = Number(modal.querySelector('#cp-ep').value);
      if (copy.active() && !preState) {
        err.textContent = '请等副本差异核对完成，若读取失败请重新打开。';
        err.hidden = false;
        return;
      }
      if (!episodeId) {
        return fieldError(modal.querySelector('#cp-ep'), '先选一集。', err);
      }
      if (subtitles.busy()) {
        err.textContent = '请等字幕操作完成后再合成。';
        err.hidden = false;
        return;
      }
      if (preState?.status === '阻塞') {
        err.textContent = '合成前检查有阻塞项：' + preState.items
          .filter((i) => i.level === '阻塞').map((i) => i.text).join('；');
        err.hidden = false;
        return;
      }
      const submit = modal.querySelector('[data-cp-ok]');
      if (submit.disabled) return;
      submit.disabled = true;
      const cancel = modal.querySelector('[data-cp-cancel]');
      cancel.disabled = true;
      const submittedKey = idemKey;
      try {
        const submission = draft();
        if (submission.cut_copy) submission.cut_copy.expected_digest = preState.digest;
        else if (planner) {
          const digest=planner.digest(submission);
          if (!digest) {
            err.textContent = '请先核对本次合成范围，等待试算完成后再提交。';
            err.hidden = false;
            modal.querySelector('[data-film-plan]').scrollIntoView({block:'center'});
            planner.update();
            return;
          }
          submission.expected_timeline=digest;
        }
        if (!receipt.begin(submittedKey, episodeId)) {
          closeModal();
          showReceipt();
          return;
        }
        const view = await api.createComposition(projectId, { ...submission, idempotency_key: submittedKey })
          .finally(() => receipt.sent(submittedKey));
        if (!present() || modal.hidden || submittedKey !== idemKey) return;
        if (view.project_id !== projectId || view.episode_id !== episodeId || !view.job_id) {
          throw new Error('回执与本次提交不符');
        }
        receipt.clear(submittedKey);
        closeModal();
        gotoEntry({ module: 'composition', sub: 0, param: view.id, project_id: projectId, episode_id: episodeId });
      } catch (e) {
        if (!present() || modal.hidden || submittedKey !== idemKey) return;
        if (e.status >= 400 && e.status < 500 && e.status !== 408) {
          receipt.clear(submittedKey);
        } else {
          // POST 可能已入队。只读查回，不能因回包丢失自动再发一条任务。
          closeModal();
          showReceipt();
          await receipt.find();
          return;
        }
        // 前置检查的原话（哪几镜缺片／未审）留在弹窗里，不让人关了再猜
        if (copy.active() || planner) paintPre(episodeId);
        err.textContent = e.message || '没发起成功。';
        err.hidden = false;
      } finally {
        submit.disabled = cancel.disabled = false;
      }
    });
  },
};
