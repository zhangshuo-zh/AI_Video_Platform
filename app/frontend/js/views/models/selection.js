/** 只保存当前登录会话、当前项目的两栏选择。离开页面时丢弃产物、报价请求与媒体元素。 */
import { setupLabel } from './model-files.js';
import { api } from '../../api.js';
import { store } from '../../store.js';
import { gotoEntry } from '../../goto.js';
import { escapeHtml as esc } from '../../util.js';
import { deviceInfo, costOptions, bindCost, sampleInfo, loadSample } from '../../ui/model-evidence.js';
import { candidate, modelName, routeKey, serviceModel, trialDraft, trialProblem } from '../../workspace/model-selection.js';
import { showInstances } from './instances.js';

const sessions=new WeakMap();
function memory(user,pid) {
  if (!sessions.has(user)) sessions.set(user,new Map());
  const projects=sessions.get(user);
  if (!projects.has(pid)) projects.set(pid,{picks:[],prompt:''});
  return projects.get(pid);
}

export function selectorHtml() {
  return `<aside class="card ml-desk" aria-label="选型与对比">
    <header class="ml-line"><h2>试用对比</h2>
      <button type="button" class="btn sm" data-refresh-lab>刷新记录</button>
      <button type="button" class="btn sm" data-instances>管理实例 →</button></header>
    <div class="ml-common">
      <label for="ml-prompt">共用提示词</label>
      <textarea class="ctl" id="ml-prompt" rows="2" maxlength="6000" placeholder="写一段相同的提示词，分别试用 A 和 B。"></textarea>
      <small>在生成中心核对参数后提交，云端费用须单独确认。</small>
      <div role="status" data-lab-msg></div>
    </div>
    <div data-lab-grid>正在核对本机配置与项目记录…</div>
    <p class="ml-conclusion" data-conclusion></p>
  </aside>`;
}

export function mountSelector(root, rows, signal) {
  const pid=store.currentId, user=store.user, canRead=store.can('job:read') && !!pid;
  const state=memory(user,pid), q=s=>root.querySelector(s);
  const grid=q('[data-lab-grid]'), prompt=q('#ml-prompt'), msg=q('[data-lab-msg]');
  const parent=grid.closest('.ml-desk');
  const alive=()=>!signal.aborted && grid.isConnected && pid===store.currentId && user===store.user;
  const lookup=new Map(rows.map(r=>[routeKey(r),r]));
  let data={nodes:[],samples:[]}, options, request, painting, refreshing=false, ready=false;
  prompt.value=state.prompt;
  prompt.oninput=()=>{state.prompt=prompt.value;};
  const remember=(slot,extra={})=>({key:slot.key,nodeId:slot.nodeId,jobId:slot.jobId,
    price:slot.price,qty:slot.qty,rate:slot.rate,seconds:slot.seconds,pending:slot.pending,...extra});
  const devices=()=>gotoEntry({module:'models',sub:1,onEnter:()=>showInstances()});
  q('[data-instances]').onclick=devices;
  signal.addEventListener('abort',()=>{request?.abort();painting?.abort();},{once:true});

  function column(slot,i) {
    const {row}=slot, letter='AB'[i];
    const reason=refreshing?'正在核对执行环境':!pid?'请先选择项目':!store.can('job:submit')?'缺少提交权限':trialProblem(row,slot.node,options);
    const pending=slot.pending && !slot.jobs.some(j=>j.id===slot.pending);
    return `<section data-column="${i}" data-model-target="${esc(routeKey(row))}">
      <div class="ml-choice"><b>${letter}</b><strong>${esc(modelName(row))}</strong>
        ${i?'<button class="btn sm" data-remove aria-label="移除对比 B">移除</button>':''}
        <small>${esc(row.provider)} · ${esc(row.model_code || '尚无规格')}</small></div>
      <div class="repo-quick-links"><button type="button" class="btn sm" data-model-setup>${setupLabel(row)}</button>
        <button type="button" class="btn sm" data-locate>回到列表</button></div>
      <h3>硬件与执行位置</h3>${deviceInfo(slot,data.host)}
      <h3>推理成本</h3><div class="ml-meter">${costOptions(slot)}</div>
      <button type="button" class="btn primary" data-try="${letter}" ${reason?'disabled':''}>试用 ${letter} →</button>
      ${reason?`<small>${esc(reason)}</small>`:''}
      <h3>本项目 · 成功样本</h3>
      ${pending?`<button class="btn sm" data-pending>检查新作业 #${slot.pending} →</button>`:''}
      ${canRead?sampleInfo(slot):'<small>选定可读取作业的项目后查看。</small>'}
    </section>`;
  }
  function paint(focus=false) {
    if (!alive()) return;
    painting?.abort();
    painting=new AbortController();
    const current=painting.signal;
    const slots=state.picks.map(p=>{
      const slot=candidate(lookup.get(p.key),data.nodes,data.samples,p);
      return {...p,...slot};
    });
    // 第一次读取实例列表时即使先点了模型，也不能把尚未获取的实例记成“主动不选”。
    if (ready) state.picks=slots.map(s=>remember(s));
    if (!slots.length) {
      grid.textContent='从模型仓库选择需要对比的模型。';
      return;
    }
    q('[data-conclusion]').textContent=slots.length===1?'从左侧选择「对比」加入 B，可跨筛选保留 A。':'按模型、实例分别读取最近成功样本。';
    grid.dataset.count=slots.length;
    grid.innerHTML=slots.map(column).join('');
    root.querySelectorAll('[data-model-key]').forEach(tr=>{
      const badges=slots.map((s,i)=>s.key===tr.dataset.modelKey?'AB'[i]:'').join('');
      tr.dataset.choice=badges;
      tr.querySelector('[data-select]').setAttribute('aria-pressed',String(badges.includes('A')));
      tr.querySelector('[data-compare]').setAttribute('aria-pressed',String(badges.includes('B')));
    });
    const evidence=slots.map((slot,i)=>{
      const col=q(`[data-column="${i}"]`), own=s=>col.querySelector(s);
      const pick=(patch)=>{
        state.picks[i]=remember(slot,patch);
        paint();
      };
      own('[data-locate]').onclick=()=>{
        const tr=[...root.querySelectorAll('[data-model-key]')].find(r=>r.dataset.modelKey===slot.key);
        if (!tr) return;
        if (tr.style.display==='none') q('[data-reset-models]').click();
        tr.querySelector(i?'[data-compare]':'[data-select]').focus({preventScroll:true});
        tr.scrollIntoView({block:'nearest'});
      };
      bindCost(col,slot);
      col.addEventListener('input',()=>{state.picks[i]=remember(slot);});
      col.addEventListener('change',()=>{if (col.isConnected) state.picks[i]=remember(slot);});
      if(i) own('[data-remove]').onclick=()=>{state.picks.pop();paint();};
      if (own('[data-node]')) own('[data-node]').onchange=e=>pick({nodeId:Number(e.target.value)||null,
        jobId:null,rate:null,seconds:null,pending:null});
      if (own('[data-job]')) own('[data-job]').onchange=e=>pick({jobId:Number(e.target.value),seconds:null});
      function view(id) {gotoEntry({module:'generate',project_id:pid,job_id:id});}
      if (own('[data-view]')) own('[data-view]').onclick=()=>view(slot.sample.id);
      if (own('[data-pending]')) own('[data-pending]').onclick=()=>view(slot.pending);
      own('[data-try]').onclick=()=>{
        if (!alive() || refreshing || current.aborted || !pid || !store.can('job:submit') ||
            trialProblem(slot.row,slot.node,options)) return;
        const draft=trialDraft(slot.row,slot.node,pid,prompt.value,'AB'[i],id=>{
          const saved=state.picks[i];
          if (saved?.key===slot.key && saved.nodeId===slot.nodeId) {
            Object.assign(saved,{pending:id,jobId:id,seconds:null});
          }
        });
        gotoEntry({module:'generate',project_id:pid,sub:0,jobPrefill:draft});
      };
      return loadSample(col,slot,pid,current);
    });
    if (slots.length===2) Promise.all(evidence).then(([a,b])=>{
      if (!alive() || current.aborted) return;
      let note='两栏均有样本后可核对提示词和参数。';
      if (slots[0].row.capability!==slots[1].row.capability) note='能力类别不同，请勿直接比较性能。';
      else if (a && b) {
        if (slots[0].sample.id===slots[1].sample.id) note='两栏选择了同一作业，请更换样本或实例。';
        else if (!a.prompt || a.prompt!==b.prompt) note='提示词缺失或不同，仅供参考。';
        else note=JSON.stringify(a.params.sort())===JSON.stringify(b.params.sort())
          ?'提示词与展示参数相同，仍需核对参考素材。':'提示词相同，展示参数有差异。';
      }
      q('[data-conclusion]').textContent=note;
    });
    if(focus && parent.getBoundingClientRect().top>innerHeight*0.7) parent.scrollIntoView({block:'start'});
  }
  function select(row,index) {
    const old=state.picks[index];
    if (!old || old.key!==routeKey(row)) state.picks[index]={key:routeKey(row)};
    if (index && state.picks[0].key===routeKey(row) && serviceModel(row)) {
      const next=data.nodes.find(n=>n.enabled && n.engine_code===(row.engine_code||row.provider) && n.id!==state.picks[0].nodeId);
      if (next) state.picks[1]={key:routeKey(row),nodeId:next.id};
    }
    paint(true);
  }
  state.picks=state.picks.filter(p=>lookup.has(p.key));
  if (!state.picks.length && rows.length) state.picks=[{key:routeKey(rows[0])}];
  q('#repo-rows').addEventListener('click',e=>{
    const action=e.target.closest('[data-select],[data-compare]');
    if (action) select(lookup.get(action.closest('tr').dataset.modelKey),action.hasAttribute('data-compare')?1:0);
  });
  async function refresh() {
    request?.abort();
    request=new AbortController();
    const token=request.signal;
    refreshing=true;
    grid.querySelectorAll('[data-try]').forEach(btn=>{btn.disabled=true;});
    msg.textContent='正在更新…';
    const [a,b]=await Promise.allSettled([api.modelWorkspace(canRead?pid:null,{signal:token}),
      api.providerOptions({signal:token})]);
    if (token.aborted || !alive()) return;
    const ok=a.status==='fulfilled' && a.value.project_id===(canRead?pid:null);
    refreshing=false;
    ready=ok;
    data=ok?a.value:{nodes:[],samples:[]};
    options=b.status==='fulfilled'?b.value:null;
    msg.textContent=[!ok?'实例与项目记录读取失败，请重试。':'',!options?'执行路线读取失败，暂停试用。':''].join('');
    for (const p of state.picks) {
      if (p.pending && data.samples.some(s=>s.id===p.pending)) {
        p.jobId=p.pending;p.pending=null;p.seconds=null;
      }
    }
    paint();
  }
  q('[data-refresh-lab]').onclick=refresh;
  void refresh();
}
