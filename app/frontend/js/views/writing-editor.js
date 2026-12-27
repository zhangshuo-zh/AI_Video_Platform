import { tabDraft, draftNotice } from '../studio/drafts.js';
import { preparation } from '../workspace/preparation.js';
import { readingTools, mountReading } from '../workspace/reading.js';
import { DOC_STATUS_ORDER, DOC_STATUS, charCount } from './writing-shared.js';
import { escapeHtml, run, pulseSaved, confirmDanger } from '../util.js';
import { store } from '../store.js';
import { editor, selection } from './writing-state.js';
import { bindMatchedAssets } from './writing-matched-assets.js';
import { api } from '../api.js';
import { setEditSession } from '../edit-session.js';
import { bindRewrite } from './writing-rewrite.js';
import { manuscriptToolbar, manuscriptNotes, mountManuscriptReader } from './novel-reader.js';
import { bindExtraction } from './writing-extraction.js';
import { runAiSummaryExtract, cancelSummary } from './writing-summary.js';
import { bindVersions } from './novel-versions.js';

function docStatusRollerInner(status) {
  const idx = Math.max(0, DOC_STATUS_ORDER.indexOf(status));
  const curKey = DOC_STATUS_ORDER[idx];
  const nextKey = DOC_STATUS_ORDER[(idx + 1) % DOC_STATUS_ORDER.length];
  const prevKey = DOC_STATUS_ORDER[(idx + DOC_STATUS_ORDER.length - 1) % DOC_STATUS_ORDER.length];
  const [curLabel, tone] = DOC_STATUS[curKey] || [escapeHtml(status), 'gray'];
  const [nextLabel] = DOC_STATUS[nextKey] || [nextKey];
  const [prevLabel] = DOC_STATUS[prevKey] || [prevKey];
  return {
    curKey, nextKey, curLabel, nextLabel, prevLabel, tone,
    html: `<span class="dsr-viewport">
      <span class="dsr-peek left" aria-hidden="true">${escapeHtml(nextLabel.slice(0, 1))}</span>
      <span class="dsr-incoming" aria-hidden="true">${escapeHtml(nextLabel)}</span>
      <span class="dsr-cur">${escapeHtml(curLabel)}</span>
      <span class="dsr-peek right" aria-hidden="true">${escapeHtml(prevLabel.slice(0, 1))}</span>
    </span>`,
  };
}

function briefRowsHtml(summary, outro) {
  const s = String(summary || '').trim();
  const o = String(outro || '').trim();
  return [
    s ? `<div class="doc-brief-row"><span class="doc-brief-k">故事简介</span><p class="doc-brief-v" id="doc-brief-summary">${escapeHtml(s)}</p></div>` : '',
    o ? `<div class="doc-brief-row"><span class="doc-brief-k">文末引子</span><p class="doc-brief-v" id="doc-brief-outro">${escapeHtml(o)}</p></div>` : '',
  ].join('');
}

function editorHtml(doc, tab) {
  const canWrite = store.can('doc:write');
  const heldByOther = doc.lock_holder_name && doc.lock_holder_id !== store.user?.id;
  const st = docStatusRollerInner(doc.status);
  const actions = canWrite ? `          <button class="btn sm" id="doc-ai"
                  title="扩写／续写／润色／剧本化／提示词；结果先看 diff，确认后才写回">${tab === 0 ? 'AI 改写' : 'AI 改编'}</button>
          <button class="btn sm" id="doc-extract"
                  title="从正文抽取角色／场景／道具／镜头候选；证据要逐字对得上，人确认后才入资产">${tab === 0 ? '文本提取' : '分镜提取'}</button>
` : '';
  const history = '<button class="btn sm" id="doc-hist">版本对比</button>';
  const hasBrief = Boolean(editor.briefDraft?.id === doc.id || String(doc.summary || '').trim() || String(doc.outro || '').trim());
  const briefHtml = hasBrief || canWrite ? `
    <details class="doc-brief-bar" id="doc-brief-bar" open>
      <summary class="doc-brief-head">
        <span class="doc-brief-title">故事简介 / 文末引子</span>
        ${canWrite ? '<button type="button" class="btn xs doc-brief-edit-btn" id="doc-brief-edit">编辑</button>' : ''}
      </summary>
      <div class="doc-brief-body" id="doc-brief-view">${briefRowsHtml(doc.summary, doc.outro)}</div>
      ${canWrite ? `<div class="doc-brief-edit" id="doc-brief-edit-area" hidden>
        <div class="doc-brief-field-head">
          <label for="doc-brief-summary-input">故事简介</label>
          <button type="button" class="nd-file-btn" id="doc-brief-summary-ai">AI 提炼</button>
        </div>
        <textarea id="doc-brief-summary-input" class="ctl" rows="2" maxlength="1000"
                  placeholder="故事简介（可留空）">${escapeHtml(doc.summary || '')}</textarea>
        <label class="doc-brief-field" for="doc-brief-outro-input"><span>文末引子</span>
          <input id="doc-brief-outro-input" class="ctl" maxlength="500"
                 placeholder="文末引子 / 结尾钩子（可留空）" value="${escapeHtml(doc.outro || '')}">
        </label>
        <div class="doc-brief-edit-actions">
          <span class="doc-brief-status" id="doc-brief-status" role="status"></span>
          <span class="doc-brief-err" id="doc-brief-err" role="alert"></span>
          <button type="button" class="btn xs" id="doc-brief-cancel">取消</button>
          <button type="button" class="btn xs primary" id="doc-brief-save">保存</button>
        </div>
      </div>` : ''}
    </details>` : '';
  return `
  <div class="card">
    <div class="card-head">
      ${preparation() ? '' : `<button type="button" class="btn sm" id="doc-tree-toggle" aria-controls="doc-directory"
        aria-expanded="${!selection.docTreeCollapsed}" title="${selection.docTreeCollapsed ? '展开' : '收起'}文稿目录">
        <svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-sub-book"/></svg>目录</button>`}
      ${doc.episode_id == null ? '<span class="chip blue">全项目共用</span>' : ''}
      <h2 id="doc-editor-title" data-doc-ep="${doc.episode_id ?? ''}">${escapeHtml(doc.title)}</h2>
      <div class="right">
        ${canWrite ? `
          <button type="button" id="doc-status" class="doc-status-roller tone-${st.tone}"
                  data-status="${escapeHtml(st.curKey)}"
                  aria-label="当前状态：${escapeHtml(st.curLabel)}，点击切换为${escapeHtml(st.nextLabel)}"
                  title="点击滑动切换为「${escapeHtml(st.nextLabel)}」（左：下一状态「${escapeHtml(st.nextLabel)}」 · 右：上一状态「${escapeHtml(st.prevLabel)}」）">${st.html}</button>
          <span class="doc-save-group"><span class="chip ${editor.dirty ? 'amber' : 'green'}" id="doc-dirty" role="status">${editor.dirty ? '未保存' : '与盘上一致'}</span>
          <button class="btn sm primary" id="doc-save" ${canWrite ? '' : 'disabled'}>保存</button></span>`
        : `<span class="chip gray" title="只读角色没有编辑文档的权限">${escapeHtml(st.curLabel)}</span>`}
      </div>
    </div>
    ${manuscriptToolbar(actions, history, tab === 1)}

    ${editor.lockWarn || (heldByOther && !editor.lockWarn) ? `<div class="bar warn">
        ${escapeHtml(editor.lockWarn || `${doc.lock_holder_name} 正在编辑这一份（锁到 ${doc.lock_expires_at} 自己松开）。
        现在写不会覆盖对方——保存会被后端拦住，直到对方保存或锁过期。`)}
      </div>` : ''}

    ${editor.serverCopy !== null ? `<div class="bar bad">
        <p><b>版本冲突。</b>你手上的令牌对应的正文已经不是盘上这一份了（有人在你之后保存过，
        或者在编辑器外面改过）。下面左边是你正在写的，右边是现在盘上的。</p>
        <div class="cmp">
          <div><span class="grp">我这边的草稿（还没存）</span>
            <pre class="diff keep">${escapeHtml(editor.draft ?? '')}</pre></div>
          <div><span class="grp">工作区里现在这份</span>
            <pre class="diff">${escapeHtml(editor.serverCopy)}</pre></div>
        </div>
        <p class="row u-gap-8">
          <button class="btn sm" id="doc-conflict-use">用盘上这份，丢掉我的草稿</button>
          <button class="btn sm" id="doc-conflict-refresh">刷新版本令牌</button>
        </p>
        <p class="hint u-text-left">「刷新版本令牌」＝ 对照过了，确认要用我这边这份覆盖盘上那份。</p>
      </div>` : ''}

    ${editor.notice ? `<div class="bar ${editor.dirty || editor.briefDraft ? 'warn' : 'ok'}">${escapeHtml(editor.notice)}</div>` : ''}

    <div class="np-canvas">${manuscriptNotes(briefHtml, tab === 1)}

    ${preparation() ? readingTools + '<div class="prep-manuscript">' : ''}
    <textarea id="doc-text" aria-labelledby="doc-editor-title" data-focus-key="${doc.id}" class="ctl doc-area" spellcheck="false"
              ${canWrite ? '' : 'readonly'} placeholder="在这里写正文……">
${escapeHtml(editor.draft ?? '')}</textarea>
    ${tab === 1 ? '<article id="sp-paper" tabindex="0" aria-label="剧本排版阅读" hidden></article>' : ''}

    ${preparation() ? '<aside class="prep-proof" id="prep-copy" hidden></aside></div>' : ''}
    </div>
    <div class="card-body u-card-foot u-foot-bar">
      <button class="btn sm" type="button" data-np-step="-1">上一篇</button>
      <button class="btn sm" type="button" data-np-step="1">下一篇</button>
      <span class="sub" data-np-progress></span>
      <details class="doc-file-info"><summary>文稿信息</summary>
        <code>${escapeHtml(doc.rel_path)}</code></details>
      <span class="sub" id="doc-count">${charCount(editor.draft)} 字</span>
      <span class="sub" id="doc-commit">${doc.git_commit ? '当前提交 ' + doc.git_commit.slice(0, 8) : '还没有提交记录'}</span>
      <span class="sub u-ml-auto" id="doc-updated" data-created="${escapeHtml(doc.created_at)}">创建 ${escapeHtml(doc.created_at)}
        · 改动 ${escapeHtml(doc.updated_at)}</span>
    </div>

  </div>`;
}

function mountEditor(root, tab, refresh, resetEditor, signal, references) {
  /* ---------- 编辑器 ---------- */
  const ta = root.querySelector('#doc-text');
  if (!ta) return;
  const docId = selection.pickedDocId;
  if (!editor.dirty) editor.cleanText = ta.value;
  const stopReading = mountReading(root, ta, docId, editor);
  // 路由确认离开后旧控件有时仍会收到最后一次输入，须带上这份稿自己的基线。
  let mountedVersion = editor.draftVersion;
  let saving = false;
  const countEl = root.querySelector('#doc-count');
  const saveBtn = root.querySelector('#doc-save');
  const bodyBox = tabDraft('document', store.currentId, docId);
  const briefBox = tabDraft('brief', store.currentId, docId);
  const brief = bindBrief(root, ta, docId, briefBox);
  const persist = () => bodyBox.write(editor.dirty ? { text: editor.draft, version: editor.draftVersion } : null);
  const { scheduleMatched, dispose } = bindMatchedAssets(root, ta, signal, references);
  const setDirty = (v) => {
    editor.dirty = v;
    persist();
    const chip = root.querySelector('#doc-dirty');
    if (chip) {
      chip.className = 'chip ' + (v ? 'amber' : 'green');
      chip.textContent = v ? '未保存' : '与盘上一致';
    }
  };

  ta.addEventListener('input', () => {
    if (!ta.isConnected) return;
    if (editor.draftFor !== docId) {
      const kept = bodyBox.write({ text: ta.value, version: mountedVersion });
      if (kept) draftNotice('切稿期间的输入已暂存到原稿。');
      return;
    }
    editor.draft = ta.value;
    countEl.textContent = `${charCount(ta.value)} 字`;
    setDirty(saving || editor.serverCopy !== null || editor.cleanText === null || ta.value !== editor.cleanText);
    // 只做局部重扫：250ms 防抖，落点在 #doc-matched-*，不重绘编辑器
    scheduleMatched();
    // 一开始打字就顺手拿锁：界面能在别人那边显示"谁在改"，
    // 而不是等到保存被 423 挡回来才发现有人在写同一份
    if (editor.dirty && !editor.locking && editor.draftVersion !== null) {
      editor.locking = true;
      api.lockDocument(docId)
        .then((r) => {
          if (signal?.aborted || editor.draftFor !== docId) return;
          if (r.state === 'held') {
            editor.lockWarn = `${r.holder_name} 正在编辑这一份（锁到 ${r.expires_at} 自己松开）。`
                     + '现在保存会被后端拦住，不会被覆盖。';
            paintBars(root);
          }
        })
        .catch(() => { if (!signal?.aborted && editor.draftFor === docId) editor.locking = false; });   // 拿锁失败不挡住打字：保存那一关还有后端把关
    }
  });

  let statusBusy = false;
  root.querySelector('#doc-status')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (statusBusy) return;
    statusBusy = true;
    const cur = btn.dataset.status || 'draft';
    const next = DOC_STATUS_ORDER[(DOC_STATUS_ORDER.indexOf(cur) + 1) % DOC_STATUS_ORDER.length];
    btn.classList.add('is-sliding');
    const animWait = new Promise((r) => setTimeout(r, 230));
    let ok = false;
    try {
      const [res] = await Promise.all([
        run('改状态', async () => {
          await api.setDocumentStatus(docId, next);
          await store.load();                 // 项目中心的"已定稿"计数跟着走
        }, { btn }),
        animWait,
      ]);
      ok = Boolean(res);
    } finally {
      statusBusy = false;
    }
    if (!btn.isConnected) return;
    btn.classList.remove('is-sliding');
    if (!ok) return;
    const st = docStatusRollerInner(next);
    btn.className = `doc-status-roller tone-${st.tone}`;
    btn.dataset.status = st.curKey;
    btn.setAttribute('aria-label', `当前状态：${st.curLabel}，点击切换为${st.nextLabel}`);
    btn.title = `点击滑动切换为「${st.nextLabel}」（左：下一状态「${st.nextLabel}」 · 右：上一状态「${st.prevLabel}」）`;
    btn.innerHTML = st.html;
    const treeDot = root.querySelector(`.tree [data-doc="${docId}"] .doc-status-dot`);
    if (treeDot) {
      treeDot.closest('[data-doc]').dataset.stage = st.curKey;
      root.querySelector('#doc-directory').dispatchEvent(new Event('stage-change'));
      treeDot.className = `doc-status-dot tone-${st.tone}`;
      treeDot.setAttribute('title', `状态：${st.curLabel}`);
      treeDot.setAttribute('aria-label', `状态：${st.curLabel}`);
    }
  });

  const save = async () => {
    if (saving || !ta.isConnected || editor.draftFor !== docId) return false;
    saving = true;
    const submitted = ta.value;
    const version = editor.draftVersion;
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = '保存中';
    }
    editor.notice = '';
    try {
      const out = await api.saveDocContent(docId, submitted, version);
      if (editor.draftFor !== docId || !ta.isConnected) return false;
      editor.draft = ta.value;
      mountedVersion = editor.draftVersion = out.version;
      editor.serverCopy = null;
      editor.cleanText = submitted;
      editor.locking = false;
      setDirty(ta.value !== submitted);
      ta.dispatchEvent(new Event('writing-saved'));
      // 底部那行"当前提交 / 改动"要当场换掉：不换的话刚存完还写着旧的提交号与旧时间，
      // 人对着它没法判断这次到底存没存上（提示条只活到下一次操作）
      const commitEl = root.querySelector('#doc-commit');
      if (commitEl) {
        commitEl.textContent = out.git_commit
          ? `当前提交 ${out.git_commit.slice(0, 8)}` : '还没有提交记录';
      }
      const updEl = root.querySelector('#doc-updated');
      if (updEl) {
        updEl.textContent = `创建 ${updEl.dataset.created} · 改动 ${out.updated_at}`;
      }
      editor.notice = out.changed
        ? `已保存并提交（${(out.git_commit || '').slice(0, 8)}）`
        : '内容和上一版一样，没有产生新提交';
      if (editor.dirty) editor.notice += '；保存期间的新改动尚未保存';
      editor.lockWarn = '';
      // 按钮自己亮一下：这一屏的保存是高频动作，每次弹 toast 会烦；
      // 而只靠「未保存」chip 从琥珀变绿，人未必往那儿看。
      pulseSaved(saveBtn);
      try { await store.load(); }
      catch { if (ta.isConnected) editor.notice += '。正文已保存，列表暂时未刷新。'; }
    } catch (err) {
      if (editor.draftFor !== docId || !ta.isConnected) return false;
      if (err.status === 409) {
        // 不覆盖、也不自动合并：把人正在写的东西留着，另把盘上那份取下来对照
        editor.notice = '';
        editor.lockWarn = '';
        try {
          const remote = await api.docContent(docId);
          if (ta.isConnected && editor.draftFor === docId) editor.serverCopy = remote.content;
        } catch {
          if (ta.isConnected) editor.lockWarn = '盘上版本已变化，暂时无法读取对照。请保留草稿，联网后重试。';
        }
      } else if (err.status === 423) {
        editor.lockWarn = err.message;
      } else {
        editor.notice = '';
        editor.lockWarn = `${err.message}`;
      }
    } finally {
      saving = false;
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = '保存';
      }
      if (ta.isConnected) paintBars(root);
    }
    return !editor.dirty;
  };
  const editorProject = store.currentId;
  setEditSession({
    dirty: () => editor.dirty || saving || Boolean(brief?.dirty()),
    matches: (target) => target.view === 'writing' && target.project === editorProject && target.sub === tab
      && (target.episode == null || target.episode === store.currentEpisodeId) && (target.document == null || target.document === docId),
    save: async () => {
      if (brief?.dirty() && !(await brief.save())) return;
      if (editor.dirty) await save();
    },
    // 切集写回失败会保留旧页面。重新挂载，以原版本恢复被暂存的正文。
    resume: () => {
      if (ta.isConnected && editor.draftFor == null && selection.pickedDocId === docId
          && store.currentId === editorProject) refresh();
    },
    busy: () => saving || brief?.busy(),
    keep: () => {
      if (saving || brief?.busy() || (editor.dirty && !persist())
          || (editor.briefDraft && !briefBox.write(editor.briefDraft))) return false;
      resetEditor();
      return true;
    },
    discard: () => {
      bodyBox.write(null);
      briefBox.write(null);
      resetEditor();
    },
    cancel: () => {
      if (ta.isConnected) ta.focus({ preventScroll: true });
    },
  });
  saveBtn?.addEventListener('click', save);
  ta.addEventListener('keydown', (e) => {
    // Cmd/Ctrl+S：写稿的人一定会按它。浏览器自己的"保存网页"不能放出来
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (saveBtn && !saveBtn.disabled) save();
    }
  });

  root.querySelector('#doc-conflict-use')?.addEventListener('click', () => {
    // 这一步会丢自己的草稿，所以二次确认
    confirmDanger({
      title: '用盘上这份',
      body: '你这边<b>没保存的草稿会被丢掉</b>，编辑器换成工作区里现在这份。',
      okText: '丢掉我的草稿',
    }).then(async (sure) => {
      if (!sure || saving || !ta.isConnected) return;
      const previous = ta.value;
      const current = await api.docContent(docId).catch(() => null);
      if (!ta.isConnected || editor.draftFor !== docId || saving || editor.serverCopy === null) return;
      if (!current || previous !== ta.value) return draftNotice('无法安全替换，已保留你的草稿。请重新核对。');
      editor.draft = current.content;
      editor.draftVersion = current.version;
      editor.notice = '已载入盘上最新版本。';
      editor.serverCopy = null;
      setDirty(false);
      refresh();
    });
  });
  root.querySelector('#doc-conflict-refresh')?.addEventListener('click', async () => {
    const reviewed = editor.serverCopy;
    if (saving || reviewed === null) return;
    const d = await api.docContent(docId).catch(() => null);
    if (saving || !ta.isConnected || editor.draftFor !== docId || reviewed !== editor.serverCopy) return;
    if (!d) return draftNotice('未能读取最新版本，已保留你的草稿。');
    if (reviewed !== d.content) {
      editor.serverCopy = d.content;
      draftNotice('盘上内容又有变化，请重新核对。');
      refresh();
      return;
    }
    editor.cleanText = d.content;
    mountedVersion = editor.draftVersion = d.version;
    editor.serverCopy = null;
    persist();
    editor.notice = '版本令牌已更新。再点「保存」会用你这边这份覆盖盘上那份。';
    refresh();
  });
  bindVersions(root, docId, editor, signal);
  bindRewrite(root, ta, docId, save, signal);
  const stopReader = mountManuscriptReader(root, ta, editor, signal, tab === 1);
  const disposeExtraction = bindExtraction(root, docId, save);
  return () => { stopReader(); stopReading?.(); disposeExtraction?.(); brief?.dispose(); dispose(); };
}

function bindBrief(root, ta, docId, briefBox) {
  const bar = root.querySelector('#doc-brief-bar');
  const area = bar?.querySelector('#doc-brief-edit-area');
  if (!area) return null;
  const pid = store.currentId;
  const summary = area.querySelector('#doc-brief-summary-input');
  const outro = area.querySelector('#doc-brief-outro-input');
  const aiBtn = area.querySelector('#doc-brief-summary-ai');
  const view = bar.querySelector('#doc-brief-view');
  const edit = bar.querySelector('#doc-brief-edit');
  const cancel = area.querySelector('#doc-brief-cancel');
  const submit = area.querySelector('#doc-brief-save');
  const status = area.querySelector('#doc-brief-status');
  const error = area.querySelector('#doc-brief-err');
  const read = () => ({ summary: summary.value.trim(), outro: outro.value.trim() });
  let saved = read();
  let saving = false;
  let disposed = false;
  const active = () => !disposed && bar.isConnected && store.currentId === pid
    && selection.pickedDocId === docId;
  const changed = () => read().summary !== saved.summary || read().outro !== saved.outro;
  const paint = () => {
    if (active()) {
      editor.briefDraft = changed() ? { id: docId, saved, summary: summary.value, outro: outro.value } : null;
      briefBox.write(editor.briefDraft);
    }
    status.textContent = saving ? '保存中…' : changed() ? '有未保存的修改' : '与已保存版本一致';
    status.classList.toggle('pending', changed());
  };
  const finish = () => {
    editor.briefDraft = null;
    briefBox.write(null);
    cancelSummary(summary);
    summary.value = saved.summary;
    outro.value = saved.outro;
    edit.hidden = false;
    area.hidden = true;
    view.hidden = false;
    bar.hidden = !bar.closest('.np-view') && !saved.summary && !saved.outro;
  };
  edit.addEventListener('click', (event) => {
    event.preventDefault();
    bar.open = true;
    edit.hidden = true;
    view.hidden = true;
    area.hidden = false;
    error.textContent = '';
    paint();
    summary.focus();
  });
  const draft = editor.briefDraft;
  if (draft?.id === docId) {
    saved = draft.saved;
    summary.value = draft.summary;
    outro.value = draft.outro;
    edit.click();
  }
  area.addEventListener('input', () => { error.textContent = ''; paint(); });
  aiBtn.addEventListener('click', () => runAiSummaryExtract({
    btn: aiBtn, targetInput: summary,
    getTitle: () => root.querySelector('#doc-editor-title')?.textContent?.trim() || '',
    getContent: () => ta.value,
  }));
  cancel.addEventListener('click', finish);
  async function save() {
    if (!active() || saving) return false;
    const snapshot = read();
    saving = true;
    submit.disabled = cancel.disabled = true;
    error.textContent = '';
    paint();
    try {
      await api.patchDocument(docId, {
        base_summary: saved.summary, base_outro: saved.outro, ...snapshot,
      });
      if (!active()) return false;
      saved = snapshot;
      view.innerHTML = briefRowsHtml(saved.summary, saved.outro);
      if (changed()) return false;
      finish();
      return true;
    } catch (err) {
      if (active()) error.textContent = err.message || '保存失败';
      return false;
    } finally {
      saving = false;
      submit.disabled = cancel.disabled = false;
      paint();
    }
  }
  submit.addEventListener('click', save);
  return {
    busy: () => saving,
    dirty: () => saving || (!area.hidden && changed()), save,
    dispose: () => { disposed = true; cancelSummary(summary); },
  };
}

/**
 * 编辑器上方那三条提示（保存结果 / 别人持锁 / 版本冲突）的唯一画法。
 *
 * 为什么不用整页 refresh()：打字途中重绘会把光标位置和输入法未上屏的合成串一起弄丢，
 * 写稿的人对这两件事极其敏感。所以只动这一小块 DOM。
 * 唯一的例外是冲突对照（serverCopy）——那要摆两个 <pre>，结构变了，只能重绘整块；
 * 那时候人刚点了保存、不在输入状态，丢不了东西。
 */
function paintBars(root) {
  root.querySelectorAll('#doc-work-wrap > .card > .bar').forEach((b) => b.remove());
  if (editor.lockWarn) upsertBar(root, 'warn', editor.lockWarn);
  if (editor.notice && editor.serverCopy === null) upsertBar(root, editor.dirty || editor.briefDraft ? 'warn' : 'ok', editor.notice);
  if (editor.serverCopy !== null) {
    window.dispatchEvent(new CustomEvent('app:refresh'));
  }
}

function upsertBar(root, kind, text) {
  const bar = document.createElement('div');
  bar.className = `bar ${kind}`;
  bar.textContent = text;
  const card = root.querySelector('#doc-work-wrap > .card');
  card?.querySelector('.card-head')?.after(bar);
  return bar;
}

export { editorHtml, mountEditor };
