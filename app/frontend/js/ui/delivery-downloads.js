/** 本机只知道用户发起过下载。ZIP 的完整性和读取权限仍由原生下载路由核对。 */
import { store } from '../store.js';

export const batchNumber = revision=>'D'+String(revision).padStart(2,'0');

export function downloadLog(root, desk, signal, locate) {
  const user=store.user?.id;
  const key=`fv.delivery.attempts.1.${user}.${desk.project_id}.${desk.episode_id}`;
  const records=root.querySelector('[data-dh-records]');
  const note=root.querySelector('[data-dh-download-note]');
  const valid=()=>root.isConnected && !signal.aborted && user && store.user?.id===user &&
    store.currentId===desk.project_id && store.can('job:read');
  const packages=new Map(desk.history.map(p=>[p.id,p]));
  let volatile=false;
  let attempts=[];
  function read() {
    if (volatile || !valid()) return;
    try {
      const values=JSON.parse(localStorage.getItem(key) || '[]');
      attempts=Array.isArray(values)?values.filter(r=>r && packages.has(r.id) &&
        packages.get(r.id).sha256===r.digest && Number.isSafeInteger(r.at) && r.at>0 && r.at<=8640000000000000)
        .slice(0,50):[];
    } catch { volatile=true; }
  }
  function paint() {
    if (!valid()) return;
    const grouped=new Map();
    for (const r of attempts) grouped.set(r.id,(grouped.get(r.id)||0)+1);
    for (const label of root.querySelectorAll('[data-dh-attempts]')) {
      const n=grouped.get(Number(label.closest('[data-batch]').dataset.batch));
      label.textContent=n?`已发起 ${n} 次`:'';
      label.hidden=!n;
    }
    root.querySelector('[data-dh-log-count]').textContent=attempts.length;
    records.innerHTML=attempts.map(r=>{
      const p=packages.get(r.id);
      return `<li><time datetime="${new Date(r.at).toISOString()}">${new Date(r.at).toLocaleString('zh-CN',{hour12:false})}</time>
        <span>${batchNumber(p.revision)} · v${p.manifest.version}</span>
        <button class="btn xs" type="button" data-dh-locate="${p.id}">查看清单</button></li>`;
    }).join('');
    root.querySelector('[data-dh-empty-log]').hidden=!!attempts.length;
  }
  read();
  paint();
  // 再打开时合并本浏览器其他标签页发起的下载，不给每轮刷新增加全局监听。
  root.querySelector('[data-dh-log]').addEventListener('click',()=>{read();paint();});
  records.onclick=e=>{
    const button=e.target.closest('[data-dh-locate]');
    if (button && valid()) locate(Number(button.dataset.dhLocate));
  };
  root.addEventListener('click',e=>{
    const link=e.target.closest('[data-ship-download]');
    if (!link || e.defaultPrevented) return;
    const p=packages.get(Number(link.dataset.shipDownload));
    if (!p || !valid()) { e.preventDefault(); return; }
    if (!e.isTrusted || e.button!==0 || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    read();
    attempts.unshift({id:p.id,digest:p.sha256,at:Date.now()});
    attempts.length=Math.min(attempts.length,50);
    if (!volatile) {
      try { localStorage.setItem(key,JSON.stringify(attempts)); }
      catch { volatile=true; }
    }
    paint();
    note.textContent=`已发起 ${batchNumber(p.revision)} 下载，请在浏览器中确认结果。${volatile?'本次记录仅在当前页面可见。':''}`;
  });
}
