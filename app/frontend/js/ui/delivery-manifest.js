/** 只展示封包时的实收条目。对照同集紧邻批次，筛选条件不影响比较对象。 */
import { escapeHtml as esc, fmtBytes } from '../util.js';

export const profiles = {landscape:'横屏', portrait:'竖屏', square:'方形', review:'审看'};
const mediaNames = {master:'原始母版', mix:'总混音', original:'原声', sfx:'音效', music:'配乐',
  dialogue:'对白', narration:'旁白', ...profiles};

function diffFiles(current, prior) {
  const remaining = new Map(prior?.files.map(f=>[f.path,f.sha256]));
  const files = current.files.map(item=>{
    const state = !prior ? '' : !remaining.has(item.path) ? '新增'
      : remaining.get(item.path)!==item.sha256 ? '内容变化' : '';
    remaining.delete(item.path);
    return {item,state};
  });
  return {files,removed:[...remaining.keys()]};
}

export function differences(current, prior) {
  if (!prior) return '本集首次交付';
  const output = [];
  if (current.composition_id !== prior.composition_id) {
    const old = new Map(prior.shots.map(s => [s.shot_id, s]));
    const changed = current.shots.filter(s => s.sha256 !== old.get(s.shot_id)?.sha256);
    output.push(`v${prior.version} → v${current.version}`);
    if (changed.length) output.push(`换片或新增 · 第 ${changed.map(s => s.seq).join('、')} 镜`);
  }
  const {files,removed}=diffFiles(current,prior);
  const added=files.filter(f=>f.state==='新增').length;
  const changed=files.filter(f=>f.state==='内容变化').length;
  if (added) output.push('新增 '+added+' 份');
  if (removed.length) output.push('减少 '+removed.length+' 份');
  if (changed) output.push('内容变化 '+changed+' 份');
  return output.join(' · ') || '文件与上一批一致';
}

function digest(value, name) {
  return `<div class="dh-digest">
    <code tabindex="0" title="${esc(value)}">${esc(value)}</code>
    <button type="button" class="btn xs" aria-label="复制${esc(name)}的 SHA-256" data-dh-copy>复制</button></div>`;
}

function media({item,state}) {
  const [type] = item.path.split('/');
  const key = item.path.split('/').at(-1).split('.')[0];
  const label = type==='subtitles'?'外挂字幕':mediaNames[key] || '媒体文件';
  const spec = type==='video' ? `${item.width} × ${item.height} · ${item.has_audio?'有声':'静音'}`
    : type==='subtitles' ? item.cues+' 条' : type==='audio' ? '48 kHz · 24 bit' : '—';
  return `<li data-dh-file="${esc(type)}" data-dh-state="${state}">
    <div><b>${esc(label)}</b>${state?`<small class="dh-change">${state}</small>`:''}
      <span>${esc(item.path)}</span></div>
    <span>${esc(spec)}</span><span>${fmtBytes(item.bytes)}</span>
    <span>${item.duration_ms?(item.duration_ms/1000).toFixed(3)+' 秒':'—'}</span>
    ${digest(item.sha256,item.path)}</li>`;
}

export function manifestPanel(p,prior) {
  const m=p.manifest;
  const {files,removed}=diffFiles(m,prior);
  const groups=[['','全部',files.length], ...[['video','视频'],['audio','音频'],['subtitles','字幕']]
    .map(([key,name])=>[key,name,files.filter(({item})=>item.path.startsWith(key+'/')).length])];
  const changed=files.filter(f=>f.state).length;
  if (changed || removed.length) groups.push(['changes','变动',changed+removed.length]);
  return `<div class="dh-meta">
      <b>封包时</b><span>作业 #${m.job_id}</span><span>签字 #${m.sign_id}</span>
      <span>质检 ${esc(m.quality.checked_at)}${m.quality.confirmed_at?' · 已复核':''}</span>
      <span>封包账号 ${p.created_by?'#'+p.created_by:'已移除'}</span>
    </div>
    <div class="dh-sum"><b>ZIP · SHA-256</b>${digest(p.sha256,'交付包')}
      <button type="button" class="btn sm" data-dh-check aria-expanded="false">比对摘要</button></div>
    <div class="dh-verify" hidden><input class="ctl" type="text" data-dh-verify maxlength="128"
        placeholder="粘贴下载后计算的 ZIP 文件 SHA-256" autocomplete="off" spellcheck="false"
        aria-label="本地 ZIP 文件的 SHA-256"><span role="status" data-dh-result></span></div>
    <div class="dh-filter" role="group" aria-label="按媒体类型查看">${groups.filter(([, ,n])=>n).map(([key,name,n])=>
      `<button type="button" class="btn xs" data-dh-group="${key}" aria-pressed="${!key}">${name} ${n}</button>`).join('')}
    <small>另附 manifest.json 和交付清单.txt</small></div>
    <ul class="dh-files">${files.map(media).join('')}</ul>
    ${removed.length?`<p data-dh-removed hidden>本批不再包含 · ${removed.map(x=>esc(x)).join('、')}</p>`:''}
    <details class="dh-shots"><summary>镜头来源 · ${m.shots.length} 镜</summary>
      <ul>${m.shots.map(s=>`<li><b>第 ${s.seq} 镜</b><span>作业 #${s.job_id || '—'}</span>
        <span>${s.duration_ms} ms</span>${s.sha256?digest(s.sha256,'第 '+s.seq+' 镜'):'—'}</li>`).join('')}</ul></details>
    <div data-dh-note role="status"></div>`;
}

export function bindManifest(panel, p) {
  const q=selector=>panel.querySelector(selector);
  const input=q('[data-dh-verify]');
  input.oninput=()=>{
    const value=input.value.trim().toLowerCase();
    const result=q('[data-dh-result]');
    const match=value===p.sha256;
    result.textContent=!value?'':!/^[a-f0-9]{64}$/.test(value)?'请粘贴 64 位十六进制摘要':
      match?'摘要一致':'摘要不一致，请检查批次和文件。';
    result.className=match?'dh-ok':'ship-alert';
  };
  q('[data-dh-check]').onclick=e=>{
    input.parentElement.hidden=!input.parentElement.hidden;
    e.currentTarget.setAttribute('aria-expanded',String(!input.parentElement.hidden));
    if (!input.parentElement.hidden) input.focus();
  };
  panel.onclick=async e=>{
    const group=e.target.closest('[data-dh-group]');
    if (group) {
      const key=group.dataset.dhGroup;
      panel.querySelectorAll('[data-dh-group]').forEach(b=>b.setAttribute('aria-pressed',String(b===group)));
      for (const li of panel.querySelectorAll('[data-dh-file]')) {
        li.hidden=key==='changes' ? !li.dataset.dhState : !!key && li.dataset.dhFile!==key;
      }
      const removed=q('[data-dh-removed]');
      if (removed) removed.hidden=key!=='changes';
    }
    const copy=e.target.closest('[data-dh-copy]');
    if (!copy) return;
    const code=copy.previousElementSibling, note=q('[data-dh-note]');
    const root=panel.closest('.dh-root');
    for (const b of root.querySelectorAll('[data-dh-copy]')) b.textContent='复制';
    for (const n of root.querySelectorAll('[data-dh-note]')) n.textContent='';
    try {
      await navigator.clipboard.writeText(code.textContent);
      if (!panel.isConnected) return;
      note.textContent=copy.getAttribute('aria-label').slice(2)+' 已复制';
      copy.textContent='已复制';
    } catch {
      if (!panel.isConnected) return;
      const range=document.createRange();
      range.selectNodeContents(code);
      const selected=window.getSelection();
      selected.removeAllRanges();
      selected.addRange(range);
      note.textContent='浏览器未允许自动复制，请手动复制已选中的摘要。';
    }
  };
}
