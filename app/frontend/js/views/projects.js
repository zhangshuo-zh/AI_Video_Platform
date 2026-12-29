import { tabDraft, textDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { bindRowMenu } from '../row-menu.js';
import { bindProjectCreate } from '../workspace/project-create.js';
import { bindProjectMembers } from './project-members.js';
import { preparation, preparationScope } from '../workspace/preparation.js';
import { projectMark, archiveImpact } from '../workspace/project-strip.js';
import { projectArt, coverDialog } from '../workspace/project-cover.js';
import { continueProject, directoryTools, projectIndex, projectNeighbor, rowActions } from '../workspace/project-directory.js';
import { directoryFocus } from '../workspace/directory-return.js';
import { bindProjectCards } from '../workspace/project-center.js';
import { modeSwitch, bindModes, retainVisible, scopeHint } from '../ui/collection.js';
import { projectCostText } from '../job-money.js';
import { gotoEntry } from '../goto.js';
import { normTags, tagCell, tagChips } from './project-tags.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { stamp, openModal, composingKey, bindModalDismiss, bindOverlayDismiss, confirmDanger, escapeHtml, run, flipSort,
         softFilter } from '../util.js';

/**
 * 项目中心只管 Project 这一层：一个页面同时承担检索与增删改。
 * 集与分镜的东家是创作中心，成本账的东家是生成中心，这里一律只读（设计稿 §3.2）。
 * 新建收进弹窗（含指定协作人），主页面只留"筛选 + 一张表"，不再挂一整块表单。
 * 列表的筛选是纯前端做的：项目就几十个，不值为它再跑一趟接口。
 */
// 排序、状态筛选与搜索词各存一份到 localStorage（键名前缀与主题那条一致）：
// 这一页是天天开的，每次刷新都回到"在产＋最近打开＋空搜索"，等于逼人每天重设一遍。
// 浏览器禁用本地存储时读写都静默失败，功能照常，只是不记事。
let account;
let listMode = false;
let progressFilters;
let focusResult = null;
const pendingStatus = new Set();
const PREF = 'fv.projects.';
const pref = (k, fallback) => {
  try {
    const value = localStorage.getItem(PREF + account + '.' + k);
    // 旧版的公共搜索词可能属于另一位使用者，只沿用非敏感的排序和状态。
    return value ?? (['status', 'sort'].includes(k) ? localStorage.getItem(PREF + k) : null) ?? fallback;
  } catch { return fallback; }
};
const savePref = (k, v) => { try { localStorage.setItem(PREF + account + '.' + k, v); } catch { /* 不记事而已 */ } };

let activeTag = '';
// 状态筛选默认"在产"——归档的意思就是不挡在眼前。三档：active / archived / all
const STATUSES = ['active', 'archived', 'all'];
let activeStatus = 'active';
// 搜索词放模块级：批量操作完、切项目后视图都会重画，词丢了人只会以为"筛坏了"
let keyword = '';
// 勾选的项目 id。批量操作完要留着，所以放模块级；每次 render 按现存项目剪掉一次
const picked = new Set();
let selectionScope;
// 排序方式。默认"最近打开"就是服务端给的顺序；另两种在本地重排行，不动筛选状态
const SORTS = ['opened', 'updated', 'name'];
let sortMode = 'opened';

// 登录账号变更时，清掉上一人的筛选文字、批选、焦点和单次提示。
function loadPreferences() {
  const id = store.user?.id;
  if (account === id) return;
  account = id;
  activeStatus = STATUSES.includes(pref('status')) ? pref('status') : 'active';
  sortMode = SORTS.includes(pref('sort')) ? pref('sort') : 'opened';
  keyword = pref('q', '');
  listMode = pref('mode') === 'list';
  activeTag = flash = '';
  progressFilters = null;
  focusResult = refocusRow = null;
  keepOrder = false;
  lastOrder = [];
  picked.clear();
}
// 选中一行之后别让列表立刻重排：点最后一行它跳到第一行，鼠标底下换了内容，
// 容易误点到下一行。keepOrder 为真时下一次渲染沿用刚才那份行序；
// 改排序／筛选／搜索，或做完一次本来就该改变顺序的操作，就把它清掉。
let keepOrder = false;
let lastOrder = [];
// 重绘会换掉整段 tbody，键盘焦点跟着丢。选中一行后把焦点放回同一行。
let refocusRow = null;

// 库里存的是 datetime('now','localtime') 出来的 'YYYY-MM-DD HH:MM:SS'。
// 创建和最后修改两列必须走同一个截法：一个截 10 位、一个截 16 位，
// 同一行摆出两种精度，看着就像两个不同的时间类型。改口径只改这一行。

// 一次性提示（新建成功、归档、批量结果）。渲染会重画整页，所以它必须存在模块里
// 让下一次 render 带出来——直接写进当前 DOM 的话，紧接着的 refresh 就把它冲掉了。
let flash = '';

const STATUS_LABELS = { active: '在产', archived: '已归档', all: '全部' };
const BATCH_DELETE_WORD = '批量删除';
function statusChips(current) {
  const counts = { active: store.activeProjects.length, all: store.projects.length };
  counts.archived = counts.all - counts.active;
  return Object.entries(STATUS_LABELS).map(([key, label]) => `
    <button type="button" class="chip ${key === current ? 'blue' : 'plain'}"
            aria-pressed="${key === current}" data-status="${key}">${label}${preparation() ? ` <b>${counts[key]}</b>` : ''}</button>`).join('');
}

/** 筛选条整段。点 chip 后只重画这一段——不重建表格，搜索框里的词也就不会被洗掉 */
function filtersHtml(allTags) {
  return `
    <div class="proj-filter-group" role="group" aria-label="状态">
      <span class="note">状态</span>${statusChips(activeStatus)}
    </div>
    ${allTags.length ? `<div class="proj-filter-group" role="group" aria-label="标签">
      <span class="note">标签</span>${tagChips(allTags, activeTag)}
      ${activeTag ? '<button type="button" class="chip gray" data-tag="">清除标签</button>' : ''}
    </div>` : ''}`;
}

function rowsFor(projects) {
  // 同名项目光看名字分不出哪条是哪条，删除要输项目名那道确认也跟着失效。
  // 只在真重名时补一个 #id，不重名的行不掺噪音。
  const nameCount = new Map();
  projects.forEach((p) => nameCount.set(p.name, (nameCount.get(p.name) || 0) + 1));
  return projects.map((p) => {
    // 权限只决定按钮显不显示；点下去的拦截在服务端
    const canWrite = store.can('project:write');
    const canDelete = store.can('project:delete');
    // 删项目与管协作人只归所有人（与管理员），协作人只能改和看
    const canOwn = (row) => store.isManager || row.owner_id === store.user?.id;
    const archived = p.status === 'archived';
    const card = preparation();
    const manage = canWrite && canOwn(p);
    // 成本账的明细在生成中心，这里只摆按币种的只读累计。不在这里做加总，
    // 也不给编辑入口——两处各算一遍，迟早对不上（设计稿 §3.2）。
    const costHtml = (p.costs || []).length
      ? `<span class="t-desc cost-inline">成本 ${escapeHtml(projectCostText(p.costs))}</span>`
      : '';
    // 进度由权威数据现算：episode_done / episode_count 都来自 episode.status，
    // 这里只画，不存。没有集的项目显示"还没有集"，不摆一条 0% 的空条。
    const progress = p.episode_count
      ? (() => {
        const pct = Math.round((p.episode_done / p.episode_count) * 100);
        return `<span class="prog" title="已定稿 ${p.episode_done}/${p.episode_count} 集">`
          + `<i style="width:${pct}%"></i></span>`
          + `<span class="prog-t">定稿 ${p.episode_done}/${p.episode_count} 集</span>`;
      })()
      : '<span class="t-dim">还没有集</span>';
    // 只能看的人不给复选框：勾出来也没有可做的动作
    const pickCell = canWrite || canDelete
      ? `<td class="c"><input type="checkbox" class="row-pick" data-pick="${p.id}"
              aria-label="选择 ${escapeHtml(p.name)}"${picked.has(p.id) ? ' checked' : ''}></td>`
      : '';
    // 管理动作仍可从 ⋯ 打开，快捷入口不触发整行切换。
    const menuItems = [
      canWrite ? '<button type="button" role="menuitem" data-act="edit">修改项目</button>' : '',
      manage ? '<button type="button" role="menuitem" data-act="members">成员与所有权</button>' : '',
      // 归档／恢复 v0.84 起是 own 级（服务端同样拦）：它改变别人眼前看到的是哪部剧
      manage ? `<button type="button" role="menuitem" data-act="${archived ? 'restore' : 'archive'}">
        ${archived ? '恢复到在产' : '归档（数据保留）'}</button>` : '',
      canDelete && canOwn(p) ? '<button type="button" role="menuitem" class="danger" data-act="delete">永久删除…</button>' : '',
    ].filter(Boolean).join('');
    return `
      <tr data-id="${p.id}" data-name="${escapeHtml(p.name)}" data-status="${p.status}"
          data-opened="${escapeHtml(p.last_opened_at || '')}"
          data-updated="${escapeHtml(p.updated_at)}"
          data-created="${escapeHtml(p.created_at)}"
          tabindex="${p.id === store.currentId ? 0 : -1}"
          ${p.id === store.currentId ? 'aria-current="true"' : ''}
          class="${p.id === store.currentId ? 'sel ' : ''}${archived ? 'arch' : ''}">
        ${pickCell}
        <td class="proj-main">
          ${card ? (p.cover ? projectArt(p, canWrite && !archived) : `<div class="pc-art">${projectMark(p)}</div>`) : ''}
          <span class="t-strong" title="${escapeHtml(p.name)} · #${p.id}">${escapeHtml(p.name)}</span>
          ${nameCount.get(p.name) > 1 ? `<span class="chip gray mono" title="有同名项目，用编号区分">#${p.id}</span>` : ''}
          ${p.id === store.currentId ? '<span class="chip blue now">当前</span>' : ''}
          ${archived ? '<span class="chip gray">已归档</span>' : ''}
          <span class="t-desc pc-owner">所有人 ${escapeHtml(p.owner_name || '—')}</span>
          ${p.description
            ? `<span class="t-desc proj-desc" title="${escapeHtml(p.description)}">${escapeHtml(p.description)}</span>`
            : ''}
        </td>
        <td class="tagcell" data-empty="${!p.tags.length}">${tagCell(p.tags)}</td>
        <td class="proj-content">
          ${card && !archived ? `<div class="pc-summary" data-pc-summary="${p.id}">读取制作进度…</div>` : ''}
          <span class="t-dim">${p.episode_count} 集 · ${p.shot_count} 镜 · ${p.asset_count} 资产${card && p.episode_count ? ` · 文稿定稿 ${p.episode_done} 集` : ''}</span>
          ${card ? '' : `<span class="proj-prog">${progress}</span>`}
          ${costHtml}
        </td>
        <!-- 最近活动：只有时间是真的（列表按最后打开排，最后修改是内容真动过）。
             没有可靠的活动对象数据，就不编"最近改了哪份文档" -->
        <td class="proj-activity" title="创建于 ${stamp(p.created_at)}">
          ${card ? rowActions(p, manage) : ''}
          <span class="pc-opened">${p.last_opened_at ? '最后打开 ' + stamp(p.last_opened_at) : '还没打开过'}</span>
          <span class="t-dim">最后修改 ${stamp(p.updated_at)}</span>
        </td>
        <td class="r proj-actions">
          ${menuItems ? `<span class="more-wrap">
            <button type="button" class="btn sm more" data-more="${p.id}"
                    aria-haspopup="menu" aria-expanded="false"
                    aria-label="更多操作：${escapeHtml(p.name)}"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-more"/></svg></button>
            <!-- 菜单内容跟行一起渲染、藏在这里，点开时整块搬进浮层。
                 直接放在单元格里会被 .table-wrap 的 overflow 裁掉 -->
            <span class="row-menu-src" hidden>${menuItems}</span>
          </span>` : ''}
        </td>
      </tr>`;
  }).join('');
}

function deliverySelect(prefix) {
  return `<select id="${prefix}-delivery" class="ctl">
    <option value="standard">正式成片（预演只供确认）</option>
    <option value="animatic">动态故事板（按预演版统计签字）</option>
  </select>`;
}

export default {
  async render({ firstProject = false } = {}) {
    // 每次进项目中心都重拉一次：集/镜/资产的计数和成本累计都会变，
    // 只靠启动那一份快照，生成中心跑完几条作业再回到这里，看到的还是旧账。
    let loadError = '';
    try {
      await store.load();
    } catch (err) {
      loadError = err.message || '连接失败';
    }
    const projects = store.projects;
    loadPreferences();
    const cards = preparation();
    const owner = preparationScope();
    if (owner !== selectionScope) picked.clear();
    selectionScope = owner;
    const cur = store.current;
    const writing = cur && store.can('doc:read')
      ? '<button class="btn" id="btn-goto-writing">去创作中心</button>' : '';
    const flashText = flash;   // 只带出一次：下一轮渲染就清掉
    flash = '';
    const canWrite = store.can('project:write');
    const canDelete = store.can('project:delete');

    const allTags = [...new Set(projects.flatMap((p) => p.tags))].sort();
    // 选中的标签可能随着项目删光而消失；不清掉就会筛成一片空白，还看不出是为什么
    if (activeTag && !allTags.includes(activeTag)) activeTag = '';
    // 勾过的项目可能已经被删掉了，剪掉再算，免得批量条上显示一个数、实际能操作的另一个数
    [...picked].forEach((id) => { if (!projects.some((p) => p.id === id)) picked.delete(id); });
    const pickable = canWrite || canDelete;
    // 三个数都从现有接口字段现算，不新增统计表：
    // 在产/已归档看 project.status；"待核对账单"看 cost_summary 给的 pending 笔数。
    const activeCount = projects.filter((p) => p.status !== 'archived').length;
    const archivedCount = projects.filter((p) => p.status === 'archived').length;
    const pendingProjects = projects
      .filter((p) => (p.costs || []).some((c) => (c.pending || 0) > 0)).length;

    return `
    <section class="view on projects-view${cards ? ' pc-page' : ''}"${firstProject && canWrite && !projects.length && !loadError ? ' data-first-project' : ''}>
      <div class="page-head">
        <h1>项目中心</h1>
        ${cards ? '<button class="btn sm" data-pc-map>模块地图 ↗</button>' : '<p>点项目切换，去创作中心继续制作。</p>'}
        <div class="right">
          ${canWrite ? '<button class="btn primary" id="btn-new-project">新建项目</button>' : ''}
          ${cards ? '' : writing}
        </div>
      </div>

      ${loadError ? `<div class="project-load-error" role="status">
        <span><b>项目列表刷新失败</b> · ${escapeHtml(loadError.replace(/[。！？]$/, ''))}${projects.length ? '。当前显示上次读取的项目。' : ''}</span>
        <button class="btn xs" id="proj-reload">重试</button>
      </div>` : ''}
      ${store.fallbackToSave ? `<div class="project-load-error" role="status" data-pc-unsaved>
        <span>项目状态已更新。${cur ? '当前项目《' + escapeHtml(cur.name) + '》' : '清空当前项目的选择'}尚未保存，刷新后可能改变。</span>
        <button type="button" class="btn sm">重新保存选择</button>
      </div>` : ''}
      ${cards ? continueProject(cur, writing) : `<div class="proj-stats" ${loadError && !projects.length ? 'hidden' : ''}>
        <div class="stat"><span class="stat-n">${activeCount}</span><span class="stat-l">在产项目</span></div>
        <div class="stat"><span class="stat-n">${archivedCount}</span><span class="stat-l">已归档</span></div>
        <div class="stat ${pendingProjects ? 'warn' : ''}"><span class="stat-n">${pendingProjects}</span><span class="stat-l">费用待对账项目</span></div>
      </div>`}

      <div class="card pc-directory" ${loadError && !projects.length ? 'hidden' : ''}>
        <div class="card-head">
          <h2>${cards ? '项目库' : '项目'}</h2><span class="sub" id="proj-count" role="status">共 ${projects.length} 个</span>
          <div class="right">
            ${preparation() ? modeSwitch(listMode, '项目') : ''}
            <select id="proj-sort" class="ctl sm proj-sort" aria-label="排序方式">
              ${SORTS.map((k) => `<option value="${k}"${k === sortMode ? ' selected' : ''}>${
                { opened: '最近打开', updated: '最近修改', name: '项目名称' }[k]}</option>`).join('')}
            </select>
            <input id="proj-search" type="search" class="ctl sm" aria-label="搜索项目" placeholder="搜索项目或 #编号" title="项目名、标签、所有人、介绍或 #编号，多个关键词用空格分开" value="${escapeHtml(keyword)}">
          </div>
        </div>
        <div class="proj-filter-bar">
          ${cards ? directoryTools(pendingProjects) : ''}
          <div id="proj-filters">
            ${filtersHtml(allTags)}
          </div>
        </div>
        <p class="proj-msg" id="proj-msg" role="status" ${flashText ? '' : 'hidden'}>${escapeHtml(flashText)}</p>
        ${pickable ? '<div class="batch-bar" id="batch-bar" hidden></div>' : ''}
        ${projects.length ? `
        <div class="table-wrap">
          <table${cards ? '' : ' data-records="projects"'}>
          <thead><tr>${pickable ? `<th class="c"><input type="checkbox" class="row-pick" id="pick-all"
          aria-label="全选当前筛选结果" title="${scopeHint}"></th>` : ''}<th>项目</th><th>标签</th><th>${cards ? '制作与签字' : '内容'}</th><th>${cards ? '快捷操作与活动' : '最近活动'}</th><th class="r">操作</th></tr></thead>
          <tbody id="proj-rows">${rowsFor(projects)}</tbody>
          </table>
        </div>
        <div class="empty" id="no-match" hidden style="padding:26px 20px">
          <div class="empty-t">没有匹配的项目</div>
          <p id="no-match-hint"></p>
          <button class="btn sm" id="proj-clear">清除筛选</button>
        </div>` : `
        <div class="empty">
          <div class="empty-t">还没有项目</div>
          <p>${canWrite ? '右上角「新建项目」建第一个。' : '等项目所有人把你加为协作人。'}</p>
        </div>`}
      </div>

      <!-- 行内"更多"菜单：放 body 级浮层，不放进表格。
           .table-wrap 有 overflow-x:auto，绝对定位的子元素会被裁在表格里 -->
      <div class="row-menu" id="row-menu" role="menu" hidden></div>

      ${cards && canWrite ? coverDialog : ''}
      <div class="modal ui-dialog ui-form" id="new-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">新建项目</div>
          <div class="modal-body">
            <p class="form-err" id="np-err" role="alert" hidden></p>
            <div class="pc-create">
            <div class="form-grid">
              <h3>项目资料</h3>
              <label for="np-name" class="top">项目名 <span class="req">必填</span></label>
              <div class="pf-ctl">
                <input id="np-name" enterkeyhint="next" aria-required="true" aria-describedby="np-err np-name-hint np-duplicate" placeholder="例如 梦华录" autocomplete="off" maxlength="60">
                <span class="pf-hint-inline" id="np-name-hint">1—60 字，前后空格会自动去掉</span>
                <span id="np-duplicate" role="status" hidden></span>
              </div>

              <label for="np-tags" class="top">标签</label>
              <div class="pf-ctl">
                <input id="np-tags" enterkeyhint="next" placeholder="逗号分隔，例如 神话,短剧">
                <span class="pf-hint-inline" id="np-tag-hint">最多 10 个，每个 20 字</span>
              </div>

              <label for="np-desc" class="top">项目介绍</label>
              <div class="pf-ctl">
                <textarea id="np-desc" maxlength="500" rows="3"
                          placeholder="一两句话说清做什么、给谁看（可留空）"></textarea>
                <span class="pf-hint-inline">可留空，最多 500 字</span>
              </div>

              <span class="pf-label top">协作人</span>
              <div class="pf-ctl pc-invite">
                <input type="search" id="np-find" aria-label="查找协作人" autocomplete="off" placeholder="搜索姓名或账号" hidden>
                <div id="np-members" class="role-pick"></div>
                <div id="np-chosen" role="group" aria-label="已选协作人，点击取消邀请" hidden></div>
                <span class="pf-hint-inline"><b id="np-count" role="status"></b> · 创建后也可以在「成员」中邀请</span>
              </div>
            </div>
            <div class="form-grid">
              <h3>制作设定</h3>
              <label for="np-delivery" class="top">交付目标</label>
              <div class="pf-ctl">${deliverySelect('np')}</div>

              <label for="np-art-style" class="top">渲染维度</label>
              <div class="pf-ctl">
                <select id="np-art-style" class="ctl">
                  <option value="2d">2D 日漫赛璐璐（清晰线稿 + 平涂光影）</option>
                  <option value="25d">2.5D 半写实厚涂（立体明暗 + 丰富笔触）</option>
                  <option value="3d">3D 国漫 CG 渲染（无线稿 + PBR/体积光）</option>
                </select>
                <span class="pf-hint-inline">锁定渲染工艺（平面 / 厚涂 / 3D CG）</span>
              </div>

              <label for="np-genre-style" class="top">题材画风</label>
              <div class="pf-ctl">
                <select id="np-genre-style" class="ctl">
                  <option value="xianxia">东方仙侠 / 玄幻修真</option>
                  <option value="guofeng_wuxia">国风武侠 / 宫廷古韵</option>
                  <option value="anime_fantasy" selected>日系奇幻 / 异世界</option>
                  <option value="urban_romance">现代都市 / 悬疑日常</option>
                  <option value="cyberpunk">赛博朋克 / 未来科幻</option>
                  <option value="apocalypse">末世废土 / 生存冒险</option>
                  <option value="western_fantasy">欧美奇幻 / 蒸汽朋克</option>
                  <option value="cute_comedy">萌系日常 / 治愈搞笑</option>
                </select>
                <span class="pf-hint-inline">锁定人物骨相审美、服化道与随机人设池，避免画风串味</span>
              </div>

              <label for="np-style-notes" class="top">风格补充</label>
              <div class="pf-ctl">
                <input id="np-style-notes" maxlength="200" placeholder="选填，如：冷峻青灰仙雾色调，衣袂飘逸电影质感">
                <span class="pf-hint-inline">最多 200 字，会随人设与生图提示词一并生效</span>
              </div>

              <span class="pf-label">商业合规</span>
              <label class="pf-check"><input type="checkbox" id="np-commercial-mode"> 开启商业发行模式（提交作业时拦截研究/非商用权重）</label>

              <p class="modal-meta pf-hint">创建后将切换到新项目。</p>
            </div>
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" id="np-cancel">取消</button>
            <button class="btn primary" id="np-create">新建项目</button>
          </div>
        </div>
      </div>

      <div class="modal ui-dialog ui-confirm" id="del-modal" hidden>
        <div class="modal-box">
          <div class="modal-head">删除项目</div>
          <div class="modal-body">
            <p class="modal-warn">此操作不可撤销，删掉的内容恢复不了。</p>
            <p id="del-summary">正在清点……</p>
            <label class="modal-label" id="del-confirm-label" for="del-confirm">输入项目名以确认</label>
            <input id="del-confirm" class="ctl" autocomplete="off" placeholder="">
          </div>
          <div class="modal-actions">
            <button class="btn" id="del-cancel">取消</button>
            <button class="btn danger-solid" id="del-ok" aria-describedby="del-summary del-confirm-label" disabled>永久删除</button>
          </div>
        </div>
      </div>
      ${pickable ? `
      <div class="modal ui-dialog ui-confirm" id="tag-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">批量加标签</div>
          <div class="modal-body">
            <p id="tag-count">已选 0 个项目</p>
            <label class="modal-label" for="tag-input">要加的标签（逗号分隔）</label>
            <input id="tag-input" class="ctl" autocomplete="off" placeholder="例如 第二季">
            <p class="modal-meta">只加不减：每个项目原有的标签保留；同一个标签不会重复加；
              单个项目最多 10 个标签，满了就不再追加。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="tag-cancel">取消</button>
            <button class="btn primary" id="tag-ok">加标签</button>
          </div>
        </div>
      </div>
      <div class="modal ui-dialog ui-confirm" id="batch-del-modal" hidden>
        <div class="modal-box">
          <div class="modal-head">批量删除项目</div>
          <div class="modal-body">
            <p class="modal-warn">此操作不可撤销，删掉的内容恢复不了。</p>
            <p id="bd-list">正在清点……</p>
            <label class="modal-label" id="bd-confirm-label" for="bd-confirm">输入「${BATCH_DELETE_WORD}」以确认</label>
            <input id="bd-confirm" class="ctl" autocomplete="off" placeholder="${BATCH_DELETE_WORD}">
            <p class="modal-meta">单个删除要输项目名；一次删十几个没法逐个输，
              所以换成一句固定的确认词。不是你名下的项目会被跳过并列出原因。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="bd-cancel">取消</button>
            <button class="btn danger-solid" id="bd-ok" aria-describedby="bd-confirm-label" disabled>永久删除</button>
          </div>
        </div>
      </div>` : ''}
      <div class="modal ui-dialog ui-form" id="edit-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">修改项目</div>
          <div class="modal-body">
            <label class="field-required modal-label" for="ed-name">项目名</label>
            <input id="ed-name" aria-required="true" class="ctl" maxlength="60" autocomplete="off">
            <label class="modal-label" for="ed-desc">项目介绍</label>
            <textarea id="ed-desc" class="ctl" rows="4" maxlength="500"
                      placeholder="一两句话说清这个项目做什么、给谁看"></textarea>
            <label class="modal-label" for="ed-delivery">交付目标</label>
            ${deliverySelect('ed')}

            <label class="modal-label" for="ed-art-style">渲染维度</label>
            <select id="ed-art-style" class="ctl">
              <option value="2d">2D 日漫赛璐璐（清晰线稿 + 平涂光影）</option>
              <option value="25d">2.5D 半写实厚涂（立体明暗 + 丰富笔触）</option>
              <option value="3d">3D 国漫 CG 渲染（无线稿 + PBR/体积光）</option>
            </select>
            <label class="modal-label" for="ed-genre-style">题材画风</label>
            <select id="ed-genre-style" class="ctl">
              <option value="xianxia">东方仙侠 / 玄幻修真（凡人修仙传风）</option>
              <option value="guofeng_wuxia">国风武侠 / 宫廷古韵</option>
              <option value="anime_fantasy">日系奇幻 / 异世界</option>
              <option value="urban_romance">现代都市 / 悬疑日常</option>
              <option value="cyberpunk">赛博朋克 / 未来科幻</option>
              <option value="apocalypse">末世废土 / 生存冒险</option>
              <option value="western_fantasy">欧美奇幻 / 蒸汽朋克</option>
              <option value="cute_comedy">萌系日常 / 治愈搞笑</option>
            </select>
            <label class="modal-label" for="ed-style-notes">风格补充</label>
            <input id="ed-style-notes" class="ctl" maxlength="200" placeholder="选填，如：冷峻青灰仙雾色调，电影级光影质感">
            <label class="pf-check" style="margin:6px 0"><input type="checkbox" id="ed-commercial-mode"> 开启商业发行模式（拦截未授权/非商用权重）</label>
            <label class="modal-label" for="ed-tags">标签</label>
            <input id="ed-tags" class="ctl" placeholder="逗号分隔，最多 10 个">
            <p class="modal-meta" id="ed-meta"></p>
            <p class="form-err" id="ed-err" role="alert" hidden></p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="ed-cancel">取消</button>
            <button class="btn primary" id="ed-save">保存</button>
          </div>
        </div>
      </div>
      <div class="modal ui-dialog ui-form" id="mem-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">协作人 · <span id="mem-proj"></span></div>
          <div class="modal-body">
            <!-- 三行都用 .form-grid：字段名在左、控件在右，两行"下拉＋按钮"对成同一个形状。
                 原来上面是裸的下拉＋按钮，下面是"文字＋下拉＋红实心按钮"，
                 左边界差一截、按钮一轻一重，红色还把最不该抢镜的动作抢了镜。
                 说明也挪进控件列下面一行，不再堆成弹窗底部的一大段。 -->
            <div class="form-grid mem-grid">
              <span class="pf-label">所有人</span>
              <!-- 用 div 不用 p：.modal-body p 那条通用规则会给 12.5px／1.8 行距＋10px 下边距，
                   字段名与值就不同线了，名单框也会被撑高 -->
              <div class="mem-owner" id="mem-owner">读取中…</div>

              <span class="pf-label top">协作人</span>
              <div class="pf-ctl">
                <div class="pc-people">
                  <input id="mem-find" type="search" placeholder="按姓名或账号查找" autocomplete="off" aria-label="搜索协作人和可邀请账号">
                  <span id="mem-count"></span>
                </div>
                <div class="mem-list" id="mem-list"></div>
                <span role="status" id="mem-note"></span>
                <div class="mem-act">
                  <select id="mem-add" class="ctl" aria-label="要邀请的账号"></select>
                  <button class="btn" id="mem-add-btn">加为协作人</button>
                </div>
                <span class="pf-hint-inline">只能邀请与你同级或更低的启用账号。协作人能看和改，
                  不能删项目、管协作人。</span>
              </div>

              <!-- 转移所有权：label 与控件列一起显隐（renderMembers 里判）。
                   这一行**常驻**，不再因为"还没有协作人"就整行藏起来——藏起来的后果是
                   人以为没这个功能（v0.81 前就是这样）。没得挑的时候禁用并说清为什么。 -->
              <span class="pf-label top" id="mem-transfer-label" hidden>转移给</span>
              <div class="pf-ctl" id="mem-transfer-row" hidden>
                <div class="mem-act">
                  <select id="mem-transfer" class="ctl" aria-label="接手人"></select>
                  <button class="btn danger" id="mem-transfer-btn">转移所有权</button>
                </div>
                <span class="pf-hint-inline" id="mem-transfer-hint"></span>
              </div>
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" id="mem-close">关闭</button>
          </div>
        </div>
      </div>
    </section>`;
  },

  mount(root, signal) {
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    root.querySelector('#proj-reload')?.addEventListener('click', refresh);
    const unsaved = root.querySelector('[data-pc-unsaved]');
    const fallback = store.fallbackToSave;
    unsaved?.querySelector('button').addEventListener('click', async event => {
      if (signal.aborted || event.currentTarget.disabled) return;
      let saved = false;
      await run('保存选择', async () => { saved = await store.saveFallback(fallback); }, { btn: event.currentTarget });
      if (saved && !signal.aborted && !store.fallbackToSave) {
        unsaved.remove();
        window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: '当前选择已保存', kind: 'ok' } }));
      }
    });
    const goWriting = () => gotoEntry({ module: 'writing' });
    root.querySelector('[data-pc-map]')?.addEventListener('click', () => gotoEntry({ module: 'overview' }));
    // 页面级提示（新建成功、归档／恢复完成）：说一句话就够，不打断操作
    const noteEl = root.querySelector('#proj-msg');
    const setNote = (text) => {
      flash = text || '';            // 活到下一次渲染之后
      if (!noteEl) return;
      noteEl.textContent = text || '';
      noteEl.hidden = !text;
    };

    /* ---------- 列表：排序、状态、搜索与标签筛选（纯前端） ---------- */
    const searchEl = root.querySelector('#proj-search');
    const filters = root.querySelector('#proj-filters');
    const sortEl = root.querySelector('#proj-sort');
    const countEl = root.querySelector('#proj-count');
    const allTags = [...new Set(store.projects.flatMap((p) => p.tags))].sort();
    const tbody = root.querySelector('#proj-rows');
    if (preparation() && tbody) {
      bindModes(root, listMode, list => {
        listMode = list;
        savePref('mode', list ? 'list' : 'grid');
        tbody.closest('table').classList.toggle('prep-projects-grid', !list);
      });
    }
    const allRows = () => (tbody ? [...tbody.querySelectorAll('tr[data-id]')] : []);

    // 三种排序都在本地做：项目几十个，重排 tbody 比再打一趟接口便宜，
    // 也不会动筛选状态。默认"最近打开"与服务端 _ORDER 同口径（没打开过的沉底）。
    const cmpOpened = (a, b) => (b.dataset.opened || '').localeCompare(a.dataset.opened || '')
      || Number(b.dataset.id) - Number(a.dataset.id);
    const cmpUpdated = (a, b) => (b.dataset.updated || '').localeCompare(a.dataset.updated || '')
      || cmpOpened(a, b);
    const cmpName = (a, b) => a.dataset.name.localeCompare(b.dataset.name, 'zh-Hans-CN');
    const CMP = { opened: cmpOpened, updated: cmpUpdated, name: cmpName };
    // 上一次显示的行序里排第几；没排过的（刚建的、刚筛出来的）排到最后
    const pinnedRank = (tr) => {
      const i = lastOrder.indexOf(Number(tr.dataset.id));
      return i < 0 ? Number.MAX_SAFE_INTEGER : i;
    };
    const doSort = () => {
      if (!tbody) return;
      const rows = allRows();
      const cmp = CMP[sortMode] || cmpOpened;
      // 刚选中一行时沿用上一次那份行序：它不该在眼前跳到列表第一行，
      // 鼠标底下换了内容最容易误点到下一行。其余情况按当前排序正常排
      const pin = keepOrder && lastOrder.length;
      rows.sort(pin ? (a, b) => pinnedRank(a) - pinnedRank(b) || cmp(a, b) : cmp);
      rows.forEach((tr) => tbody.appendChild(tr));
      lastOrder = rows.map((tr) => Number(tr.dataset.id));
      focusAnchor(rows);
      // keepOrder 是**一次性意图**（"这次别让行跳走"），用掉就清。
      // 不清的话它从点过项目那一刻起一直是 true：之后人主动换排序、
      // 或数据变动导致重排，都不会再有位移动画，等于把那条动效废掉了。
      if (pin) keepOrder = false;
    };
    // 包一层 flipSort：换排序时行会瞬间跳到新位置，人只知道「变了」、
    // 说不出「哪几行去哪了」。只对**真挪了位置**的行补 200ms 位移插值。
    //
    // **keepOrder 生效时不做 FLIP**：那个状态下 doSort 本来就要把行序压回原样，
    // 而此刻数据的真实排序已经变了（点开一个项目会更新 last_opened_at，
    // store.select 还会因此再重绘一次）。两边一起动就是「先换位、再换回来」——
    // 人看到的是一次莫名抖动，最终结果其实是对的。
    //
    // 这个豁免只作用于**紧接着的那一次**排序：keepOrder 是"打开某一行之后，
    // 下一次重绘沿用旧行序"的一次性意图，用完就该失效。不消费它的话，
    // 点过任意一个项目之后，所有后续排序都不再有位移动画了。
    const applySort = () => {
      if (keepOrder) { doSort(); return; }
      flipSort(doSort, tbody);
    };
    /** roving tabindex：整张表只留一个 Tab 停靠点，行间靠 ↑↓ 走。
        锚点是当前项目那一行；它不在可见行里（例如被筛掉了）就用第一条可见行。 */
    const focusAnchor = (rows) => {
      const visible = rows.filter((tr) => !tr.hidden);
      const anchor = visible.find((tr) => Number(tr.dataset.id) === store.currentId)
        || visible[0];
      rows.forEach((tr) => { tr.tabIndex = tr === anchor ? 0 : -1; });
      if (refocusRow != null) {
        const back = visible.find((tr) => Number(tr.dataset.id) === refocusRow);
        refocusRow = null;
        back?.focus();
      }
    };
    applySort();

    const issueOnly = root.querySelector('#pc-filter');
    const phase = root.querySelector('#pc-phase');
    const pendingCosts = root.querySelector('#pc-pending');
    const reset = root.querySelector('[data-pc-reset]');
    const expand = root.querySelector('[data-pc-expand]');
    expand?.addEventListener('click', () => {
      expand.setAttribute('aria-expanded', String(expand.getAttribute('aria-expanded') !== 'true'));
    });
    // 当前会话内保留组合筛选。归档不读进度，不沿用在产项目的异常条件。
    if (progressFilters && phase) {
      if (activeStatus !== 'archived') {
        phase.value = progressFilters.phase;
        issueOnly.setAttribute('aria-pressed', String(progressFilters.issues));
      }
      if (!pendingCosts.disabled) pendingCosts.setAttribute('aria-pressed', String(progressFilters.pending));
    }
    const matchProjects = projectIndex(store.projects);
    const snapshot = () => ({ status: activeStatus, keyword, tag: activeTag, phase: phase?.value || '',
      issues: issueOnly?.getAttribute('aria-pressed') === 'true',
      pending: pendingCosts?.getAttribute('aria-pressed') === 'true' });
    const doFilter = () => {
      if (issueOnly) {
        issueOnly.hidden = activeStatus === 'archived';
        root.querySelector('[data-pc-stage]').hidden = issueOnly.hidden;
      }
      const flagged = issueOnly?.getAttribute('aria-pressed') === 'true';
      const rows = allRows();
      const kw = (searchEl?.value || '').trim();
      const due = pendingCosts?.getAttribute('aria-pressed') === 'true';
      const matches = matchProjects(kw, activeTag, due);
      const waiting = phase?.disabled && (flagged || phase?.value);
      if (phase) progressFilters = { phase: phase.value, issues: flagged, pending: due };
      if (reset) reset.disabled = !kw && !activeTag && !due && !flagged && !phase.value && activeStatus === 'all';
      if (expand) {
        const extra = [activeTag, phase.value, due].filter(Boolean).length;
        expand.textContent = extra ? `筛选 ${extra}` : '筛选';
      }
      let shown = 0;
      const visibleIds = new Set();
      rows.forEach((tr) => {
        const hitStatus = activeStatus === 'all' || tr.dataset.status === activeStatus;
        const hitPhase = !phase?.value || tr.dataset.phase === phase.value;
        tr.hidden = !hitStatus || !hitPhase || !matches(Number(tr.dataset.id)) || (flagged && tr.dataset.alert !== 'true');
        if (!tr.hidden) {
          shown += 1;
          if (tr.dataset.id) visibleIds.add(Number(tr.dataset.id));
        }
      });
      if (countEl) {
        countEl.textContent = waiting ? '读取进度中…' : shown === rows.length
          ? `共 ${rows.length} 个`
          : `显示 ${shown} / 共 ${rows.length} 个`;
      }
      // 选中的必须是看得见的：筛完把不在可见行里的勾剪掉。不剪的话批量条数着
      // 几十行外看不见的项目，点归档就打到你没看到的行为上。
      // 集合和那一行的复选框要一起剪：只剪集合，切回原筛选时会出现"看着勾着、其实没选"
      retainVisible(picked, visibleIds).forEach((id) => {
        const box = root.querySelector(`#proj-rows .row-pick[data-pick="${id}"]`);
        if (box) box.checked = false;
      });
      const empty = root.querySelector('#no-match');
      if (empty) {
        empty.hidden = !!waiting || shown > 0;
        // 归档的东西"不见了"最容易被当成丢了，空结果里主动说一句去哪找
        const hint = root.querySelector('#no-match-hint');
        if (hint && !shown) {
          hint.textContent = !flagged && !kw && !activeTag && !due && !phase?.value && !store.activeProjects.length && activeStatus === 'active' && archivedCount
            ? `目前只有已归档项目，共 ${archivedCount} 个。` : '试试其他关键词，或清除筛选查看全部项目。';
        }
      }
      // 筛完再定一次焦点锚点：锚点那行可能被筛掉了，得换一条可见的
      if (!waiting) focusAnchor(rows);
      renderBar();
    };

    // 搜索/筛选用 softFilter 包一层：行原来瞬间显隐，列表像啪地换了一张。
    // 它按输入节奏判断——连续打字（间隔 <300ms）直接切、不播动画，
    // 免得每敲一个字都闪一下。
    const applyFilter = () => softFilter(root, doFilter, { tbody });

    function restoreFilters({ status = 'all', keyword: text = '', tag = '', phase: step = '', issues = false, pending: costs = false } = {}) {
      activeStatus = status;
      activeTag = allTags.includes(tag) ? tag : '';
      searchEl.value = keyword = text;
      savePref('q', keyword);
      savePref('status', activeStatus);
      if (phase) phase.value = step;
      issueOnly?.setAttribute('aria-pressed', String(issues));
      pendingCosts?.setAttribute('aria-pressed', String(costs));
      filters.innerHTML = filtersHtml(allTags);
      keepOrder = false;
      applyFilter();
    }
    function locate(id) {
      const row = tbody?.querySelector(`tr[data-id="${id}"]`);
      if (!row) return;
      if (row.hidden) {
        const previous = snapshot();
        restoreFilters({ status: row.dataset.status });
        const back = document.createElement('button');
        back.className = 'btn sm';
        back.dataset.pcBack = '';
        back.textContent = '返回原筛选';
        back.onclick = () => {
          restoreFilters(previous);
          back.remove();
          if (!noteEl.textContent.trim()) noteEl.hidden = true;
          searchEl.focus();
        };
        noteEl.querySelector('[data-pc-back]')?.remove();
        noteEl.hidden = false;
        noteEl.append(back);
      }
      row.focus({ preventScroll: true });
      row.scrollIntoView({ block: 'nearest' });
    }
    root.querySelector('[data-pc-locate]')?.addEventListener('click', () => locate(store.currentId));
    phase?.addEventListener('change', applyFilter);
    pendingCosts?.addEventListener('click', () => {
      pendingCosts.setAttribute('aria-pressed', String(pendingCosts.getAttribute('aria-pressed') !== 'true'));
      applyFilter();
    });

    if (sortEl) {
      sortEl.value = sortMode;
      sortEl.addEventListener('change', () => {
        sortMode = sortEl.value;
        savePref('sort', sortMode);
        keepOrder = false;      // 人主动换排序，就该看到换完的真实顺序
        applySort();
        applyFilter();
      });
    }

    /* ---------- 勾选与批量操作 ---------- */
    const bar = root.querySelector('#batch-bar');

    const pickAll = root.querySelector('#pick-all');
    // 归档总数在 mount 里算：render 和 mount 是两个作用域，跨过去拿不到
    const archivedCount = store.projects.filter((p) => p.status === 'archived').length;

    const visibleRows = () => [...root.querySelectorAll('#proj-rows tr[data-id]')]
      .filter((tr) => !tr.hidden);

    const ownerId = store.user?.id;
    const eligible = (p, action) => store.can('project:write') && (store.isManager || p.owner_id === ownerId)
      && (action === 'archive' ? p.status !== 'archived' : p.status === 'archived');

    function renderBar() {
      if (!bar) return;
      const ids = [...picked];
      if (!ids.length) {
        bar.hidden = true;
        bar.innerHTML = '';
      } else {
        const selected = ids.map((id) => store.projects.find((p) => p.id === id)).filter(Boolean);
        const names = selected.map((p) => p.name);
        const canWrite = store.can('project:write');
        // 只给当前选择"用得上"的动作：全是归档项目时"归档"没有意义，
        // 摆着只会让人点一下发现什么都没变
        const active = selected.filter(p => eligible(p, 'archive')).length;
        const archived = selected.filter(p => eligible(p, 'restore')).length;
        bar.innerHTML = `
          <span>已选 <b>${ids.length}</b> 个${issueOnly ? ' · 点击项目可增减' : ''}</span>
          <span class="bd-names">${escapeHtml(names.join('、'))}</span>
          <span class="right">
            ${active ? `<button class="btn sm" data-batch="archive">归档 ${active}</button>` : ''}
            ${archived ? `<button class="btn sm" data-batch="restore">恢复在产 ${archived}</button>` : ''}
            ${canWrite ? '<button class="btn sm" data-batch="tag">加标签</button>' : ''}
            ${store.can('project:delete') ? '<button class="btn sm danger" data-batch="delete">删除</button>' : ''}
            <button class="btn sm ghost" data-batch="clear">取消选择</button>
          </span>`;
        bar.hidden = false;
      }
      if (pickAll) {
        const vis = visibleRows();
        const chosen = vis.filter((tr) => picked.has(Number(tr.dataset.id))).length;
        pickAll.checked = vis.length > 0 && chosen === vis.length;
        // 只勾了一部分时表头要显示"半选"，否则看着像一个都没勾上
        pickAll.indeterminate = chosen > 0 && chosen < vis.length;
      }
    }

    /** 批量动作。被跳过的项目不该让整批失败，所以结果要说清楚，不能只报"成功" */
    async function doBatch(action, extra = {}) {
      const changing = action === 'archive' || action === 'restore';
      const targets = store.projects.filter(p => picked.has(p.id) && (!changing || eligible(p, action)));
      const ids = targets.map(p => p.id);
      const excluded = picked.size - ids.length;
      if (!ids.length || ids.some(id => pendingStatus.has(id))) return false;
      if (ids.length > 200) {
        setNote('每次最多处理 200 个项目，请缩小筛选范围或减少勾选。');
        return false;
      }
      if (action === 'archive' && preparation()) {
        const ok = await confirmDanger({ title: '归档所选项目', okText: '确认归档',
          body: '以下项目将从在产列表隐藏。数据会保留，可从已归档列表恢复。'
            + archiveImpact(targets, store.currentId) });
        if (!ok || !bar?.isConnected || selectionScope !== preparationScope()) return false;
      }
      let res = null;
      const ok = await writeProjects(ids, action === 'delete' ? '批量删除' : '批量操作', async () => {
        res = action === 'delete'
          ? await api.batchDeleteProjects(ids, extra.confirm)
          : await api.batchProjects({ ids, action, tags: extra.tags || [] });
        return res?.done;
      }, changing ? (action === 'archive' ? 'archived' : 'active') : null);
      if (!ok || !res) return false;
      if (signal.aborted) return true;
      picked.clear();
      if (action === 'restore' && res.done.length) focusResult = res.done[0];
      const label = { archive: '已归档', restore: '已恢复在产',
                      tag: '已加标签', delete: '已删除' }[action];
      // 成功与跳过分开报数：跳过 0 个时不提，避免"跳过 0 个"这种凑字数的句子
      let text = `${label} ${res.done.length} 个项目`;
      if (excluded) text += `，${excluded} 个不适用，未操作`;
      if (res.skipped.length) {
        text += `；跳过 ${res.skipped.length} 个：` + res.skipped.map((s) => s.reason).join('；');
      }
      if (action === 'archive' && res.done.length) text += '。切到上面「已归档」可以找回';
      if (action === 'delete' && res.skipped.length) text += '。其余项目没动';
      // notes 是"做成了但没全做到"：标签已满的项目也算在 done 里，
      // 不说一句，结果条就成了报喜不报忧
      if (res.notes && res.notes.length) {
        text += `。${res.notes.length} 个项目没全加上：`
          + res.notes.map((n) => n.note).join('；');
      }
      keepOrder = false;   // 批量改的是数据本身，行序该跟着变
      setNote(text);
      refresh();
      return true;
    }

    if (phase) phase.disabled = true;
    if (searchEl) {
      const search = event => {
        if (event.isComposing) return;
        keyword = searchEl.value;
        savePref('q', keyword);
        keepOrder = false;
        applyFilter();
      };
      searchEl.addEventListener('input', search);
      searchEl.addEventListener('compositionend', search);
      applyFilter();
    }
    if (focusResult != null) {
      const id = focusResult;
      focusResult = null;
      locate(id);
    }
    if (issueOnly) {
      const restoreDirectory = directoryFocus(root, signal);
      const cards = bindProjectCards(root, store.projects, signal, refresh, applyFilter);
      restoreDirectory?.(cards);
    }
    if (filters) {
      // 只重画筛选条这一小段 + 重新筛行。原来这里走的是整页 refresh，两个毛病：
      // 搜索框会被重绘清空（词悄悄丢了），而且筛选本来就是纯前端的，不该为它重建表格
      filters.addEventListener('click', (e) => {
        const chip = e.target.closest('[data-status],[data-tag]');
        if (!chip) return;
        const isStatus = chip.hasAttribute('data-status');
        if (isStatus) {
          activeStatus = chip.dataset.status;
          if (activeStatus === 'archived' && issueOnly) {
            issueOnly.setAttribute('aria-pressed', 'false');
            phase.value = '';
          }
          savePref('status', activeStatus);
        } else {
          activeTag = activeTag === chip.dataset.tag ? '' : chip.dataset.tag;
        }
        keepOrder = false;
        filters.innerHTML = filtersHtml(allTags);
        const selected = [...filters.querySelectorAll('[aria-pressed="true"]')];
        (selected.find((el) => el.hasAttribute(isStatus ? 'data-status' : 'data-tag')) || searchEl)?.focus();
        applyFilter();
      });
      const clear = () => { restoreFilters(); searchEl.focus(); };
      root.querySelector('#proj-clear')?.addEventListener('click', clear);
      reset?.addEventListener('click', clear);
    }

    if (pickAll) {
      pickAll.addEventListener('change', () => {
        const vis = visibleRows();
        vis.forEach((tr) => {
          const id = Number(tr.dataset.id);
          if (pickAll.checked) picked.add(id); else picked.delete(id);
          // 行框的视觉状态必须跟着走：只改 picked 的话，行里看着没勾、
          // 逻辑上已经选中，再点一下就"勾上但数字不变"，谁看都是坏的
          const box = tr.querySelector('.row-pick');
          if (box) box.checked = pickAll.checked;
        });
        renderBar();
      });
    }

    if (bar) {
      bar.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-batch]');
        if (!btn) return;
        const action = btn.dataset.batch;
        if (action === 'clear') {
          // 集合和复选框一起清：只清集合，行里仍显示勾着，再点一下等于"取消一个没选的"
          picked.clear();
          root.querySelectorAll('#proj-rows .row-pick, #pick-all').forEach((box) => {
            box.checked = false;
            box.indeterminate = false;
          });
          renderBar();
          return;
        }
        if (action === 'tag') { openTagModal(); return; }
        if (action === 'delete') { openBatchDelModal(); return; }
        doBatch(action);
      });
    }

    /* ---------- 行：选中 / 更多菜单 ----------
       选中一行就是"打开它"：设为当前项目，不跳页。
       点复选框、⋯ 与行内按钮都不触发选中——几件事各管各的。 */
    const rowMenu = root.querySelector('#row-menu');
    const list = root.querySelector('#proj-rows');
    if (rowMenu && list) bindRowMenu(list, rowMenu, {
      trigger: '[data-more]', signal,
      items: button => button.closest('tr')?.querySelector('.row-menu-src')?.innerHTML,
      choose(item, button) {
        const id = Number(button.closest('tr').dataset.id);
        const act = item.dataset.act;
        const name = store.projects.find((p) => p.id === id)?.name || '';
        if (act === 'edit') openEdit(id);
        else if (act === 'members') openMembers(id, name);
        else if (act === 'delete') openDelete(id, name);
        else if (act === 'archive') archiveOne(id, name);
        else if (act === 'restore') restoreOne(id, name);
      },
    });

    /* 选中一行就是"打开它"：设为当前项目，不跳页（去干活用页头那颗钮）。
       归档项目不能当当前项目（顶栏只列在产的），所以点它必须给一句话——
       以前是静默退回在产第一个，看着像点了没反应。 */
    const selectRow = async (tr) => {
      const id = Number(tr.dataset.id);
      const p = store.projects.find((x) => x.id === id);
      if (p && p.status === 'archived') {
        setNote(`《${p.name}》已归档。恢复在产后才能设为当前项目。`);
        return;
      }
      if (!p || signal.aborted || pendingStatus.has(id) || tr.hasAttribute('aria-busy')) return;
      if (id === store.currentId && !store.switchingProject) {
        tr.focus({ preventScroll:true });
        return;
      }
      tr.setAttribute('aria-busy', 'true');
      try {
        if (!await store.select(id, { refresh: false })) return;
        if (!signal.aborted) {
          keepOrder = true;
          refocusRow = id;
          setNote(`已切换到《${p.name}》`);
          refresh();
        } else {
          window.dispatchEvent(new CustomEvent('app:context'));
        }
      } finally {
        tr.removeAttribute('aria-busy');
      }
    };

    root.querySelectorAll('#proj-rows tr[data-id]').forEach((tr) => {
      const activateRow = () => {
        const box = tr.querySelector('.row-pick');
        if (issueOnly && picked.size && box) box.click();
        else selectRow(tr);
      };
      tr.addEventListener('click', (e) => {
        const id = Number(tr.dataset.id);
        if (e.target.closest('[data-pc-members]')) return openMembers(id, tr.dataset.name);
        if (e.target.closest('[data-pc-restore]')) return restoreOne(id, tr.dataset.name);
        // 复选框那一下是"选不选"，不是"切不切当前项目"，两件事不能同时发生
        if (e.target.closest('.row-pick')) return;
        if (e.target.closest('button')) return;
        activateRow();
      });
      // 批选中点项目或按回车、空格只增减勾选。行内各个按钮仍各自生效。
      tr.addEventListener('keydown', (e) => {
        if (e.target !== tr) return;          // 焦点在行内控件上时不抢它的按键
        if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || composingKey(e)) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          if (!e.repeat) activateRow();
          return;
        }
        if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
        const next = projectNeighbor(visibleRows(), tr, e.key);
        if (!next) return;
        e.preventDefault();
        tr.tabIndex = -1;
        next.tabIndex = 0;
        next.focus();
      });
    });
    root.querySelectorAll('#proj-rows .row-pick').forEach((box) => {
      box.addEventListener('change', () => {
        const id = Number(box.dataset.pick);
        if (box.checked) picked.add(id); else picked.delete(id);
        renderBar();
      });
    });

    /* ---------- 新建项目（弹窗，连带指定协作人） ---------- */
    const newModal = root.querySelector('#new-modal');
    const npName = root.querySelector('#np-name');
    const npTags = root.querySelector('#np-tags');
    const npDesc = root.querySelector('#np-desc');
    const npMembers = root.querySelector('#np-members');
    const npCreate = root.querySelector('#np-create');
    const newBtn = root.querySelector('#btn-new-project');

    const invite = bindProjectCreate(newModal, signal);
    let projectDraft;
    const closeNew = (saved = false) => {
      if (npCreate.disabled && saved !== true) return;
      projectDraft?.close();
      projectDraft = null;
      invite.cancel();
      newModal.hidden = true;
    };

    if (newBtn) {
      newBtn.addEventListener('click', async () => {
        if (npCreate.disabled || !newModal.hidden) return;
        npName.value = ''; npTags.value = ''; npDesc.value = '';
        npName.removeAttribute('aria-invalid');
        root.querySelector('#np-style-notes').value = '';
        root.querySelector('#np-art-style').value = '2d';
        root.querySelector('#np-genre-style').value = 'anime_fantasy';
        root.querySelector('#np-commercial-mode').checked = false;
        root.querySelector('#np-delivery').value = 'standard';
        npCreate.disabled = false;
        const err = root.querySelector('#np-err');
        if (err) { err.hidden = true; err.textContent = ''; }
        projectDraft = textDraft({
          restored: invite.preview, box: tabDraft('new-project'), host: newModal.querySelector('.modal-body'), signal,
          fields: [npName, npTags, npDesc, root.querySelector('#np-style-notes')],
        });
        openModal(newModal, npName, newBtn);
        invite.load();
      });

      // 失败要写在弹窗里、已填的内容一个字不丢：新建一次要填四样，
      // 弹一句 alert 再关掉等于让人重来一遍
      const npErr = root.querySelector('#np-err');
      const showErr = (text) => {
        npErr.textContent = text || '';
        npErr.hidden = !text;
        if (text) newModal.querySelector('.modal-body').scrollTop = 0;
      };

      npCreate.addEventListener('click', async () => {
        if (npCreate.disabled || newModal.hidden) return;
        showErr('');
        const name = npName.value.trim();
        if (!name) return fieldError(npName, '项目名不能为空', npErr);
        // 标签先按与服务端同一条口径归一：超出的截掉并在成功提示里说明，
        // 不做静默——界面显示的和库里存的不一样，事后没人解释得清
        const { tags, cut } = normTags(npTags.value);
        const memberIds = [...npMembers.querySelectorAll('input:checked')]
          .map((el) => Number(el.dataset.npMember));
        npCreate.disabled = true;
        const form = newModal.querySelector('.modal-body');
        form.inert = true;
        try {
          const created = await api.createProject({
            name, description: npDesc.value.trim(),
            art_style: root.querySelector('#np-art-style')?.value || '2d',
            delivery_mode: root.querySelector('#np-delivery').value,
            genre_style: root.querySelector('#np-genre-style')?.value || 'anime_fantasy',
            style_notes: (root.querySelector('#np-style-notes')?.value || '').trim(),
            commercial_mode: root.querySelector('#np-commercial-mode')?.checked ? 1 : 0,
            tags, member_ids: memberIds,
          });
          if (!created?.id) throw new Error('没有收到项目编号，请先核对项目列表。');
          projectDraft?.clear();
          projectDraft = null;
          if (!npCreate.isConnected || newModal.hidden) return;
          const selected = await store.select(created.id, { created, refresh: false }).catch(() => false);
          if (!npCreate.isConnected || newModal.hidden) return;
          closeNew(true);
          focusResult = created.id;
          keepOrder = false;
          setNote(`已创建《${created.name}》` + (selected ? '，并设为当前项目' : '，请在项目列表中选择')
            + `${cut ? '；标签超出上限的部分已截掉' : ''}`);
          refresh();
        } catch (err) {
          showErr(err.message || '创建失败');
        } finally {
          npCreate.disabled = false;
          form.inert = false;
        }
      });

      root.querySelector('#np-cancel').addEventListener('click', closeNew);
      newModal.addEventListener('click', (e) => { if (e.target === newModal) closeNew(); });
      // Escape 统一走 util 里那一个实现：绑在弹窗元素上时，打开弹窗后没把焦点
      // 送进去就永远收不到 keydown（另外四个弹窗最早都是这么漏的）
      bindModalDismiss(newModal, closeNew);
      if (root.querySelector('[data-first-project]') && store.can('project:write')) newBtn.click();
      // 手机的“下一项”和输入法确认不应直接邀请成员。桌面保留显式的组合键提交。
      for (const [el, next] of [[npName, npTags], [npTags, npDesc]]) {
        el.addEventListener('keydown', e => {
          if (e.key !== 'Enter' || composingKey(e)) return;
          e.preventDefault();
          if (e.repeat || npCreate.disabled) return;
          if (e.ctrlKey || e.metaKey) npCreate.click();
          else next.focus();
        });
      }
    }

    /* ---------- 项目管理：修改（名称／介绍／标签） ----------
       原来标签有个就地编辑的小按钮。既然「修改」弹窗把三样一起摆出来了，
       就地那个就撤掉——同一个字段两个入口，早晚出现改了这个忘那个。 */
    const editModal = root.querySelector('#edit-modal');
    const edName = root.querySelector('#ed-name');
    const edDesc = root.querySelector('#ed-desc');
    const edTags = root.querySelector('#ed-tags');
    const edMeta = root.querySelector('#ed-meta');
    const edSave = root.querySelector('#ed-save');
    let editingId = null;

    const closeEdit = () => {
      editModal.hidden = true;
      editingId = null;
      edSave.disabled = false;
    };

    function openEdit(id) {
      const p = store.projects.find((x) => x.id === id);
      if (!p) return;
      editingId = id;
      edName.value = p.name;
      edDesc.value = p.description || '';
      const edArtStyle = root.querySelector('#ed-art-style');
      root.querySelector('#ed-delivery').value = p.delivery_mode || 'standard';
      if (edArtStyle) edArtStyle.value = p.art_style || '2d';
      const edGenreStyle = root.querySelector('#ed-genre-style');
      if (edGenreStyle) edGenreStyle.value = p.genre_style || 'anime_fantasy';
      const edStyleNotes = root.querySelector('#ed-style-notes');
      if (edStyleNotes) edStyleNotes.value = p.style_notes || '';
      const edCommercial = root.querySelector('#ed-commercial-mode');
      if (edCommercial) edCommercial.checked = !!p.commercial_mode;
      edTags.value = p.tags.join(', ');
      // 只读那一行：计数与两个时间都不可改，摆在这里是为了"所有内容一次看全"
      const costText = (p.costs || []).length
        ? '　成本 ' + projectCostText(p.costs)
        : '';
      edMeta.textContent = `${p.episode_count} 集 · ${p.shot_count} 镜 · `
        + `${p.asset_count} 资产　创建 ${stamp(p.created_at)}　修改 ${stamp(p.updated_at)}`
        + costText;
      openModal(editModal, edName);
      edName.select();
    }

    const edErr = root.querySelector('#ed-err');
    edSave.addEventListener('click', async () => {
      if (editingId === null) return;
      edErr.hidden = true;
      const name = edName.value.trim();
      if (!name) {
        return fieldError(edName, '请填写项目名。', edErr);
      }
      const { tags } = normTags(edTags.value);
      edSave.disabled = true;
      try {
        await api.updateProject(editingId, {
          name, description: edDesc.value.trim(),
          art_style: root.querySelector('#ed-art-style')?.value || '2d',
          delivery_mode: root.querySelector('#ed-delivery').value,
          genre_style: root.querySelector('#ed-genre-style')?.value || 'anime_fantasy',
          style_notes: (root.querySelector('#ed-style-notes')?.value || '').trim(),
          commercial_mode: root.querySelector('#ed-commercial-mode')?.checked ? 1 : 0,
          tags,
        });
        await store.load();
        closeEdit();
        refresh();
      } catch (err) {
        edErr.textContent = err.message || '保存失败';
        edErr.hidden = false;
      } finally {
        edSave.disabled = false;
      }
    });

    root.querySelector('#ed-cancel').addEventListener('click', closeEdit);
    bindOverlayDismiss(editModal, closeEdit);
    bindModalDismiss(editModal, closeEdit);
    [edName, edTags].forEach((el) => {
      el.addEventListener('keydown', (e) => { if (!composingKey(e) && !e.repeat && e.key === 'Enter') edSave.click(); });
    });

    const openMembers = bindProjectMembers(root, signal, refresh);

    /* ---------- 删除项目 ---------- */
    const modal = root.querySelector('#del-modal');
    const confirmEl = root.querySelector('#del-confirm');
    const okBtn = root.querySelector('#del-ok');
    const summaryEl = root.querySelector('#del-summary');
    let pending = null;

    const cancelDelete = root.querySelector('#del-cancel');
    const updateDelete = () => {
      okBtn.disabled = !pending?.ready || confirmEl.disabled || confirmEl.value.trim() !== pending.name;
    };
    const closeModal = () => {
      if (confirmEl.disabled) return;
      modal.hidden = true;
      pending = null;
      confirmEl.value = '';
    };

    async function openDelete(id, name) {
      const request = pending = { id, name, ready: false };

      summaryEl.textContent = '正在清点……';
      confirmEl.value = '';
      confirmEl.placeholder = name;
      okBtn.disabled = true;
      openModal(modal, confirmEl);

      try {
        const s = await api.projectSummary(id);
        if (modal.hidden || pending !== request) return;
        if (s.name !== name) {
          summaryEl.textContent = '项目名称已更改，请刷新列表后重新核对。';
          return;
        }
        // 同名项目删的是哪一条要能看出来：不重名的行不掺噪音
        const dup = store.projects.filter((p) => p.name === name).length > 1;
        const mine = store.projects.find((p) => p.id === id);
        const which = dup
          ? ` <span class="t-dim mono">#${id}　创建于 ${mine ? stamp(mine.created_at) : '—'}</span>` : '';
        summaryEl.innerHTML = `将删除《<b>${escapeHtml(s.name)}</b>》${which}，以及它下面的 `
          + `<b>${s.episodes}</b> 集、<b>${s.shots}</b> 条镜头、<b>${s.assets}</b> 个资产、`
          + `<b>${s.documents}</b> 份文档和 <b>${s.image_files}</b> 张已上传的定妆图。`;
        request.ready = true;
        updateDelete();
      } catch (err) {
        if (modal.hidden || pending !== request) return;
        summaryEl.textContent = '清点失败：' + err.message;
      }
    }

    /* ---------- 单项目归档／恢复 ----------
       归档是低风险（数据全留、随时能恢复），所以不弹输入框，只把后果说清；
       删除才是不可逆的，那一步仍旧要手打项目名。 */
    // 归档和恢复的互斥范围覆盖上下文写回。批量提交只应用服务端确认完成的编号。
    async function writeProjects(ids, label, commit, status) {
      if (signal.aborted || ids.some(id => pendingStatus.has(id))) return false;
      if (store.switchingProject) {
        setNote('正在切换项目，请等切换完成再操作。');
        return false;
      }
      const rows = ids.map(id => tbody?.querySelector(`tr[data-id="${id}"]`));
      ids.forEach(id => pendingStatus.add(id));
      rows.forEach(row => row?.setAttribute('aria-busy', 'true'));
      try {
        let done;
        const ok = await run(label, async () => { done = await commit(); });
        if (!ok || ownerId !== store.user?.id) return false;
        if (status && done) await store.applyProjectStatus(done, status);
        return ownerId === store.user?.id;
      } finally {
        ids.forEach(id => pendingStatus.delete(id));
        rows.forEach(row => row?.removeAttribute('aria-busy'));
      }
    }

    function changeStatus(id, status, label) {
      const project = store.projects.find(p => p.id === id);
      if (!project || project.status === status) return false;
      return writeProjects([id], label, async () => {
        await api.setProjectStatus(id, status);
        return [id];
      }, status);
    }

    async function archiveOne(id, name) {
      if (pendingStatus.has(id)) return;
      const ok = await confirmDanger({
        title: '归档项目', okText: '归档',
        body: `把《${escapeHtml(name)}》归档？<br>它会从「在产」列表和顶栏项目菜单里隐藏，`
          + '数据保留，随时可以在「已归档」里恢复。'
          + (preparation() ? archiveImpact(store.projects.filter(p => p.id === id), store.currentId) : ''),
      });
      if (!ok) return;
      if (!await changeStatus(id, 'archived', '归档') || signal.aborted) return;
      keepOrder = false;
      setNote(`已归档《${name}》。在「已归档」里可恢复在产。`);
      refresh();
    }

    async function restoreOne(id, name) {
      if (!await changeStatus(id, 'active', '恢复') || signal.aborted) return;
      keepOrder = false;
      focusResult = id;
      setNote(`已恢复《${name}》到在产`);
      refresh();
    }

    confirmEl.addEventListener('input', updateDelete);
    confirmEl.addEventListener('keydown', (e) => {
      // 只管 Enter：Escape 归下面那一句 bindModalDismiss，同一个弹窗不留两套关法
      if (!composingKey(e) && !e.repeat && e.key === 'Enter' && !okBtn.disabled) okBtn.click();
    });
    cancelDelete.addEventListener('click', closeModal);
    bindOverlayDismiss(modal, closeModal);
    bindModalDismiss(modal, closeModal);

    okBtn.addEventListener('click', async () => {
      if (!pending?.ready || okBtn.disabled || confirmEl.disabled || confirmEl.value.trim() !== pending.name) return;
      const gone = pending;
      const wasCurrent = gone.id === store.currentId;
      let ok;
      confirmEl.disabled = cancelDelete.disabled = true;
      try {
        ok = await run('删除', () => api.deleteProject(gone.id, gone.name), { btn: okBtn });
      } finally {
        confirmEl.disabled = cancelDelete.disabled = false;
      }
      if (signal.aborted || pending !== gone) return;
      if (!ok) {
        confirmEl.value = '';
        updateDelete();
        confirmEl.focus();
        return;
      }
      // 删除已获确认，刷新列表失败也不能让旧卡片再次发出删除请求。
      store.forgetDeletedProject(gone.id);
      closeModal();
      setNote(`已删除《${gone.name}》${wasCurrent ? '，已更新当前项目' : ''}`);
      keepOrder = false;
      refresh();
    });

    /* ---------- 批量加标签 / 批量删除 ----------
       两个弹窗都只服务"已选中的那一批"，所以打开时把名单和数量现算一遍，
       不缓存：中间可能又勾了两个或删了一个。 */
    const tagModal = root.querySelector('#tag-modal');
    const tagInput = root.querySelector('#tag-input');
    const tagOk = root.querySelector('#tag-ok');

    function openTagModal() {
      if (!tagModal) return;
      root.querySelector('#tag-count').textContent = `已选 ${picked.size} 个项目`;
      tagInput.value = '';
      openModal(tagModal, tagInput);
    }

    tagOk?.addEventListener('click', async () => {
      const tags = tagInput.value.split(/[,，]/).map((t) => t.trim()).filter(Boolean);
      if (!tags.length) { tagInput.focus(); return; }
      tagOk.disabled = true;
      await doBatch('tag', { tags });
      tagOk.disabled = false;
    });
    root.querySelector('#tag-cancel')?.addEventListener('click', () => { tagModal.hidden = true; });
    bindOverlayDismiss(tagModal, () => { tagModal.hidden = true; });
    // Escape 原来只绑在输入框上：焦点一旦在"加标签/取消"钮上就撤不回来
    if (tagModal) bindModalDismiss(tagModal, () => { tagModal.hidden = true; });
    tagInput?.addEventListener('keydown', (e) => {
      // 只管 Enter；Escape 由上面那句 bindModalDismiss 负责（原来只绑在这个
      // 输入框上：焦点一旦落在"加标签／取消"钮上就撤不回来）
      if (!composingKey(e) && !e.repeat && e.key === 'Enter') tagOk.click();
    });

    const bdModal = root.querySelector('#batch-del-modal');
    const bdList = root.querySelector('#bd-list');
    const bdConfirm = root.querySelector('#bd-confirm');
    const bdOk = root.querySelector('#bd-ok');

    function openBatchDelModal() {
      if (!bdModal) return;
      const ids = [...picked];
      const names = ids
        .map((id) => store.projects.find((p) => p.id === id)?.name).filter(Boolean);
      // 清点用列表已经带出来的计数（同一份 SQL，与 /summary 口径一致）：
      // 原来这里对每个项目各打一次 /summary，勾 20 个就是 20 个请求。
      // 单个删除仍然现取 /summary——那一下最要紧，一个请求换一份当场的事实话。
      const chosen = ids.map((id) => store.projects.find((x) => x.id === id)).filter(Boolean);
      const total = (key) => chosen.reduce((n, x) => n + (x[key] || 0), 0);
      bdConfirm.value = '';
      bdOk.disabled = true;
      let text = `将删除 <b>${ids.length}</b> 个项目：<b>${escapeHtml(names.join('、'))}</b>，`
        + '连同它们的作业、音频与审核记录。';
      if (chosen.length) {
        text += ` 合计 <b>${total('episode_count')}</b> 集、<b>${total('shot_count')}</b> 条镜头、`
          + `<b>${total('asset_count')}</b> 个资产、<b>${total('document_count')}</b> 份文档、`
          + `<b>${total('image_count')}</b> 张已上传的定妆图。`;
      }
      bdList.innerHTML = text;
      openModal(bdModal, bdConfirm, bar.querySelector('[data-batch="delete"]'));
    }

    bdConfirm?.addEventListener('input', () => {
      bdOk.disabled = bdConfirm.value.trim() !== BATCH_DELETE_WORD;
    });
    bdConfirm?.addEventListener('keydown', (e) => {
      // 只管 Enter；Escape 由下面那句 bindModalDismiss 负责
      if (!composingKey(e) && !e.repeat && e.key === 'Enter' && !bdOk.disabled) bdOk.click();
    });
    bdOk?.addEventListener('click', async () => {
      bdOk.disabled = true;
      bdConfirm.disabled = true;
      try {
        if (await doBatch('delete', { confirm: bdConfirm.value.trim() })) bdModal.hidden = true;
      } finally {
        bdConfirm.disabled = false;
        bdOk.disabled = bdConfirm.value.trim() !== BATCH_DELETE_WORD;
      }
    });
    root.querySelector('#bd-cancel')?.addEventListener('click', () => { bdModal.hidden = true; });
    bindOverlayDismiss(bdModal, () => { bdModal.hidden = true; });
    if (bdModal) bindModalDismiss(bdModal, () => { bdModal.hidden = true; });

    /* ---------- 去创作中心：只跳转，不在这里写集和分镜 ---------- */
    const gotoWriting = root.querySelector('#btn-goto-writing');
    if (gotoWriting) {
      gotoWriting.addEventListener('click', goWriting);
    }
  },
};
