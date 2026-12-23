import {bindHands} from './hand-quality.js';
/** 项目样本读写和策略回放。预测、成本和分母均由服务端计算。 */
import { previewStrip } from './visual-strip.js';
import { api } from './api.js';
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';

const verdicts = { risk: '明确异常', clear: '明确正常', unclear: '难以判断' };
const codes = { face: '角色外观', outfit: '服装', prop: '道具' };
const cases = { general: '常规', identity: '角色替换', wardrobe: '换装', damage: '局部损坏', occlusion: '夜景与遮挡' };
const byCode = { face: 'identity', outfit: 'wardrobe', prop: 'damage' };
const labels = { full: '两帧全幅', crop: '两帧局部', four: '四帧带图', union: '任一报警',
  fusion: '多视角融合', calibrated: '反馈校准', economy: '人物四帧 · 道具按需' };
const results = { risk: '疑点', clear: '未见疑点', unclear: '待复核', spot: '可抽看' };
const options = obj => Object.entries(obj).map(([k,v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');

export function sampleForm(code) {
  if (!store.can('review:sign')) return '';
  const types = Object.fromEntries(['general', byCode[code], 'occlusion'].map(k => [k,cases[k]]));
  return `<details class="vb-choices" data-vs-form><summary>加入样本库 · ${codes[code]}</summary>
    <p class="hint">按画面独立标注，不沿用模型结论。保存不会更改报告或重新推理。</p>
    <div class="vs-fields"><select aria-label="样本类型" class="ctl" data-vs-kind>${options(types)}</select>
    <select aria-label="人工判据" class="ctl" data-vs-truth><option value="">选择人工判据</option>${options(verdicts)}</select>
    <button type="button" class="btn sm" data-vs-save>保存样本</button></div><div class="hint" role="status"></div></details>`;
}

export async function collectSample(button, comp, report, key, signal) {
  const host = button.closest('[data-vs-form]');
  const truth = host.querySelector('[data-vs-truth]').value;
  const status = host.querySelector('[role=status]');
  if (!truth) { status.textContent = '请先独立选择人工判据。'; return; }
  const body = { token: report.token, key, truth, category: host.querySelector('[data-vs-kind]').value,
    asset_id: +host.closest('[data-vi-id]').dataset.viId, code: host.closest('[data-vf-item]').dataset.vfItem };
  host.querySelectorAll('button,select').forEach(el => { el.disabled = true; });
  status.textContent = '正在核对本版证据…';
  try {
    const saved = await api.collectVisualSample(comp.id, body, signal);
    if (signal.aborted || !host.isConnected) return;
    if (!saved.id || saved.composition_id !== comp.id ||
        ['key','code','asset_id','truth','category'].some(k => saved[k] !== body[k])) {
      throw new Error('样本回执与当前标注不符，请打开样本库核对。');
    }
    status.textContent = `已保存 · ${cases[body.category]} · ${verdicts[truth]}。返回报告可打开样本库。`;
  } catch (err) {
    if (!signal.aborted && host.isConnected) {
      status.textContent = err.message;
      host.querySelectorAll('button,select').forEach(el => { el.disabled = false; });
    }
  }
}

const rate = (n,total) => total ? `${(100*n/total).toFixed(1)}% <small>${n}/${total}</small>` : '—';
function strategyTable(data) {
  return `<div class="vs-scroll" tabindex="0" role="region" aria-label="策略指标"><table class="vs-table">
    <thead><tr><th>策略</th><th>覆盖</th><th>检出率</th><th>误报率</th><th>待复核</th><th>可抽看</th>
    <th>疑点＋待复核</th><th>调用</th><th>耗时</th></tr></thead><tbody>${data.strategies.map(s =>
    `<tr data-vs-mode="${s.strategy}"><th>${labels[s.strategy]}</th><td>${s.total}/${data.items.length}</td>
      <td>${rate(s.hit,s.positive)}</td><td>${rate(s.false_alarm,s.negative)}</td>
      <td>${s.pending}</td><td>${s.spot}</td><td>${s.review}</td><td>${s.calls}</td><td>${(s.elapsed_ms/1000).toFixed(1)} 秒</td></tr>`).join('')}</tbody>
    </table></div><p class="hint">检出率以明确异常为分母，误报率以明确正常为分母。难判项参与工作量和成本。缺视角时跳过，— 表示没有分母。耗时按保留回执去重累计。</p>
    <details class="vb-choices"><summary>策略规则与漏检明细</summary>
    <p class="hint">任一报警合并全幅和局部。融合使用已有视角。校准只参考入库时前一版的授权。节省调用的组合对人物用四帧，对道具先查全幅，必要时才查局部。</p>
    ${data.strategies.map(s => `<div>${labels[s.strategy]} · 漏判 ${s.missed} · 异常未决 ${s.positive_unresolved} · 难判 ${s.unknown} 项中报疑点 ${s.unsupported_alert}、判正常 ${s.unsafe_clear}</div>`).join('')}</details>`;
}

function card(row) {
  return `<details class="vs-card" data-vs-row="${row.id}"><summary>第 ${row.episode_seq} 集 · v${row.version} · 第 ${row.shots.join(' → ')} 镜
    · ${esc(row.subject)} · ${codes[row.code]} <span class="chip">${cases[row.category]} · ${verdicts[row.truth]}</span></summary>
    <p class="hint">${esc(row.model)} · ${esc(row.model_key.slice(0,8))} · 成片 ${esc(row.media.slice(0,12))} · ${esc(row.created_at)}</p>
    <button type="button" class="btn sm" data-vs-preview>回看原片四帧</button>
    <div data-vs-frames></div>
    <p>${Object.entries(row.predictions).map(([k,v]) => `${labels[k]} · ${results[v.state]}`).join('　')}</p>
    ${Object.entries(row.receipts).map(([k,v]) => `<div><b>${labels[k]}</b> · 图 ${v.frame} · ${(row.times_ms[v.frame-1]/1000).toFixed(3)} 秒　${esc(v.evidence)}</div>`).join('')}
    ${row.source ? `<p>抽看依据 · v${row.source.version} 镜头组 ${esc(row.source.key)}</p>` : ''}
    ${store.can('review:sign') ? '<button class="btn sm" data-vs-remove>移出样本库</button>' : ''}</details>`;
}

export function mountSamples(container, projectId, signal) {
  container.innerHTML = `<button type="button" class="btn" data-hq-open aria-expanded="false">手部质检</button>
    <section data-hand-check class="hq-box" hidden></section><div data-vs-main></div>`;
  bindHands(container,projectId,signal);
  const root=container.querySelector('[data-vs-main]');
  root.innerHTML = `<div class="dq-result"><strong>质检样本库与策略评估</strong>
    <button class="btn sm" data-vs-export disabled>导出对照 JSON</button></div>
    <p class="hint">本项目各版已标注的证据 · 仅回放，不调用模型，不影响交付。</p>
    <div class="vs-fields"><select class="ctl" aria-label="检查维度" name="code"><option value="">全部维度</option>${options(codes)}</select>
    <select class="ctl" aria-label="样本类型" name="category"><option value="">全部类型</option>${options(cases)}</select>
    <select class="ctl" name="model_key" aria-label="模型"><option value="">全部模型</option></select>
    <label><input type="checkbox" name="common"> 仅比较共同样本</label></div>
    <p role="status" class="hint"></p><div data-vs-results></div>`;
  const status = root.querySelector('[role=status]'), area = root.querySelector('[data-vs-results]');
  const exportButton = root.querySelector('[data-vs-export]');
  const model = root.querySelector('[name=model_key]');
  const active = () => !signal.aborted && root.isConnected && store.currentId === projectId;
  let data, busy = false, preview;
  signal.addEventListener('abort', () => preview?.abort(), {once:true});
  async function frames(button) {
    const card = button.closest('[data-vs-row]');
    const target = card.querySelector('[data-vs-frames]');
    const row = data.items.find(item => item.id === +card.dataset.vsRow);
    preview?.abort();
    root.querySelectorAll('[data-vs-frames]').forEach(el => el.replaceChildren());
    const ctl = preview = new AbortController();
    target.textContent = '读取原成片…';
    try {
      const comp = await api.composition(row.composition_id, {signal:ctl.signal});
      if (ctl.signal.aborted || !active()) return;
      if (comp.project_id !== projectId || comp.id !== row.composition_id || comp.sha256 !== row.media ||
          comp.episode_id !== row.episode_id || comp.version !== row.version || !comp.artifact_url) {
        throw new Error('原成片不可用或版本不符。');
      }
      target.innerHTML = '<div class="vq-strip"></div><div class="vs-focus"></div>';
      previewStrip(target.firstChild, row, comp.artifact_url, ctl.signal);
    } catch (err) {
      if (active() && !ctl.signal.aborted) target.textContent = err.message;
    }
  }
  async function refresh(remove) {
    if (!active() || busy) return;
    busy = true;
    const query = new URLSearchParams();
    root.querySelectorAll('select').forEach(el => { if (el.value) query.set(el.name, el.value); el.disabled = true; });
    const common = root.querySelector('[name=common]');
    common.disabled = true;
    query.set('common', String(common.checked));
    status.textContent = remove ? '正在移除样本…' : '正在核对样本和历史用时…';
    exportButton.disabled = true;
    preview?.abort();
    area.replaceChildren();
    try {
      if (remove) {
        const reply = await api.removeVisualSample(projectId, remove, signal);
        if (reply.removed !== remove) throw new Error('移除回执不符。');
        if (!active()) return;
      }
      const next = await api.visualSamples(projectId, query, signal);
      if (!active()) return;
      if (next.project_id !== projectId || next.common !== common.checked) throw new Error('评估范围不符。');
      data = next;
      const selected = model.value;
      const models = Object.fromEntries(Object.entries(data.models).map(([k,v])=>[k,v+' · '+k.slice(0,8)]));
      if (selected && !models[selected]) models[selected] = '当前模型 · '+selected.slice(0,8);
      model.innerHTML = '<option value="">全部模型</option>'+options(models);
      model.value = selected;
      status.textContent = `筛选命中 ${data.count} 项 · 共同样本 ${data.common_count} 项 · 本次计入 ${data.items.length} 项`;
      area.innerHTML = data.items.length ? strategyTable(data) + '<h4>逐项证据</h4>' + data.items.map(card).join('') :
        `<p class="dq-note">${data.count ? '没有七种策略都能判断的样本。取消共同样本筛选可查看已有证据。' : '当前范围没有样本。可调整筛选，或在「查看对照 → 证据核对」中独立标注后入库。'}</p>`;
      exportButton.disabled = !data.items.length;
    } catch (err) {
      if (active()) status.textContent = err.message + ' 请调整筛选或重新打开。';
    } finally {
      busy = false;
      if (active()) root.querySelectorAll('select,input').forEach(el => { el.disabled = false; });
    }
  }
  root.onchange = e => { if (['code','category'].includes(e.target.name)) model.value = ''; refresh(); };
  root.onclick = e => {
    const b = e.target.closest('button');
    if (!b || !active() || busy || b.disabled) return;
    if (b.hasAttribute('data-vs-preview')) return frames(b);
    if (b.hasAttribute('data-vq-seek')) {
      const image = b.querySelector('img');
      if (image) b.closest('[data-vs-frames]').querySelector('.vs-focus').replaceChildren(image.cloneNode());
      return;
    }
    if (b === exportButton && data) {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)], {type:'application/json'}));
      link.download = `质检样本对照-${projectId}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } else if (b.hasAttribute('data-vs-remove')) {
      b.outerHTML = '<button class="btn sm" data-vs-yes>确认移除这一项</button> <button class="btn sm" data-vs-no>取消</button>';
    } else if (b.hasAttribute('data-vs-no')) {
      b.previousElementSibling.remove();
      b.outerHTML = '<button class="btn sm" data-vs-remove>移出样本库</button>';
    } else if (b.hasAttribute('data-vs-yes')) refresh(+b.closest('[data-vs-row]').dataset.vsRow);
  };
  refresh();
}
