import { localPosition, preparationScope } from '../workspace/preparation.js';
import { openSource } from '../workspace/evidence.js';
import { gotoEntry } from '../goto.js';
import { referenceDialog } from './asset-reference-actions.js';
import { store } from '../store.js';
import { projectLabel } from '../project-label.js';
import { api } from '../api.js';
import { bindSubChips, confirmDanger, escapeHtml as esc, run, subChipRow, withBusy } from '../util.js';
import { WS_LABELS, setWsIndex, wsIndex } from './asset-workspaces.js';
import { tabDraft } from '../studio/drafts.js';
import { textRange } from '../ui/text-evidence.js';
import { canChangeAsset } from './asset-readiness.js';
import { itemsOf, buildReview } from './extract-review.js';
import { kinds, label, candidateCard, proofCard, mergePreview, handoff, targets } from './extract-cards.js';
import { editCandidate } from './extract-editor.js';
import { openExtracted } from './extract-links.js';
import { importedShotsTarget, openImportedShots } from './script-shots.js';

const sources = `<button class="btn sm" data-goto-extract="0">打开小说原文</button>
  <button class="btn sm" data-goto-extract="1">打开剧本改编</button>`;
const initial = () => ({ kind:'', status:'', query:'', active:null, limit:24 });
const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s/g,'');
const noWrite = '原文已更新或无法核实，暂不能入库。请查看原文后重新提取。';
const retry = '<button type="button" class="btn sm" data-refresh>重新读取</button>';
const canEdit = () => store.can('asset:write') && store.can('asset:read');
const empty = (title, detail, actions) => `<div class="card"><div class="empty">
  <div class="empty-t">${title}</div><p>${esc(detail)}</p>${actions}</div></div>`;
const runTitle = r => `#${r.id}　${r.doc_title || '来源文稿已移除'} · ${r.status_label} · ${String(r.created_at || '').slice(0,16).replace('T',' ')}${r.stale ? ' · 原文有更新' : ''}`;

function plan(desk, rows, assets) {
  desk.rows = kinds.flatMap(k => rows.filter(r => r.kind === k));
  desk.library = new Map(assets.map(a => [a.id,a]));
  desk.review = buildReview(desk.rows, assets);
  desk.writable = {};
  desk.ambiguous = {};
  for (const kind of kinds) {
    const list = assets.filter(a => a.kind === kind && canChangeAsset(a));
    desk.writable[kind] = list;
    desk.ambiguous[kind] = list.some(a => a.project_id === null) || new Set(list.map(a => a.name)).size !== list.length;
  }
  for (const row of desk.rows) {
    const f = itemsOf(row), info = desk.review.get(row.id);
    info.box = tabDraft('extract-item', desk.batch.project_id, row.run_id, row.id);
    info.evidence = !!f.quote.trim() && desk.content.includes(f.quote);
    info.search = normalize([f.name,...f.aliases,f.summary,f.consistency,f.quote,row.payload.identity_name,
      row.payload.variant_name,desk.library.get(row.asset_id)?.name,...info.matches.map(m => m.asset.name)].join(' '));
    if (row.status !== 'pending' && info.box.read()) info.box.write(null);
  }
}

function frame(desk) {
  const { batch, runs, rows } = desk;
  const assets = rows.filter(row => row.kind !== 'shot');
  const pending = assets.filter(r => r.status === 'pending').length;
  const duplicates = assets.filter(r => desk.review.get(r.id).duplicate).length;
  const shots = rows.length - assets.length;
  const pendingShots = rows.filter(r => r.kind === 'shot' && r.status === 'pending').length;
  const states = { pending:'待校对', duplicate:'疑似重复', safe:'可批量入库', accepted:'已入库', merged:'已合并', rejected:'已驳回' };
  const count = kind => rows.filter(r => !kind || r.kind === kind).length;
  return `<div class="xc-batch">
      <div class="xc-source"><label for="xc-run">提取记录 · ${runs.length} 批</label>
      <select id="xc-run">${runs.map(r => `<option value="${r.id}" ${batch.id === r.id ? 'selected' : ''}>${esc(runTitle(r))}</option>`).join('')}</select></div>
      <div class="xc-progress">
        <div>已校对 <b>${assets.length-pending} / ${assets.length}</b> <span>不含镜头</span></div>
        <progress aria-label="资产校对进度" value="${assets.length-pending}" max="${assets.length || 1}"></progress>
      </div>
      <div class="xc-totals"><button data-state="pending"><b>${pending}</b>待校对</button>
        <button data-state="duplicate"><b>${duplicates}</b>疑似重复</button></div>
      <div class="xc-side"><button class="btn sm" data-refresh>刷新</button>
      <button class="btn xs" data-notes>详情</button></div>
    </div>

    ${!desk.fresh && rows.length ? `<p class="xc-warning" role="status">${noWrite} ${retry}</p>` : ''}
    <div data-receipt role="status"></div>
    ${rows.length ? `<div class="xc-filters">
      <div class="xc-tabs">${['',...kinds].map(k => `<button data-filter="${k}">${k ? label(k) : '全部'} <b>${count(k)}</b></button>`).join('')}</div>
      <input type="search" aria-label="搜索候选" placeholder="名称、别名、描述或原文" value="${esc(desk.query)}" data-search>
      <select aria-label="校对状态" data-status><option value="">全部状态</option>${Object.entries(states).map(([s,t]) =>
        `<option value="${s}" ${s === desk.status ? 'selected' : ''}>${t}</option>`).join('')}</select>
    </div>
    <div class="xc-grid"><section>
      <div class="xc-tools">
        <span data-count aria-live="polite"></span>
        ${canEdit() && desk.fresh ? `<label><input type="checkbox" data-pick-all><span id="xc-pick-label" data-select-label></span></label>
          <button class="btn sm primary" data-batch aria-describedby="xc-pick-label" disabled>批量入库</button>` : ''}
      </div>
      <div id="as-items"></div>
      ${shots ? `<div class="xc-shots xc-ops"><a class="btn sm" id="as-shots-md" href="/api/extract/runs/${batch.id}/shots.md" download>导出 Markdown</a>
        ${pendingShots && store.can('doc:write') && desk.fresh ? `<button class="btn sm" id="as-import-shots">导入分镜 · ${pendingShots} 镜</button>` : ''}</div>` : ''}
      </section><aside class="xc-proof" data-proof aria-label="来源证据"></aside></div>` :
      empty(batch.status === 'pending' ? '正在提取，请稍后刷新' : batch.status === 'done' ? '这批没有可校对的候选' : '这次提取未完成',
        batch.error_message || '可切换提取记录，或从小说、剧本重新提取。', sources)}`;
}

export default {
  render() {
    if (!store.current) return `<section class="view on">${empty('先选一个项目','抽取候选按项目组织。','')}</section>`;
    return `<section class="view on as-triage">
      <div class="page-head"><h1>文本提取</h1>
        <p>${esc(projectLabel(store.current, store.projects))} · 核对候选与出处</p>
        <div class="right">${subChipRow(WS_LABELS, wsIndex())}${store.can('doc:read') ? `<span class="xc-wide">${sources}</span><button class="btn sm xc-mobile" data-start>去提取</button>` : ''}</div>
      </div>
      <div class="xc-desk" aria-busy="true"><p role="status">正在读取提取记录…</p></div>
    </section>`;
  },
  mount(root, signal) {
    bindSubChips(root, setWsIndex);
    const host = root.querySelector('.xc-desk');
    if (!host) return;
    if (!store.can('doc:read') || !store.can('asset:read')) {
      host.ariaBusy = 'false';
      host.innerHTML = empty('需要文稿与资产读取权限','请联系项目管理员开通权限。','');
      return;
    }
    root.querySelectorAll('[data-goto-extract]').forEach(btn => {
      btn.onclick = () => gotoEntry({ module:'writing', sub:Number(btn.dataset.gotoExtract) });
    });
    root.querySelector('[data-start]')?.addEventListener('click', () => {
      const dialog = referenceDialog('去创作中心提取', `<div class="xc-ops">${sources}</div>`);
      dialog.querySelectorAll('[data-goto-extract]').forEach(btn => {
        btn.onclick = () => { dialog.close(); gotoEntry({module:'writing',sub:Number(btn.dataset.gotoExtract)}); };
      });
      signal.addEventListener('abort', () => dialog.close(), { once:true });
    });
    mountDesk(host, signal);
  },
};

function mountDesk(host, signal) {
  const scope = preparationScope(), pid = store.currentId;
  const seat = localPosition('extractDesk');
  const live = () => !signal.aborted && scope === preparationScope() && !store.switchingProject && host.isConnected;
  const q = selector => host.querySelector(selector);
  const desk = { ...initial(), picks:new Set(), content:'', fresh:false };
  const state = () => ({ kind:desk.kind, query:desk.query, status:desk.status, limit:desk.limit, active:desk.active });
  let reading = 0, busy = false, modal = null;
  const requested = seat.fromRun || seat.runId;
  if (!seat.fromRun) Object.assign(desk, seat.filters);
  delete seat.fromRun;
  signal.addEventListener('abort', () => modal?.close(), { once:true });

  async function load(id, message = '', itemId = null) {
    const request = ++reading;
    desk.requestId = id;
    const current = () => live() && request === reading;
    host.ariaBusy = 'true';
    host.inert = true;
    try {
      const [runs, assets] = await Promise.all([api.extractRuns(pid), api.assets(pid)]);
      if (!current()) return;
      if (id && !runs.some(r => r.id === id)) {
        const extra = await api.extractRun(id);
        if (extra?.project_id !== pid || extra.id !== id) throw Error('找不到指定批次，请重新选择。');
        runs.push(extra);
      }
      const batch = runs.find(r => r.id === id) || runs[0];
      if (!batch) {
        host.innerHTML = empty('还没有抽取记录','在创作中心打开小说或剧本，点「抽取」，完成后回到这里校对。', sources);
        return;
      }
      const [rows, source] = await Promise.all([
        api.extractItems(batch.id),
        batch.doc_id && batch.status === 'done'
          ? Promise.all([api.document(batch.doc_id, { signal }), batch.stale ? null : api.docContent(batch.doc_id, { signal }).catch(() => null)]).catch(() => [])
          : [],
      ]);
      if (!current()) return;
      const [doc, copy] = source;
      desk.fresh = !!(doc && doc.project_id === pid && doc.id === batch.doc_id && copy?.version && copy.version === batch.base_version);
      desk.content = desk.fresh ? copy.content : '';
      Object.assign(desk,{ runs, batch, doc });
      plan(desk,rows,assets);
      seat.runId = desk.requestId = batch.id;
      host.innerHTML = frame(desk);
      if (rows.length) paint();
      receipt(message, itemId);
      if (seat.reveal && rows.length) {
        reveal(seat.reveal);
        delete seat.reveal;
      }
    } catch (err) {
      if (current()) host.innerHTML = empty('暂时读不到提取记录', (message ? message + ' ' : '') + err.message,
        retry + '<button class="btn sm" data-latest>回到最新批次</button>');
    } finally {
      if (current()) { host.inert = false; host.ariaBusy = 'false'; }
    }
  }

  function paint() {
    const { rows, review, picks } = desk;
    for (const row of rows) {
      const info = review.get(row.id);
      info.draft = row.status === 'pending' && info.box.read();
      info.safe = desk.fresh && canEdit() && info.valid && info.evidence && !info.duplicate && !info.draft;
    }
    const needle = normalize(desk.query);
    const filtered = rows.filter(row => {
      const info = review.get(row.id);
      return (!desk.kind || row.kind === desk.kind) && info.search.includes(needle)
        && (!desk.status || (['duplicate','safe'].includes(desk.status) ? info[desk.status] :
          row.kind !== 'shot' && desk.status === row.status));
    });
    const visible = filtered.slice(0, desk.limit);
    desk.shown = visible;
    desk.safe = visible.filter(row => review.get(row.id).safe);
    const safeIds = new Set(desk.safe.map(row => row.id));
    for (const id of picks) if (!safeIds.has(id)) picks.delete(id);
    if (!visible.some(r => r.id === desk.active)) desk.active = visible[0]?.id;
    host.querySelectorAll('[data-filter]').forEach(b => b.setAttribute('aria-pressed', b.dataset.filter === desk.kind));
    host.querySelectorAll('[data-state]').forEach(b => b.setAttribute('aria-pressed', b.dataset.state === desk.status));
    q('[data-status]').value = desk.status;
    q('[data-search]').value = desk.query;
    q('[data-count]').textContent = `${visible.length === filtered.length ? '' : visible.length + ' / '}${filtered.length} 条`;
    // 回执随当前记录显示，改变筛选后退回顶部的空状态槽。
    const inline = q('#as-items [data-receipt]');
    if (inline) {
      inline.replaceChildren();
      q('.xc-filters').before(inline);
    }
    q('#as-items').innerHTML = visible.length ? kinds.map(k => {
      const group = visible.filter(r => r.kind === k);
      return group.length ? `<h3 class="grp">${label(k)} · ${group.length} 条</h3>` +
        group.map(r => candidateCard(r, desk)).join('') : '';
    }).join('') + (visible.length < filtered.length ? '<button class="btn" data-more>显示更多候选</button>' : '')
      : empty('没有匹配的候选','换个关键词或查看其他状态。','<button class="btn sm" data-clear>清空筛选</button>');
    const shots = q('.xc-shots');
    if (shots) shots.hidden = !visible.some(r => r.kind === 'shot');
    syncSelection();
    proof();
  }

  function syncSelection() {
    const all = q('[data-pick-all]');
    if (!all) return;
    const size = desk.picks.size;
    all.checked = size > 0 && size === desk.safe.length;
    all.indeterminate = size > 0 && !all.checked;
    all.disabled = !desk.safe.length;
    q('[data-select-label]').textContent = desk.safe.length ? `全选可入库 ${desk.safe.length} 条` : '当前无可批量入库项';
    q('[data-batch]').disabled = !size;
    q('[data-batch]').textContent = size ? `批量入库 · ${size}` : '批量入库';
    host.querySelectorAll('[data-pick]').forEach(b => { b.checked = desk.picks.has(Number(b.dataset.pick)); });
  }

  function proof(expand = false) {
    const row = desk.shown.find(r => r.id === desk.active);
    seat.filters = state();
    const pane = q('[data-proof]');
    pane.hidden = !row;
    if (!row) { pane.replaceChildren(); return; }
    host.querySelectorAll('[data-proof-for]').forEach(b => b.setAttribute('aria-pressed', Number(b.dataset.proofFor) === row.id));
    desk.range = desk.fresh ? textRange(desk.content, row.evidence) : null;
    const html = proofCard(row, desk, desk.range);
    pane.innerHTML = html;
    pane.scrollTop = 0;
    if (expand && !pane.getClientRects().length) {
      modal = referenceDialog('候选核对', `<div class="xc-proof">${html}</div>`);
      modal.classList.add('xc-dialog');
      modal.querySelector('.xc-proof').addEventListener('click', onClick);
    }
  }

  function reveal(id) {
    const i = desk.rows.findIndex(r => r.id === id);
    if (i < 0) return;
    if (!desk.shown.some(r => r.id === id)) Object.assign(desk,initial(),{ limit:Math.max(i+1,24) });
    desk.active = id;
    paint();
    requestAnimationFrame(() => {
      if (!live()) return;
      const card = q(`#as-item-${id}`);
      card?.scrollIntoView({block:'center'});
      card?.querySelector('button')?.focus({preventScroll:true});
    });
  }

  function receipt(message, id) {
    const box = q('[data-receipt]');
    const row = desk.rows.find(r => r.id === id);
    box.innerHTML = message ? `<div class="xc-ops xc-result">${esc(message)}
      ${row?.asset_id ? handoff(desk.library.get(row.asset_id), id) : ''}</div>` : '';
    // 保持当前校对位置。待处理筛选会隐藏刚完成的一条，这时把回执放到相邻条目前。
    if (!message) return;
    const next = desk.shown?.find(r => r.id === id)
      || (row && desk.shown?.find(r => desk.rows.indexOf(r) > desk.rows.indexOf(row)));
    const anchor = next && q(`#as-item-${next.id}`);
    if (row && anchor) anchor.before(box);
    else if (row && desk.shown?.length) q('#as-items').append(box);
    requestAnimationFrame(() => {
      if (live() && box.isConnected) box.scrollIntoView({ block:'nearest' });
    });
  }

  const remember = row => {
    seat.reveal = row.id;
    seat.runId = row.run_id;
    seat.filters = state();
  };
  const confirmDecision = (btn, title, body, okText, danger = false) =>
    confirmDanger({title,body,okText,danger,scope:host,returnFocus:btn});
  async function lock(action) {
    if (busy || !live() || host.inert) throw Error('页面已切换，请重新核对。');
    busy = true;
    host.inert = true;
    try { await action(); }
    finally { busy = false; host.inert = false; }
  }
  function commit(row, btn, submit, verb) {
    return lock(async () => {
      const answer = await withBusy(btn,'正在保存…',submit);
      if (!live()) return;
      const id = row.id;
      desk.review.get(id).box.write(null);
      if (answer.variant_id) {
        seat.forms ||= new Map();
        seat.forms.set(id,{asset:answer.item.asset_id,variant:answer.variant_id});
      }
      desk.active = id;
      await load(row.run_id, `${verb}「${answer.asset?.name || itemsOf(row).name}」`, id);
    });
  }

  async function batchAccept(btn) {
    const rows = desk.safe.filter(r => desk.picks.has(r.id));
    if (!rows.length) return;
    const list = rows.map(r => `<li>${label(r.kind)} · ${esc(itemsOf(r).name)}</li>`).join('');
    if (!await confirmDecision(btn,`批量入库 ${rows.length} 条`, `<div class="xc-preview">仅新建下列已勾选资产，按顺序逐条保存。
      遇到重名或失败会停止，已成功的保留。<ol>${list}</ol></div>`,'确认入库') || !live()) return;
    await lock(async () => {
      let saved = 0, reason = '';
      for (const row of rows) {
        if (!live()) return;
        btn.textContent = `正在入库 ${saved+1}/${rows.length}`;
        try {
          await api.extractAccept(row.id, { skip_existing:true });
          desk.picks.delete(row.id);
          saved++;
        } catch (err) {
          reason = `。「${itemsOf(row).name}」未确认成功，已停止。${err.message} 请核对最新状态再继续。`;
          break;
        }
      }
      if (live()) await load(desk.batch.id, `已确认入库 ${saved} / ${rows.length} 条${reason}`);
    });
  }

  async function decide(btn, row, asset) {
    if (asset && (!canChangeAsset(asset) || !desk.fresh || !desk.review.get(row.id).evidence || row.kind !== asset.kind)) return;
    const title = asset ? '合并到已有资产' : '驳回候选';
    const body = asset ? mergePreview(row,asset) :
      `驳回「${esc(itemsOf(row).name)}」后，这条候选无法再入库。已有资产不受影响。`;
    const draft = desk.review.get(row.id).draft ? '<p>此操作使用原候选，并清除此条的校对草稿。</p>' : '';
    if (!await confirmDecision(btn,title,body + draft,asset ? '确认合并' : '确认驳回',!asset) || !live()) return;
    try {
      await commit(row,btn,() => asset ? api.extractMerge(row.id,asset.id,asset.version) : api.extractReject(row.id),
        asset ? '已合并到' : '已驳回');
    } catch (err) {
      if (live()) await load(row.run_id, `${title}未确认成功。${err.message} 请核对最新状态。`);
    }
  }

  async function importShots(btn) {
    const batch = desk.batch;
    const ids = desk.rows.filter(r => r.kind === 'shot' && r.status === 'pending').map(r => r.id);
    const target = desk.doc.episode_id || store.currentEpisodeId;
    const destination = id => {
      const ep = store.episodes.find(item => item.id === id);
      return ep ? `第 ${ep.seq} 集 · ${ep.title}` : id ? '分集 #' + id : '项目唯一分集';
    };
    if (!ids.length || !await confirmDecision(btn,'导入分镜',`将本批 ${ids.length} 个待导入镜头写入「${esc(destination(target))}」，跳过重复镜头。`,'确认导入') || !live()) return;
    await lock(async () => {
      const body = { item_ids:ids, episode_id:target || null };
      let res;
      const ok = await run('导入分镜', async () => { res = await api.extractImportShots(batch.id,body); }, { btn });
      if (!ok || !live()) return;
      const imported = importedShotsTarget(batch, res, desk.doc);
      await load(batch.id, `已导入「${destination(res.episode_id)}」，新建 ${res.created_shot_ids?.length ?? '—'} 镜，跳过重复 ${res.skipped_item_ids.length} 条，匹配关联资产 ${res.matched_assets} 次。`);
      const result = q('[data-receipt] .xc-result');
      if (!imported || !live() || !result || batch.id !== desk.batch.id) return;
      const link = document.createElement('button');
      link.className = 'btn sm';
      link.type = 'button';
      link.dataset.importedShots = '';
      link.textContent = '定位新增分镜';
      link.onclick = () => { if (live() && !busy) openImportedShots(imported); };
      result.append(link);
    });
  }
  function filter(key,value) {
    desk[key] = value;
    desk.limit = 24;
    paint();
  }

  async function onClick(event) {
    const btn = event.target.closest('button');
    if (!btn || busy || host.inert || !live()) return;
    const data = btn.dataset;
    if (modal?.open && modal.contains(btn)) modal.close();
    if ('gotoExtract' in data) return gotoEntry({module:'writing',sub:Number(data.gotoExtract)});
    if ('notes' in data) {
      const batch = desk.batch;
      modal = referenceDialog('提取记录 · #' + batch.id, `<div class="xc-preview"><strong>${esc(runTitle(batch))}</strong>
        <p>${esc(batch.model_code)} · ${batch.job_id ? '作业 #' + batch.job_id : '离线导入'}</p>
        <p>${esc(batch.note || '没有额外备注。')}</p></div>`);
      return;
    }
    if ('refresh' in data) return load(desk.requestId);
    if ('latest' in data) { Object.assign(desk,initial()); return load(); }
    if ('filter' in data) return filter('kind',data.filter);
    if ('state' in data) return filter('status',desk.status === data.state ? '' : data.state);
    if ('clear' in data) { Object.assign(desk,initial()); return paint(); }
    if ('more' in data) { desk.limit += 24; return paint(); }
    if ('batch' in data) return batchAccept(btn);
    if (btn.id === 'as-import-shots') return importShots(btn);
    if (data.proofFor) { desk.active = Number(data.proofFor); return proof(true); }
    if (data.related) return reveal(Number(data.related));
    const id = Number(data.library || data.create || btn.closest('[data-item]')?.dataset.item || desk.active);
    const row = desk.rows.find(r => r.id === id);
    if (!row) return;
    if (data.proofLink) {
      const doc = desk.doc;
      remember(row);
      const position = { filters:state(), runId:row.run_id, reveal:row.id };
      return openSource({id:'writing',episode:doc.episode_id,sub:['novel','script'].indexOf(doc.kind),param:doc.id,
        anchor:desk.range && {range:desk.range,version:desk.batch.base_version}}, {id:'assets',sub:2,title:'提取候选',
          onReturn:() => Object.assign(localPosition('extractDesk'),position)});
    }
    if (data.library || data.create) {
      const form = seat.forms?.get(id);
      return openExtracted({row,run:desk.batch,asset:desk.library.get(row.asset_id),
        variantId:form?.asset === row.asset_id ? form.variant : null,studio:!!data.create,onReturn:() => remember(row)});
    }
    if (row.status !== 'pending' || row.kind === 'shot') return;
    if (data.reject) return decide(btn,row,null);
    if (data.merge || data.compare) {
      const target = Number(data.compare || btn.closest('[data-item]').querySelector('[data-merge-sel]').value);
      if (desk.library.has(target)) return decide(btn,row,desk.library.get(target));
    }
    if (data.accept || data.acceptVariant) {
      const variant = !!data.acceptVariant;
      const draft = desk.review.get(id).draft;
      if (draft && draft.variantMode !== variant && (!await confirmDecision(btn,'切换校对方式',
        '切换后将按原始候选填写，新修改会替换这条候选的旧草稿。','继续') || !live())) return;
      editCandidate({ desk,row,variant,signal,repaint:paint,save:(body,button) =>
        commit(row,button,() => api.extractAccept(id,body),variant ? '已新增服饰形态，所属角色' : '已入库') });
    }
  }

  host.addEventListener('click',onClick,{ signal });
  host.addEventListener('change',({target}) => {
    if (!live() || busy || host.inert) return;
    if (target.id === 'xc-run') {
      Object.assign(desk,initial());
      desk.picks.clear();
      return load(Number(target.value));
    }
    if (target.hasAttribute('data-status')) return filter('status',target.value);
    if (target.hasAttribute('data-pick-all')) {
      desk.picks = new Set(target.checked ? desk.safe.map(r => r.id) : []);
      syncSelection();
    } else if (target.dataset.pick) {
      const id = Number(target.dataset.pick);
      if (target.checked) desk.picks.add(id);
      else desk.picks.delete(id);
      syncSelection();
    } else if (target.dataset.mergeSel) {
      target.closest('.xc-merge').querySelector('button').disabled = !target.value;
    }
  },{signal});
  function expandChoices({target}) {
    if (!target.dataset.mergeSel || target.dataset.full) return;
    const row = desk.shown.find(r => r.id === Number(target.dataset.mergeSel));
    const choices = desk.writable[row.kind];
    if (choices.length > 50) target.innerHTML = targets(choices,Number(target.value));
    target.dataset.full = '1';
  }
  host.addEventListener('focusin',expandChoices,{signal});
  host.addEventListener('pointerdown',expandChoices,{signal});
  host.addEventListener('input',({target}) => {
    if (busy || host.inert) return;
    if (target.hasAttribute('data-search')) filter('query',target.value);
    if (target.dataset.findTarget) {
      const row = desk.shown.find(r => r.id === Number(target.dataset.findTarget));
      const merge = target.closest('.xc-merge');
      const select = merge.querySelector('select');
      const query = normalize(target.value);
      const choices = desk.writable[row.kind].filter(a =>
        [a.name,...(a.aliases || [])].some(value => normalize(value).includes(query)));
      select.innerHTML = choices.length ? targets(choices,null) : '<option value="">没有匹配的目标</option>';
      select.dataset.full = '1';
      merge.querySelector('button').disabled = true;
    }
  },{signal});
  load(requested);
}
