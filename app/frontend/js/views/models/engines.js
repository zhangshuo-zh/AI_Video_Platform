import { instanceFilters, nodeAttributes, bindInstances, endpointIssue, fieldError, nodeNumbers, replaceNode } from './instances.js';
import { routeStrip, paintStrip, editValues, routeChanged, edited, routeProblem } from './engine-routes.js';
import { setEditSession } from '../../edit-session.js';
import { hostLabel } from '../../workspace/model-selection.js';
/**
 * 模型中心 · 1 引擎管理（能力轨十行）＋ 1b 引擎实例（0040）。
 *
 * 本文件由 models.js（2277 行）按子页拆出。共享底座见 ./shared.js：
 * 缓存、常量、跨子页的纯函数都在那边，这里只管本子页的渲染与交互。
 */
import { parameterDetails, noteText, statusCell } from './engine-cells.js';
export { paramChips, paramsCell, noteText, healthCell, badgeOf, validationCell, statusCell } from './engine-cells.js';
import { api } from '../../api.js';
import { agoText, confirmDanger, escapeHtml, formatMoney, run } from '../../util.js';
import { gotoEntry } from '../../goto.js';
import { applyPicks } from '../../pick.js';
import { cache, healthChip, adapterOf, alertNotify, setupValidationModal } from './shared.js';

/* ================= 工作区 1 · 引擎管理 ================= */
/* 下面这一段是原 system-config.js 的「模型与密钥」整页搬过来：
   十行能力轨、允许参数、密钥变量名、健康、验证列、环境检查、验证记录弹窗、
   整批保存——一行功能都没减。搬动的理由只有一个：模型这件事的入口现在只有一个。 */

/* 展开态记在模块级：切走再切回来不该把人打开的行全关上，
   但也不写进地址——这不是"你在看哪一条"，只是临时视图状态。 */

const slotOpen = new Set();
const emptyOpen = new Set();

/** 交接要求精确命中；空轨可打开，但不自动启用、选默认或保存。 */
export function locateEngine(root, {capability, backend, instance_id}) {
  let row;
  if (instance_id != null && instance_id !== '') {
    if (!/^[1-9]\d*$/.test(String(instance_id))) return false;
    row = root.querySelector(`.engine-inst[data-inst="${instance_id}"]`);
    if (!row) return false;
    root.querySelector('[data-eng-tab=instances]')?.click();
    const search = root.querySelector('[data-find-node]');
    if (search) search.value = '';
    root.querySelector('[data-host=all]')?.click();
  } else {
    const r = cache.providers.find(it => it.capability === capability && it.backend === backend);
    if (!r) return false;
    root.querySelector('[data-eng-tab=slots]')?.click();
    root.querySelector(`[data-route-cap="${r.capability}"]`)?.click();
    root.querySelector(`[data-open-empty="${r.id}"]`)?.click();
    row = root.querySelector(`tr.slot[data-id="${r.id}"]`);
    if (!row) return false;
    if (!slotOpen.has(r.id)) row.querySelector('.mc-param-badge')?.click();
  }
  root.querySelectorAll('[data-engine-located]').forEach(el => el.removeAttribute('data-engine-located'));
  row.dataset.engineLocated = '';
  row.tabIndex = -1;
  row.focus({preventScroll:true});
  row.scrollIntoView({block:'center'});
  return true;
}

/* 展开态的细节行。两个按钮留在主行——"检查"是这一页最常用的动作，
   不该藏两层；这里只补主行为了密度而藏起来的那句长解释。 */
export function slotDetail(r, adapter) {
  const params = parameterDetails(adapter, r.model, r.provider);
  // 密钥这一行：变量名可改 + **指纹**（2026-11-11）。
  //
  // 指纹解决的是"这台机器上配的是供应商后台里哪一把 key"——人不必去
  // `cat ~/.zshrc`（那等于给 shell）。它只有 sha256 前 8 位与长度，推不回原值。
  const fp = r.provider && r.secret_fingerprint;
  const fpLine = (r.backend === 'cloud' && fp && fp.present)
    ? `<span class="hint" style="display:block;margin-top:2px">
         <code title="sha256 前 8 位，推不回原值">${escapeHtml(fp.preview)}</code>
         · ${fp.length} 字符
         <button class="btn xs ghost" data-secret-test="${escapeHtml(r.provider)}">测试连接</button>
       </span>` : '';
  const keyLine = r.backend === 'cloud'
    ? `<div class="mc-detail-actions" style="align-items:center;flex-wrap:wrap">
         <input class="ctl sm mono" style="max-width:260px" data-f="key_env" aria-label="密钥环境变量名"
                value="${escapeHtml(r.key_env_custom)}"
                placeholder="${escapeHtml(r.key_env || 'FV_KEY_<PROVIDER>')}">
         <span data-key-saved><span class="hint">实际读 <code>${escapeHtml(r.key_env || '按 provider 推')}</code> ·
           ${r.has_key ? '<b>已配置</b>' : '未配置'}；值永远只从进程环境读</span>
         ${fpLine}
         ${(r.backend === 'cloud' && (!fp || !fp.present))
           ? `<span class="hint">没有指纹可显示：这个变量在当前进程环境里没有值</span>` : ''}</span>
       </div>`
    : `<span class="hint" data-local-key>本机运行时不需要密钥；权重目录走
         <code>${escapeHtml((adapter && adapter.home_env) || 'FASTVIDEO_<CODE>_HOME')}</code></span>`;
  return `<tr class="mc-detail" data-detail-for="${r.id}">
    <td colspan="6"><div class="form-grid">
      <label class="top">适配器</label>
      <span class="hint mc-src">${noteText(adapter, r.provider)}</span>
      <label>允许参数</label><div class="mc-params">${params}</div>
      <label>密钥</label>${keyLine}
      <label>健康说明</label><div class="mc-detail-actions">
        <span class="hint" data-health-detail>${escapeHtml(r.health?.detail || '没有健康检查记录')}</span></div>
      <label>备注</label><textarea rows="1" class="ctl" data-n="notes" aria-label="能力轨备注"
        placeholder="为什么选它、计价出处、哪天核过">${escapeHtml(r.notes)}</textarea>
    </div></td></tr>`;
}

export function slotProviderOptions(capability, backend, selectedProvider, cachedList) {
  const providers = cachedList || (cache.manifest?.adapters || []).filter((a) => a.capability === capability && a.backend === backend);
  const placeholder = !selectedProvider ? '<option value="" disabled selected hidden>— 选择引擎 —</option>' : '';
  return placeholder
    + (selectedProvider && !providers.some((a) => a.code === selectedProvider)
      ? `<option value="${escapeHtml(selectedProvider)}" selected>${escapeHtml(selectedProvider)}（清单未登记）</option>` : '')
    + providers.map((a) => `<option value="${escapeHtml(a.code)}"${a.code === selectedProvider ? ' selected' : ''}>${escapeHtml(a.label)}</option>`).join('')
    + '<option value="__manual__">手动填写其他引擎…</option>';
}

export function slotParamDisplay(r, adapter) {
  const model = adapter?.models?.find((m) => m.code === r.model);
  const params = model?.params || [];
  const paramCount = params.length;
  const isOpen = slotOpen.has(r.id);

  let pillHtml = '';
  if (paramCount > 0) {
    // 选出第 1 个最具代表性的核心参数，保证在保留的列宽内 100% 完整显示不截断
    const p = params[0];
    let valStr = '';
    if (p.default !== null && p.default !== undefined) {
      valStr = `=${p.default}`;
    } else if (p.min !== undefined && p.max !== undefined) {
      valStr = `:${p.min}—${p.max}`;
    }
    const shortName = p.name.replace(/^max_/, '').replace(/^prompt_/, '');
    const title = [p.name, p.type, valStr, p.note || ''].filter(Boolean).join(' · ');
    pillHtml = `<span class="mc-chip-mini" data-toggle-slot="${r.id}" title="${escapeHtml(title)}"><span class="k">${escapeHtml(shortName)}</span>${valStr ? `<span class="v">${escapeHtml(valStr)}</span>` : ''}</span>`;
  }

  const badgeHtml = `<button type="button" class="btn xs ghost mc-param-badge" data-toggle-slot="${r.id}" aria-expanded="${isOpen}"
      title="查看参数、密钥与备注">${paramCount ? `参数 ${paramCount}` : '详情'} ${isOpen ? '▴' : '▾'}</button>`;
  return `<div class="mc-param-flow">
    ${pillHtml}
    ${badgeHtml}
  </div>`;
}

export function slotParamBadge(r, adapter) {
  return slotParamDisplay(r, adapter);
}

export function slotRow(r, providerLists) {
  const adapter = adapterOf(cache.manifest, r.capability, r.backend, r.provider);
  const providers = providerLists[`${r.capability}|${r.backend}`] || [];
  const providerOptions = slotProviderOptions(r.capability, r.backend, r.provider, providers);
  const videoCloud = r.capability === 'video' && r.backend === 'cloud';
  const isLocalReady = r.backend === 'local' && (r.health?.state === 'ok' || r.health?.ok);
  const backendCls = r.backend === 'local' ? (isLocalReady ? 'local-ready' : 'plain') : 'blue';
  const main = `<tr class="slot"
      data-id="${r.id}" data-cap="${r.capability}" data-backend="${r.backend}">
    <td class="t-strong" title="能力标识：${escapeHtml(r.capability)}">${escapeHtml(r.capability_label)}</td>
    <td><span class="chip chip-backend ${backendCls}">${r.backend_label}</span></td>
    <td><div class="mc-picks">
        <select class="ctl sm" data-f="provider" aria-label="引擎">${providerOptions}</select>
        ${slotModelPick(adapter, r.model)}
        <span class="mc-pick-extra">${slotParamDisplay(r, adapter)}</span>
      </div></td>
    <td>${statusCell(r)}</td>
    <td class="c multi-check" data-field="启用"><input type="checkbox" aria-label="启用${escapeHtml(r.backend_label)}${escapeHtml(r.capability_label)}" data-f="enabled" ${r.enabled ? 'checked' : ''}></td>
    <td class="c" data-field="默认"><input type="radio" aria-label="将${escapeHtml(r.backend_label)}${escapeHtml(r.capability_label)}设为默认" name="def-${r.capability}" data-f="default"
             ${r.is_default ? 'checked' : ''} ${videoCloud ? 'disabled' : ''}
             ${videoCloud ? 'title="云端视频只能逐镜头显式选择，不能设为默认"' : ''}></td>
  </tr>`;
  return main + (slotOpen.has(r.id) ? slotDetail(r, adapter) : '');
}

function slotModelPick(adapter, model) {
  const models = adapter?.models || [];
  if (!models.length) return `<input class="ctl sm" data-f="model" value="${escapeHtml(model || '')}" placeholder="模型 ID（清单未提供，请手填）" aria-label="模型">`;
  const extra = model && !models.some((m) => m.code === model)
    ? `<option value="${escapeHtml(model)}" selected>${escapeHtml(model)}（清单未登记）</option>` : '';
  const placeholder = !model ? '<option value="" disabled selected hidden>— 选择模型 —</option>' : '';
  return `<select class="ctl sm" data-f="model" aria-label="模型">${placeholder}${extra}${models.map((m) => `<option value="${escapeHtml(m.code)}"${m.code === model ? ' selected' : ''}>${escapeHtml(m.label)}</option>`).join('')}</select>`;
}

// ---------------- 引擎拉起后的后台自动探活看门狗 (2026-11-14) ----------------
// 用户拉起 ComfyUI 等服务后，通常需要手动选择工作流，服务端口（8188）才会正式就绪。
// 在此期间由看门狗在后台进行非阻塞的周期性静默探活（最长 3 分钟窗口期），
// 一旦检测到服务端口答话（ok），自动触发全页刷新点亮「就绪」并将主控大按钮切换为「🛑 关闭进程」。
const activeWatchers = new Map();

export function isEngineProbing(id) {
  return activeWatchers.has(Number(id));
}

export function stopEngineWatchdog(id) {
  const key = Number(id);
  const w = activeWatchers.get(key);
  if (w) {
    clearTimeout(w.timerId);
    activeWatchers.delete(key);
  }
}

export function startEngineWatchdog(id, options = {}) {
  const key = Number(id);
  stopEngineWatchdog(key);

  const maxDurationMs = options.maxDurationMs || 180000; // 最长 3 分钟窗口
  const deadline = Date.now() + maxDurationMs;
  let attempts = 0;

  const tick = async () => {
    if (Date.now() > deadline) {
      stopEngineWatchdog(key);
      alertNotify('自动探测已满 3 分钟。若服务已在应用内启动，请随时点击「探测」核对。', 'warn');
      window.dispatchEvent(new CustomEvent('app:refresh'));
      return;
    }
    attempts++;
    try {
      const probe = await api.probeEngine(key);
      if (probe && (probe.state === 'ok' || probe.ok)) {
        stopEngineWatchdog(key);
        const modelHint = probe.model ? `（已加载: ${probe.model}）` : '';
        alertNotify(`🎉 服务已成功连通就绪！${modelHint}`, 'info');
        if (typeof options.onProbeOk === 'function') {
          try { options.onProbeOk(probe); } catch { /* ignore */ }
        }
        window.dispatchEvent(new CustomEvent('app:refresh'));
        return;
      }
    } catch {
      // 端口未监听时拒绝连接属于启动中正常现象，静默等待下一次 tick
    }

    if (activeWatchers.has(key)) {
      const interval = attempts < 10 ? 1500 : 2500;
      const timerId = setTimeout(tick, interval);
      activeWatchers.set(key, { deadline, timerId });
    }
  };

  const timerId = setTimeout(tick, 1000);
  activeWatchers.set(key, { deadline, timerId });
}

// 启动可能比后端的短等待慢；继续检查这一台，直到连接成功或等候期结束。
// 使用实例探测接口取得真实状态，不能把 started 当成就绪。
async function waitForStartedEngine(id, out, active, waiting) {
  if (!out?.started || out.reachable) return out;
  const deadline = Date.now() + 12000;
  waiting();
  while (active() && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (!active()) return out;
    const probe = await api.probeEngine(id);
    if (probe.state === 'ok') return { ...out, reachable: true, message: '服务已连接，就绪。' };
  }
  return { ...out, message: '服务已请求启动，但尚未连接。请检查应用中的 HTTP API Server 是否已开启。' };
}

/* 没填 provider 的轨折成一行灰字。十行里本机只填了三行，
   剩下七行不该和已配置的等重——这是这一屏最大的噪声源。 */
export function slotCollapsed(r) {
  if (emptyOpen.has(r.id)) return slotRow(r, {});
  return `<tr class="mc-collapsed" data-empty-for="${r.id}">
    <td class="t-strong" title="能力标识：${escapeHtml(r.capability)}">${escapeHtml(r.capability_label)}</td>
    <td><span class="chip chip-backend plain">${r.backend_label}</span></td>
    <td colspan="4"><span data-collapsed-default${r.is_default ? '' : ' hidden'}>默认 · </span>未配置 · <button class="mc-open" data-open-empty="${r.id}">去配置</button></td>
  </tr>`;
}

let activeEngineTab = 'slots';

export function pageEngines() {
  const manifest = cache.catalog && cache.manifest;
  const providerLists = {};
  (manifest?.adapters || []).forEach((a) => {
    (providerLists[`${a.capability}|${a.backend}`] ||= []).push(a);
  });

  /* 一槽一行；没填 provider 的折成一行灰字，填过的点开才看细节。
     上一版每槽固定两行、备注带里又塞四层，十槽 20 行往上，
     一屏看不见四类能力——这是这一屏最大的噪声源。 */
  const body = cache.providers.map((r) =>
    (r.provider || slotOpen.has(r.id) || emptyOpen.has(r.id))
      ? slotRow(r, providerLists) : slotCollapsed(r)).join('');

  /* 引擎从 13 张卡收成一张表。13 行数据用"每项一行"的卡片是负资产：
     整页 4582px，一屏看不见三张卡，比较"哪家参数核过"要靠滚动记忆。 */
  const byCode = {};
  (manifest?.adapters || []).forEach((a) => { (byCode[a.code] ||= []).push(a); });
  const lastCheck = {};
  (cache.validations?.items || []).forEach((v) => {
    const key = v.adapter_code || v.provider;
    if (key && !lastCheck[key]) lastCheck[key] = v.created_at;
  });
  const capLabel = cache.catalog.capabilities;
  const engineRows = Object.entries(byCode).map(([code, list]) => {
    const tiers = list.reduce((n, a) => n + a.models.length, 0);
    const conn = [...new Set(list.map((a) => a.home_env || a.key_env).filter(Boolean))]
      .map((v) => `<code>${escapeHtml(v)}</code>`).join(' ');
    const checked = lastCheck[code] ? String(lastCheck[code]).slice(0, 16) : '';
    const backends = [...new Set(list.map((a) => a.backend))];
    const backendChips = backends.map((b) => {
      if (b === 'local') {
        const isReady = list.every((a) => a.params_known) && tiers > 0;
        return `<span class="chip chip-backend ${isReady ? 'local-ready' : 'plain'}">本地</span>`;
      }
      return `<span class="chip chip-backend blue">${b === 'cloud' ? '云端' : b}</span>`;
    }).join(' ');
    return `<tr>
      <td class="t-strong" title="引擎代码：${escapeHtml(code)}">${escapeHtml(list[0].label)}</td>
      <td>${backendChips}</td>
      <td><span class="hint">${[...new Set(list.map((a) => capLabel[a.capability] || a.capability))].join(' · ')}</span></td>
      <td class="c" data-field="模型档">${tiers || '<span class="chip amber">只登记名字</span>'}</td>
      <td>${list.every((a) => a.params_known)
          ? '<span class="chip green">已核验</span>'
          : '<span class="chip amber">未核验</span>'}</td>
      <td data-field="连接方式"><span class="hint">${conn || '—'}</span></td>
      <td class="t-dim" data-field="最近检查">${escapeHtml(checked || '没有记录')}</td>
    </tr>`;
  }).join('');

  /* 未接入行与"能力轨折叠行"必须分两个类名：前者整行没有按钮，
     后者带一个「去配置」。共用一个类的话，"未接入行没有可点按钮"这条断言
     会被折叠行里的按钮判成假——上一轮就是这么撞上的。 */
  const unintegrated = (cache.catalog.unintegrated_engines || []).map((e) => `<tr class="mc-offline">
    <td class="t-strong" title="引擎代码：${escapeHtml(e.code)}">${escapeHtml(e.label)}</td>
    <td><span class="chip gray">${escapeHtml(e.kind)}</span></td>
    <td colspan="3"><span class="hint">${escapeHtml(e.note)}</span></td>
    <td><span class="chip gray">未接入</span></td>
    <td><span class="hint">没有连接检查：平台里没有它的适配器</span></td>
  </tr>`).join('');

  const configuredCount = cache.providers.filter((r) => r.provider).length;
  const instCount = (cache.engines?.items || []).length;
  const engineCount = Object.keys(byCode).length + (cache.catalog.unintegrated_engines || []).length;
  const engTabs = [
    { key: 'slots', label: '能力轨', count: configuredCount },
    { key: 'instances', label: '引擎实例', count: instCount },
    { key: 'catalog', label: '引擎清单', count: engineCount },
  ];

  return `
  <div class="ad-sec-tabs" role="tablist" aria-label="引擎管理板块切换">
    ${engTabs.map((t) => `<button type="button" class="ad-sec-tab${activeEngineTab === t.key ? ' on' : ''}" role="tab" aria-selected="${activeEngineTab === t.key ? 'true' : 'false'}" data-eng-tab="${t.key}">${escapeHtml(t.label)} <span class="ad-sec-cnt">${t.count}</span></button>`).join('')}
  </div>
  <div data-fluid-picks data-eng-panel="slots"${activeEngineTab === 'slots' ? '' : ' hidden'}>
  <div class="card" style="margin-bottom:12px">
    <div class="card-head">
      <div style="display:flex;align-items:center">
        <h2>默认路由</h2>
        <span class="help-tip">
          <span class="help-icon">?</span>
          <span class="tip-pop tip-right">
            <span class="tip-title">能力轨核心运行规则</span>
            <div class="tip-desc">五类能力可分别选择本地或云端作为默认轨。筛选只改变显示，保存会提交所有改动。</div>
            <ul class="tip-list">
              <li><b>默认轨唯一来源</b>：勾选表示启用，圆形单选指定默认后端。云端视频只能逐镜头显式另选，不支持设为默认。</li>
              <li><b>绝不自动降级</b>：调用策略的建议轨与备用轨仅作参考；本地执行失败绝不会自动降级转云端，避免意外产生账单。</li>
              <li><b>健康与验证分离</b>：健康表明运行环境与密钥变量是否就绪；验证必须有真实调用或产物验收通过记录方达生产可用。</li>
              <li><b>点击单格展开</b>：点击「能力」单元格可展开查看出处清单、允许参数、密钥变量名及历史校验记录。</li>
            </ul>
          </span>
        </span>
      </div>
      <span class="right">
        <span role="status" class="chip plain" id="save-state" hidden>已保存</span>
        <button class="btn sm" id="slots-expand">${slotOpen.size ? '全部收起' : '展开全部细节'}</button>
        <button class="btn sm primary" id="save-providers">保存能力轨</button>
      </span>
    </div>
    ${routeStrip(cache.providers)}
    <div class="table-wrap">
      <table class="tbl-fixed mc-slot-table" data-ops="wide" aria-label="能力轨">
      <colgroup>
        <col style="width:84px">
        <col style="width:68px">
        <col style="width:560px">
        <col style="width:366px">
        <col style="width:50px">
        <col style="width:56px">
      </colgroup>
      <thead><tr>
        <th>能力</th><th>后端</th>
        <th>引擎与模型
          <span class="help-tip" data-tip="切换引擎后模型联动到新引擎第一档；也可选择「手动填写其他引擎…」直通自定义配置；右侧微标签展示首要参数规格">?</span>
        </th>
        <th>健康与验证
          <span class="help-tip" data-tip="健康（绿就绪/黄待查/红缺失）：反映运行环境齐备度；验证：必须具备真实调用或产物验收凭据方达生产可用">?</span>
        </th>
        <th class="c">启用</th><th class="c">默认</th>
      </tr></thead>
      <tbody>${body}</tbody>
      </table>
    </div>
  </div>
  </div>

  <div data-eng-panel="catalog"${activeEngineTab === 'catalog' ? '' : ' hidden'}>
  <div class="card">
    <div class="card-head">
      <div style="display:flex;align-items:center">
        <h2>引擎</h2>
        <span class="help-tip">
          <span class="help-icon">?</span>
          <span class="tip-pop tip-right">
            <span class="tip-title">适配器引擎清单说明</span>
            <div class="tip-desc">代码库 <code>adapters.py</code> 适配器总表，属于事实规格层（只读）。</div>
            <ul class="tip-list">
              <li><b>数据来源</b>：代码库 <code>adapters.py</code> 适配器总表，属于事实规格层（只读）。</li>
              <li><b>参数核验状态</b>：标「已核验」代表官方 schema 参数与默认值经代码验证并自动预填；「未核验」仅透传自定义参数。</li>
              <li><b>服务型引擎</b>：如 ComfyUI / Draw Things / Ollama 已支持端点探活；其中 ComfyUI 已接通生图工作流执行、节点实例选择与 Checkpoint 选型。</li>
            </ul>
          </span>
        </span>
      </div>
    </div>
    <div class="table-wrap"><table class="tbl-fixed mc-adapter-table" data-ops="wide" aria-label="引擎清单">
      <colgroup>
        <col style="width:160px">
        <col style="width:100px">
        <col style="width:160px">
        <col style="width:80px">
        <col style="width:100px">
        <col style="width:160px">
        <col style="width:140px">
      </colgroup>
      <thead><tr><th>引擎</th><th>位置</th><th>能力</th><th class="c">模型档</th>
        <th>参数核验</th><th>连接方式（变量名）</th><th>最近检查</th></tr></thead>
      <tbody>${engineRows}${unintegrated}</tbody>
    </table></div>
  </div>
  </div>

  <div data-eng-panel="instances"${activeEngineTab === 'instances' ? '' : ' hidden'}>
  ${engineInstancesCard()}
  </div>`;
}

/* ================= 工作区 1b · 引擎实例（0040） ================= */
/**
 * 这一张卡是"端点住在哪"的那一格。后端 W-B 就建好了表与五个接口，
 * 但界面一直没接——于是 `engines.probe()` 的提示「在「引擎管理 · 引擎实例」里
 * 加一条端点」指向一个不存在的界面，而人只能去改库。
 *
 * 三条与后端同一口径的边界，卡片里必须写出来：
 *   * engine_code 必须在清单里（实例不能凭空发明 provider）；
 *   * 健康是**现查**的，库里没有那一列，所以"停用的实例不探测"；
 *   * 密钥只到"变量名 + 有没有值"，值永不显示。
 */
/**
 * 「上次探测」那一行（0042）。
 *
 * 为什么卡面上要有它：`GET /api/engines` 的健康是**这一次**现查的，而
 * 「上次是什么时候探的」是另一件事——engine 那一族以前不落任何痕，所以
 * "这台上周还连不连得上"谁也答不上来。现在有了留痕，就得把最近的结论摆出来，
 * 否则人还是会以为"我看到的这个绿色是刚才测的"。
 *
 * 三档写法，各有各的必要：
 *   从没探过 → 明说"从没探测过"，不假装刚查过；
 *   建实例时顺手探的 → 标明"建实例时"，别让人以为是自己点过；
 *   人按过「探测」    → 给时间（相对时间，全站同一定义）与耗时。
 */
export function probeHistoryLine(it) {
  if (!it.last_probe_at) {
    return '<div class="hint">还没有探测记录</div>';
  }
  const when = String(it.last_probe_at).slice(0, 16);
  const rel = agoText(it.last_probe_age_seconds);
  const via = it.last_probe_source === 'create' ? '建实例时顺手探的' : '手动探测';
  const ms = it.last_probe_latency_ms != null ? ` · ${it.last_probe_latency_ms} ms` : '';
  return `<div class="hint" title="${escapeHtml(it.last_probe_detail || '')}">
    上次 ${escapeHtml(when)}${rel ? `（${escapeHtml(rel)}）` : ''}
    · ${escapeHtml(via)}${escapeHtml(ms)}</div>`;
}

/**
 * 一条实例的探测历史（0042）。
 *
 * 为什么用弹窗而不是卡面上多一行：卡面那一行只回答「上次什么时候探的」，
 * 而「这台是不是三天两头掉线」要看几条才答得上来。20 条塞进表格一行会把
 * 整张表撑成三层楼，所以另开一屏。
 *
 * 三条要知道的事都写在这一屏里：
 *  1. 历史**只回答过去**——现在通不通仍看卡面上那枚现查的徽章；
 *  2. `create` 那条是「建实例时顺手探的」，不是人点过；
 *  3. 每行都给了耗时与距上一次的间隔，掉线有没有规律一眼看得出来。
 */
export function openProbeHistory(data) {
  const items = data.items || [];
  const rows = items.map((it, i) => {
    const next = items[i + 1];
    // 与更早那条之间隔了多久：同一个端点连着探两次都说连不上，
    // 和「隔了三天才探一次」，说的不是一回事。
    const gap = next && it.age_seconds != null && next.age_seconds != null
      ? fmtGap(it.age_seconds - next.age_seconds) : '';
    return `<tr>
      <td class="t-dim">${escapeHtml(String(it.created_at || '').slice(0, 16))}</td>
      <td>${healthChip({ state: it.state, detail: it.detail })}</td>
      <td class="hint">${it.source === 'create' ? '建实例时顺手探的' : '手动探测'}</td>
      <td class="hint mono">${escapeHtml(it.engine_model || '—')}</td>
      <td class="num t-dim">${it.latency_ms != null ? it.latency_ms + ' ms' : '—'}</td>
      <td class="hint">${escapeHtml(gap || '')}</td>
    </tr>`;
  }).join('');
  const body = items.length
    ? `<div class="table-wrap"><table><thead><tr>
        <th>什么时候</th><th>结果</th><th>怎么探的</th><th>引擎自述的模型</th>
        <th class="num">耗时</th><th>距上一次</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`
    : '<p class="hint">这条实例还没有探测记录。点「探测」会留下第一条。</p>';
  const host = document.createElement('div');
  host.className = 'modal';
  host.innerHTML = `<div class="modal-box wide">
      <div class="modal-head neutral">探测历史</div>
      <div class="modal-body">${body}
        <p class="note" style="margin:12px 0 0"><b>这一屏只讲过去。</b>
          现在通不通看引擎实例那枚徽章（每次现查）${escapeHtml((data && data.note) || '')}</p>
      </div>
      <div class="modal-actions"><button class="btn" data-close-probes>关闭</button></div>
    </div>`;
  document.body.appendChild(host);
  const close = () => host.remove();
  host.addEventListener('click', (e) => {
    if (e.target === host || e.target.closest('[data-close-probes]')) close();
  });
  host.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
}

/**
 * 引擎连接检查结果窗（页头「检查引擎连接」按完弹出）。
 *
 * 数据来自 `GET /api/engines`，**这是"引擎列表"的权威口径**：库里每一台
 * 登记过的实例一行，带着它自己的端点（`engine_instance` 的行），
 * 后端逐台按那个端点真发一次 HTTP 现查（列表档 0.8 秒超时）。
 *
 * 为什么不用 `POST /api/models/probe` 的 `probed`：那个数组是按
 * `engine_code` **去重**过的，回答的是"这一家引擎通不通"，不是"我登记的
 * 这几台在哪、通不通"。同一家引擎登记了两台机器时，probed 只留第一台
 * （`engine_instance.pick()` 选出来的那台）的结论，另一台的死活它根本
 * 看不见——照它渲染的结果窗会替没探过的那台印一个它没有的结论。
 *
 * 三档状态各说各的，不许互相冒充：
 *   · `ok`——连上了。只证明进程在线、端点答话。
 *   · `missing`——配了但服务不在（人要去把应用和 API Server 打开）。
 *   · `unknown`——平台没查：已停用，或连接方式还没有探测分支。
 *
 * 「引擎在线」与「模型可用」是两件事：这一屏只讲前者。后者要过验证那几关，
 * 后端 `_status_of` 里任何一档都不许往上跳，这里也不许替它跳。
 *
 * 第二段是**云端**（2026-11-08 补）。云端引擎不在实例表里，权威口径是
 * `POST /api/models/probe` 返回的 `cloud` 数组（后端 `cloud_probe.py`）：
 * 逐家去供应商网关问一次"路通不通、钥匙对不对"。它和第一段问的不是同一个
 * 问题，所以各说各话、不合并成一句总数——把"云端 2 家"混进"现查 N 台"里
 * 会让人以为本机有台机器没连上。
 */
export async function probeAllConnections() {
  const initial = await api.engines();
  const targets = (initial?.items || []).filter((it) => it.enabled && !it.probe_unsupported);
  const [probeRes,...results] = await Promise.all([
    api.probeModels(true),
    ...targets.map((it) => api.probeEngine(it.id).catch(() => null)),
  ]);
  const engineList = await api.engines();
  if (!Array.isArray(engineList?.items)) throw Error('无法读取实例清单');
  // 实例表是上次快照。网络失败、回执串号或探测途中新增的实例均不能沿用旧的绿色结果。
  const checks = new Map(targets.map((r,i)=>[r.id,results[i]]));
  engineList.items = engineList.items.map(r=>{
    if (!r.enabled || r.probe_unsupported) return r;
    const receipt = checks.get(r.id);
    const valid = receipt?.id===r.id && !!receipt.state;
    return {...r,health_state:valid ? receipt.state : 'unknown',
      health_detail:valid ? receipt.detail : '本次未取得对应的探测结果，请重试。'};
  });
  return { engineList, cloudRows: probeRes?.cloud };
}

export function openProbeResults(payload, cloudRows) {
  // ---- 即时开窗优化（2026-11-14）----
  // 支持两种调用姿势：
  //   1. openProbeResults(null, null)  — 加载态：瞬间弹窗 + 骨架流光屏
  //   2. openProbeResults(payload, cloudRows)  — 原有的数据态
  // 调用方可以拿返回的 handle 在数据就绪后 handle.update(payload, cloudRows)，
  // 弹窗就地平滑替换为真实内容，不闪不抖。
  const loading = payload === null || payload === undefined;

  // `cloud` 为空有两种完全不同的原因，不许用同一句话糊过去：
  //   · 这个后端根本不返回 `cloud` 键（服务没重启到带 cloud_probe 的那一版）——
  //     那是部署问题，必须说出来，否则人以为"云端都好好的、只是没显示"。
  //     真出过一次：前端与磁盘源码都含云端段，跑着的进程还是旧代码，
  //     结果窗安安静静少了一整段，底部却照旧宣称"真去网关发了一次 GET"。
  //   · 返回了空数组——云端一家都没登记，那是正常的"没有可查对象"。

  // 这一整块派生逻辑必须在「启动服务之后重画」时能再跑一遍，所以包成函数：
  // 入参是新的 payload，出参是这一屏要的几段 HTML。
  function derive(inst2, cloudRows2) {
    const items = (inst2 || {}).items || [];
    const cloud = Array.isArray(cloudRows2) ? cloudRows2 : [];
    const cloudMissing = cloudRows2 === undefined || cloudRows2 === null
      || !Array.isArray(cloudRows2);
    const rank = (it) => !it.enabled || it.probe_unsupported ? 2 : it.health_state === 'ok' ? 1 : 0;
    const details = (text) => `<details class="probe-details"><summary>查看诊断信息 ▾</summary><div>${escapeHtml(text || '暂无详细信息')}</div></details>`;
    const rowsNow = [...items].sort((a, b) => rank(a) - rank(b)).map((it) => {
      const ok = it.health_state === 'ok';
      const skipped = !it.enabled || it.probe_unsupported;
      const label = !it.enabled ? '已暂停调度' : it.probe_unsupported ? '探测未实现' : ok ? '连接成功' : it.health_state === 'missing' ? '连接失败' : '暂无法检查';
      const tone = skipped ? 'gray' : ok ? 'green' : 'red';
      const reason = /Connection refused/i.test(it.health_detail || '') ? '服务未启动或端口未监听' : ok ? '端点已响应，模型可用性需另行验证' : '请查看详情确认原因';
      let actBtn = '<span class="hint">—</span>';
      if (!it.enabled) {
        actBtn = `<button type="button" class="btn sm" data-probe-enable="${it.id}" title="恢复该实例接入模型中心调度">恢复调度</button>`;
      } else if (it.can_control || it.launch_ready) {
        if (ok) {
          actBtn = `<button type="button" class="btn-probe-action btn-stop-engine" data-probe-stop="${it.id}" title="关闭本机常驻服务物理进程（优雅退出）">
            <span class="act-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-stop"/></svg></span><span>关闭进程</span>
          </button>`;
        } else if (isEngineProbing(it.id)) {
          actBtn = `<button type="button" class="btn-probe-action btn-probing-engine" data-probe-probing="${it.id}" title="已拉起服务，后台正在持续自动探测中（最长3分钟）…点击可立即手动探测">
            <span class="act-icon rotating-spin"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-retry"/></svg></span><span>自动探测中…</span>
          </button>`;
        } else {
          actBtn = `<button type="button" class="btn-probe-action btn-launch-engine" data-act-launch="${it.id}" title="${escapeHtml(it.launch_note || '拉起本地常驻服务物理进程并等待端口就绪')}">
            <span class="act-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-play"/></svg></span><span>拉起进程</span>
          </button>`;
        }
      } else if (!it.probe_unsupported) {
        actBtn = `<button type="button" class="btn sm" data-probe-single="${it.id}" title="立即探测该远程/外部实例连通性并同步状态"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-search"/></svg>探测</button>`;
      }
      return `<tr>
        <td class="probe-col-name">
          <div class="probe-engine-name">${escapeHtml(it.display_name || it.engine_label || it.engine_code)}</div>
          <div class="probe-endpoint-badge mono" title="服务监听端点">${escapeHtml(it.endpoint || '未配置端点')}</div>
        </td>
        <td class="probe-col-result">
          <div class="probe-result-stack">
            <div class="probe-chip-row">
              <span class="chip ${tone}">${label}</span>
              <span class="probe-reason-text">${skipped ? '本轮未检查' : escapeHtml(reason)}</span>
            </div>
            ${details([it.health_detail, it.engine_code, it.connection_type, it.note].filter(Boolean).join(' · '))}
          </div>
        </td>
        <td class="probe-col-action">
          <div class="probe-action-box">${actBtn}</div>
        </td>
      </tr>`;
    }).join('');

    const queried = items.filter((it) => it.enabled && !it.probe_unsupported);
    const okN = queried.filter((it) => it.health_state === 'ok').length;
    const badN = queried.filter((it) => it.health_state === 'missing').length;
    const skipped = items.length - queried.length;
    const unknownN = queried.length - okN - badN;
    const cloudOk = cloud.filter((row) => row.state === 'ok').length;
    const cloudSummary = cloudMissing ? '云端未检查' : cloud.length
      ? `云端 ${cloud.length} 家 · ${cloudOk} 家鉴权通过` : '云端尚未登记';
    const badTotal = badN + unknownN;

    const verdict = `<div class="probe-summary-card">
      <div class="summary-stat-grid">
        <div class="summary-metric">
          <span class="metric-label">本地服务概况</span>
          <div class="metric-tags">
            <span class="stat-pill pill-total">${queried.length} 项检查</span>
            <span class="stat-pill ${okN > 0 ? 'pill-green' : 'pill-gray'}">
              <span class="pill-dot"></span>${okN} 项正常在线
            </span>
            ${!queried.length ? `<span class="stat-pill pill-gray">${inst2?.failed ? '本次检查失败' : '本轮未检查'}</span>` : badTotal > 0 ? `
              <span class="stat-pill pill-red">
                <span class="pill-dot"></span>${badTotal} 项未连通
              </span>
            ` : `
              <span class="stat-pill pill-green-soft">全部就绪</span>
            `}
            ${skipped > 0 ? `<span class="stat-pill pill-gray">${skipped} 项跳过</span>` : ''}
          </div>
        </div>
        <div class="summary-divider"></div>
        <div class="summary-metric">
          <span class="metric-label">云端网关鉴权</span>
          <div class="metric-tags">
            <span class="stat-pill ${cloudOk > 0 ? 'pill-gold' : 'pill-gray'}">
              <span class="pill-dot"></span>${cloudSummary}
            </span>
          </div>
        </div>
      </div>
    </div>`;

    const colgroup = `<colgroup>
      <col style="width:36%">
      <col style="width:44%">
      <col style="width:20%">
    </colgroup>`;

    const body = inst2?.failed ? '<p class="note">未能取得检查结果，请重新检查。</p>' : items.length ? `
      <div class="probe-section-head">
        <h3 class="probe-section-title"><span class="section-dot dot-local"></span>本地常驻引擎</h3>
        <span class="section-hint">管理本机服务物理进程与端点连通性</span>
      </div>
      <div class="table-wrap">
        <table class="tbl-fixed probe-table">
          ${colgroup}
          <thead><tr><th>引擎 / 端点</th><th>检查结果与诊断</th><th style="text-align:right;padding-right:18px">操作</th></tr></thead>
          <tbody>${rowsNow}</tbody>
        </table>
      </div>` : '<p class="note">尚未登记引擎实例，请进入引擎管理添加端点。</p>';

    // 云端一段：逐家供应商一行，结论来自 cloud_probe（去供应商网关问一次）。
    const CLOUD_CHIP = {
      ok: ['green', '端点可达 · 鉴权通过'],
      auth_rejected: ['red', '路通、钥匙被拒'],
      unreachable: ['red', '连不上'],
      no_key: ['amber', '没配密钥'],
      no_endpoint: ['amber', '无可探端点'],
    };
    const cloudRowsNow = [...cloud].sort((a, b) => Number(a.state === 'ok') - Number(b.state === 'ok')).map((c) => {
      const [tone, word] = CLOUD_CHIP[c.state] || ['amber', c.state || '未知'];
      let endpoint = c.key_env || '未配置端点';
      try { endpoint = new URL(c.url).origin; } catch { /* 无有效地址时显示配置项 */ }
      return `<tr>
        <td class="probe-col-name">
          <div class="probe-engine-name">${escapeHtml(c.label || c.provider)}</div>
          <div class="probe-endpoint-badge mono" title="网关地址或鉴权变量">${escapeHtml(endpoint)}</div>
        </td>
        <td class="probe-col-result">
          <div class="probe-result-stack">
            <div class="probe-chip-row">
              <span class="chip ${tone}">${escapeHtml(word)}</span>
              <span class="probe-reason-text">${c.state === 'ok' ? '网关握手通过，未验证实际生成' : '请检查连接或配置'}</span>
            </div>
            ${details([c.provider, c.capability, c.url, c.detail].filter(Boolean).join(' · '))}
          </div>
        </td>
        <td class="probe-col-action">
          <div class="probe-action-box">
            <span class="chip-remote-hint" title="云端引擎由供应商网关托管鉴权，无需本地进程操作">外部网关</span>
          </div>
        </td>
      </tr>`;
    }).join('');

    const cloudVerdict = !inst2?.failed && cloudMissing
      ? '<p class="note"><span class="chip red">没查</span> 后端没返回 <code>cloud</code> 段，请检查服务版本并重启。</p>'
      : '';
    const cloudBody = cloud.length
      ? `<div class="probe-section-head" style="margin-top:20px">
          <h3 class="probe-section-title"><span class="section-dot dot-cloud"></span>云端供应商网关</h3>
          <span class="section-hint">验证商业 API 供应商网关可达性与密钥鉴权</span>
        </div>
        <div class="table-wrap">
          <table class="tbl-fixed probe-table">
            ${colgroup}
            <thead><tr><th>引擎 / 端点</th><th>检查结果与诊断</th><th style="text-align:right;padding-right:18px">服务类型</th></tr></thead>
            <tbody>${cloudRowsNow}</tbody>
          </table>
        </div>`
      : '';
    return { verdict, body, cloudVerdict, cloudBody, cloud };
  }

  const host = document.createElement('div');
  host.className = 'modal probe-results';
  host.innerHTML = `<div class="modal-box wide">
      <div class="modal-head neutral probe-modal-head">
        <div class="probe-head-title-wrap">
          <div class="probe-head-badge-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-pulse"/></svg></div>
          <div>
            <h2 class="probe-head-main-title">引擎连接检查</h2>
            <div class="probe-head-sub-title">实时探活本机常驻服务物理进程与云端供应商网关</div>
          </div>
        </div>
        <div class="probe-head-right">
          <span class="chip plain live-indicator"><span class="live-dot"></span>实时现查</span>
          <button type="button" class="btn-close-modal" data-close-probe-res title="关闭弹窗">✕</button>
        </div>
      </div>
      <div class="modal-body" data-probe-body></div>
      <div class="modal-actions">
        <button type="button" class="btn ghost btn-manage-link" data-manage-engines>
          <span>进入引擎管理</span>
          <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M6 12l4-4-4-4"/>
          </svg>
        </button>
        <span role="status" data-probe-status></span>
        <div class="modal-actions-right">
          <button type="button" class="btn primary" data-recheck>
            <span style="display:inline-block;margin-right:4px">↻</span>重新检查
          </button>
          <button type="button" class="btn ghost" data-close-probe-res>关闭</button>
        </div>
      </div>
    </div>`;
  document.body.appendChild(host);
  const close = () => host.remove();

  // ---- 骨架加载态（2026-11-14）----
  // 加载态下先画流光骨架屏，让用户瞬间看到弹窗在干活；
  // 数据到了再用 paintWith 一次性替换为真实内容。
  const skeletonHTML = `<div class="probe-loading">
    <p style="margin:0 0 16px;color:var(--fg2)">正在探测引擎连接与云端网关…</p>
    <div class="skeleton-shimmer" style="height:14px;border-radius:6px;margin-bottom:12px;width:70%"></div>
    <div class="skeleton-shimmer" style="height:44px;border-radius:8px;margin-bottom:10px"></div>
    <div class="skeleton-shimmer" style="height:44px;border-radius:8px;margin-bottom:10px"></div>
    <div class="skeleton-shimmer" style="height:44px;border-radius:8px;margin-bottom:10px"></div>
    <div class="skeleton-shimmer" style="height:14px;border-radius:6px;margin-top:18px;width:45%"></div>
  </div>`;

  // 主体内容抽成函数：启动服务之后要**就地重画这一屏**，不是关掉弹窗。
  // 原来的实现是 alertNotify + 派 app:refresh + close()——close() 直接把节点删了，
  // 而 app:refresh 又重绘整页，人根本看不到这一轮的结果（2026-11-12 用户反馈
  // 「点了启动服务弹窗就直接消失了，不能在原来的弹窗刷新吗」）。
  const footerNote = '';
  // 屏内结论行（启动结果写在这里，重画后仍然保留）
  let noticeLine = '';
  const bodyEl = host.querySelector('[data-probe-body]');
  // paintWith 用**新数据**重画这一屏；不传就用最初那次的数据。
  const paintWith = (inst2, cloudRows2) => {
    const d = derive(inst2 === undefined ? payload : inst2,
                     cloudRows2 === undefined ? cloudRows : cloudRows2);
    bodyEl.innerHTML = d.verdict + d.body
      + (d.cloud.length ? '<h3 class="probe-section">云端引擎</h3>' : '')
      + d.cloudVerdict + d.cloudBody + footerNote
      + (noticeLine ? `<p class="note" data-launch-notice style="margin:10px 0 0">${noticeLine}</p>` : '');
    bodyEl.querySelectorAll('[data-probe-enable]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        btn.textContent = '恢复中…';
        const status = host.querySelector('[data-probe-status]');
        let enabled = false;
        try {
          await api.patchEngine(btn.dataset.probeEnable, { enabled: true });
          enabled = true;
          payload = await api.engines();
          if (!host.isConnected) return;
          paint();
          status.textContent = '实例已恢复调度，连接状态已更新';
        } catch (err) {
          status.textContent = enabled
            ? `实例已恢复调度，但状态刷新失败，请重新检查：${err.message}`
            : `恢复调度失败：${err.message}`;
        } finally {
          btn.disabled = false;
          btn.textContent = '恢复调度';
        }
      });
    });
    bindLaunch();
    bindProbing();
    bindSingleProbe();
    bindStop();
  };
  const paint = () => paintWith(payload, cloudRows);
  // 首次绘制：加载态画骨架，数据态直接画内容
  if (loading) {
    bodyEl.innerHTML = skeletonHTML;
    host.querySelector('[data-probe-status]').textContent = '正在探测…';
    host.querySelector('[data-recheck]').disabled = true;
  } else {
    paint();
  }
  host.addEventListener('click', (e) => {
    if (e.target === host || e.target.closest('[data-close-probe-res]')) close();
  });
  host.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

  host.querySelector('[data-manage-engines]').addEventListener('click', () => {
    close();
    gotoEntry({ module: 'models', sub: 1 });
  });
  host.querySelector('[data-recheck]').addEventListener('click', async (event) => {
    const btn = event.currentTarget;
    const status = host.querySelector('[data-probe-status]');
    btn.disabled = true; status.textContent = '正在检查…';
    try {
      const { engineList, cloudRows: nextCloud } = await probeAllConnections();
      payload = engineList; cloudRows = nextCloud;
      if (host.isConnected) {
        paint();
        status.textContent = '检查已更新';
        window.dispatchEvent(new CustomEvent('app:refresh'));
      }
    } catch (err) {
      payload = {items:[],failed:true}; cloudRows = null;
      if (host.isConnected) paint();
      status.textContent = `检查失败：${err.message}`;
    }
    finally { btn.disabled = false; }
  });

  function bindSingleProbe() {
    for (const btn of host.querySelectorAll('[data-probe-single]')) {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.probeSingle;
        const status = host.querySelector('[data-probe-status]');
        const prev = [...btn.childNodes];
        btn.setAttribute('aria-busy', 'true');
        btn.disabled = true;
        btn.textContent = '探测中…';
        try {
          const probe = await api.probeEngine(id);
          const fresh = await api.engines();
          if (!host.isConnected) return;
          const updatedItem = (fresh?.items || []).find((x) => String(x.id) === String(id));
          if (payload?.items && updatedItem) {
            payload = {
              ...payload,
              items: payload.items.map((x) => (String(x.id) === String(id) ? updatedItem : x)),
            };
          } else {
            payload = fresh;
          }
          paintWith(payload);
          if (status) {
            status.textContent = probe?.state === 'ok'
              ? `探测完成：已连通（${probe.latency_ms ?? 0} ms）`
              : `探测完成：${probe?.detail || '暂未连通'}`;
          }
          window.dispatchEvent(new CustomEvent('app:refresh'));
        } catch (err) {
          if (status) status.textContent = `探测失败：${err.message}`;
        } finally {
          if (btn.isConnected) {
            btn.disabled = false;
            btn.removeAttribute('aria-busy');
            btn.replaceChildren(...prev);
          }
        }
      });
    }
  }

  async function bindProbing() {
    for (const btn of host.querySelectorAll('[data-probe-probing]')) {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.probeProbing;
        const label = [...btn.childNodes];
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        btn.textContent = '探测中…';
        try {
          const probe = await api.probeEngine(id);
          if (probe?.state === 'ok' || probe?.ok) {
            stopEngineWatchdog(id);
            payload = await api.engines();
            if (!host.isConnected) return;
            paintWith(payload);
            host.querySelector('[data-probe-status]').textContent = '🎉 服务已连接就绪！';
            window.dispatchEvent(new CustomEvent('app:refresh'));
          } else {
            host.querySelector('[data-probe-status]').textContent = `尚未连通：${probe?.detail || '端口未就绪'}，后台看门狗继续探测中…`;
          }
        } catch (e) {
          host.querySelector('[data-probe-status]').textContent = `探测异常：${e.message}`;
        } finally {
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
          btn.replaceChildren(...label);
        }
      });
    }
  }

  // 启动按钮的点击要绑在**这个弹窗自己**身上（2026-11-12 修）。
  // 它由这里 append 到 body、不在 #view-root 里，所以 mountEngineInstances
  // 里那次 root.querySelectorAll 永远选不到它——实测：按钮画得出来、
  // 点下去没有任何反应（不报错、也不发请求），比不画更糟。
  //
  // **启动完就地重画这一屏，不关弹窗**。原来这里是
  // `alertNotify(...) + 派 app:refresh + close()`：close() 直接删节点，
  // 而 app:refresh 又重绘整页——人会看到弹窗凭空消失，且这一轮结果
  // 一个字都没读到（用户原话：「弹窗就直接消失了，不能在原来的弹窗刷新吗」）。
  // 现在的顺序是：拉一次最新实例列表 → 用新数据重画 → 结论写在屏内一行。
  async function bindLaunch() {
    for (const btn of host.querySelectorAll('[data-act-launch]')) {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.actLaunch;
        const label = [...btn.childNodes];
        btn.setAttribute('aria-busy', 'true');
        btn.disabled = true;
        btn.textContent = '启动中…';   // 后端最多等 6 秒，必须有可见反馈
        let out = null;
        let err = null;
        try {
          out = await api.launchEngine(id);
          out = await waitForStartedEngine(id, out, () => host.isConnected, () => {
            btn.textContent = '等待连接…';
            host.querySelector('[data-probe-status]').textContent = '应用正在启动，连接成功后自动更新状态…';
          });
        } catch (e) {
          err = e;
        }
        if (!host.isConnected) return;
        btn.disabled = false;
        btn.removeAttribute('aria-busy');
        btn.replaceChildren(...label);

        if (out?.reachable) {
          stopEngineWatchdog(id);
        } else if (out?.started) {
          startEngineWatchdog(id, {
            onProbeOk: async () => {
              if (!host.isConnected) return;
              try {
                const fresh = await api.engines();
                if (!host.isConnected) return;
                payload = fresh;
                paintWith(fresh);
                host.querySelector('[data-probe-status]').textContent = '🎉 服务已连接就绪！';
              } catch { /* ignore */ }
            },
          });
        }

        // 屏内结论：把后端那句话原样写到这一屏底部，重画之后仍然保留。
        noticeLine = (err
          ? '启动失败：' + (err && err.message ? err.message : String(err))
          : (out?.reachable
              ? (out.message || '服务已连接，就绪。')
              : (out?.started
                  ? '🚀 服务已拉起，后台看门狗正在持续自动探测中（最长3分钟）。进入工作流后将自动就绪。'
                  : (out && out.message) || '已请求启动。')))
          .replace(/&/g, '&amp;').replace(/</g, '&lt;');

        // 重画要的是**全部实例**的新状态，而 launch 只回这一台，所以再取一次列表。
        try {
          const fresh = await api.engines();
          if (!host.isConnected) return;
          payload = fresh;
          paintWith(fresh);
          host.querySelector('[data-probe-status]').textContent = out?.reachable ? '服务已连接，就绪。' : (out?.started ? '已拉起，后台持续自动探测中…' : '');
          window.dispatchEvent(new CustomEvent('app:refresh'));
        } catch {
          paint();     // 取不到新数据就至少把结论行画出来
        }
      });
    }
  }

  async function bindStop() {
    for (const btn of host.querySelectorAll('[data-probe-stop]')) {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.probeStop;
        stopEngineWatchdog(id);
        const label = [...btn.childNodes];
        btn.setAttribute('aria-busy', 'true');
        btn.disabled = true;
        btn.textContent = '关闭中…';
        let out = null;
        let err = null;
        try {
          out = await api.stopEngine(id);
        } catch (e) {
          err = e;
        }
        if (!host.isConnected) return;
        btn.disabled = false;
        btn.removeAttribute('aria-busy');
        btn.replaceChildren(...label);

        noticeLine = (err
          ? '关闭失败：' + (err && err.message ? err.message : String(err))
          : (out && out.message) || '已请求关闭。')
          .replace(/&/g, '&amp;').replace(/</g, '&lt;');

        try {
          const fresh = await api.engines();
          if (!host.isConnected) return;
          payload = fresh;
          paintWith(fresh);
          host.querySelector('[data-probe-status]').textContent = out?.stopped ? '服务已停止运行。' : '';
          window.dispatchEvent(new CustomEvent('app:refresh'));
        } catch {
          paint();
        }
      });
    }
  }

  // 返回控制句柄：调用方拿到后可以用 update() 从加载态平滑切换到真实内容，
  // 也可以用 isAlive() 判断弹窗是否还在 DOM 里（用户可能提前手动关掉）。
  return {
    /** 用真实数据替换骨架屏（加载态 → 数据态）。 */
    update(newPayload, newCloudRows) {
      payload = newPayload;
      cloudRows = newCloudRows;
      if (!host.isConnected) return;
      paintWith(newPayload, newCloudRows);
      host.querySelector('[data-probe-status]').textContent = '';
      host.querySelector('[data-recheck]').disabled = false;
    },
    /** 弹窗是否仍挂在 DOM 上。 */
    isAlive() { return host.isConnected; },
  };
}

/** 两条探测之间隔了多久。数字都是秒；负值（同一秒内）当 0。 */
export function fmtGap(seconds) {
  const n = Math.max(0, Number(seconds) || 0);
  if (n < 60) return `${n} 秒`;
  if (n < 3600) return `${Math.floor(n / 60)} 分钟`;
  if (n < 86400) return `${Math.floor(n / 3600)} 小时`;
  return `${Math.floor(n / 86400)} 天`;
}

let addInstOpen = false;

export function engineInstStatusCell(it) {
  const badge = !it.enabled ? '<span class="chip gray">已暂停调度</span>'
    : it.probe_unsupported ? '<span class="chip amber">探测未实现</span>'
    : it.health_state==='ok' ? '<span class="chip green">端点就绪</span>'
    : ['missing','error','down'].includes(it.health_state) ? '<span class="chip red">连接异常</span>'
    : '<span class="chip amber">待探测</span>';

  // 避免模型名称重复打印：如果 health_detail 已经包含 engine_model，则不单列模型行
  let modelLine = '';
  if (it.engine_model && (!it.health_detail || !it.health_detail.includes(it.engine_model))) {
    modelLine = `<div class="inst-model-chip" title="当前加载模型：${escapeHtml(it.engine_model)}"><span class="k">模型</span> <code class="mono">${escapeHtml(it.engine_model)}</code></div>`;
  }

  let detailLine = '';
  if (it.enabled && it.health_detail) {
    const isErr = it.health_state === 'missing' || it.health_state === 'down' || it.health_detail.includes('Errno') || it.health_detail.includes('连不上');
    if (isErr) {
      detailLine = `<div class="inst-err-box" title="${escapeHtml(it.health_detail)}"><span class="warn-dot">⚠</span> ${escapeHtml(it.health_detail)}</div>`;
    } else {
      detailLine = `<div class="hint t-wrap">${escapeHtml(it.health_detail.replace('请点击环境检查','请点击探测'))}</div>`;
    }
  }

  let probingLine = '';
  if (isEngineProbing(it.id) && it.health_state !== 'ok') {
    probingLine = '<div class="hint mono" style="color:var(--sky,#38bdf8);margin-top:2px">⏳ 后台自动探活中（连通后将自动点亮）…</div>';
  }

  return `<div class="inst-status-wrap">
    <div class="inst-status-head">${badge}</div>
    ${modelLine}
    ${detailLine}
    ${probingLine}
    ${probeHistoryLine(it)}
  </div>`;
}

const CLOUD_PROVIDER_LABELS = {
  manual: '手工接入',
  colab: 'Google Colab',
  autodl: 'AutoDL',
  runpod: 'RunPod',
  vast: 'Vast.ai',
  local: '本机硬件',
};

function gpuSpecSummary(it) {
  const parts = [];
  const provLabel = CLOUD_PROVIDER_LABELS[it.cloud_provider] || it.cloud_provider || '';
  if (provLabel && (it.cloud_provider !== 'manual' || it.gpu_name || it.vram_gb || it.hourly_price_micros != null)) {
    if (!it.display_name) parts.push(provLabel);
  }
  if (it.gpu_name && it.gpu_name!==it.display_name) parts.push(it.gpu_name);
  if (it.vram_gb) parts.push(`${it.vram_gb}GB`);
  if (it.hourly_price_micros != null) {
    parts.push(`${formatMoney(it.hourly_price_micros, it.currency,{exact:true})}/h`);
  }
  if (it.idle_stop_minutes) parts.push(`闲置 ${it.idle_stop_minutes}m`);
  return parts.join(' · ');
}

/** 引擎实例那一张卡（0040 端点表 ＋ 0042 探测留痕 ＋ P0 算力规格/时薪）。 */
export function engineInstancesCard() {
  const inst = cache.engines
    || { items: [], connection_types: ['local_http'], service_engines: [] };
  const items = inst.items || [];
  const service = inst.service_engines || [];

  // 可选的引擎 code：清单里出现过的都算（后端 `_adapter_for` 只认清单），
  // 但服务型排前面并标出来——只有它们会真发 HTTP 去问端点。
  const seen = new Set();
  const choices = [];
  (cache.manifest?.adapters || []).forEach((a) => {
    if (seen.has(a.code)) return;
    seen.add(a.code);
    choices.push({ code: a.code, label: a.label, served: service.includes(a.code) });
  });
  choices.sort((a, b) => (b.served - a.served) || a.code.localeCompare(b.code));
  const codeOpts = choices.map((c) => `<option value="${escapeHtml(c.code)}">${
    escapeHtml(c.label)}（${escapeHtml(c.code)}）${c.served ? '' : ' · 非服务型'}</option>`).join('');

  const rows = items.map((it) => {
    const engine = choices.find((c) => c.code === it.engine_code);
    const name = it.display_name || it.engine_label || it.engine_code;
    const secret = it.shared_secret_env
      ? `<code>${escapeHtml(it.shared_secret_env)}</code>
         ${it.secret_present ? '<span class="chip green">有值</span>'
                            : '<span class="chip amber">变量没值</span>'}`
      : '<span class="hint">—</span>';
    const specText = gpuSpecSummary(it);
    return `<tr class="engine-inst" data-inst="${it.id}" ${nodeAttributes(it)}>
      <td class="t-strong" title="引擎标识：${escapeHtml(it.engine_code)}">
        <div><span class="chip plain">${escapeHtml(hostLabel(it))}</span> ${escapeHtml(name)} <small data-gpu-info>#${it.id} · ${escapeHtml(it.engine_code)}</small>${engine && !engine.served ? '<span class="chip xs gray" style="margin-left:5px;vertical-align:middle">非服务型</span>' : ''}</div>
        ${specText ? `<div class="t-dim t-meta" style="margin-top:3px">${escapeHtml(specText)}</div>` : ''}
      </td>
      <td>
        <div class="inst-endpoint-cell">
          <code class="mono endpoint-text">${escapeHtml(it.endpoint)}</code>
          <span class="inst-endpoint-btns">
            <button type="button" class="btn-copy-mini" data-copy-endpoint="${escapeHtml(it.endpoint)}" aria-label="复制端点地址" title="复制端点地址">
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8">
                <rect x="5" y="5" width="8" height="8" rx="1.5"></rect>
                <path d="M3 11V3a1 1 0 0 1 1-1h8"></path>
              </svg>
            </button>
            <button type="button" class="btn-copy-mini" data-act-replace-url="${it.id}" aria-label="更换端点地址" title="更换端点地址，保留名称、规格、密钥变量与备注">
              <svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <path d="M13 4v4H9"></path>
                <path d="M3 12V8h4"></path>
                <path d="M3.8 6.2A5 5 0 0 1 12.6 4.6L13 5"></path>
                <path d="M12.2 9.8A5 5 0 0 1 3.4 11.4L3 11"></path>
              </svg>
            </button>
            ${it.endpoint.startsWith('http://127.0.0.1') || it.endpoint.startsWith('http://localhost') || it.endpoint.startsWith('https://')
              ? `<a href="${escapeHtml(it.endpoint)}" target="_blank" rel="noopener noreferrer" class="link-open-mini" aria-label="打开端点" title="在浏览器新标签页打开此端点">↗</a>` : ''}
          </span>
        </div>
      </td>
      <td><span class="hint">${escapeHtml(it.connection_type)}</span> ${secret}</td>
      <td>${engineInstStatusCell(it)}</td>
      <td class="t-dim">${escapeHtml(it.note || '')}</td>
      <td class="c inst-actions">
        <div class="inst-actions-grid">
          ${(it.enabled && (it.can_control ?? it.launch_ready)) ? (
            (it.is_running ?? (it.health_state === 'ok')) ? `
              <button type="button" class="btn-control-engine btn-stop-engine" data-act-stop="${it.id}"
                      title="关闭本机常驻服务物理进程（优雅退出）">
                <span class="ctrl-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-stop"/></svg></span>
                <span class="ctrl-label">关闭进程</span>
              </button>
            ` : isEngineProbing(it.id) ? `
              <button type="button" class="btn-control-engine btn-probing-engine" data-act-probing="${it.id}"
                      title="已拉起服务，后台正在持续自动探测中（最长 3 分钟）。连通后将自动点亮，点击可立即手动探测一次">
                <span class="ctrl-icon rotating-spin"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-retry"/></svg></span>
                <span class="ctrl-label">自动探测中…</span>
              </button>
            ` : `
              <button type="button" class="btn-control-engine btn-launch-engine" data-act-launch="${it.id}"
                      title="${escapeHtml(it.launch_note || '拉起本地常驻服务物理进程并等待端口就绪')}">
                <span class="ctrl-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-play"/></svg></span>
                <span class="ctrl-label">拉起进程</span>
              </button>
            `
          ) : `
            <div class="btn-control-engine btn-ctrl-placeholder" title="该实例为远程或无控制配方服务，不支持本机进程启停">
              <span class="ctrl-icon"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-globe"/></svg></span>
              <span class="ctrl-label">${it.enabled?'外部服务':'已停用'}</span>
            </div>
          `}
          <div class="inst-actions-subgrid">
            <button type="button" class="btn xs" data-act-probe="${it.id}" title="对该端点发起 HTTP 探活并记录探测留痕">探测</button>
            <button type="button" class="btn xs ghost" data-act-probes="${it.id}" title="查看最近探测留痕记录">看历史</button>
            <button type="button" class="btn xs ghost" data-act-edit-gpu="${it.id}" title="配置 GPU 型号、显存、算力来源与小时租赁单价">算力单价</button>
            <button type="button" class="btn xs ghost" data-act-toggle="${it.id}" data-to="${it.enabled ? 0 : 1}"
                    title="${it.enabled ? '暂停该实例调度（不终止后台运行中的进程）' : '恢复该实例接入模型中心调度'}">${
              it.enabled ? '暂停调度' : '恢复调度'}</button>
            <button type="button" class="btn xs danger ghost" data-act-uninst="${it.id}" title="注销该实例登记">撤实例</button>
          </div>
        </div>
      </td>
    </tr>`;
  }).join('');

  const empty = items.length ? '' : `<tr><td colspan="6"><span class="hint">
    还没有启用中的引擎实例。Draw Things、Ollama、ComfyUI 这类"跑成一台常驻服务"的引擎，
    要先在这里写一条端点（例如 <code>http://127.0.0.1:7860</code>），
    模型仓库那边才查得到它的健康状况。</span></td></tr>`;

  // 无实例时默认展开登记面板，已有实例时收起保持整洁
  if (items.length === 0) addInstOpen = true;

  return `
  <div class="card" id="card-engine-inst">
    <div class="card-head">
      <div style="display:flex;align-items:center">
        <h2>引擎实例</h2>
        <span class="help-tip">
          <span class="help-icon">?</span>
          <span class="tip-pop tip-right">
            <span class="tip-title">引擎实例与端点管理规范</span>
            <div class="tip-desc">记录常驻服务运行的主机与端口（Draw Things、Ollama、ComfyUI 等）。</div>
            <ul class="tip-list">
              <li><b>实例定义</b>：记录常驻服务运行的主机与端口。页面展示最近记录，点击探测可检查实时连接。</li>
              <li><b>端点不可修改</b>：端点是实例历史作业绑定的核心业务主键；换机器请新建实例再停用旧实例，确保审计留痕准确。</li>
              <li><b>连接协议支持</b>：当前仅开放 <code>local_http</code> 协议探测与调用；gRPC 与 CLI 分支建设中。</li>
              <li><b>现查探活与进程启停</b>：支持「🚀 拉起进程」与「🛑 关闭进程」直控本地服务；「探测」可实时探活；「暂停/恢复调度」用于控制平台是否派发任务给该实例，不影响后台物理进程。</li>
            </ul>
          </span>
        </span>
      </div>
      <span class="right">
        <button class="btn sm ghost" id="btn-toggle-add-inst" aria-controls="panel-add-inst" aria-expanded="${addInstOpen}">${addInstOpen ? '✕ 收起登记面板' : '＋ 登记新实例'}</button>
      </span>
    </div>
    ${instanceFilters(items)}
    <div class="table-wrap"><table class="tbl-fixed mc-engine-inst-table">
      <colgroup>
        <col style="width:160px">
        <col style="width:230px">
        <col style="width:130px">
        <col style="width:290px">
        <col style="width:150px">
        <col style="width:260px">
      </colgroup>
      <thead><tr><th>实例</th><th>端点</th><th>连接方式（密钥变量）</th>
        <th>状态</th><th>备注</th><th class="c" style="text-align:right">操作</th></tr></thead>
      <tbody>${rows}${empty}</tbody>
    </table></div>

    <div class="mc-add-inst-panel" id="panel-add-inst" style="${addInstOpen ? '' : 'display:none'}">
      <div class="mc-add-inst-head">
        <div class="mc-add-inst-title">
          <span class="badge-dot"></span>
          <span>登记新引擎实例</span>
          <span class="hint">配置常驻服务或自建集群端点</span>
        </div>
        <button type="button" class="btn xs ghost" id="btn-close-add-inst" title="收起登记面板">✕ 收起</button>
      </div>
      <div class="mc-add-inst-grid">
        <div class="field-item">
          <label>目标引擎 <span class="help-tip" data-tip="清单中登记过的服务型引擎优先排列，支持 HTTP 真实握手探活">?</span></label>
          <select class="ctl sm" id="eng-code">${codeOpts || '<option value="">清单里还没有引擎</option>'}</select>
        </div>
        <div class="field-item">
          <label>服务端点 URL <span class="help-tip" data-tip="标准格式：http://主机IP:端口号（例如 http://127.0.0.1:7860），不带额外路径与参数">?</span></label>
          <input class="ctl sm mono" id="eng-endpoint" maxlength="200" placeholder="http://127.0.0.1:7860">
        </div>
        <div class="field-item">
          <label>实例显示名 <span class="help-tip" data-tip="用于多机协作部署时快速识别，留空默认使用引擎英文标识">?</span></label>
          <input class="ctl sm" id="eng-name" maxlength="80" placeholder="例如：M3 Max 本机服务">
        </div>
        <div class="field-item">
          <label>共享密钥变量名 <span class="help-tip" data-tip="操作系统进程环境变量名（如 COMFYUI_SECRET）。密钥值永不存库，仅从环境读取；本机引擎留空即可">?</span></label>
          <input class="ctl sm mono" id="eng-secret" maxlength="60" placeholder="例如：COMFYUI_SECRET">
        </div>
        <div class="field-item">
          <label>算力来源</label>
          <select class="ctl sm" id="eng-cloud-provider">
            <option value="manual">手工接入</option>
            <option value="colab">Google Colab</option>
            <option value="autodl">AutoDL</option>
            <option value="runpod">RunPod</option>
            <option value="vast">Vast.ai</option>
            <option value="local">本机硬件</option>
          </select>
        </div>
        <div class="field-item">
          <label>GPU 型号 / 显存 (GB)</label>
          <div class="field-action-row">
            <input class="ctl sm" id="eng-gpu-name" maxlength="60" placeholder="例如：RTX 5090 / Colab L4">
            <input class="ctl sm" id="eng-vram-gb" type="number" min="1" step="1" placeholder="显存 GB" style="max-width:96px">
          </div>
        </div>
        <div class="field-item">
          <label>租赁单价 (/小时)</label>
          <div class="field-action-row">
            <input class="ctl sm" id="eng-hourly-price" type="number" min="0" step="0.000001" placeholder="如 2.78（免费填 0）">
            <select class="ctl sm" id="eng-currency" style="max-width:84px">
              <option value="CNY">CNY ¥</option>
              <option value="USD">USD $</option>
            </select>
          </div>
        </div>
        <div class="field-item">
          <label>外部实例 ID / 闲置关机(分)</label>
          <div class="field-action-row">
            <input class="ctl sm mono" id="eng-ext-id" maxlength="100" placeholder="可选：Pod/实例 ID">
            <input class="ctl sm" id="eng-idle-stop" type="number" min="1" step="1" placeholder="闲置分" style="max-width:96px">
          </div>
        </div>
        <div class="field-item span-full">
          <label>备注说明 <span class="help-tip" data-tip="记录此实例的用途、宿主机硬件型号或换机历史归档原因">?</span></label>
          <div class="field-action-row">
            <input class="ctl sm" id="eng-note" maxlength="300" placeholder="备注：这台是谁的、为什么换机、部署在哪台宿主机">
            <button class="btn sm primary" id="eng-add"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg>确认登记</button>
          </div>
        </div>
      </div>
    </div>
  </div>`;
}

/* ================= 工作区 1 交互（能力轨，功能原样搬自系统设置） ================= */
export function mountEngines(root, signal) {
  root.querySelectorAll('[data-eng-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeEngineTab = btn.dataset.engTab || 'slots';
      root.querySelectorAll('[data-eng-tab]').forEach((b) => {
        const on = b.dataset.engTab === activeEngineTab;
        b.classList.toggle('on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      root.querySelectorAll('[data-eng-panel]').forEach((panel) => {
        panel.hidden = panel.dataset.engPanel !== activeEngineTab;
      });
    });
  });
  const saveBtn = root.querySelector('#save-providers');
  const saveStateChip = root.querySelector('#save-state');
  let rowsCache = cache.providers;
  const manifest = cache.manifest;
  const table = root.querySelector('.mc-slot-table') || root.querySelector('table');
  const expand = root.querySelector('#slots-expand');
  const notice = root.querySelector('.er-notice');
  const alive = () => saveBtn.isConnected && !signal?.aborted;
  const main = id => table.querySelector(`tr.slot[data-id="${id}"]`);
  const detail = id => table.querySelector(`tr.mc-detail[data-detail-for="${id}"]`);
  const empty = id => table.querySelector(`tr.mc-collapsed[data-empty-for="${id}"]`);
  let selected = '', saving = false, dirty = false, discard = false;
  const addFields = [...root.querySelectorAll('#panel-add-inst :is(input, select)')];
  const registering = () => addFields.some(f => f.value !== f.dataset.initial || f.validity.badInput);
  addFields.forEach(f => { f.dataset.initial = f.value; });
  if (signal) setEditSession({
    dirty: () => !discard && alive() && (dirty || saving || registering()),
    matches: () => false,
    confirmDiscard: async () => {
      if (saving) { alertNotify('能力轨正在保存，请稍后再离开。'); return false; }
      return confirmDanger({title:'还有未保存的设置',scope:root,
        body:'离开会丢失当前未保存的能力轨或实例登记内容。取消可继续编辑。',
        okText:'放弃改动'});
    },
    discard() { discard = true; },
  },signal);

  function values() {
    const defaults = new Set([...table.querySelectorAll('[data-f=default]:checked')].map(el=>el.closest('tr').dataset.cap));
    return rowsCache.map(r=>editValues(r, main(r.id), detail(r.id), defaults));
  }

  function message(text) {
    if (notice) { notice.hidden = !text; notice.textContent = text; }
  }

  function paint({force=false, saved=false}={}) {
    const rows = values();
    const changed = new Set();
    let count = 0;
    rowsCache.forEach((r,index)=>{
      const value = rows[index], tr = main(r.id);
      const touched = edited(r,value);
      if (touched) { count++; changed.add(r.capability); }
      if (!tr) {
        const badge = empty(r.id)?.querySelector('[data-collapsed-default]');
        if (badge) badge.hidden = !value.is_default;
        return;
      }
      tr.classList.toggle('er-changed', touched);
      const stale = routeChanged(r,value);
      const phase = stale ? 'pending' : r.provider ? 'saved' : 'empty';
      if (force || tr.dataset.routeState !== phase) {
        tr.dataset.routeState = phase;
        const cell = tr.querySelector('.mc-status').parentElement;
        if (stale) {
          cell.innerHTML = `<div class="mc-status"><span class="mc-health"><span class="chip amber">待保存</span></span>
            <span class="mc-validation hint">保存后再检查新配置</span></div>`;
        } else {
          cell.innerHTML = r.provider ? statusCell(r) : `<div class="mc-status">
            <span class="mc-health hint">选择引擎并保存后可检查</span>
            <span class="mc-validation"><span class="mc-acts">
              <button class="btn xs" data-env-check="${r.id}" disabled>环境检查</button>
              <button class="btn xs" data-val-history="${r.id}">验证记录</button></span></span></div>`;
          bindValidationActions(tr);
        }
        tr.querySelector('.chip-backend')?.classList.toggle('local-ready',
          !stale && !!r.provider && r.backend==='local' && !!(r.health?.state==='ok' || r.health?.ok));
      }
      const extra = detail(r.id);
      if (!extra) return;
      const key = extra.querySelector('[data-key-saved]');
      if (key) key.hidden = stale || !r.provider;
      extra.querySelector('[data-health-detail]').textContent = stale ? '配置已改动，保存后更新检查结果。'
        : !r.provider ? '尚未配置' : r.health?.detail || '没有健康检查记录';
    });
    dirty = count > 0;
    if (saveStateChip) {
      saveStateChip.hidden = !dirty && !saved && !saving;
      saveStateChip.textContent = saving ? '保存中…' : dirty ? `${count} 处待存` : '已保存';
    }
    paintStrip(root,rows.map((v,i)=>({...rowsCache[i],...v})),changed,selected);
    const active = [...table.querySelectorAll('tr.slot:not([hidden])')];
    if (expand) {
      expand.disabled = !active.length;
      expand.textContent = active.some(tr=>slotOpen.has(Number(tr.dataset.id))) ? '全部收起' : '展开全部细节';
    }
  }

  // 仅替换与选型相关的只读信息，备注和密钥输入框保持原节点、焦点与光标。
  function updateInfo(r, value, accepted=false) {
    const adapter = adapterOf(manifest,r.capability,r.backend,value.provider);
    const tr = main(r.id), extra = detail(r.id);
    if (!tr) return;
    tr.querySelector('.mc-pick-extra').innerHTML = slotParamDisplay(value,adapter);
    if (!extra) return;
    extra.querySelector('.mc-src').innerHTML = noteText(adapter,value.provider);
    extra.querySelector('.mc-params').innerHTML = parameterDetails(adapter,value.model,value.provider);
    const key = extra.querySelector('[data-f=key_env]');
    if (key) {
      key.placeholder = r.provider === value.provider ? r.key_env || 'FV_KEY_<PROVIDER>' : adapter?.key_env || 'FV_KEY_<PROVIDER>';
      if (accepted) {
        const copy = document.createElement('tbody');
        copy.innerHTML = slotDetail(r,adapter);
        extra.querySelector('[data-key-saved]').replaceWith(copy.querySelector('[data-key-saved]'));
      }
    } else {
      extra.querySelector('[data-local-key] code').textContent = adapter?.home_env || 'FASTVIDEO_<CODE>_HOME';
    }
  }

  function fold(r, open) {
    const tr = main(r.id);
    if (!tr) return;
    open ? slotOpen.add(r.id) : slotOpen.delete(r.id);
    if (!detail(r.id) && open) {
      tr.insertAdjacentHTML('afterend',slotDetail(r,adapterOf(manifest,r.capability,r.backend,r.provider)));
    }
    if (detail(r.id)) detail(r.id).hidden = tr.hidden || !open;
    updateInfo(r,values()[rowsCache.indexOf(r)]);
  }

  function filter(cap) {
    selected = cap;
    for (const r of rowsCache) {
      const tr = main(r.id) || empty(r.id);
      tr.hidden = !!cap && cap !== r.capability;
      if (detail(r.id)) detail(r.id).hidden = tr.hidden || !slotOpen.has(r.id);
    }
    paint();
  }
  root.querySelectorAll('[data-route-cap]').forEach(b=>b.onclick=()=>filter(b.dataset.routeCap));
  expand?.addEventListener('click',()=>{
    const visible = rowsCache.filter(r=>main(r.id) && !main(r.id).hidden);
    const open = !visible.some(r=>slotOpen.has(r.id));
    visible.forEach(r=>fold(r,open));
    paint();
  });

  /* 密钥「测试连接」（2026-11-11）：真出网打一次供应商网关，回答"这把到底能不能用"。
     与「探测」不是一回事：那个问的是引擎端点通不通，这个问的是**密钥被不被接受**
     （401 钥匙问题／402 欠费／429 限流 各有各的处理）。
     用 root 委托而不是逐按钮绑：这一块会随展开/收起重画，逐绑会漏新的那颗。 */
  table.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-secret-test]');
      if (!btn || btn.disabled || btn.closest('[hidden]')) return;
      const provider = btn.dataset.secretTest;
      btn.disabled = true;
      const old = btn.textContent;
      btn.textContent = '测试中…';
      try {
        const out = await api.testSecret(provider);
        // 结论按 state 说话，不写"成功/失败"两个字：no_key 与 auth 要人做的事不同
        const msg = {
          ok: `连上了：${out.label} 接受了这把密钥`,
          no_key: `没配密钥（${out.key_env || '变量未定'}）：没有发出请求`,
          no_endpoint: `平台没登记这一家的端点，不编造探测结论`,
        }[out.state] || `被拒绝：${out.detail}`;
        alertNotify(msg);
      } catch (err) {
        alertNotify(`测试没跑成：${err.message}`, 'err');
      } finally {
        btn.disabled = false;
        btn.textContent = old;
      }
  });

  table.addEventListener('click', e=>{
    const open = e.target.closest('[data-open-empty]');
    if (open) {
      const id = Number(open.dataset.openEmpty);
      const index = rowsCache.findIndex(r=>r.id===id);
      const r = rowsCache[index], key = `${r.capability}|${r.backend}`;
      const providers = (manifest?.adapters||[]).filter(a=>a.capability===r.capability && a.backend===r.backend);
      emptyOpen.add(id); slotOpen.add(id);
      empty(id).outerHTML = slotRow({...r,is_default:values()[index].is_default},{[key]:providers});
      applyPicks(main(id));
      paint();
      main(id).querySelector('.fv-pick-btn,[data-f=provider]:not([data-fv-pick])')?.focus();
      return;
    }
    const tr = e.target.closest('tr.slot');
    if (!tr) return;
    const r = rowsCache.find(row=>row.id===Number(tr.dataset.id));
    if (e.target.closest('[data-toggle-slot],td:first-child')) {
      fold(r,!slotOpen.has(r.id)); paint();
      if (e.target.closest('button')) tr.querySelector('.mc-param-badge').focus({preventScroll:true});
    } else if (e.target.closest('[data-act-revert-provider]')) {
      const opts = slotProviderOptions(r.capability,r.backend,'');
      tr.querySelector('.mc-manual-provider').outerHTML = `<select class="ctl sm" data-f="provider" aria-label="引擎">${opts}</select>`;
      refresh(tr,true);
    }
  });

  function refresh(tr,resetModel) {
    const index = rowsCache.findIndex(row=>row.id===Number(tr.dataset.id));
    const r = rowsCache[index];
    let provider = tr.querySelector('[data-f=provider]');
    if (resetModel) {
      if (provider.tagName==='SELECT' && provider.value==='__manual__') {
        (provider.closest('.fv-pick') || provider).outerHTML = `<div class="mc-manual-provider">
          <input class="ctl sm" data-f="provider" aria-label="引擎" placeholder="自定义引擎标识">
          <button type="button" class="btn-revert-pick" data-act-revert-provider>切回选择</button></div>`;
        provider = tr.querySelector('[data-f=provider]');
        provider.focus();
      }
      const adapter = adapterOf(manifest,r.capability,r.backend,provider.value.trim());
      const previous = tr.querySelector('[data-f=model]');
      (previous.closest('.fv-pick')||previous).outerHTML = slotModelPick(adapter, adapter?.models?.[0]?.code || '');
      applyPicks(tr);
    }
    updateInfo(r,values()[index]);
    paint();
  }
  table.addEventListener('change', e=>{
    const el = e.target, tr = el.closest('tr.slot');
    if (!tr) return;
    if (el.matches('select[data-f]')) refresh(tr,el.dataset.f==='provider');
    if (el.matches('[data-f=default]')) tr.querySelector('[data-f=enabled]').checked = true;
    paint();
  });
  table.addEventListener('input',e=>{
    const el = e.target;
    if (el.matches('input[data-f=model],input[data-f=provider]')) refresh(el.closest('tr.slot'),false);
    else if (el.matches('input,textarea')) paint();
  });

  saveBtn.addEventListener('click',async()=>{
    if (saving || !alive()) return;
    const rows = values();
    for (const [i,value] of rows.entries()) {
      const error = routeProblem(value);
      if (!error) continue;
      const r = rowsCache[i];
      filter(r.capability);
      fold(r,true);
      paint();
      const el = (main(r.id)?.querySelector(`[data-f="${error[0]}"]`) ||
        detail(r.id)?.querySelector(`[data-f="${error[0]}"],[data-n="${error[0]}"]`));
      message(`${r.capability_label} · ${r.backend_label}　${error[1]}`);
      el?.focus();
      return;
    }
    saving = saveBtn.disabled = true;
    message('');
    paint();
    let accepted = false;
    try {
      const reply = await api.saveProviders(rows);
      if (!alive()) return;
      // GET 或 PUT 后的回读可能已被他人改写。用原对象的身份和提交值逐行核对，再采纳版本号。
      const fresh = rowsCache.map(r=>Array.isArray(reply) && reply.find(v=>v?.id===r.id));
      if (reply?.length !== rows.length || fresh.some((v,i)=>!v?.version || v.capability!==rowsCache[i].capability ||
          v.backend!==rowsCache[i].backend || edited(v,rows[i]))) {
        message('保存回执与提交内容不一致。已保留输入，请刷新核对后再修改。');
        return;
      }
      rowsCache = cache.providers = fresh;
      const latest = values();
      fresh.forEach((r,i)=>updateInfo(r,latest[i],true));
      const count = root.querySelector('[data-eng-tab=slots] .ad-sec-cnt');
      if (count) count.textContent = fresh.filter(r=>r.provider).length;
      accepted = true;
    } catch (err) {
      if (!alive() || err.status===401) return;
      if (err.status===409) {
        const yes = await confirmDanger({title:'保存被挡下了',scope:root,
          body:escapeHtml(err.message)+'。重新读取会丢失当前未保存的能力轨和实例登记内容。',
          okText:'重新读一遍'});
        if (yes && alive()) {
          discard = true;
          window.dispatchEvent(new CustomEvent('app:refresh'));
        }
      } else {
        message('未能保存，输入已保留。请检查连接和配置后重试。');
        await run('保存',()=>{throw err;});
      }
    } finally {
      saving = saveBtn.disabled = false;
      if (alive()) paint({force:accepted,saved:accepted});
    }
  });

  async function reloadRows() {
    const before = rowsCache;
    const reply = await api.providers();
    if (!alive() || before!==rowsCache) return rowsCache;
    const fresh = before.map(r=>reply.find(v=>v.id===r.id));
    if (fresh.some((v,i)=>!v?.version || v.version!==before[i].version)) {
      message('配置已在其他地方修改。已保留当前输入和原版本，请刷新后核对。');
      return before;
    }
    rowsCache = cache.providers = fresh;
    paint({force:true});
    return fresh;
  }

  // 验证弹窗控制器抽到了 shared.js（模型仓库详情也要用它）。引擎页提交后
  // 回读最新十行（顺带重画健康/验证列），把这一槽的新摘要接回弹窗、留着不关。
  const val = setupValidationModal(root, {
    afterSubmit: async (target) => {
      const fresh = await reloadRows();
      const slot = fresh.find((r) => r.id === target.id) || target;
      return { validation: slot.validation, keepOpen: true };
    },
  });

  // 重画验证列后要重绑，所以用 onclick 赋值而不是 addEventListener（不叠监听器）
  function bindValidationActions(scope) {
    scope.querySelectorAll('[data-env-check]').forEach((btn) => {
      btn.onclick = async () => {
        const slot = rowsCache.find((r) => String(r.id) === btn.dataset.envCheck);
        if (!slot?.provider || !btn.isConnected) return;
        const ok = await run('环境检查', () => api.validateProvider({
          capability: slot.capability, backend: slot.backend,
          provider: slot.provider, model: slot.model || '', match_target: true, kind: 'env_check',
        }), { btn });
        if (ok) await reloadRows().catch(() => {});
      };
    });
    scope.querySelectorAll('[data-val-history]').forEach((btn) => {
      btn.onclick = () => {
        const slot = rowsCache.find((r) => String(r.id) === btn.dataset.valHistory);
        if (slot && btn.isConnected) val.open(slot);
      };
    });
  }

  paint();
  return reloadRows;
}

/* ================= 工作区 1b 交互 · 引擎实例 ================= */
/**
 * 加、停启用、探测、撤实例。四个动作全部走 `app:refresh` 整页重绘，
 * 不在这里手改 DOM：探测结果来自服务端现查，本地拼一个"就绪"就是在撒谎。
 *
 * 撤实例要二次确认（`confirmDanger`），而且确认文案必须说清它**不动什么**——
 * 这一格最容易被理解成"把 Draw Things 删了"。
 */
export function mountEngineInstances(root) {
  bindInstances(root);
  const repaint = () => window.dispatchEvent(new CustomEvent('app:refresh'));

  const toggleBtn = root.querySelector('#btn-toggle-add-inst');
  const panel = root.querySelector('#panel-add-inst');
  const closeBtn = root.querySelector('#btn-close-add-inst');

  const updatePanelState = (open) => {
    addInstOpen = open;
    if (panel) panel.style.display = open ? 'block' : 'none';
    if (toggleBtn) toggleBtn.textContent = open ? '✕ 收起登记面板' : '＋ 登记新实例';
  };

  toggleBtn?.addEventListener('click', () => {
    updatePanelState(!addInstOpen);
    toggleBtn.setAttribute('aria-expanded',String(addInstOpen));
    if (addInstOpen) {
      panel.scrollIntoView({block:'start'});
      panel.querySelector('#eng-endpoint')?.focus({preventScroll:true});
    }
  });
  closeBtn?.addEventListener('click', () => {
    updatePanelState(false);
    toggleBtn.setAttribute('aria-expanded','false');
    toggleBtn.focus();
  });

  const addBtn = root.querySelector('#eng-add');
  addBtn?.addEventListener('click', async () => {
    const numbers = nodeNumbers(panel.querySelector('#eng-hourly-price'),panel.querySelector('#eng-vram-gb'),panel.querySelector('#eng-idle-stop'));
    if (!numbers) return;
    const endpoint = panel.querySelector('#eng-endpoint');
    const issue = endpointIssue(endpoint.value);
    if (issue) return fieldError(endpoint,issue);
    const body = {
      engine_code: root.querySelector('#eng-code').value,
      endpoint: root.querySelector('#eng-endpoint').value.trim(),
      display_name: root.querySelector('#eng-name').value.trim(),
      shared_secret_env: root.querySelector('#eng-secret').value.trim(),
      note: root.querySelector('#eng-note').value.trim(),
      cloud_provider: root.querySelector('#eng-cloud-provider')?.value || 'manual',
      gpu_name: root.querySelector('#eng-gpu-name')?.value.trim() || '',
      ...numbers,
      currency: root.querySelector('#eng-currency')?.value || 'CNY',
      external_instance_id: root.querySelector('#eng-ext-id')?.value.trim() || '',
    };
    if (!body.engine_code) { alertNotify('先选一个引擎：清单里现在没有可选的一档。', 'err'); return; }
    panel.inert = true;
    let out = null;
    const ok = await run('加实例', async () => {
      out = await api.createEngine(body);
      if (!Number.isSafeInteger(out?.id) || out.id<=0) throw Error('未能核对实例编号，请刷新后查看。');
    },{btn:addBtn});
    panel.inert = false;
    if (!ok || !addBtn.isConnected) return;
    panel.querySelectorAll('input,select').forEach(f=>{f.value=f.dataset.initial??'';});
    updatePanelState(false);
    toggleBtn.setAttribute('aria-expanded','false');
    // 新建时顺手探过一次；连不上不回 4xx（登记一个"还没启动的服务"是合法动作），
    // 那句 warning 必须让人看到，否则人以为加完就通了。
    if (out && out.warning) alertNotify(out.warning);
    repaint();
  });

  // 启动本机引擎（2026-11-11 加）。只在服务没答话、且这一档有内置配方时才有这颗按钮。
  //
  // 三件事必须分开说清楚，否则这一屏最容易出的谎就是「点了没反应」或「点了就好了」：
  //   1. started 与 reachable 分开——命令发出去了不等于端口答话了；
  //      Draw Things 的 API Server 是应用内开关，应用起来照样连不上。
  //   2. 已经在跑时不重复启动（后端会拦），界面照实说「本来就在跑」。
  //   3. 失败原因原样透出：没装 / 没配方 / 起了没答话，是三种不同的下一步。
  root.querySelectorAll('[data-act-launch]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.actLaunch;
      btn.disabled = true;
      const label = [...btn.childNodes];
      btn.setAttribute('aria-busy', 'true');
      btn.textContent = '拉起中…';   // 后端最多等 6 秒，必须有可见反馈
      let out = null;
      const ok = await run('拉起进程', async () => {
        out = await api.launchEngine(id);
        out = await waitForStartedEngine(id, out, () => root.isConnected && btn.isConnected, () => {
          btn.textContent = '等待连接…';
        });
      });
      if (!root.isConnected || !btn.isConnected) return;
      btn.removeAttribute('aria-busy');
      btn.replaceChildren(...label);
      btn.disabled = false;
      if (!ok || !out) { repaint(); return; }

      if (out.reachable) {
        stopEngineWatchdog(id);
        alertNotify(out.message || '服务已连接，就绪。', 'info');
      } else if (out.started) {
        startEngineWatchdog(id);
        alertNotify('🚀 服务已拉起！已进入后台持续自动探测（3分钟）。您在应用中进入工作流后，平台将自动连通并点亮状态，无需手动重复点击探测。', 'info');
      } else {
        alertNotify(out.message || '服务启动失败', 'err');
      }
      repaint();
    });
  });

  root.querySelectorAll('[data-act-probing]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.actProbing;
      let out = null;
      const ok = await run('即时探测', async () => {
        out = await api.probeEngine(id);
      }, { btn });
      if (!ok || !out) return;
      if (out.state === 'ok' || out.ok) {
        stopEngineWatchdog(id);
        alertNotify(`🎉 连通就绪：${out.model || '（服务未报模型名）'} @ ${out.endpoint}`, 'info');
        repaint();
      } else {
        alertNotify(`端口尚未响应：${out.detail}。后台看门狗将继续为您持续自动探测…`, 'warn');
      }
    });
  });

  root.querySelectorAll('[data-act-stop]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.actStop;
      stopEngineWatchdog(id);
      btn.disabled = true;
      const label = [...btn.childNodes];
      btn.setAttribute('aria-busy', 'true');
      btn.textContent = '关闭中…';
      let out = null;
      const ok = await run('关闭进程', async () => {
        out = await api.stopEngine(id);
      });
      if (!root.isConnected || !btn.isConnected) return;
      btn.removeAttribute('aria-busy');
      btn.replaceChildren(...label);
      btn.disabled = false;
      if (!ok || !out) { repaint(); return; }
      alertNotify(out.message, out.stopped ? 'info' : 'warn');
      repaint();
    });
  });
  root.querySelectorAll('[data-act-probe]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.actProbe;
      btn.disabled = true;
      let out = null;
      const ok = await run('探测', async () => { out = await api.probeEngine(id); });
      btn.disabled = false;
      if (!ok || !out) return;
      if (out.state === 'ok' || out.ok) {
        stopEngineWatchdog(id);
        alertNotify(`连上了：${out.model || '（服务没报模型名）'} @ ${out.endpoint}`, 'info');
      } else {
        alertNotify(`没连上：${out.detail}`);
      }
      repaint();
    });
  });

  // 看历史：这一台最近几次探测。为什么不塞进卡面——20 条历史塞进一行会把
  // 那张表撑成三层楼；而「这台是不是三天两头掉线」是要停下来看的判断，
  // 顺手扫一眼能过的场合（上次什么时候探的、结果如何）卡面上那一行已经够了。
  root.querySelectorAll('[data-act-probes]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      let data = null;
      const ok = await run('读探测历史', async () => {
        data = await api.engineProbes(btn.dataset.actProbes);
      });
      btn.disabled = false;
      if (ok && data) openProbeHistory(data);
    });
  });

  root.querySelectorAll('[data-act-edit-gpu]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = Number(btn.dataset.actEditGpu);
      const item = (cache.engines?.items || []).find((x) => Number(x.id) === id);
      if (!item) return;
      const dlg = document.createElement('dialog');
      dlg.className = 'dlg er-gpu';
      const priceVal = item.hourly_price_micros != null ? String(Number(item.hourly_price_micros) / 1_000_000) : '';
      dlg.innerHTML = `<form method="dialog" class="dlg-body">
        <h3 style="margin:0">算力规格与租赁单价 · ${escapeHtml(item.display_name || item.engine_code)}</h3>
        <label style="display:grid;gap:4px"><span>算力来源</span>
          <select class="ctl sm" data-gpu-provider>
            ${Object.entries(CLOUD_PROVIDER_LABELS).map(([k, v]) => (
              `<option value="${k}"${(item.cloud_provider || 'manual') === k ? ' selected' : ''}>${escapeHtml(v)}</option>`
            )).join('')}
          </select>
        </label>
        <div style="display:grid;grid-template-columns:1fr 110px;gap:8px">
          <label style="display:grid;gap:4px"><span>GPU 型号</span>
            <input class="ctl sm" data-gpu-name maxlength="60" value="${escapeHtml(item.gpu_name || '')}" placeholder="例如 RTX 5090">
          </label>
          <label style="display:grid;gap:4px"><span>显存 (GB)</span>
            <input class="ctl sm" data-gpu-vram type="number" min="1" step="1" value="${item.vram_gb ?? ''}" placeholder="32">
          </label>
        </div>
        <div style="display:grid;grid-template-columns:1fr 90px;gap:8px">
          <label style="display:grid;gap:4px"><span>小时单价（留空清空）</span>
            <input class="ctl sm" data-gpu-price type="number" min="0" step="0.000001" value="${escapeHtml(priceVal)}" placeholder="如 2.78">
          </label>
          <label style="display:grid;gap:4px"><span>币种</span>
            <select class="ctl sm" data-gpu-currency>
              <option value="CNY"${(item.currency || 'CNY') === 'CNY' ? ' selected' : ''}>CNY ¥</option>
              <option value="USD"${item.currency === 'USD' ? ' selected' : ''}>USD $</option>
            </select>
          </label>
        </div>
        <div style="display:grid;grid-template-columns:1fr 110px;gap:8px">
          <label style="display:grid;gap:4px"><span>外部实例 ID（可选）</span>
            <input class="ctl sm mono" data-gpu-ext maxlength="100" value="${escapeHtml(item.external_instance_id || '')}">
          </label>
          <label style="display:grid;gap:4px"><span>闲置关机(分)</span>
            <input class="ctl sm" data-gpu-idle type="number" min="1" step="1" value="${item.idle_stop_minutes ?? ''}" placeholder="60">
          </label>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:6px">
          <button type="button" class="btn sm ghost" data-gpu-cancel>取消</button>
          <button type="button" class="btn sm primary" data-gpu-save>保存规格</button>
        </div>
      </form>`;
      document.body.appendChild(dlg);
      dlg.showModal();
      dlg.oncancel = e=>{if (dlg.querySelector('form').inert) e.preventDefault();};
      dlg.addEventListener('close', () => dlg.remove());
      dlg.querySelector('[data-gpu-cancel]').addEventListener('click', () => dlg.close());
      dlg.querySelector('[data-gpu-save]').addEventListener('click', async () => {
        const numbers = nodeNumbers(dlg.querySelector('[data-gpu-price]'),dlg.querySelector('[data-gpu-vram]'),dlg.querySelector('[data-gpu-idle]'));
        if (!numbers) return;
        const saveBtn = dlg.querySelector('[data-gpu-save]');
        dlg.querySelector('form').inert = true;
        const ok = await run('更新算力规格', async () => {
          const result = await api.patchEngine(id, {
            cloud_provider: dlg.querySelector('[data-gpu-provider]').value,
            gpu_name: dlg.querySelector('[data-gpu-name]').value.trim(),
            ...numbers,
            currency: dlg.querySelector('[data-gpu-currency]').value,
            external_instance_id: dlg.querySelector('[data-gpu-ext]').value.trim(),
          });
          if (result?.id!==id) throw Error('规格回执未匹配当前实例，请刷新后核对。');
        }, { btn: saveBtn });
        dlg.querySelector('form').inert = false;
        if (ok && btn.isConnected) {
          dlg.close();
          repaint();
        }
      });
    });
  });

  root.querySelectorAll('[data-act-toggle]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const on = btn.dataset.to === '1';
      const ok = await run(on ? '恢复调度' : '暂停调度',
        () => api.patchEngine(btn.dataset.actToggle, { enabled: on }), { btn });
      if (ok) repaint();
    });
  });

  root.querySelectorAll('[data-act-replace-url]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.actReplaceUrl);
      const item = (cache.engines?.items || []).find((x) => Number(x.id) === id);
      if (!item) return;
      const dlg = document.createElement('dialog');
      dlg.className = 'dlg er-gpu';
      dlg.innerHTML = `<form class="dlg-body">
        <h3>更换服务端点 · #${id} ${escapeHtml(item.display_name || item.engine_code)}</h3>
        <span class="hint">保留名称、规格与密钥变量，另建登记后撤销旧地址。${item.enabled ?
          '新地址须先探测成功，再启用调度。探测失败将保留原实例并暂停新登记。' : '新登记保持暂停，不发起探测。'}</span>
        <label>新地址<input class="ctl" data-node-url value="${escapeHtml(item.endpoint)}" required></label>
        <div role="alert"></div>
        <div class="ml-line"><button type="button" class="btn" data-node-cancel>取消</button>
          <button class="btn primary" type="submit" data-node-confirm>${item.enabled?'探测并更换':'更换已暂停地址'}</button></div>
      </form>`;
      const form = dlg.querySelector('form'), field = dlg.querySelector('[data-node-url]');
      let touched = false;
      document.body.append(dlg);
      dlg.showModal();
      field.select();
      dlg.oncancel = e=>{ if (form.inert) e.preventDefault(); };
      dlg.onclose = ()=>{
        dlg.remove();
        if (touched && btn.isConnected) repaint();
      };
      dlg.querySelector('[data-node-cancel]').onclick=()=>dlg.close();
      form.onsubmit=async e=>{
        e.preventDefault();
        const issue=endpointIssue(field.value);
        if (issue) return fieldError(field,issue);
        const url=field.value.trim().replace(/\/+$/,'');
        if (url===item.endpoint) return fieldError(field,'请输入不同于当前端点的新地址。');
        if (touched || !btn.isConnected) return;
        touched = form.inert = true;
        const status = form.querySelector('[role=alert]');
        status.textContent = '正在核对新登记…';
        try {
          const result=await replaceNode(api,item,url,()=>btn.isConnected && dlg.open);
          stopEngineWatchdog(id);
          alertNotify(`已更换为 #${result.id}，${result.enabled?'探测成功':'保持暂停'}。`,'info');
          dlg.close();
        } catch (err) {
          status.textContent = err.message || '更换未完成，请核对实例列表。';
          form.inert = false;
          field.readOnly = true;
          form.querySelector('[data-node-confirm]').disabled = true;
          form.querySelector('[data-node-cancel]').textContent = '返回实例列表';
        }
      };
    });
  });

  root.querySelectorAll('[data-act-uninst]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.actUninst;
      stopEngineWatchdog(id);
      const yes = await confirmDanger({
        title: '撤这一条实例登记',
        body: '只删端点这一行：应用、权重与历史作业一律不动，旧作业仍按当时冻结的快照可查。'
          + '要换机器就撤了再登记——端点改不了，它连同引擎 code 是这一行的键。',
        okText: '撤实例',
        danger: true,
      });
      if (!yes) return;
      const ok = await run('撤实例', () => api.removeEngine(id));
      if (ok) repaint();
    });
  });

  root.querySelectorAll('[data-copy-endpoint]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const text = btn.dataset.copyEndpoint;
      try {
        await navigator.clipboard.writeText(text);
        alertNotify(`已复制端点：${text}`, 'info');
      } catch {
        alertNotify('复制失败，请手动选取复制', 'err');
      }
    });
  });
}
