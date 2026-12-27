import { countText } from './job-money.js';
/** 成本只展示后端按原币汇总的金额，禁止在浏览器把逐行舍入值重加。 */
import { escapeHtml as esc } from './util.js';

import { money, seconds, difference } from './production-units.js';

const states = { used: '已采用', unused: '成功未采用', unknown: '待核采用', failed: '失败',
  cancelled: '已取消', active: '未结束', needs_attention: '结果待核对' };
export const basis = { snapshot: '执行时价分摊', actual: '实付核对', known: '平台已知', pending: '费用待对账', manual: '时价试算',
  receipt: '回执估算', engine: '实例现价估算', excluded: '不计入', missing: '缺计量或价格', duplicate: '同一任务已计入' };
const labels = { import: '素材导入', splice: '局部拼接', compose: '成片合成', segment: '片段生成' };
const filterLabels = { all: '全部', retake: '补拍 / 返工', failed: '失败', used: '已采用',
  unused: '成功未采用', unknown: '待核采用', missing: '未计价', external: '云端回执' };

function currencyBlock({ currency, micros, per_second_micros: sec, per_minute_micros: min }) {
  const split = keys => keys.filter(k => micros[k] != null).map(k =>
    `<span>${basis[k] || states[k] || '补拍 / 返工'} ${money(micros[k])}</span>`).join('');
  return `<section class="pcost-money">
    <div class="pcost-metrics">
      <div>累计金额 · ${esc(currency)}<strong data-pcost-total>${money(micros.total)}</strong></div>
      <div>每秒<strong>${money(sec)}</strong></div><div>每分钟<strong>${money(min)}</strong></div>
    </div>
    <p class="pcost-sums">${split(Object.keys(basis))}</p>
    <p class="pcost-sums">${split(['retake', 'failed', 'used', 'unused', 'unknown'])}</p>
  </section>`;
}

function localUsage(data) {
  const jobs = data.rows.filter(row => row.source === 'compose');
  const inputs = data.imports;
  if (!jobs.length && !inputs.length) return '';
  const used = data.adoption_known && inputs.length ? inputs.filter(item => item.selected).length : null;
  const selected = jobs.find(row => row.job_id === data.chosen?.job_id);
  const timed = jobs.filter(row => row.execution_us != null);
  const total = timed.length ? timed.reduce((sum, row) => sum + row.execution_us, 0) : null;
  return `<div class="pcost-times pcost-metrics" data-pcost-local>
    <div>本版采用 / 导入<strong>${used == null ? '—' : used + ' / ' + inputs.length}</strong></div>
    <div>本版合成<strong>${seconds(selected?.execution_us)}</strong></div>
    <div>合成累计 · ${timed.length}/${jobs.length}<strong>${seconds(total)}</strong></div>
  </div>`;
}

export function overview(data) {
  const { summary: s, versions, chosen, duration_ms: ms } = data;
  const metric = (key, label) => {
    const t = s.times[key];
    return `<div>${label} · ${t.samples}/${s.count}<strong>${seconds(t.sum)}</strong></div>`;
  };
  const counts = Object.entries(states).filter(([k]) => s.outcomes[k])
    .map(([k, label]) => `${label} ${s.outcomes[k]}`).join('　');
  return `<div class="pcost-line">
    <label>摊销版本 <select id="pcost-version" ${!versions.length ? 'disabled' : ''}>
      ${versions.map(v => `<option value="${v.id}" ${v.id === chosen?.id ? 'selected' : ''}>
        V${v.version}${v.mode === 'animatic' ? ' 动态分镜' : ''} · #${v.job_id}</option>`).join('') || '<option>暂无成片</option>'}</select></label>
    <span>${ms ? `${data.duration_source === 'measured' ? '实测' : '时间线'} ${seconds(ms * 1000)}`
        : '缺少有效成片时长，暂不摊销'}${chosen && !data.adoption_known ? ' · 采用关系缺失' : ''}</span>
    <label>试算时价 <input id="pcost-rate" type="number" inputmode="decimal" min="0" max="1000000"
      step="0.000001" placeholder="原时价"> 元/时</label>
    <button class="btn sm" id="pcost-apply" type="button" ${s.count ? '' : 'disabled'}>重算</button>
  </div>
  ${s.currencies.map(currencyBlock).join('') || `<p class="pcost-empty">暂无可计价记录。${s.count
    ? '可填时价试算，或导入逐条云端回执。'
    : '本地导入与合成不按生成时价计费。导入人民币回执后可试算。'} </p>`}
  ${localUsage(data)}
  ${s.count ? `<div class="pcost-times pcost-metrics" data-pcost-generation>${metric('execution_us','生成执行')}
    ${metric('wait_us','生成等待')}${metric('transfer_us','回执获取')}</div>` : ''}
  ${s.job_counts ? `<p data-episode-costs>本集平台作业 · ${esc(countText(s.job_counts))}。计数包含各次尝试，金额按供应商任务去重。</p>` : ''}
  <p>生成 ${s.count} 次　补拍 / 返工 ${s.retakes}　${counts}</p>
  ${s.missing ? `<p class="pcost-warn">${s.missing} 条缺计量或价格，金额仅含可计价部分。</p>` : ''}
  ${data.unpriced_imports ? `<p class="pcost-warn">本版有 ${data.unpriced_imports} 条导入视频未关联回执，原制作费用无法核实。</p>` : ''}
  ${data.duplicates ? `<p class="pcost-warn">${data.duplicates} 条重复记录已按任务去重。</p>` : ''}
  ${data.shot_totals?.length ? `<details class="pcost-note"><summary>逐镜视频用量 · ${data.shot_totals.length} 镜</summary>
    <div class="table-wrap"><table><thead><tr><th>镜号</th><th>执行累计</th><th>设备采样峰值</th><th>按币种合计</th></tr></thead>
    <tbody>${data.shot_totals.map(r => `<tr><td>${r.seq}</td><td>${seconds(r.execution_us)}（${r.timed}/${r.count}）</td>
      <td>${r.peak_bytes == null ? '—' : (r.peak_bytes / 2 ** 30).toFixed(2) + ' GiB'}</td>
      <td>${Object.entries(r.costs).map(([currency, amount]) => esc(currency) + ' ' + money(amount)).join(' · ') || '—'}
      ${r.missing ? `（${r.missing} 条未计价）` : ''}</td></tr>`).join('')}</tbody></table></div>
      <p>含视频补拍、片段和外部回执。已去重，金额含按时价分摊部分，计量依据见明细。</p></details>` : ''}
  <details class="pcost-note"><summary>按本集累计金额摊销 · 查看口径</summary>
    <p>切换版本只更新采用关系与成片时长。计入本集所有版本的已知支出和估算，分币种列示。
    补拍 / 返工含重试、问题返工、局部片段与同镜后续回执，和采用、失败分类有重叠。</p>
    <p>新 ComfyUI 视频按引擎事件计时，按起跑时价分摊，缺少事件时不计价。其他记录使用作业耗时或外部回执执行秒数。等待为入队至开工，外部取提交至执行成功扣除执行时间。
    回执获取对 ComfyUI 视频为下载用时，对外部回执为执行成功至收到回执。分数为有记录条数，仅对执行耗时试算，未计闲置、等待、轮询和下载。
    导入、拼接和成片合成单列，不增加生成次数。合成累计包含本集各版有执行耗时记录的合成尝试，分数为已计时次数与总次数。</p>
    <p>填写时价可临时替代人民币回执、人民币执行时价及实例现价与未标价本地生成任务的时价。
    清空重算还原，不修改账单。未被快照引用的成功作业不代表对制作没有贡献。</p>
  </details>`;
}

function linkControl(row, candidates, writable) {
  const choices = candidates.filter(j => j.shot_id === row.shot_id);
  if (!writable) return `<small>${row.job_id ? `关联 #${row.job_id}` : row.unused ? '已标未采用' : '未关联'}</small>`;
  return `<div class="pcost-link">
    <select aria-label="${esc(row.take)} 关联导入视频" data-pcost-link="${row.receipt_id}">
      <option value="" disabled ${!row.job_id && !row.unused ? 'selected' : ''}>${choices.length ?
        '关联同镜导入视频' : '暂无同镜导入视频'}</option>
      <option value="0" ${row.unused ? 'selected' : ''}>标为未采用</option>
      ${choices.map(j => `<option value="${j.job_id}" ${row.job_id === j.job_id ? 'selected' : ''}>
        #${j.job_id} ${j.selected ? '· 已入片' : ''} ${esc(j.filename || '')}</option>`).join('')}
    </select><button class="btn xs" type="button" disabled data-pcost-save="${row.receipt_id}">保存</button>
  </div>`;
}

export function gpuUsage(gpu) {
  if (!gpu) return '显存未采到';
  const gib = bytes => (bytes / 2 ** 30).toFixed(2);
  return `设备采样峰值 ${gib(gpu.peak_bytes)} / ${gib(gpu.total_bytes)} GiB · ${gpu.samples} 次`;
}

function detail(row, data, writable) {
  const external = row.source === 'external';
  const label = external ? `云端 · ${esc(row.take)}` :
    `#${row.job_id} · ${labels[row.source] || esc(row.workflow || row.model || row.provider)}`;
  return `<article class="pcost-item" data-pcost-state="${row.outcome}">
    <div><b>${row.seq ? `镜 ${row.seq}` : '本集'}　${label}</b>
      <small>${states[row.outcome]}${row.retake ? ' · 补拍 / 返工' : ''}</small></div>
    <div>${seconds(row.execution_us)}${difference(row.forecast, true)}
      <small>${external ? '等待' : '平台等待'} ${seconds(row.wait_us)} · 回传 ${seconds(row.transfer_us)}</small>
      ${row.workflow ? `<small>整单 ${seconds(row.elapsed_ms == null ? null : row.elapsed_ms * 1000)}</small>
      <small>${gpuUsage(row.gpu)}</small>` : ''}</div>
    <div><b>${esc(row.currency || '')} ${money(row.cost_micros)}</b>${difference(row.forecast, false)}
      <small>${basis[row.basis]}${row.hourly_micros != null ? ` · ${money(row.hourly_micros)}/时` : ''}</small></div>
    ${external ? linkControl(row, data.imports, writable) : ''}
  </article>`;
}

export function ledger(data, writable, filter, limit) {
  const rows = data.rows.filter(r => filter === 'all' || r.source === filter || r.outcome === filter ||
    (filter === 'retake' && r.retake) || r.basis === filter);
  return `<div class="pcost-line"><strong>本集明细 · ${rows.length}</strong>
    <select id="pcost-filter" aria-label="明细筛选">${Object.entries(filterLabels)
      .map(([key, label]) => `<option value="${key}" ${key === filter ? 'selected' : ''}>${label}</option>`).join('')}
    </select></div>
    ${rows.some(r => r.source === 'external') && writable ?
      '<p>把回执关联到实际使用它的同镜导入视频。多条可指向同一视频，是否入片由版本快照判定。</p>' : ''}
    ${rows.slice(0, limit).map(r => detail(r, data, writable)).join('') || '<p>暂无对应记录。</p>'}
    ${rows.length > limit ? '<button class="btn sm" id="pcost-more" type="button">继续显示</button>' : ''}`;
}

export function receiptPreview(report, shots) {
  const takes = Object.keys(report?.takes || {});
  const keys = Object.keys(report?.shots || {});
  if (!keys.length || !takes.length || takes.length > 500 || keys.length > 500) {
    throw new Error('请选择含 shots 和 takes 的 cost.json，每次最多 500 条。');
  }
  const matches = keys.map(key => {
    const shot = shots.find(s => s.seq === Number(key));
    if (!shot || !Array.isArray(report.shots[key]?.takes)) {
      throw new Error(`镜 ${key} 不在本集或缺少任务列表，请核对文件与集号。`);
    }
    return { shot, name: report.shots[key].takes.join('、') };
  });
  return {
    shots: matches.map(({ shot: { seq, shot_id, revision } }) => ({ seq, shot_id, revision })),
    html: `<strong>确认导入 ${takes.length} 条 · ${esc(report.currency)} ${esc(report.hourly_rate)}/时</strong>
      ${matches.map(({ shot, name }) => `<p>镜 ${shot.seq}　${esc(shot.summary)}　← ${esc(name)}</p>`).join('')}
      <p>按镜号对应，首条之后计作补拍。同一任务不会重复登记。请核对本集与时价，导入后只可调整素材关联。</p>
      <button class="btn sm primary" id="pcost-confirm" type="button">确认导入</button>
      <button class="btn sm" id="pcost-cancel" type="button">取消</button>`
  };
}
