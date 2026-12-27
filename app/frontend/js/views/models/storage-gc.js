/** 系统配置和存储管理共用清理预览。只允许操作当前可见页的显式选择。 */
import { api } from '../../api.js';
import { store } from '../../store.js';
import { confirmDanger, escapeHtml as esc } from '../../util.js';
import { bytes, icon, listView, shell, statusLabel, tag, total, types } from './storage-list.js';

function jobRow(r){
  const more=r.file_count-r.files.length;
  return `<label role="listitem" class="sg-row sg-check">
    <input type="checkbox" aria-label="选择作业 #${r.job_id} 的历史废片" data-gc-job="${r.job_id}" ${r.proof?'':'disabled'}>
    <span class="sg-name"><strong>${tag(statusLabel[r.status]||r.status,'warm')} #${r.job_id} · ${esc(types[r.capability]||r.capability)} · ${r.file_count} 个文件</strong>
      <small>${esc(r.name)}${more>0?' … 另有 '+more+' 个文件':''}</small>
      <small>${r.project_id?'项目 #'+r.project_id:'无项目'} · ${esc(r.created_at?.slice(0,10))} · ${esc(r.reason)}</small></span>
    <b>${bytes(r.bytes)}</b></label>`;
}

export function mountGc(host,signal,{initial,global=false,onChange}={}){
  const pid=store.currentId,owner=store.user;
  const alive=()=>host.isConnected&&!signal?.aborted&&owner===store.user&&pid===store.currentId&&store.can('system:config');
  const q=s=>host.querySelector(s);
  host.innerHTML=`<div class="sg-title"><div><h3>${icon('sub-film')}历史废片</h3>
    <p>按作业永久删除，无法恢复。保留最新成功版本、已关联作业和手动保留项。</p></div>
    <div class="sg-actions"><select data-gc-scope aria-label="清理范围">${pid?'<option value="project">当前项目 #'+pid+'</option>':''}
    <option value="all">所有项目</option></select><button type="button" class="btn sm" id="gc-scan-btn">重新扫描</button></div></div>
    <p class="sg-note" data-gc-note role="status"></p>
    <div data-gc-content hidden>
      <p class="sg-stats"></p>
      ${shell('废片','作业号、文件名、项目号',[['','全部状态'],['failed','失败'],['cancelled','已取消'],['succeeded','被取代']])}
    </div>`;
  const scope=q('[data-gc-scope]'), scan=q('#gc-scan-btn'), note=q('[data-gc-note]'), content=q('[data-gc-content]');
  if(global||!pid)scope.value='all';
  const bar=document.createElement('div');
  bar.className='sg-selection';
  bar.innerHTML=`<label><input type="checkbox" data-gc-page>选中本页</label>
    <span data-gc-summary></span><button type="button" class="btn sm danger" id="gc-exec-btn" disabled>永久删除所选</button>`;
  q('[data-sg-rows]').before(bar);
  const exec=q('#gc-exec-btn'), page=q('[data-gc-page]');
  let rows=[],busy=false,invalid=false,revision=0;
  const boxes=()=>[...host.querySelectorAll('[data-gc-job]:enabled')];
  const selection=()=>rows.filter(r=>q(`[data-gc-job="${r.job_id}"]:checked:enabled`));
  const current=()=>scope.value==='project'?pid:undefined;

  function summarize(){
    const selected=selection(), count=boxes().length;
    page.checked=count>0&&selected.length===count;
    page.indeterminate=!!selected.length&&!page.checked;
    page.disabled=busy||!count;
    exec.disabled=busy||!selected.length;
    q('[data-gc-summary]').textContent=`已选 ${selected.length} 条 · ${bytes(total(selected))}`;
  }
  const list=listView(content,{row:jobRow,unit:'条作业',match:(r,m)=>!m||r.status===m,
    empty:'未发现可清理的历史废片。',changed:slice=>{rows=slice;summarize();}});
  page.onchange=()=>{for(const box of boxes())box.checked=page.checked;summarize();};
  q('[data-sg-rows]').onchange=summarize;
  function lock(flag){
    busy=flag;
    scan.disabled=scope.disabled=flag;
    content.inert=flag;
    summarize();
  }
  function render(data){
    invalid=false;
    q('.sg-stats').textContent=`可清理 ${data.candidate_count} 条 · 预计释放 ${bytes(data.reclaimable_bytes)}　已保护 ${data.protected_count} 条`;
    list.replace(data.items.map(r=>({...r,name:r.files.join('、'),date:r.created_at,
      search:[r.job_id,r.project_id,r.capability,...r.files].join(' ')})));
    content.hidden=false;
  }
  async function refresh(receipt=''){
    if(!alive()||busy)return;
    const mark=revision;
    lock(true);
    content.hidden=true;
    list.replace([]);
    note.textContent=receipt+' 正在核对文件和引用…';
    try{
      const data=await api.systemGcPreview(current(),{signal});
      if(!alive()||revision!==mark)return;
      render(data);
      note.textContent=receipt;
    }catch(err){
      if(alive())note.textContent=receipt+' 清单读取失败，请重新扫描。'+err.message;
    }finally{
      lock(false);
      if(alive()&&mark!==revision&&!host.closest('[hidden]'))refresh();
    }
  }
  scope.onchange=()=>{list.reset();refresh();};
  scan.onclick=()=>refresh();
  exec.onclick=async()=>{
    if(busy||invalid||!alive())return;
    const selected=selection();
    if(!selected.length)return;
    const ids=selected.map(r=>r.job_id), project=current();
    const proofs=Object.fromEntries(selected.map(r=>[r.job_id,r.proof]));
    const count=selected.reduce((n,r)=>n+r.file_count,0);
    lock(true);
    let receipt;
    try{
      if(!await confirmDanger({scope:host,title:'永久删除所选废片？',okText:'永久删除',
        body:`${esc(scope.selectedOptions[0].textContent)} · ${ids.length} 条作业 · ${count} 个文件 · ${bytes(total(selected))}<br>
          作业 #${ids.join('、#')}<br>删除包含各行未展开的文件。不会进入隔离区，无法恢复。`}))return;
      if(!alive()||invalid||project!==current()||ids.join()!==selection().map(r=>r.job_id).join())return;
      note.textContent='正在复核并清理，请稍候…';
      const result=await api.systemGcExecute({job_ids:ids,proofs,project_id:project});
      const skipped=result.skipped_job_ids;
      receipt=`已删除 ${result.deleted_files} 个文件 · ${bytes(result.reclaimed_bytes)}。`+
        (skipped.length?'已跳过或未全部清理 #'+skipped.join('、#')+'，请复核最新清单。':'');
    }catch(err){
      receipt='清理结果未确认，请核对最新清单。'+err.message;
    }finally{lock(false);}
    if(!alive())return;
    onChange?.();
    await refresh(receipt);
  };
  if(initial)render(initial);
  else refresh();
  return {
    invalidate(){revision++;invalid=true;content.hidden=true;list.replace([]);},
    // 关闭确认框与切区可发生在同一轮事件中，Promise 尚未继续也要先撤销选择。
    leave(){for(const box of boxes())box.checked=false;summarize();},
    open(){if(invalid)refresh();},
  };
}
