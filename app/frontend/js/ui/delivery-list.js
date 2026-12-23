/** 交付版本以 D 编号，v 专指合成版本。文件集合从服务端实收清单读取。 */
import { escapeHtml as esc, fmtBytes } from '../util.js';
import { api } from '../api.js';

export const profiles = {landscape:'横屏', portrait:'竖屏', square:'方形', review:'审看'};
const number = revision => 'D' + String(revision).padStart(2, '0');

export function differences(current, prior) {
  if (!prior) return '本集首次交付';
  const output = [];
  if (current.composition_id !== prior.composition_id) {
    const old = new Map(prior.shots.map(s => [s.shot_id, s]));
    const changed = current.shots.filter(s => s.sha256 !== old.get(s.shot_id)?.sha256);
    output.push(`v${prior.version} → v${current.version}`);
    if (changed.length) output.push(`换片或新增 · 第 ${changed.map(s => s.seq).join('、')} 镜`);
  }
  const names = m => new Map(m.files.map(item=>[item.path, item.sha256]));
  const a = names(prior), b = names(current);
  const added = [...b.keys()].filter(k=>!a.has(k)).length;
  const removed = [...a.keys()].filter(k=>!b.has(k)).length;
  const changed = [...b.keys()].filter(k=>a.has(k) && a.get(k)!==b.get(k)).length;
  if (added) output.push('新增 '+added+' 份');
  if (removed) output.push('减少 '+removed+' 份');
  if (changed) output.push('内容变化 '+changed+' 份');
  return output.join(' · ') || '文件与上一批一致';
}

const mediaNames = {master:'原始母版', mix:'总混音', original:'原声', sfx:'音效', music:'配乐',
  dialogue:'对白', narration:'旁白', ...profiles};
function mediaName(path) {
  const key = path.split('/').at(-1).split('.')[0];
  return path.startsWith('subtitles/') ? '外挂字幕' : mediaNames[key] || '媒体文件';
}

function details(p) {
  const m = p.manifest;
  const items = m.files.map(item=>`<li><span><b>${mediaName(item.path)}</b> ${esc(item.path)}</span>
    <span>${item.width?item.width+' × '+item.height:item.cues?item.cues+' 条':'48 kHz · 24 bit'}</span>
    <span>${fmtBytes(item.bytes)}</span>
    <span>${item.duration_ms?(item.duration_ms/1000).toFixed(3)+' 秒':'—'}</span>
    <details><summary>SHA-256 · ${esc(item.sha256.slice(0,12))}…</summary><code>${esc(item.sha256)}</code></details></li>`).join('');
  return `<div class="ship-proof"><p>成片 v${m.version} · 作业 #${m.job_id} · 签字 #${m.sign_id}
    · 质检 ${esc(m.quality.checked_at)}${m.quality.confirmed_at?' · 已复核':''} · 封包账号 #${p.created_by || '已移除'}</p>
    <p>ZIP · SHA-256 <code>${esc(p.sha256)}</code></p><ul>${items}</ul>
    <p>以上媒体另附 manifest.json 和交付清单.txt。分轨从片头对齐，总混音来自母版。</p>
    <details><summary>镜头来源 · ${m.shots.length} 镜</summary>
      <ul>${m.shots.map(s=>`<li><span>第 ${s.seq} 镜</span><span>作业 #${s.job_id || '—'}</span>
        <span>${s.duration_ms} ms</span><code>${esc(s.sha256||'—')}</code></li>`).join('')}</ul></details></div>`;
}

export function historyPanel(desk, reveal) {
  const rows = desk.history;
  if (!rows.length) return '<p class="ship-blank">本集还没有交付包。生成后可在这里核对清单和下载历史版本。</p>';
  return rows.map((p,i)=>{
    const m = p.manifest, selected = p.composition_id===desk.composition_id;
    const allowed = selected && !desk.blockers.length && p.present && m.sign_id===desk.sign_id && m.signed_at===desk.signed_at;
    const list = m.options.profiles.map(k=>profiles[k]).join('、');
    return `<article class="ship-batch" data-batch="${p.id}">
      <div class="ship-line"><b class="ship-num">${number(p.revision)}</b>
        <strong>${esc(m.options.label || (m.mode==='animatic'?'动态故事板':'正式成片'))} · v${m.version}</strong>
        <span>母版${list?'、'+list:''} · ${m.files.length} 份媒体 · ${fmtBytes(p.bytes)}</span>
        <time>${esc(p.created_at.replace('T',' '))}</time>
        ${!selected?`<button class="btn sm" data-ship-version="${p.composition_id}">查看来源 v${m.version}</button>`
          : !p.present?'<span class="chip red">归档文件异常</span>'
          : allowed?`<a class="btn sm" data-ship-download="${p.id}" download href="${api.deliveryURL(p.id)}">下载 ${number(p.revision)}</a>`
          : '<span class="chip amber">需核对签字与质检</span>'}</div>
      <details ${reveal===p.id?'open':''}><summary>交付清单 <span>${esc(differences(m, rows[i+1]?.manifest))}</span></summary>
        ${details(p)}</details></article>`;
  }).join('');
}
