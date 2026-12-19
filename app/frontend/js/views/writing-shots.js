import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { bindShotSearch, shotSearch, batchPreview } from '../workspace/shot-selection.js';
import { indexShots, thumbnail } from '../workspace/board.js';
import { canUseDesktop, desktopStart } from '../workspace/session.js';
import { renderView } from '../router.js';
import { gotoEntry } from '../goto.js';
import { bindShotActions, shotActions, shotNumber } from './writing-shot-actions.js';
import { bindContinuity, continuityButton } from '../continuity.js';
import { bindBatchMedia } from './writing-batch-media.js';
import { openKeyframeBoard } from '../keyframe-board.js';
import { bindSceneReferences } from './writing-scene-refs.js';
import { frameUrl } from '../ui/media-url.js';
import { mediaThumb } from '../ui/collection.js';
import { clipSeconds } from '../cut-player.js';
import { patchShot } from '../shot-edit.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { bindRetryButtons, errorBox, escapeHtml, errorLine, bindSubChips, run, confirmDanger, mergeShotSpecsToPrompt } from '../util.js';
import { getParam } from '../navstate.js';
import { bindShotJobHistory, shotJobDialog, shotJobStatus, shotJobThumbnail } from './writing-shot-jobs.js';
import { writingPath, bindRowKeys } from '../workspace/writing-path.js';
import { refDrawerHtml, mountRefDrawer } from './writing-references.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { shotModalHtml, bindShotEditor } from './writing-shot-editor.js';
import { renameEpisodeModal } from './writing-modals.js';
import { bindRenameEpisodeModal } from './writing-shared.js';

let selectedShotIds = new Set();
let batchReport = null;
let selectionOwner;

// 分镜与资产在同一轮渲染中取得，作业摘要随镜头返回。
// 放在模块级是给 mount（）用——render 与 mount 是两次调用，靠 DOM 传对象
// 会把数据塞进 dataset；每次 render 整体覆盖，不跨项目残留。
let pendingShots = { episodeId: null, shots: [], assets: [] };
let shotViewMode = 'table';

function formatTotalDuration(totalSec) {
  const sec = Math.max(0, Math.round(Number(totalSec || 0)));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem ? `${min} 分 ${rem} 秒` : `${min} 分钟`;
}

// 集状态。这一列 0004 建表时就有，但一直没有写入口；项目中心的
// "已定稿 N/M 集"就是它的聚合，所以入口放在这里——集的东家是创作中心
const EP_STATUS = { draft: ['草稿', 'gray'], active: ['在产', 'blue'], done: ['定稿', 'green'] };

/* =======================================================================
   分镜：一集一套（原有那页，一字不动地搬在下面）
   ======================================================================= */

async function renderShots(tab, subRow, { signal, clearDetail }) {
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
        api.episodes(project.id, { signal }).then((v) => [v, null], (e) => [[], e]),
        (store.can('asset:read') ? api.assets(project.id, undefined, 'all', { signal, includeForms: preparation() }) : Promise.resolve([])).then((v) => [v, null], (e) => [[], e]),
      ]);
      [episodes, epErr] = epPair;
      [assets, assetErr] = assetPair;
    }
    if (signal?.aborted || project.id !== store.currentId) return '';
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

    store.updateEpisodes(project.id, episodes);
    if (!episodes.length) {
      pendingShots = { episodeId: null, shots: [], assets: [] };
      return `<section class="view on">
        <div class="page-head"><h1>创作中心</h1><p>分镜表</p></div>
        ${writingPath(tab)}
        <div class="card">
          <div class="empty">
            <div class="empty-t">还没有集</div>
            <p>分镜挂在集下面，一集一套剧本与分镜。先建第一集。</p>
          </div>
          ${createEp}
        </div>
      </section>`;
    }

    // 旧的 #writing/2/a集号 深链仍可用。普通进入优先使用顶栏当前集，缺省选第一集。
    const focus = getParam('writing');
    const current = episodes.find(e => e.id === Number(focus)) || store.currentEpisode || episodes[0];
    if (!(await store.commitEpisode(current.id))) {
      return `<section class="view on"><div class="card">${errorBox('分镜表', new Error('未能切换到这一集，请重试。'))}</div></section>`;
    }
    if (signal?.aborted || project.id !== store.currentId) return '';
    if (focus) clearDetail?.();
    const canWrite = store.can('doc:write');
    const canSubmit = store.can('job:submit');

    const canReadJobs = store.can('job:read');
    const [shots, shotErr] = await api.shots(current.id, { includeJobs: canReadJobs, signal })
      .then((rows) => [rows, null], (error) => [[], error]);
    if (signal?.aborted) return '';
    const jobErr = canReadJobs && shots.some((shot) => !shot.job_summary)
      ? new Error('作业摘要暂时不可用，请重试。') : null;
    pendingShots = { episodeId: current.id, episode: current, project, shots, assets, assetError: !!assetErr };

    const epList = episodes.map((e) => {
      const [label, tone] = EP_STATUS[e.status] || [escapeHtml(e.status), 'gray'];
      return `
      <div class="t ${e.id === current.id ? 'on' : ''}" data-pick="${e.id}">
        第 ${e.seq} 集 · ${escapeHtml(e.title)}
        <span class="chip ${tone}" title="本集状态，改它用右侧的下拉">${label}</span>
        <span class="t-dim u-float-r">${e.shot_count} 镜
          ${canWrite ? `<button class="btn sm danger" data-del-ep="${e.id}"
                  data-label="第 ${e.seq} 集「${escapeHtml(e.title)}」"
                  data-shots="${e.shot_count}">删</button>` : ''}
        </span>
      </div>`;
    }).join('');

    const byAsset = new Map(assets.map(a => [a.id, a]));
    const formFor = (asset, shot) => asset?.library_forms?.find(f => shot.variant_ids?.includes(f.id));
    const imageFor = (asset, shot) => (formFor(asset, shot) || asset)?.ref_images?.[0];
    const assetChip = (id, shot, avatar = false) => {
      const asset = byAsset.get(id);
      const name = asset ? asset.name : `#${id}`;
      if (pilot && asset && store.can('asset:read')) {
        const form = formFor(asset, shot);
        const title = '查看参考图 · ' + name + (form ? ' · ' + form.name : '');
        const img = avatar ? mediaThumb(frameUrl(imageFor(asset, shot), true), '') : '';
        return `<button type="button" class="${avatar ? 'sb-avatar-pill':'chip plain shot-asset'}"
          data-ref-asset="${id}" data-ref-form="${form?.id || 0}" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}">
          ${img}<span>${escapeHtml(name)}</span></button>`;
      }
      const kind = asset ? asset.kind_label : '资产';
      const scope = asset && asset.project_id === null ? ' · 全局' : '';
      return `<span class="chip plain shot-asset" data-goto-asset="${id}"
                    title="${escapeHtml(kind + scope + '：到资产中心查看，不在这一页改')}">
                ${escapeHtml(name)}</span>`;
    };

    const nextOwner = preparationScope();
    if (selectionOwner !== nextOwner || !canWrite) {
      selectedShotIds.clear();
      batchReport = null;
      selectionOwner = nextOwner;
    }
    const pilot = preparation();
    const screen = s => pilot && canUseDesktop(store) && canReadJobs
      ? `<button type="button" class="btn sm prep-watch" data-screen-shot="${s.id}">看样片</button>` : '';
    const validIds = new Set(shots.map((s) => s.id));
    selectedShotIds = new Set([...selectedShotIds].filter((id) => validIds.has(id)));
    const totalSec = shots.reduce((acc, s) => acc + Number(s.duration || 0), 0);

    const sortable = canWrite && shots.length > 1;
    const shotRows = shotViewMode === 'table' ? shots.map((s) => `
      <tr data-sid="${s.id}">
        ${canWrite ? `<td class="shot-select"><input type="checkbox" class="shot-pick" data-pick-shot="${s.id}" ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"></td>` : ''}
        <td class="shot-seq mono t-dim">${shotNumber(s, sortable)}</td>
        <td class="shot-copy">
          <div class="shot-summary">${escapeHtml(s.summary)}</div>
          ${s.prompt ? `<div class="t-desc shot-prompt" title="${escapeHtml(s.prompt)}">
            ${escapeHtml(s.prompt)}</div>` : ''}
        </td>
        <td class="shot-bindings">${s.asset_ids.length
          ? s.asset_ids.map(id => assetChip(id, s)).join(' ')
            + (s.variant_ids && s.variant_ids.length
              ? `<div class="t-dim">${escapeHtml(s.variant_ids
                .map((vid) => (s.variant_labels || {})[vid] || `#${vid}`).join(' · '))}</div>`
              : '')
          : '<span class="t-dim">—</span>'}</td>
        <td class="num">${clipSeconds(s.duration * 1000)}</td>
        <td class="shot-jobs">${shotJobStatus(s, canReadJobs)}</td>
        <td class="shot-commands">${screen(s)}${shotActions(s, canWrite, canSubmit)}</td>
      </tr>`).join('') : '';

    const shotCards = shotViewMode === 'grid' ? shots.map((s) => {
      const fallbackRef = (s.asset_ids || []).map(id => imageFor(byAsset.get(id),s)).find(Boolean) || '';
      const thumbHtml = pilot ? thumbnail({ ...s, first_frame_image: s.first_frame_image || s.last_frame_image || fallbackRef })
        : shotJobThumbnail(s, fallbackRef);
      const avatars = (s.asset_ids || []).map((id) => {
        const a = byAsset.get(id);
        if (pilot) return assetChip(id, s, true);
        const img = mediaThumb(frameUrl(a?.ref_images?.[0],true), '');
        return `<span class="sb-avatar-pill" data-goto-asset="${id}">${img}<span>${escapeHtml(a ? a.name : `#${id}`)}</span></span>`;
      }).join('');
      const transText = s.transition === 'crossfade' ? '叠化' : (s.transition === 'fade_black' ? '黑场' : '');
      const hasTrim = Number(s.trim_in_ms || 0) > 0 || Number(s.trim_out_ms || 0) > 0;
      return `<article class="sb-card" data-sid="${s.id}">
        <div class="sb-card-thumb">
          ${thumbHtml}
          <span class="sb-card-seq">${shotNumber(s, sortable)}</span>
          <span class="sb-card-dur">${clipSeconds(s.duration * 1000)}${hasTrim ? ' · ✂' : ''}</span>
        </div>
        <div class="sb-card-body">
          ${pilot && canWrite ? `<label class="prep-shot-check"><input type="checkbox" data-pick-shot="${s.id}"
            ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"> 选择</label>` : ''}
          <div class="sb-card-title" title="${escapeHtml(s.summary)}">${escapeHtml(s.summary)}</div>
          <div class="sb-card-badges">
            ${shotJobStatus(s, canReadJobs)}
            ${s.shot_size ? `<span class="chip plain">${escapeHtml(s.shot_size)}</span>` : ''}
            ${s.camera_move ? `<span class="chip plain">${escapeHtml(s.camera_move)}</span>` : ''}
            ${transText ? `<span class="chip blue">${transText}</span>` : ''}
          </div>
          ${avatars ? `<div class="sb-avatar-stack">${avatars}</div>` : '<span class="t-dim">尚未绑定资产</span>'}
        </div>
        <div class="sb-card-actions">${screen(s)}${shotActions(s, canWrite, canSubmit)}</div>
      </article>`;
    }).join('') : '';

    const episodeTools = `<div class="wr-episode-tools">
      ${canWrite ? `<button class="btn sm" id="ep-rename" data-ep-title="${escapeHtml(current.title)}">改集名</button>` : ''}
      ${canWrite ? `<span class="sub">本集状态</span>
      <select id="ep-status" aria-label="本集状态" class="ctl sm u-w-auto"
              title="改成「定稿」后，项目中心那一页的进度会跟着走">
        ${Object.entries(EP_STATUS).map(([key, [text]]) => `
          <option value="${key}"${key === current.status ? ' selected' : ''}>${text}</option>`).join('')}
      </select>` : `<span class="chip plain">${escapeHtml(EP_STATUS[current.status]?.[0] || current.status)}</span>`}
    </div>`;

    return `
    <section class="view on">
      <div class="page-head">
        <h1>创作中心</h1>
        <p>分镜表 · ${escapeHtml(project.name)} / ${escapeHtml(current.title)}</p>
        <div class="right"><span class="chip plain">${shots.length} 镜 · 共 ${formatTotalDuration(totalSec)}</span>${subRow}</div>
      </div>

      ${writingPath(tab, { episodeTools })}
      <div id="shots-split" class="as-split">
        <div class="card tree">
          <div class="grp">创作单元</div>
          ${epList}
          ${createEp}
        </div>

        <div class="work-main-wrap" id="shot-work-wrap">
        <div class="card shot-list-panel">
          <div class="card-head">
            <h2>分镜</h2>
            <div class="right">
              ${shots.length && canUseDesktop(store) ? '<button type="button" class="btn sm" data-desktop-start>桌面工作区 · 试用</button>' : ''}
              <div class="sb-view-toggle" role="group" aria-label="分镜视图切换">
                <button type="button" class="btn xs${shotViewMode === 'table' ? ' on' : ''}" data-shot-view="table">紧凑表格</button>
                <button type="button" class="btn xs${shotViewMode === 'grid' ? ' on' : ''}" data-shot-view="grid">故事板画廊</button>
              </div>
              ${canReadJobs && shots.length > 1 ? continuityButton : ''}
              ${canWrite && store.can('doc:read') && shots.length
                ? '<button type="button" class="btn sm" id="shot-keyframe-board" aria-haspopup="dialog">统一关键帧</button>' : ''}
              ${canSubmit && shots.length
                ? '<button type="button" class="btn sm" id="shot-batch-media" aria-haspopup="dialog">批量匹配视频</button>' : ''}
              ${pilot ? '' : `<button type="button" class="btn sm" id="shot-ref-toggle" title="右侧同屏对照本集剧本或小说原稿">对照剧本</button>`}
              ${canWrite && store.can('asset:read') && store.pilotEnabled('scene_refs') && shots.length
                ? '<button type="button" class="btn sm" id="shot-scene-refs">场景参考</button>' : ''}
              ${canWrite ? '<button class="btn sm primary" id="shot-new">新建镜头</button>' : ''}
              ${pilot ? '' : episodeTools}
            </div>
          </div>
          <div class="shot-order-hint hint">
            ${sortable ? '<span>拖动镜号调序，也可点镜号或按 Alt + ↑ / ↓</span>' : ''}
            <span id="shot-order-status" role="status"></span>
          </div>
          ${pilot && shots.length ? shotSearch(shotViewMode === 'grid', canWrite) : ''}
          ${canWrite && shots.length && (pilot || shotViewMode === 'table') ? `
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
          <div class="sb-grid" data-shot-list="grid">${shotCards}</div>` : `
          <div class="table-wrap" data-shot-list="table">
            <table aria-label="本集分镜">
            <thead><tr>${canWrite ? '<th class="shot-select"><label><input type="checkbox" id="shot-pick-all" aria-label="全选镜头"><span>全选</span></label></th>' : ''}<th>镜号</th><th>内容 / 提示词</th><th>引用资产</th>
              <th class="r">时长</th><th>作业</th><th class="r">操作</th></tr></thead>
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
      ${canWrite ? '<div class="row-menu" id="shot-list-menu" role="menu" hidden></div>' : ''}
      ${canReadJobs ? shotJobDialog : ''}
      ${shotModalHtml()}
      ${renameEpisodeModal()}
    </section>`;
}

function mountShots(root, signal) {
  // 旧页面尚未卸载时，编辑与排序仍绑定屏幕上这一集，不能串到在途的新集。
  const shotCache = pendingShots;
  const projectId = store.currentId;
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  bindRetryButtons(root, refresh);
  root.querySelectorAll('[data-screen-shot]').forEach(b => b.onclick = () => {
    if (!canUseDesktop(store) || selectionOwner !== preparationScope() || shotCache.episodeId !== store.currentEpisodeId) return;
    const id = Number(b.dataset.screenShot);
    const desktop = desktopStart(store);
    desktop.board.query = localPosition('editShots').query || '';
    indexShots(desktop.board, shotCache.shots);
    desktop.id = 'shot';
    desktop.shot = id;
    localPosition('editShots').focus = id;
    void renderView('shot', { project: projectId, episode: shotCache.episodeId, param: id, desktop });
  });
  root.querySelector('[data-desktop-start]')?.addEventListener('click', () => {
    if (canUseDesktop(store) && projectId === store.currentId && shotCache.episodeId === store.currentEpisodeId) {
      void renderView('writing', { sub: 2, param: undefined, desktop: desktopStart(store) });
    }
  });

    // 页内切换器与侧栏二级标签写同一个下标，两处永远同步
    bindSubChips(root, sub => gotoEntry({ module: 'writing', sub }));

    root.querySelectorAll('[data-pick]').forEach((el) => {
      if (preparation()) bindRowKeys(el);
      el.addEventListener('click', (e) => {
        if (e.target.closest('button')) return;
        const id = Number(el.dataset.pick);
        if (id === shotCache.episodeId && store.currentEpisodeId === id) return;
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
        const project = store.currentId;
        const ok = await run('新建', async () => {
          created = await api.createEpisode(project, title);
          await store.loadEpisodes(project);
        }, { btn: epBtn });
        if (!ok || !epBtn.isConnected || project !== store.currentId) return;
        if (created) {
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
      () => shotCache.episodeId,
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
        const project = store.currentId;
        const ok = await run('删除', async () => {
          await api.deleteEpisode(delId);
          await store.loadEpisodes(project);
        });
        if (!ok || !btn.isConnected || project !== store.currentId) return;
        // 删的正是当前选中那集时，同步切到剩余第一集（或 null）
        if (delId === shotCache.episodeId) {
          await store.selectEpisode(store.episodes[0]?.id ?? null);
        } else {
          refresh();
        }
      });
    });

    // 本集状态：改完要顺手重拉项目列表，否则项目中心那一格的"已定稿 N/M 集"
    // 会停在旧数字上——它是 /api/projects 聚合出来的，不是本地能推出来的
    const epStatus = root.querySelector('#ep-status');

    const newShot = bindShotEditor(root, refresh, shotCache, signal);
    const references = mountRefDrawer(root, {
      newShot,
      wrapSelector: '#shot-work-wrap',
      toggleSelector: '#shot-ref-toggle',
      preferredKind: 'script', signal, shotCache,
      episodeId: shotCache.episodeId,
    });

    const batchBar = root.querySelector('#shot-batch-bar');
    if (batchBar && batchReport?.episodeId === shotCache.episodeId) {
      const { style, assetId, failures, summary } = batchReport;
      const message = document.createElement('div');
      message.className = 'bar warn';
      message.id = 'shot-batch-report';
      message.setAttribute('role', 'alert');
      message.textContent = [summary, ...failures, '已重读本集，只勾选仍在表内的失败镜头。核对后可再次应用。'].join(' · ');
      batchBar.after(message);
      root.querySelector('#shot-batch-style').value = style;
      root.querySelector('#shot-batch-asset').value = assetId;
    }
    batchReport = null;
    const batchCount = root.querySelector('#shot-batch-count');
    const pickAll = root.querySelector('#shot-pick-all');
    const rowPicks = [...root.querySelectorAll('input[data-pick-shot]')];
    const syncBatchBar = () => {
      if (batchCount) batchCount.textContent = `已选 ${selectedShotIds.size} 镜`;
      if (batchBar) batchBar.hidden = selectedShotIds.size === 0;
      const visible = rowPicks.filter(box => !box.closest('[data-sid]').hidden);
      for (const box of rowPicks) {
        box.checked = selectedShotIds.has(Number(box.dataset.pickShot));
        box.closest('[data-sid]').classList.toggle('prep-picked', box.checked);
      }
      if (pickAll) {
        pickAll.disabled = !visible.length;
        pickAll.checked = visible.length > 0 && visible.every((c) => c.checked);
        pickAll.indeterminate = selectedShotIds.size > 0 && !pickAll.checked;
      }
    };
    syncBatchBar();
    bindShotSearch(root, shotCache.shots, selectedShotIds, syncBatchBar);
    if (preparation() && localPosition('editShots').focus) {
      const state = localPosition('editShots');
      const btn = root.querySelector('[data-screen-shot="' + state.focus + '"]');
      delete state.focus;
      requestAnimationFrame(() => {
        if (btn?.isConnected && !btn.closest('[data-sid]').hidden) {
          btn.focus({ preventScroll: true });
          btn.scrollIntoView({ block: 'nearest' });
        }
      });
    }
    pickAll?.addEventListener('change', (e) => {
      const on = e.target.checked;
      rowPicks.forEach((chk) => {
        if (chk.closest('[data-sid]').hidden) return;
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
      root.querySelector('#shot-batch-report')?.remove();
      rowPicks.forEach((chk) => { chk.checked = false; });
      syncBatchBar();
    });
    const runBatchUpdate = async (label, btn, buildPatch) => {
      const targets = shotCache.shots.filter((s) => selectedShotIds.has(s.id));
      if (!targets.length || !batchBar.isConnected || selectionOwner !== preparationScope()) return;
      const plan = targets.map(shot => ({ shot, fields: buildPatch(shot) }));
      if (preparation() && (!(await batchPreview(label, plan)) || !batchBar.isConnected
          || selectionOwner !== preparationScope() || targets.some(shot => !selectedShotIds.has(shot.id)))) return;
      const controls = [...rowPicks, pickAll, ...batchBar.querySelectorAll('button, input, select'),
        ...root.querySelectorAll('#prep-query,[data-query-clear],[data-shot-view]')].filter(Boolean);
      controls.forEach((el) => { el.disabled = true; });
      btn.setAttribute('aria-busy', 'true');
      const failures = [];
      const retry = new Set();
      let changed = 0;
      let skipped = 0;
      for (const { shot, fields } of plan) {
        if (!batchBar.isConnected || store.currentEpisodeId !== shotCache.episodeId) return;
        try {
          if (fields && await patchShot(shot, fields)) changed += 1;
          else skipped += 1;
        } catch (err) {
          if (err.status === 401) {
            controls.forEach((el) => { el.disabled = false; });
            btn.removeAttribute('aria-busy');
            return;
          }
          retry.add(shot.id);
          failures.push(`第 ${shot.seq} 镜 · ${err.message || '保存失败'}`);
        }
      }
      if (!batchBar.isConnected || store.currentEpisodeId !== shotCache.episodeId) return;
      const summary = `${label} · 已更新 ${changed} 镜，跳过 ${skipped} 镜，失败 ${retry.size} 镜`;
      selectedShotIds = retry;
      if (preparation() && !retry.size) {
        const state = localPosition('editShots');
        delete state.style;
        delete state.asset;
      }
      if (retry.size) {
        batchReport = { episodeId: shotCache.episodeId, summary, failures,
          style: root.querySelector('#shot-batch-style').value,
          assetId: root.querySelector('#shot-batch-asset').value };
      }
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: summary, kind: retry.size ? 'warn' : 'ok' },
      }));
      refresh();
    };
    root.querySelector('#shot-batch-apply-style')?.addEventListener('click', (e) => {
      const styleEl = root.querySelector('#shot-batch-style');
      const style = styleEl?.value.trim() || '';
      if (!style) { styleEl?.focus(); return; }
      void runBatchUpdate('批量设风格', e.currentTarget, s => s.style === style ? null : { style });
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
        await api.setEpisodeStatus(shotCache.episodeId, epStatus.value);
        await store.load();
      });
      if (ok) refresh();
    });
    root.querySelectorAll('[data-shot-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        shotViewMode = btn.dataset.shotView === 'grid' ? 'grid' : 'table';
        refresh();
      });
    });
    // 分镜 → 生成中心：把项目/集/镜/提示词一次交棒，不在这一页开第二个提交框。
    // 走 navstate 的一次性草稿而不是地址栏参数：刷新后不应该再弹一次。
    root.querySelectorAll('[data-shot-wb]').forEach((btn) => {
      btn.addEventListener('click', () => gotoEntry({ module: 'shot', shot_id: Number(btn.dataset.shotWb),
        project_id: projectId, episode_id: shotCache.episodeId }));
    });
    root.querySelectorAll('[data-gen-shot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const shot = shotCache.shots.find((s) => s.id === Number(btn.dataset.genShot));
        const jobPrefill = {
          projectId,
          episodeId: shotCache.episodeId,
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
        };
        gotoEntry({ module: 'generate', jobPrefill });
      });
    });

    // 桌面先在原地核图，经典视图保留原有详情入口。
    root.querySelectorAll('[data-ref-asset]').forEach(btn => {
      btn.onclick = () => references?.preview(Number(btn.dataset.refAsset), Number(btn.dataset.refForm));
    });
    root.querySelectorAll('[data-goto-asset]').forEach((chip) => {
      chip.addEventListener('click', () => {
        gotoEntry({ module: 'assets', sub: 0, asset_id: Number(chip.dataset.gotoAsset) });
      });
    });
  const stopContinuity = bindContinuity(root, { projectId: shotCache.project?.id,
    episodeId: shotCache.episodeId, episodeSeq: shotCache.episode?.seq });
  const stopMedia = bindBatchMedia(root, shotCache, refresh);
  const keyframes = new AbortController();
  root.querySelector('#shot-keyframe-board')?.addEventListener('click', () =>
    openKeyframeBoard(root, { episodeId: shotCache.episodeId, shotIds: [...selectedShotIds],
      signal: keyframes.signal }), { signal: keyframes.signal });
  const stopSceneRefs = bindSceneReferences(root, shotCache, selectedShotIds, refresh);
  const stopActions = bindShotActions(root, shotCache);
  const stopHistory = bindShotJobHistory(root, shotCache.episodeId);
  return () => {
    stopContinuity?.();
    stopMedia?.();
    keyframes.abort();
    stopSceneRefs?.();
    stopActions?.();
    stopHistory?.();
  };
}

export { renderShots, mountShots };
