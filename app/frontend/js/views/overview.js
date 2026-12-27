import { directoryFocus, directoryOrigin } from '../workspace/directory-return.js';
import { preparation } from '../workspace/preparation.js';
import { moduleMap, bindModuleMap, homeShortcuts } from '../workspace/module-map.js';
import { amountText } from '../job-money.js';
import { gotoEntry } from '../goto.js';
import { api } from '../api.js';
import { canVisit } from '../router.js';
import { MODULES } from '../modules.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { workerAlerts } from '../job-alerts.js';

function alertsBlock(w) {
  const alerts = workerAlerts(w?.alerts || [], {
    readJobs: store.can('job:read'), monitor: canVisit('monitor'),
  });
  return alerts.length ? `<div class="gen-alerts">${alerts.join('')}</div>` : '';
}

/**
 * 只展示工作台返回的跨项目计数。全部为零时隐藏卡片，离线提示单独保留。
 * 待办和模块共用原生按钮，键盘操作与鼠标点击走同一个导航入口。
 */
function todoStrip(data) {
  const c = data?.counts || {};
  const review = (c.review_documents || 0) + (c.review_artifacts || 0);
  const items = [
    { n: review, label: '待你签字', go: 'review',
      sub: `文档 ${c.review_documents || 0} ／ 产物 ${c.review_artifacts || 0}` },
    { n: c.jobs_failed || 0, label: '累计失败作业', go: 'generate', tone: 'bad',
      status: 'failed', sub: '含已重试的历史记录' },
    { n: c.needs_attention || 0, label: '结果待核对', go: 'generate', tone: 'warn',
      status: 'needs_attention', sub: '查原单结果，避免重复提交' },
    { n: c.signed_ready || 0, label: '已签字待合成', go: 'composition', tone: 'warn',
      sub: '查看最新签字镜头' },
    { n: c.runs_active || 0, label: '运行中产线', go: 'pipeline',
      sub: '查看产线进度' },
  ].filter(item => canVisit(item.go));
  // worker 离线不是"有几条待办"，是"待办不会自己往前走"。
  // 它没有数量，塞进数字卡会变成一句"1"；单独一条提示，且即使零待办也要出现。
  const down = store.worker && !store.workerError && !store.worker.online &&
    !store.worker.alerts?.some(alert => alert.code === 'worker_offline');
  const has = items.some((it) => it.n > 0);
  if (!has && !down) return '';
  const downBar = down ? `<div class="gen-alerts"><div class="gen-alert warn">
      <span class="chip amber">worker 未接入</span>
      <span>队列已暂停处理，请在生成中心查看 Worker 状态。</span>
    </div></div>` : '';
  const cards = has ? `<div class="wb-grid" aria-label="在产项目汇总" role="group">${items.map((it) => `
    <button type="button" class="wb-card ${it.n ? it.tone || '' : 'clear'}" data-go="${it.go}"
            ${it.status ? `data-job-status="${it.status}"` : ''}>
      <span>${it.label}</span><b>${it.n}</b><em>${it.sub}</em>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 12 12 4M4 4h8v8"/></svg>
    </button>`).join('')}</div>` : '';
  return downBar + cards;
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
 * 首页 = 模块地图 + 九实体说明 + 本机状态。
 * 本机状态里只放后端真报回来的数字；worker / 队列还没接，就老实写"未接入"。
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
    const w = store.workerError ? null : store.worker;
    const workerLabel = !w ? '状态未知' : w.online ? '在线' : '未接入';
    const q = w?.queue || { queued: 0, running: 0 };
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
          ${enhanced ? '' : `<span class="chip plain">在产项目 ${store.activeProjects.length}</span>
          ${!w || w.online ? `<span class="chip ${w?.online ? 'green' : 'gray'}">Worker ${workerLabel}</span>` : ''}`}
          ${enhanced ? '<button type="button" class="btn sm" data-map-refresh>刷新</button>' : ''}
        </div>
      </div>

      ${(!enhanced && (todoResult.status === 'rejected' || dashErr)) || projectResult.status === 'rejected'
        ? '<div class="bar warn board-retry" role="status">部分制作进度暂时无法读取，仍可进入各模块。<button class="btn sm" data-reload-board>重新加载</button></div>' : ''}
      ${enhanced ? moduleMap(todo, progress, w, alertsBlock(w))
        : alertsBlock({ alerts: w?.alerts?.filter(a => a.code === 'worker_offline') }) + todoStrip(todo)}

      <div class="mod-board"${enhanced ? ' tabindex="-1" aria-label="全部模块"' : ''}>
        ${cards}
      </div>
      <!-- 技术栈不是模块：它不可点、也不属于任何阶段，混在模块卡里会让人
           以为它也是个入口。单独一条说明摆在看板下方。 -->
      <p class="mod-stack">技术栈：FastAPI + SQLite WAL + 静态前端（ES Module，无构建链）；
        适配器一律 CLI 子进程，<code>/api</code> 只返回 JSON。</p>

      ${enhanced ? `<details class="map-more prep-summary card"><summary>项目统计与导出 · 运行状态与历史记录</summary>
        <div data-map-report></div>` : dashCard(dash, dashErr)}

      <div class="grid g-2 mt-card" >
        <div class="card">
          <div class="card-head"><h2>九实体怎么连</h2><span class="sub">主干管属于谁，支线管挂在哪</span></div>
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
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h2>本机状态</h2></div>
          <div class="card-body stack" style="gap:10px">
            ${enhanced ? '' : alertsBlock({ alerts: w?.alerts?.filter(a => a.code !== 'worker_offline') })}
            <div class="row" style="justify-content:space-between">
              <span class="note">在产项目</span>
              <span class="num" style="font-size:var(--ui-size-aux)">${store.activeProjects.length}</span>
            </div>
            ${archivedN ? `<div class="row" style="justify-content:space-between">
              <span class="note">已归档项目</span>
              <span class="num" style="font-size:var(--ui-size-aux)">${archivedN}</span>
            </div>` : ''}
            <div class="row" style="justify-content:space-between">
              <span class="note">生成 worker</span>
              <span class="chip ${w?.online ? 'green' : 'gray'}">${workerLabel}</span>
            </div>
            <div class="row" style="justify-content:space-between">
              <span class="note">队列</span>
              <span class="chip ${(q.queued + q.running) ? 'blue' : 'gray'}">${
                !w ? '状态未知' : (q.queued + q.running) ? `等待 ${q.queued} · 运行 ${q.running}` : '空闲'}</span>
            </div>
            <div class="row" style="justify-content:space-between">
              <span class="note">受限模型（H3 音画同生）</span>
              <span class="chip plain">未启用</span>
            </div>
            ${enhanced && store.can('job:read') && c.jobs_failed ? `<div class="row">
              <span class="note">在产项目累计失败 ${c.jobs_failed} 次，含重试前的记录</span>
              <button class="btn sm" data-go="generate" data-job-status="failed">查看失败记录</button></div>` : ''}
            ${todoResult.status === 'rejected' ? '<p class="hint">出片速度暂不可用，请重新加载。</p>' : throughputRows(todo?.throughput)}
            <hr class="sep">
            <p class="note">同时最多 1 个本地作业，其余排队。云端 API 可并发提交、串行落库。</p>
          </div>
        </div>
      </div>
      ${enhanced ? '</details>' : ''}
    </section>`;
  },

  mount(root, signal) {
    root.querySelectorAll('[data-reload-board]').forEach(button => {
      button.addEventListener('click', () => gotoEntry({ module: 'overview' }), { signal });
    });
    const details = root.querySelector('.map-more');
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
    root.querySelectorAll('.gen-alerts').forEach(group => group.addEventListener('click', e => {
      const button = e.target.closest('button');
      if (!button) return;
      const { monitorTarget, gotoJob, jobStatus } = button.dataset;
      if (monitorTarget) gotoEntry({ module: 'monitor' });
      else if (store.can('job:read')) gotoEntry({ module: 'generate', job_id: gotoJob,
        job_status: jobStatus, showLog:button.hasAttribute('data-show-log') });
    }));
    root.querySelectorAll('[data-go]').forEach((el) => {
      el.addEventListener('click', () => {
        gotoEntry({ module: el.dataset.go, job_status: el.dataset.jobStatus });
      });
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
