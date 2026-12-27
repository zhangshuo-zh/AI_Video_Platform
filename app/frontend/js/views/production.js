import { directorEntry } from '../studio/director.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { taskNavigation, taskProgress, bindTaskNavigation } from '../workspace/production-episodes.js';
import { retryBtn, retryOutput, bindRetry } from '../production-batch.js';
import { bindProjectDesk, productionTab, deskModel, projectDesk } from '../workspace/production.js';
import { getParam } from '../navstate.js';
import { countText, productionAmounts } from '../job-money.js';
import { recoveryPanel } from '../job-recovery.js';
import { bindQueue, queueHost } from '../production-queue.js';
import { scheduleTable } from '../video-forecast.js';
import { changePanel } from '../change-impact.js';
import { issueWorkButton } from '../issue-work.js';
import { bindProductionTools, productionTools } from '../production-tools.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';
import { gotoEntry } from '../goto.js';
import { CAPS } from '../enums.js';
import { DECISION_LABEL, DECISION_TONE } from '../validation.js';

/**
 * 项目生产工作台（0037，任务书 §4）。
 *
 * 新版默认全项目统计。标签只在工作台内切换，分集待办和模块入口才切换上下文。
 * 阶段可并行。单集任务和经典布局沿用同一组按钮、队列与重试保护。
 */

const TONE = {
  已完成: 'green', 进行中: 'blue', 需要处理: 'amber', 失败: 'red', 待处理: 'gray',
};

function stageChip(status) {
  return `<span class="chip ${TONE[status] || 'gray'}">${escapeHtml(status)}</span>`;
}

function headCard(ov, board) {
  const cur = ov.current;
  return `
  <div class="card" style="margin-bottom:12px">
    <div class="mc-strip">
      <span class="st">总集数 <b>${ov.episodes}</b></span>
      <span class="st" title="目标用途的最新版已合成、产物可用且整片审核通过">目标版已签
        <b>${ov.delivered_episodes}</b>
        <span class="hint">${ov.progress}%</span></span>
      <span class="st">当前集 <b>${cur ? `第 ${cur.seq} 集` : '未选'}</b></span>
      <span class="st">本集有片 <b>${cur ? `${cur.videos_succeeded} / ${cur.shots} 镜` : '在顶栏选一集'}</b></span>

      <details class="st-caliber"><summary>统计口径</summary>有片统计有过成功视频的镜头。本集待办看每镜最新作业与当前产物的签字。
        签字按项目目标对应最新版的整片审核统计。出包记录只列本版最近批次，打包和下载条件以交付中心核验为准。</details>
    </div>
  </div>`;
}

function stageTable(board) {
  if (!board.stages || !board.stages.length) {
    return '<div class="empty"><div class="empty-t">还没有集</div>'
      + '<p>先到创作中心建一集，这里才有进度可算。</p></div>';
  }
  const rows = board.stages.map((s,i) => `
    <tr>
      <td class="t-strong"><span class="take-seq" aria-hidden="true">${String(i+1).padStart(2,'0')}</span>${escapeHtml(s.label)}</td>
      <td>${stageChip(s.status)}</td>
      <td class="c">${s.done}／${s.total}${s.total ? `<progress aria-hidden="true" class="take-line" max="${Number(s.total)}" value="${Number(s.done)}"></progress>` : ''}</td>
      <td class="c">${s.pending || '—'}</td>
      <td class="c">${s.failed || '—'}</td>
      <td class="c">${s.blocked ? `<span class="chip red">${s.blocked}</span>` : '—'}</td>
      <td><span class="t-desc">${escapeHtml(s.note || '')}</span></td>
      <td><button class="btn xs" aria-label="进入${escapeHtml(s.label)}" data-plan-stage="${escapeHtml(s.key)}" data-goto="${escapeHtml(JSON.stringify(s.entry))}">进入</button></td>
    </tr>`).join('');
  return `
  <div class="table-wrap"><table data-records="stages">
    <thead><tr><th>阶段</th><th>状态</th><th class="c">完成</th><th class="c">待处理</th>
      <th class="c">失败</th><th class="c">阻塞</th><th>说明</th><th>操作</th></tr></thead>
    <tbody>${rows}</tbody>
  </table></div>`;
}

// 项目工作台的各集入口取本集最新目标版。单独保留跳转来源，避免把“返回原版”与最新目标混淆。
function bindShipmentReturn(root) {
  const state=localPosition('ship-progress');
  const back=state.back;
  delete state.back;
  if (!back || !store.can('job:read') || back.projectId!==store.currentId || back.episodeId!==store.currentEpisodeId) return;
  const anchor=root.querySelector('#panel-deliver .project-line,.page-head');
  if (!anchor) return;
  const btn=document.createElement('button');
  btn.type='button';
  btn.className='btn sm';
  btn.setAttribute('data-return-shipment',back.compositionId);
  btn.textContent='返回交付 v'+back.version;
  btn.onclick=()=>gotoEntry({module:'delivery',project_id:back.projectId,episode_id:back.episodeId,
    param:back.compositionId,onEnter:()=>{localPosition('film-transfer').from=back.position;}});
  anchor.append(btn);
}

function targetSummary(e) {
  const type = e.delivery_mode === 'animatic' ? '故事板' : '正式片';
  if (!e.target_version) return e.preview_confirmed ? '<span class="chip amber">预演已确认</span>'
    : '<span class="chip gray">在产</span>';
  const state = e.delivered ? '已签字' : e.quality_status === 'unavailable' ? '暂无可用成片' : '未签字';
  const quality = { unchecked: '尚未质检', stale: '质检已失效', failed: '质检异常或未完成',
    pending: '质检待复核', passed: '质检通过' }[e.quality_status];
  const batch = e.package_revision ? '出包记录 D' + String(e.package_revision).padStart(2, '0') : '暂无批次';
  return `<span class="chip ${e.delivered ? 'green' : 'gray'}">${type} v${Number(e.target_version)} ${state}</span>
    <small class="t-desc">${escapeHtml([quality, batch].filter(Boolean).join(' · '))}</small>`;
}

function episodeTable(ov) {
  const rows = (ov.per_episode || []).map((e) => `
    <tr>
      <td class="t-strong">第 ${e.seq} 集${e.title ? ` · ${escapeHtml(e.title)}` : ''}</td>
      <td>${escapeHtml(e.status === 'done' ? '定稿' : e.status === 'active' ? '在产' : e.status === 'draft' ? '草稿' : e.status)}</td>
      <td class="c">${e.shots}</td>
      <td class="c">${e.videos_succeeded}</td>
      <td class="c">${e.composition_versions}</td>
      <td>${targetSummary(e)}</td>
      <td><button class="btn xs" data-ep="${e.episode_id}" aria-label="设为当前集 · 第 ${e.seq} 集">设为当前集</button>
        ${store.can('job:read')?`<button class="btn xs" data-episode-delivery="${e.episode_id}" data-target-id="${Number(e.target_composition_id) || ''}" aria-label="第 ${e.seq} 集交付中心">交付中心</button>`:''}</td>
    </tr>`).join('');
  if (!rows) return '<div class="card-body"><p class="hint flush" >这个项目还没有集。</p></div>';
  return `<div class="table-wrap"><table data-records="episodes">
    <thead><tr><th>集</th><th>状态</th><th class="c">镜头</th><th class="c">有片</th>
      <th class="c">成片版本</th><th>目标版签字与出包</th><th>操作</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}


/** 生产统计与质量读数：任务书 §15 的 P2「生产统计」「质量分析」里**能算的那半**。
 *
 *  一屏只说三件事实：跑了多少条、钱与时间花在哪、卡住的原因分布。
 *  数字全部来自服务端同一份聚合（`production.project_stats`）——界面不 SUM、
 *  不算通过率，也不「推荐该重做哪一镜」：那需要质量标准，库里只有人勾过的结论。
 *  推算值没有样本时服务端给 None，这里就老实写「不给推算」。
 */
/** 这一档的单条内存峰值；没有采样读数就写「没读数」。
 *
 *  为什么宁可留一行「没读数」也不显示 `child_max_rss_kb`：那一栏是 worker 生命周期的最大值
 *  （本机实测：跑完一条 8.75GB 的视频作业后，随后一条 1024 图像作业也被记成 8.75GB，
 *  而它自己那棵树采到的是 3.13GB）。把上一条的峰值挂在这一条头上就是假数据。
 */
function peakGb(stats, cap) {
  const item = ((stats.memory || {}).by_capability || {})[cap];
  return item ? item.peak_gb + ' GB' : '没读数';
}

function statsCard(stats) {
  if (!stats || !stats.jobs_total) {
    return `<div class="card mb-card" >
      <div class="card-head"><h2>生产统计</h2>
        <span class="sub">作业、成本、签字与原因分布都来自服务端，界面不另算一本账</span></div>
      <div class="card-body"><p class="hint flush" >这个项目还没有作业记录。</p></div>
    </div>`;
  }
  const capRows = Object.entries(stats.by_capability || {}).map(([cap, c]) => `
    <tr><td>${escapeHtml(CAPS[cap] || cap)}</td>
      <td class="c">${c.total}</td><td class="c">${c.succeeded}</td>
      <td class="c">${c.failed}</td><td class="c">${c.needs_attention}</td>
      <td class="c">${c.other}</td>
      <td class="c">${c.timed ? Math.round(c.avg_ms / 1000) + 's' : '—'}</td>
      <td class="c">${c.max_ms ? Math.round(c.max_ms / 1000) + 's' : '—'}</td>
      <td class="c">${peakGb(stats, cap)}</td></tr>`).join('');
  const money = stats.money || {};
  const cash = productionAmounts(money).join(' ｜ ');
  const errs = (stats.top_error_codes || []).map((e) => `<li>${escapeHtml(e.label)}`
    + ` <span class="t-dim mono">${escapeHtml(e.error_code)}</span> × ${e.n}</li>`).join('');
  const signs = Object.entries(stats.signs || {}).map(([kind, by]) => {
    const name = kind === 'job' ? '产物' : '文档';
    const parts = Object.entries(by).map(([d, n]) =>
      `<span class="chip ${DECISION_TONE[d] || 'gray'}">${escapeHtml(DECISION_LABEL[d] || d)} ${n}</span>`
    ).join(' ');
    return `<div>${name}：${parts || '<span class="t-dim">还没签过</span>'}</div>`;
  }).join('');
  const est = stats.estimate || {};
  const cold = est.minutes_if_all_new_prompts != null
    ? `；若每条提示词都是新的，约 ${est.minutes_if_all_new_prompts} 分钟`
      + `（每条新提示词多花 ${Math.round((est.cold_extra_ms || 0) / 1000)}s 跑文本编码）` : '';
  const retries = stats.retries || {};
  return `<div class="card mb-card" >
    <div class="card-head"><h2>生产统计</h2>
      <span class="sub">口径与成本账、异常目录同一处</span></div>
    <div class="table-wrap"><table data-records="metrics">
      <thead><tr><th>能力</th><th class="c">条数</th><th class="c">成功</th><th class="c">累计失败</th>
        <th class="c">结果待核对</th><th class="c">其他</th><th class="c">全状态均耗时</th><th class="c">最慢</th>
        <th class="c">单条内存峰值</th></tr></thead>
      <tbody>${capRows}</tbody></table></div>
    <div class="card-body" style="border-top:1px solid var(--line)">
      <p class="note" data-project-costs style="margin:0 0 8px"><b>项目计费</b> ${escapeHtml(cash || '暂无可汇总金额（本地作业不计价）')}。
        ${escapeHtml(countText(money))}。金额优先采用实付，其余使用报价。
        还差 ${est.remaining_shots || 0} 镜没有片。
        <span class="t-dim" data-schedule-basis>${escapeHtml(est.basis || '')}${cold}</span></p>
      ${scheduleTable(est)}
      <p class="note" style="margin:0 0 8px"><b>这台机器扛得住几条并行。</b>${memoryLine(stats)}</p>
      <p class="note" style="margin:0 0 8px"><b>磁盘还够不够。</b>${diskLine(stats)}</p>
      ${teamTable(stats)}
      <p class="note" style="margin:0 0 8px"><b>签字分布。</b>${signs || '<span class="t-dim">还没有签字记录</span>'}
        <span class="t-dim">｜没签的那部分由上面「还差几镜」回答，这里不合成一个通过率</span></p>
      ${errs || retries.resubmitted ? `<details class="recovery-history">
        <summary>累计异常原因 · 含历史尝试 · 重投 ${retries.resubmitted || 0} 次</summary>
        ${errs ? `<ul class="hint">${errs}</ul>` : ''}
      </details>` : ''}
      ${(stats.not_computed || []).length
        ? `<p class="hint" style="margin:8px 0 0">这一屏不算的：${
            stats.not_computed.map(escapeHtml).join('；')}</p>` : ''}
    </div></div>`;
}

/** 内存与并行参考的一行话。任何一个数缺了就写「问不到」，不补一个看着合理的默认值。 */
function memoryLine(stats) {
  const mem = stats.memory || {};
  const total = mem.machine_total_gb;
  const caps = Object.entries(mem.by_capability || {});
  if (!caps.length) {
    return '<span class="t-dim">还没有按秒采到的内存读数'
      + '（这一栏自 2026-11-05 起由 worker 记录，之前的作业不补数）</span>';
  }
  const parts = caps.map(([cap, item]) => {
    const hint = ((mem.parallel_reference || {})[cap] || {});
    return escapeHtml(CAPS[cap] || cap) + ' 单条峰值 ' + item.peak_gb + ' GB'
      + (hint.parallel_reference
        ? '｜参考并行 ' + hint.parallel_reference + ' 条'
          + '（' + escapeHtml(hint.formula || '') + '）' : '');
  }).join('；');
  return (total ? '本机 ' + total + ' GB｜' : '问不到这台机器的内存总量｜') + parts
    + ' <span class="t-dim">｜' + escapeHtml(mem.note || '') + '</span>';
}

// 仅在 render 和紧随其后的 mount 之间交接一次，避免把全项目快照序列化进 DOM。
let pendingDesk;

/** 磁盘那一行：把「预计还要多少」与「还剩多少」并排给出来。
 *
 *  这句话与两处预检、产线发起检查是同一处算式（`diskplan.sentence()`），
 *  所以不会出现"这里说够、点下去被拦"。没有样本时服务端自己会退回提醒线那句。
 */
function diskLine(stats) {
  const disk = stats.disk || {};
  if (!disk.sentence) return '<span class="t-dim">读不到磁盘读数</span>';
  return escapeHtml(disk.sentence)
    + (disk.shortfall_bytes
      ? ` <span class="chip red">还差 ${Math.round(Number(disk.shortfall_bytes) / 1024 ** 2)} MB</span>`
      : '');
}

/** 协作读数：谁提交了多少、谁签了几次。
 *
 *  刻意不做两件事，并把"为什么不做"显示在同一张表下面：
 *  不排产量（一次批量重投会算成同一个人的多条），不排通过率（谁能审到哪一条
 *  由可见性与分工决定，而这个平台没有操作审计）。数字只回答"谁按了提交、谁签了字"。
 */
function teamTable(stats) {
  const team = stats.team || {};
  const members = team.members || [];
  if (!members.length) return '';
  const rows = members.map((m) => {
    const signs = Object.entries(m.signs || {}).map(([d, n]) =>
      `<span class="chip ${DECISION_TONE[d] || 'gray'}">${escapeHtml(DECISION_LABEL[d] || d)} ${n}</span>`
    ).join(' ') || '<span class="t-dim">—</span>';
    return `<tr><td>${escapeHtml(m.name || `账号 #${m.user_id}`)}</td>
      <td class="c">${m.submitted}</td>
      <td class="c">${m.succeeded}</td>
      <td class="c">${m.busy_ms ? Math.round(m.busy_ms / 60000) + ' 分钟' : '—'}</td>
      <td>${signs}</td></tr>`;
  }).join('');
  return `<div class="table-wrap" style="margin-top:10px"><table data-records="team">
      <thead><tr><th>成员</th><th class="c">提交</th><th class="c">成功</th>
        <th class="c">作业占用机时</th><th>签字</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      ${(team.caveats || []).length ? `<p class="hint" style="margin:6px 0 0">${
        (team.caveats || []).map(escapeHtml).join('；')}</p>` : ''}`;
}

export default {
  normalizeParam: tab => preparation() ? productionTab(tab) : undefined,

  async render({ signal } = {}) {
    const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="page-head"><h1>项目工作台</h1>
        <p>先选一个项目</p></div>
        <div class="card"><div class="empty"><div class="empty-t">还没有项目</div>
        <p>到项目中心建一部作品，再回这里看进度。</p>
        ${preparation() ? '<button class="btn sm primary" data-new-project>打开项目中心</button>' : ''}</div></div></section>`;
    }
    const enhanced = preparation();
    const projectScope = enhanced && getParam('production') !== 'tasks';
    let data;
    try {
      data = await api.production(project.id, store.currentEpisodeId, true, { signal, projectStages: projectScope });
    } catch (err) {
      return `<section class="view on"><div class="page-head"><h1>项目工作台</h1>
        <p>${escapeHtml(project.name)}</p></div>
        <div class="card"><div class="empty err" role="status"><div class="empty-t">暂时读不到生产进度</div>
        <p>${escapeHtml(err.message || '未知错误')}</p><button class="btn sm" id="pb-reload">重试</button></div></div></section>`;
    }
    const ov = data.overview;
    const stats = data.stats || null;
    const recovery = recoveryPanel(stats, store.can('job:read'));
    if (projectScope) {
      if (!Array.isArray(data.project_stages)) {
        return '<section class="view on"><p>当前服务未提供全项目统计。</p><button class="btn" id="pb-reload">重新加载</button></section>';
      }
      const model = deskModel(data);
      if (!signal?.aborted) pendingDesk = model;
      return projectDesk(project, data, { model, recovery, statistics: statsCard(stats) });
    }
    const board = data.board || { stages: [], next_tasks: [] };
    const actions = `<button class="btn" id="pb-refine">精细制作</button>
          ${store.can('job:read') ? '<button class="btn" id="pb-pipeline">产线生产</button>' : ''}
          ${store.can('job:submit') ? '<button class="btn bridge" id="pb-agent-audit" title="带着当前集上下文前往智能体中心发起巡检">智能体巡检 <span class="bridge-arrow" aria-hidden="true">→</span></button>' : ''}`;
    const queue = `<div class="card mb-card pt-queue">
        <div class="card-head"><h2>制作待办</h2>
          <span class="sub">本集下一步</span>
          <div class="row">
            ${productionTools(board.episode_id, 'pb')}
            ${issueWorkButton(board.episode_id, 'pb-issue-work')}
          </div>
          ${retryBtn(board)}</div>
        ${retryOutput(board)}
        ${queueHost(board)}
      </div>`;

    if (enhanced) {
      const selected = board.episode_id && board.episode_id === store.currentEpisodeId;
      return `<section class="view on">
        <div class="page-head">
          ${taskNavigation(ov, board)}
          <h1>制作待办</h1>
          <p>${escapeHtml(project.name)}${selected ? ' · 第 ' + board.episode_seq + ' 集 · ' + escapeHtml(board.episode_title) : ''}</p>
          ${selected ? '<div class="right">' + actions + '</div>' : ''}
        </div>
        ${selected ? taskProgress(board) + queue + changePanel(board.episode_id) : '<div class="card empty">请从项目总览选择要处理的分集。</div>'}
      </section>`;
    }
    return `
    <section class="view on studio-production">
      <div class="page-head episode-head">
        <h1>项目工作台</h1>
        <p><span title="${escapeHtml(project.name)}">${escapeHtml(project.name)}</span> · 生产进度</p>
        <div class="right">
          <select class="ctl" id="pb-episode" data-fluid-picks aria-label="当前集">
            ${(ov.per_episode || []).map((e) => `<option value="${e.episode_id}"
              ${store.currentEpisodeId === e.episode_id ? 'selected' : ''}>第 ${e.seq} 集${e.title ? ' · ' + escapeHtml(e.title) : ''}</option>`).join('')
              || '<option value="">（还没有集）</option>'}
          </select>
          ${actions}
        </div>
      </div>
      <div class="studio-progress">
        <div class="studio-tasks">
          ${queue}
          ${recovery}
          ${changePanel(board.episode_id)}
        </div>
        <div class="studio-stages">
          ${headCard(ov, board)}
          <div class="card mb-card">
            <div class="card-head"><h2>本集制作进度</h2>
              <span class="sub">建议顺序 · 可并行制作</span></div>
            ${stageTable(board)}
            <div class="card-body" style="border-top:1px solid var(--line)">
              <p class="note flush" ><b>阶段之间不互相锁定。</b>
                人物资产可以在写剧本时就先建好；分镜也可以先搭骨架再回补资产。
                真正会拦人的只有两处：提交生成前的预检，和发起成片合成前的检查。</p>
            </div>
          </div>
        </div>
        <div class="studio-summary">
          <div class="card mb-card">
            <div class="card-head"><h2>各集进度</h2>
              <span class="sub">设为当前集后可查看九个阶段的进度</span></div>
            ${episodeTable(ov)}
          </div>
          ${statsCard(data.stats)}
        </div>
      </div>
    </section>`;
  },

  mount(root, signal) {
    root.querySelector('[data-new-project]')?.addEventListener('click', () => gotoEntry({ module: 'projects' }));
    bindProjectDesk(root, pendingDesk, stageChip);
    pendingDesk = null;
    bindTaskNavigation(root);
    bindRetry(root, signal);
    bindShipmentReturn(root);
    root.querySelectorAll('[data-episode-delivery]').forEach(btn=>{
      btn.onclick=()=>gotoEntry({module:'delivery',project_id:store.currentId,
        episode_id:Number(btn.dataset.episodeDelivery),param:Number(btn.dataset.targetId)||null});
    });
    directorEntry(root, signal);
    bindProductionTools(root, signal);
    bindQueue(root, signal);
    root.querySelectorAll('[data-recovery]').forEach(button => {
      button.addEventListener('click', () => gotoEntry({
        module: 'generate', project_id: store.currentId, job_recovery: button.dataset.recovery,
        ...(store.currentEpisodeId && root.querySelector('[data-project-desk]') ? {
          episode_id: store.currentEpisodeId, productionTab: getParam('production') || 'all', taskOrigin: '项目作业',
        } : {}),
      }));
    });
    root.querySelector('#pb-reload')?.addEventListener('click', () => window.dispatchEvent(new CustomEvent('app:refresh')));
    root.querySelectorAll('[data-ep]').forEach((btn) => {
      btn.addEventListener('click', () => store.selectEpisode(Number(btn.dataset.ep)));
    });
    const pick = root.querySelector('#pb-episode');
    pick?.addEventListener('change', () => {
      const id = Number(pick.value);
      if (id) store.selectEpisode(id);
    });
    root.querySelector('#pb-refine')?.addEventListener('click', () => gotoEntry({ module: 'writing', sub: 2 }));
    root.querySelector('#pb-agent-audit')?.addEventListener('click', () => {
      const eid = Number(root.querySelector('#pb-episode')?.value) || store.currentEpisodeId || null;
      const agentPrefill = {
        goal: '巡检当前集的分镜生产进度，汇总缺参考图、生成失败与待返工的异常镜头清单。',
        episode_id: eid,
      };
      gotoEntry({ module: 'agents', sub: 0, agentPrefill });
    });
  },
};
