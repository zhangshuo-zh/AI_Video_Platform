import { api } from '../api.js';
import { store } from '../store.js';
import { renderView } from '../router.js';
import { escapeHtml as esc } from '../util.js';
import { textRange, excerpt } from '../ui/text-evidence.js';
import { preparationScope, localPosition } from './preparation.js';

export const evidencePane = '<aside class="prep-proof" data-proof aria-label="来源证据"><p class="hint">选择一条记录查看来源。</p></aside>';

function sourceRecord(item, run) {
  if (run) return { type: 'document', id: run.doc_id, version: run.base_version, ...item.evidence };
  return { type: item.source_type, id: item.source_id, ...item.evidence };
}

async function readSource(source, signal, project) {
  if (!source.id) throw Error('没有可定位的来源，请手动核对。');
  if (source.type === 'document' && store.can('doc:read')) {
    const [doc, copy] = await Promise.all([api.document(source.id, { signal }), api.docContent(source.id, { signal })]);
    if (doc.project_id !== project || doc.id !== source.id) throw Error('文档不在当前项目。');
    const range = copy.version === source.version && textRange(copy.content, source);
    const sub = ['novel', 'script'].indexOf(doc.kind);
    return { stale: !range, title: doc.title, version: copy.version.slice(7,17),
      html: range ? excerpt(copy.content, range) : '<p>原文已更新或引文位置不符。</p>',
      entry: sub < 0 ? null : { id:'writing', sub, param: doc.id, anchor: range && {range, version:copy.version} } };
  }
  if (source.type === 'shot' && store.can('doc:read')) {
    const shot = await api.shotWorkbench(source.id, undefined, {signal});
    if (shot.project_id !== project || shot.shot_id !== source.id) throw Error('镜头来源不匹配。');
    const s = shot.setting;
    return { stale: String(s.revision) !== source.version, title: '第 ' + s.seq + ' 镜 · ' + s.summary,
      version: s.revision, html: '<blockquote class="prep-excerpt">' + esc(s.prompt || s.summary) + '</blockquote>',
      entry: {id:'shot', param:source.id, episode:shot.episode_id} };
  }
  if (source.type === 'asset' && store.can('asset:read')) {
    const a = await api.asset(source.id, {signal});
    if (a.project_id != null && a.project_id !== project) throw Error('资产已变更。');
    return { title:a.name, html:'<p>' + esc(a.summary || a.consistency_prompt || '尚无设定') + '</p>',
      version:a.version?.slice(-10), entry:{id:'assets',sub:0,param:a.id} };
  }
  throw Error('当前无权查看来源。');
}

export function openSource(entry, origin) {
  const project = store.currentId;
  return renderView(entry.id, { project, sub:entry.sub, param:entry.param, episode:entry.episode,
    sourceDocument: entry.id === 'writing' ? entry.param : null,
    evidenceOrigin: { ...origin, project, user:store.user?.id, episode:entry.episode,
      scope:preparationScope(), destination:entry.id, tab:entry.sub, object:entry.param, anchor:entry.anchor } });
}

export function bindEvidence(root, signal, items, run = null, related = null) {
  const pane = root.querySelector('[data-proof]');
  if (!pane) return;
  const project = store.currentId, scope = preparationScope();
  const state = localPosition(run ? 'extract:' + run.id : 'issues');
  const active = () => !signal.aborted && scope === preparationScope() && pane.isConnected;
  const origin = run ? { id:'assets',sub:2,title:'提取候选' } : {id:'knowledge',sub:1,title:'设定矛盾'};
  const link = (entry, label, key) => {
    if (!entry) return;
    const b = document.createElement('button');
    b.className = 'btn sm';
    b.type = 'button';
    b.textContent = label;
    b.dataset.proofLink = key;
    b.onclick = () => {
      if (!active()) return;
      state.focus = true;
      void openSource(entry, { ...origin, onReturn: () => {
        Object.assign(localPosition(run ? 'extract:' + run.id : 'issues'), { id:state.id, focus:true });
      }});
    };
    pane.append(b);
  };
  let pending;
  signal.addEventListener('abort', () => pending?.abort(), {once:true});
  const buttons = [...root.querySelectorAll('[data-proof-for]')];
  const inspect = async b => {
    if (!b || !active()) return;
    const item = items.find(it => it.id === Number(b.dataset.proofFor));
    if (!item) return;
    state.id = item.id;
    pending?.abort();
    pending = new AbortController();
    const read = pending.signal;
    buttons.forEach(el => el.setAttribute('aria-pressed', String(b === el)));
    pane.innerHTML = '<h2>来源证据</h2><p role="status">核对当前版本…</p>';
    const source = sourceRecord(item, run);
    let proof;
    try {
      proof = await readSource(source, read, project);
      if (!active() || read.aborted) return;
      const stale = proof.stale || item.historical || (!run && !source.token);
      pane.innerHTML = `<h2>${esc(proof.title)}</h2>
        <span class="hint">当前版本 ${esc(String(proof.version || '未知'))}</span>
        ${stale ? '<p class="bar warn" role="alert">旧版证据，请重新核对来源。</p>' : ''}
        ${proof.html}`;
      if (stale) {
        const row = b.closest('[data-issue-id],[data-item]');
        // 重新打开只恢复审阅状态，不会应用旧证据。保留按钮原有的权限和忙碌状态。
        row?.querySelectorAll('[data-issue-resolve]:not([data-issue-resolve$=":reopen"]),[data-accept],[data-merge],[data-accept-variant]')
          .forEach(el => { el.disabled = true; });
      }
      link(proof.entry, source.type === 'document' ? (stale ? '查看当前稿' : '定位原文') : '打开来源', 'source');
    } catch (error) {
      if (read.aborted || !active()) return;
      pane.textContent = error.message || '来源无法读取，请重试。';
    }
    if (store.can('asset:read')) for (const id of source.asset_ids || []) {
      if (source.type !== 'asset' || source.id !== id) link({id:'assets',sub:0,param:id}, '相关资产 #' + id, 'asset');
    }
    related?.(pane, item, read);
  };
  for (const b of buttons) b.onclick = () => void inspect(b);
  const initial = buttons.find(b => Number(b.dataset.proofFor) === state.id) || buttons[0];
  if (initial) {
    if (state.focus) {
      state.focus = false;
      requestAnimationFrame(() => { if (active()) { initial.focus({preventScroll:true}); initial.scrollIntoView({block:'nearest'}); } });
    }
    void inspect(initial);
  }
}
