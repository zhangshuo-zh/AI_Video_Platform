/** 字幕生成与下载只依赖分镜和台词。能否烧录独立决定合成时提交的路径。 */
import { api } from '../api.js';
import { escapeHtml, fmtBytes } from '../util.js';

function subtitleHtml(state, fillMissing, episodeLabel) {
  const burn = state.subtitle_supported;
  const items = state.items || [];
  const options = items.map(s => {
    const name = s.name.replace(/^([a-f0-9]{8})[a-f0-9]{24}(\.(?:srt|vtt))$/i, '$1$2');
    const description = s.path === state.generated_path
      ? `本次生成 · ${episodeLabel} · ${fillMissing ? '含分镜描述' : '台词与旁白'}`
      : `${s.modified_at} · ${name}`;
    return `<option value="${escapeHtml(s.path)}">${escapeHtml(description)} · ${fmtBytes(s.bytes)}</option>`;
  }).join('');
  const selector = burn ? 'cp-sub' : 'cp-sub-library';
  return `<label class="modal-label" for="${selector}">${burn ? '字幕（可选）' : '外挂字幕（仅下载）'}</label>
    ${burn ? '' : '<select hidden disabled id="cp-sub"><option value=""></option></select>'}
    <select class="ctl" id="${selector}" data-sub-selection ${!burn && !items.length ? 'disabled' : ''}>
      <option value="">${burn ? '不用字幕' : items.length ? '选择要下载的字幕文件' : '尚无字幕文件'}</option>${options}
    </select>
    <div class="row cp-srt-tools">
      <button class="btn xs primary" id="cp-sub-auto" type="button">生成 SRT</button>
      <label class="row u-gap-6"><input type="checkbox" id="cp-sub-fill" ${fillMissing ? 'checked' : ''}>无台词时补分镜描述</label>
      <a class="btn xs" data-sub-download download hidden></a>
      ${burn ? `<label class="btn xs cp-srt-upload">上传 .srt／.vtt
        <input type="file" id="cp-sub-file" accept=".srt,.vtt" hidden>
      </label>` : ''}
      ${items.length ? '<button class="btn xs" data-cp-sub-del type="button" disabled>删除所选</button>' : ''}
    </div>
    <p class="hint cp-srt-hint">默认只用台词与旁白，按分镜时长对齐。${burn ? '选中的字幕会烧进画面。'
      : '本机仅能下载字幕，合成时不会烧入画面。'}</p>
    ${!burn && state.ffmpeg_hint ? `<details class="hint cp-srt-hint">
      <summary>如何将字幕烧进画面？</summary>${escapeHtml(state.ffmpeg_hint)}</details>` : ''}`;
}

export function bindCompositionSubtitles(modal, projectId, present, onSelection) {
  const wrap = modal.querySelector('#cp-srt-wrap');
  const error = modal.querySelector('#cp-modal-err');
  const submit = modal.querySelector('[data-cp-ok]');
  let request = 0;
  let fillMissing = false;
  let state;
  let editing = false;
  const active = ticket => ticket === request && present() && modal.isConnected && !modal.hidden;
  const path = () => state?.subtitle_supported ? wrap.querySelector('#cp-sub')?.value || null : null;

  function paint(selected = '') {
    const episodeLabel = modal.querySelector('#cp-ep').selectedOptions[0]?.textContent.split('·')[0].trim() || '';
    wrap.innerHTML = subtitleHtml(state, fillMissing, episodeLabel);
    const select = wrap.querySelector('[data-sub-selection]');
    const download = wrap.querySelector('[data-sub-download]');
    const remove = wrap.querySelector('[data-cp-sub-del]');
    const auto = wrap.querySelector('#cp-sub-auto');
    const sync = () => {
      if (remove) remove.disabled = !select.value;
      download.hidden = !select.value;
      if (select.value) {
        download.id = 'cp-sub-download';
        download.href = api.compositionSubtitleUrl(projectId, select.value);
        download.textContent = select.value.toLowerCase().endsWith('.vtt') ? '下载 VTT' : '下载 SRT';
      } else {
        download.removeAttribute('id');
        download.removeAttribute('href');
      }
    };
    select.value = selected;
    sync();
    select.onchange = () => { sync(); if (state.subtitle_supported) onSelection(); };
    wrap.querySelector('#cp-sub-fill').onchange = event => { fillMissing = event.target.checked; };

    async function change(action, choose) {
      if (editing || submit.disabled) return;
      const ticket = ++request;
      editing = wrap.inert = auto.disabled = true;
      wrap.setAttribute('aria-busy', 'true');
      error.hidden = true;
      try {
        const next = await action();
        if (!active(ticket)) return;
        const chosen = choose(next);
        state = next;
        paint(chosen);
        if (state.subtitle_supported) onSelection();
      } catch (e) {
        if (active(ticket)) {
          error.textContent = e.message || '字幕操作失败。';
          error.hidden = false;
        }
      } finally {
        if (active(ticket)) {
          editing = wrap.inert = auto.disabled = false;
          wrap.removeAttribute('aria-busy');
        }
      }
    }

    auto.onclick = () => {
      const episodeId = Number(modal.querySelector('#cp-ep').value);
      if (!episodeId) {
        error.textContent = '请先选择分集。';
        error.hidden = false;
        return;
      }
      change(() => api.generateAutoSubtitles(projectId, episodeId, fillMissing), next => next.generated_path);
    };
    wrap.querySelector('#cp-sub-file')?.addEventListener('change', event => {
      const file = event.target.files?.[0];
      event.target.value = '';
      if (!file) return;
      const known = new Set(state.items.map(s => s.path));
      change(() => api.uploadCompositionSubtitle(projectId, file),
        next => next.items.find(s => !known.has(s.path))?.path || '');
    });
    if (remove) remove.onclick = () => {
      if (select.value) change(() => api.deleteCompositionSubtitle(projectId, select.value), () => '');
    };
  }

  async function open() {
    const ticket = ++request;
    editing = wrap.inert = fillMissing = false;
    wrap.removeAttribute('aria-busy');
    state = null;
    wrap.innerHTML = '<p class="hint">正在读取项目字幕…</p>';
    try {
      const next = await api.compositionSubtitles(projectId);
      if (!active(ticket)) return;
      state = next;
      paint();
    } catch {
      if (!active(ticket)) return;
      wrap.innerHTML = '<p class="hint">项目字幕读取失败。<button type="button" class="btn xs">重试</button></p>';
      wrap.querySelector('button').onclick = open;
    }
  }

  return { open, path, busy: () => editing };
}
