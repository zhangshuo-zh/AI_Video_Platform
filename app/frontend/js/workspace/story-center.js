/** 设定工作区。所有读写都在当前项目，候选线索只在保存后成为设定。 */
import { api } from '../api.js';
import { renderView } from '../router.js';
import { store } from '../store.js';
import { confirmDanger, escapeHtml as esc, run } from '../util.js';
import { mediaThumb, observeSearch, pageSlice, pagination } from '../ui/collection.js';
import { referenceLibrary } from '../ui/reference-library.js';
import { frameUrl } from '../ui/media-url.js';
import { assetReadiness } from '../views/asset-readiness.js';
import { localPosition, preparationScope } from './preparation.js';
import { openSource } from './evidence.js';
import { concerns, episodeLabel, issueAssets, kinds, linkedRows, matchesIssue, storyRows, tabFor, titles } from './story-data.js';
import { editStory } from './story-form.js';

const stateFor = tab => localPosition('story:' + tab);
const canEdit = () => store.can('doc:write') && store.can('asset:read');
const chip = (name, value, label) => `<button type="button" class="btn sm" data-st-${name}="${value}">${esc(label)}</button>`;
function rowLinks(rows) {
  return rows.map(r => chip('entry',r.id, titles[r.kind] + ' · ' + r.title)).join('');
}

function visitRow(data, id) {
  const row = data.entry.get(id);
  if (!row) return;
  const sub = tabFor(row.kind);
  void renderView('knowledge', {project:data.pid, sub, onEnter:() => {
    Object.assign(stateFor(sub), {key:String(id), term:'', mode:'entries', review:false, page:1});
  }});
}

export function reviewQueue(data) {
  const flagged = data?.entries.filter(r => concerns(r).length) || [];
  if (!flagged.length) return '';
  return `<details class="st-flags" open><summary>设定待核对 · ${flagged.length}</summary>
    ${flagged.map(r => `<div>${rowLinks([r])}<span>${esc(concerns(r).join(' · '))}</span></div>`).join('')}
    </details>`;
}

export function issueContext(root, data, signal) {
  if (!data) return null;
  root.addEventListener('click', e => {
    const b = e.target.closest('[data-st-entry]');
    if (b) visitRow(data, Number(b.dataset.stEntry));
  }, {signal});
  return (pane, item, read) => {
    const rows = data.entries.filter(r => matchesIssue(r, item));
    const shot = item.source_type === 'shot' && data.shot.get(item.source_id);
    const ids = [...new Set([...issueAssets(item), ...(shot?.asset_ids || []), ...rows.flatMap(r => r.asset_ids)])];
    if (rows.length) pane.insertAdjacentHTML('beforeend',
      `<h3>关联设定</h3><div class="prep-line">${rowLinks(rows)}</div>`);
    if (!ids.length || !data.assets.length) return;
    pane.insertAdjacentHTML('beforeend', '<h3>关联参考图</h3><div data-st-gallery></div>');
    referenceLibrary(pane.querySelector('[data-st-gallery]'), {signal:read, context:'关联资产',
      visit:id => openSource({id:'assets',sub:0,param:id}, {id:'knowledge',sub:1,title:'矛盾审阅'})})
      .update(data.assets,ids,shot?.variant_ids,true);
  };
}

export function storyLayout(data, tab) {
  const kind = kinds[tab];
  const count = data.entries.filter(r => r.kind === kind).length;
  const modes = { world:[], relation:[['entries','已登记'],['pairs','同框线索']], event:[['entries','剧情顺序'],['shots','分镜顺序 · ' + data.shots.length + ' 镜']] };
  return `<section class="st-desk" data-story="${kind}">
    <section class="st-index">
      <div class="st-head"><h2>${kind === 'event' ? '剧情时间线' : titles[kind]} <span>已登记 ${count}</span></h2>
        ${canEdit() ? `<button type="button" class="btn sm primary" data-st-new><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-add"/></svg>新增${kind === 'world' ? '设定' : kind === 'event' ? '事件' : '关系'}</button>` : ''}</div>
      <input type="search" class="ctl" data-st-search aria-label="搜索设定和关联资产" placeholder="搜索标题、内容或关联资产">
      <div class="prep-line">${modes[kind].map(([id,label]) => chip('mode',id,label)).join('')}
        <button type="button" class="btn sm" data-st-review>待核对</button></div>
      <div data-st-list></div>
    </section>
    <section class="st-detail" aria-label="设定详情"></section>
    ${store.can('asset:read') ? '<aside class="st-images"><div class="st-head"><h2>参考图库</h2><span data-st-count></span></div><div data-st-gallery></div></aside>' : ''}
    <div class="modal ui-panel st-editor" hidden></div>
  </section>`;
}

function names(data, row) {
  return row.asset_ids.map(id => data.asset.get(id)?.name || '资产 #' + id);
}

function caption(data, r) {
  if (r.kind === 'relation') return names(data,r).slice(0,2).join(r.shots ? ' · ' : ' → ');
  if (r.note) return r.note;
  if (r.kind === 'event') return [String(r.story_order).padStart(2,'0'), r.time_label].filter(Boolean).join(' · ');
  return episodeLabel(data.episode.get(r.episode_id));
}

function tile(data, r, active) {
  const title = r.shots ? r.shots.length + ' 镜同框' : r.title;
  return `<button type="button" class="st-tile" aria-pressed="${active}" data-st-key="${r.key}">
    <small>${esc(caption(data,r))}</small><strong>${esc(title)}</strong>
    ${concerns(r).length ? '<span class="st-warn">待核对</span>' : ''}
    ${r.body ? `<span>${esc(r.body)}</span>` : ''}
  </button>`;
}

function portraits(data,row) {
  const people = row.asset_ids.slice(0,2).map(id => {
    const a = data.asset.get(id);
    const image = a && assetReadiness(a).images[0];
    return `<button type="button" data-st-person="${id}" ${a ? '' : 'disabled'}>
      ${mediaThumb(frameUrl(image?.path,true),'','<span>暂无图</span>')}<b>${esc(a?.name || '已失效')}</b></button>`;
  });
  return `<div class="st-pair">${people[0]}<div>${row.shots ? '同框' : '→'}</div>${people[1]}</div>`;
}

function detail(data, row, issues, kind) {
  if (!row) {
    const shot = data.shots.find(s => s.episode_id === store.currentEpisodeId) || data.shots[0];
    const guide = {
      world:['为故事划定边界','记下时代背景、世界规则与禁忌。登记后，角色关系和剧情事件都可以引用这些规则。'],
      relation:['从同框到关系','同一镜头绑定两位或更多角色后，系统会列出同框线索。人物关系和方向由你单独登记。'],
      event:['按故事发生的顺序编排','选中一镜后可以登记关联事件。倒叙、闪回都按剧情时间排序，不影响分镜顺序。'],
    }[kind];
    return `<h2>${guide[0]}</h2>
      <p class="st-body">${guide[1]}</p>
      ${kind === 'relation' && shot ? chip('shot',shot.id, '检查分镜 · 第 ' + data.episode.get(shot.episode_id).seq + ' 集第 ' + shot.seq + ' 镜 ↗') : ''}
      ${store.current.description ? '<h3>项目简介</h3><p class="st-body">' + esc(store.current.description) + '</p>' : ''}
      ${data.documents.length ? '<h3>项目文稿</h3><div class="prep-line">' +
        data.documents.slice(0,8).map(d => chip('doc',d.id,d.title)).join('') + '</div>' : ''}`;
  }
  const doc = data.document.get(row.document_id);
  const ep = data.episode.get(row.episode_id);
  const shot = data.shot.get(row.shot_id);
  const sources = row.shots || (shot ? [shot] : []);
  const related = linkedRows(data, row);
  const problems = issues.filter(i => matchesIssue(row, i));
  const alerts = concerns(row);
  const linked = names(data,row);
  return `<div class="st-head"><span>${esc(caption(data,row))}</span>
    ${canEdit() ? `<div class="prep-line">${row.id ? chip('edit',row.id,'编辑') + chip('delete',row.id,'删除')
      : chip('create','',row.shots ? '登记关系' : '为第 ' + shot.seq + ' 镜登记事件')}</div>` : ''}</div>
    <h2>${esc(row.title)}</h2>
    ${row.kind === 'relation' ? portraits(data,row) : ''}
    ${row.shots ? '<p class="hint">仅说明两人曾绑定在同一镜头。关系和方向由你确认。</p>' : ''}
    ${row.body ? `<p class="st-body">${esc(row.body)}</p>` : ''}
    ${alerts.length ? `<div class="st-alert"><b>待核对</b><p>${esc(alerts.join(' · '))}</p></div>` : ''}
    ${ep || doc || sources.length ? `<h3>创作来源</h3><div class="prep-line">
      ${ep ? `<span>${esc(episodeLabel(ep))}</span>` : ''}
      ${doc ? chip('doc',doc.id,doc.title + ' ↗') : ''}
      ${sources.map(s => chip('shot',s.id,(row.shots ? '第 ' + data.episode.get(s.episode_id).seq + ' 集 · ' : '') + '第 ' + s.seq + ' 镜 ↗')).join('')}
      </div>${shot && row.id ? `<blockquote>${esc(shot.summary)}</blockquote>` : ''}` : ''}
    ${linked.length ? `<h3>关联资产</h3><div class="prep-line">${linked.map((name,i) => data.asset.has(row.asset_ids[i]) ?
      chip('person',row.asset_ids[i],name) : esc(name)).join('')}</div>` : ''}
    ${related.length ? `<h3>关联设定</h3><div class="prep-line">${rowLinks(related)}</div>` : ''}
    ${problems.length ? `<h3>相关矛盾 · ${problems.length}</h3><div class="st-problems">${problems.map(i => chip('issue',i.id,i.title + ' →')).join('')}</div>` : ''}
    ${row.id ? `<footer>版本 ${row.revision} · 更新于 ${esc(row.updated_at)}</footer>` : ''}`;
}

export function mountStory(root, signal, data, tab, issues, inspectIssue, refresh) {
  const desk = root.querySelector('.st-desk');
  if (!desk) return;
  const kind = kinds[tab];
  const scope = preparationScope();
  const alive = () => !signal.aborted && scope === preparationScope() && desk.isConnected;
  const q = key => desk.querySelector(key);
  const state = stateFor(tab);
  const entries = data.entries.some(r => r.kind === kind);
  state.mode ||= entries ? 'entries' : ({event:'shots',relation:'pairs'})[kind] || 'entries';
  const origin = {id:'knowledge', sub:tab, title:titles[kind], onReturn:() => Object.assign(stateFor(tab),state)};
  const library = referenceLibrary(q('[data-st-gallery]'), {signal, context:'关联资产',
    visit:id => openSource({id:'assets',sub:0,param:id}, origin)});
  let row;
  const search = q('[data-st-search]');
  search.value = state.term || '';
  function paint(reveal = false) {
    const term = (state.term || '').trim().toLowerCase();
    const rows = storyRows(data,kind,state.mode).filter(r => (!state.review || concerns(r).length)
      && (!term || [r.title,r.body,r.time_label,r.concern,...names(data,r)].join(' ').toLowerCase().includes(term)));
    const at = rows.findIndex(r => r.key === state.key);
    if (reveal && at >= 0) state.page = Math.floor(at / 30) + 1;
    const page = pageSlice(rows,state,30);
    row = page.items.find(r => r.key === state.key) || page.items[0];
    state.key = row?.key;
    desk.querySelectorAll('[data-st-mode]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.stMode === state.mode)));
    const filter = q('[data-st-review]');
    filter.setAttribute('aria-pressed',String(!!state.review));
    filter.hidden = state.mode !== 'entries';
    const list = q('[data-st-list]');
    list.innerHTML = page.items.length ? page.items.map(r => tile(data,r,r === row)).join('') + pagination(page)
      : term || state.review ? '<p class="hint">没有符合条件的记录</p>' + chip('clear','','清除筛选')
      : `<p class="hint">${state.mode === 'pairs' ? '暂无同框线索' : state.mode === 'shots' ? '暂无可关联的分镜' :
        ('尚未登记' + titles[kind] + (canEdit() ? '，点「＋ 新增」开始。' : '。'))}</p>`;
    if (reveal) {
      const current = list.querySelector('[aria-pressed=true]');
      if (current && current.offsetTop + current.offsetHeight > list.clientHeight) list.scrollTop = current.offsetTop;
    }
    q('.st-detail').innerHTML = detail(data,row,issues,kind);
    q('.st-detail').scrollTop = 0;
    if (library) {
      const shot = data.shot.get(row?.shot_id);
      const ids = [...new Set([...(row?.asset_ids || []), ...(shot?.asset_ids || [])])];
      q('[data-st-count]').textContent = ids.length ? '关联 ' + ids.length + ' 项' : '全项目';
      library.update(data.assets,ids,shot?.variant_ids,true);
    }
  }
  const syncSearch = observeSearch(search, term => {
    if (state.term === term) return;
    Object.assign(state,{term,page:1}); paint();
  });
  function changeMode(mode, key) {
    Object.assign(state,{key, mode, page:1, term:'', review:false});
    search.value = '';
    syncSearch({});
  }
  desk.addEventListener('click',async e => {
    const b = e.target.closest('button');
    if (!b || !alive() || b.closest('.modal,.ref-library')) return;
    const d = b.dataset;
    if (d.stKey) {
      state.key = d.stKey;
      paint();
      q('[data-st-key][aria-pressed=true]')?.focus({preventScroll:true});
      if (matchMedia('(max-width: 760px)').matches) q('.st-detail').scrollIntoView({block:'start'});
    } else if (d.prepPage) {
      state.page = Number(d.prepPage); q('[data-st-list]').scrollTop = 0; paint();
    } else if (d.stMode) {
      changeMode(d.stMode); paint();
    } else if ('stClear' in d) {
      changeMode(state.mode); paint(); search.focus({preventScroll:true});
    } else if ('stReview' in d) {
      state.review = !state.review; state.page = 1; paint();
    } else if (d.stEntry) visitRow(data,Number(d.stEntry));
    else if (d.stIssue) inspectIssue(Number(d.stIssue));
    else if (d.stPerson) {
      library?.show(Number(d.stPerson));
      if (matchMedia('(max-width: 1100px)').matches) q('.st-images')?.scrollIntoView({block:'start'});
    } else if (d.stDoc) {
      const doc = data.document.get(Number(d.stDoc));
      if (doc) void openSource({id:'writing',sub:doc.kind === 'script' ? 1 : 0,param:doc.id,episode:doc.episode_id},origin);
    } else if (d.stShot) {
      const shot = data.shot.get(Number(d.stShot));
      if (shot) void openSource({id:'shot',param:shot.id,episode:shot.episode_id},origin);
    } else if (canEdit() && ('stNew' in d || 'stCreate' in d || d.stEdit)) {
      const next = data.entries.filter(r => r.kind === 'event').at(-1)?.story_order || 0;
      const draft = d.stEdit ? row : {kind, ...('stCreate' in d && row),
        title:'stCreate' in d && row.shot_id ? row.title.slice(0,120) : '',
        story_order:Math.min(next + 10,999999)};
      editStory(q('.st-editor'),data,draft,alive,saved => {
        changeMode('entries',String(saved.id)); refresh();
      },b,signal);
    } else if (canEdit() && d.stDelete) {
      const target = row;
      if (!await confirmDanger({title:'删除' + titles[kind], body:'将移除「' + target.title + '」。来源和资产会保留。',okText:'删除'}) || !alive()) return;
      if (await run('删除设定',() => api.deleteStory(data.pid,target.id,target.revision),{btn:b}) && alive()) refresh();
    }
  },{signal});
  paint(true);
}
