/** 全站只读概况。使用现有鉴权接口，进入页面不会触发实例探测。 */
import { openModelTarget, takeMonitorInstance } from '../workspace/model-links.js';
import { api } from '../api.js';
import { store, watchWorker } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { showInstances } from './models/instances.js';
import { gotoEntry } from '../goto.js';
import { currentViewId, renderView } from '../router.js';
import { getParam, getSub } from '../navstate.js';
import { MODULES } from '../modules.js';
import { RUNNING_STATUS, markMonitorTarget } from '../job-alerts.js';
import { mountTrends } from './monitor-trends.js';
import { openPipelineRun, pipelineBack } from '../workspace/pipeline-links.js';
import { accounting, alerts, engines, failures, overview, workers } from './monitor-panels.js';

const button = (target, label) =>
  `<button class="btn sm" type="button" data-run-link="${target}">${esc(label)}</button>`;
const sectionTitle = (icon, label, actions, source) => `<header class="run-head"><h2>
  <svg aria-hidden="true" width="18" height="18"><use href="#ic-${icon}"/></svg>${label}</h2>
  ${source==='hardware' ? '' : `<time data-read-time="${source}"></time>`}${actions}</header>`;
const sample = key => `<div data-sample="${key}">正在读取…</div>`;
const panel = (key, title, icon, actions = '') =>
  `<section class="run-panel run-${key}" tabindex="-1">${sectionTitle(icon, title, actions, key)}${sample(key)}</section>`;
const periods = `<div class="run-period" role="group" aria-label="资源趋势时间范围">
  <button type="button" data-span="60" aria-pressed="false">1 分钟</button>
  <button type="button" data-span="300" aria-pressed="true">5 分钟</button></div>`;

// 使用业务键保留当前交互项。变化的秒数不能打断键盘操作或收起已展开的费用。
function focusKey(el) {
  if (el.dataset.mhInstance) return 'instance:' + el.dataset.mhInstance;
  return el.closest('[data-alert-key]')?.dataset.alertKey
    || (el.dataset.runLink ? el.dataset.runLink + (el.dataset.job || '') : el.closest('details')?.dataset.fold);
}
function panelWriter(host) {
  const last = new WeakMap();
  const controls = 'summary,button';
  return (el, html) => {
    if (last.get(el) === html && el.dataset.sample !== 'hardware') return;
    const active = el.contains(document.activeElement) ? focusKey(document.activeElement) : null;
    const opened = [...el.querySelectorAll('details[open]')].map(d => d.dataset.fold);
    const scroll = el.querySelector('.run-scroll')?.scrollTop;
    const top = el.scrollTop;
    el.innerHTML = html;
    last.set(el, html);
    for (const details of el.querySelectorAll('details')) details.open = opened.includes(details.dataset.fold);
    const list = el.querySelector('.run-scroll');
    if (scroll && list) list.scrollTop = scroll;
    if (top) el.scrollTop = top;
    if (active) {
      const next = [...el.querySelectorAll(controls)].find(node => focusKey(node) === active);
      const fallback = active.startsWith('instance:') ? host.querySelector('[data-run-link=instances]') : null;
      (next || fallback || host.querySelector('[data-run-link=refresh]')).focus({ preventScroll:true });
    }
  };
}

export default {
  render() {
    const admin = store.can('system:config');
    const jobs = store.can('job:read');
    const id = currentViewId();
    if (id !== 'monitor') {
      this.back = id && { id, sub:getSub(id), param:getParam(id), project:store.currentId, episode:store.currentEpisodeId };
      if(id==='models' && this.back.sub===5){
        this.back.param=document.querySelector('[data-storage-tab][aria-pressed=true]')?.dataset.storageTab||this.back.param;
      }
      if(id==='models' && this.back.sub===4){
        const focus=document.querySelector('#wb-panel [data-pane="3"]:not([hidden]) [data-located]');
        this.back.trainingFocus=focus?.dataset.point?'v'+focus.dataset.point:focus?.dataset.training?'j'+focus.dataset.training:null;
      }
    }
    if (this.back?.project !== store.currentId || this.back?.episode !== store.currentEpisodeId) this.back = null;
    const origin = MODULES.find(m => m.id === this.back?.id);
    const run = origin?.id === 'pipeline' && pipelineBack('monitor');
    const agent = origin?.id === 'agents' && Number.isSafeInteger(this.back.param) && this.back.param > 0;
    const training=origin?.id==='models' && this.back.sub===4;
    const queueLinks = jobs ? button('jobs','生成中心') + (store.currentId && !run ? button('pipeline','项目产线') : '') : '';
    return `<section class="view on run-page">
      <div class="page-head"><h1>平台监控</h1><p>资源与队列每 5 秒${jobs || admin ? ' · 其余每 30 秒' : ''} · 资源采样 <span id="run-time">等待更新</span></p>
        <div class="right">${origin ? button('back', run ? '返回产线 #' + run.id : agent ? '返回智能体 #' + this.back.param
          : training?'返回训练中心':origin.id==='models'&&this.back.sub===5?'返回存储管理':'返回' + origin.label) : ''}
          ${button('refresh','刷新')}${admin ? button('operations','进程验证') : ''}</div></div>
      <div data-overview>${overview(null)}</div>
      <nav class="run-jumps" aria-label="监控分区">
        <button type="button" data-jump="hardware">资源</button>
        <button type="button" data-jump="incidents">告警</button>
        <button type="button" data-jump="workers">队列</button>
        ${admin ? '<button type="button" data-jump="engines">云端</button>' : ''}
        ${jobs ? '<button type="button" data-jump="cost">费用</button>' : ''}
      </nav>
      <div class="run-grid">
        ${panel('hardware','本机资源','sub-cpu',periods + (admin ? (store.currentId?button('training','训练队列'):'')+button('storage','存储管理') : ''))}
        <section class="run-panel run-incidents" tabindex="-1">
          ${sectionTitle('bell','队列告警','','workers')}
          <div data-alerts>正在读取…</div>
          ${jobs ? sectionTitle('sub-timeline','最近失败',button('failures','全部失败'),'failed') + sample('failed') : ''}
        </section>
        ${panel('workers','全机任务队列','sub-queue',queueLinks)}
        ${admin ? panel('engines','云端实例','sub-globe',button('instances','引擎管理')) : ''}
        ${jobs ? panel('cost','费用统计','sub-doc-check',button('attention','待核对作业')) : ''}
      </div></section>`;
  },

  mount(root, signal) {
    const host = root.querySelector('.run-page');
    const back = this.back;
    const owner = store.user;
    const permissions = { readJobs:store.can('job:read'), monitor:store.can('system:config') };
    const active = () => host.isConnected && !signal.aborted && owner === store.user;
    const write = panelWriter(host);
    const plot = mountTrends(host);
    const summary = host.querySelector('[data-overview]');
    const issues = host.querySelector('[data-alerts]');
    const pending = new Map();
    const refresh = host.querySelector('[data-run-link=refresh]');
    let instance=takeMonitorInstance();
    const readers = {
      hardware: [opts => api.systemResources(opts), (_,data) => plot(data)],
      workers: [async (opts, manual) => {
        const w = await store.loadWorker({ ...opts, maxAge:manual ? 0 : 1500 });
        if (store.workerError || !w) throw new Error('未取得进程状态');
        return w;
      }, (el,w) => {
        write(el, workers(w, permissions));
        write(summary, overview(w, permissions));
        write(issues, alerts(w, permissions));
      }],
      cost: [opts => api.jobCosts(undefined, opts), (el,data) => write(el, accounting(data))],
      failed: [opts => api.jobs({ status:'failed', limit:5 }, opts), (el,data) => write(el, failures(data))],
      engines: [opts => api.engines(opts), (el,data) => {
        write(el, engines(data,permissions.monitor));
        if (!instance) return;
        const btn=el.querySelector(`[data-mh-instance="${instance}"]`);
        if (btn) {
          btn.focus({preventScroll:true});
          btn.scrollIntoView({block:'nearest'});
        } else {
          window.dispatchEvent(new CustomEvent('app:toast',{detail:{kind:'warn',text:'原实例已不在启用的云端实例列表中。'}}));
        }
        instance=null;
      }],
    };
    // 标注浏览器成功读到各分区的时刻。云实例的实际探测时间仍取自服务端。
    const clock = new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
    function stamp(el, failed=false) {
      const key = el.dataset.sample;
      if (key === 'hardware') return;
      if (!failed) el.dataset.readAt = new Date().toISOString();
      const last = el.dataset.readAt;
      const source = key === 'engines' ? '缓存' : '读取';
      for (const time of host.querySelectorAll(`[data-read-time="${key}"]`)) {
        time.dateTime = last || '';
        time.textContent = last ? (failed ? '上次' : '') + source + ' ' + clock.format(new Date(last)) : '未读到';
        time.title = last ? '上次成功读取于 ' + new Date(last).toLocaleString('zh-CN') : '';
        time.classList.toggle('t-warn',failed);
      }
    }
    function showFailure(el) {
      const key = el.dataset.sample;
      el.dataset.error = 'true';
      write(el, `<p>读取失败，将自动重试。</p>${button('retry','重试')}`);
      if (key === 'hardware') host.querySelector('#run-time').textContent = '采样中断';
      if (key === 'workers') {
        write(summary, overview(null, permissions, true));
        write(issues, '<p class="run-caution">暂时无法获取告警，请重试任务队列。</p>');
      }
      stamp(el,true);
    }
    // 顶栏或队列抽屉单独刷新时，同步使用最新结果；本页发起的读取仍由 read 完成。
    watchWorker(signal, () => {
      if (!active() || pending.has('workers')) return;
      const el = host.querySelector('[data-sample=workers]');
      const w = store.confirmedWorker;
      if (!w) return showFailure(el);
      readers.workers[1](el,w);
      stamp(el);
      delete el.dataset.error;
    });
    async function read(el, manual) {
      const key = el.dataset.sample;
      if (pending.has(key)) return;
      const controller = new AbortController();
      pending.set(key, controller);
      const valid = () => active() && !controller.signal.aborted;
      try {
        const [load, paint] = readers[key];
        const data = await load({ signal:controller.signal }, manual);
        if (!valid()) return;
        paint(el, data);
        stamp(el);
        delete el.dataset.error;
      } catch {
        if (valid()) showFailure(el);
      } finally {
        if (pending.get(key) === controller) pending.delete(key);
        if (!pending.size && active()) refresh.removeAttribute('aria-busy');
      }
    }
    function tick(full, manual = false) {
      if (!active() || document.hidden) return;
      if (manual) refresh.setAttribute('aria-busy','true');
      host.querySelectorAll('[data-sample]').forEach(el => {
        if (full || ['hardware','workers'].includes(el.dataset.sample)) read(el, manual);
      });
    }
    function stop() {
      for (const task of pending.values()) task.abort();
      pending.clear();
      refresh.removeAttribute('aria-busy');
    }
    host.addEventListener('click', e => {
      const btn = e.target.closest('button');
      if (!btn || !active()) return;
      const link = btn.dataset.runLink;
      if (btn.hasAttribute('data-mh-instance')) {
        const instance_id=Number(btn.dataset.mhInstance);
        if (Number.isSafeInteger(instance_id) && instance_id>0) {
          openModelTarget({sub:1,instance_id},{module:'monitor',instance_id});
        }
        return;
      }
      if (link === 'refresh') return tick(true, true);
      if (link === 'retry') return read(btn.closest('[data-sample]'), true);
      if (link === 'alerts' || btn.dataset.jump) {
        const card = host.querySelector('.run-' + (btn.dataset.jump || 'incidents'));
        card.focus({ preventScroll:true });
        card.scrollIntoView({ block:btn.dataset.jump ? 'start' : 'nearest' });
        return;
      }
      if (link==='training' && store.can('system:config') && store.currentId)
        return gotoEntry({module:'models',sub:4,param:'queue'});
      if (link === 'pipeline' && store.currentId && permissions.readJobs) return gotoEntry({module:'pipeline', sub:0});
      if (link === 'back' && back) {
        if (back.project === store.currentId && back.episode === store.currentEpisodeId) {
          const run = back.id === 'pipeline' && pipelineBack('monitor');
          if (run) return openPipelineRun(run);
          if(back.id==='models' && back.sub===4 && store.can('system:config'))
            return gotoEntry({module:'models',sub:4,param:back.trainingFocus||'queue'});
          return renderView(back.id, { sub:back.sub, param:back.param });
        }
        return gotoEntry({ module:'overview' });
      }
      if(link==='storage'&&store.can('system:config'))return gotoEntry({module:'models',sub:5,param:'gc'});
      const subs = { operations:3, instances:1 };
      const target = btn.dataset.monitorTarget;
      if (target || Object.hasOwn(subs, link)) {
        if (!store.can('system:config')) return;
        const enter = target ? () => markMonitorTarget(target, owner.id) : link === 'instances' ? showInstances : undefined;
        return gotoEntry({ module:'models', sub:target ? 3 : subs[link], onEnter:enter });
      }
      const statuses = { failures:'failed', running:RUNNING_STATUS, queued:'queued', attention:'needs_attention' };
      const status = btn.dataset.jobStatus || statuses[link];
      const id = Number(btn.dataset.gotoJob || btn.dataset.job);
      if (store.can('job:read') && (status || id || link === 'jobs')) {
        const logId = btn.hasAttribute('data-show-log') ? id : null;
        gotoEntry({ module:'generate', job_id:id || undefined, job_status:status,
          fromMonitor:true, showLog:!!logId });
      }
    });
    tick(true);
    let count = 0;
    const timer = setInterval(() => {
      if (document.hidden) return;
      tick(++count % 6 === 0);
    }, 5000);
    const visibility = () => {
      if (document.hidden) return stop();
      tick(true, true);
    };
    document.addEventListener('visibilitychange', visibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visibility);
      stop();
    };
  },
};
