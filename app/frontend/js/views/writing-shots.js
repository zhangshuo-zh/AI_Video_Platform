import { store } from '../store.js';
import { api } from '../api.js';
import { bindRetryButtons, errorBox, escapeHtml, errorLine, bindSubChips, run, confirmDanger, mergeShotSpecsToPrompt } from '../util.js';
import { getParam, setParam, setSub, setJobPrefill } from '../navstate.js';
import { selection } from './writing-state.js';
import { jobTone, publicStatus } from '../validation.js';
import { refDrawer, refDrawerHtml, mountRefDrawer } from './writing-references.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { shotModalHtml, bindShotEditor } from './writing-shot-editor.js';
import { renameEpisodeModal } from './writing-modals.js';
import { bindRenameEpisodeModal } from './writing-shared.js';
import { openDetail } from '../router.js';

let selectedShotIds = new Set();

// 分镜页这一轮渲染拿到的三份数据。表格里的"引用资产"要能按 id 反查名字、
// 点 chip 要知道去资产中心的哪个分类；作业列要按 shot_id 归组。
// 放在模块级是给 mount（）用——render 与 mount 是两次调用，靠 DOM 传对象
// 会把数据塞进 dataset；每次 render 整体覆盖，不跨项目残留。
let shotCache = { episodeId: null, shots: [], assets: [], jobs: [] };
let shotViewMode = 'table';

function formatTotalDuration(totalSec) {
  const sec = Math.max(0, Math.round(Number(totalSec || 0)));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem ? `${min} 分 ${rem} 秒` : `${min} 分钟`;
}

function shotUpdatePayload(s, patch = {}) {
  return {
    summary: s.summary,
    prompt: s.prompt || '',
    duration: Number(s.duration || 5),
    shot_size: s.shot_size || '',
    camera_move: s.camera_move || '',
    style: s.style || '',
    transition: s.transition || 'cut',
    trim_in_ms: Number(s.trim_in_ms || 0),
    trim_out_ms: Number(s.trim_out_ms || 0),
    asset_ids: [...(s.asset_ids || [])],
    variant_ids: [...(s.variant_ids || [])],
    reference_requirements: Array.isArray(s.reference_requirements) ? s.reference_requirements : [],
    ...patch,
  };
}

// 集状态。这一列 0004 建表时就有，但一直没有写入口；项目中心的
// "已定稿 N/M 集"就是它的聚合，所以入口放在这里——集的东家是创作中心
const EP_STATUS = { draft: ['草稿', 'gray'], active: ['在产', 'blue'], done: ['定稿', 'green'] };

/* =======================================================================
   分镜：一集一套（原有那页，一字不动地搬在下面）
   ======================================================================= */

async function renderShots(tab, subRow) {
  const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>集挂在项目下面，去项目中心建一个再回来。</p>
      </div></div></section>`;
    }

    // 集列表与资产列表**同时发**（2026-11-10 优化）：两个请求彼此不依赖，
    // 都只用到 `project.id`。原来串行等待，等于把两次往返叠成两次。
    //
    // **不能用 `Promise.all`**：它一损俱损——资产读不到本不该拦整页
    // （下面注释写明镜头照常列、名字退化成 #id），而 `Promise.all` 会让
    // 资产 403 把集列表也一起抛掉。所以各自 `.catch` 成 `[值, 错误]`，
    // 谁失败只影响谁，与原来哪一处 try 包哪一处**逐字对应**。
    let episodes = [];
    let epErr = null;
    let assets = [];
    let assetErr = null;
    {
      const [epPair, assetPair] = await Promise.all([
        api.episodes(project.id).then((v) => [v, null], (e) => [[], e]),
        api.assets(project.id).then((v) => [v, null], (e) => [[], e]),
      ]);
      [episodes, epErr] = epPair;
      [assets, assetErr] = assetPair;
    }
    if (epErr) {
      // 原来这里 `catch { episodes = [] }`，于是 403/500 会显示成"还没有集"——
      // 人以为数据没了，其实只是这一页没读到
      return `<section class="view on">
        <div class="page-head"><h1>创作中心</h1><p>分镜表</p></div>
        <div class="card">${errorBox('这一页的集', epErr)}</div>
      </section>`;
    }
    // 资产列表只为把镜头里的 asset_ids 翻成名字；资产内容不在这一页改。
    // 读不到不拦整页：镜头照常列，名字退化成 #id，并在上方说一句为什么退化。
    // （取值已在上面的 `Promise.all` 里与集列表一起拿到，见那里的注释。）

    // 建一集要 doc:write（POST /projects/{id}/episodes 声明的就是这一条）。
    // 只有 doc:read 的人原来也会拿到这一行输入框和按钮，点下去吃 403——
    // 这一页其余的写动作都已经按同一口径收过一遍了，这一行是最开始漏的。
    const createEp = store.can('doc:write') ? `
      <div class="card-body u-bt u-pad-8">
        <div class="row u-gap-6">
          <input id="ep-title" class="ctl sm u-flex-1" placeholder="新集标题">
          <button class="btn sm primary" id="ep-create">建一集</button>
        </div>
      </div>` : '';

    if (!episodes.length) {
      return `<section class="view on">
        <div class="page-head"><h1>创作中心</h1><p>分镜表</p></div>
        <div class="card">
          <div class="empty">
            <div class="empty-t">还没有集</div>
            <p>分镜挂在集下面，一集一套剧本与分镜。先建第一集。</p>
          </div>
          ${createEp}
        </div>
      </section>`;
    }

    // 从资产详情点「去创作中心」跳过来时带着要定位的那一集；其余情况与顶栏 store.currentEpisodeId 双向对齐。
    const focus = getParam('writing');
    if (focus) {
      selection.pickedEpisodeId = Number(focus);
      setParam('writing', undefined);
    } else if (store.currentEpisodeId && episodes.some((e) => e.id === store.currentEpisodeId)) {
      selection.pickedEpisodeId = store.currentEpisodeId;
    }

    if (!episodes.some((e) => e.id === selection.pickedEpisodeId)) {
      selection.pickedEpisodeId = episodes[0].id;
    }
    if (store.currentEpisodeId !== selection.pickedEpisodeId) {
      store.currentEpisodeId = selection.pickedEpisodeId;
      api.setContext(project.id, selection.pickedEpisodeId).catch(() => {});
    }
    const current = episodes.find((e) => e.id === selection.pickedEpisodeId);
    const canWrite = store.can('doc:write');
    const canSubmit = store.can('job:submit');

    // 分镜与作业**同时发**（2026-11-10 优化）：两者都只依赖 `current.id`，
    // 互不引用。同样不用 `Promise.all`——`shotErr` 要拦这一块、`jobErr` 不必，
    // 一损俱损会把语义改掉。各自的 `.catch` 就是原来那两处 `try` 的边界。
    let shots = [];
    let shotErr = null;
    // 一集的作业一次取回，前端按 shot_id 分组。不按行各发一条：
    // 20 镜的集就会变成 20 个请求，而作业列只需要"几条 + 最新状态"。
    let jobRows = [];
    let jobErr = null;
    {
      // api.jobs 现在回 { items, total }（队列要翻页，总数在响应头里）。
      // 这里只管一集的作业、不翻页，取 items 就好。
      const [shotPair, jobPair] = await Promise.all([
        api.shots(current.id).then((v) => [v, null], (e) => [[], e]),
        api.jobs({ episode_id: current.id, limit: 200 })
          .then((v) => [v.items, null], (e) => [[], e]),
      ]);
      [shots, shotErr] = shotPair;
      [jobRows, jobErr] = jobPair;
    }
    const jobsByShot = new Map();
    jobRows.forEach((job) => {
      if (job.shot_id == null) return;
      if (!jobsByShot.has(job.shot_id)) jobsByShot.set(job.shot_id, []);
      jobsByShot.get(job.shot_id).push(job);
    });

    shotCache = { episodeId: current.id, shots, assets, jobs: jobRows };

    const epList = episodes.map((e) => {
      const [label, tone] = EP_STATUS[e.status] || [escapeHtml(e.status), 'gray'];
      return `
      <div class="t ${e.id === selection.pickedEpisodeId ? 'on' : ''}" data-pick="${e.id}">
        第 ${e.seq} 集 · ${escapeHtml(e.title)}
        <span class="chip ${tone}" title="本集状态，改它用右侧的下拉">${label}</span>
        <span class="t-dim u-float-r">${e.shot_count} 镜
          <button class="btn sm danger" data-del-ep="${e.id}"
                  data-label="第 ${e.seq} 集「${escapeHtml(e.title)}」"
                  data-shots="${e.shot_count}">删</button>
        </span>
      </div>`;
    }).join('');

    const assetChip = (id) => {
      const asset = assets.find((a) => a.id === id);
      const name = asset ? asset.name : `#${id}`;
      const kind = asset ? asset.kind_label : '资产';
      const scope = asset && asset.project_id === null ? ' · 全局' : '';
      return `<span class="chip plain shot-asset" data-goto-asset="${id}"
                    title="${escapeHtml(kind + scope + '：到资产中心查看，不在这一页改')}">
                ${escapeHtml(name)}</span>`;
    };

    // 作业列只说事实：几条、最新那条什么状态。没有按钮——
    // 改作业状态不在这一页，重试/取消都在生成中心。
    const jobCell = (list, sourceStale) => {
      if (!list.length) return '<span class="chip gray">未提交</span>';
      const latest = list[0];
      // 认不出来的状态原样念 code，但**必须转义**：这一列的 status 是库里的字符串，
      // 未转义插进 innerHTML 等于给脏值开一条进 DOM 的路（同库正确写法见 generate.js）
      // 对外这一格给五档（§12.3），逐条原词与作业号都留在 title 里
      const detail = list.map((j) => `#${j.id} ${j.status_label}`).join('；');
      return `<span class="chip ${jobTone(latest.status)}" title="${escapeHtml(detail)}">`
             + `${escapeHtml(publicStatus(latest.status))}</span>`
             + `${sourceStale ? '<span class="chip amber" title="分镜或引用资产改过，这条产物已过期；要重新生成并重新签字">源已变</span>' : ''}`
             + `<span class="t-desc" title="${escapeHtml(detail)}">${list.length} 条 · #${latest.id}</span>`;
    };

    const validIds = new Set(shots.map((s) => s.id));
    selectedShotIds = new Set([...selectedShotIds].filter((id) => validIds.has(id)));
    const totalSec = shots.reduce((acc, s) => acc + Number(s.duration || 0), 0);

    const shotRows = shots.map((s, idx) => `
      <tr data-sid="${s.id}">
        ${canWrite ? `<td><input type="checkbox" class="shot-pick" data-pick-shot="${s.id}" ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"></td>` : ''}
        <td class="mono t-dim">${String(s.seq).padStart(3, '0')}</td>
        <td>
          <div class="shot-summary">${escapeHtml(s.summary)}</div>
          ${s.prompt ? `<div class="t-desc shot-prompt" title="${escapeHtml(s.prompt)}">
            ${escapeHtml(s.prompt)}</div>` : ''}
        </td>
        <td>${s.asset_ids.length
          ? s.asset_ids.map(assetChip).join(' ')
            + (s.variant_ids && s.variant_ids.length
              ? `<div class="t-dim">${escapeHtml(s.variant_ids
                .map((vid) => (s.variant_labels || {})[vid] || `#${vid}`).join(' · '))}</div>`
              : '')
          : '<span class="t-dim">—</span>'}</td>
        <td class="num">${s.duration}s</td>
        <td class="shot-jobs">${jobCell(jobsByShot.get(s.id) || [], s.source_stale)}</td>
        <td class="r">
          ${canWrite ? `<button class="btn sm" data-move-shot="${s.id}" data-dir="up" ${idx === 0 ? 'disabled' : ''} title="上移一镜">↑</button>
          <button class="btn sm" data-move-shot="${s.id}" data-dir="down" ${idx === shots.length - 1 ? 'disabled' : ''} title="下移一镜">↓</button>
          <button class="btn sm" data-dup-shot="${s.id}" title="复制这一镜到下一行">复制</button>
          <button class="btn sm" data-edit-shot="${s.id}">编辑</button>` : ''}
          <button class="btn sm" data-shot-wb="${s.id}" title="这一镜的生产档案：设定、引用、关键帧、视频、审核、能不能进合成">工作台</button>
          ${canSubmit ? `<button class="btn sm" data-gen-shot="${s.id}">生成</button>` : ''}
          ${canWrite ? `<button class="btn sm danger" data-del-shot="${s.id}">删除</button>` : ''}
        </td>
      </tr>`).join('');

    const shotCards = shots.map((s, idx) => {
      const list = jobsByShot.get(s.id) || [];
      const latest = list[0] || null;
      const thumbVideo = list.find((j) => j.status === 'succeeded' && j.capability === 'video');
      const thumbImage = list.find((j) => j.status === 'succeeded' && j.capability === 'image');
      const boundAssets = (s.asset_ids || []).map((id) => assets.find((a) => a.id === id)).filter(Boolean);
      const fallbackRef = boundAssets.find((a) => a.ref_images && a.ref_images.length)?.ref_images[0] || '';
      const thumbHtml = thumbVideo
        ? `<video preload="metadata" src="${api.jobArtifactUrl(thumbVideo.id, 0)}"></video>`
        : thumbImage
          ? `<img src="${api.jobArtifactUrl(thumbImage.id, 0)}" loading="lazy" alt="第 ${s.seq} 镜">`
          : fallbackRef
            ? `<img src="/files/${encodeURI(fallbackRef)}" loading="lazy" alt="第 ${s.seq} 镜参考图">`
            : `<div class="sb-card-empty">第 ${s.seq} 镜 · 暂未生成画面</div>`;
      const avatars = (s.asset_ids || []).map((id) => {
        const a = assets.find((x) => x.id === id);
        const img = a && a.ref_images && a.ref_images.length
          ? `<img class="sb-avatar" src="/files/${encodeURI(a.ref_images[0])}" alt="">` : '';
        return `<span class="sb-avatar-pill" data-goto-asset="${id}">${img}<span>${escapeHtml(a ? a.name : `#${id}`)}</span></span>`;
      }).join('');
      const transText = s.transition === 'crossfade' ? '叠化' : (s.transition === 'fade_black' ? '黑场' : '');
      const hasTrim = Number(s.trim_in_ms || 0) > 0 || Number(s.trim_out_ms || 0) > 0;
      const statusHtml = latest
        ? `<span class="chip ${jobTone(latest.status)}">${escapeHtml(publicStatus(latest.status))}</span>`
        : '<span class="chip gray">未提交</span>';
      return `<article class="sb-card" data-sid="${s.id}">
        <div class="sb-card-thumb">
          ${thumbHtml}
          <span class="sb-card-seq">#${String(s.seq).padStart(3, '0')}</span>
          <span class="sb-card-dur">${s.duration}s${hasTrim ? ' · ✂' : ''}</span>
        </div>
        <div class="sb-card-body">
          <div class="sb-card-title" title="${escapeHtml(s.summary)}">${escapeHtml(s.summary)}</div>
          <div class="sb-card-badges">
            ${statusHtml}
            ${s.source_stale ? '<span class="chip amber">源已变</span>' : ''}
            ${s.shot_size ? `<span class="chip plain">${escapeHtml(s.shot_size)}</span>` : ''}
            ${s.camera_move ? `<span class="chip plain">${escapeHtml(s.camera_move)}</span>` : ''}
            ${transText ? `<span class="chip blue">${transText}</span>` : ''}
          </div>
          ${avatars ? `<div class="sb-avatar-stack">${avatars}</div>` : '<span class="t-dim">未绑定角色／场景资产</span>'}
        </div>
        <div class="sb-card-actions">
          <div class="row">
            ${canWrite ? `<button class="btn xs" data-move-shot="${s.id}" data-dir="up" ${idx === 0 ? 'disabled' : ''} title="上移">↑</button>
            <button class="btn xs" data-move-shot="${s.id}" data-dir="down" ${idx === shots.length - 1 ? 'disabled' : ''} title="下移">↓</button>
            <button class="btn xs" data-dup-shot="${s.id}" title="复制">复制</button>
            <button class="btn xs" data-edit-shot="${s.id}">编辑</button>` : ''}
            <button class="btn xs" data-shot-wb="${s.id}">工作台</button>
            ${canSubmit ? `<button class="btn xs primary" data-gen-shot="${s.id}">生成</button>` : ''}
          </div>
          ${canWrite ? `<button class="btn xs danger" data-del-shot="${s.id}">删除</button>` : ''}
        </div>
      </article>`;
    }).join('');

    return `
    <section class="view on">
      <div class="page-head">
        <h1>创作中心</h1>
        <p>分镜表 · ${escapeHtml(project.name)} / ${escapeHtml(current.title)}</p>
        <div class="right"><span class="chip plain">${shots.length} 镜 · 共 ${formatTotalDuration(totalSec)}</span>${subRow}</div>
      </div>

      <div id="shots-split" class="as-split">
        <div class="card tree">
          <div class="grp">创作单元 · 建与删都在这一栏</div>
          ${epList}
          ${createEp}
        </div>

        <div class="work-main-wrap${refDrawer.open ? ' has-ref' : ''}" id="shot-work-wrap">
        <div class="card">
          <div class="card-head">
            <h2>分镜</h2><span class="sub">一镜一行；提交作业去生成中心</span>
            <div class="right">
              <div class="sb-view-toggle" role="group" aria-label="分镜视图切换">
                <button type="button" class="btn xs${shotViewMode === 'table' ? ' on' : ''}" data-shot-view="table">紧凑表格</button>
                <button type="button" class="btn xs${shotViewMode === 'grid' ? ' on' : ''}" data-shot-view="grid">故事板画廊</button>
              </div>
              <button type="button" class="btn sm${refDrawer.open ? ' primary' : ''}" id="shot-ref-toggle" title="右侧同屏对照本集剧本或小说原稿">对照剧本</button>
              ${canWrite ? '<button class="btn sm primary" id="shot-new">新建镜头</button>' : ''}
              ${canWrite ? `<button class="btn sm" id="ep-rename" data-ep-title="${escapeHtml(current.title)}">改集名</button>` : ''}
              <span class="sub">本集状态</span>
              <select id="ep-status" class="ctl sm u-w-auto"
                      title="改成「定稿」后，项目中心那一页的进度会跟着走">
                ${Object.entries(EP_STATUS).map(([key, [text]]) => `
                  <option value="${key}"${key === current.status ? ' selected' : ''}>${text}</option>`).join('')}
              </select>
            </div>
          </div>
          ${canWrite && shots.length && shotViewMode === 'table' ? `
          <div class="shot-batch-bar" id="shot-batch-bar" ${selectedShotIds.size ? '' : 'hidden'}>
            <span class="chip blue" id="shot-batch-count">已选 ${selectedShotIds.size} 镜</span>
            <button type="button" class="btn xs" id="shot-batch-clear">取消</button>
            <input class="ctl sm" id="shot-batch-style" list="shot-style-list" placeholder="批量设风格（如 日漫赛璐璐）">
            <datalist id="shot-style-list"><option value="日漫赛璐璐"><option value="新海诚光影"><option value="水墨国风"><option value="赛博朋克"><option value="电影写实"></datalist>
            <button type="button" class="btn sm" id="shot-batch-apply-style">应用风格</button>
            <select class="ctl sm" id="shot-batch-asset">
              <option value="">追加绑定资产…</option>
              ${assets.map((a) => `<option value="${a.id}">${escapeHtml(ASSET_KIND_LABELS[a.kind] || a.kind)} · ${escapeHtml(a.name)}</option>`).join('')}
            </select>
            <button type="button" class="btn sm" id="shot-batch-add-asset">追加绑定</button>
            <button type="button" class="btn sm" id="shot-batch-merge-spec" title="把已选镜头的景别／运镜／风格并进各自提示词">并入提示词</button>
          </div>` : ''}
          ${assetErr ? errorLine('资产名单', assetErr) : ''}
          ${jobErr ? errorLine('作业状态', jobErr) : ''}
          ${shotErr ? errorBox('这一集的镜头', shotErr) : shots.length ? (shotViewMode === 'grid' ? `
          <div class="sb-grid">${shotCards}</div>` : `
          <div class="table-wrap">
            <table>
            <thead><tr>${canWrite ? '<th><input type="checkbox" id="shot-pick-all" aria-label="全选镜头"></th>' : ''}<th>镜号</th><th>内容 / 提示词</th><th>引用资产</th>
              <th class="r">时长</th><th>作业</th><th class="r"></th></tr></thead>
            <tbody>${shotRows}</tbody>
            </table>
            </div>`) : `
            <div class="empty">
            <div class="empty-t">这一集还没有镜头</div>
            <p>一镜一行，内容与提示词可以在同一张表里编辑；资产只选引用。</p>
            ${canWrite ? '<p><button class="btn primary" id="shot-new-empty">新建第一镜</button></p>' : ''}
            </div>`}

          <div class="card-body u-card-foot">
            <p class="hint u-text-left u-m-0">
            提示词留空时，生成用内容那一栏；引用资产只读，点名字到资产中心。
            </p>
          </div>
        </div>
        ${refDrawerHtml('对照剧本')}
        </div>
      </div>
            作业状态由队列说了算，这一页只显示、不修改。
            </p>
          </div>
        </div>
      </div>

      ${shotModalHtml()}
      ${renameEpisodeModal()}
    </section>`;
}

function mountShots(root) {
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  bindRetryButtons(root, refresh);

    // 页内切换器与侧栏二级标签写同一个下标，两处永远同步
    bindSubChips(root, (i) => { setSub('writing', i); refresh(); });

    root.querySelectorAll('[data-pick]').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.closest('button')) return;
        const id = Number(el.dataset.pick);
        if (id === selection.pickedEpisodeId && store.currentEpisodeId === id) return;
        selection.pickedEpisodeId = id;
        void store.selectEpisode(id);
      });
    });

    /* ---------- 集：建、改名与删（Episode 的东家就是这一页） ---------- */
    const epTitle = root.querySelector('#ep-title');
    const epBtn = root.querySelector('#ep-create');
    if (epBtn) {
      const createEpisode = async () => {
        const title = epTitle.value.trim();
        if (!title) { epTitle.focus(); return; }
        let created = null;
        const ok = await run('新建', async () => {
          created = await api.createEpisode(store.currentId, title);
          await store.loadEpisodes(store.currentId);
        }, { btn: epBtn });
        if (!ok) return;
        if (created) {
          selection.pickedEpisodeId = created.id;
          await store.selectEpisode(created.id);
        } else {
          refresh();
        }
      };
      epBtn.addEventListener('click', createEpisode);
      epTitle.addEventListener('keydown', (e) => { if (e.key === 'Enter') createEpisode(); });
    }

    bindRenameEpisodeModal(
      root,
      '#ep-rename',
      () => selection.pickedEpisodeId,
      refresh,
    );

    root.querySelectorAll('[data-del-ep]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const delId = Number(btn.dataset.delEp);
        const n = Number(btn.dataset.shots);
        // 原来用原生 confirm()：样式跟两套主题脱节，而且"删一集"和"知道了"
        // 长得一模一样。危险操作统一走自绘弹窗（util.confirmDanger）
        const sure = await confirmDanger({
          title: '删除创作单元',
          // 这一集带走的不止镜头：挂在它名下的稿件（正文会从工作区摘掉，
          // 但**留在 Git 历史里**）、合成记录与产线运行一起没。
          // 作业与产物不跟着删（job.episode_id 是 SET NULL），别集看得见的片子还在。
          body: `确定删除 <b>${escapeHtml(btn.dataset.label)}</b>？`
              + `它下面 <b>${n}</b> 条镜头、这一集的稿件、合成与产线运行会一起没，`
              + `此操作不可撤销。稿件正文会从工作区摘掉，历史里还找得回；`
              + `已跑的作业与产物留在项目里。`,
          okText: '删除',
        });
        if (!sure) return;
        const ok = await run('删除', async () => {
          await api.deleteEpisode(delId);
          await store.loadEpisodes(store.currentId);
        });
        if (!ok) return;
        // 删的正是当前选中那集时，同步切到剩余第一集（或 null）
        if (delId === selection.pickedEpisodeId) {
          selection.pickedEpisodeId = store.episodes[0]?.id ?? null;
          await store.selectEpisode(selection.pickedEpisodeId);
        } else {
          refresh();
        }
      });
    });

    // 本集状态：改完要顺手重拉项目列表，否则项目中心那一格的"已定稿 N/M 集"
    // 会停在旧数字上——它是 /api/projects 聚合出来的，不是本地能推出来的
    const epStatus = root.querySelector('#ep-status');

    mountRefDrawer(root, {
      wrapSelector: '#shot-work-wrap',
      toggleSelector: '#shot-ref-toggle',
      preferredKind: 'script',
      episodeId: selection.pickedEpisodeId,
    });

    const batchBar = root.querySelector('#shot-batch-bar');
    const batchCount = root.querySelector('#shot-batch-count');
    const pickAll = root.querySelector('#shot-pick-all');
    const rowPicks = [...root.querySelectorAll('.shot-pick')];
    const syncBatchBar = () => {
      if (batchCount) batchCount.textContent = `已选 ${selectedShotIds.size} 镜`;
      if (batchBar) batchBar.hidden = selectedShotIds.size === 0;
      if (pickAll) {
        pickAll.checked = rowPicks.length > 0 && rowPicks.every((c) => c.checked);
        pickAll.indeterminate = selectedShotIds.size > 0 && !pickAll.checked;
      }
    };
    syncBatchBar();
    pickAll?.addEventListener('change', (e) => {
      const on = e.target.checked;
      rowPicks.forEach((chk) => {
        chk.checked = on;
        const sid = Number(chk.dataset.pickShot);
        if (on) selectedShotIds.add(sid);
        else selectedShotIds.delete(sid);
      });
      syncBatchBar();
    });
    rowPicks.forEach((chk) => {
      chk.addEventListener('change', (e) => {
        const sid = Number(e.target.dataset.pickShot);
        if (e.target.checked) selectedShotIds.add(sid);
        else selectedShotIds.delete(sid);
        syncBatchBar();
      });
    });
    root.querySelector('#shot-batch-clear')?.addEventListener('click', () => {
      selectedShotIds.clear();
      rowPicks.forEach((chk) => { chk.checked = false; });
      syncBatchBar();
    });
    const runBatchUpdate = async (label, btn, buildPatch) => {
      const targets = shotCache.shots.filter((s) => selectedShotIds.has(s.id));
      if (!targets.length) return;
      let changed = 0;
      const ok = await run(label, async () => {
        for (const s of targets) {
          const patch = buildPatch(s);
          if (!patch) continue;
          await api.updateShot(s.id, shotUpdatePayload(s, patch));
          changed += 1;
        }
      }, { btn });
      if (!ok) return;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: changed ? `${label}完成：已更新 ${changed} 镜` : '所选镜头无需更新', kind: 'ok' },
      }));
      if (changed) refresh();
    };
    root.querySelector('#shot-batch-apply-style')?.addEventListener('click', (e) => {
      const styleEl = root.querySelector('#shot-batch-style');
      const style = styleEl?.value.trim() || '';
      if (!style) { styleEl?.focus(); return; }
      void runBatchUpdate('批量设风格', e.currentTarget, () => ({ style }));
    });
    root.querySelector('#shot-batch-add-asset')?.addEventListener('click', (e) => {
      const assetEl = root.querySelector('#shot-batch-asset');
      const aid = Number(assetEl?.value || 0);
      if (!aid) { assetEl?.focus(); return; }
      void runBatchUpdate('批量追加资产', e.currentTarget, (s) => {
        if ((s.asset_ids || []).includes(aid)) return null;
        return { asset_ids: [...(s.asset_ids || []), aid] };
      });
    });
    root.querySelector('#shot-batch-merge-spec')?.addEventListener('click', (e) => {
      void runBatchUpdate('批量并入提示词', e.currentTarget, (s) => {
        const merged = mergeShotSpecsToPrompt(s.prompt, s);
        return merged === (s.prompt || '').trim() ? null : { prompt: merged };
      });
    });
    epStatus?.addEventListener('change', async () => {
      const ok = await run('改状态', async () => {
        await api.setEpisodeStatus(selection.pickedEpisodeId, epStatus.value);
        await store.load();
      });
      if (ok) refresh();
    });
    bindShotEditor(root, refresh, shotCache);
    root.querySelectorAll('[data-shot-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        shotViewMode = btn.dataset.shotView === 'grid' ? 'grid' : 'table';
        refresh();
      });
    });
    root.querySelectorAll('[data-move-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.moveShot);
        const dir = btn.dataset.dir;
        const ids = (shotCache.shots || []).map((s) => s.id);
        const idx = ids.indexOf(id);
        const targetIdx = dir === 'up' ? idx - 1 : idx + 1;
        if (idx < 0 || targetIdx < 0 || targetIdx >= ids.length) return;
        [ids[idx], ids[targetIdx]] = [ids[targetIdx], ids[idx]];
        const ok = await run('调整镜序', () => api.reorderShots(selection.pickedEpisodeId, ids), { btn });
        if (ok) refresh();
      });
    });

    root.querySelectorAll('[data-dup-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.dupShot);
        const ok = await run('复制镜头', () => api.duplicateShot(id), { btn });
        if (!ok) return;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '已复制到下一镜', kind: 'ok' },
        }));
        refresh();
      });
    });

    // 分镜 → 生成中心：把项目/集/镜/提示词一次交棒，不在这一页开第二个提交框。
    // 走 navstate 的一次性草稿而不是地址栏参数：刷新后不应该再弹一次。
    // 0037：一镜的生产档案。走 openDetail 而不是自己拼地址——
    // 它负责把 `#shot/a123` 写进地址栏，刷新与粘贴都回得到同一镜。
    root.querySelectorAll('[data-shot-wb]').forEach((btn) => {
      btn.addEventListener('click', () => openDetail('shot', Number(btn.dataset.shotWb)));
    });
    root.querySelectorAll('[data-gen-shot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const shot = shotCache.shots.find((s) => s.id === Number(btn.dataset.genShot));
        setJobPrefill({
          projectId: store.currentId,
          episodeId: selection.pickedEpisodeId,
          shotId: Number(btn.dataset.genShot),
          capability: 'video',
          // 镜头视频就是 `shot_video` 这个场景（键定死在 0035 的种子里）。
          // 带上它，提交框才会把"这个场景谁可能行、别的为什么不行"摆出来。
          sceneKey: 'shot_video',
          prompt: shot ? ((shot.prompt || '').trim() || shot.summary) : '',
          params: shot ? {
            image: shot.first_frame_image || '',
            last_frame_image: shot.last_frame_image || '',
          } : undefined,
          requireReferenceImage: Boolean(shot?.first_frame_image || shot?.last_frame_image),
          requireLastFrame: Boolean(shot?.last_frame_image),
        });
        window.dispatchEvent(new CustomEvent('app:go', { detail: 'generate' }));
      });
    });

    root.querySelectorAll('[data-del-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(await confirmDanger({ title: '删除镜头',
                                   body: '这一镜的内容、提示词与引用都会一起删掉。',
                                   okText: '删除' }))) return;
        // 同 assets.js：不包 run() 的话后端拒绝=静默，页面还照样刷新成"已删除"
        const ok = await run('删镜头', () => api.deleteShot(Number(btn.dataset.delShot)));
        if (!ok) return;
        refresh();
      });
    });

    /* ---------- 资产引用：只读 chip，点它去资产详情 ---------- */
    root.querySelectorAll('[data-goto-asset]').forEach((chip) => {
      chip.addEventListener('click', () => {
        // 这里曾经写的是 `setSub('assets', {character:1, scene:2, prop:3})`——
        // 那是 v0.97 之前"二级导航＝类型"的写法。v0.98 起这一层是**工作区**
        // （0 资产库／1 资产创作／2 文本提取），同一份下标两种含义的结果是：
        // 点角色跳到资产创作、点道具被钳到文本提取，而人只想看这条资产是谁。
        const id = Number(chip.dataset.gotoAsset);
        setSub('assets', 0);
        setParam('assets', id);
        window.dispatchEvent(new CustomEvent('app:go', { detail: 'assets' }));
      });
    });
}

export { renderShots, mountShots };
