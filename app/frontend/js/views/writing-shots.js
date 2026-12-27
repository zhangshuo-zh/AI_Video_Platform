import { fieldError } from '../ui/form-feedback.js';
import { cutReader, bindCutReader } from './writing-cut-reader.js';
import { preparation, preparationScope, localPosition } from '../workspace/preparation.js';
import { bindShotSearch, shotSearch } from '../workspace/shot-selection.js';
import { indexShots, thumbnail } from '../workspace/board.js';
import { canUseDesktop, desktopStart } from '../workspace/session.js';
import { renderView, refreshView } from '../router.js';
import { gotoEntry } from '../goto.js';
import { bindShotActions, shotActions, shotNumber } from './writing-shot-actions.js';
import { bindContinuity, continuityButton } from '../continuity.js';
import { bindBatchMedia } from './writing-batch-media.js';
import { openKeyframeBoard } from '../keyframe-board.js';
import { bindSceneReferences } from './writing-scene-refs.js';
import { frameUrl } from '../ui/media-url.js';
import { bindSelectionTools, selectionTools } from '../ui/selection-tools.js';
import { mediaThumb } from '../ui/collection.js';
import { clipSeconds } from '../cut-player.js';
import { bindStoryboardBatch } from './storyboard-batch.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { alertInfo, bindRetryButtons, errorBox, escapeHtml, errorLine, bindSubChips, run, confirmDanger } from '../util.js';
import { getParam } from '../navstate.js';
import { bindShotJobHistory, bindShotPreviews, shotJobDialog, shotJobStatus, shotJobThumbnail, shotReference } from './writing-shot-jobs.js';
import { writingPath, bindRowKeys } from '../workspace/writing-path.js';
import { refDrawerHtml, mountRefDrawer } from './writing-references.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { shotModalHtml, bindShotEditor } from './writing-shot-editor.js';
import { newDocModal, renameEpisodeModal } from './writing-modals.js';
import { bindNewDocument } from './writing-draft.js';
import { clearEditor } from './writing-state.js';
import { bindRenameEpisodeModal } from './writing-shared.js';

let selectedShotIds = new Set();
let selectionOwner;

// 分镜与资产在同一轮渲染中取得，作业摘要随镜头返回。
// 放在模块级是给 mount（）用——render 与 mount 是两次调用，靠 DOM 传对象
// 会把数据塞进 dataset；每次 render 整体覆盖，不跨项目残留。
let pendingShots = { episodeId: null, shots: [], assets: [] };
let shotViewMode = 'table';

function formatTotalDuration(totalSec) {
  const sec = Math.max(0, Math.round(totalSec * 1000) / 1000);
  if (sec < 60) return clipSeconds(sec * 1000);
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem ? `${min} 分 ${clipSeconds(rem * 1000)}` : `${min} 分钟`;
}

// 集状态。这一列 0004 建表时就有，但一直没有写入口；项目中心的
// "已定稿 N/M 集"就是它的聚合，所以入口放在这里——集的东家是创作中心
const EP_STATUS = { draft: ['草稿', 'gray'], active: ['在产', 'blue'], done: ['定稿', 'green'] };

/* =======================================================================
   分镜：一集一套（原有那页，一字不动地搬在下面）
   ======================================================================= */

async function renderShots(tab, subRow, { signal, clearDetail }) {
  const project = store.current;
    // 只交给这一次导航。若读列表时已离开，下一次普通进入不能再抢走焦点。
    const position = localPosition('editShots');
    const imported = position.imported;
    delete position.imported;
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
        (store.can('asset:read') ? api.assets(project.id, undefined, 'all', { signal, includeForms: true }) : Promise.resolve([])).then((v) => [v, null], (e) => [[], e]),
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
    const canWrite = store.can('doc:write');
    const createEp = canWrite ? `
      <div class="card-body u-bt u-pad-8">
        <div class="row u-gap-6">
          <input id="ep-title" class="ctl sm u-flex-1" aria-label="新集标题" aria-required="true" placeholder="${episodes.length ? '新集标题' : '新集标题（必填）'}">
          <button class="btn sm${episodes.length ? ' primary' : ''}" id="ep-create">${episodes.length ? '建一集' : '先建空白集'}</button>
        </div>
      </div>` : '';

    store.updateEpisodes(project.id, episodes);
    if (!episodes.length) {
      pendingShots = { episodeId: null, shots: [], assets: [] };
      return `<section class="view on writing-start">
        <div class="page-head"><h1>创作中心</h1><p>分镜表 · ${escapeHtml(project.name)}</p>
          ${preparation() ? '' : `<div class="right">${subRow}</div>`}</div>
        ${writingPath(tab)}
        <div class="card">
          <div class="empty">
            <div class="empty-t">还没有集</div>
            ${canWrite ? `<p>粘贴小说正文或导入 .txt、.md 文件，保存时再建集。已有剧本可切到「剧本改编」导入。</p>
              <button class="btn primary" type="button" id="doc-import">导入原稿并建集</button>`
              : '<p>有创作权限的成员建集后，就可以在这里查看分镜。</p>'}
          </div>
          ${createEp}
        </div>
        ${canWrite ? newDocModal(project.id) : ''}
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
    const canSubmit = store.can('job:submit');

    const canReadJobs = store.can('job:read');
    const [shots, shotErr] = await api.shots(current.id, { includeJobs: canReadJobs, signal })
      .then((rows) => [rows, null], (error) => [[], error]);
    if (signal?.aborted || project.id !== store.currentId || current.id !== store.currentEpisodeId) return '';
    const jobErr = canReadJobs && shots.some((shot) => !shot.job_summary)
      ? new Error('作业摘要暂时不可用，请重试。') : null;
    pendingShots = { episodeId: current.id, episode: current, project, shots, assets, assetError: !!assetErr,
      imported: imported?.episode === current.id && imported.project === project.id ? imported : null };

    const epList = episodes.map((e) => {
      const [label, tone] = EP_STATUS[e.status] || [escapeHtml(e.status), 'gray'];
      return `
      <div class="t ${e.id === current.id ? 'on' : ''}" data-pick="${e.id}">
        <span class="shot-episode-title">第 ${e.seq} 集 · ${escapeHtml(e.title)}</span>
        <span class="chip ${tone}" title="本集状态，改它用右侧的下拉">${label}</span>
        <span class="t-dim shot-episode-tools">${e.shot_count} 镜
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
      const css = avatar ? 'sb-avatar-pill' : 'chip plain shot-asset';
      if (!asset || !store.can('asset:read')) return `<span class="${css}">${escapeHtml(name)}</span>`;
      const form = formFor(asset, shot);
      const label = [ASSET_KIND_LABELS[asset.kind], asset.project_id === null ? '全局' : '', name, form?.name].filter(Boolean).join(' · ');
      const img = avatar ? mediaThumb(frameUrl(imageFor(asset, shot), true), '') : '';
      return `<button type="button" class="${css}" data-goto-asset="${id}"
          title="到资产中心查看 · ${escapeHtml(label)}" aria-label="到资产中心查看 · ${escapeHtml(label)}">
          ${img}<span>${escapeHtml(name)}</span></button>`;
    };

    const nextOwner = preparationScope();
    if (selectionOwner !== nextOwner || !canWrite) {
      selectedShotIds.clear();
      selectionOwner = nextOwner;
    }
    const pilot = preparation();
    const screen = s => pilot && canUseDesktop(store) && canReadJobs
      ? `<button type="button" class="btn sm prep-watch" data-screen-shot="${s.id}">看样片</button>` : '';
    const validIds = new Set(shots.map((s) => s.id));
    if (!shotErr) selectedShotIds = new Set([...selectedShotIds].filter((id) => validIds.has(id)));
    const totalSec = shots.reduce((acc, s) => acc + Number(s.duration || 0), 0);

    const sortable = canWrite && shots.length > 1;
    // 表格只读当前镜头的本地首、尾帧缩略图，不在长列表预载视频或访问外部 URL。
    const still = shot => {
      if (pilot) return '';
      const { url, label } = shotReference(shot);
      if (!url) return '';
      return `<span class="lib-still">${mediaThumb(url, `第 ${shot.seq} 镜${label}`)}<span>${label}</span></span>`;
    };
    const promptNote = (shot, gallery = false) => {
      const prompt = shot.prompt?.trim();
      if (!prompt) return '<span class="sb-use-summary">沿用内容生成</span>';
      if (!gallery && prompt === shot.summary) return '';
      const text = `<div class="t-desc shot-prompt">${escapeHtml(shot.prompt)}</div>`;
      if (!gallery && prompt.length <= 68 && !prompt.includes('\n')) return text;
      return `<details class="sb-prompt-detail"><summary>提示词 · ${[...prompt].length} 字</summary>${text}</details>`;
    };
    const shotRows = shotViewMode === 'table' ? shots.map((s) => `
      <tr data-sid="${s.id}">
        ${canWrite ? `<td class="shot-select"><input type="checkbox" class="shot-pick" data-pick-shot="${s.id}" ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"></td>` : ''}
        <td class="shot-seq mono t-dim">${shotNumber(s, sortable)}</td>
        <td class="shot-copy">
          ${still(s)}
          <div class="shot-summary">${escapeHtml(s.summary)}</div>
          ${!pilot && (s.shot_size || s.camera_move) ? `<span class="take-lens">${[s.shot_size,s.camera_move].filter(Boolean).map(escapeHtml).join(' · ')}</span>` : ''}
          ${promptNote(s)}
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
      const avatars = (s.asset_ids || []).map(id => assetChip(id, s, true)).join('');
      const transText = s.transition === 'crossfade' ? '叠化' : (s.transition === 'fade_black' ? '黑场' : '');
      const hasTrim = Number(s.trim_in_ms || 0) > 0 || Number(s.trim_out_ms || 0) > 0;
      return `<article class="sb-card" data-sid="${s.id}">
        <div class="sb-card-thumb">
          ${thumbHtml}
          <span class="sb-card-seq">${shotNumber(s, sortable)}</span>
          <span class="sb-card-dur">${clipSeconds(s.duration * 1000)}${hasTrim ? ' · ✂' : ''}</span>
        </div>
        <div class="sb-card-body">
          ${canWrite ? `<label class="${pilot ? 'prep-shot-check' : 'lib-shot-check'}"><input type="checkbox" data-pick-shot="${s.id}"
            ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"> 选择</label>` : ''}
          <div class="sb-card-title" title="${escapeHtml(s.summary)}">${escapeHtml(s.summary)}</div>
          <div class="sb-card-badges">
            ${shotJobStatus(s, canReadJobs)}
            ${s.shot_size ? `<span class="chip plain">${escapeHtml(s.shot_size)}</span>` : ''}
            ${s.camera_move ? `<span class="chip plain">${escapeHtml(s.camera_move)}</span>` : ''}
            ${transText ? `<span class="chip blue">${transText}</span>` : ''}
          </div>
          ${promptNote(s, true)}
          ${avatars ? `<div class="sb-avatar-stack">${avatars}</div>` : '<span class="t-dim">尚未绑定资产</span>'}
        </div>
        <div class="sb-card-actions">${screen(s)}${shotActions(s, canWrite, canSubmit)}</div>
      </article>`;
    }).join('') : '';

    const batchButton = canSubmit && shots.length
      ? '<button type="button" class="btn sm" id="shot-batch-media" aria-haspopup="dialog">批量匹配视频</button>' : '';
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
    <section class="view on storyboard-view${pilot ? '' : ' lib-shots'}">
      <div class="page-head">
        <h1>${pilot ? '创作中心' : '分镜脚本'}</h1>
        <p>${pilot ? '分镜表 · ' : ''}${escapeHtml(project.name)} / ${escapeHtml(current.title)}</p>
        <div class="right"><span class="chip plain">${shots.length} 镜 · 共 ${formatTotalDuration(totalSec)}</span>${subRow}</div>
      </div>

      ${writingPath(tab, { episodeTools })}
      <div id="shots-split" class="as-split">
        ${!pilot && shots.length ? '<div class="cs-wing">' + cutReader(shots) : ''}
        ${pilot ? '' : '<button class="btn sm lib-fold" type="button" aria-controls="shot-episodes" aria-expanded="false">分集管理</button>'}
        <div class="card tree" id="shot-episodes">
          <div class="grp">创作单元</div>
          ${epList}
          ${createEp}
        </div>

        ${!pilot && shots.length ? '</div>' : ''}
        <div class="work-main-wrap" id="shot-work-wrap">
        <div class="card shot-list-panel">
          <div class="card-head">
            <h2>分镜</h2>
            <div class="right">
              ${shots.length && canUseDesktop(store) ? '<button type="button" class="btn sm" data-desktop-start>桌面工作区 · 试用</button>' : ''}
              <div class="sb-view-toggle" role="group" aria-label="分镜视图切换">
                <button type="button" class="btn xs${shotViewMode === 'table' ? ' on' : ''}" data-shot-view="table" aria-pressed="${shotViewMode === 'table'}">紧凑表格</button>
                <button type="button" class="btn xs${shotViewMode === 'grid' ? ' on' : ''}" data-shot-view="grid" aria-pressed="${shotViewMode === 'grid'}">故事板画廊</button>
              </div>
              ${pilot ? '' : `<button type="button" class="btn sm" id="shot-ref-toggle" title="对照剧本或小说，选段创建分镜">对照剧本</button>`}
              ${pilot ? '' : batchButton}
              ${pilot ? '' : '<button type="button" class="btn sm lib-fold" aria-controls="shot-extra-tools" aria-expanded="false">分镜工具</button><div class="lib-extra" id="shot-extra-tools">'}
              ${canReadJobs && shots.length > 1 ? continuityButton : ''}
              ${canWrite && store.can('doc:read') && shots.length
                ? '<button type="button" class="btn sm" id="shot-keyframe-board" aria-haspopup="dialog">统一关键帧</button>' : ''}
              ${pilot ? batchButton : ''}
              ${canWrite && store.can('asset:read') && store.pilotEnabled('scene_refs') && shots.length
                ? '<button type="button" class="btn sm" id="shot-scene-refs">场景参考</button>' : ''}
              ${pilot ? '' : episodeTools + '</div>'}
              ${canWrite ? '<button class="btn sm primary" id="shot-new">新建镜头</button>' : ''}
            </div>
          </div>
          <div class="shot-order-hint hint">
            ${sortable ? '<span class="sr-only">点镜号指定位置，也可拖动或按 Alt + ↑ / ↓</span>' : ''}
            <span id="shot-order-status" role="status"></span>
          </div>
          ${shots.length ? shotSearch(shotViewMode === 'grid', canWrite, shots, canReadJobs) : ''}
          ${canWrite && shots.length ? `
          <div class="shot-batch-bar selection-tools" id="shot-batch-bar" ${selectedShotIds.size ? '' : 'hidden'}>
            <span class="chip blue" id="shot-batch-count" role="status">已选 ${selectedShotIds.size} 镜</span>
            ${selectionTools('shot-batch-fields', '批量设置')}
            <button type="button" class="btn xs" id="shot-batch-clear" aria-label="取消分镜勾选">取消</button>
            <div class="selection-fields" id="shot-batch-fields" data-fluid-picks>
              <input class="ctl sm" id="shot-batch-style" aria-label="批量设置风格" list="shot-style-list" placeholder="批量设风格（如 日漫赛璐璐）">
              <datalist id="shot-style-list"><option value="日漫赛璐璐"><option value="新海诚光影"><option value="水墨国风"><option value="赛博朋克"><option value="电影写实"></datalist>
              <button type="button" class="btn sm" id="shot-batch-apply-style">应用风格</button>
              <select class="ctl sm" id="shot-batch-asset" aria-label="批量追加绑定资产">
                <option value="">追加绑定资产…</option>
                ${assets.map((a) => `<option value="${a.id}">${escapeHtml(ASSET_KIND_LABELS[a.kind] || a.kind)} · ${escapeHtml(a.name)}</option>`).join('')}
              </select>
              <button type="button" class="btn sm" id="shot-batch-add-asset">追加绑定</button>
              <button type="button" class="btn sm" id="shot-batch-merge-spec" title="把已选镜头的景别／运镜／风格并进各自提示词">并入提示词</button>
              <button type="button" class="btn sm" id="shot-batch-preview" aria-haspopup="dialog">核对所选</button>
            </div>
          </div>` : ''}
          ${assetErr ? errorLine('资产名单', assetErr) : ''}
          ${jobErr ? errorLine('作业状态', jobErr) : ''}
          ${shotErr ? errorBox('这一集的镜头', shotErr) : shots.length ? (shotViewMode === 'grid' ? `
          <div class="sb-grid" data-shot-list="grid">${shotCards}</div>` : `
          <div class="table-wrap" data-shot-list="table">
            <table aria-label="本集分镜">
            <thead><tr>${canWrite ? '<th class="shot-select"><label><input type="checkbox" id="shot-pick-all" aria-label="全选可见镜头"><span>全选</span></label></th>' : ''}<th title="点镜号指定位置，拖动或 Alt + ↑ / ↓ 调序">镜号</th><th>内容 / 提示词</th><th>引用资产</th>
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
            提示词留空时用镜头内容生成。点资产名${pilot ? '核对参考图' : '到资产中心查看'}。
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
  bindCutReader(root, shotCache, signal);
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  bindRetryButtons(root, refresh);
  root.querySelectorAll('.lib-shots .lib-fold').forEach(button => {
    button.addEventListener('click', () => {
      button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
    });
  });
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
    // 空分镜沿用小说导入弹窗与草稿。新集和原稿均在用户确认保存时才写入。
    if (root.querySelector('.writing-start #doc-import')) bindNewDocument(root, 0, clearEditor, signal);

    root.querySelectorAll('[data-pick]').forEach((el) => {
      bindRowKeys(el);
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
        if (!title) return fieldError(epTitle, '请填写新集标题。');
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
      epTitle.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) epBtn.click(); });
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

    // 保存后仍沿用筛选。如果这一镜刚好移出结果，让作者决定是否清除条件。
    const owner = preparationScope();
    const revealShot = (id, saved, imported = false) => {
      const row = root.querySelector(`[data-shot-list] [data-sid="${id}"]`);
      const status = root.querySelector('#shot-order-status');
      if (!row && imported && status) status.textContent = '本次导入的首镜已不在列表，请核对分镜。';
      if (!row || !status) return;
      const locate = () => {
        // 后台标签页的 focus() 不保证派发 focusin，显式同步左侧预览。
        row.dispatchEvent(new CustomEvent('shots:locate', { bubbles:true }));
        const action = saved ? '[data-edit-shot]' : '[data-shot-wb]';
        row.querySelector(action)?.focus({ preventScroll:true });
        row.scrollIntoView({ block:'nearest', behavior:'instant' });
      };
      if (!row.hidden) return locate();
      status.textContent = imported ? '本次导入的首镜在筛选外。'
        : saved ? '镜头已保存，当前筛选未显示这镜。' : '刚才查看的镜头不在当前筛选结果中。';
      const show = document.createElement('button');
      show.className = 'btn sm';
      show.type = 'button';
      show.textContent = '清除筛选并定位';
      show.onclick = () => {
        root.querySelector('[data-query-clear]')?.click();
        locate();
      };
      status.append(show);
      status.scrollIntoView({ block:'nearest' });
    };
    const position = localPosition('editShots');
    const imported = shotCache.imported;
    const returning = imported?.first || position.workbenchReturn;
    delete position.workbenchReturn;
    if (returning) delete position.focus;
    if (returning) requestAnimationFrame(() => {
      if (!signal.aborted && owner === preparationScope()) revealShot(returning, false, !!imported);
    });
    const newShot = bindShotEditor(root, async id => {
      if (!id || owner !== preparationScope() || signal?.aborted) return;
      if (!await refreshView() || owner !== preparationScope()) return;
      revealShot(id, true);
    }, shotCache, signal);
    const references = mountRefDrawer(root, {
      newShot,
      wrapSelector: '#shot-work-wrap',
      toggleSelector: '#shot-ref-toggle',
      preferredKind: 'script', signal, shotCache,
      importedSource: imported && shotCache.shots.some(s => s.id === imported.first) ? imported.source : null,
      episodeId: shotCache.episodeId,
    });

    const batchBar = root.querySelector('#shot-batch-bar');
    const closeBatch = bindSelectionTools(batchBar, root.querySelector('[data-shot-list]'), '[data-pick-shot]', signal);
    const batchCount = root.querySelector('#shot-batch-count');
    const pickAll = root.querySelector('#shot-pick-all');
    const rowPicks = [...root.querySelectorAll('input[data-pick-shot]')];
    const syncBatchBar = () => {
      if (batchCount) batchCount.textContent = `已选 ${selectedShotIds.size} 镜`;
      if (batchBar) batchBar.hidden = selectedShotIds.size === 0;
      if (!selectedShotIds.size) closeBatch?.();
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
    bindShotSearch(root, shotCache, selectedShotIds, syncBatchBar);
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
    bindStoryboardBatch(root, shotCache, selectedShotIds, refreshView, signal);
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
    let preparing = false;
    root.querySelectorAll('[data-gen-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.genShot);
        const original = shotCache.shots.find(s => s.id === id);
        const scope = preparationScope();
        const current = () => btn.isConnected && !signal?.aborted && !store.pendingEpisodeWrite
          && !store.switchingProject && projectId === store.currentId
          && shotCache.episodeId === store.currentEpisodeId && scope === preparationScope() && store.can('job:submit');
        if (preparing || !original || !current()) return;
        preparing = true;
        btn.setAttribute('aria-busy', 'true');
        const status = root.querySelector('#shot-order-status');
        status.textContent = '正在核对镜头…';
        try {
          const rows = await api.shots(shotCache.episodeId, { signal });
          if (!current()) return;
          const shot = rows.find(s => s.id === id);
          status.textContent = '';
          if (!shot || original.revision !== shot.revision || original.seq !== shot.seq) {
            const reload = await confirmDanger({
              title: shot ? '镜头已有更新' : '镜头已移出本集',
              body: '没有打开生成表单。请刷新分镜，核对镜号、提示词与参考帧后再生成。',
              okText: '刷新分镜', danger: false, returnFocus: btn, scope: btn.closest('.shot-list-panel'),
            });
            if (reload && current()) refresh();
            return;
          }
          const jobPrefill = {
            projectId,
            episodeId: shotCache.episodeId,
            shotId: id,
            shotSource: { from: 'writing', seq: shot.seq, revision: shot.revision },
            capability: 'video',
            // 镜头视频就是 `shot_video` 这个场景（键定死在 0035 的种子里）。
            // 带上它，提交框才会把"这个场景谁可能行、别的为什么不行"摆出来。
            sceneKey: 'shot_video',
            prompt: (shot.prompt || '').trim() || shot.summary,
            params: {
              image: shot.first_frame_image || '',
              last_frame_image: shot.last_frame_image || '',
            },
            requireReferenceImage: Boolean(shot?.first_frame_image || shot?.last_frame_image),
            requireLastFrame: Boolean(shot?.last_frame_image),
          };
          gotoEntry({ module: 'generate', jobPrefill });
        } catch {
          if (!current()) return;
          status.textContent = '未能核对镜头，未打开生成表单。请检查网络后重试。';
          await alertInfo({ title: '镜头读取失败', body: status.textContent });
        } finally {
          preparing = false;
          btn.removeAttribute('aria-busy');
        }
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
  const stopPreviews = bindShotPreviews(root);
  const stopHistory = bindShotJobHistory(root, shotCache.episodeId);
  return () => {
    stopContinuity?.();
    stopMedia?.();
    keyframes.abort();
    stopSceneRefs?.();
    stopActions?.();
    stopPreviews?.();
    stopHistory?.();
  };
}

export { renderShots, mountShots };
