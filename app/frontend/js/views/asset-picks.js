/** 审选数据按资产与批次分开。切批次先锁住前一批，只有当前读取能换图。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { run } from '../util.js';
import { compareImages } from '../cut-compare.js';
import { frameUrl } from '../ui/media-url.js';
import { canChangeAsset } from './asset-readiness.js';
import { candidateReviewFor, candidateTarget, candidateUrl, candidatesHtml, usableCandidate } from './asset-candidates.js';
import { openReferenceImage } from './asset-reference-actions.js';

export function mountPicks(root,d,signal,resume) {
  const host = root.querySelector('#as-cands');
  if (!host) return;
  const q = sel => host.querySelector(sel);
  const current = () => !signal.aborted && host.isConnected && !store.switchingProject && store.can('job:read');
  const canEdit = () => d.targetId > 0 && d.baseReference && canChangeAsset(d.baseReference);
  let pending, message = '', presented = d.candidates, history = d.imageHistory;
  const pendingReview = new Set();
  const events = d.reviewEvents ??= new EventTarget();
  signal.addEventListener('abort', () => {
    pending?.abort();
    for (const r of pendingReview) if (r.state === 'loading') r.state = 'idle';
  },{once:true});

  function sync() {
    const review = candidateReviewFor(d);
    const n = review.selected.size;
    const status = q('[data-candidate-status]');
    const total = root.querySelector('[data-as-tab=picks] .ad-sec-cnt');
    if (total) total.textContent = d.candidates?.items.length || 0;
    const canApply = review.state === 'ready' && canEdit();
    const locked = !!pending || review.busy;
    const count = q('[data-candidate-count]');
    if (count) count.textContent = `已选 ${n} 张`;
    for (const jump of host.querySelectorAll('[data-batch-jump]')) {
      jump.hidden = !n;
      jump.textContent = `批量操作 (${n}) ↑`;
    }
    q('.as-cand-toolbar')?.classList.toggle('has-selection',n>0);
    q('.as-cands')?.classList.toggle('is-loading',!!pending);
    host.setAttribute('aria-busy',String(locked));
    for (const el of host.querySelectorAll('button,input,select')) {
      el.disabled = el.hasAttribute('data-candidate-history') ? review.busy : locked;
    }
    const fold = root.querySelector('[data-drop-cands]');
    if (fold) fold.disabled = locked || !d.candidates;
    for (const b of host.querySelectorAll('[data-candidate-mark],[data-candidate-clear]')) {
      b.disabled = locked || !n || !canApply;
    }
    const pair = q('[data-candidate-pair]');
    if (pair) pair.disabled = locked || n!==2;
    for (const b of host.querySelectorAll('[data-confirm-img]')) {
      const i = Number(b.dataset.confirmImg);
      b.disabled = locked || !canApply || !candidateTarget(d,review.targets.get(i));
    }
    const save = q('[data-candidate-import]');
    if (save) {
      const target = candidateTarget(d,review.target);
      save.disabled = locked || !canApply || !n || n>32 || !target || review.filter==='archived';
      save.textContent = n && target ? `存入 ${n} 张到${target}` : '批量存入';
    }
    if (status) status.textContent = message || (review.state==='error' ? '审选标记读取失败，重读成功后可存图。'
      : review.state==='loading' ? '正在读取审选标记…'
      : n>32 && save ? '一次最多存入 32 张，请减少选择。' : review.statusText);
  }

  function paint() {
    if (!current()) return;
    const focus = host.contains(document.activeElement) ? document.activeElement : null;
    const attr = focus?.getAttributeNames().find(a => a.startsWith('data-candidate-'));
    presented = d.candidates;
    history = d.imageHistory;
    host.innerHTML = candidatesHtml(d);
    sync();
    if (attr) q(`[${attr}="${CSS.escape(focus.getAttribute(attr))}"]`)?.focus({preventScroll:true});
    void loadReview();
  }

  async function loadReview() {
    if (!current() || !d.candidates || !q('[data-candidate-filter]')) return;
    const review = candidateReviewFor(d);
    if (review.state !== 'idle') return;
    review.state = 'loading';
    pendingReview.add(review);
    sync();
    try {
      const marks = await api.assetCandidateReview(d.targetId,d.candidates.job_id,{signal});
      if (signal.aborted) return;
      review.marks = marks;
      review.state = 'ready';
    } catch {
      if (!signal.aborted) review.state = 'error';
    } finally {
      pendingReview.delete(review);
    }
    if (current() && review === candidateReviewFor(d) && !pending) paint();
  }

  async function changeBatch(job) {
    pending?.abort();
    const reader = new AbortController();
    pending = reader;
    const options = {signal:reader.signal};
    message = `正在读取批次 #${job.job_id}…`;
    sync();
    try {
      const [items,meta] = await Promise.all([api.jobArtifacts(job.job_id,options),api.job(job.job_id,options)]);
      if (!current() || pending !== reader) return;
      d.candidates = {job_id:job.job_id,variant_id:job.target_variant_id,items};
      d.jobMeta = meta;
      message = '';
    } catch {
      if (!current() || pending !== reader) return;
      message = `读取批次 #${job.job_id} 失败，已保留原选择，请重试。`;
    }
    if (pending !== reader) return;
    pending = null;
    paint();
  }

  host.addEventListener('change',e => {
    const input = e.target;
    const review = candidateReviewFor(d);
    if (!current() || review.busy) return;
    if (input.matches('[data-candidate-history]')) {
      const job = d.imageHistory?.find(j => j.job_id===Number(input.value) && j.status==='succeeded');
      if (job) void changeBatch(job);
      return;
    }
    if (pending || !canEdit() || review.state !== 'ready') {
      if (input.matches('[data-candidate-filter]')) input.value = review.filter;
      return;
    }
    message = review.statusText = '';
    if (input.matches('[data-candidate-filter]')) {
      review.filter = input.value;
      review.selected.clear();
      paint();
      return;
    }
    if (input.matches('[data-candidate-target]')) review.target = input.value;
    if (input.matches('[data-save-target]')) review.targets.set(Number(input.dataset.saveTarget),input.value);
    if (input.matches('[data-candidate-tick]')) {
      const top = input.getBoundingClientRect().top;
      const i = Number(input.dataset.candidateTick);
      if (input.checked) review.selected.add(i);
      else review.selected.delete(i);
      input.closest('figure').classList.toggle('is-selected',input.checked);
      sync();
      // 窄屏第一张被勾选时，工具栏会展开；让手指下的图保持原位。
      window.scrollBy({top:input.getBoundingClientRect().top-top,behavior:'instant'});
      return;
    }
    sync();
  });

  function compare(button, indexes, includeReferences) {
    const id = d.candidates.job_id;
    const images = indexes.map(i => ({asset:{id,name:'候选 '+(i+1)},label:'作业 '+id,url:candidateUrl(id,i)}));
    if (includeReferences) {
      const refs = [d.baseReference,...d.variants].flatMap(g => g.ref_images.map((path,i) => ({
        asset:{id:g.id,name:g===d.baseReference?'基础设定':g.name},
        group:g===d.baseReference ? 0 : g.id,
        label:g.image_purposes?.[path] || '参考图 '+(i+1),url:frameUrl(path),
      }))).filter(r=>r.url);
      const preferred = d.candidates.variant_id || 0;
      refs.sort((a,b) => Number(b.group===preferred)-Number(a.group===preferred));
      if (!refs.length) {
        message = '该资产还没有参考图，可勾选两张候选直接对照。';
        sync();
        return;
      }
      images.unshift(refs.shift());
      images.push(...refs);
    }
    compareImages(button,images,signal,includeReferences ? '参考图与候选对照' : '候选对照');
  }

  host.addEventListener('click', async e => {
    const btn = e.target.closest('button');
    if (!btn || btn.disabled || !current() || pending || !d.candidates) return;
    const review = candidateReviewFor(d);
    if (review.busy) return;
    const data = btn.dataset;
    message = '';
    if ('previewImg' in data) return openReferenceImage(data.previewImg,btn.getAttribute('aria-label'));
    if ('compareCandidate' in data) return compare(btn,[Number(data.compareCandidate)],true);
    if ('candidateContinue' in data) return resume();
    if ('reloadCandidates' in data) {
      review.state = 'idle';
      return loadReview();
    }
    if (!canEdit() || review.state !== 'ready') return;
    if ('batchJump' in data) {
      q('.pick-actions').scrollIntoView({block:'center'});
      q('.pick-actions button:enabled')?.focus({preventScroll:true});
      return;
    }
    if ('candidateClear' in data) {
      review.selected.clear();
      review.statusText = '';
      return paint();
    }
    const single = 'confirmImg' in data;
    const indexes = single ? [Number(data.confirmImg)] : [...review.selected];
    if ('candidatePair' in data && indexes.length===2) return compare(btn,indexes,false);
    const state = data.candidateMark;
    if (!single && !state && !('candidateImport' in data)) return;
    const target = single ? review.targets.get(indexes[0]) : review.target;
    const name = candidateTarget(d,target);
    const jobId = d.candidates.job_id;
    if (!indexes.length || indexes.some(i=>!usableCandidate(d.candidates.items[i]))) return;
    if (!state && (!name || indexes.length>32 || indexes.some(i=>review.marks[i]==='archived'))) return;
    const variant_id = target==='base' ? null : Number(target);
    review.busy = true;
    review.statusText = state ? '正在更新标记…' : `正在存入 ${name}…`;
    sync();
    let result;
    const ok = await run(state ? '更新标记' : '存入资产',async () => {
      if (state) result = await api.setAssetCandidateReview(d.targetId,jobId,{indexes,state});
      else if (single) result = await api.assetImportImage(d.targetId,{job_id:jobId,artifact_index:indexes[0],variant_id});
      else result = await api.batchImportAssetCandidates(d.targetId,{job_id:jobId,indexes,variant_id});
    });
    review.busy = false;
    if (!ok) {
      review.statusText = state ? '更新未确认，已保留选择。' : '未收到入库确认，已保留选择。请先核对图库再重试。';
    } else if (state) {
      review.selected.clear();
      review.marks = result;
      review.statusText = `${indexes.length} 张已${{favorite:'收藏',archived:'淘汰',pending:'恢复待选'}[state]}。`;
    } else {
      indexes.forEach(i => {
        review.selected.delete(i);
        review.targets.delete(i);
      });
      review.statusText = single ? `第 ${indexes[0]+1} 张已存入${name}，当前 ${result.image_count} 张。`
        : `${name} · 新增 ${result.imported} 张，已在库 ${result.reused || 0} 张。`;
    }
    // 切走又返回时由当前挂载实例消费同一笔写入的结果。
    events.dispatchEvent(new CustomEvent('asset:reviewed',{detail:{review,stored:ok && !state}}));
  });

  events.addEventListener('asset:reviewed', ({detail}) => {
    if (!current() || detail.review !== candidateReviewFor(d)) return;
    if (detail.stored) window.dispatchEvent(new CustomEvent('app:refresh'));
    else paint();
  },{signal});
  host.updatePicks = () => {
    if (pending) return;
    if (presented !== d.candidates || history !== d.imageHistory) {
      message = '';
      paint();
    } else sync();
  };
  sync();
  void loadReview();
}
