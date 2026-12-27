import { mountStorage } from './models/storage.js';
import { mountWorkbench } from './models/training.js';
import { gotoEntry } from '../goto.js';
/**
 * 模型中心（v0.99，0035）——**入口文件**，只做编排，不写渲染与交互。
 *
 * 六个工作区：
 *   0 模型仓库   清单 x 登记 的联表：这台机器上到底有哪些档、各是什么状态
 *   1 引擎管理   能力轨十行（从系统设置搬来，一行功能没减）＋ 按引擎分组的健康
 *   2 调用策略   九个任务场景 -> 必需能力 / 建议轨 / 偏好 / 备用轨
 *   3 进程验证   队列、worker、成本、最近失败——全部现读，不复制 Job 的事实
 *   4 训练中心和 5 存储管理由独立工作台挂载
 *
 * 三条贯穿全模块的边界，都是为了让「模型中心」不长出第二个执行系统：
 *
 * 1. **规格不入库**。参数范围、计价、出处一律来自 GET /api/providers/manifest
 *    （后端 adapters.py）。这一页没有「新建模型规格」这回事，只有「登记一个实例」。
 * 2. **选路不在这里**。默认轨的唯一来源是能力轨那一列打勾（provider_config.is_default），
 *    策略页的备用轨只是「可改选」的提示——后端 resolve_provider() 不补位、不兜底。
 * 3. **状态不自己拼**。健康、验证、生产可用、队列计数全部读服务端算好的字段。
 *
 * 2026-11-08 拆分（原 2277 行 → 5 份）：
 *   shared.js     缓存、常量、跨子页纯函数
 *   repo.js       0 模型仓库
 *   engines.js    1 引擎管理 ＋ 1b 引擎实例
 *   policies.js   2 调用策略
 *   monitor.js    3 进程验证
 */
import { api } from '../api.js';
import { store } from '../store.js';
import { modelTarget, modelReturn, modelReturnLabel, openModelTarget } from '../workspace/model-links.js';
import { confirmDanger, bindRetryButtons, errorBox, bindModalDismiss, bindSubChips, closeModal, escapeHtml, subChipRow } from '../util.js';
import { getSub } from '../navstate.js';
import {
  SUBS, SUB_NEEDS, cache, MODALS, overviewCard, setPendingFilter, viewFilter, alertNotify,
} from './models/shared.js';
import { pageRepo, mountRepo, openForm, focusRepository } from './models/repo.js';
import { locateEngine, pageEngines, mountEngines, mountEngineInstances,
  openProbeResults, probeAllConnections } from './models/engines.js';
import { pagePolicies, mountPolicies } from './models/policies.js';
import { pageMonitor, mountMonitor } from './models/monitor.js';

/* ================= 数据装载 ================= */
function validationScope(sub,signal) {
  const { capability, backend, provider, model } = modelTarget(sub,signal) || {};
  return sub===3 ? {capability,backend,provider,model} : {};
}

async function loadAll(sub, signal, validationTarget) {
  const need = SUB_NEEDS[sub] || SUB_NEEDS[0];
  const opts = {signal};
  const missing = [];
  // 配置与规格是共享必需项。其余请求独立降级，避免一次失败清空其他面板。
  const required = async read => {
    try { return await read(opts); }
    catch (error) {
      if (signal?.aborted || error?.status===401) throw error;
      return read(opts);
    }
  };
  const optional = (label, request) => request.catch(error => {
    if (signal?.aborted || error?.status===401) throw error;
    missing.push(label);
    return null;
  });
  try {
    const [catalog, manifest, providers, policies, validations, engines] = await Promise.all([
      optional('模型目录',api.models(opts)), required(api.providerManifest), required(api.providers),
      need.policies ? optional('调用策略',api.modelPolicies(opts)) : null,
      need.validations ? optional('验证记录',api.providerValidations(50,null,{...validationTarget,signal})) : null,
      need.engines ? optional('引擎实例',api.engines(opts)) : null,
    ]);
    if (signal?.aborted) return;
    const stats = catalog && (catalog.stats || await optional('概览统计',api.modelStats(opts)));
    if (signal?.aborted) return;
    Object.assign(cache, {
      catalog: catalog || {items:[],capabilities:{},status_labels:{},unintegrated_engines:[]},
      manifest, providers, policies, engines,
      stats: stats || {registered_total:'—',available_total:'—',needs_attention:'—'},
      worker:{}, workerProcess:{}, workerDaemon:{},
      validations:validations || {items:[],total:0,unavailable:true},
      validationPage:{before:null,pages:0},
    });
    return { missing, stats, catalog, blocked: (!catalog && [0,2].includes(sub)) || (!policies && sub===2) };
  } catch (error) { return {error}; }
}

const destinations = [
  ['generate','生成中心',0], ['pipeline','产线中心',0],
  ['monitor','平台监控',0], ['system-config','参数管理',2],
];

function hubLinks() {
  const back=modelReturnLabel();
  return `<nav class="mh-links" aria-label="模型工作区联动">
    ${back ? `<button type="button" class="btn sm" data-mh-back>← ${escapeHtml(back)}</button>` : ''}
    ${destinations.filter(([id]) => !['generate','pipeline'].includes(id) || store.can('job:read'))
      .map(([id,label])=>`<button type="button" class="btn sm" data-mh-go="${id}">${label}</button>`).join('')}
  </nav>`;
}

export default {
  async render({ signal } = {}) {
    const sub = getSub('models') ?? 0;
    this.subIndex = sub;
    if (!store.can('system:config')) {
      return `<section class="view on">
        <div class="page-head"><h1>模型中心</h1><p>${SUBS[sub]}</p>
          <div class="right">${subChipRow(SUBS, sub)}</div></div>
        <div class="card"><div class="empty">
          <div class="empty-t">没有权限</div>
          <p>模型中心只有管理员能打开。要看现在走哪条模型轨，
             生成中心的发起弹窗里就写着；要改，找管理员。</p>
        </div></div></section>`;
    }

    if (sub === 4 || sub === 5) return `<section class="view on ops-studio${sub===4?' ts-studio':' sg-page'}">
      <div class="page-head"><h1>${sub===4?'LoRA 训练中心':SUBS[sub]}</h1>
        <button type="button" class="btn sm" aria-controls="ts-links" data-studio-nav aria-expanded="false">模型导航</button>
        <div class="right" id="ts-links">${subChipRow(SUBS,sub)}</div></div>
      <div id="wb-panel"></div></section>`;
    const load = await loadAll(sub, signal, validationScope(sub,signal));
    if (signal?.aborted) return;
    if (load.error) {
      return `<section class="view on">
        <div class="page-head"><h1>模型中心</h1><p>${SUBS[sub]}</p>
          <div class="right">${subChipRow(SUBS,sub)}</div></div>
        <div class="card">${errorBox('模型数据', load.error)}</div></section>`;
    }

    const body = load.blocked ? '': sub === 0 ? pageRepo() : sub === 1 ? pageEngines()
      : sub === 2 ? pagePolicies() : pageMonitor(validationScope(sub));
    const s = cache.stats;

    return `
    <section class="view on ml-center" data-ml-sub="${sub}" ${load.blocked ? 'data-mh-blocked' : ''}>
      <div class="page-head">
        <div class="page-title-wrap">
          <h1>${sub === 3 ? SUBS[3] : '模型中心'}</h1>
          <span class="help-tip lg">
            <span class="help-icon">?</span>
            <span class="tip-pop tip-right">
              <span class="tip-title">模型中心定位与核心硬边界</span>
              <div class="tip-desc">登记模型，设置引擎和调用策略。在「进程验证」中管理 Worker 进程，查看日志与模型验证记录。</div>
              <ul class="tip-list">
                <li><b>四层信息架构</b>：规格住代码（清单只读）、登记管机器实例、选型定默认轨（能力轨打勾）、证据重验证（真实调用）。</li>
                <li><b>默认轨唯一来源</b>：引擎管理中打勾项为默认执行轨；调用策略的建议轨与备用轨仅作参考，不改默认。</li>
                <li><b>绝不自动降级</b>：本地失败绝不自动转云端，避免意外产生账单；云端视频需逐镜头显式另选。</li>
                <li><b>验证分离原则</b>：能力轨生产可用需环境检查、真实调用、产物验收全部通过，目标机基准单列。</li>
              </ul>
            </span>
          </span>
          ${sub===0 && !load.blocked ? '<button class="btn sm mh-jump" type="button">跳到模型列表 ↓</button>' : ''}
        </div>
        <div class="right">
          ${subChipRow(SUBS, sub)}
          <!-- 「查看运行异常」原来在这儿，做的事只是跳到进程验证。
               跳转不该占页头一等位置，已挂到概览卡「任务」那格的可点数字上。 -->
          <button class="btn" id="mc-sync-cloud">同步云端模型</button>
          <button class="btn" id="mc-check-all">检查引擎连接</button>
          <button class="btn${sub === 0 ? ' primary' : ''}" id="mc-add" ${load.catalog ? '' : 'disabled title="请先重新读取模型目录"'}>登记模型</button>
        </div>
      </div>
      ${sub===3 || !load.stats ? hubLinks() : overviewCard(s,hubLinks())}
      ${load.missing.length ? `<div class="mh-notice" role="status">${load.missing.join('、')}暂时无法读取
        <button type="button" class="btn sm" data-mh-retry>重新读取</button></div>` : ''}
      <div class="mh-notice" data-mh-snapshot hidden role="status">
        <span>连接检查已结束。实例与目录为上次读取的快照，请保存修改后更新。</span>
        <button type="button" class="btn sm" data-mh-refresh>更新页面</button>
      </div>
      <div class="mh-notice" data-mh-miss hidden role="status"></div>
      ${body}
      ${MODALS}
    </section>`;
  },

  mount(root, signal) {
    bindSubChips(root, sub => gotoEntry({ module: 'models', sub }));
    if (root.querySelector('#wb-panel')) {
      const navigation=root.querySelector('[data-studio-nav]');
      navigation.onclick=()=>{
        const expanded=navigation.getAttribute('aria-expanded')!=='true';
        navigation.setAttribute('aria-expanded',String(expanded));
        navigation.parentElement.classList.toggle('ts-nav-open',expanded);
      };
      return getSub('models')===5?mountStorage(root,signal):mountWorkbench(root);
    }

    const sub = getSub('models') ?? 0;
    const target = modelTarget(sub);
    const user = store.user;
    const pid = store.currentId, episode = store.currentEpisodeId;
    const active = () => !signal?.aborted && user===store.user && store.can('system:config')
      && pid===store.currentId && episode===store.currentEpisodeId;
    const refresh = () => {
      if (!active()) return;
      if (target) return openModelTarget(target);
      return gotoEntry({module:'models',sub});
    };
    if (!root.querySelector('[data-ml-sub]')) {
      bindRetryButtons(root, refresh);
      return;
    }

    root.querySelector('[data-mh-back]')?.addEventListener('click',modelReturn);
    root.querySelector('[data-mh-retry]')?.addEventListener('click',refresh);
    root.querySelectorAll('[data-mh-go]').forEach(btn=>btn.onclick=()=>{
      const [, , next] = destinations.find(([id])=>id===btn.dataset.mhGo);
      if (active()) gotoEntry({module:btn.dataset.mhGo,sub:next});
    });

    const disclose=root.querySelector('.mh-disclose');
    disclose?.addEventListener('click',()=>{
      const next=disclose.getAttribute('aria-expanded')!=='true';
      disclose.setAttribute('aria-expanded',String(next));
      disclose.querySelector('[data-mh-toggle]').textContent=next ? '收起' : '展开';
    });

    /* ---------- 概览带：四个数点得下去（一处派发，四个子页都在顶部） ----------
       registered／available／attention 的行在模型仓库那张表里：当前就在
       那一屏就就地筛；在别的子页点的就先存意图再切回 sub 0 消费。
       engines／tasks 本表没有对应的行（adapter 轴与队列），跳真能看见
       它们的子页——硬筛一张空表比不筛更坏。 */
    root.querySelectorAll('[data-stlink]').forEach((el) => {
      el.addEventListener('click', (e) => {
        // 「N 个要看一眼」嵌在「可用」格里，两层都带 data-stlink：
        // 不挡冒泡的话，点徽章会连点整格——attention 筛完又立刻被
        // available 覆掉，徽章等于白做。只有**最深的那一层**响应。
        if (e.target.closest('[data-stlink]') !== el) return;
        // 「任务」格里那颗「进程验证 →」按钮自己已经绑了同一条跳转：
        // 它冒泡上来会再派发一次 app:refresh，白跑一趟装载。让按钮自己走。
        if (e.target.closest('#mc-goto-monitor')) return;
        const kind = el.dataset.stlink;
        if (kind === 'engines') {
          gotoEntry({ module: 'models', sub: 1 });
          return;
        }
        if (kind === 'tasks') {
          gotoEntry({ module: 'models', sub: 3 });
          return;
        }
        if ((getSub('models') ?? 0) === 0 && viewFilter) { viewFilter(kind)(); return; }
        // 不在模型仓库那一屏：mountRepo 还没跑，把意图交给下一次装载
        gotoEntry({ module: 'models', sub: 0, onEnter: () => setPendingFilter(kind) });
      });
    });

    /* ---------- 页头三个入口 ---------- */
    root.querySelector('#mc-add')?.addEventListener('click', () => openForm(null));
    root.querySelector('#mc-sync-cloud')?.addEventListener('click', async () => {
      const btn = root.querySelector('#mc-sync-cloud');
      if (!btn || btn.disabled || !active()) return;
      btn.disabled = true;
      const oldText = btn.textContent;
      btn.textContent = '同步中…';
      try {
        if (!await confirmDanger({title:'同步云端模型目录？',
          body:'将访问已配置的供应商，自动登记并启用新模型，清理已退役的云端登记。不会发起生成或更改默认轨。',
          okText:'确认同步'}) || !active()) return;
        const res = await api.syncCloudModels(true);
        if (!active()) return;
        if (res.source==='no_key') return alertNotify('未配置云端密钥。请先到参数管理配置供应商。','warn');
        alertNotify(`同步目录 ${res.total} 档，新增登记 ${res.registered} 档，清理退役登记 ${res.deleted} 档。`,'ok');
        if (sub===0) window.dispatchEvent(new CustomEvent('app:refresh'));
      } catch (err) {
        if (active()) alertNotify(`同步云端模型失败：${err.message || err}`, 'err');
      } finally {
        if (btn.isConnected) {
          btn.disabled = false;
          btn.textContent = oldText;
        }
      }
    });
    root.querySelector('#mc-goto-monitor')?.addEventListener('click', () => {
      gotoEntry({ module: 'models', sub: 3 });
    });
    let refreshTracks;
    root.querySelector('[data-mh-refresh]').onclick=refresh;
    root.querySelector('#mc-check-all')?.addEventListener('click', async () => {
      const filled = cache.providers.filter((r) => r.provider);
      if (!active()) return;
      const btn = root.querySelector('#mc-check-all');
      btn.disabled = true;

      // ---- 即时开窗优化（2026-11-14）----
      // 点击瞬间（0 ms）立刻弹出弹窗，内部展示流光骨架屏：
      // 用户不再干等 3~5 秒的空白禁用按钮。弹窗自己 append 到 body，
      // 不在 #view-root 里，后续 app:refresh 重绘整页也不会把它闪掉。
      const handle = openProbeResults(null, null);

      try {
        // 并发探活：模型/云端网关探测 + 所有已启用引擎实例逐台现查，再取回最新实例状态
        const { engineList, cloudRows } = await probeAllConnections();

        // 弹窗就地平滑替换为真实数据（骨架 → 结果，不闪不抖）
        if (handle.isAlive()) {
          handle.update(engineList, cloudRows);
        }

        if (!active()) return;
        const writes = await Promise.allSettled(filled.map(r=>api.validateProvider({
          capability:r.capability, backend:r.backend, provider:r.provider, model:r.model||'',
          match_target:true, kind:'env_check',
        })));
        const failed=writes.filter(row=>row.status==='rejected').length;
        if (!active()) return;
        root.querySelector('[data-mh-snapshot]').hidden=false;
        if (refreshTracks && filled.length) {
          try { await refreshTracks(); } catch {
            if (active()) alertNotify('读取最新验证摘要失败，请保存修改后更新页面。','err');
          }
        }
        if (active() && failed) alertNotify(`${failed} 条能力轨未能登记环境检查，请刷新核对配置。`,'warn');
      } catch (err) {
        // 探测主请求失败：骨架屏替换为错误提示
        if (handle.isAlive()) {
          handle.update({items:[], failed:true}, null);
        }
        if (active()) alertNotify(`引擎探测失败：${err.message}`, 'err');
      }
      btn.disabled = false;
    });

    // 关闭统一走 closeModal：它先播 150ms 退场再提交 hidden，
    // 不然关闭是"啪"地消失、和打开那两层动画不对称。
    root.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => {
      closeModal(root.querySelector('#' + b.dataset.close));
    }));
    root.querySelectorAll('.modal').forEach((m) => {
      m.addEventListener('click', (e) => { if (e.target === m) closeModal(m); });
      bindModalDismiss(m, () => closeModal(m));
    });

    if (root.querySelector('[data-mh-blocked]')) return;
    let found = true;
    if (sub===0) {
      mountRepo(root,signal);
      root.querySelector('.mh-jump').onclick=()=>{
        const first=[...root.querySelectorAll('#repo-rows [data-select]')].find(el=>el.getClientRects().length);
        const focus=first || root.querySelector('#repo-search');
        focus.focus({preventScroll:true});
        (first?.closest('tr') || focus).scrollIntoView({block:'start'});
      };
      if (target) found = focusRepository(root,target);
    }
    if (sub===1) {
      refreshTracks=mountEngines(root,signal);
      mountEngineInstances(root);
      if (target) found = locateEngine(root,target);
    }
    if (sub===2) mountPolicies(root,signal);
    if (sub===3) return mountMonitor(root,signal,validationScope(sub));
    if (!found) {
      const msg=root.querySelector('[data-mh-miss]');
      msg.hidden=false;
      msg.textContent='当前清单中找不到对应的模型、实例或能力轨，请核对原记录。';
    }
  },
};
