import { store } from '../store.js';
import { api } from '../api.js';
import { SHOT_TASK_GROUPS, shotTasks, openShotTask } from '../episode-work.js';
import { projectLabel } from '../project-label.js';
import { moduleOrder, preferences } from './preferences.js';
import { gotoEntry } from '../goto.js';

const normalize = s => String(s || '').normalize('NFKC').replace(/\s+/g,'').toLowerCase();
const context = () => JSON.stringify([store.user?.id,store.currentId,store.currentEpisodeId,store.permissions]);
export function commandSearch(visible,draw,status) {
  let session, cache, timer, scope, generation = 0;
  function cancel() {
    clearTimeout(timer);
    session?.abort();
    cache = null;
    generation++;
  }
  function request(id,read) {
    const entries = cache;
    if (!entries.has(id)) entries.set(id,read().catch(() => { entries.delete(id); return null; }));
    return cache.get(id);
  }
  function search(value) {
    const key = normalize(value).slice(0,100);
    if (scope !== context() || !cache) {
      cancel();
      scope = context();
      session = new AbortController();
      cache = new Map();
    }
    clearTimeout(timer);
    const seq = ++generation, {signal} = session, pid = store.currentId, eid = store.currentEpisodeId;
    const modules = moduleOrder(visible(),key);
    const rows = modules.map(m => ({id:m.id,label:m.label,run:() => {
      if (visible().some(item => item.id === m.id)) gotoEntry({module:m.id});
    }}));
    const add = (label,run,terms = '') => {
      if (normalize(label+' '+terms).includes(key)) rows.push({id:'hit-'+rows.length,label,run});
    };
    const entitled = pid && store.can('project:read');
    const docs = entitled && store.can('doc:read'), jobs = entitled && store.can('job:read');
    const exact = /^#(\d+)$/.exec(key);
    const shortcuts = key === '最近' || key === '常用';
    if (key && !shortcuts) {
      add('个人工作区 · 偏好与常用入口',() => preferences(visible()),'设置 布局');
      if (docs && store.currentEpisode) add('本集导演台 · 续看与生产效率',async () => {
        const origin = context();
        const root = document.getElementById('view-root');
        const page = root.firstElementChild;
        const { openDirector } = await import('./director.js');
        if (context() === origin && page?.isConnected) openDirector(root);
      },'生产成本 计时');
      if (entitled) {
        if (!exact) for (const p of store.activeProjects) add('项目 · '+projectLabel(p,store.projects),
          () => gotoEntry({module:'production',project_id:p.id,switchProject:true}));
        if (docs) for (const ep of store.episodes) add('第 '+ep.seq+' 集 · '+ep.title,() =>
          gotoEntry({module:'writing',sub:2,episode_id:ep.id,project_id:pid}));
      }
      for (const m of visible()) (m.subs || []).forEach((name,sub) => {
        const aliases = m.subAliases?.[name] || [];
        if ([name,...aliases].some(s => normalize(s).includes(key))) {
          add(m.label+' / '+name,() => gotoEntry({module:m.id,sub}),aliases.join(' '));
        }
      });
    }
    const publish = () => draw(rows.slice(0,60));
    publish();
    status.textContent = '';
    if (!key || !entitled || modules.some(m => normalize(m.label) === key || m.aliases?.includes(key)) || shortcuts) return;
    timer = setTimeout(async () => {
      if (scope !== context() || signal.aborted || seq !== generation) return;
      status.textContent = '搜索本项目…';
      const options = {signal};
      const tasks = eid && docs && /待审|补分镜|返工|缺素材|作业异常|失败|待做视频/.test(key);
      const group = [];
      const fetch = (name,load) => group.push([name,request(name,load)]);
      if (jobs && exact && Number.isSafeInteger(+exact[1]) && +exact[1]>0) {
        fetch(key,() => api.job(+exact[1],options));
      } else if (!exact) {
        if (docs && eid) fetch('shots',() => api.shots(eid,{signal,includeJobs:!!jobs}));
        if (tasks) fetch('tasks',() => api.production(pid,eid,true,options));
        if (docs) fetch('documents',() => api.documents(pid,null,options));
        if (store.can('asset:read')) fetch('assets',() => api.assets(pid,null,'all',options));
        if (jobs && /作业|失败|生成中|排队/.test(key))
          fetch('jobs',() => api.jobs({project_id:pid,episode_id:eid,limit:50},options));
      }
      const found = await Promise.all(group.map(([,p]) => p));
      if (scope !== context() || signal.aborted || seq !== generation) return;
      const data = Object.fromEntries(group.map(([k],i) => [k,found[i]]));
      const go = entry => () => gotoEntry({project_id:pid,...entry});
      if (tasks && data.tasks?.board?.episode_id === eid) {
        for (const t of shotTasks(data.tasks.board)) {
          if (t.job_id && !jobs) continue;
          add(`${SHOT_TASK_GROUPS[t.group] || '待办'} · 第 ${t.seq} 镜`,() => openShotTask(t,pid,eid),t.group === 'failed' ? '失败' : '');
        }
      }
      for (const s of data.shots || []) {
        if (s.episode_id !== eid) continue;
        const names = store.can('asset:read') ? (s.continuity_assets||[]).map(a => a.name) : [];
        const roles = names.filter(n => normalize(n).includes(key));
        add(`第 ${s.seq} 镜 · ${s.summary || '未填摘要'}${roles.length ? ' / '+roles.join('、') : ''}`,
          go({module:'shot',shot_id:s.id,episode_id:eid,pendingFocus:true}),s.seq+'镜 镜'+s.seq+' '+names.join(' '));
      }
      for (const a of data.assets || []) {
        if (a.project_id != null && a.project_id !== pid) continue;
        add('资产 · '+a.name,go({module:'assets',asset_id:a.id}));
      }
      for (const d of data.documents || []) {
        if (d.project_id !== pid || !['novel','script'].includes(d.kind)) continue;
        add(d.kind_label+' · '+d.title,go({module:'writing',param:d.id,sub:d.kind === 'novel' ? 0 : 1,episode_id:d.episode_id}));
      }
      const hit = exact ? data[key] : null;
      for (const j of exact ? [hit] : data.jobs?.items || []) {
        if (!j || j.project_id !== pid || (exact && j.id !== Number(exact[1]))) continue;
        add(`作业 #${j.id} · ${j.status_label} · ${j.model_code}`,go({module:'generate',job_id:j.id,episode_id:j.episode_id}),
          j.status === 'running' ? '生成中' : '');
      }
      publish();
      status.textContent = found.includes(null) ? '部分记录不可读，可重新搜索' :
        rows.length > 60 ? '只展示前 60 条，请细化关键词' : data.jobs ? '作业按最近 50 条筛选，精确查找请用 #编号' : '';
    },200);
  }
  return { search,cancel,valid: () => scope === context(),run: row => { if (row && scope === context()) row.run(); } };
}
