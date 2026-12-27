/** 字幕生成与下载只依赖分镜和台词。能否烧录独立决定合成时提交的路径。 */
import { api } from '../api.js';
import { escapeHtml, fmtBytes } from '../util.js';

function subtitleHtml(state, fillMissing, episodeLabel, desktop, uploaded) {
  const burn = state.subtitle_supported;
  const items = state.items || [];
  const options = items.map(s => {
    const name = s.name.replace(/^([a-f0-9]{8})[a-f0-9]{24}(\.(?:srt|vtt))$/i, '$1$2');
    const description = s.path === state.generated_path
      ? (uploaded ? `本次上传 · ${name}` : `本次生成 · ${episodeLabel} · ${fillMissing ? '含分镜描述' : '台词与旁白'}`)
      : `${s.modified_at} · ${name}`;
    return `<option value="${escapeHtml(s.path)}">${escapeHtml(description)} · ${fmtBytes(s.bytes)}</option>`;
  }).join('');
  const selector = burn ? 'cp-sub' : 'cp-sub-library';
  return `<label class="modal-label" for="${selector}">${desktop ? '工程字幕' : burn ? '字幕（可选）' : '外挂字幕（仅下载）'}</label>
    ${burn ? '' : '<select hidden disabled id="cp-sub"><option value=""></option></select>'}
    <select class="ctl" id="${selector}" data-sub-selection ${!burn && !items.length ? 'disabled' : ''}>
      <option value="">${desktop ? '按本集自动生成随包字幕' : burn ? '不用字幕' : items.length ? '选择要下载的字幕文件' : '尚无字幕文件'}</option>${options}
    </select>
    ${desktop && burn ? '<label><input type="checkbox" data-burn> 将所选文件烧进画面（整片重算）</label>' : ''}
    <div class="row cp-srt-tools">
      <button type="button" class="btn xs" data-use-film-sub hidden></button>
      <button class="btn xs primary" id="cp-sub-auto" type="button">生成 SRT</button>
      <label class="row u-gap-6"><input type="checkbox" id="cp-sub-fill" ${fillMissing ? 'checked' : ''}>无台词时补分镜描述</label>
      <a class="btn xs" data-sub-download download hidden></a>
      ${burn || desktop ? `<label class="btn xs cp-srt-upload">上传 .srt／.vtt
        <input type="file" id="cp-sub-file" accept=".srt,.vtt" hidden>
      </label>` : ''}
      ${items.length ? '<button class="btn xs" data-cp-sub-del type="button" disabled>删除所选</button>' : ''}
    </div>
    <div class="cp-sub-mode" data-sub-output role="status"></div>
    <p class="hint cp-srt-hint">默认只用台词与旁白，按分镜时长对齐。${desktop ? (burn ? '默认以独立 SRT 随包，勾选后改为烧录。' : '本机不支持烧录，所选文件作为独立 SRT 随工程包交付。') : burn ? '选中的字幕会烧进画面。'
      : '本机仅能下载字幕，合成时不会烧入画面。'}</p>
    ${!burn && state.ffmpeg_hint ? `<details class="hint cp-srt-hint">
      <summary>如何将字幕烧进画面？</summary>${escapeHtml(state.ffmpeg_hint)}</details>` : ''}`;
}

export function bindCompositionSubtitles(modal, projectId, present, onSelection, initial, currentFile) {
  const desktop = !!initial;
  const wrap = modal.querySelector('#cp-srt-wrap');
  const error = modal.querySelector('#cp-modal-err');
  const submit = modal.querySelector('[data-cp-ok]');
  let request = 0;
  let fillMissing = false;
  let state;
  let editing = false;
  const active = ticket => ticket === request && present() && modal.isConnected && !modal.hidden;
  const selection = () => wrap.hidden ? null : wrap.querySelector('[data-sub-selection]')?.value || null;
  const burnPath = () => state?.subtitle_supported ? wrap.querySelector('#cp-sub')?.value || null : null;
  const path = () => wrap.hidden || (desktop && !wrap.querySelector('[data-burn]')?.checked) ? null : burnPath();
  const sidecar = () => desktop && !path() ? selection() : null;

  function paint(selected = '', uploaded = false) {
    const episodeLabel = modal.querySelector('#cp-ep').selectedOptions[0]?.textContent.split('·')[0].trim() || '';
    wrap.innerHTML = subtitleHtml(state, fillMissing, episodeLabel, desktop, uploaded);
    const select = wrap.querySelector('[data-sub-selection]');
    const download = wrap.querySelector('[data-sub-download]');
    const remove = wrap.querySelector('[data-cp-sub-del]');
    const auto = wrap.querySelector('#cp-sub-auto');
    const burn = wrap.querySelector('[data-burn]');
    const file = currentFile?.(Number(modal.querySelector('#cp-ep').value));
    const useFile = wrap.querySelector('[data-use-film-sub]');
    const output = wrap.querySelector('[data-sub-output]');
    const available = file && state.items.some(item=>item.path===file);
    useFile.textContent = desktop ? '恢复工作版选择' : state.subtitle_supported ? '烧录工作版字幕' : '选择工作版字幕下载';
    useFile.onclick = () => {
      if (!available) return;
      select.value=file;
      select.dispatchEvent(new Event('change',{bubbles:true}));
    };
    if (burn) burn.onchange = () => { sync(); onSelection(); };
    const sync = () => {
      if (burn) {
        burn.disabled=!select.value;
        if (!select.value) burn.checked=false;
      }
      if (remove) remove.disabled = !select.value;
      useFile.hidden = !available || file===select.value;
      const same = file===select.value && !!file;
      output.textContent = select.value
        ? (same?'已选工作版字幕 · ':'') + (path()?'烧进画面 · 整片重算':desktop?'独立字幕随工程包交付':'仅供下载 · 不烧入画面')
        : desktop ? '自动随包 · 不烧入画面' : '未选择字幕文件';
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
    select.onchange = () => { sync(); if (desktop || state.subtitle_supported) onSelection(); };
    wrap.querySelector('#cp-sub-fill').onchange = event => { fillMissing = event.target.checked; };

    async function change(action, choose, uploaded = false) {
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
        paint(chosen,uploaded);
        if (desktop || state.subtitle_supported) onSelection();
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
        next => next.generated_path || next.items.find(s => !known.has(s.path))?.path || '', true);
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
      const original=initial?.(Number(modal.querySelector('#cp-ep').value));
      paint(original || '');
      if (original && original!==selection()) {
        error.hidden=false;
        error.textContent='工作版选定的字幕已不在项目库内，请重新核对字幕选择。';
      }
      if (desktop) onSelection();
    } catch {
      if (!active(ticket)) return;
      wrap.innerHTML = '<p class="hint">项目字幕读取失败。<button type="button" class="btn xs">重试</button></p>';
      wrap.querySelector('button').onclick = open;
    }
  }

  return { open, path, sidecar, busy: () => editing || (desktop && !state && !wrap.hidden) };
}
