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
import { bindExtraction } from './writing-extraction.js';
import { runAiSummaryExtract, cancelSummary } from './writing-summary.js';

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
  const hasBrief = Boolean(editor.briefDraft?.id === doc.id || String(doc.summary || '').trim() || String(doc.outro || '').trim());
  const briefHtml = hasBrief ? `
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
      <h2 id="doc-editor-title" data-doc-ep="${doc.episode_id ?? ''}">${escapeHtml(doc.title)}</h2>
      <span class="sub">${escapeHtml(doc.rel_path)}</span>
      <div class="right">
        ${tab === 1 && !preparation() ? `<button type="button" class="btn sm" id="doc-ref-toggle" title="右侧同屏只读对照同集或全项目小说原文">对照原稿</button>` : ''}
        ${canWrite ? `
          <button type="button" id="doc-status" class="doc-status-roller tone-${st.tone}"
                  data-status="${escapeHtml(st.curKey)}"
                  aria-label="当前状态：${escapeHtml(st.curLabel)}，点击切换为${escapeHtml(st.nextLabel)}"
                  title="点击滑动切换为「${escapeHtml(st.nextLabel)}」（左：下一状态「${escapeHtml(st.nextLabel)}」 · 右：上一状态「${escapeHtml(st.prevLabel)}」）">${st.html}</button>
          <button class="btn sm" id="doc-ai"
                  title="扩写／续写／润色／剧本化／提示词；结果先看 diff，确认后才写回">AI 改写</button>
          <button class="btn sm" id="doc-extract"
                  title="从正文抽取角色／场景／道具／镜头候选；证据要逐字对得上，人确认后才入资产">抽取</button>
          <span class="doc-save-group"><span class="chip ${editor.dirty ? 'amber' : 'green'}" id="doc-dirty" role="status">${editor.dirty ? '未保存' : '与盘上一致'}</span>
          <button class="btn sm primary" id="doc-save" ${canWrite ? '' : 'disabled'}>保存</button></span>`
        : `<span class="chip gray" title="只读角色没有编辑文档的权限">${escapeHtml(st.curLabel)}</span>`}
        <button class="btn sm" id="doc-hist">版本</button>
      </div>
    </div>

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

    ${editor.notice ? `<div class="bar ok">${escapeHtml(editor.notice)}</div>` : ''}

    ${briefHtml}

    ${preparation() ? readingTools + '<div class="prep-manuscript">' : ''}
    <textarea id="doc-text" data-focus-key="${doc.id}" class="ctl doc-area" spellcheck="false"
              ${canWrite ? '' : 'readonly'} placeholder="在这里写正文……">${escapeHtml(editor.draft ?? '')}</textarea>

    ${preparation() ? '<aside class="prep-proof" id="prep-copy" hidden></aside></div>' : ''}
    <div class="card-body u-card-foot u-foot-bar">
      <span class="sub" id="doc-count">${charCount(editor.draft)} 字</span>
      <span class="sub" id="doc-commit">${doc.git_commit ? '当前提交 ' + doc.git_commit.slice(0, 8) : '还没有提交记录'}</span>
      <span class="sub u-ml-auto" id="doc-updated" data-created="${escapeHtml(doc.created_at)}">创建 ${escapeHtml(doc.created_at)}
        · 改动 ${escapeHtml(doc.updated_at)}</span>
    </div>

    <div id="doc-hist-panel" hidden class="card-body u-bt">
      <p class="hint u-text-left">版本历史来自工作区的 Git 仓库，最多列最近 30 次。</p>
      <div id="doc-hist-list"><span class="sub">载入中…</span></div>
      <pre id="doc-diff" class="diff" hidden></pre>
    </div>
  </div>`;
}

function mountEditor(root, tab, refresh, resetEditor, signal, references) {
  /* ---------- 编辑器 ---------- */
  const ta = root.querySelector('#doc-text');
  if (!ta) return;
  const docId = selection.pickedDocId;
  const stopReading = mountReading(root, ta, docId, editor);
  const countEl = root.querySelector('#doc-count');
  const saveBtn = root.querySelector('#doc-save');
  const brief = bindBrief(root, ta, docId);
  const { scheduleMatched, dispose } = bindMatchedAssets(root, ta, signal, references);
  const setDirty = (v) => {
    editor.dirty = v;
    const chip = root.querySelector('#doc-dirty');
    if (chip) {
      chip.className = 'chip ' + (v ? 'amber' : 'green');
      chip.textContent = v ? '未保存' : '与盘上一致';
    }
  };

  ta.addEventListener('input', () => {
    editor.draft = ta.value;
    countEl.textContent = `${charCount(ta.value)} 字`;
    setDirty(true);
    // 只做局部重扫：250ms 防抖，落点在 #doc-matched-*，不重绘编辑器
    scheduleMatched();
    // 一开始打字就顺手拿锁：界面能在别人那边显示"谁在改"，
    // 而不是等到保存被 423 挡回来才发现有人在写同一份
    if (!editor.locking && editor.draftVersion !== null) {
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
      treeDot.className = `doc-status-dot tone-${st.tone}`;
      treeDot.setAttribute('title', `状态：${st.curLabel}`);
      treeDot.setAttribute('aria-label', `状态：${st.curLabel}`);
    }
  });

  let saving = false;
  const save = async () => {
    if (saving) return false;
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
      editor.draftVersion = out.version;
      editor.serverCopy = null;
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
      await store.load();
    } catch (err) {
      if (editor.draftFor !== docId || !ta.isConnected) return false;
      if (err.status === 409) {
        // 不覆盖、也不自动合并：把人正在写的东西留着，另把盘上那份取下来对照
        editor.notice = '';
        editor.lockWarn = '';
        try { editor.serverCopy = (await api.docContent(docId)).content; } catch { editor.serverCopy = '（取不到）'; }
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
    discard: resetEditor,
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
    }).then((sure) => {
      if (!sure) return;
      editor.draft = editor.serverCopy;
      api.docContent(docId)
        .then((d) => { if (selection.pickedDocId === docId) editor.draftVersion = d.version; })
        .catch(() => {});   // 令牌没换成：下次保存照样撞 409，那一屏会教人怎么补救
      editor.serverCopy = null;
      setDirty(false);
      refresh();
    });
  });
  root.querySelector('#doc-conflict-refresh')?.addEventListener('click', async () => {
    // 只换令牌，不换文本：等于"我对照过了，确认用我这份覆盖"
    const d = await api.docContent(docId).catch(() => null);
    if (!d) return;
    if (selection.pickedDocId !== docId) return;   // 等的期间切走了：别把旧文档的令牌写到新文档上
    editor.draftVersion = d.version;
    editor.serverCopy = null;
    editor.notice = '版本令牌已更新。再点「保存」会用你这边这份覆盖盘上那份。';
    refresh();
  });
  bindVersions(root, docId);
  bindRewrite(root, ta, docId);
  const disposeExtraction = bindExtraction(root, docId, save);
  return () => { stopReading?.(); disposeExtraction?.(); brief?.dispose(); dispose(); };
}

function bindBrief(root, ta, docId) {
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
    }
    status.textContent = saving ? '保存中…' : changed() ? '有未保存的修改' : '与已保存版本一致';
    status.classList.toggle('pending', changed());
  };
  const finish = () => {
    editor.briefDraft = null;
    cancelSummary(summary);
    summary.value = saved.summary;
    outro.value = saved.outro;
    edit.hidden = false;
    area.hidden = true;
    view.hidden = false;
    bar.hidden = !saved.summary && !saved.outro;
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
    dirty: () => saving || (!area.hidden && changed()), save,
    dispose: () => { disposed = true; cancelSummary(summary); },
  };
}

function bindVersions(root, docId) {
  /* ---------- 版本历史 ---------- */
  const histBtn = root.querySelector('#doc-hist');
  const panel = root.querySelector('#doc-hist-panel');
  histBtn?.addEventListener('click', async () => {
    panel.hidden = !panel.hidden;
    if (panel.hidden) return;
    const listEl = root.querySelector('#doc-hist-list');
    try {
      const vs = await api.docVersions(docId);
      listEl.innerHTML = vs.length ? vs.map((v) => `
        <div class="ver" data-ver="${escapeHtml(v.commit)}">
          <span class="mono v-sha">${escapeHtml(v.commit.slice(0, 8))}</span>
          <span class="v-subj" title="${escapeHtml(v.subject)}">${escapeHtml(v.subject)}</span>
          <span class="v-when">${escapeHtml(v.at)} · ${escapeHtml(v.author)}</span>
          <button class="btn sm" data-diff>看差异</button>
        </div>`).join('') : '<p class="hint u-text-left">还没有提交记录。</p>';
      listEl.querySelectorAll('[data-ver]').forEach((row) => {
        row.addEventListener('click', async () => {
          const pre = root.querySelector('#doc-diff');
          pre.hidden = false;
          pre.textContent = '载入中…';
          try {
            pre.textContent = (await api.docDiff(docId, row.dataset.ver)).diff;
          } catch (err) { pre.textContent = `读不到这一版：${err.message}`; }
        });
      });
    } catch (err) {
      listEl.innerHTML = `<p class="t-bad">${escapeHtml(err.message)}</p>`;
    }
  });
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
  root.querySelectorAll('.bar').forEach((b) => b.remove());
  if (editor.lockWarn) upsertBar(root, 'warn', editor.lockWarn);
  if (editor.notice && editor.serverCopy === null) upsertBar(root, 'ok', editor.notice);
  if (editor.serverCopy !== null) {
    window.dispatchEvent(new CustomEvent('app:refresh'));
  }
}

function upsertBar(root, kind, text) {
  const bar = document.createElement('div');
  bar.className = `bar ${kind}`;
  bar.textContent = text;
  const ta = root.querySelector('#doc-text');
  (ta ? ta.parentElement : root.querySelector('.card')).insertBefore(
    bar, ta || root.querySelector('.card > *'));
  return bar;
}

export { editorHtml, mountEditor };
