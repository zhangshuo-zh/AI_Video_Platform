/** 一次只提交一组，成功后使用新报告令牌。切页或停止后不发起后续推理。 */
import { collectSample } from './visual-samples.js';
import { reviewCount, verifyFeedback } from './visual-feedback.js';
import { dimensions as labels, judgments as states, checkReply, viewName } from './visual-fusion.js';
import { regionEditor, regionResults, sameRegion } from './visual-regions.js';
import { referencePicker, referenceReceipt } from './visual-references.js';
import { api } from './api.js';
import { previewStrip } from './visual-strip.js';
import { escapeHtml as esc, showStatus } from './util.js';
import { store } from './store.js';

const kinds = { shot: '镜内变化', cut: '相邻切点', return: '再次出镜' };
function unresolvedRisks(group) {
  return Object.keys(group?.comparison?.items || {}).filter(k =>
    group.comparison.items[k].state === 'risk' && group.items[k]?.state === 'unclear');
}

function count(v) {
  if (!v) return '按镜头抽帧，对照角色、服装、道具和动作';
  const pending = v.groups.filter(g => unresolvedRisks(g).length).length;
  const conflicts = (v.fusion || []).flatMap(d => Object.values(d.items)).filter(item => item.conflict).length;
  const regionInfo = v.regions?.length ? ` · 局部 ${v.regions.length} 项` : '';
  return `已抽检 ${v.groups.length} / ${v.total} 组${regionInfo} · ${v.risks} 项疑点 · ${v.unclear} 项证据不足`
    + (conflicts ? ` · ${conflicts} 项证据分歧` : '')
    + (pending ? ` · ${pending} 组原有疑点尚未排除` : '');
}

export function visualSummary(r) {
  if (r.visual_restricted) return '<p class="hint">视觉证据需资产读取权限。</p>';
  if (!store.can('asset:read') || !r.metrics.decoded) return '';
  const disabled = r.errors || (r.truncated && !r.visual?.groups.length && !r.visual?.regions?.length);
  return `<div class="vq-bar"><div><b>智能视觉质检</b>
    <div class="hint">${count(r.visual)}${r.technical_checked_at ? ' · 技术检查 ' + esc(r.technical_checked_at) : ''}${disabled ? ' · 请先修复技术异常或处理截断报告' : ''}</div>
    ${r.visual?.review ? `<div class="hint">${reviewCount(r.visual.review)}</div>` : ''}</div>
    ${disabled ? '' : `<button class="btn sm" data-vq-open>${r.visual ? '查看对照' : '选择镜头'}</button>`}</div>`;
}

function detail(result, findings, allowMark) {
  if (!result) return '<p class="hint">这组还没有检查结果。请先核对取帧和登记对象，再运行本机模型。</p>';
  const other = result.comparison;
  const changed = other ? Object.keys(other.items)
    .filter(k => other.items[k].state !== result.items[k].state).map(k => labels[k]) : [];
  const compare = other ? `<details class="vr-compare"><summary>对照另一种检查结果 · ${other.references?.length ? '带参考图' : '仅四帧'}${changed.length ? ` · ${changed.join('、')}结论不同，请核对` : ''}</summary>
    <div class="hint">${referenceReceipt(other)} · ${esc(other.checked_at)} · 仅供对照，不重复计入提示</div>
    ${Object.entries(other.items).map(([key, item]) => `<div><b>${labels[key]}</b>
      ${states[item.state][1]} → 本次${states[result.items[key].state][1]}　${esc(item.evidence)}</div>`).join('')}</details>` : '';
  const pending = unresolvedRisks(result).map(k => labels[k]);
  const caution = pending.length ? `<p class="hint" data-vr-caution>${pending.join('、')}原有疑点尚未排除。本次证据不足，请展开对照并回看成片。</p>` : '';
  return `<div class="hint vr-receipt">本次 · ${result.region && !result.references.length ? '两处局部' : referenceReceipt(result)}</div>${caution}<div class="vq-judgments">${Object.entries(result.items).map(([key, item]) => {
    const [tone, label] = states[item.state];
    const index = findings.findIndex(f => f.pair === result.key && f.code === 'visual_' + key &&
      f.region_asset_id === result.region?.asset_id && (!f.region_view || f.region_view === viewName(result.region)));
    return `<div class="dq-row" data-vq-item="${key}">
      <div><b>${labels[key]}</b><span class="chip ${tone}">${label}</span>
      <div>${esc(item.evidence)}</div></div>
      <div class="dq-tools"><button class="btn sm" data-vq-seek="${item.frame - 1}">定位图 ${item.frame}</button>
      ${allowMark && index >= 0 ? `<button class="btn sm" data-dq-mark="${index}">标记问题</button>` : ''}</div>
    </div>`;
  }).join('')}</div><div class="hint">${esc(result.model)} · ${esc(result.checked_at)} · ${(result.elapsed_ms/1000).toFixed(1)} 秒
      · 疑点需看片确认，证据不足的项目请人工复核。</div>${compare}`;
}

export async function mountVisual(root, comp, { signal, data, canRun, mark, update, seek, initial }) {
  const active = () => !signal.aborted && root.isConnected && store.currentId === comp.project_id;
  root.textContent = '读取抽检范围与本机视觉模型…';
  let plan;
  try {
    plan = await api.visualPlan(comp.id, signal);
    if (!active()) return;
    if (plan.token !== data.report.token) throw new Error('报告已变化，请返回重新读取。');
  } catch (err) {
    if (active()) root.textContent = err.message;
    return;
  }
  const { groups, models, max_groups: limit = 200 } = plan;
  if (!groups.length) {
    root.textContent = '没有可抽检的镜头。极短镜头、叠化重叠段及缺少可比对象的预演镜头请人工查看。';
    return;
  }
  let report = data.report;
  let selected = groups.find(g => g.key === initial) || groups[0];
  let running = false, saving = false, stop = false, sampling;
  const done = new Map((report.visual?.groups || []).map(g => [g.key, g]));
  const todo = () => report.truncated ? [] : groups.filter(g => !done.has(g.key)).slice(0, Math.max(0, Math.min(12, limit - done.size)));
  root.innerHTML = `<div class="vq-heading"><strong>智能视觉质检</strong><span class="hint" data-vq-count></span></div>
    <div class="vb-queue"></div>
    <div class="vq-pick"><select class="ctl" aria-label="选择镜头组" data-vq-select></select>
    <div class="dq-tools"><button class="btn sm" data-vq-step="-1">上一组</button>
      <button class="btn sm" data-vq-step="1">下一组</button></div></div>
    <div class="hint" data-vq-scope></div>
    <div class="vq-strip"></div>
    <div class="vi-panel"><label class="vi-title"><b>检查范围</b><select class="ctl" data-vi-mode></select></label>
      <div class="vi-editor" hidden></div></div><div class="vr-picker"></div>
    ${canRun && models.length ? `<div class="vq-controls">
      <select class="ctl" aria-label="本机视觉模型" data-vq-model>
      ${models.map(m => `<option value="${m.key}">${esc(m.name)} · 本机${m.port ? ' ' + m.port : ''}</option>`).join('')}</select>
      <div class="dq-tools"><button class="btn sm" data-vq-batch></button>
        <button class="btn sm" data-vf-start hidden>按需核对 · 最多 2 次</button>
        <button class="btn sm primary" data-vq-run>检查本组</button>
        <button class="btn sm" data-vq-stop hidden>本组后停止</button></div>
      <div class="hint" data-vf-budget hidden>先查两帧全幅。依据不足或前后矛盾时补查所选区域一次，已有匹配结果会复用。</div>
      <div class="hint">画面和核对信息仅送本机 Ollama。续查只用四帧。检查会清除原复核。</div>
      </div>` : `<p class="hint">${canRun ? '本机看图模型未启用。可查看已有证据并按权限记录反馈。新增检查请先在模型中心启用 Ollama 视觉模型。' : '当前账号可查看已有结果。'}</p>`}
    <div class="vq-message" role="status"></div>
    <div class="vi-results"></div><div class="vq-result"></div>`;
  const q = s => root.querySelector(s);
  const select = q('[data-vq-select]'), message = q('.vq-message');
  const smart = q('[data-vf-start]');
  const batch = q('[data-vq-batch]'), run = q('[data-vq-run]'), halt = q('[data-vq-stop]');

  const picker = referencePicker(q('.vr-picker'), comp.id, !!run, render);
  const editor = regionEditor(q('.vi-panel'), render);
  const local = key => (report.visual?.regions || []).filter(x => x.key === key);
  const draws = q('.vi-results');

  function render() {
    q('[data-vq-count]').textContent = report.visual ? count(report.visual) : `共 ${groups.length} 组 · 尚未抽检`;
    const regionId = editor.id(), saved = local(selected.key);
    const full = done.get(selected.key);
    const picked = saved.find(x => x.region.asset_id === regionId);
    q('.vq-result').innerHTML = full ? detail(full, report.findings, mark)
      : '<p class="hint">本组还没有四帧结果。局部检查只覆盖所选区域。</p>';
    const review = report.visual?.review;
    const writable = store.can('review:sign') && !report.confirmed_at && !report.truncated;
    q('.vb-queue').innerHTML = review ? `<span class="hint">${reviewCount(review)}</span>`
      + ['pending', 'spot'].filter(s => review[s]).map(s =>
      `<button class="btn sm" data-vb-next="${s}">${s === 'pending' ? '下一项待复核' : '查看抽看项'} · ${review[s]}</button>`).join('') : '';
    draws.innerHTML = regionResults(saved, report.visual?.fusion, !!run,
      result => detail(result, report.findings, mark), review, writable);
    editor.preview(draws, saved);
    select.replaceChildren(...groups.map(g => {
      const result = done.get(g.key);
      const extra = local(g.key);
      const merged = report.visual?.fusion?.filter(d => d.key === g.key);
      const items = [result,...(merged?.length ? merged : extra)].flatMap(r => Object.values(r?.items || {}));
      const queue = review?.items.filter(row => row.key === g.key) || [];
      const raw = queue.length ? Object.values(result?.items || {}) : items;
      const prefix = (extra.length ? '局部 · ' : '') + (!items.length ? '' :
        raw.some(x => x.state === 'risk') || queue.some(x => x.status === 'risk') ? '疑点 · ' :
        raw.some(x => x.state === 'unclear') || queue.some(x => x.status === 'pending') ? '待看 · ' :
        queue.some(x => x.status === 'spot') ? '可抽看 · ' : '已查 · ');
      const option = document.createElement('option');
      option.value = g.key;
      const pending = unresolvedRisks(result).length ? '原疑点待核 · ' : '';
      option.textContent = `${pending}${prefix}第 ${g.shots.join(' → ')} 镜 · ${kinds[g.kind]} ${g.props.join('、')}`;
      return option;
    }));
    select.value = selected.key;
    q('[data-vq-scope]').textContent = [[...selected.people, ...selected.props].join('、'),
      selected.checks.map(k => labels[k]).join(' / ')].filter(Boolean).join(' · ');
    root.querySelectorAll('button,select').forEach(el => { el.disabled = running; });
    root.querySelectorAll('[data-vq-step]').forEach(b => {
      b.disabled = running || !groups[groups.indexOf(selected) + Number(b.dataset.vqStep)];
    });
    editor.sync(running);
    picker.sync(running, regionId ? picked : full, regionId);
    if (run) {
      const refCount = picker.keys().length;
      run.textContent = refCount ? `带 ${refCount} 张参考图检查` : done.has(selected.key) ? '重查本组' : '检查本组';
      batch.textContent = `续查未检 ${todo().length} 组`;
      if (regionId) {
        run.textContent = refCount ? '带图检查局部' : '检查两处局部';
        run.disabled = running || !editor.ready();
        if (!editor.ready()) run.textContent = '等待所选画面';
      }
      const countNow = regionId ? report.visual?.regions?.length || 0 : done.size;
      if ((report.truncated || countNow >= limit) && !(regionId ? picked : full)) {
        run.disabled = true;
        run.textContent = report.truncated ? '报告截断，仅可重查' : `已达 ${limit} 组上限`;
      }
      const canPair = refCount === 1 && selected.subjects?.some(s => s.id === regionId && s.kind === 'prop');
      smart.hidden = !canPair || running;
      smart.disabled = run.disabled;
      q('[data-vf-budget]').hidden = !canPair;
      run.hidden = running;
      batch.hidden = !!regionId || running || !!refCount || !todo().length || groups.length === 1;
      halt.hidden = !running || saving;
      halt.disabled = stop;
    }
  }

  function show(group) {
    if (!group || !active()) return;
    selected = group;
    sampling?.abort();
    const controller = sampling = new AbortController();
    editor.setup(group);
    showStatus(message, '');
    picker.load(group, report.token, controller.signal);
    previewStrip(q('.vq-strip'), group, comp.artifact_url, controller.signal, (frame, thumbnail) => {
      editor.load(frame, thumbnail);
      editor.preview(draws, local(selected.key));
    });
    render();
  }

  async function check(queue, region = null, adaptive = false) {
    if (running || !queue.length || !active()) return;
    const model_key = q('[data-vq-model]').value;
    const reference_keys = queue.length === 1 && queue[0] === selected ? picker.keys() : [];
    running = true;
    stop = false;
    try {
      for (const [i, group] of queue.entries()) {
        if (stop || !active()) break;
        if (group !== selected) show(group);
        else render();
        const steps = [];
        for (const phase of adaptive ? ['start','supplement'] : [null]) {
          if (stop || !active()) break;
          showStatus(message, phase ? (phase === 'start' ? '核对全幅与已有证据…' : '全幅已保存，正在补查局部…')
            : `本机分析中 · ${i+1} / ${queue.length} 组。关闭窗口将停止后续检查。`);
          const request = { token: report.token, key: group.key, model_key, reference_keys,
            ...(region ? { region } : {}), ...(phase ? { adaptive: phase } : {}) };
          const next = await api.checkVisual(comp.id, request, signal);
          if (!active()) return;
          const result = checkReply(next, report.token, request, sameRegion);
          update(next);
          report = next.report;
          if (!region) done.set(group.key, result);
          if (phase) steps.push(next.adaptive);
          if (!next.adaptive?.next || report.truncated) break;
          render();
        }
        if (adaptive && !report.truncated) {
          const actions = { full: '全幅', crop: '局部', reuse: '复用已存证据' };
          const spent = steps.reduce((t, step) => t + step.elapsed_ms, 0);
          const calls = steps.filter(s => s.action !== 'reuse').length;
          showStatus(message, `${steps.map(s => actions[s.action]).join(' → ')} · 新增 ${calls} 次推理 · ${(spent/1000).toFixed(1)} 秒`
            + (stop ? ' · 已停止后续检查' : ''));
          break;
        }
        if (report.truncated) {
          showStatus(message, '本组已保存。提示超过上限，已停止续查。可在此查看和重查已有组。', 'warn');
          break;
        }
        showStatus(message, `${stop ? '已停止后续检查，' : ''}本次已保存 ${i+1} 组。`, 'ok');
      }
    } catch (err) {
      if (active()) showStatus(message, `已停止。${err.message} 请返回重读报告，已完成的组会保留。`, 'bad');
    } finally {
      running = false;
      if (active()) {
        render();
        if (region && (adaptive || message.textContent.includes('本次已保存'))) {
          draws.querySelector(`[data-vi-id="${region.asset_id}"]`)?.scrollIntoView({ block: 'nearest' });
        }
      }
    }
  }

  const locateItem = (id, code) => q(`[data-vi-id="${id}"] [data-vf-item="${code}"] .vb-review`);
  let lastJump;
  function jump(status) {
    const rows = report.visual.review.items.filter(r => r.status === status);
    if (!rows.length) return;
    const index = rows.indexOf(lastJump);
    const row = lastJump = rows[(index+1) % rows.length];
    if (row.key !== selected.key) show(groups.find(g => g.key === row.key));
    locateItem(row.asset_id, row.code)?.focus();
  }

  async function feedback(button) {
    if (running || !active()) return;
    const request = { token: report.token, key: selected.key, asset_id: +button.closest('[data-vi-id]').dataset.viId,
      code: button.closest('[data-vf-item]').dataset.vfItem, verdict: button.dataset.vbVerdict,
      calibrate: button.hasAttribute('data-vb-learn') };
    saving = running = true;
    showStatus(message, '正在保存本项反馈…');
    render();
    try {
      const next = await api.visualFeedback(comp.id, request, signal);
      if (!active()) return;
      verifyFeedback(next, request);
      update(next);
      report = next.report;
      showStatus(message, (request.verdict === 'undo' ? '已撤回反馈' : '已保存反馈') + ' · 未调用模型', 'ok');
    } catch (err) {
      if (active()) showStatus(message, err.message + ' 请返回后重新打开报告核对。', 'bad');
    } finally {
      saving = running = false;
      if (active()) {
        render();
        locateItem(request.asset_id, request.code)?.focus();
      }
    }
  }

  signal.addEventListener('abort', () => sampling?.abort(), { once: true });
  select.onchange = () => { if (!running) show(groups.find(g => g.key === select.value)); };
  root.onclick = event => {
    const b = event.target.closest('button');
    if (!b || b.disabled || !active()) return;
    if (b.hasAttribute('data-vs-save')) return collectSample(b, comp, report, selected.key, signal);
    if (b.dataset.vbVerdict) return feedback(b);
    if (b.dataset.vbNext) return jump(b.dataset.vbNext);
    if (b === halt) {
      stop = true;
      halt.disabled = true;
      showStatus(message, '当前组保存后停止。', 'warn');
    } else if (b === run) check([selected], editor.value());
    else if (b === smart && !smart.hidden) {
      const region = editor.value();
      if (!region || viewName(region) === 'full') {
        showStatus(message, '请至少在一侧框选需要补查的区域。仅查全图可用旁边的检查按钮。', 'warn');
        return;
      }
      check([selected], region, true);
    } else if (b.dataset.viReuse) {
      const saved = local(selected.key).find(x => x.region.asset_id === Number(b.dataset.viReuse));
      if (saved) {
        editor.open(b.hasAttribute('data-vf-other') ? saved.other_view.region : saved.region);
        q('[data-vi-mode]').focus();
      }
    }
    else if (b === batch && !editor.id() && !picker.keys().length) check(todo());
    else if (b.dataset.vqStep) show(groups[groups.indexOf(selected) + Number(b.dataset.vqStep)]);
    else if (b.dataset.vqSeek != null) seek(selected.times_ms[Number(b.dataset.vqSeek)]);
  };
  show(selected);
}
