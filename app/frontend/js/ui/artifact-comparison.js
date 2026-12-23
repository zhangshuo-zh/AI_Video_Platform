/** 保留清单原下标。媒体只在打开对比时装载，关闭即释放。 */
import { exclusiveAudio } from './audio-playback.js';
import { api } from '../api.js';
import { artifactKind } from '../job-artifacts.js';
import { escapeHtml as esc, openModal, bindModalDismiss } from '../util.js';

export function artifactPreview({ job, items, index }) {
  const item = items?.[index];
  if (!item?.exists) return '';
  const url = esc(api.jobArtifactUrl(job.id, index));
  const name = esc(item.path.split('/').pop());
  const kind = artifactKind(item.path);
  if (kind === 'image') return `<a href="${url}" target="_blank" rel="noopener"><img src="${url}" alt="${name}"></a>`;
  if (kind === 'file') return `<a href="${url}" target="_blank" rel="noopener">查看 ${name} ↗</a>`;
  return `<${kind} controls preload="metadata" playsinline src="${url}" aria-label="${name}"></${kind}>`;
}

function differences(a, b) {
  const values = j => ({ '模型路线': [j.provider_code,j.model_code].join(' / '), '提示词': j.prompt_snapshot,
    ...Object.fromEntries(Object.entries(j.params || {}).map(([k,v]) => ['参数 · ' + k, v])) });
  const left = values(a), right = values(b);
  const keys = [...new Set([...Object.keys(left), ...Object.keys(right)])]
    .filter(k => JSON.stringify(left[k]) !== JSON.stringify(right[k]));
  const cell = v => esc(v === undefined ? '未设置' : typeof v === 'string' ? v : JSON.stringify(v));
  return keys.length ? `<table><caption>输入差异 · ${keys.length} 项</caption><tbody>${keys.map(k =>
    `<tr><th scope="row">${esc(k)}</th><td>${cell(left[k])}</td><td>${cell(right[k])}</td></tr>`).join('')}</tbody></table>`
    : '<p class="hint">模型、提示词与参数相同。</p>';
}

export function showArtifactComparison(root, signal, a, b, describe) {
  const modal = document.createElement('div');
  modal.className = 'modal ui-panel artifact-compare';
  modal.hidden = true;
  modal.innerHTML = `<div class="modal-box wide" role="dialog" aria-modal="true" aria-label="结果对比">
    <div class="modal-head neutral">结果对比</div><div class="modal-body">
    <div class="ac-pair">${[a,b].map((p,i) => `<section><h3>${i ? 'B' : 'A'} · ${describe(p.job)}</h3>
      <div class="ac-media">${artifactPreview(p)}</div></section>`).join('')}</div>
    <div class="ac-tools" hidden><button type="button" class="btn sm">同步播放</button>
      <input type="range" min="0" value="0" step="0.01" aria-label="对齐播放位置"><output></output></div>
    ${differences(a.job, b.job)}</div>
    <div class="modal-foot modal-actions"><button type="button" class="btn primary">关闭对比</button></div></div>`;
  root.append(modal);
  const clips = [...modal.querySelectorAll('video,audio')];
  const stop = () => clips.forEach(c => c.pause());
  const close = () => {
    signal.removeEventListener('abort', close);
    stop();
    modal.hidden = true;
    modal.remove();
  };
  signal.addEventListener('abort', close, { once: true });
  const button = modal.querySelector('.modal-foot button');
  button.onclick = close;
  bindModalDismiss(modal, close);
  openModal(modal, button);
  if (clips.length !== 2) return;
  if (clips.every(clip => clip.tagName === 'AUDIO')) {
    exclusiveAudio(modal, signal);
    const panel = modal.querySelector('.ac-tools');
    panel.replaceChildren();
    panel.hidden = false;
    for (const [index, clip] of clips.entries()) {
      const button = document.createElement('button');
      button.className = 'btn sm';
      button.textContent = '同位置试听 ' + (index ? 'B' : 'A');
      button.onclick = () => {
        const other = clips[1-index];
        other.pause();
        clip.currentTime = other.currentTime < clip.duration ? other.currentTime : 0;
        clip.play().catch(() => { button.textContent = '请使用原生播放器'; });
      };
      panel.append(button);
    }
    return;
  }
  const tools = modal.querySelector('.ac-tools');
  const range = tools.querySelector('input');
  const output = tools.querySelector('output');
  const seek = () => {
    stop();
    clips.forEach(c => { c.currentTime = Number(range.value); });
    output.value = Number(range.value).toFixed(2) + ' 秒';
  };
  for (const clip of clips) {
    clip.muted = true;
    clip.onloadedmetadata = () => {
      const end = Math.min(...clips.map(c => c.duration));
      if (Number.isFinite(end) && end > 0) { tools.hidden = false; range.max = end; }
    };
    clip.onended = stop;
  }
  range.oninput = seek;
  tools.querySelector('button').onclick = async () => {
    seek();
    try { await Promise.all(clips.map(c => c.play())); }
    catch { stop(); output.value = '请分别播放'; }
  };
}
