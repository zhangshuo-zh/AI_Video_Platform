/** 仅存在本页签的当前登录会话里。绝不保存云端节点、确认令牌或视觉模型。 */
import { watchUnload } from '../../edit-session.js';
import { store } from '../../store.js';
const sessions=new WeakMap();

export function planDraft(host,pid,desk,current,signal){
  const user=store.user;
  if(!sessions.has(user)) sessions.set(user,new Map());
  const drafts=sessions.get(user);
  const form=host.querySelector('#wb-plan'), banner=host.querySelector('.ts-resume');
  let dirty=false;
  const fields=['name','steps','save_every','seed','resolution','lr','rank','base'];
  const cards=()=>Array.from(form.querySelectorAll('.wb-sample'));
  const read=(card,key)=>card.querySelector('[data-'+key+']');
  const identity=card=>current().assets[Number(read(card,'img').dataset.img)];
  const key=asset=>JSON.stringify([asset.asset,asset.ref]);
  const changed=()=>cards().filter(card=>read(card,'img').checked||read(card,'wb-view').value||
    read(card,'caption').value!==identity(card).caption||read(card,'repeat').value!=='1');
  const show=()=>{banner.hidden=!drafts.has(pid);};
  function snapshot(){
    const settings=Object.fromEntries(fields.map(k=>[k,form.elements.namedItem(k).value]));
    const rows=changed().map(card=>({
      id:key(identity(card)),caption:read(card,'caption').value, repeat:read(card,'repeat').value,
      checked:read(card,'img').checked,view:read(card,'wb-view').value,order:card.dataset.planOrder
    }));
    return {settings,rows,prop:host.querySelector('#wb-prop').checked};
  }
  function recover(){
    const entry=drafts.get(pid);
    if(!entry) return;
    const map=new Map(cards().map(c=>[key(identity(c)),c]));
    if(entry.rows.some(r=>!map.has(r.id)||r.view&&read(map.get(r.id),'wb-view').disabled))
      throw Error('暂存素材缺失或用途已变化，保留当前内容。请去资产中心核对。');
    desk.scope.resetFilters();
    desk.scope.resetUndo();
    for(const [k,v] of Object.entries(entry.settings)) form.elements.namedItem(k).value=v;
    for(const card of cards()){
      const prev=entry.rows.find(r=>r.id===key(identity(card)));
      read(card,'caption').value=prev?.caption??identity(card).caption;
      read(card,'wb-view').value=prev?.view||'';
      read(card,'img').disabled=!!prev?.view;
      read(card,'img').checked=!!prev?.checked;
      read(card,'repeat').value=prev?.repeat??1;
      read(card,'repeat').disabled=!prev?.checked;
      card.dataset.planOrder=prev?.order??1000;
    }
    const node=form.querySelector('[data-cloud]');
    if(node)node.value='';
    host.querySelector('#wb-prop').checked=entry.prop;
    discard();
    form.dispatchEvent(new Event('input',{bubbles:true}));
  }
  function discard(){drafts.delete(pid);show();}
  show();
  watchUnload(()=>dirty||drafts.has(pid),signal);
  return {
    edit(){dirty=true;},
    dirty:()=>dirty,
    save(payload){
      if(JSON.stringify(payload)!==JSON.stringify(desk.recipe()))return false;
      // 未选用的手改标注不在已保存版本内，仍需保留。
      dirty=changed().some(c=>!read(c,'img').checked&&!read(c,'wb-view').value);
      return !dirty;
    },
    keep(){
      if(dirty){
        drafts.set(pid,snapshot());
      }
    },
    recover,discard
  };
}
