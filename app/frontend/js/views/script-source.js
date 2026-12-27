import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { selectRange } from '../ui/text-evidence.js';
import { localPosition } from '../workspace/preparation.js';

const sources = new WeakMap();

// 只交接当前面板实际显示的小说和选区，供 AI 改编显式选用。切稿或收起即失效。
export function currentScriptSource(root) {
  return sources.get(root.querySelector('#ref-drawer-panel'))?.() ?? null;
}

export function sourceAnchor(root, id) {
  const doc = currentScriptSource(root);
  if (doc?.id === id && doc.content.slice(doc.start, doc.end).trim()) {
    return { object:id, version:doc.version, range:[doc.start, doc.end] };
  }
}

export async function verifySource(doc, signal) {
  const fresh = await api.document(doc.id, { signal });
  if (fresh.id !== doc.id || fresh.project_id !== doc.project_id ||
      fresh.kind !== doc.kind || fresh.episode_id !== doc.episode_id || fresh.title !== doc.title) {
    throw new Error('稿件归属或标题已变化，请刷新对照后重新选择。');
  }
}

export function mountScriptSource(panel, { episodeId, reload, forShots = false }) {
  panel.classList.add('script-source');
  const area = panel.querySelector('#ref-drawer-body');
  const jump = panel.querySelector('[data-open-manuscript]');
  const select = panel.querySelector('#ref-drawer-doc');
  area.insertAdjacentHTML('beforebegin', `<div class="source-find">
    <input type="search" id="script-source-find" class="ctl sm" placeholder="查找原文" aria-label="查找对照正文" disabled>
    <span role="status" data-source-count></span>
    <button type="button" class="btn sm" data-source-prev disabled>上处</button>
    <button type="button" class="btn sm" data-source-next disabled>下处</button>
  </div>`);
  jump.insertAdjacentHTML('beforebegin', '<button type="button" class="btn xs" data-source-refresh title="重新读取已保存的对照稿">刷新</button>');
  panel.querySelector('[data-source-refresh]').onclick = reload;
  const find = panel.querySelector('#script-source-find');
  if (forShots) find.placeholder = '查找台词、动作';
  const count = panel.querySelector('[data-source-count]');
  const prev = panel.querySelector('[data-source-prev]');
  const next = panel.querySelector('[data-source-next]');
  let source, hits, at;
  const announce = () => panel.dispatchEvent(new CustomEvent('script-source-change', { bubbles:true }));
  const current = () => source?.active() && Number(select.value) === source.doc.id;
  const eligible = () => current() && (source.doc.episode_id == null || source.doc.episode_id === episodeId);
  if (!forShots) sources.set(panel, () => {
    if (!eligible() || source.doc.kind !== 'novel' || find.disabled) return null;
    const { id, project_id, episode_id, episode_seq, title, kind } = source.doc;
    return { id, project_id, episode_id, episode_seq, title, kind, version:source.version,
      content:area.value, start:area.selectionStart, end:area.selectionEnd };
  });

  function search() {
    const value = area.value;
    const term = find.value;
    if (at >= 0 && area.selectionStart === hits[at]) {
      area.setSelectionRange(area.selectionStart, area.selectionStart);
      area.onselect?.();
    }
    at = -1;
    hits = [];
    if (term) {
      for (let i = value.indexOf(term); i >= 0; i = value.indexOf(term, i + term.length)) hits.push(i);
    }
    count.textContent = term ? hits.length.toLocaleString() + ' 处' : '';
    prev.disabled = next.disabled = !hits.length;
  }

  function move(step) {
    if (!current() || !hits.length) return;
    at = at < 0 && step < 0 ? hits.length - 1 : (at + step + hits.length) % hits.length;
    count.textContent = (at + 1) + '/' + hits.length;
    selectRange(area, hits[at], hits[at] + find.value.length);
    area.onselect?.();
  }

  find.oninput = search;
  find.onkeydown = event => {
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    move(event.shiftKey ? -1 : 1);
  };
  prev.onclick = () => move(-1);
  next.onclick = () => move(1);
  area.addEventListener('selectionchange', () => {
    if (!current()) return;
    area.onselect?.();
    announce();
  });

  jump.onclick = async () => {
    if (jump.disabled || !current()) return;
    const { doc, active, signal } = source;
    const anchor = forShots ?
      (area.value.slice(area.selectionStart, area.selectionEnd).trim() && !find.disabled ?
        { object:doc.id, version:source.version, range:[area.selectionStart, area.selectionEnd] } : null)
      : sourceAnchor(panel.parentElement, doc.id);
    jump.disabled = true;
    try {
      await verifySource(doc, signal);
      if (!active() || !current()) return;
      gotoEntry({ module:'writing', sub:doc.kind === 'script' ? 1 : 0, param:doc.id,
        project_id:doc.project_id, episode_id:doc.episode_id, onEnter:() => {
          if (anchor) localPosition('novel-script').anchor = anchor;
        } });
    } catch (error) {
      if (!active()) return;
      set();
      panel.querySelector('.wr-send')?.setAttribute('hidden','');
      panel.querySelector('#ref-drawer-chars').textContent = '打开失败。' + error.message;
    } finally {
      if (active() && source) jump.disabled = false;
    }
  };

  function set(doc, data, active, signal) {
    source = doc ? { doc, version:data.version, active, signal } : null;
    find.value = '';
    find.disabled = !doc || !data.content.trim();
    search();
    jump.disabled = !doc;
    jump.textContent = doc?.kind === 'script' || (!doc && forShots) ? '去剧本' : '去小说';
    announce();
  }
  return { set, eligible, current };
}
