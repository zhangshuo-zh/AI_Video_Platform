import { scriptScenes, sceneAt } from './script-format.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { changedSpan, selectRange } from '../ui/text-evidence.js';

// 版本接口返回 git show 的单次提交补丁，不提供旧稿全文。只解析 @@ 内的内容，
// 作者、路径和文件头都不算正文，文中以 --- 或 +++ 开头的行则必须原样保留。
function parseChanges(patch) {
  const groups = [];
  let left = 0, right = 0, inside = false, group;
  for (const line of patch.split('\n')) {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    if (hunk) {
      left = Number(hunk[1]);
      right = Number(hunk[2]);
      group = null;
      inside = true;
    } else if (inside) {
      const op = line[0];
      if (op === ' ') {
        left++;
        right++;
        group = null;
      } else if (op === '-' || op === '+') {
        if (!group) {
          group = { left, right, before:[], after:[] };
          groups.push(group);
        }
        if (op === '-') {
          group.before.push(line.slice(1));
          left++;
        } else {
          group.after.push(line.slice(1));
          right++;
        }
      } else if (op !== '\\') inside = false;
    }
  }
  return groups;
}

// 对齐连续改写的段落。遇到插入或删除，向两侧最多找 32 行相同的后文；
// 无法在窗口内对齐就合成一段。只保留真实行号，避免长文全量两两比较。
function nextAnchor(a, b, i, j) {
  const seenA = new Map(), seenB = new Map();
  for (let d = 0; d < 32; d++) {
    if (i + d < a.length) {
      const line = a[i+d];
      if (seenB.has(line)) return [i+d, seenB.get(line)];
      if (!seenA.has(line)) seenA.set(line, i+d);
    }
    if (j + d < b.length) {
      const line = b[j+d];
      if (seenA.has(line)) return [seenA.get(line), j+d];
      if (!seenB.has(line)) seenB.set(line, j+d);
    }
  }
  return [a.length, b.length];
}

// 保存端给非空文稿补一个结尾换行。真实空行仍须保留，定位偏移按 textarea 的 UTF-16 计算。
function draftChanges(saved, draft) {
  const lines = text => text ? text.replace(/\n$/, '').split('\n') : [];
  const a = lines(saved), b = lines(draft), groups = [];
  while (a.length && b.length && a.at(-1) === b.at(-1)) { a.pop(); b.pop(); }
  let i = 0, j = 0, offset = 0;
  while (i < a.length || j < b.length) {
    if (a[i] === b[j]) {
      offset += b[j].length + 1;
      i++;
      j++;
      continue;
    }
    const [endA, endB] = nextAnchor(a, b, i, j);
    const after = b.slice(j, endB);
    groups.push({ left:i+1, right:j+1, before:a.slice(i, endA), after, offset });
    for (const line of after) offset += line.length + 1;
    i = endA;
    j = endB;
  }
  return groups;
}

function highlight(group) {
  const before = group.before.join('\n'), after = group.after.join('\n');
  let { start, a, b } = changedSpan(before, after) || { start:0, a:before.length, b:after.length };
  // 两个表情的高位代理相同时，首个差异可能落在代理对的中间。
  const splits = (value, at) => at > 0 && /[\uDC00-\uDFFF]/.test(value.charAt(at));
  if (splits(before,start) || splits(after,start)) start--;
  if (splits(before,a) || splits(after,b)) { a++; b++; }
  return { before, after, start, a, b };
}

function side(title, line, count, text, start, end) {
  const range = count > 1 ? `第 ${line}–${line+count-1} 行` : `第 ${line} 行`;
  const body = !count ? '<span class="nv-blank">本段无内容</span>' : !text ? '<mark>空行</mark>' :
    esc(text.slice(0,start)) + '<mark>' + esc(text.slice(start,end)) + '</mark>' + esc(text.slice(end));
  return `<section class="nv-side"><h4>${title}<span>${count ? range : ''}</span></h4><p>${body}</p></section>`;
}

function navigation(index, size, draft) {
  return `<div class="nv-actions">
    <button type="button" class="btn sm" data-nv-prev ${index === 0 ? 'disabled' : ''}>上一处</button>
    <span role="status">${index + 1} / ${size}</span>
    <button type="button" class="btn sm" data-nv-next ${index + 1 >= size ? 'disabled' : ''}>下一处</button>
    ${draft ? '<button type="button" class="btn sm primary" data-nv-locate>定位正文</button>' : ''}
  </div>`;
}

function panelHtml(name, dirty) {
  return `<header class="nv-header">
    <div><h2 id="nv-title">版本对比</h2><p>${esc(name)}</p></div>
    <button type="button" class="btn sm" data-nv-close autofocus>关闭</button>
  </header>
  <div class="nv-tabs" role="group" aria-label="对比方式">
    <button type="button" data-nv-tab="history">版本记录</button>
    <button type="button" data-nv-tab="draft">草稿对照${dirty ? ' · 未保存' : ''}</button>
  </div>
  <div class="nv-work">
    <div id="doc-hist-list"></div>
    <div class="nv-view" aria-label="改动明细" tabindex="0"></div>
  </div>`;
}

// 系统生成的标题含内部稿件类型；自定义提交说明不改写，悬停可核对原文。
function subject(value) {
  return esc(value.replace(/^(保存|新建) (novel|script)：/, (_, op, kind) =>
    op + (kind === 'novel' ? '小说' : '剧本') + ' · '));
}

function historyOptions(items) {
  const choices = items.map((v, i) => {
    const name = `${i === 0 ? '最新 · ' : ''}${v.commit.slice(0,8)} · ${v.at} · ${v.author}`;
    return `<option value="${esc(v.commit)}">${esc(name)}</option>`;
  });
  const list = items.map((v,i) => `<button type="button" class="nv-entry" data-ver="${esc(v.commit)}">
    <strong>${i === 0 ? '最新 · ' : ''}${esc(v.at)}</strong>
    <span data-diff>${esc(v.author)} · ${esc(v.commit.slice(0,8))}</span>
    <span title="${esc(v.subject)}">${subject(v.subject)}</span>
  </button>`);
  return `<select aria-label="历史版本" class="ctl" data-nv-version>${choices.join('')}</select>
    <h3>最近 ${items.length} 次提交 · 最多 30 次</h3>${list.join('')}`;
}

// 只索引草稿里实际出现改动的场次，清单在同一次对照期间复用。
function changesByScene(groups, draft) {
  const scenes = scriptScenes(draft);
  if (!scenes.length) return null;
  const selector = document.createElement('select');
  selector.dataset.spChanges = '';
  selector.className = 'ctl sm';
  selector.setAttribute('aria-label', '按场次或行号查看修改');
  for (const [i, group] of groups.entries()) {
    const action = !group.after.length ? '删除' : group.before.length ? '改写' : '新增';
    // 纯删除时右侧没有原句，给出保存稿的真实行号。
    const scene = group.after.length ? sceneAt(scenes, group.offset) : null;
    const label = scene ? scene.title + ' · ' : '';
    const line = group.after.length ? group.right : group.left;
    selector.add(new Option(`${i+1} · ${action} · ${label}第 ${line} 行`, String(i)));
  }
  return { selector, scenes };
}

export function bindVersions(root, docId, editor, signal) {
  const button = root.querySelector('#doc-hist');
  const area = root.querySelector('#doc-text');
  if (!button || !area) return;
  button.setAttribute('aria-haspopup','dialog');
  const project = store.currentId, user = store.user?.id;
  let scriptChanges;
  let dialog, view, list, mode, history, chosen, pending, snapshot, groups, raw, summary, index;
  const active = () => dialog?.open && area.isConnected && !signal?.aborted && editor.draftFor === docId
    && store.currentId === project && store.user?.id === user;
  const draftMode = () => mode === 'draft';
  const isCurrent = () => snapshot?.value === area.value && snapshot.version === editor.draftVersion;

  function renderGroup() {
    const group = groups[index];
    const { before, after, start, a, b } = highlight(group);
    const kind = group.before.length ? group.after.length ? '改写' : '删除' : '新增';
    const draft = draftMode();
    // 只有草稿对照有完整的新稿坐标，历史补丁不能套用今天的场次。
    const scene = draft && group.after.length && scriptChanges ?
      sceneAt(scriptChanges.scenes, group.offset + start) : null;
    view.innerHTML = summary + navigation(index, groups.length, draft) +
      `<div class="nv-label"><strong>${kind}</strong>
        ${scene ? `<span data-sp-change>改动起点 · ${esc(scene.title)}</span>` : ''}
        ${draft ? '本段首尾改动之间的内容已高亮' : '仅显示这次提交的更改'}</div>
      <div class="nv-sides">
        ${side(draft ? '已保存稿' : '提交前',group.left,group.before.length,before,start,a)}
        ${side(draft ? '当前编辑' : '本次提交',group.right,group.after.length,after,start,b)}
      </div>` + (draft ? '' : '<details><summary>查看原始差异</summary><pre id="doc-diff"></pre></details>');
    if (draft && scriptChanges && groups.length > 1) {
      scriptChanges.selector.value = String(index);
      view.querySelector('[data-nv-locate]').before(scriptChanges.selector);
    }
    const details = view.querySelector('details');
    if (details) details.ontoggle = () => {
      if (details.open && details.isConnected) details.querySelector('pre').textContent = raw;
    };
    view.scrollTop = 0;
  }

  function markStale() {
    if (!active()) return;
    pending?.abort();
    view.innerHTML = '<p role="alert">编辑内容或保存版本有变化，请重新对照。</p><button type="button" class="btn sm" data-nv-retry>重新读取</button>';
  }

  async function load(next, commit) {
    pending?.abort();
    pending = new AbortController();
    const request = pending;
    const valid = () => active() && pending === request && !request.signal.aborted;
    mode = next;
    raw = '';
    snapshot = null;
    groups = [];
    index = 0;
    dialog.querySelectorAll('[data-nv-tab]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.nvTab === mode)));
    list.hidden = draftMode();
    view.textContent = draftMode() ? '读取已保存稿…' : '读取版本记录…';
    try {
      const opts = {signal:request.signal};
      if (draftMode()) {
        snapshot = { value:area.value, version:editor.draftVersion };
        const saved = await api.docContent(docId,opts);
        if (!valid()) return;
        if (!isCurrent()) return markStale();
        const changed = saved.version !== snapshot.version;
        summary = `<p class="nv-subtitle">与刚读取的保存稿对照。查看和定位都不会改动草稿。</p>` +
          (changed ? '<p role="alert">保存稿已更新，请核对后再保存。</p>' : '');
        groups = draftChanges(saved.content, snapshot.value);
        scriptChanges = groups.length && area.closest('.sp-view') ? changesByScene(groups, snapshot.value) : null;
        if (!groups.length) {
          view.innerHTML = summary + '<p class="nv-empty">与读取时的保存稿一致。</p>';
          return;
        }
      } else {
        if (!history) {
          const records = await api.docVersions(docId,opts);
          if (!valid()) return;
          history = records;
          if (records.length) list.innerHTML = historyOptions(records);
        }
        if (!history.length) {
          list.hidden = true;
          view.innerHTML = '<p class="nv-empty">暂无提交记录。保存正文后可查看最近 30 次提交的差异。</p>';
          return;
        }
        chosen = history.find(v => v.commit === commit) || chosen || history[0];
        list.querySelector('select').value = chosen.commit;
        list.querySelectorAll('[data-ver]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.ver === chosen.commit)));
        const result = await api.docDiff(docId,chosen.commit,opts);
        if (!valid()) return;
        if (result.commit !== chosen.commit) throw Error('版本编号与选择不符，请重新读取。');
        raw = result.diff;
        groups = parseChanges(raw);
        summary = `<h3 title="${esc(chosen.subject)}">${subject(chosen.subject)}</h3><p class="nv-subtitle">${esc(chosen.author)} · ${esc(chosen.at)} · ${esc(chosen.commit.slice(0,8))}</p>`;
        if (!groups.length) {
          view.innerHTML = summary + '<p>本次提交没有可逐行展示的改动。</p><pre id="doc-diff"></pre>';
          view.querySelector('pre').textContent = raw;
          return;
        }
      }
      renderGroup();
    } catch (error) {
      if (!valid()) return;
      view.innerHTML = `<p role="alert">读取失败。${esc(error.message)}</p><button type="button" class="btn sm" data-nv-retry>重试</button>`;
    }
  }

  function close() {
    pending?.abort();
    dialog?.close();
    dialog?.remove();
    dialog = null;
    history = chosen = snapshot = groups = raw = view = list = scriptChanges = null;
  }

  function onClick(event) {
    if (!active()) return close();
    const hit = event.target.closest('button');
    if (event.target === dialog || hit?.hasAttribute('data-nv-close')) return close();
    if (!hit) return;
    const data = hit.dataset;
    if (data.nvTab) return load(data.nvTab);
    if (data.ver) return load('history',data.ver);
    if ('nvRetry' in data) return load(mode, chosen?.commit);
    if ('nvLocate' in data) {
      if (!isCurrent()) return markStale();
      const group = groups[index], span = highlight(group);
      const from = group.offset + span.start, to = group.offset + span.b;
      close();
      selectRange(area, from, to);
    } else if ('nvPrev' in data || 'nvNext' in data) {
      const next = 'nvNext' in data;
      index += next ? 1 : -1;
      renderGroup();
      const target = view.querySelector(next ? '[data-nv-next]' : '[data-nv-prev]');
      (target.disabled ? view.querySelector('.nv-actions button:enabled') : target)?.focus({preventScroll:true});
    }
  }

  button.addEventListener('click', () => {
    if (dialog?.open) return;
    if (dialog) close();
    dialog = document.createElement('dialog');
    dialog.id = 'doc-hist-panel';
    dialog.className = 'nv-panel';
    dialog.setAttribute('aria-labelledby','nv-title');
    dialog.innerHTML = panelHtml(root.querySelector('#doc-editor-title').textContent, editor.dirty);
    view = dialog.querySelector('.nv-view');
    list = dialog.querySelector('#doc-hist-list');
    dialog.onclick = onClick;
    dialog.onchange = e => {
      if (e.target.matches('[data-nv-version]')) load('history', e.target.value);
      if (draftMode() && e.target === scriptChanges?.selector) {
        if (!isCurrent()) return markStale();
        index = Number(e.target.value);
        renderGroup();
        e.target.focus({ preventScroll:true });
      }
    };
    dialog.onclose = e => { if (e.target === dialog) close(); };
    document.body.append(dialog);
    dialog.showModal();
    load('history');
  });
  const invalidate = () => { if (active() && draftMode()) markStale(); };
  area.addEventListener('input', invalidate);
  area.addEventListener('writing-saved', invalidate);
  signal?.addEventListener('abort',close,{once:true});
}
