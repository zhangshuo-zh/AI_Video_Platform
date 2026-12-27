/** 从当前参考图核对入库凭据。作业的生成目标和实际采纳的图片分别展示。 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { escapeHtml as esc } from '../util.js';
import { frameUrl } from '../ui/media-url.js';
import { localPosition, preparationScope } from '../workspace/preparation.js';

export function sourceButton(asset) {
  if (!store.can('job:read')) return '';
  return `<button type="button" class="btn xs library-source" data-asset-source="${asset.id}"
    aria-label="查看${esc(asset.name)}的生成来源" aria-haspopup="dialog">生成来源</button>`;
}

function receiptList(asset, info) {
  const receipts = info.image_sources;
  if (!Array.isArray(receipts)) return '<p>服务暂未提供图片入库凭据，可查阅下方作业。</p>';
  const images = asset.readiness.images;
  const linked = new Set();
  const cards = [];
  for (const item of receipts) {
    const pic = images.find(i => i.path === item.path && i.id === (item.variant_id ?? 0));
    if (!pic || !frameUrl(pic.path) || !Number.isSafeInteger(item.job_id)) continue;
    linked.add(pic);
    const index = Number.isInteger(item.artifact_index) ? ` · 第 ${item.artifact_index+1} 件产物` : '';
    cards.push(`<button type="button" data-receipt="${item.job_id}" data-source-job="${item.job_id}">
      <img loading="lazy" src="${esc(frameUrl(pic.path,true))}" alt="${esc(pic.label)}">
      <span><strong>${esc(pic.name)} · ${esc(pic.label)}</strong>
      <small>${esc(item.model_code)}${index}</small></span><b>作业 #${item.job_id} ↗</b></button>`);
  }
  const unmatched = images.length - linked.size;
  return `<div class="source-pairs">${cards.join('')}</div>${unmatched
    ? `<p>另有 ${unmatched} 张图查不到本项目的入库凭据，无法确定生成来源。</p>`
    : !images.length ? '<p>当前没有参考图。</p>' : ''}`;
}

function historyList(asset, rows) {
  const records = rows.filter(j => j.target_asset_id === asset.id && Number.isSafeInteger(j.job_id));
  if (!records.length) return '<p>本项目暂时没有以此资产为目标的生成记录。</p>';
  const forms = asset.readiness.forms;
  return records.map(j => {
    const name = j.target_variant_id ? forms.find(f => f.id === j.target_variant_id)?.name || '形态 #' + j.target_variant_id : '基础设定';
    return `<button type="button" data-source-job="${j.job_id}">
      <span><strong>#${j.job_id}　${esc(j.operation_label)} · ${esc(name)}</strong>
      <small>${esc(j.model_code)} · ${esc(j.created_at?.slice(0,16) || '未记录时间')}</small></span>
      <b>${esc(j.status_label)} ↗</b></button>`;
  }).join('');
}

export function openSources(asset, opener, signal) {
  const pid = store.currentId, scope = preparationScope();
  if (signal.aborted || !store.can('job:read') || document.querySelector('dialog.asset-sources')) return;
  const dialog = document.createElement('dialog');
  dialog.className = 'asset-sources';
  dialog.setAttribute('aria-labelledby','asset-sources-title');
  dialog.innerHTML = `<header><div><small>生成来源　/　${esc(projectLabel(store.current, store.projects))}</small>
    <h2 id="asset-sources-title">${esc(asset.name)}</h2></div>
    <button type="button" class="btn sm" autofocus data-source-close>关闭</button></header>
    <div class="source-scroll"><h3>当前参考图 · 已核实入库</h3>
      <section data-receipts aria-live="polite"></section>
      <h3>相关生成记录</h3><p>最近 50 条，生成成功不代表已选用。点作业可查参数、费用与日志。</p>
      <section data-records aria-live="polite"></section></div>`;
  const reader = new AbortController();
  const opts = { signal:reader.signal };
  const active = () => dialog.open && !signal.aborted && !reader.signal.aborted &&
    scope === preparationScope() && store.can('job:read');
  async function load(key) {
    const area = dialog.querySelector('[data-'+key+']');
    const receipts = key === 'receipts';
    area.innerHTML = '<p>正在读取…</p>';
    try {
      const info = receipts ? await api.assetSources(asset.id,pid,opts) : await api.assetGenerations(pid,asset.id,50,opts);
      if (!active()) return;
      area.innerHTML = receipts ? receiptList(asset,info) : historyList(asset,info);
    } catch {
      if (active()) area.innerHTML = `<p role="alert">${receipts ? '入库凭据' : '生成记录'}读取失败。
        <button type="button" class="btn sm" data-read-source="${key}">重新读取</button></p>`;
    }
  }
  const close = () => { reader.abort(); dialog.close(); };
  dialog.onclick = event => {
    if (event.target === dialog || event.target.closest('[data-source-close]')) return close();
    if (!active()) return;
    const retry = event.target.closest('[data-read-source]');
    if (retry) return load(retry.dataset.readSource);
    const id = Number(event.target.closest('[data-source-job]')?.dataset.sourceJob);
    if (id) gotoEntry({ module:'generate', job_id:id, onEnter:() => {
      if (scope === preparationScope()) localPosition('library').origin = { id, asset:asset.id };
    } });
  };
  signal.addEventListener('abort',close,{once:true});
  dialog.addEventListener('close',()=>{
    reader.abort();
    signal.removeEventListener('abort',close);
    dialog.remove();
    if (!signal.aborted && opener.isConnected) opener.focus({preventScroll:true});
  },{once:true});
  document.body.append(dialog);
  dialog.showModal();
  load('receipts');
  load('records');
}
