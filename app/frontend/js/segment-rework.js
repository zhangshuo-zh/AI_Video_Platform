/** 人看到的是首尾均包含的帧号，服务端统一用从零开始的半开区间。 */
import { api, get, request, send } from './api.js';
import { gotoEntry } from './goto.js';
import { mediaKind, previewMedia } from './media-preview.js';
import { clipForm } from './motion-workbench.js';
import { requestKey } from './request-key.js';
import { shotContext, videoPrompt } from './shot-context.js';
import { store } from './store.js';
import { bindModalDismiss } from './util.js';
import { bindComparison, generationFrames } from './video-forecast.js';
import { releaseMedia } from './video-frames.js';

function segmentForm(plan) {
  return `<div class="sr-layout">
    <section>
      <div class="sr-row"><strong>原片</strong><span class="hint" id="sr-info"></span></div>
      <video id="sr-source" controls playsinline preload="auto" aria-label="原片"></video>
      <div class="sr-track"><div></div></div>
      <div class="sr-row"><span id="sr-position"></span>
        <button class="btn xs" id="sr-previous">上一帧</button><button class="btn xs" id="sr-next">下一帧</button>
        <button class="btn xs" id="sr-preview">播放选段</button>
      </div>
      <div class="sr-pair">
        <label>起始帧 <input class="ctl" id="sr-in" type="number" min="1"><button class="btn sm" id="sr-set-in" type="button">以当前帧开始</button></label>
        <label>结束帧 <input class="ctl" id="sr-out" type="number" min="1"><button class="btn sm" id="sr-set-out" type="button">以当前帧结束</button></label>
      </div>
      <div class="sr-row"><strong id="sr-range" role="status"></strong><button class="btn sm" id="sr-anchors">提取首尾帧</button></div>
      ${clipForm(plan)}
      <div id="sr-images" hidden>
        <div class="sr-pair"><a download><img alt="选段首帧">下载首帧</a><a download><img alt="选段尾帧">下载尾帧</a></div>
        <button class="btn" id="sr-generate">用首尾帧生成片段 →</button>
      </div>
    </section>
    <section>
      <div data-sr-forecast></div>
      <strong>补拍片段</strong>
      <select class="ctl" aria-label="补拍来源" id="sr-candidate"><option value="">从本机上传</option></select>
      <input class="ctl" id="sr-file" type="file" accept="video/mp4,.mp4" aria-label="上传补拍片段">
      <div id="sr-clip"></div><div class="hint" id="sr-clip-info"></div>
      <p class="hint">使用与原片同帧率的 H.264 MP4。保留原片全部音轨，忽略补拍音轨。区间外的画面逐帧校验。</p>
      <label class="sr-fit"><input type="checkbox" id="sr-trim"> 允许从补拍片尾裁掉多出的 1–4 帧</label>
      <p class="hint">上传后由后台拼接，可离开页面。原片和签字保留，新版需重新审核。</p>
      <button class="btn primary" id="sr-replace" disabled>确认替换并送审</button>
    </section>
  </div>`;
}

export async function openSegmentRework(root, { shot, job, index, time, playback, resume, signal, refreshSplices }) {
  if (signal.aborted || root.querySelector('.sr-dialog')) return;
  const modal = document.createElement('div');
  modal.className = 'modal sr-dialog';
  modal.hidden = true;
  modal.innerHTML = `<div class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="sr-title">
    <div class="modal-head neutral"><strong id="sr-title">局部返工 · 第 ${shot.setting.seq} 镜 · #${job.job_id}</strong>
      <button class="btn sm" id="sr-close">关闭</button></div>
    <div class="modal-body"></div><div class="sr-status" role="status" aria-live="polite">正在读取原片帧率和版本…</div></div>`;
  const q = sel => modal.querySelector(sel);
  const body = q('.modal-body'), status = q('.sr-status');
  const url = `/api/shots/${shot.shot_id}/segment-rework`;
  const target = { job_id: job.job_id, artifact_index: index,
    expected_artifact_version: job.artifact_version, expected_revision: shot.setting.revision };
  const lifetime = new AbortController();
  const opts = { signal: lifetime.signal, timeoutMs: 180000 };
  let preview, locked = false, stop = null;
  const active = () => !lifetime.signal.aborted && modal.isConnected && store.currentId === shot.project_id;
  function close() {
    if (locked && !signal.aborted) return;
    lifetime.abort();
    signal.removeEventListener('abort', close);
    preview?.abort();
    modal.querySelectorAll('video').forEach(releaseMedia);
    modal.hidden = true;
    modal.remove();
  }
  function message(text = '', error = false) {
    status.classList.toggle('sr-error', error);
    status.textContent = text;
  }
  function lock(value) {
    locked = value;
    q('#sr-close').disabled = value;
    body.inert = value;
  }
  signal.addEventListener('abort', close, { once: true });
  root.querySelectorAll('video').forEach(video => video.pause());
  root.append(modal);
  bindModalDismiss(modal, close);
  q('#sr-close').onclick = close;
  modal.hidden = false;
  let info;
  try {
    info = await get(`${url}?${new URLSearchParams(target)}`, opts);
    if (!active()) return;
    if (resume && (resume.source_sha256 !== info.source_sha256 ||
        Object.keys(target).some(k => target[k] !== resume[k]))) {
      throw new Error('原片或镜头已更新，请关闭窗口并重新选段。');
    }
  } catch (e) { if (active()) message(e.message, true); return; }
  message();
  body.innerHTML = segmentForm(shot.video_plan);
  const { fps, frame_count: total, width, height, replacement_jobs: jobs } = info;
  const source = q('#sr-source'), first = q('#sr-in'), last = q('#sr-out');
  const candidate = q('#sr-candidate'), file = q('#sr-file'), trim = q('#sr-trim');
  const clipHost = q('#sr-clip'), replace = q('#sr-replace');
  const clipInfo = q('#sr-clip-info');
  let anchors, ready = false, key, token = 0;
  const frameAt = t => Math.min(total, Math.max(1, Math.floor(t * fps + 1e-6) + 1));
  const markIn = () => first.valueAsNumber - 1;
  const markOut = () => last.valueAsNumber;
  const count = () => markOut() - markIn();
  const valid = () => Number.isInteger(markIn()) && Number.isInteger(markOut()) &&
    markIn() >= 0 && markOut() <= total && count() > 0;
  const range = () => ({ ...target, source_sha256: info.source_sha256, start_frame: markIn(), end_frame: markOut() });
  const selected = () => candidate.value ? jobs[Number(candidate.value)] : null;
  const clipMatches = () => !selected() ||
    (selected().start_frame === markIn() && selected().end_frame === markOut());
  function buttons() {
    replace.disabled = !valid() || !ready || !clipMatches();
    q('#sr-anchors').disabled = q('#sr-preview').disabled = !valid();
    replace.textContent = valid() ? `替换 ${count()} 帧并送审新版` : '请核对帧号';
  }
  function seek(frame) {
    stop = null;
    source.pause();
    source.currentTime = (Math.max(1, Math.min(frame, total)) - 0.5) / fps;
  }
  const forecast = bindComparison(q('[data-sr-forecast]'), shot.project_id, info, lifetime.signal);
  function update() {
    forecast(valid() ? count() : 0);
    token++;
    key = anchors = null;
    stop = null;
    q('#sr-images').hidden = true;
    const track = q('.sr-track div');
    track.style.width = valid() ? `${100 * count() / total}%` : '0';
    track.style.marginLeft = valid() ? `${100 * markIn() / total}%` : '0';
    q('#sr-range').textContent = valid()
      ? `${count()} 帧 · ${(markIn() / fps).toFixed(3)}–${(markOut() / fps).toFixed(3)} 秒`
      : `请输入 1–${total} 的整数，结束帧须大于或等于起始帧`;
    if (!clipMatches()) message('所选区间与补拍作业不一致。请重选片段或改用本机文件。', true);
    else message();
    buttons();
  }
  function position() {
    if (stop != null && source.currentTime >= stop) seek(Math.round(stop * fps));
    q('#sr-position').textContent = `第 ${frameAt(source.currentTime)} / ${total} 帧`;
  }
  function previewClip() {
    key = null;
    preview?.abort();
    preview = new AbortController();
    clipHost.querySelectorAll('video').forEach(releaseMedia);
    clipHost.replaceChildren();
    clipInfo.textContent = '';
    ready = false;
    message();
    const current = selected();
    file.hidden = !!current;
    buttons();
    if (current) {
      first.value = current.start_frame + 1;
      last.value = current.end_frame;
      update();
      seek(first.valueAsNumber);
      const video = document.createElement('video');
      video.controls = video.playsInline = true;
      video.onloadeddata = () => { ready = true; buttons(); };
      video.onerror = () => { ready = false; buttons(); message('无法读取补拍片段，请核对作业。', true); };
      video.src = api.jobArtifactUrl(current.job_id, current.artifact_index);
      clipHost.append(video);
    } else if (file.files.length) {
      const item = file.files[0];
      if (mediaKind(item) !== 'video') return message('请选择 MP4 文件。', true);
      previewMedia(item, preview.signal, {
        host: clipHost,
        ready(data) {
          clipInfo.textContent = `${data.width} × ${data.height} · ${data.duration.toFixed(3)} 秒`;
          ready = true;
          if (data.width !== width || data.height !== height) {
            clipInfo.textContent += ' · 尺寸不同，将等比缩放并居中裁切至原片画幅。';
          }
          buttons();
        },
        fail(err) { if (err.name !== 'AbortError') message(err.message, true); },
      });
    }
  }
  q('#sr-info').textContent = `${width} × ${height} · ${Number(fps.toFixed(3))} fps · ${total} 帧`;
  first.max = last.max = total;
  const exact = Number.isInteger(playback?.startFrame) && Number.isInteger(playback.endFrame)
    && Math.abs(playback.fps - fps) < .0001 && playback.startFrame >= 0 && playback.endFrame <= total
    && playback.startFrame < playback.endFrame;
  first.value = resume ? resume.start_frame + 1 : exact ? playback.startFrame + 1 : frameAt(playback?.start ?? time);
  last.value = resume?.end_frame ?? (exact ? playback.endFrame : playback?.end > playback?.start
    ? Math.max(+first.value, Math.min(total, Math.ceil(playback.end * fps))) : total);
  source.onloadedmetadata = () => seek(+first.value);
  source.ontimeupdate = source.onseeked = position;
  source.src = api.jobArtifactUrl(job.job_id, index);
  for (const field of [first, last]) {
    field.oninput = update;
    field.onchange = () => { if (valid()) seek(field.valueAsNumber); };
  }
  q('#sr-previous').onclick = () => seek(frameAt(source.currentTime) - 1);
  q('#sr-next').onclick = () => seek(frameAt(source.currentTime) + 1);
  q('#sr-set-in').onclick = () => { first.value = frameAt(source.currentTime); update(); };
  q('#sr-set-out').onclick = () => { last.value = frameAt(source.currentTime); update(); };
  q('#sr-preview').onclick = () => {
    source.currentTime = markIn() / fps;
    stop = markOut() / fps;
    source.play().catch(e => message(e.message, true));
  };
  q('#sr-save-motion')?.addEventListener('click', async () => {
    if (!valid() || count() < 2) return message('请至少选择两帧有效画面。', true);
    const label = q('#sr-label').value.trim();
    if (!label) return message('请为动作片段命名。', true);
    lock(true);
    try {
      await send('POST', url + '/motions', { ...range(), label, code: q('#sr-cue').value,
        purpose: q('#sr-purpose').value }, opts);
      if (active()) message('已收藏到项目动作库，可在待生成镜头中查看。');
    } catch (e) {
      if (active()) message(e.message, true);
    } finally {
      if (active()) lock(false);
    }
  });
  q('#sr-anchors').onclick = async () => {
    const seq = ++token;
    const btn = q('#sr-anchors');
    btn.disabled = true;
    message('正在提取所选区间的首尾帧…');
    try {
      const result = await send('POST', url + '/anchors', range(), opts);
      if (!active() || seq !== token) return;
      anchors = result;
      q('#sr-images').hidden = false;
      modal.querySelectorAll('#sr-images a').forEach((link, i) => {
        link.href = link.querySelector('img').src = i ? anchors.last_frame_url : anchors.first_frame_url;
      });
      q('#sr-images').scrollIntoView({ block: 'nearest' });
      message('可下载两帧交给外部模型，或到生成中心补拍。');
    } catch (e) { if (active() && seq === token) message(e.message, true); }
    finally { if (active() && seq === token) buttons(); }
  };
  q('#sr-generate').onclick = () => {
    if (!anchors || !valid()) return;
    const context = shotContext(shot, store.current);
    context.setting = { ...context.setting, duration: Number((count() / fps).toFixed(3)) };
    const params = { image: anchors.first_frame_image, last_frame_image: anchors.last_frame_image,
      width, height, fps, frames: generationFrames(count()) };
    const jobPrefill = { capability: 'video', projectId: shot.project_id, episodeId: shot.episode_id,
      params, prompt: videoPrompt(context), requireReferenceImage: true, requireLastFrame: true,
      segmentSource: { shot_id: shot.shot_id, ...range() } };
    if (gotoEntry({ module: 'generate', project_id: shot.project_id, episode_id: shot.episode_id, jobPrefill })) close();
  };
  jobs.forEach((j, i) => candidate.add(new Option(`#${j.job_id} · 第 ${j.start_frame + 1}–${j.end_frame} 帧`, String(i))));
  candidate.hidden = !jobs.length;
  candidate.onchange = file.onchange = previewClip;
  trim.onchange = () => { key = null; };
  replace.onclick = async () => {
    if (!active() || locked || replace.disabled) return;
    const form = new FormData();
    key ||= requestKey('segment');
    const fields = { ...range(), request_key: key, fit: trim.checked ? 'trim_tail' : 'strict' };
    const current = selected();
    if (current) Object.assign(fields, { replacement_job_id: current.job_id,
      replacement_artifact_index: current.artifact_index, replacement_artifact_version: current.artifact_version });
    else form.append('file', file.files[0]);
    for (const [name, value] of Object.entries(fields)) form.append(name, value);
    lock(true);
    message('正在保存补拍片段并提交后台任务…');
    try {
      await request(url + '/replace', { method: 'POST', body: form, signal: opts.signal }, opts);
      if (!active()) return;
      lock(false);
      close();
      await refreshSplices?.();
      root.querySelector('.sw-splices')?.scrollIntoView({ block: 'nearest' });
    } catch (e) {
      if (active()) {
        lock(false);
        if (!e.status) refreshSplices?.();
        message(e.message, true);
      }
    }
  };
  position();
  update();
  if (resume?.candidate) {
    const i = jobs.findIndex(j => j.job_id === resume.candidate);
    if (i < 0) message('这条片段已不可用，请核对来源或重新上传。', true);
    else { candidate.value = String(i); previewClip(); }
  }
}
