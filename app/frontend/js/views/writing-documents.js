import { hasUnsavedEdits } from '../edit-session.js';
import { draftNotice, tabDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { preparation, localPosition } from '../workspace/preparation.js';
import { writingPath, manuscriptSearch, bindRowKeys, pickManuscript } from '../workspace/writing-path.js';
import { gotoEntry } from '../goto.js';
import { store } from '../store.js';
import { KIND_LABEL, TAB_KIND, DOC_STATUS, SHARED_DOC_PRESETS, bindRenameEpisodeModal } from './writing-shared.js';
import { api } from '../api.js';
import { errorBox, escapeHtml, bindSubChips, bindRetryButtons, run, confirmDanger, bindModalDismiss } from '../util.js';
import { getParam } from '../navstate.js';
import { selection, editor, clearEditor } from './writing-state.js';
import { editorHtml, mountEditor } from './writing-editor.js';
import { refDrawerHtml, mountRefDrawer } from './writing-references.js';
import { newDocModal, editDocMetaModal, renameEpisodeModal, newEpisodeModal, aiModalHtml, extractModalHtml } from './writing-modals.js';
import { closeAi } from './writing-rewrite.js';
import { mountChapters } from './novel-chapters.js';
import { mountNovelScript } from './novel-script.js';
import { closeNewDraft, bindNewDocument } from './writing-draft.js';
import { closeDetail } from '../router.js';

/* =======================================================================
   小说 / 剧本：文档列表 + 编辑器 + 版本历史
   ======================================================================= */

async function renderDocs(tab, subRow, { signal, clearDetail }) {
  const project = store.current;
  if (!project) {
    return `<section class="view on">
      <div class="page-head"><h1>创作中心</h1><p>${KIND_LABEL[TAB_KIND[tab]]}</p>
        <div class="right">${subRow}</div></div>
      <div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>文档挂在项目下面，去项目中心建一个再回来。</p>
      </div></div>
    </section>`;
  }

  const kind = TAB_KIND[tab];
  let docs = [];
  let err = null;
  const pilot = preparation();
  try {
    [docs] = await Promise.all([
      api.documents(project.id, kind, { signal }),
      store.loadEpisodes(project.id, () => !signal?.aborted),
    ]);
  } catch (e) { err = e; }
  if (signal?.aborted || project.id !== store.currentId) return '';
  if (err) {
    return `<section class="view on">
      <div class="page-head"><h1>创作中心</h1><p>${KIND_LABEL[kind]}</p>
        <div class="right">${subRow}</div></div>
      <div class="card">${errorBox('这一页的文档', err)}</div>
    </section>`;
  }

  // 深链带进来的文档 id（地址形如 #writing/0/a12）。列表里没有就说明那条已经删了，
  // 退回列表而不是把编辑器停在一份不存在的稿子上
  const focus = getParam('writing');
  const current = pickManuscript(docs, kind, focus);
  if (focus != null && current?.id !== Number(focus)) clearDetail?.();
  // 深链和拖动移集也要与顶栏同步。先等上下文写成功，再展示对应正文。
  if (current?.episode_id && current.episode_id !== store.currentEpisodeId) {
    if (!(await store.commitEpisode(current.episode_id))) {
      return `<section class="view on"><div class="card">${errorBox('切换文稿分集', new Error('请重试。'))}</div></section>`;
    }
    if (signal?.aborted || project.id !== store.currentId) return '';
  }
  selection.pickedDocId = current?.id ?? null;
  const canWrite = store.can('doc:write');

  let body = '';
  let loadErr = null;
  if (current) {
    const owner = store.user?.id;
    if (editor.owner !== owner) clearEditor();
    // 重进时重读干净的原稿，编辑中的草稿仍以本标签页为准。
    if (editor.draft === null || editor.draftVersion === null || editor.draftFor !== current.id
        || !editor.dirty) {
      try {
        const data = await api.docContent(current.id, { signal });
        if (signal?.aborted || project.id !== store.currentId) return '';
        // 同页刷新等待正文期间，原编辑器仍可输入。迟到的读取不能冲掉新草稿。
        if (editor.draftFor !== current.id || !editor.dirty) {
          if (editor.draftFor !== current.id) clearEditor();
          editor.cleanText = editor.draft = data.content;
          editor.draftVersion = data.version;
          editor.draftFor = current.id;
          editor.serverCopy = null;
          editor.dirty = false;
          editor.owner = owner;
          if (canWrite) recoverDocument(project.id, current, data);
        }
      } catch (e) { loadErr = e; }
    }
    body = loadErr ? `<div class="card">${errorBox('这份正文', loadErr)}</div>` : editorHtml(current, tab);
    if (!pilot && !loadErr && current.episode_id == null && canWrite && store.currentEpisode
        && !docs.some(d => d.episode_id === store.currentEpisodeId)) {
      const ep = store.currentEpisode;
      body = `<div class="np-shared"><span>正在查看共用稿，第 ${ep.seq} 集还没有${KIND_LABEL[kind]}。</span>
        <button class="btn sm" type="button" data-tree-ep-add="${ep.id}" data-ep-label="第 ${ep.seq} 集 · ${escapeHtml(ep.title)}">新建本集${KIND_LABEL[kind]}</button></div>` + body;
    }
  } else if (store.currentEpisode) {
    // 试点的本集按钮由 writing-path 转发给目录；普通工作区直接沿用目录的添加事件。
    const createHere = pilot ? 'data-create-here' :
      `data-tree-ep-add="${store.currentEpisode.id}" data-ep-label="第 ${store.currentEpisode.seq} 集 · ${escapeHtml(store.currentEpisode.title)}"`;
    body = `<div class="card"><div class="empty">
      <div class="empty-t">第 ${store.currentEpisode.seq} 集还没有${KIND_LABEL[kind]}</div>
      <p>${canWrite ? '可手写或用 AI 起草，也可从文稿目录选择其他分集。' : '请从目录选择已有稿件。'}</p>
      ${canWrite ? `<button type="button" class="btn primary" ${createHere}>新建本集${KIND_LABEL[kind]}</button>` : ''}
    </div></div>`;
  } else {
    body = `<div class="card"><div class="empty">
      <div class="empty-t">${docs.length ? '选一份来写' : '还没有' + KIND_LABEL[kind] + '文档'}</div>
      <p>${docs.length ? '从文稿目录选择一份稿件。'
                       : (canWrite ? '点「导入原稿」打开 .txt 或 .md 文件，可同时新建一集。手写或 AI 起草请在文稿目录点分集旁的「＋」。'
                                   : '等项目里有人建第一份——只读角色看不到新建钮。')}</p>
    </div></div>`;
  }

  // 只有编辑器真的渲染出来时才收目录：空态与正文读取失败时卡片里没有
  // 「目录」这个展开入口，收了就再也打不开（偏好本身仍保留，下次有正文时生效）
  const treeCollapsedNow = Boolean(!pilot && selection.docTreeCollapsed && current && !loadErr);
  const mobileDirectory = `<button class="btn sm lib-fold" type="button" aria-controls="doc-directory"
    aria-expanded="${!current || !!loadErr}">${pilot ? '目录' : '文稿目录 · ' + docs.length + ' 份'}</button>`;

  // 分组 = 文档自带的分组 ∪ store.episodes 的全部分集。
  // 顺序自己定：全项目共用在最前，分集按 seq 升序。
  const groups = [];
  const groupByKey = new Map();
  const ensureGroup = (key) => {
    let group = groupByKey.get(key);
    if (!group) {
      group = { key, epId: null, epTitle: '', title: '全项目共用', seq: 0, rows: [] };
      groupByKey.set(key, group);
      groups.push(group);
    }
    return group;
  };
  // 固定常驻「全项目共用」分组（即便 0 份也摆在最前，点 + 直接新建总纲/人物小传）
  ensureGroup('all');
  docs.forEach((d) => {
    const key = d.episode_id == null ? 'all' : String(d.episode_id);
    const group = ensureGroup(key);
    group.epId = d.episode_id ?? null;
    group.epTitle = d.episode_title || '';
    group.title = d.episode_title ? `第 ${d.episode_seq} 集 · ${d.episode_title}` : '全项目共用';
    group.seq = d.episode_id == null ? 0 : (d.episode_seq || 0);
    group.rows.push(d);
  });
  store.episodes.forEach((ep) => {
    const group = ensureGroup(String(ep.id));
    group.epId = ep.id;
    group.epTitle = ep.title || '';
    group.title = `第 ${ep.seq} 集 · ${ep.title}`;
    group.seq = ep.seq || 0;
  });
  groups.sort((a, b) => (a.epId == null ? 0 : 1) - (b.epId == null ? 0 : 1) || (a.seq - b.seq));

  const docRow = (d) => {
    const [label, tone] = DOC_STATUS[d.status] || [d.status, 'gray'];
    return `
      <div class="t doc-tree-row ${d.id === selection.pickedDocId ? 'on' : ''}" data-doc="${d.id}"
           ${canWrite ? 'draggable="true"' : ''}
           data-doc-title="${escapeHtml(d.title)}" data-doc-ep="${d.episode_id ?? ''}" data-stage="${escapeHtml(d.status)}">
        <span class="doc-status-dot tone-${tone}" title="状态：${escapeHtml(label)}" aria-label="状态：${escapeHtml(label)}"></span>
        <span class="doc-tree-title" title="${escapeHtml(d.title)}">${escapeHtml(d.title)}</span>
        <span class="doc-tree-actions">
          ${canWrite ? `<button type="button" class="btn xs doc-row-rename"
                data-tree-doc-rename="${d.id}" data-doc-title="${escapeHtml(d.title)}" data-doc-ep="${d.episode_id ?? ''}"
                title="修改标题或移动分集">编辑</button>
            <button type="button" class="btn xs danger" data-del-doc="${d.id}" data-title="${escapeHtml(d.title)}">删</button>` : ''}
        </span>
        ${d.lock_holder_name && d.lock_holder_id !== store.user?.id
          ? `<span class="chip amber doc-tree-lock" title="${escapeHtml(d.lock_holder_name)} 在改，锁到 ${escapeHtml(d.lock_expires_at)}，超时自己松开">
               <span>${escapeHtml(d.lock_holder_name)}</span> 在改</span>` : ''}
      </div>`;
  };

  const sharedPresetsHtml = (rows) => {
    const taken = new Set(rows.map((r) => String(r.title || '').trim()));
    const rest = SHARED_DOC_PRESETS.filter((t) => !taken.has(t));
    if (!rest.length) return '';
    const templates = `<div class="doc-shared-presets">${rest.map((t) => `
      <button type="button" class="btn xs doc-shared-preset-btn" data-quick-shared-doc="${escapeHtml(t)}"
              title="一键新建「${escapeHtml(t)}」并直接打开编辑">+ ${escapeHtml(t)}</button>`).join('')}</div>`;
    return `<details class="np-templates"><summary>从模板新建共用稿</summary>${templates}</details>`;
  };

  const list = groups.map((g) => `
    <div class="doc-group-wrap" data-drop-ep="${g.epId ?? ''}">
      <div class="grp doc-group"${canWrite && g.epId != null ? ` draggable="true" data-drag-ep="${g.epId}"` : ''}>
        ${g.rows.length ? `<button type="button" class="doc-group-title np-group" title="${escapeHtml(g.title)}" aria-expanded="true">${escapeHtml(g.title)}</button>` : `<span class="doc-group-title" title="${escapeHtml(g.title)}">${escapeHtml(g.title)}</span>`}
        <span class="doc-group-meta">
          ${canWrite && g.epId != null
            ? `<button type="button" class="btn xs danger doc-group-del" data-tree-ep-del="${g.epId}" data-ep-label="${escapeHtml(g.title)}" data-doc-count="${g.rows.length}" title="删除这一集">删</button>
               <button type="button" class="btn xs doc-group-rename" data-tree-ep-rename="${g.epId}" data-ep-title="${escapeHtml(g.epTitle)}" title="修改分集名称">改名</button>`
            : ''}
          ${canWrite ? `<button type="button" class="btn xs doc-group-add" data-tree-ep-add="${g.epId ?? ''}" data-ep-label="${escapeHtml(g.title)}" title="在此分组下新增文档" aria-label="新增文档"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg></button>` : ''}
        </span>
      </div>
      ${g.rows.length === 0 && (g.epId != null || !canWrite) ? `<div class="doc-group-empty t-dim">${
        g.epId == null ? '暂无共用文档' : (canWrite ? '暂无文档，点 + 新增' : '暂无文档')
      }</div>` : ''}
      ${g.rows.map(docRow).join('')}
      ${g.epId == null && canWrite ? sharedPresetsHtml(g.rows) : ''}
    </div>`).join('');

  const treeEmpty = `<p class="hint u-pad-hint">这一类还没有稿子。${
    canWrite ? '<button type="button" class="btn xs" data-tree-ep-add="" title="新建一份文档" aria-label="新建文档"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg>新建</button>' : ''
  }</p>`;
  const statusLegend = '<div class="doc-status-legend t-dim"><span><i class="doc-status-dot tone-gray"></i>草稿</span><span><i class="doc-status-dot tone-blue"></i>润色中</span><span><i class="doc-status-dot tone-green"></i>定稿</span></div>';

  return `
  <section class="view on writing-doc-view np-view${tab === 1 ? ' sp-view' : ''}${pilot ? '' : ' lib-docs'}">
    <div class="page-head">
      <h1>创作中心</h1>
      <p>${KIND_LABEL[kind]}${current?.title === project.name ? '' : ' · ' + escapeHtml(project.name)}</p>
      <div class="right">${canWrite ? `<button class="btn sm primary" type="button" id="doc-import">${store.episodes.length ? '导入原稿' : '导入原稿并建集'}</button>
        ${store.episodes.length ? '' : '<button class="btn sm" type="button" data-first-episode>先建空白集</button>'}` : ''}${subRow}</div>
    </div>

    ${writingPath(tab, { shared:current && current.episode_id == null,
      empty:!docs.some(d => d.episode_id === store.currentEpisodeId), episodeTools:mobileDirectory })}
    <div class="as-split doc-split${treeCollapsedNow ? ' is-tree-collapsed' : ''}" id="doc-split">
      ${pilot ? '' : mobileDirectory}
      <div class="card tree" id="doc-directory">
        <div class="grp u-grp-split doc-tree-head">
          <span>${tab === 0 ? '章节' : '剧本'}目录 <small>${docs.length} 份</small></span>
          <span class="doc-tree-head-actions">
            ${canWrite ? '<button type="button" class="btn sm primary doc-icon-btn" id="doc-ep-new" title="新建一集" aria-label="新建一集"><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg></button>' : ''}
          </span>
        </div>
        <div class="np-filter">${manuscriptSearch}
          <select class="ctl sm" aria-label="筛选稿件" data-np-stage>
            <option value="">全部</option><option value="here">本集</option><option value="shared">共用</option>
            ${Object.entries(DOC_STATUS).map(([value,[label]]) => `<option value="${value}">${label}</option>`).join('')}
          </select></div>
        ${groups.length ? list : treeEmpty}
        ${statusLegend}
      </div>
      <div class="work-main-wrap" id="doc-work-wrap">
        ${body}
        ${tab === 1 || pilot ? refDrawerHtml(tab === 0 ? '对照剧本' : '对照小说原文') : ''}
      </div>
    </div>

    ${newDocModal(project.id)}
    ${editDocMetaModal(true)}
    ${renameEpisodeModal()}
    ${newEpisodeModal()}
    ${aiModalHtml()}
    ${extractModalHtml()}
  </section>`;
}

// 保留原稿的版本和摘要基线。即使刷新期间其他人已修改，也不能把旧稿当成最新版。
function recoverDocument(pid, doc, data) {
  const body = tabDraft('document', pid, doc.id);
  const saved = body.read();
  if (typeof saved?.text === 'string' && typeof saved.version === 'string' && saved.version) {
    // 服务端 documents._tend 仅为非空且无结尾换行的正文补一个 LF。空格与额外空行仍是有效改动。
    const normalized = saved.text && !saved.text.endsWith('\n') ? saved.text + '\n' : saved.text;
    if (normalized === data.content || saved.text === data.content) body.write(null);
    else {
      editor.draft = saved.text;
      editor.draftVersion = saved.version;
      editor.dirty = true;
      if (saved.version !== data.version) editor.serverCopy = data.content;
    }
  }
  const brief = tabDraft('brief', pid, doc.id);
  const b = brief.read();
  if (b?.id === doc.id && [b.summary, b.outro, b.saved?.summary, b.saved?.outro].every(s => typeof s === 'string')) {
    if (b.summary.trim() === (doc.summary || '') && b.outro.trim() === (doc.outro || '')) brief.write(null);
    else editor.briefDraft = b;
  }
  if (editor.dirty || editor.briefDraft) editor.notice = '已从本标签页恢复草稿，尚未保存到工作区。';
}

function resetEditor() {
  clearEditor();
  closeAi();
  closeNewDraft();
}

function mountDocs(root, tab, signal) {
  if (root.querySelector('#doc-text')) localPosition('manuscripts')[TAB_KIND[tab]] = selection.pickedDocId;
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  const canWrite = store.can('doc:write');
  bindSubChips(root, sub => gotoEntry({ module: 'writing', sub,
    onEnter: sub === tab ? undefined : resetEditor }));
  // 复数：集/镜那一屏可能同时出现两张错误卡（:1346 与 :1506），
  // 只绑第一颗等于第二颗是死的（2026-11-10 自查）。
  bindRetryButtons(root, refresh);

  /* ---------- 左侧目录收起／展开（原地切类，绝不重绘） ----------
     只改 #doc-split 的类和标题栏目录按钮的状态。绝不派
     app:refresh：整页重绘会重建 textarea，未保存的草稿、光标位置和
     输入法组合态都会跟着没——而「收起目录」恰恰是打字途中用的。 */
  const splitEl = root.querySelector('#doc-split');
  const toggleBtn = root.querySelector('#doc-tree-toggle');
  // 手机目录独立于桌面侧栏偏好。折叠时保留同一个正文控件与输入选区。
  root.querySelector('.lib-fold[aria-controls="doc-directory"]')?.addEventListener('click', ({ currentTarget: button }) => {
    button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
  });
  const applyTreeCollapsed = () => {
    if (splitEl) splitEl.classList.toggle('is-tree-collapsed', selection.docTreeCollapsed);
    if (toggleBtn) {
      const tip = selection.docTreeCollapsed ? '展开左侧目录' : '收起左侧目录';
      toggleBtn.setAttribute('aria-expanded', selection.docTreeCollapsed ? 'false' : 'true');
      toggleBtn.setAttribute('title', tip);
    }
  };
  toggleBtn?.addEventListener('click', () => {
    selection.docTreeCollapsed = !selection.docTreeCollapsed;
    applyTreeCollapsed();
  });

  /* ---------- 列表：选一份、删一份 ---------- */
  root.querySelectorAll('[data-doc]').forEach((el) => {
    bindRowKeys(el);
    el.addEventListener('click', async (e) => {
      if (e.target.closest('button')) return;
      const id = Number(el.dataset.doc);
      if (id === selection.pickedDocId) return;
      gotoEntry({ module: 'writing', sub: tab, param: id, onEnter: resetEditor,
        episode_id: el.dataset.docEp ? Number(el.dataset.docEp) : undefined });
    });
  });

  /* ---------- 目录树拖拽：支持文档跨集移动 & 分集拖动调序 ---------- */
  if (canWrite) {
    let dragState = null;
    const rows = root.querySelectorAll('.doc-tree-row[draggable="true"]');
    const epHeaders = root.querySelectorAll('.doc-group[data-drag-ep]');
    const wraps = root.querySelectorAll('.doc-group-wrap');
    const clearDragState = () => {
      root.querySelectorAll('.doc-tree-row.is-dragging').forEach((row) => row.classList.remove('is-dragging'));
      wraps.forEach((wrap) => wrap.classList.remove('is-drop-target', 'is-drop-ep', 'is-dragging-ep'));
      dragState = null;
    };

    rows.forEach((row) => {
      row.addEventListener('dragstart', (e) => {
        if (e.target.closest('button')) {
          e.preventDefault();
          return;
        }
        e.stopPropagation();
        dragState = {
          kind: 'doc',
          id: Number(row.dataset.doc),
          title: row.dataset.docTitle || '',
          epId: row.dataset.docEp ? Number(row.dataset.docEp) : null,
        };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', `doc:${dragState.id}`);
        row.classList.add('is-dragging');
      });
      row.addEventListener('dragend', clearDragState);
    });

    epHeaders.forEach((hdr) => {
      hdr.addEventListener('dragstart', (e) => {
        if (e.target.closest('button, .doc-tree-row')) {
          e.preventDefault();
          return;
        }
        const epId = Number(hdr.dataset.dragEp);
        if (!Number.isFinite(epId)) return;
        dragState = { kind: 'ep', id: epId };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', `ep:${epId}`);
        hdr.closest('.doc-group-wrap')?.classList.add('is-dragging-ep');
      });
      hdr.addEventListener('dragend', clearDragState);
    });

    wraps.forEach((wrap) => {
      const targetEpId = wrap.dataset.dropEp ? Number(wrap.dataset.dropEp) : null;
      wrap.addEventListener('dragover', (e) => {
        if (!dragState) return;
        if (dragState.kind === 'doc') {
          if (targetEpId === dragState.epId) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          wraps.forEach((other) => other.classList.toggle('is-drop-target', other === wrap));
        } else if (dragState.kind === 'ep') {
          if (targetEpId == null || targetEpId === dragState.id) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          wraps.forEach((other) => other.classList.toggle('is-drop-ep', other === wrap));
        }
      });
      wrap.addEventListener('dragleave', (e) => {
        if (!wrap.contains(e.relatedTarget)) {
          wrap.classList.remove('is-drop-target', 'is-drop-ep');
        }
      });
      wrap.addEventListener('drop', async (e) => {
        e.preventDefault();
        wrap.classList.remove('is-drop-target', 'is-drop-ep');
        if (!dragState) return;
        if (dragState.kind === 'doc') {
          if (targetEpId === dragState.epId) return;
          const doc = dragState;
          const ok = await run('移动分集', () => api.updateDocument(doc.id, {
            title: doc.title,
            episode_id: targetEpId,
          }));
          if (ok && doc.id === selection.pickedDocId) {
            gotoEntry({ module: 'writing', sub: tab, param: doc.id });
          } else if (ok) refresh();
        } else if (dragState.kind === 'ep') {
          if (targetEpId == null || targetEpId === dragState.id) return;
          const curOrder = [...wraps]
            .map((w) => (w.dataset.dropEp ? Number(w.dataset.dropEp) : null))
            .filter((id) => id != null);
          const fromIdx = curOrder.indexOf(dragState.id);
          const toIdx = curOrder.indexOf(targetEpId);
          if (fromIdx < 0 || toIdx < 0 || fromIdx === toIdx) return;
          const nextOrder = [...curOrder];
          const [moved] = nextOrder.splice(fromIdx, 1);
          nextOrder.splice(toIdx, 0, moved);
          const ok = await run('调整集序', async () => {
            await api.reorderEpisodes(store.currentId, nextOrder);
            await store.loadEpisodes(store.currentId);
          });
          if (ok) refresh();
        }
      });
    });
  }

  // 暂存稿不在 Git 里，删除文档会使当前标签页失去按编号恢复它的入口。
  const hasDraft = id => (id === selection.pickedDocId && hasUnsavedEdits())
    || tabDraft('document', store.currentId, id).read()
    || tabDraft('brief', store.currentId, id).read();
  root.querySelectorAll('[data-del-doc]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const id = Number(btn.dataset.delDoc);
      if (hasDraft(id)) {
        return draftNotice('本稿有暂存或未保存的改动。请打开这份稿，先保存正文和简介，再删除。');
      }
      if (!(await confirmDanger({
        title: '删除文档',
        body: `确定删除 <b>${escapeHtml(btn.dataset.title)}</b>？正文会从工作区里摘掉，`
            + '但那一稿还留在 Git 历史里，说一声就能找回。',
        okText: '删除',
      }))) return;
      if (!btn.isConnected || hasDraft(id)) return;
      const ok = await run('删除', () => api.deleteDocument(id));
      if (!ok) return;
      if (id === selection.pickedDocId) { resetEditor(); selection.pickedDocId = null; closeDetail('writing'); }
      refresh();
    });
  });

  /* ---------- 全项目共用：一键新建并直接进入编辑器 ---------- */
  root.querySelectorAll('[data-quick-shared-doc]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const title = btn.dataset.quickSharedDoc;
      let created = null;
      const ok = await run('新建', async () => {
        created = await api.createDocument(store.currentId, {
          kind: TAB_KIND[tab],
          title,
          episode_id: null,
          content: '',
        });
      }, { btn });
      if (!ok || !created || !btn.isConnected) return;
      gotoEntry({ module: 'writing', sub: tab, param: created.id, onEnter: resetEditor });
    });
  });
  bindNewDocument(root, tab, resetEditor, signal);
  /* ---------- 修改文档标题（不重置编辑器未保存草稿） ---------- */
  const metaModal = root.querySelector('#dm-modal');
  if (metaModal) {
    const titleEl = root.querySelector('#dm-title');
    const saveBtn = root.querySelector('#dm-save');
    const episodeEl = root.querySelector('#dm-episode');
    if (episodeEl) {
      episodeEl.add(new Option('全项目共用', ''));
      for (const ep of store.episodes) episodeEl.add(new Option(`第 ${ep.seq} 集 · ${ep.title}`, String(ep.id)));
    }
    // 目录树里的「改名」可以指向任意文档，显式记录目标与原分集，避免保存时换集。
    let metaTargetDocId = null;
    let metaTargetDocEp = null;
    const close = () => {
      metaModal.hidden = true;
      saveBtn.disabled = false;
      metaTargetDocId = null;
      metaTargetDocEp = null;
    };

    root.querySelectorAll('[data-tree-doc-rename]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const docId = Number(btn.dataset.treeDocRename);
        if (!Number.isFinite(docId)) return;
        const epAttr = btn.dataset.docEp;
        metaTargetDocId = docId;
        metaTargetDocEp = epAttr ? Number(epAttr) : null;
        titleEl.value = btn.dataset.docTitle || '';
        if (episodeEl) episodeEl.value = epAttr;
        metaModal.hidden = false;
        titleEl.focus();
      });
    });

    const saveMeta = async () => {
      if (metaTargetDocId == null) return;
      const title = titleEl.value.trim();
      if (!title) return fieldError(titleEl, '请填写文档标题。');
      if (episodeEl && episodeEl.selectedIndex < 0) return fieldError(episodeEl, '请确认所属分集。');
      const targetId = metaTargetDocId;
      const destination = episodeEl ? Number(episodeEl.value) || null : metaTargetDocEp;
      const moving = destination !== metaTargetDocEp;
      if (moving && !(await confirmDanger({
        title: '移动章节', danger: false, okText: '确认移动',
        body: `将「${escapeHtml(title)}」移至「${escapeHtml(episodeEl.selectedOptions[0].textContent)}」？`,
      }))) return;
      if (!metaModal.isConnected || metaTargetDocId !== targetId) return;
      const ok = await run('保存文档信息', () => api.updateDocument(targetId, {
        title,
        episode_id: destination,
      }), { btn: saveBtn });
      if (!ok || !metaModal.isConnected) return;
      close();
      if (moving && targetId === selection.pickedDocId) {
        return gotoEntry({ module: 'writing', sub: tab, param: targetId });
      }
      refresh();
    };
    saveBtn?.addEventListener('click', saveMeta);
    root.querySelector('#dm-cancel')?.addEventListener('click', close);
    metaModal.addEventListener('click', (e) => { if (e.target === metaModal) close(); });
    bindModalDismiss(metaModal, close);
  }

  /* ---------- 新建一集（弹窗）：目录树右上角「+」 ---------- */
  const epNewModal = root.querySelector('#ep-new-modal');
  if (epNewModal) {
    const enTitle = root.querySelector('#en-title');
    const enSave = root.querySelector('#en-save');
    const close = () => { epNewModal.hidden = true; if (enSave) enSave.disabled = false; if (enTitle) enTitle.value = ''; };

    root.querySelectorAll('#doc-ep-new,[data-first-episode]').forEach(btn => btn.addEventListener('click', () => {
      if (enTitle) enTitle.value = '';
      epNewModal.hidden = false;
      enTitle?.focus();
    }));

    const saveNewEpisode = async () => {
      const title = enTitle?.value.trim() || '';
      if (!title) return fieldError(enTitle, '请填写集标题。');
      let created = null;
      const project = store.currentId;
      const ok = await run('新建一集', async () => {
        created = await api.createEpisode(project, title);
        await store.loadEpisodes(project);
      }, { btn: enSave });
      if (!ok || !created || !epNewModal.isConnected || project !== store.currentId) return;
      close();
      // 有未保存内容时只更新目录，保持编辑位置。
      if (preparation() && !editor.dirty && !editor.briefDraft) await store.selectEpisode(created.id);
      else refresh();
    };
    enSave?.addEventListener('click', saveNewEpisode);
    enTitle?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); saveNewEpisode(); } });
    root.querySelector('#en-cancel')?.addEventListener('click', close);
    epNewModal.addEventListener('click', (e) => { if (e.target === epNewModal) close(); });
    bindModalDismiss(epNewModal, close);
  }

  bindRenameEpisodeModal(
    root,
    '[data-tree-ep-rename]',
    (el) => {
      const id = Number(el.dataset.treeEpRename);
      return Number.isFinite(id) ? id : null;
    },
    refresh,
  );

  root.querySelectorAll('[data-tree-ep-del]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const delId = Number(btn.dataset.treeEpDel);
      if (!Number.isFinite(delId)) return;
      if (Number(root.querySelector('#doc-editor-title')?.dataset.docEp) === delId && hasUnsavedEdits()) {
        return draftNotice('本集还有未保存的改动。请先保存正文和简介，再删除分集。');
      }
      if (btn.disabled) return;
      const project = store.currentId;
      let all;
      btn.disabled = true;
      try {
        all = await api.documents(project, undefined, { signal });
      } catch {
        if (!signal?.aborted) draftNotice('无法核对本集的暂存稿，请联网后再试。');
        return;
      } finally {
        btn.disabled = false;
      }
      if (!btn.isConnected || project !== store.currentId) return;
      const affected = all.filter(d => d.episode_id === delId);
      const draft = affected.find(d => hasDraft(d.id));
      if (draft) return draftNotice(`「${draft.title}」还有未保存的改动。请先打开并保存，再删除分集。`);
      const docN = affected.length;
      const sure = await confirmDanger({
        title: '删除创作单元',
        body: `确定删除 <b>${escapeHtml(btn.dataset.epLabel || '这一集')}</b>？`
            + `${docN > 0 ? `它名下的 <b>${docN}</b> 份稿件、` : '它名下的稿件、'}`
            + `镜头、合成与产线运行会一并移除，此操作不可撤销（稿件正文可在 Git 历史中找回）。`,
        okText: '删除',
      });
      if (!sure || !btn.isConnected || affected.some(d => hasDraft(d.id))) return;
      const ok = await run('删除', async () => {
        await api.deleteEpisode(delId);
        await store.loadEpisodes(store.currentId);
      });
      if (!ok) return;
      const curEpAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
      if (curEpAttr && Number(curEpAttr) === delId) {
        resetEditor();
        selection.pickedDocId = null;
      }
      refresh();
    });
  });

  mountChapters(root);
  mountNovelScript(root, tab, signal, resetEditor);
  let references;
  if (tab === 1 || preparation()) {
    const epAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
    references = mountRefDrawer(root, {
      wrapSelector: '#doc-work-wrap',
      toggleSelector: '#doc-ref-toggle',
      preferredKind: tab === 0 ? 'script' : 'novel',
      episodeId: epAttr ? Number(epAttr) : store.currentEpisodeId,
      signal,
      excludeDocId: selection.pickedDocId,
    });
  }
  if (!root.querySelector('#doc-text') && references?.update) {
    api.assets(store.currentId, undefined, 'all', { signal, includeForms:true })
      .then(rows => { if (!signal?.aborted) references.update(rows); })
      .catch(() => { if (!signal?.aborted) references.update(null); });
  }
  return mountEditor(root, tab, refresh, resetEditor, signal, references);
}

export { renderDocs, mountDocs };
