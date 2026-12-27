import { directoryFocus, directoryOrigin } from '../workspace/directory-return.js';
import { preparation } from '../workspace/preparation.js';
import { moduleMap, bindModuleMap, homeShortcuts } from '../workspace/module-map.js';
import { amountText } from '../job-money.js';
import { gotoEntry } from '../goto.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import { canVisit } from '../router.js';
import { MODULES } from '../modules.js';
import { store, watchWorker } from '../store.js';
import { escapeHtml } from '../util.js';
import { workerAlerts } from '../job-alerts.js';

function alertsBlock(w) {
  const alerts = workerAlerts(w?.alerts || [], {
    readJobs: store.can('job:read'), monitor: canVisit('monitor'),
  });
  return alerts.length ? `<div class="gen-alerts">${alerts.join('')}</div>` : '';
}

// 只有一个目标时直接进入。多项目或多类型先让人看见每一组的归属，再决定切到哪一个。
function todoStrip(data) {
  const c = data?.counts || {};
  const projects = data?.projects;
  const review = store.can('review:read');
  const jobs = store.can('job:read');
  const docs = store.can('doc:read');
  const groups = { review: [], composition: [], pipeline: [] };
  for (const p of projects || []) {
    const name = escapeHtml(projectLabel(p, projects));
    const add = (module, key, label, count) => {
      if (count) groups[module].push({ key, label, name, id: p.id, count });
    };
    if (review && docs) add('review', 'documents', '文档', p.review_documents);
    if (review && jobs) add('review', 'artifacts', '产物', p.review_artifacts);
    if (jobs) {
      add('composition', 'compose', '待合成镜头', p.signed_ready);
      add('pipeline', 'runs', '运行中产线', p.runs_active);
    }
  }
  const items = [
    { n: (docs && c.review_documents || 0) + (jobs && c.review_artifacts || 0), label: '待你签字', go: 'review',
      sub: '按项目与审核类型选择' },
    { n: c.jobs_failed || 0, label: '累计失败作业', go: 'generate', tone: 'bad',
      status: 'failed', sub: '含已重投的历史记录' },
    { n: c.needs_attention || 0, label: '结果待核对', go: 'generate', tone: 'warn',
      status: 'needs_attention', sub: '查原单结果，避免重复提交' },
    { n: c.signed_ready || 0, label: '已签字待合成', go: 'composition', tone: 'warn',
      sub: '按项目选择镜头' },
    { n: c.runs_active || 0, label: '运行中产线', go: 'pipeline', sub: '按项目查看进度' },
  ].filter(item => canVisit(item.go) && (item.go === 'review' ? review : jobs));
  if (!items.some(it => it.n > 0)) return '';

  const panels = [];
  const attrs = row => `data-map-owner="${row.id}" data-map-task="${row.key}" data-map-amount="${row.count}"`;
  const cards = items.map(it => {
    const rows = groups[it.go] || [];
    const [first] = rows;
    const picker = 'summary-' + it.go;
    if (rows.length > 1) {
      panels.push(`<div class="card summary-choices" id="${picker}" data-summary-group hidden
        role="group" aria-label="${it.label}"><strong>${it.label} · 选择项目</strong>
        ${rows.map(row => `<button type="button" data-go="${it.go}" ${attrs(row)}>
          <span>${row.name}</span><span>${row.label}</span><b>${row.count}</b></button>`).join('')}</div>`);
    }
    const selection = rows.length > 1 ? `aria-expanded="false" aria-controls="${picker}"` : first ? attrs(first) : '';
    const sub = !it.n ? '暂无记录' : rows.length === 1 ? `${first.name} · ${first.label}` : it.sub;
    return `<button type="button" class="wb-card ${it.n ? it.tone || '' : 'clear'}" data-go="${it.go}"
      data-summary-card="${it.go}" ${it.n ? '' : 'aria-disabled="true"'} ${selection} ${it.status ? `data-job-status="${it.status}"` : ''}>
      <span>${it.label}</span><b>${it.n}</b><em>${sub}</em>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 12 12 4M4 4h8v8"/></svg>
    </button>`;
  });
  return `<div class="wb-grid" aria-label="在产项目汇总" role="group">${cards.join('')}</div>${panels.join('')}`;
}

function openSummary(root, el) {
  if (el.getAttribute('aria-disabled') === 'true') return;
  const { go, mapOwner, mapTask, jobStatus } = el.dataset;
  if (el.hasAttribute('aria-controls')) {
    const open = el.getAttribute('aria-expanded') !== 'true';
    for (const trigger of root.querySelectorAll('.wb-card[aria-controls]')) {
      const show = open && trigger === el;
      const panel = root.querySelector('#' + trigger.getAttribute('aria-controls'));
      trigger.setAttribute('aria-expanded', String(show));
      panel.hidden = !show;
      if (show) panel.querySelector('button').focus();
    }
    return;
  }
  if (jobStatus) {
    gotoEntry({ module: go, job_status: jobStatus, activeHistory: true }, directoryOrigin(el));
    return;
  }
  if (!mapOwner) {
    gotoEntry({ module: go });
    return;
  }
  const entry = { module: go, project_id: Number(mapOwner), switchProject: true };
  if (go === 'review' || go === 'pipeline') entry.sub = mapTask === 'artifacts' ? 1 : 0;
  if (go === 'composition' && canVisit('production')) Object.assign(entry, { module: 'production', param: 'compose' });
  gotoEntry(entry, directoryOrigin(el));
}

function workerAlertsHtml(w, enhanced, secondary = false) {
  if (!w) return '';
  if (enhanced) return alertsBlock(w);
  const alerts = (w.alerts || []).filter(a => (a.code === 'worker_offline') !== secondary);
  if (!secondary && !w.online && !alerts.length) {
    return '<div class="gen-alerts"><div class="gen-alert warn">Worker 离线，队列已暂停处理。</div></div>';
  }
  return alertsBlock({ alerts });
}

function paintWorker(root, enhanced) {
  const w = store.confirmedWorker;
  const label = !w ? '待更新' : w.online ? '在线' : '离线';
  for (const el of root.querySelectorAll('[data-board-worker], [data-map-worker]')) {
    el.textContent = el.hasAttribute('data-map-worker') ? 'Worker ' + label : label;
    if (el.hasAttribute('data-board-worker')) el.className = 'chip ' + (w?.online ? 'green' : 'gray');
  }
  for (const el of root.querySelectorAll('[data-map-queue-count]')) {
    el.textContent = w?.queue?.[el.dataset.mapQueueCount] ?? '—';
  }
  const q = w?.queue;
  const queue = root.querySelector('[data-board-queue]');
  if (queue) {
    const busy = q?.queued || q?.running;
    queue.className = 'chip ' + (busy ? 'blue' : 'gray');
    queue.textContent = !q ? '待更新' : busy ? `等待 ${q.queued} · 运行 ${q.running}` : '空闲';
  }
  for (const el of root.querySelectorAll('[data-board-alerts]')) {
    const content = workerAlertsHtml(w, enhanced, !!el.dataset.boardAlerts);
    if (el.innerHTML !== content) el.innerHTML = content;
  }
  const count = root.querySelector('[data-map-alert-count]');
  const size = root.querySelectorAll('.gen-alerts .gen-alert').length;
  if (count) count.textContent = size ? ` · ${size} 条告警` : '';
}

/**
 * 出片速度：只念服务端现算的那一份，前端不二次折算。
 * 没有样本就说"还没有成功作业"——给个 0 秒/镜会被当成"快得离谱"。
 */
function throughputRows(t) {
  if (!t || !t.samples) {
    return `<div class="row" style="justify-content:space-between">
        <span class="note">出片速度</span>
        <span class="chip gray">还没有成功作业</span>
      </div>`;
  }
  const put = (label, value) => `<div class="row" style="justify-content:space-between">
      <span class="note">${label}</span>
      <span class="num" style="font-size:var(--ui-size-aux)">${value}</span>
    </div>`;
  // 组标题不能省：两行孤零零的数字，人不知道它们量的是同一件事。
  return `<div class="row" style="justify-content:space-between">
      <span class="note">出片速度</span>
      <span class="chip plain">${t.samples} 条样本</span>
    </div>`
    + put('单镜视频耗时', t.video_avg_sec == null ? '—' : `${t.video_avg_sec}s`)
    // 缺镜头时长就算不出"每分钟成片"，明说缺什么，别把这一行悄悄吞掉。
    + put('每分钟成片', t.per_minute_sec == null ? '缺镜头时长' : `${t.per_minute_sec}s`)
    + `<p class="note">${escapeHtml(t.caliber)}</p>`;
}

/**
 * 首页按任务、模块和状态排布，平台说明按需展开。
 */
export default {
  async render({ signal } = {}) {
    const enhanced = preparation();
    const project = store.current;
    const options = { signal };
    let dash = null;
    let dashErr = null;
    // 待办与看板各拉各的：一个接口失败不该把首页整页弄没。
    const [dashResult, todoResult, projectResult] = await Promise.allSettled([
      !enhanced && project ? api.dashboard(project.id, options) : null,
      !enhanced || canVisit('production') ? api.workbench(options) : null,
      enhanced && project && canVisit('production')
        ? api.production(project.id, store.currentEpisodeId, true, { signal, projectStages: true }) : null,
      store.loadWorker({ signal, maxAge: enhanced ? 1500 : 0 }),
    ]);
    if (dashResult.status === 'fulfilled') dash = dashResult.value;
    else dashErr = dashResult.reason;
    const todo = todoResult.value;
    const progress = projectResult.value;
    const w = store.confirmedWorker;
    // 模块卡按侧栏顺序分组。活动点只表示有待办，具体数量由顶部卡片展示。
    const c = todo?.counts || {};
    // 模块 → 它关心的那几个计数。没有键的模块不参与活动判定。
    const ACTIVITY = {
      production: () => (c.runs_active || 0),
      pipeline: () => (c.runs_active || 0),
      generate: () => (enhanced ? progress?.stats?.recovery?.counts?.failed || 0 : c.jobs_failed || 0) + (c.needs_attention || 0),
      review: () => (c.review_documents || 0) + (c.review_artifacts || 0),
      composition: () => (c.signed_ready || 0),
    };
    const modCard = (m) => {
      const probe = ACTIVITY[m.id];
      const n = probe ? probe() : null;
      const active = n > 0 && (!enhanced || (m.id === 'review' ? store.can('review:read') : store.can('job:read')))
        ? '<span class="mod-dot live" aria-label="有待办"></span>' : '';
      return `<button type="button" class="mod" data-go="${m.id}" title="${escapeHtml(enhanced ? m.desc : m.ents)}">
        <span class="mod-icon" aria-hidden="true"><svg><use href="#${m.icon}"/></svg></span>
        <span class="mod-title">${escapeHtml(m.label)}${active}</span>
        <span class="mod-desc">${escapeHtml(enhanced ? m.desc.split('。')[0] : m.desc)}</span>
      </button>`;
    };
    // 按 group 分组，组的先后按 MODULES 里第一次出现的顺序（与侧栏一致）
    const visible = MODULES.filter(m => m.id !== 'overview' && (enhanced || !m.utility) && !m.hidden && canVisit(m));
    const groups = [];
    visible.forEach((m) => {
      const g = groups.find((x) => x.key === m.group);
      if (g) g.items.push(m);
      else groups.push({ key: m.group, label: m.group_label, items: [m] });
    });
    const cards = groups.map((g) => ''
      + '<div class="mod-group" data-group="' + g.key + '"><div class="mod-group-t">' + g.label + '</div>'
      + '<div class="mods">' + g.items.map(modCard).join('') + '</div></div>').join('');

    // 归档的项目不计进"在产"，但也不藏起来：单独一行摆出来，
    // 否则首页那个数字会让人以为项目被删了
    const archivedN = store.projects.length - store.activeProjects.length;

    return `
    <section class="view on studio-map">
      <div class="page-head">
        <h1>模块地图</h1>
        ${enhanced ? homeShortcuts() : '<p>查看在产项目的待办，进入对应的制作环节</p>'}
        <div class="right">
          ${!enhanced && store.current && canVisit('production') ? `<button type="button" class="btn sm primary" data-go="production">
            ${store.currentEpisode ? '第 ' + store.currentEpisode.seq + ' 集 · ' : ''}制作待办</button>` : ''}
          ${enhanced ? '' : `<span class="chip plain">在产项目 ${store.activeProjects.length}</span>`}
          ${enhanced ? '<button type="button" class="btn sm" data-map-refresh>刷新</button>' : ''}
        </div>
      </div>

      ${(!enhanced && (todoResult.status === 'rejected' || dashErr)) || projectResult.status === 'rejected'
        ? '<div class="bar warn board-retry" role="status">部分制作进度暂时无法读取，仍可进入各模块。<button class="btn sm" data-reload-board>重新加载</button></div>' : ''}
      ${enhanced ? moduleMap(todo, progress, w, '<div data-board-alerts></div>')
        : '<div data-board-alerts></div>' + todoStrip(todo)}

      <div class="mod-board"${enhanced ? ' tabindex="-1" aria-label="全部模块"' : ''}>
        ${cards}
      </div>
      ${enhanced ? `<details class="map-more prep-summary card"><summary>项目统计与导出 · 运行状态与历史记录</summary>
        <div data-map-report></div>` : dashCard(dash, dashErr)}

      <div class="card mt-card">
          <div class="card-head"><h2>本机状态</h2></div>
          <div class="card-body stack" style="gap:10px">
            ${enhanced ? '' : '<div data-board-alerts="secondary"></div>'}
            <div class="row" style="justify-content:space-between">
              <span class="note">在产项目</span>
              <span class="num" style="font-size:var(--ui-size-aux)">${store.activeProjects.length}</span>
            </div>
            ${archivedN ? `<div class="row" style="justify-content:space-between">
              <span class="note">已归档项目</span>
              <span class="num" style="font-size:var(--ui-size-aux)">${archivedN}</span>
            </div>` : ''}
            <div class="row" style="justify-content:space-between">
              <span class="note">生成 Worker</span>
              <span class="chip gray" data-board-worker>待更新</span>
            </div>
            <div class="row" style="justify-content:space-between">
              <span class="note">队列</span>
              <span class="chip gray" data-board-queue>待更新</span>
            </div>
            <div class="row" style="justify-content:space-between">
              <span class="note">受限模型（H3 音画同生）</span>
              <span class="chip plain">未启用</span>
            </div>
            ${enhanced && store.can('job:read') && c.jobs_failed ? `<div class="row">
              <span class="note">在产项目累计失败 ${c.jobs_failed} 次，含重试前的记录</span>
              <button class="btn sm" data-go="generate" data-job-status="failed">查看失败记录</button></div>` : ''}
            ${todoResult.status === 'rejected' ? '<p class="hint">出片速度暂不可用，请重新加载。</p>' : throughputRows(todo?.throughput)}
            ${canVisit('monitor') ? '<div><button class="btn sm" data-go="monitor">查看平台监控</button></div>' : ''}
          </div>
      </div>
      ${enhanced ? '</details>' : ''}
      <details class="card mt-card map-reference">
        <summary>平台说明 · 数据关系与技术栈</summary>
          <div class="card-body">
            <div class="lbl">主干 · 从属关系（越往下越细）</div>
            <ul class="etree">
              <li><b>Project</b><span>项目，一切从这里开始</span>
                <ul><li><b>Episode</b><span>创作单元，一集或一卷</span>
                  <ul><li><b>Doc</b><span>文档，小说／剧本／分镜</span>
                    <ul><li><b>Shot</b><span>一条镜头，带景别与台词</span>
                      <ul><li><b>Job</b><span>一次生成，记成本和产物</span></li></ul>
                    </li></ul>
                  </li></ul>
                </li></ul>
              </li>
            </ul>

            <div class="rels">
              <div class="lbl">支线 · 引用与挂载</div>
              <div class="rel"><b>Shot</b><i>引用</i><b>Asset</b><span>角色／场景／道具</span></div>
              <div class="rel"><b>Review</b><i>挂在</i><b>Doc 或 Job</b><span>校验与人签</span></div>
              <div class="rel"><b>Knowledge</b><i>属于</i><b>Project</b><span>设定与证据快照</span></div>
              <div class="rel"><b>Task</b><i>可挂</i><b>任意实体</b><span>指派与人签</span></div>
            </div>
              <p class="mod-stack">FastAPI · SQLite WAL · 原生 ES 模块。模型适配器通过独立进程运行。</p>
          </div>
      </details>
    </section>`;
  },

  mount(root, signal) {
    root.querySelectorAll('[data-reload-board]').forEach(button => {
      button.addEventListener('click', () => gotoEntry({ module: 'overview' }), { signal });
    });
    const details = root.querySelector('.map-more');
    const updateWorker = () => paintWorker(root, !!details);
    updateWorker();
    watchWorker(signal, updateWorker);
    if (!details) directoryFocus(root, signal)?.();
    if (details) {
      bindModuleMap(root, signal, directoryFocus(root, signal));
      // 导出看板可能需要读取大量清单，仅在首次展开时加载。失败后可折叠重试。
      const pid = store.currentId;
      const report = details.querySelector('[data-map-report]');
      let requested = false;
      const readReport = async () => {
        if (!details.open || requested || !pid || !canVisit('production')) return;
        requested = true;
        report.textContent = '正在读取项目统计…';
        try {
          const data = await api.dashboard(pid, { signal });
          if (!signal.aborted && store.currentId === pid) report.innerHTML = dashCard(data);
        } catch (err) {
          requested = false;
          if (!signal.aborted && store.currentId === pid) report.innerHTML = dashCard(null, err);
        }
      };
      details.addEventListener('toggle', readReport);
      report.addEventListener('click', e => {
        if (e.target.closest('[data-map-retry]')) void readReport();
      });
    }
    root.querySelectorAll('[data-recent]').forEach(button => button.onclick = () => {
      const pid = Number(button.dataset.recent);
      if (!signal.aborted && !store.switchingProject && !store.pendingEpisodeWrite && store.activeProjects.some(p => p.id === pid)) gotoEntry({ module: 'production', project_id: pid, switchProject: true }, details ? directoryOrigin(button) : null);
    });
    root.querySelectorAll('[data-board-alerts]').forEach(group => group.addEventListener('click', e => {
      const button = e.target.closest('button');
      if (!button) return;
      const { monitorTarget, gotoJob, jobStatus } = button.dataset;
      if (monitorTarget) gotoEntry({ module: 'monitor' });
      else if (store.can('job:read')) gotoEntry({ module: 'generate', job_id: gotoJob,
        job_status: jobStatus, showLog:button.hasAttribute('data-show-log') });
    }));
    root.querySelectorAll('[data-go]').forEach(el => {
      el.addEventListener('click', () => {
        if (!signal?.aborted && !store.switchingProject && !store.pendingEpisodeWrite) openSummary(root, el);
      }, { signal });
    });
    root.querySelectorAll('[data-summary-group]').forEach(panel => {
      panel.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        const trigger = root.querySelector(`[aria-controls="${panel.id}"]`);
        trigger.click();
        trigger.focus();
      }, { signal });
    });
  },
};


function dashCard(d, err) {
  if (!store.current) {
    return `<div class="card mt-card" ><div class="empty">
      <div class="empty-t">还没有当前项目</div>
      <p>去项目中心选一个项目，这里会显示集、镜、作业、成本、审核与音频的实时汇总。</p>
    </div></div>`;
  }
  if (err) {
    return `<div class="card mt-card" ><div class="bar bad">
      暂时读不到项目看板：${escapeHtml(err.message || String(err))}
      ${preparation() ? '<button class="btn sm" data-map-retry>重试</button>' : ''}</div></div>`;
  }
  if (!d) return '';
  const chips = (list, cls) => list.length
    ? list.filter((x) => x.count).map((x) => `<span class="chip ${cls}">${escapeHtml(x.label)} ${x.count}</span>`).join(' ')
    : '<span class="t-dim">—</span>';
  const costs = d.costs.length
    ? d.costs.map((c) => `<span class="chip green">${escapeHtml(amountText(c.micros, c.currency))} · ${c.jobs} 条</span>`).join(' ')
    : '<span class="t-dim">还没有计入成本的作业</span>';
  return `<div class="card mt-card" >
    <div class="card-head"><h2>项目看板</h2>
      <span class="sub">${escapeHtml(store.current.name)} · 全部数字从权威表只读聚合</span>
      <div class="right">
        <a class="btn sm" href="/api/projects/${store.current.id}/export/shots.csv" download>导出镜头 CSV</a>
        <a class="btn sm" href="/api/projects/${store.current.id}/export/shots.md" download>导出 Markdown</a>
      </div>
    </div>
    <div class="card-body dash-grid">
      <div><span class="grp">集</span><b>${d.episode_total}</b>
        <div class="dash-chips">${chips(d.episodes, 'gray')}</div></div>
      <div><span class="grp">镜头</span><b>${d.shots}</b>
        <div class="dash-chips"><span class="chip plain">文档 ${d.documents}</span>
          <span class="chip plain">资产 ${d.assets}</span></div></div>
      <div><span class="grp">作业</span><b>${d.job_total}</b>
        <div class="dash-chips">${chips(d.jobs, 'blue')}</div></div>
      <div><span class="grp">成本</span>
        <div class="dash-chips">${costs}</div></div>
      <div><span class="grp">审核</span>
        <div class="dash-chips">${chips(d.gates, 'amber')}</div>
        <div class="dash-chips">${d.signs.map((x) => `<span class="chip plain">${escapeHtml(x.label)} ${x.count}</span>`).join(' ') || '<span class="t-dim">还没有签字</span>'}</div></div>
      <div><span class="grp">音频</span>
        <div class="dash-chips">${chips(d.audio, 'green')}</div></div>
    </div>
  </div>`;
}
