import { setupLabel, mountFiles } from './model-files.js';
import { fieldError } from '../../ui/form-feedback.js';
import { selectorHtml, mountSelector } from './selection.js';
import { modelName, routeKey, serviceModel } from '../../workspace/model-selection.js';
import { quoteMoney } from '../../model-submission.js';
/**
 * 模型中心 · 0 模型仓库（清单 × 本机登记 的联表）。
 *
 * 本文件由 models.js（2277 行）按子页拆出。共享底座见 ./shared.js：
 * 缓存、常量、跨子页的纯函数都在那边，这里只管本子页的渲染与交互。
 */
import { getParam } from '../../navstate.js';
import { gotoEntry } from '../../goto.js';
import { api, get } from '../../api.js';
import { store } from '../../store.js';
import { cancelModalClose, confirmDanger, escapeHtml, run, setInert, softFilter, withBusy } from '../../util.js';
import { HEALTH, VAL_KIND_LABEL } from '../../validation.js';
import { unitLabel } from '../../enums.js';
import {
  cache, healthChip, sourceLabels, sourceLabel, licenseTypeLabel,
  fillPicks, pickedModel, pendingFilter, setPendingFilter, setViewFilter,
  setupValidationModal,
} from './shared.js';

/* ================= 工作区 0 · 模型仓库 ================= */
const filters = new WeakMap();
function currentFilters() {
  const {user, currentId}=store;
  if (!filters.has(user)) filters.set(user, new Map());
  const projects=filters.get(user);
  if (!projects.has(currentId)) projects.set(currentId, { q:'', cap:'', source:'', state:'', statusFilter:'' });
  return projects.get(currentId);
}
export function tagChips(tags) {
  if (!tags || !tags.length) return '<span class="hint">没有能力标签</span>';
  return tags.map((t) => {
    // 人工声明未核验的必须一眼看得出来：清单派生是事实，人工声明是主张
    const cls = t.source === 'manifest' ? 'plain' : (t.verified ? 'blue' : 'amber');
    const tip = t.source === 'manifest'
      ? '来自适配器清单已登记的参数表，可复算'
      : (t.verified ? '人工声明，且这一档有过真实调用或产物验收' : '人工声明，尚未核验');
    return `<span class="chip ${cls}" title="${escapeHtml(tip)}">${escapeHtml(t.tag)}</span>`;
  }).join('');
}

export function priceChips(prices) {
  if (!prices || !prices.length) return '<span class="hint">无按量计价</span>';
  return prices.map((p) => {
    const yuan = quoteMoney(p.amount_micros,p.currency);
    // 单位名从 enums.js 那一份取：这里原来自己抄了三档（second／million_token／image），
    // 抄出来的「百万 token」和后端「百万 Token」差一个大小写，而没抄的四档
    // （token／request／minute／character）会直接把英文 code 念在价格牌上。
    const unit = unitLabel(p.unit);
    const when = Object.entries(p.when || {}).map(([k, v]) => `${k}=${v}`).join(' ');
    return `<span class="chip plain" title="${escapeHtml(p.source)}">
      ${escapeHtml(yuan)} /${escapeHtml(unit)}${when ? ' · ' + escapeHtml(when) : ''}</span>`;
  }).join('');
}

export function statusChip(item, labels) {
  // 三个「缺东西」的档：灰＝本机没登记（点一下就解决）、红＝清单里没有（改代码）、
  // 琥珀＝清单只有名字（等规格补齐）。颜色不同的理由见后端 STATUS_LABEL 上面那段注解。
  const tone = { available: 'green', unverified: 'amber', manifest_only: 'gray',
                 unchecked: 'amber', disabled: 'gray', not_installed: 'gray',
                 dependency_missing: 'red', connection_failed: 'red',
                 registration_only: 'red', name_only: 'amber' }[item.status] || 'gray';
  const label = labels[item.status] || item.status;
  return `<span class="chip ${tone}" title="${escapeHtml(item.status_detail || '')}">${escapeHtml(label)}</span>`;
}

/**
 * 状态＋健康两枚徽章。文字撞车时只留一枚——
 * "未检查｜未检查"这种并排不是信息，是噪声；两枚各说各的时才并排。
 * 撞车是常态而非例外：状态为 unchecked 的唯一来源就是健康探测返回 unknown，
 * 两边都译成"未检查"。
 */
export function statusHealthChips(item) {
  if (item.provider==='comfyui' && item.status==='manifest_only')
    return `<span class="chip gray" title="本机未单独登记。请在右侧选择实例，提交前检查工作流与权重。">按实例选择</span>`;
  const s = statusChip(item, cache.catalog.status_labels);
  // 待现查的那一档，状态与健康说的是两件事（"未检查"＋"待现查"），
  // 不能按文字撞车去重——按老规则它俩不撞车，会并排出现两个黄徽章，
  // 看着像两条不同的毛病。这里只留状态那一枚，理由写在下面。
  if (item.health?.probe_deferred) return s;
  const h = healthChip(item.health);
  const sLabel = (cache.catalog.status_labels[item.status] || item.status);
  const hLabel = (HEALTH[item.health?.state] || ['gray', '未知'])[1];
  return sLabel === hLabel ? s : `${s} ${h}`;
}

function preferred() {
  const rank = it => it.status==='disabled'?8:it.provider==='comfyui'?0:
    it.status==='available'?1:it.registered?2:it.model_code?3:4;
  return [...cache.catalog.items].sort((a,b)=>rank(a)-rank(b));
}
export function pageRepo() {
  const items = preferred();
  // 筛选条件留在模块级：切走再切回来不该把人筛的东西重置（和 sub 同一个道理）
  const rows = items.map((it) => {
    const name = modelName(it);
    const capability=cache.catalog.capabilities[it.capability] || it.capability;
    const searchable=[name,it.model_code,it.provider,it.engine_label,it.provider_label,it.engine_code,it.version,
      it.capability,capability,sourceLabel(it.source),...(it.tags||[]).map(t=>t.tag)].join(' ').toLowerCase();
    const isLocalReady = it.backend === 'local' && (it.health?.state === 'ok' || it.status === 'available');
    const sourceCls = it.backend === 'local' ? (isLocalReady ? 'local-ready' : 'plain') : 'blue';
    return `<tr class="repo-row" data-model-key="${escapeHtml(routeKey(it))}" data-key="${escapeHtml(it.provider)}/${escapeHtml(it.model_code)}"
        data-cap="${escapeHtml(it.capability)}" data-source="${escapeHtml(it.source)}"
        data-name="${escapeHtml(searchable)}" data-state="${escapeHtml(it.status)}"
        data-rid="${it.registration_id || ''}"
        ${it.registered && it.status !== 'available' ? 'data-attention="1"' : ''}
        ${it.registered ? 'data-registered="1"' : ''}
        ${it.registered && it.status === 'available' ? 'data-avail="1"' : ''}>
      <td><button class="ml-name" data-select aria-pressed="false" title="查看模型并设为 A"><b>${escapeHtml(name)}</b></button>
        <div class="hint mono">${escapeHtml(it.provider)}/${escapeHtml(it.model_code)}${it.version ? " · "+escapeHtml(it.version) : ""}</div></td>
      <td>${escapeHtml(capability)}
        <div class="param-chips">${tagChips(it.tags)}${it.registered ? `<span class="chip ${it.license_review_status === 'approved' ? 'green' : (it.license_review_status === 'restricted' ? 'red' : 'amber')}" title="商用许可证：${escapeHtml(it.license_type || 'unknown')}">${escapeHtml(licenseTypeLabel(it.license_type))}</span>` : ''}</div></td>
      <td><span class="chip chip-backend ${sourceCls}">${escapeHtml(serviceModel(it) && it.source==='local'?'本地接口':sourceLabel(it.source))}</span></td>
      <td>${escapeHtml(it.engine_label || it.engine_code || '—')}</td>
      <td>${statusHealthChips(it)}</td>
      <td data-label="${escapeHtml(it.prices?.length?quoteMoney(it.prices[0].amount_micros,it.prices[0].currency)+' / '+unitLabel(it.prices[0].unit)+(it.prices.length>1?' 等 '+it.prices.length+' 档':''):it.engine_label||it.engine_code||'')}"><button class="btn xs" data-model-setup>${setupLabel(it)}</button> <button class="btn xs" data-compare aria-pressed="false" aria-label="对比 ${escapeHtml(name)}">对比</button> ${it.registration_id
        // 一行只留一个入口。检查／编辑／撤登记收进详情面板底部：
        // 那里有完整上下文（状态、健康、验证出处都在），做决定比在一排小按钮里点靠谱，
        // 而撤登记这种破坏性操作多走一层本来就是对的。
        ? `<button class="btn xs${it.enabled ? '' : ' primary'}" data-toggle-enabled="${it.registration_id}" data-next-enabled="${it.enabled ? '0' : '1'}">${it.enabled ? '停用' : '启用'}</button> <button class="btn xs" data-detail="${escapeHtml(it.provider)}/${escapeHtml(it.model_code)}">详情</button>`
        : `<button class="btn xs" data-register="${escapeHtml(it.provider)}/${escapeHtml(it.model_code)}">登记</button>`}</td>
    </tr>`;
  }).join('');

  // 「全部类型」与「全部来源」两个下拉的选项都来自接口（capabilities／reg_sources），
  // 不在这里硬写。原来来源那三个 option 有两个毛病：写的是英文取值
  // （local／cloud／remote，而同一张表「运行位置」那一列念的是中文），
  // 而且后端加第四档时界面永远不会知道。登记弹窗里那份（见 #mf-be）早就是生成的，
  // 两处口径现在一致。
  return `
  <div class="ml-layout" data-fluid-picks>
  <div class="card ml-library">
    <div class="card-head">
      <div style="display:flex;align-items:center">
        <h2>模型仓库</h2>
        <span class="help-tip">
          <span class="help-icon">?</span>
          <span class="tip-pop tip-right">
            <span class="tip-title">模型仓库与登记说明</span>
            <div class="tip-desc">清单 × 本机登记。规格住代码里，页面只维护机器实例。</div>
            <ul class="tip-list">
              <li><b>三种「缺东西」处置相反</b>：
                <br>• <b>本机未登记</b>：点「登记模型」填入配置即可；
                <br>• <b>清单无此档</b>：点多少次没用，要改 <code>adapters.py</code> 清单或撤登记；
                <br>• <b>清单只有名字</b>：等适配器规格补齐，可先手动填模型标识。</li>
              <li><b>登记与权重解耦</b>：登记不会下载权重，也不会启动推理服务。</li>
              <li><b>安全撤登记</b>：撤登记只删除元数据登记行，磁盘权重完好保留，历史作业与验证记录不受影响。</li>
            </ul>
          </span>
        </span>
      </div>
      <span class="right"><span class="hint" id="repo-count" role="status" title="符合筛选的档数 / 全部档数（含预设）"></span>
      <button type="button" class="btn sm" data-lora-studio aria-label="LoRA 训练中心">LoRA 训练<span>中心 →</span></button>
      <button class="btn sm" type="button" data-reset-models>重置</button></span>
    </div>
    <div class="ml-trained">
      <button type="button" class="btn ghost sm" data-lora-list aria-expanded="false" aria-controls="repo-lora" hidden></button>
      <div data-lora-library id="repo-lora" hidden></div></div>
    <div class="ml-caps" aria-label="能力分类">
      ${[['','全部'], ...Object.entries(cache.catalog.capabilities)].map(([key,label])=>
        `<button type="button" class="btn sm" data-cap-filter="${escapeHtml(key)}" aria-pressed="false">${escapeHtml(label)} <b>${items.filter(r=>!key || r.capability===key).length}</b></button>`).join('')}
    </div>
    <div class="card-body" style="padding-bottom:0">
      <div class="filters">
        <input class="ctl" id="repo-search" type="search" placeholder="搜模型、引擎、版本、标签" aria-label="搜索模型">
        <!-- 保留 #repo-cap 作为能力按钮与旧筛选入口的共享选值。 -->
        <select class="ctl repo-filter" id="repo-cap" aria-label="能力分类">
          <option value="">全部类型</option>
          ${Object.entries(cache.catalog.capabilities)
            .map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('')}
        </select>
        <select class="ctl repo-filter" id="repo-source" aria-label="模型来源">
          <option value="">全部来源</option>
          ${Object.entries(sourceLabels())
            .map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('')}
        </select>
        <select class="ctl repo-filter" id="repo-state" aria-label="模型状态">
          <option value="">全部状态</option>
          ${Object.entries(cache.catalog.status_labels).map(([k,v])=>`<option value="${escapeHtml(k)}">${escapeHtml(v)}</option>`).join('')}
        </select>
      </div>
      <button type="button" class="btn sm" data-repo-temporary hidden></button>
    </div>
    <div class="table-wrap ml-scroll">
      <p class="ml-none" hidden>没有匹配的模型。请更换筛选条件或重置。</p>
      <table>
        <thead><tr><th>模型</th><th>类型 / 能力</th><th>运行位置</th><th>所属引擎</th>
          <th>状态 / 健康</th><th>操作</th></tr></thead>
        <tbody id="repo-rows">${rows}</tbody>
      </table>
    </div>
  </div>
  ${selectorHtml()}
  <section class="card ml-desk repo-setup" data-repo-setup hidden></section>
  </div>`;
}

/* ================= 工作区 0 交互 ================= */
export function findItem(key) {
  return cache.catalog.items.find(i=>routeKey(i)===key);
}

/** 跳转带四元键，找不到原档不改筛选，也不回落到同名模型。 */
export function focusRepository(root,target) {
  const key=routeKey(target);
  const tr=[...root.querySelectorAll('#repo-rows tr')].find(r=>r.dataset.modelKey===key);
  if (!tr) return false;
  if (tr.style.display==='none') root.querySelector('[data-reset-models]').click();
  const select=tr.querySelector('[data-select]');
  select.click();
  select.focus({preventScroll:true});
  tr.scrollIntoView({block:'nearest'});
  return true;
}

export function mountRepo(root,signal) {
  const savedFilters=currentFilters();
  const openTraining=param=>gotoEntry({module:'models',sub:4,param});
  root.querySelector('[data-lora-studio]').onclick=()=>openTraining();
  const project=store.currentId;
  const panel=root.querySelector('[data-lora-library]'), toggle=root.querySelector('[data-lora-list]');
  const requested=getParam('models')==='lora';
  const current=()=>!signal.aborted && project===store.currentId && toggle.isConnected;
  function locate(){
    if(!requested || (root.contains(document.activeElement)&&document.activeElement!==toggle)) return;
    toggle.focus({preventScroll:true});
    toggle.scrollIntoView({block:'center'});
  }
  async function loadVersions(){
    if(requested){
      toggle.hidden=false;toggle.disabled=true;toggle.textContent='正在读取项目版本…';
    }
    try{
      const {items}=await get('/api/workbench/'+project+'/training?library=true',{signal});
      if(!current()||(!items.length&&!requested)) return;
      toggle.hidden=false;
      toggle.disabled=false;
      toggle.textContent=`项目 LoRA · ${items.filter(r=>r.tier==='release').length} 正式版 / ${items.filter(r=>r.tier==='trial').length} 试验版`;
      toggle.onclick=()=>{panel.hidden=!panel.hidden;toggle.setAttribute('aria-expanded',String(!panel.hidden));};
      panel.innerHTML=items.map(r=>`<button type="button" class="btn sm" data-version="v${r.id}-${r.checkpoint_step}" title="${escapeHtml(r.file)}">#${r.id} · ${escapeHtml(r.name)} · ${r.steps||'末'} 步 · ${r.tier==='trial'?'试验版':'正式版'} →</button>`).join('')||
        '<span class="hint">本项目还没有已入库的权重。请在训练中心完成对照和人工复核。</span>';
      panel.onclick=e=>{const v=e.target.closest('[data-version]');if(v) openTraining(v.dataset.version);};
      if(requested)toggle.click();
    }catch{
      if(!current())return;
      toggle.hidden=false;
      toggle.disabled=false;
      toggle.textContent='项目版本读取失败 · 重试';
      toggle.onclick=()=>{toggle.disabled=true;loadVersions();};
    }
    locate();
  }
  if(project)loadVersions();
  mountSelector(root,preferred(),signal);
  const rows = [...root.querySelectorAll('#repo-rows tr')];
  const count = root.querySelector('#repo-count');
  // 概览跳转是临时集合，手动筛选是具体状态。两者独立，编辑时解除临时限制。
  let statusFilter = pendingFilter || savedFilters.statusFilter;
  if (pendingFilter) {
    savedFilters.q = '';
    savedFilters.cap = '';
    savedFilters.source = savedFilters.state = '';
  }
  savedFilters.statusFilter = statusFilter;
  setPendingFilter('');
  const searchEl = root.querySelector('#repo-search');
  const capEl = root.querySelector('#repo-cap');
  const sourceEl = root.querySelector('#repo-source');
  const stateEl = root.querySelector('#repo-state');
  const temporary = root.querySelector('[data-repo-temporary]');
  stateEl.value = savedFilters.state;
  if (searchEl) searchEl.value = savedFilters.q;
  if (capEl) capEl.value = savedFilters.cap;
  if (sourceEl) sourceEl.value = savedFilters.source;
  // 三种临时视图，各自判据与后端 stats() 的取法逐字对应：
  //   registered＝已登记全部　available＝已登记∧可用　attention＝已登记∧没到可用
  const matchFilter = (tr) => statusFilter === 'attention'
    ? tr.dataset.attention === '1'
    : statusFilter === 'available' ? tr.dataset.avail === '1'
      : tr.dataset.registered === '1';
  const doApply = () => {
    const terms = searchEl.value.trim().toLowerCase().split(/\s+/);
    temporary.hidden = !statusFilter;
    temporary.textContent = statusFilter ?
      `概览筛选 · ${({attention:'需关注',available:'已登记可用',registered:'已登记'})[statusFilter]} ×` : '';
    const cap = root.querySelector('#repo-cap').value;
    const src = root.querySelector('#repo-source').value;
    root.querySelectorAll('[data-cap-filter]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.capFilter===cap)));
    let n = 0;
    rows.forEach((tr) => {
      const ok = terms.every(term=>tr.dataset.name.includes(term))
        && (!stateEl.value || tr.dataset.state===stateEl.value)
        && (!cap || tr.dataset.cap === cap) && (!src || tr.dataset.source === src)
        && (!statusFilter || matchFilter(tr));
      tr.style.display = ok ? '' : 'none';
      if (ok) n += 1;
    });
    root.querySelector('.ml-none').hidden=!!n;
    root.querySelector('.ml-scroll').scrollTop=0;
    count.textContent = `${n} / ${rows.length} 档`;
  };

  // 筛选走 softFilter：行原来瞬间显隐。它按输入节奏判断，
  // 连续打字直接切不播动画（这个搜索框没有 debounce）。
  const apply = () => softFilter(root, doApply, { tbody: root.querySelector('#repo-rows') });
  ['repo-search', 'repo-cap', 'repo-source', 'repo-state'].forEach((id) => {
    root.querySelector('#' + id).addEventListener(
      id === 'repo-search' ? 'input' : 'change', () => {
        // 人一旦自己动筛选，概览点进来的那个临时视图就交还给搜索框。
        statusFilter = '';
        savedFilters.statusFilter = '';
        savedFilters.q = searchEl?.value || '';
        savedFilters.cap = capEl?.value || '';
        savedFilters.source = sourceEl?.value || '';
        savedFilters.state = stateEl.value;
        apply();
      });
  });
  // 「已登记／可用／要看一眼」：点下去就地筛，筛出的行数等于那个数
  // （stats 吃的就是这批行，两处同一把尺子）。
  const jumpFilter = (kind) => () => {
    statusFilter = kind;
    savedFilters.statusFilter = kind;
    savedFilters.q = '';
    savedFilters.cap = '';
    savedFilters.source = '';
    if (searchEl) searchEl.value = '';
    if (capEl) capEl.value = '';
    if (sourceEl) sourceEl.value = '';
    savedFilters.state = stateEl.value = '';
    apply();
    root.querySelector('.ml-scroll').scrollTop=0;
  };
  // 本屏的三个直接在原地接（kind 在下方视图统一派发，见 mountStrip）
  root.querySelectorAll('[data-cap-filter]').forEach(b=>b.onclick=()=>{
    capEl.value=b.dataset.capFilter;
    capEl.dispatchEvent(new Event('change',{bubbles:true}));
  });
  root.querySelector('[data-reset-models]').onclick=jumpFilter('');
  temporary.onclick=jumpFilter('');
  setViewFilter(jumpFilter);
  apply();

  // 验证弹窗与引擎页共用一套控制器（shared.setupValidationModal）。仓库页没有
  // 后端那份槽位摘要，提交成功后直接整页刷新（状态徽章会跟着变），弹窗随之关闭。
  const val = setupValidationModal(root, {
    afterSubmit: async () => {
      window.dispatchEvent(new CustomEvent('app:refresh'));
      return { keepOpen: false };
    },
  });

  mountFiles(root,signal,{
    lookup: data=>findItem(data?.modelKey || data?.modelTarget),
    detail: row=>openDetail(root,row,val),
    form: row=>openForm(row.registration_id,row),
  });
  root.querySelectorAll('[data-toggle-enabled]').forEach((b) => b.addEventListener('click', async () => {
    const id = Number(b.dataset.toggleEnabled);
    const next = b.dataset.nextEnabled === '1';
    if (await run(next ? '启用模型' : '停用模型', () => api.patchModel(id, { enabled: next }), { btn: b })) {
      window.dispatchEvent(new CustomEvent('app:refresh'));
    }
  }));
  root.querySelectorAll('[data-detail]').forEach((b) => b.addEventListener('click', () => {
    const it = findItem(b.closest('tr').dataset.modelKey);
    if (!it) return;
    openDetail(root, it, val);
  }));
  root.querySelectorAll('[data-register]').forEach((b) => b.addEventListener('click', () => {
    const it = findItem(b.closest('tr').dataset.modelKey);
    if (it) openForm(null, it);
  }));
  // 检查／编辑／撤登记三个动作搬进了详情面板底部（见 openDetail），
  // 行内只留「详情」与「登记」两个入口。
}

export function openDetail(root, it, val) {
  root.querySelector('#mc-detail-title').textContent =
    `${it.display_name || it.model_label || it.model_code} · ${it.provider}/${it.model_code}`;
  const params = (it.params || []).map((p) => {
    const types={int:'整数',float:'小数',bool:'开关',str:'文本',image:'图片'};
    const bits = [p.required===false?'选填':'必填',types[p.type] || p.type].filter(Boolean);
    if (p.default != null) bits.push(`默认 ${p.default===''?'空字符串':p.default}`);
    if (p.min != null && p.max != null) bits.push(`${p.min}—${p.max}`);
    else if (p.min != null) bits.push(`最小 ${p.min}`);
    else if (p.max != null) bits.push(`最大 ${p.max}`);
    if (p.choices?.length) bits.push('可选 '+p.choices.join(' / '));
    if (p.multiple_of) bits.push(`${p.multiple_of} 的倍数`);
    return `<div class="kv"><dt><code>${escapeHtml(p.name)}</code></dt><dd>${escapeHtml(bits.join(' · '))}
      ${p.note ? `<div class="t-desc">${escapeHtml(p.note)}</div>` : ''}</dd></div>`;
  }).join('');
  root.querySelector('#mc-detail-body').innerHTML = `
    <div class="kv-grid">
      <div class="kv"><dt>状态</dt><dd>${statusChip(it, cache.catalog.status_labels)}
        <span class="t-desc">${escapeHtml(it.status_detail || '')}</span></dd></div>
      <div class="kv"><dt>健康</dt><dd>${healthChip(it.health)}
        <span class="t-desc">${escapeHtml(it.health?.detail || '')}</span></dd></div>
      <div class="kv"><dt>运行位置</dt><dd>${escapeHtml(sourceLabel(it.source))} ·
        ${escapeHtml(it.engine_label || it.engine_code || '—')}</dd></div>
      <div class="kv"><dt>版本</dt><dd>${escapeHtml(it.version || '未填')}</dd></div>
      <div class="kv"><dt>权重路径</dt><dd class="mono">${escapeHtml(it.artifact_path || '未填')}</dd></div>
      <div class="kv"><dt>远程 ID</dt><dd class="mono">${escapeHtml(it.remote_model_id || '未填')}</dd></div>
      <div class="kv"><dt>能力标签</dt><dd>${tagChips(it.tags)}</dd></div>
      <div class="kv"><dt>计价</dt><dd>${priceChips(it.prices)}</dd></div>
      <div class="kv"><dt>目录变量</dt><dd class="mono">${escapeHtml(it.home_env || '不适用')}</dd></div>
      <div class="kv kv-wide"><dt>清单说明</dt><dd class="t-desc">${escapeHtml(it.manifest_note || '无')}</dd></div>
      <div class="kv"><dt>验证出处</dt><dd>${(it.validation_kinds || []).map((k) =>
        `<span class="chip green">${escapeHtml(VAL_KIND_LABEL[k] || k)}</span>`).join(' ')
        || '<span class="hint">一条验证记录都没有</span>'}</dd></div>
      <div class="kv kv-wide"><dt>备注</dt><dd class="t-desc">${escapeHtml(it.note || '无')}</dd></div>
    </div>
    ${params ? `<h3 class="drawer-h">允许参数（来自清单）</h3><div class="kv-grid">${params}</div>` : ''}`;

  /* 动作跟着详情一起进来：这里看得见状态、健康、验证出处与路径，
     做"撤登记"这种决定比在一排小按钮里点靠谱。
     每次开面板都重绑——面板是同一个 DOM，但对应的行每次都可能不同。 */
  const acts = root.querySelector('#mc-detail-acts');
  if (!it.registration_id) {
    acts.innerHTML = `<button class="btn" data-act-register="${escapeHtml(`${it.provider}/${it.model_code}`)}">登记这一档</button>`;
  } else {
    acts.innerHTML = `
      <button class="btn${it.enabled ? '' : ' primary'}" data-act-toggle="${it.registration_id}" data-next-enabled="${it.enabled ? '0' : '1'}">${it.enabled ? '停用' : '启用'}</button>
      <button class="btn" data-act-check="${it.registration_id}">环境检查</button>
      <button class="btn" data-act-val>验证记录</button>
      <button class="btn" data-act-edit="${it.registration_id}">编辑登记</button>
      <button class="btn danger" data-act-remove="${it.registration_id}">撤登记…</button>`;
  }
  const close = () => { root.querySelector('#mc-detail').hidden = true; };
  acts.querySelector('[data-act-toggle]')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const next = btn.dataset.nextEnabled === '1';
    if (await run(next ? '启用模型' : '停用模型', () => api.patchModel(Number(btn.dataset.actToggle), { enabled: next }), { btn })) {
      close();
      window.dispatchEvent(new CustomEvent('app:refresh'));
    }
  });
  acts.querySelector('[data-act-check]')?.addEventListener('click', async (e) => {
  const ok = await run('检查', () => api.checkModel(Number(e.target.dataset.actCheck)), { btn: e.target });
    if (ok) { close(); window.dispatchEvent(new CustomEvent('app:refresh')); }
  });
  // 验证记录：先关详情面板再开验证弹窗，避免两层 modal 叠着。target 不带 validation
  // （仓库没有后端那份槽位摘要），改带 statusMeta——用后端算好的状态徽章顶替
  // 「生产可用」那一格，判定不前端重算；五类最新留痕由控制器从历史里取。
  acts.querySelector('[data-act-val]')?.addEventListener('click', () => {
    if (!val) return;
    close();
    val.open({
      capability: it.capability, backend: it.backend,
      provider: it.provider, model: it.model_code,
      capability_label: cache.catalog.capabilities[it.capability] || it.capability,
      backend_label: sourceLabel(it.source),
      statusMeta: `${statusChip(it, cache.catalog.status_labels)}
        <span class="hint">这一档当前状态由服务端判定；下方列出它自己的验证留痕。</span>`,
    });
  });
  acts.querySelector('[data-act-edit]')?.addEventListener('click', () => {
    close(); openForm(it.registration_id, it);
  });
  acts.querySelector('[data-act-register]')?.addEventListener('click', () => {
    close(); openForm(null, it);
  });
  acts.querySelector('[data-act-remove]')?.addEventListener('click', async () => {
    const yes = await confirmDanger({
      title: '撤登记',
      body: '这一步只删除这条登记：权重文件仍在盘上，历史作业与验证记录一律不动。'
            + '要改默认轨请去「引擎管理」的能力轨表。',
      okText: '撤登记',
    });
    if (!yes) return;
    close();
    await run('撤登记', () => api.removeModel(it.registration_id));
    window.dispatchEvent(new CustomEvent('app:refresh'));
  });
  const dialog=root.querySelector('#mc-detail');
  cancelModalClose(dialog);
  dialog.hidden = false;
}

/** 登记弹窗：regId 给了就是编辑，不给就是新增；preset 用来从清单行直接带出键。 */
export function openForm(regId, preset) {
  const modal = document.querySelector('#mc-form');
  if (!modal) return;
  const fields = modal.querySelector('.form-grid');
  const submit = modal.querySelector('#mf-submit');
  const cancel = modal.querySelector('[data-close=mc-form]');
  // 多份登记共用一个弹窗。上一份仍在保存时允许编辑新表单，但保持一次只提交一份。
  setInert(fields, 'model-save', false);
  cancel.textContent = '取消';
  if (submit.disabled) submit.textContent = '上一份保存中…';
  const err = modal.querySelector('#mf-error');
  err.textContent = '';
  modal.querySelector('#mc-form-title').textContent = regId ? '编辑登记' : '登记模型';
  const capSel = modal.querySelector('#mf-cap');
  capSel.innerHTML = Object.entries(cache.catalog.capabilities)
    .map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('');
  // 运行位置的取值也来自接口：登记层比选型层多一档 remote，
  // 原来这里硬写三个 option，后端加第四档时界面永远不会知道
  modal.querySelector('#mf-be').innerHTML = Object.entries(sourceLabels())
    .map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('');
  const set = (id, value) => { modal.querySelector(id).value = value ?? ''; };
  const beSel = modal.querySelector('#mf-be');
  const provSel = modal.querySelector('#mf-prov');
  const modelFree = modal.querySelector('#mf-model-free');
  capSel.value = preset?.capability || 'image';
  beSel.value = preset?.backend || 'local';
  // 这两格的选项跟着能力／运行位置走，所以先打「键已锁」标记再填：
  // 编辑态键是登记行的主键，重填时也得保持灰的。
  modal.dataset.keysLocked = regId ? '1' : '';
  fillPicks(modal, capSel.value, beSel.value, preset?.provider,
            preset?.model_code, !!regId);
  // onchange 用赋值而不是 addEventListener：弹窗 DOM 是常驻的那一份，
  // 每次 openForm 再 add 一遍就会在人改一次能力时跑 N 遍重填。
  const rePick = () => fillPicks(modal, capSel.value, beSel.value,
                                 provSel.value, pickedModel(modal), false);
  capSel.onchange = rePick;
  beSel.onchange = rePick;
  provSel.onchange = rePick;
  set('#mf-name', preset?.display_name); set('#mf-ver', preset?.version);
  set('#mf-path', preset?.artifact_path); set('#mf-remote', preset?.remote_model_id);
  set('#mf-caps', (preset?.tags || []).filter((t) => t.source === 'manual')
    .map((t) => t.tag).join(', '));
  set('#mf-note', preset?.note);
  set('#mf-license-type', preset?.license_type || 'unknown');
  set('#mf-license-review', preset?.license_review_status || 'unverified');
  set('#mf-license-source', preset?.license_source);
  set('#mf-license-scope', preset?.license_scope);
  modal.querySelector('#mf-enabled').checked = preset ? !!preset.enabled : true;
  // 编辑时能力／运行位置／provider／模型标识是登记行的键，改键等于换一档——
  // 那应该是撤了再登记。只禁用而不在提交里删字段是不够的：用户会以为改了，
  // 保存后却什么都没变。后端 PATCH 也不收 backend/capability，口径两边一致。
  provSel.disabled = !!regId;
  modal.querySelector('#mf-model').disabled = !!regId;
  modelFree.disabled = !!regId;
  capSel.disabled = !!regId;
  beSel.disabled = !!regId;
  // 光把控件 disabled 不够：`.ctl` 原来没有禁用态样式，点不动会被当成页面坏了。
  // 这里把「为什么点不动、想改该怎么办」写在表单里，并在四个键上挂同一句 title。
  const lockNote = modal.querySelector('#mf-lock-note');
  if (lockNote) {
    lockNote.hidden = !regId;
    lockNote.textContent = regId
      ? '可编辑显示名、版本、权重路径、远程 ID、能力声明、许可、启用状态与备注。'
        + '要换能力／运行位置／provider／模型标识，请先撤登记再重新登记（改键等于换一档）。'
      : '';
  }
  for (const el of [capSel, beSel, provSel, modal.querySelector('#mf-model')]) el.removeAttribute('title');
  if (regId) {
    const why = '编辑登记时这一格锁住了：改键等于换一档，请先撤登记再重新登记。';
    for (const el of [capSel, beSel, provSel, modal.querySelector('#mf-model')]) {
      if (el) el.title = why;
    }
  }
  cancelModalClose(modal);
  modal.hidden = false;

  const save = async () => {
    if (submit.disabled) return;
    err.textContent = '';
    const provider = provSel.value.trim();
    const modelCode = pickedModel(modal);
    if (!provider || !modelCode) {
      // 两种空法说的话不一样：下拉压根没得选＝清单里没有这一档，
      // 只漏了模型 ID＝那一档的清单只登记了名字、要人手填。
      if (!provider) return fieldError(capSel, '当前组合没有可登记的模型。请更换能力或运行位置，如需新增支持，请联系维护者核对 adapters.py。', err, [beSel]);
      return fieldError(modelFree.hidden ? modal.querySelector('#mf-model') : modelFree,
        '请填写模型标识，与模型清单中的标识保持一致。', err, [capSel, beSel, provSel]);
    }
    const caps = modal.querySelector('#mf-caps').value.split(/[,，]/)
      .map((s) => s.trim()).filter(Boolean);
    const body = {
      // source 是"运行位置"的人话口径，必须和这次选的后端一起提交：
      // 后端字段默认空串会跟 backend 走，但显式带上更不容易再漂。
      capability: capSel.value, backend: modal.querySelector('#mf-be').value,
      source: modal.querySelector('#mf-be').value,
      provider, model_code: modelCode,
      display_name: modal.querySelector('#mf-name').value.trim(),
      version: modal.querySelector('#mf-ver').value.trim(),
      artifact_path: modal.querySelector('#mf-path').value.trim(),
      remote_model_id: modal.querySelector('#mf-remote').value.trim(),
      capabilities: caps, note: modal.querySelector('#mf-note').value.trim(),
      license_type: modal.querySelector('#mf-license-type')?.value || 'unknown',
      license_review_status: modal.querySelector('#mf-license-review')?.value || 'unverified',
      license_source: (modal.querySelector('#mf-license-source')?.value || '').trim(),
      license_scope: (modal.querySelector('#mf-license-scope')?.value || '').trim(),
      enabled: modal.querySelector('#mf-enabled').checked,
    };
    setInert(fields, 'model-save', true);
    cancel.textContent = '关闭';
    try {
      await withBusy(submit, '保存中…', () => {
        if (!regId) return api.createModel(body);
        const patch = { ...body };
        delete patch.provider; delete patch.model_code;
        delete patch.capability; delete patch.backend;
        // source 跟着这四个键一起固定：界面没有独立的"人话运行位置"输入，
        // 放它进 patch 会把接口侧手工标的 remote 静默改回本地。
        delete patch.source;
        return api.patchModel(regId, patch);
      });
    } catch (e) {
      // 表单里的错就写在表单里。全局 `run()` 用 alert，headless 下会被自动
      // 关掉、人只看到"点了没反应"；而 422 的文案本来就是写给填表人看的
      // （例如「这一档已经登记过了，要改就编辑那一条」），原样贴进来最有用。
      // 401 不贴：那是"会话过期"，由统一闸门去弹登录，不该混进表单错误。
      if (submit.onclick===save && !(e && e.status === 401)) {
        err.textContent = (e && e.message) ? e.message : String(e);
        err.scrollIntoView({ block: 'nearest' });
      }
      return;
    } finally {
      if (submit.onclick === save) {
        setInert(fields, 'model-save', false);
        cancel.textContent = '取消';
      }
    }
    // 上一次请求结束时，用户可能已打开另一份登记，不能覆盖或关闭它。
    if (submit.onclick!==save || !modal.isConnected) return;
    modal.hidden = true;
    window.dispatchEvent(new CustomEvent('app:refresh'));
  };
  submit.onclick = save;
}
