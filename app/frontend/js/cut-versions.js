import { useOutputSettings } from './composition-settings.js';
import { api } from './api.js';
import { clipSeconds } from './cut-player.js';
import { store } from './store.js';
import { escapeHtml } from './util.js';
import { filmCompare } from './film-compare.js';
import { gotoEntry } from './goto.js';

const trans = { cut: '直切', crossfade: '叠化', fade_black: '淡黑' };
function clipText(s) {
  return s ? `#${s.job_id ?? '静帧'}${s.index == null ? '' : ' · 第 ' + (s.index + 1) + ' 件'}，${clipSeconds(s.in_ms)} 至 ${s.out_ms ? clipSeconds(s.out_ms) : '片尾'}，${trans[s.transition] || '直切'}` : '无';
}

function differences(data, label, jump, locate = false) {
  if (data.blocking.length) return `<div class="bar warn">${escapeHtml(label)}暂不可合成 · ${escapeHtml(data.blocking.join('，'))}</div>`;
  const ms = data.duration_delta_ms;
  const timing = ms ? (ms < 0 ? '缩短 ' : '延长 ') + clipSeconds(Math.abs(ms)) : '时长不变';
  const fields = [data.subtitles_changed && '字幕', data.audio_changed && '音轨或起点',
    data.mix_changed && '混音', data.output_changed && '输出设置'].filter(Boolean);
  return `<div class="cut-row"><b data-cut-summary>${escapeHtml(label)} · ${data.shots.length} 镜变化 · ${timing}</b>
    ${fields.length ? `<span class="hint">${fields.join('、')}有变化</span>` : ''}</div>
    ${data.cuts.length ? `<div class="hint">建议复核切点　${data.cuts.map(([a,b]) => `${a} → ${b}`).join('　')}</div>` : ''}
    <ul class="cut-diffs">${data.shots.map(row => `<li data-diff-shot="${row.shot_id}">
      <div class="cut-row"><b>第 ${(row.after || row.before).seq} 镜 · ${escapeHtml(row.reasons.join('、'))}</b>
      ${locate && row.before ? `<button class="btn xs" data-fp-locate="${row.shot_id}">定位本版</button>` : ''}
      ${jump && row.after ? `<button class="btn xs" data-diff-go="${row.shot_id}" data-work-job="${row.after.job_id || ''}">看相邻镜</button>` : ''}</div>
      <div class="hint">${escapeHtml(clipText(row.before))} → ${escapeHtml(clipText(row.after))}</div>
    </li>`).join('')}</ul>`;
}

export function mountVersions(root, d, signal, onCopy) {
  const panel = root.querySelector('[data-cut-compare]');
  if (!panel) return;
  const list = [...root.querySelectorAll('tr[data-cut-episode]')].filter(row =>
    Number(row.dataset.cutEpisode) === d.episode_id && Number(row.dataset.cutId) !== d.id);
  panel.innerHTML = `<div class="cut-row">
      <strong data-cut-origin>第 ${d.version} 版</strong>
      <label>对照 <select class="ctl sm" aria-label="选择对照版本" data-cut-other>
        <option value="">当前工作版</option>
        ${list.map(row => `<option value="${row.dataset.cutId}" data-version="${row.dataset.cutVersion}" data-job="${row.dataset.fcJob || ''}" data-playable="${row.dataset.fcStatus === 'succeeded'}">第 ${row.dataset.cutVersion} 版</option>`).join('')}
      </select></label>
      <button type="button" class="btn xs" data-cut-reload>刷新</button>
      <button type="button" class="btn sm" data-fp-compare hidden>画面对比</button>
      ${store.can('job:submit') ? '<button class="btn sm primary" data-cut-copy hidden>复制为工作版</button>' : ''}
    </div><p class="hint" data-fp-info role="status"></p><div data-cut-results role="status"></div>`;
  const other = panel.querySelector('[data-cut-other]');
  const copy = panel.querySelector('[data-cut-copy]');
  const out = panel.querySelector('[data-cut-results]');
  if (d.timeline?.shots?.length) filmCompare(panel,d,signal);
  let epoch = 0;
  async function refresh() {
    const run = ++epoch;
    const id = Number(other.value);
    if (copy) {
      copy.hidden = true;
      copy.onclick = null;
    }
    out.textContent = '核对选片、切点与声音…';
    try {
      const result = await api.compareComposition(d.id, id ? { other_id: id } : {}, { signal });
      if (signal.aborted || epoch !== run || !panel.isConnected || store.currentId!==d.project_id) return;
      if (result.version!==d.version) throw new Error('当前版本已变化，请重新打开成片。');
      panel.querySelector('[data-cut-origin]').textContent = `第 ${d.version} 版 · ${result.signed ? '已签' : '未签'}`;
      out.innerHTML = differences(result, id ? other.selectedOptions[0].textContent : '工作版', !id, true);
      if (!id && !result.blocking.length && (result.mix_changed || result.output_changed)) {
        out.insertAdjacentHTML('beforeend', '<div class="hint">工作版按普通新建的默认参数对照。复制时沿用本版输出设置和混音。</div>');
      }
      if (copy && result.signed && d.timeline.schema === 2) {
        copy.hidden = false;
        copy.onclick = () => {
          if (run === epoch && !signal.aborted && panel.isConnected && store.currentId===d.project_id && store.can('job:submit'))
            onCopy(d, id ? [] : result.shots || []);
        };
      }
    } catch (err) {
      if (run === epoch && !signal.aborted) out.textContent = `${err.message} 可点刷新重新核对。`;
    }
  }
  panel.querySelector('[data-cut-reload]').onclick = other.onchange = refresh;
  panel.onclick = e => {
    const btn = e.target.closest('[data-diff-go]');
    if (btn) gotoEntry({ module: 'shot', shot_id: Number(btn.dataset.diffGo), project_id: d.project_id,
      episode_id: d.episode_id, job_id: Number(btn.dataset.workJob) || undefined, focus: 'cut' });
  };
  refresh();
}

// 副本仅存在于本次新建弹窗。取消后恢复普通新建的表单值，不改分镜或签字。
export function copyEditor(modal, precheck) {
  const q = selector => modal.querySelector(selector);
  const section = q('[data-copy-form]');
  const size = q('#cp-res'), foley = q('#cp-foley');
  let source = null, settings;
  const useTitles = () => Boolean(q('[data-copy-titles]')?.checked);
  function configure(d, changes) {
    settings = useOutputSettings(modal, d);
    source = d;
    const selected = new Set(changes.map(s => s.shot_id));
    foley.closest('label').hidden = true;
    q('#cp-modal-title').textContent = `从第 ${d.version} 版复制 · 新建成片`;
    section.hidden = false;
    section.innerHTML = `<b>保留第 ${d.version} 版，勾选要替换为当前工作版的镜头</b>
      <div class="hint">未勾选的镜头沿用原片、剪点和转场。提交后另存新版，不修改分镜。</div>
      <div class="cut-options">${d.timeline.shots.map(s => `<label><input type="checkbox" data-copy-shot="${s.shot_id}"
        ${selected.has(s.shot_id) ? 'checked' : ''}> 第 ${s.seq} 镜</label>`).join('')}</div>
      <div class="cut-row">
        <button class="btn xs" data-copy-none>全部沿用原版</button>
        <label><input data-copy-audio type="checkbox" checked> 沿用原版音轨</label>
        <label><input data-copy-titles type="checkbox" checked> 沿用原版${d.subtitles?.length ? '烧录字幕' : '工程字幕'}</label>
        ${d.timeline.foley ? '<label><input data-copy-foley type="checkbox" checked> 沿用原版拟音</label>' : ''}
      </div>
      <div class="hint">对白随镜头移动。原版字幕与拟音保留原时间点，改剪后请核对。拟音时长不符时可取消勾选。</div>`;
    q('#cp-srt-wrap').hidden = true;
    section.onchange = () => {
      q('#cp-srt-wrap').hidden = useTitles();
      precheck();
    };
    q('[data-copy-none]').onclick = () => {
      for (const input of section.querySelectorAll('[data-copy-shot]')) input.checked = false;
      precheck();
    };
  }
  function close() {
    if (!source) return;
    source = null;
    q('#cp-modal-title').textContent = '新建成片';
    section.hidden = true;
    section.replaceChildren();
    settings.restore();
    q('#cp-srt-wrap').hidden = foley.closest('label').hidden = false;
  }

  function augment(body) {
    if (!source) return body;
    const ids = [...section.querySelectorAll('[data-copy-shot]:checked')].map(el => Number(el.dataset.copyShot));
    const params = source.params;
    body = settings.apply(body);
    if (size.value === 'auto') body.width = body.height = null;
    if (!params.audio_gains_db && Object.values(body.audio_gains_db).every(v => !v)) delete body.audio_gains_db;
    return { ...body,
      cut_copy: { base_id: source.id, working_shot_ids: ids, reuse_audio: q('[data-copy-audio]').checked,
        reuse_subtitles: useTitles() },
      subtitle_path: useTitles() ? null : body.subtitle_path,
      foley_revision: q('[data-copy-foley]')?.checked ? source.timeline.foley.revision : null };
  }
  return { configure, close, augment, active: () => Boolean(source),
    preview: data => differences(data, '副本', false) };
}
