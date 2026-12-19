// 仅在 CDP 的临时数据库运行。真实批量写入、过期来源和取消离开。
window.prepWriteCheck = async (sample,part) => {
  const {renderView} = await import('/js/router.js');
  const {api} = await import('/js/api.js');
  const {pid,aid,sid,doc,other,episode,issue}=sample;
  const route=(id,sub=0,param=undefined)=>renderView(id,{sub,param});
  const check=(ok,msg)=>{if(!ok)throw Error(msg)};
  const click=sel=>{check(visible(q(sel)),'缺少 '+sel);q(sel).click()};
  const next=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  if(part==='story'){
    const {store}=await import('/js/store.js');
    const {world,keeper}=sample;
    const edit='.st-editor ';
    const title=edit+'[name=title]';
    const select=(name,id)=>{
      const el=q(edit+'[name='+name+']');
      el.value=String(id);
      el.dispatchEvent(new Event('change',{bubbles:true}));
      check(el.value===String(id),'关联选择 '+name);
    };
    const save=()=>click(edit+'[type=submit]');
    await route('knowledge',3);
    click('[data-st-mode=pairs]');
    click('[data-st-create]');
    check(q(edit+'[name=person0]').value===String(aid)&&q(edit+'[name=person1]').value===String(keeper),'同框登记双方预填');
    setValue(title,'并肩守潮');
    select('person1',aid);
    save();
    check(q(edit+'[role=alert]').innerText.includes('不同'),'禁止重复人选');
    select('person1',keeper);
    select('rule_id',world);
    save();
    await until(()=>q('.st-detail h2')?.innerText==='并肩守潮');
    const entryId=Number(q('[data-st-delete]').dataset.stDelete);
    check((await api.story(pid)).entries.find(r=>r.id===entryId)?.asset_ids.join()===[aid,keeper].join(),'登记方向落库');
    click('[data-st-edit]');
    setValue(title,'守潮同盟');
    save();
    await until(()=>q('.st-detail h2')?.innerText==='守潮同盟');
    click('[data-st-delete]');
    click('[data-d-ok]');
    await until(()=>!q('[data-st-key="'+entryId+'"]'));
    check(!(await api.story(pid)).entries.some(r=>r.id===entryId),'删除仅影响该关系');
    await route('knowledge',4);
    click('[data-st-new]');
    const data=await api.story(pid);
    const second=data.episodes.find(e=>e.id!==episode);
    const target=data.shots.find(s=>s.episode_id===second.id);
    select('episode_id',episode);
    select('shot_id',sid);
    select('document_id',doc);
    select('episode_id',second.id);
    check(!q(edit+'[name=shot_id]').value&&!q(edit+'[name=document_id]').value,'切集排除旧稿和旧镜');
    select('shot_id',target.id);
    select('rule_id',world);
    setValue(title,'倒叙 · 初见灯塔');
    setValue(edit+'[name=story_order]','1');
    save();
    await until(()=>q('.st-detail h2')?.innerText==='倒叙 · 初见灯塔');
    check(q('[data-st-key] strong').innerText==='倒叙 · 初见灯塔','跨集倒叙排在最前');
    click('[data-st-shot]');
    await until(()=>location.hash.startsWith('#shot/')&&visible(q('.prep-back')));
    check(store.currentEpisodeId===second.id,'定位第二集指定分镜');
    click('.prep-back');
    await until(()=>q('.st-detail h2')?.innerText==='倒叙 · 初见灯塔');
    await route('knowledge',2);
    click('[data-st-edit]');
    setValue(edit+'[name=body]','潮针转向规则变更');
    save();
    await until(()=>q('.st-body')?.innerText==='潮针转向规则变更');
    await route('knowledge',1);
    check(q('.st-flags').innerText.includes('世界观已更新'),'世界观改版联动检查');
    const perms=store.can;
    try{
      store.can=function(name){return name!=='doc:write'&&perms.call(this,name)};
      await route('knowledge',2);
      check(!q('[data-st-new],[data-st-edit],[data-st-delete]')&&!!q('[data-st-gallery]'),'只读用户可看图不可编辑');
    }finally{store.can=perms}
  }
  if(part==='writing'){
    const {store}=await import('/js/store.js');
    await renderView('writing',{project:pid,episode,sub:1,param:doc});
    const second=store.episodes.find(e=>e.id!==episode);
    const original={can:store.can,assets:api.assets,docContent:api.docContent};
    const pick=id=>{
      const sel=q('[data-writing-episode]');
      sel.value=String(id);
      sel.dispatchEvent(new Event('change',{bubbles:true}));
    };
    const active=()=>q('#doc-editor-title')?.dataset.docEp;
    const reveal=()=>{ if(q('[data-read-mode]')?.getAttribute('aria-pressed')==='true') click('[data-read-mode]'); };
    try {
      const other=await api.createDocument(pid,{
        kind:'script',title:'堤岸剧本',episode_id:second.id,content:'第 2 集，灯塔亮了。'
      });
      let calls=0;
      api.assets=async(...args)=>{calls++;return original.assets(...args)};
      await route('writing',1,doc);
      reveal();
      const ta=q('#doc-text'), saved=ta.value;
      const see='[data-peek-asset="'+aid+'"]';
      await until(()=>visible(q(see)));
      click(see);
      await until(()=>visible(q('[data-lib-image]')));
      check(calls===1&&q('#doc-text')===ta,'命中列表和图库共用一次资产读取');
      click('#doc-ref-toggle');
      const ref=q('#ref-drawer-body');
      await until(()=>ref.value.includes('潮音'));
      ta.setSelectionRange(1,4);
      ref.setSelectionRange(2,6);
      ref.dispatchEvent(new Event('select'));
      click('[data-use-excerpt]');
      const draft=saved.slice(0,4)+ref.value.slice(2,6)+saved.slice(4);
      check(ta.value===draft&&q('#doc-dirty').textContent==='未保存','选段插入保留原选区文字且不保存');
      click('[data-open-library]');
      click('[data-lib-visit]');
      await until(()=>visible(q('.modal [data-cancel]')));
      click('.modal [data-cancel]');
      await next();
      check(ta.isConnected&&ta.value===draft,'去资产详情可取消并保留未保存文字');
      pick(second.id);
      await until(()=>visible(q('.modal [data-cancel]')));
      click('.modal [data-cancel]');
      await next();
      check(ta.value===draft&&store.currentEpisodeId===episode&&active()===String(episode),'取消跨集不改变选集和草稿');
      click('[data-doc="'+other.id+'"] .doc-tree-title');
      await until(()=>visible(q('.modal [data-discard]')));
      click('.modal [data-discard]');
      await until(()=>active()===String(second.id));
      check((await api.docContent(doc)).content===saved&&store.currentEpisodeId===second.id,'跨集选择只丢弃未保存改动');
      click('.wr-tabs [data-sub="0"]');
      await until(()=>visible(q('[data-create-here]')));
      check(!q('#doc-text'),'空集不误开其他集小说');
      click('[data-create-here]');
      check(q('#nd-head').textContent.includes('夜色中的堤岸'),'空集新稿目标正确');
      if(!visible(q('#nd-cancel'))) click('#nd-tab-manual');
      click('#nd-cancel');
      click('.wr-tabs [data-sub="2"]');
      await until(()=>visible(q('#shots-split')));
      check(q('#shots-split').innerText.includes('第二集第一镜'),'同集转分镜');
      click('.wr-tabs [data-sub="1"]');
      await until(()=>active()===String(second.id));
      check(q('#doc-text').value.includes('灯塔'),'从分镜回到同集剧本');
      await route('writing',1,other.id);
      pick(episode);
      await until(()=>active()===String(episode));
      check(q('#doc-text').value===saved,'切集清理上一集深链');
      const shared=await api.createDocument(pid,{kind:'novel',title:'全项目总纲',episode_id:null,content:'共用稿'});
      await route('writing',0,shared.id);
      check(q('#doc-text').value==='共用稿\n'&&store.currentEpisodeId===episode,'共用稿不擅自切集');
      await route('writing',1,doc);
      reveal();
      if(!q('#ref-drawer-panel').hidden) click('#ref-drawer-close');
      let release;
      api.docContent=(id,...args)=>id===sample.novel?new Promise(r=>release=r):original.docContent(id,...args);
      click('#doc-ref-toggle');
      await until(()=>!!release);
      const sel=q('#ref-drawer-doc');
      sel.value=String(shared.id);sel.dispatchEvent(new Event('change'));
      await until(()=>q('#ref-drawer-body').value==='共用稿\n');
      release({content:'不应出现的旧稿'});
      await next();
      check(q('#ref-drawer-body').value==='共用稿\n','迟到稿件不得覆盖最新对照');
      api.docContent=original.docContent;
      click('#ref-drawer-close');
      await until(()=>visible(q(see)));
      click(see);
      click('[data-lib-visit]');
      await until(()=>q('[data-ad-snap]')&&q('.prep-back'));
      click('.prep-back');
      await until(()=>active()===String(episode));
      check(q('#doc-text').value===saved,'资产详情返回原文稿');
      calls=0;
      store.can=code=>code!=='asset:read'&&original.can.call(store,code);
      await route('writing',1,doc);
      check(!q('[data-open-library]')&&!q('[data-writing-library]')&&!calls,'无资产权限不取图或显示图库');
      store.can=code=>code!=='doc:write'&&original.can.call(store,code);
      await route('writing',1,doc);
      check(q('#doc-text').readOnly&&!q('[data-use-excerpt]')&&q('[data-open-library]'),'文稿只读仍可核图，无选段写入');
    } finally {
      api.docContent=original.docContent;
      api.assets=original.assets;
      store.can=original.can;
    }
  }
  if(part==='excerpt'){
    const novel=await api.docContent(sample.novel);
    const existing=await api.docContent(doc);
    const before=await api.shots(episode);
    await renderView('writing',{project:pid,episode,sub:1,param:doc});
    async function read(toggle,id,needle) {
      if(q(toggle).getAttribute('aria-expanded')!=='true') click(toggle);
      const source=q('#ref-drawer-body');
      const select=q('#ref-drawer-doc');
      await until(()=>Array.from(select.options).some(o=>o.value===String(id)));
      select.value=String(id);
      select.dispatchEvent(new Event('change'));
      await until(()=>source.value.includes(needle));
      return source;
    }
    function choose(source,text) {
      const start=source.value.indexOf(text);
      check(start>=0,'选段存在');
      source.setSelectionRange(start,start+text.length);
      source.dispatchEvent(new Event('select'));
      click('[data-use-excerpt]');
    }
    const otherDraft=(await api.documents(pid,'script')).find(d=>d.episode_id!==episode);
    await read('#doc-ref-toggle',otherDraft.id,'灯塔');
    check(!visible(q('[data-use-excerpt]')),'异集只能对照');
    const excerpt='海上潮音由远及近。';
    const source=await read('#doc-ref-toggle',sample.novel,excerpt);
    const target=q('#doc-text');
    target.setSelectionRange(0,0);
    choose(source,excerpt);
    click('#doc-save');
    await until(()=>q('#doc-dirty').textContent==='与盘上一致'&&!q('#doc-save').disabled);
    const saved=await api.docContent(doc);
    check(saved.version!==existing.version&&saved.content===excerpt+existing.content,'原稿选段写入并保存剧本');
    check((await api.docContent(sample.novel)).version===novel.version,'原稿版本保持不变');
    click('.wr-tabs [data-sub="2"]');
    await until(()=>visible(q('#shot-ref-toggle')));
    choose(await read('#shot-ref-toggle',doc,excerpt),excerpt);
    check((await api.shots(episode)).length===before.length,'预填不会提前创建镜头');
    click('#sm-save');
    await until(()=>!visible(q('#shot-modal')));
    const after=await api.shots(episode);
    const created=after.filter(row=>!before.some(old=>old.id===row.id));
    check(created.length===1&&after.length===before.length+1&&created[0].summary===excerpt
      &&!created[0].asset_ids.length&&!created[0].variant_ids.length,'保存只新增一镜，不隐式绑定资产或形态');
  }
  if(part==='map'){
    const {store}=await import('/js/store.js');
    const {moduleMap}=await import('/js/workspace/module-map.js');
    const {recent}=sample;
    await route('overview');
    check(q('[data-map-stage=video]').innerText.includes('6 / 7 镜')&&store.currentEpisodeId===episode,
      '首页跨集进度不跟着当前集缩小');
    const plan=JSON.parse(q('[data-map-step]').dataset.mapStep);
    check(plan.task?.seq===1,'推荐来自当前集工作清单');
    click('[data-map-step]');
    await until(()=>visible(q('#sw-next-task')));
    check(q('.sw-task-actions').innerText.includes('第 1 镜'),'推荐直达第一镜');
    click('#sw-back');
    await until(()=>location.hash==='#production/tasks'&&visible(q('[data-plan-filter]')));
    await route('overview');
    click('[data-map-task=artifacts]');
    await until(()=>location.hash.startsWith('#review/1'));
    check(store.currentId===pid,'产物进入本项目产物审核');
    await route('overview');
    click('[data-map-task=documents][data-current=false]');
    await until(()=>store.currentId===recent&&location.hash.startsWith('#review')&&!location.hash.startsWith('#review/1'));
    await route('overview');
    click('[data-recent="'+pid+'"]');
    await until(()=>store.currentId===pid&&visible(q('#panel-all')));
    const original={workbench:api.workbench,production:api.production,can:store.can};
    try {
      // 在真实跨项目跳转上叠加异常读模型，不发起云任务或重试。
      const data=await api.production(pid,episode,true,{projectStages:true});
      const summary=await api.workbench();
      summary.projects.forEach(row=>{row.jobs_failed=1271;row.needs_attention=Number(row.id===recent)});
      summary.projects.push({id:999999,name:'不可见项目',needs_attention:8});
      const detached=document.createElement('div');
      store.can=code=>code==='project:read';
      detached.innerHTML=moduleMap(summary,data);
      check(!detached.querySelector('[data-map-task]')&&!detached.querySelector('[data-map-step]'),
        '无审核、作业及资产读取权限不展示受限操作');
      store.can=original.can;
      api.workbench=async()=>{throw Error('待办离线')};
      await route('overview');
      check(q('.map-tasks').innerText.includes('未能读取')&&q('[data-map-stage=video]'),'待办离线仍有项目进度');
      api.workbench=async()=>summary;
      api.production=async()=>{throw Error('进度离线')};
      await route('overview');
      check(q('.map-project').innerText.includes('无法读取')&&!q('[data-map-stage]')&&visible(q('[data-map-task]')),
        '进度离线时不伪造零值');
      api.production=original.production;
      const last=q('.map-project');
      click('[data-map-filter=current]');
      click('[data-map-refresh]');
      await until(()=>last!==q('.map-project')&&q('[data-map-stage]'));
      check(q('[data-map-filter=current]').getAttribute('aria-pressed')==='true'&&!visible(q('[data-current=false]')),
        '刷新保留当前项目范围');
      click('[data-map-filter=all]');
      check(q('[data-map-task]').dataset.mapTask==='attention'&&!q('[data-map-task=failed]')&&
        !q('.map-tasks').innerText.includes('不可见项目'),'优先结果核对，排除已归档和历史失败');
      click('[data-map-task=attention]');
      await until(()=>q('#gen-status')?.value==='recovery-attention');
      check(store.currentId===recent&&q('#gen-project').value===String(recent),'结果核对携带正确项目筛选');
    } finally {
      api.workbench=original.workbench;
      api.production=original.production;
      store.can=original.can;
    }
  }
  if(part==='cover'){
    const {store}=await import('/js/store.js');
    const {gotoEntry}=await import('/js/goto.js');
    const row='#proj-rows tr[data-id="'+pid+'"]';
    const otherRow='#proj-rows tr[data-id="'+sample.recent+'"]';
    const read=api.projectCards;
    const list=api.projects;
    const can=store.can;
    try {
      // 只在隔离前端模拟长列表和分批漏项。读取真实分集状态与手选封面另行验收。
      const sampleProject=store.current;
      const extra=Array.from({length:13},(_,i)=>({...sampleProject,id:90000+i,name:'分批样例 '+i,
        cover:{path:'',revision:0},status:i===12?'archived':'active'}));
      const batches=[];
      api.projects=async()=>[sampleProject,...extra];
      api.projectCards=async ids=>{
        batches.push([...ids]);
        if(batches.length===2)throw Error('第二批中断');
        return ids.map(project_id=>({project_id,episodes:1,delivered:1,focus:'deliver',
          label:'最终交付',done:1,total:1,issues:{},recovery:null}));
      };
      store.can=code=>code==='project:read';
      await route('projects');
      await until(()=>visible(q('#pc-retry')));
      check(batches.length===2&&batches[0].length===12&&batches[1].length===1&&
        !batches.flat().includes(90012)&&!q('[data-project-cover]'),'分批限额、排除归档和只读权限');
      check(q(row+' .pc-stage').innerText.includes('已全部交付')&&
        q(row+' .pc-bar i').style.width==='100%','已交付批次不受漏项影响');
      click('#pc-retry');
      await until(()=>!visible(q('#pc-retry')));
      check(batches.length===3&&String(batches[2])===String(batches[1]),'仅重试未读批次');
      click('#proj-filters [data-status=archived]');
      await until(()=>visible(q('tr[data-id="90012"]'))&&!visible(q('#pc-filter')));
      check(!q('tr[data-id="90012"] .pc-stage'),'归档不催办');
      click('#proj-filters [data-status=active]');
      await until(()=>visible(q(row)));
    } finally {
      api.projects=list;
      api.projectCards=read;
      store.can=can;
    }
    try {
      api.projectCards=async()=>{throw Error('模拟断线')};
      await route('projects');
      await until(()=>visible(q(row+' [data-pc-retry]')));
      check(!q(row+' .pc-delivery')&&!q(row+' .pc-alert'),'读取失败不伪造零进度');
      api.projectCards=read;
      click('#pc-retry');
      await until(()=>visible(q(row+' .pc-stage')));
      click('[data-pick="'+pid+'"]');
      click('#pc-filter');
      await until(()=>!visible(q(row))&&!q('[data-pick="'+pid+'"]').checked);
      check(!visible(q('#batch-bar')),'只看异常清除隐藏勾选');
      click('#pc-filter');
      await until(()=>visible(q(row)));
      for(const path of ['shots/'+pid+'/frame-3.png','']){
        const art=q(row+' .prep-mark img');
        click(row+' [data-project-cover]');
        await until(()=>visible(q('[data-cover-path=""]')));
        click('[data-cover-path="'+path+'"]');
        click('[data-cover-save]');
        await until(()=>!art.isConnected&&q(row+' .pc-stage'));
        const expected=path||'shots/'+pid+'/frame-0.png';
        check(store.currentId===pid&&store.current.cover.pinned===!!path&&
          q(row+' .prep-mark img').src.includes(expected),'手选封面和恢复自动写入');
        await route('overview');
        check(q('[data-map-project] .prep-mark img').src.includes(expected),'模块地图同步项目封面');
        await route('projects');
        await until(()=>visible(q(row+' .pc-stage')));
      }
      for(const [selector,key] of [['.pc-stage','review'],['.pc-delivery','deliver']]){
        click(row+' '+selector);
        await until(()=>location.hash==='#production/'+key&&visible(q('#panel-'+key)));
        check(store.currentId===pid,'查看对应项目阶段');
        await route('projects');
        await until(()=>visible(q(row+' .pc-stage')));
      }
      click(otherRow+' .pc-alert');
      await until(()=>q('#gen-status')?.value==='recovery-failed');
      check(store.currentId===sample.recent&&q('#gen-project').value===String(sample.recent),'跨项目直达当前失败');
      await gotoEntry({module:'production',project_id:pid,switchProject:true,episode_id:episode});
      await until(()=>store.currentId===pid&&visible(q('[data-project-desk]')));
    } finally { api.projectCards=read; }
  }
  if(part==='archive'){
    await route('projects');
    click('[data-grid]');
    const box=q('[data-pick="'+pid+'"]');
    box.scrollIntoView({block:'nearest'});
    await next();
    let hit;
    try {
      await until(()=>{
        const b=box.getBoundingClientRect();
        hit=document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
        return hit===box;
      });
    } catch {
      throw Error('项目卡勾选被遮挡 '+[hit?.tagName,hit?.id,hit?.className,getComputedStyle(box).pointerEvents]);
    }
    box.click();
    click('[data-list]');
    check(box.checked,'项目清单保留选择');
    click('[data-batch=archive]');
    await until(()=>visible(q('[data-d-body] .prep-impact')));
    check(q('[data-d-body] .prep-impact').textContent.includes('6 镜'),'归档影响范围');
    click('[data-d-cancel]');
    check(box.checked,'取消归档保留勾选');
    box.click();
  }
  if(part==='preload'){
    const {preparePreview}=await import('/js/workspace/versions.js');
    const preview=(await api.shots(episode,{includeJobs:true})).find(s=>s.id===sid).job_summary.preview;
    const f={jobId:preview.job_id,version:preview.artifact_version,index:preview.index};
    const request=new AbortController();
    check(!preparePreview({...preview,artifact_version:''},request.signal),'旧清单自动回退');
    const reject=preparePreview(preview,request.signal);
    check(reject&&reject({...f,version:'wrong'})===null,'丢弃版本不匹配的预载');
    const abandon=preparePreview(preview,request.signal);
    request.abort();
    check(abandon(f)===null,'离开页面废弃预载');
  }
  if(part==='project'){
    // 最后再给隔离项目加一集。两个分集使用同一角色，第二集没有可用视频。
    const {store}=await import('/js/store.js');
    const e=await api.createEpisode(pid,'夜色中的堤岸');
    await api.createShot(e.id,{summary:'第二集第一镜',duration:3,prompt:'海浪',asset_ids:[aid]});
    await store.loadEpisodes(pid);
    await route('overview');
    location.hash='#production/video';
    await until(()=>visible(q('#panel-video')));
    const rows=qa('#panel-video [data-project-episode]');
    check(rows.length===2&&q('#tab-video').textContent.includes('6 / 7 镜')&&
      q('#tab-assets').textContent.includes('1 / 2 项')&&store.currentEpisodeId===episode,'全项目两集统计与共享资产');
    const desk=q('[data-project-desk]');
    click('#tab-assets');
    check(q('[data-project-desk]')===desk&&q('#panel-assets [data-stage-action]'),'切阶段不重建工作台');
    history.back();
    await until(()=>visible(q('#panel-video'))&&location.hash==='#production/video');
    click('#panel-video [data-project-episode="'+e.id+'"] [data-stage-action]');
    await until(()=>location.hash.startsWith('#generate')&&visible(q('.pt-trail button')));
    check(store.currentEpisodeId===e.id&&q('.pt-trail').innerText.includes('返回项目工作台'),'分集操作带入第二集');
    click('.pt-trail button');
    await until(()=>visible(q('#panel-video')));
    check(q('#tab-video').textContent.includes('6 / 7 镜'),'返回同一阶段不缩小统计范围');
    click('#panel-video [data-open-tasks="'+episode+'"]');
    await until(()=>location.hash==='#production/tasks'&&visible(q('[data-plan-filter]')));
    check(store.currentEpisodeId===episode&&visible(q('#ep-pick')),'仅查看待办时恢复当前集');
    location.hash='#production/unknown';
    await until(()=>visible(q('#panel-all'))&&location.hash==='#production');
    const {projectDesk}=await import('/js/workspace/production.js');
    const blank=await api.createProject({name:'空项目验证',art_style:'2d'});
    const empty=await api.production(blank.id,null,false,{projectStages:true});
    const sampleData=await api.production(pid,episode,false,{projectStages:true});
    const preview=document.createElement('div');
    const props={chip:()=>'',recovery:'',statistics:'费用标记'};
    preview.innerHTML=projectDesk(blank,empty,props);
    check(preview.querySelectorAll('[data-stage-link]').length===9&&preview.querySelector('[data-add-episode]')&&
      !preview.querySelector('[data-open-tasks]'),'未建集不出现虚构待办');
    const original=store.can;
    try {
      store.can=code=>code==='project:read';
      preview.innerHTML=projectDesk(store.current,sampleData,props);
      check(preview.querySelectorAll('[data-stage-link]').length===9&&!preview.querySelector('[data-stage-action]')&&
        !preview.querySelector('.prep-cost')&&!preview.textContent.includes('费用标记'),'可看项目进度，不展示未授权模块或费用');
    } finally { store.can=original; }
  }
  if(part==='task'){
    await route('production');
    click('#panel-all [data-open-tasks="'+episode+'"]');
    await until(()=>q('[data-plan-filter=action]')&&!q('.pt-filters').innerText.includes('正在核对'));
    click('[data-plan-filter=action]');
    const sel='[data-task-shot="'+sid+'"]';
    q(sel).closest('details').open=true;
    click(sel);
    await until(()=>visible(q('#sw-next-task')));
    check(q('.sw-task-actions').innerText.includes('第 4 镜'),'进入错误待办');
    click('#sw-back');
    await until(()=>visible(q(sel))&&!q('.pt-filters').innerText.includes('正在核对'));
    await next();
    check(q('[data-plan-filter=action]').getAttribute('aria-pressed')==='true'&&document.activeElement===q(sel),'返回本集待办恢复分组、筛选、焦点');
  }
  if(part==='batch'){
    await route('writing',2);
    click('[data-query-clear]');
    if(visible(q('#shot-batch-clear'))) click('#shot-batch-clear');
    const row=id=>'[data-pick-shot="'+id+'"]';
    click(row(sid));click(row(other));
    q('#shot-batch-asset').value=aid;
    const before=await api.shots(episode);
    click('#shot-batch-add-asset');
    await until(()=>visible(q('[data-shot-plan]')));
    check(qa('[data-shot-plan] li').length===2 && q('[data-shot-plan]').innerText.includes('跳过 · 已经绑定'),'批量跳过');
    click('[data-d-cancel]');
    check(q(row(sid)).checked&&q(row(other)).checked,'取消丢勾选');
    click('#shot-batch-add-asset');
    await until(()=>visible(q('[data-shot-plan]')));
    const old=q('#shot-batch-bar');
    click('[data-d-ok]');
    await until(()=>!old.isConnected&&q(row(sid)));
    const after=await api.shots(episode);
    check(after.find(s=>s.id===other).asset_ids.includes(aid)&&after.filter(s=>s.id!==other).every(s=>{
      const prior=before.find(a=>a.id===s.id);
      return JSON.stringify(s.asset_ids)===JSON.stringify(prior.asset_ids)&&s.revision===prior.revision;
    }),'批量只写缺少绑定的镜头');
  }
  if(part==='edit'){
    await route('writing',1,doc);
    const el=q('#doc-text');
    const value=el.value.replace('暮','暮，潮起');
    el.focus();
    setValue('#doc-text',value);
    if(q('#prep-copy').hidden)click('[data-read-diff]');
    await until(()=>visible(q('[data-read-locate]')));
    click('[data-read-locate]');
    check(el.value.slice(el.selectionStart,el.selectionEnd)==='，潮起','对照定位本次修改');
    const start=el.selectionStart;
    const leave=route('knowledge',1);
    await until(()=>visible(q('.modal [data-cancel]')));
    click('.modal [data-cancel]');
    await leave;await next();
    check(document.activeElement===el&&el.value===value&&el.selectionStart===start,'取消离开保留草稿与光标 '+[document.activeElement.id,document.activeElement.tagName,el.value===value,el.selectionStart,start]);
    const discard=route('knowledge',1);
    await until(()=>visible(q('.modal [data-discard]')));
    click('.modal [data-discard]');
    await discard;
    check(!(await api.docContent(doc)).content.includes('潮起'),'未保存改动没有落盘');
  }
  if(part==='stale'){
    const target='[data-proof-for="'+issue+'"]';
    click(target);
    await until(()=>q('[data-proof] mark'));
    const initial=await api.docContent(doc);
    await api.saveDocContent(doc,initial.content+'\n海潮渐退。',initial.version);
    let code;
    try { await api.resolveKnowledgeIssue(pid,issue,'ignore'); } catch(e){code=e.status}
    check(code===409,'旧稿写入受阻');
    click(target);
    await until(()=>q('[data-proof] [role=alert]'));
    check(q(target).closest('[data-issue-id]').querySelector('[data-issue-resolve]').disabled,'旧版证据禁用处置');
    await route('assets',2);
    await until(()=>q('[data-proof] [role=alert]'));
    check(!qa('[data-accept],[data-merge]').some(visible),'失效提取不能采用');
  }
  if(part==='upload'){
    await route('assets',0,aid);
    click('[data-ad-tab=refs]');
    await until(()=>q('[data-slot-upload]'));
    const original=await api.asset(aid);
    const el=q('[data-slot-upload]');
    const key=el.dataset.slotUpload;
    const canvas=document.createElement('canvas');
    canvas.height=1280;
    canvas.width=896;
    canvas.getContext('2d').fillRect(0,0,896,1280);
    const blob=await new Promise(resolve=>canvas.toBlob(resolve));
    const choose=async()=>{
      const picker=q('[data-slot-upload="'+key+'"]');
      const file=new DataTransfer();
      file.items.add(new File([blob],'test-slot.png',{type:'image/png'}));
      picker.files=file.files;
      picker.dispatchEvent(new Event('change',{bubbles:true}));
      await until(()=>visible(q('dialog[open] [data-act=raw]')));
      click('dialog[open] [data-act=raw]');
      await until(()=>!q('.ad-crop-dialog'));
    };
    const upload=api.uploadAssetImage;
    let rejected=false;
    try{
      api.uploadAssetImage=async()=>{rejected=true;throw Error('验收模拟上传失败')};
      await choose();
      await until(()=>rejected);
      await next();
      check(JSON.stringify((await api.asset(aid)).ref_images)===JSON.stringify(original.ref_images),'失败保留原图');
    }finally{api.uploadAssetImage=upload}
    await choose();
    await until(()=>!el.isConnected&&q('[data-ad-snap]'));
    const updated=await api.asset(aid);
    check(updated.ref_images.length===original.ref_images.length+1&&original.ref_images.every(p=>updated.ref_images.includes(p))&&
      Object.values(updated.image_purposes).includes(key),'补图用途及原图');
  }
  if(part==='artwork'){
    const {groupRequirements,assetReadiness}=await import('/js/views/asset-readiness.js');
    const {checklistText}=await import('/js/workspace/asset-tasks.js');
    const assets=await api.assets(pid,null,'all',{includeForms:true});
    const lead=assets.find(a=>a.id===aid), formId=sample.formId;
    const spec={asset_id:aid,variant_id:formId,purpose:'握剑',purpose_key:'握剑'};
    const byAsset=groupRequirements({variants:lead.library_forms,missing_purposes:[
      {...spec,seq:2},{...spec,seq:4},{...spec,seq:2},{...spec,seq:4,variant_id:null},
    ]});
    lead.missingPurposes=[...byAsset.get(aid).values()];
    lead.readiness=assetReadiness(lead);
    const txt=checklistText([lead],'测试');
    check(txt.includes('海岸暮色 · 握剑 · 第 2、4 镜')&&txt.includes('基础设定 · 握剑 · 第 4 镜')&&
      lead.readiness.requested.length===2,'多镜同用途合并且形态不串位');
    const base=lead.ref_images;
    const inspect='[data-inspect-asset="'+aid+'"]';
    const original=api.assetVariants;
    let requests=0;
    try{
      api.assetVariants=(...args)=>{requests++;return original(...args)};
      await route('assets');
      setValue('#asset-search','');
      click('#asset-batch-toggle');
      click('#asset-pick-missing');
      check(qa('[data-select-asset]:checked').length===4,'批量选出当前页待补项');
      click('[data-kind=character]');
      check(qa('[data-select-asset]:checked').length===2&&q('#asset-batch-delete-btn').disabled,'隐藏项清除且引用保护');
      click('#asset-checklist');
      const blob=await fetch(q('dialog[open] a[download]').href).then(r=>r.text());
      check(blob.includes('雨夜行装 · 未配图')&&!blob.includes('潮汐盘'),'只导出剩余选中资产');
      q('dialog[open]').close();
      click('#asset-batch-toggle');
      click('[data-kind=""]');
      click(inspect);
      await until(()=>q('[data-switch-form]'));
      check(!requests,'已有形态摘要不重复读取');
      click('[data-switch-form="'+formId+'"]');
      check(q('[data-active-form]').innerText.includes('海岸暮色'),'选择指定形态');
    }finally{api.assetVariants=original}
    const selector='[data-form="'+formId+'"][data-slot]:not([data-image])';
    const key=q(selector).dataset.slot;
    click(selector);
    await until(()=>q('[data-ad-gap-upload]'));
    const picker=q('[data-ad-gap-upload]');
    check(picker.dataset.variant===String(formId)&&picker.dataset.purpose===key&&
      picker.closest('[data-ad-form]').dataset.adForm===String(formId),'用途补图锚定命名形态');
    const canvas=document.createElement('canvas');
    canvas.height=1024;canvas.width=768;
    const image=await new Promise(r=>canvas.toBlob(r));
    const file=new DataTransfer();
    file.items.add(new File([image],'form.png',{type:'image/png'}));
    picker.files=file.files;
    picker.dispatchEvent(new Event('change',{bubbles:true}));
    await until(()=>!picker.isConnected&&q('[data-ad-snap]'));
    const updated=(await api.assets(pid,null,'all',{includeForms:true})).find(a=>a.id===aid);
    check(JSON.stringify(updated.ref_images)===JSON.stringify(base)&&
      Object.values(updated.library_forms.find(v=>v.id===formId).image_purposes).includes(key)&&
      !updated.library_forms.find(v=>v.id!==formId).ref_images.length,'形态补图不改变基础图和其他形态');
    await route('assets');
    await until(()=>visible(q(inspect)));
    if(q(inspect).getAttribute('aria-expanded')!=='true')click(inspect);
    await until(()=>q('[data-manage-form="new"]'));
    click('[data-manage-form="new"]');
    await until(()=>visible(q('dialog[open] [data-qv-name]')));
    setValue('[data-qv-name]','冬日外套');
    setValue('[data-qv-prompt]','白色外套');
    click('[data-qv-save]');
    await until(()=>!q('dialog[open]')&&q('[data-ad-panel=profile]')?.innerText.includes('冬日外套'));
    const created=(await api.assetVariants(aid)).find(v=>v.name==='冬日外套');
    check(!!created,'新建形态进入原编辑流程');
    await route('assets');
    setValue('#asset-search','冬日外套');
    if(q(inspect).getAttribute('aria-expanded')!=='true')click(inspect);
    await until(()=>q('[data-switch-form="'+created.id+'"]'));
    click('[data-switch-form="'+created.id+'"]');
    click('[data-active-form] [data-manage-form]');
    await until(()=>q('[data-ad-form="'+created.id+'"].asset-gap-focus'));
    const first=q('[data-ad-form="'+created.id+'"] [data-ad-gap-upload]');
    check(first?.dataset.variant===String(created.id)&&first.dataset.purpose==='','空形态直接上传首图');
    const uploadFirst=new DataTransfer();
    uploadFirst.items.add(new File([image],'first.png',{type:'image/png'}));
    first.files=uploadFirst.files;
    check(first.files.length===1,'上传首图需重新选择文件');
    first.dispatchEvent(new Event('change',{bubbles:true}));
    await until(()=>!first.isConnected&&q('[data-ad-form="'+created.id+'"] [data-preview]'));
    check((await api.assetVariants(aid)).find(v=>v.id===created.id).ref_images.length===1,'首图写入目标形态');
    click('[data-ad-form="'+created.id+'"] [data-preview]');
    check(q('.ig-caption')?.innerText.includes('冬日外套'),'详情页图册定位当前形态');
    click('.image-gallery [data-dismiss]');
    await route('assets');
    setValue('#asset-search','');
    const preparation=api.assetPreparation;
    try{
      api.assetPreparation=async()=>{throw Error('本集暂不可用')};
      await route('assets');
      check(q('.ac-page').innerText.includes('暂无法读取')&&!q('.ac-ok'),'用途离线不声称全部已齐');
    } finally {api.assetPreparation=preparation}
    await route('assets');
    try {
      api.assetPreparation=async()=>({
        shots:[{id:sid,seq:4,variant_ids:[formId],asset_ids:[aid]}], assets:[lead],
        variants:lead.library_forms.map(v=>({...v,asset_id:aid,image_count:v.ref_images.length})),
        missing_purposes:[{...spec,seq:4}],
      });
      click('#asset-preparation');
      await until(()=>q('[data-prepare-purpose="握剑"]'));
      click('[data-prepare-purpose="握剑"]');
      await until(()=>q('[data-ad-gap-upload]'));
      const input=q('[data-ad-gap-upload]');
      check(input.dataset.purpose==='握剑'&&input.dataset.variant===String(formId),'本场待备与资产卡定位一致');
    }finally{api.assetPreparation=preparation}
  }
  if(part==='library'){
    const original=api.assets;
    const items=await api.assets(pid);
    const prototype=items.find(a=>a.kind==='prop');
    try {
      api.assets=async()=>Array.from({length:1000},(_,i)=>({...prototype,id:2000+i,name:'道具 '+String(i).padStart(4,'0')}));
      await route('assets');
      setValue('#asset-search','');
      await until(()=>q('[data-prep-page]')&&qa('[data-inspect-asset]').length===48);
      click('#asset-batch-toggle');
      await until(()=>visible(q('#asset-batch-select-shown')));
      click('#asset-batch-select-shown');
      check(qa('[data-select-asset]:checked').length===48,'千项资产仅全选本页');
      click('[data-prep-page="2"]');
      await until(()=>q('.prep-pager').innerText.includes('2 / 21'));
      check(!qa('[data-select-asset]:checked').length && q('#asset-batch-delete-btn').disabled,'翻页清除隐藏选择');
      click('#asset-batch-select-shown');
      setValue('#asset-search','未命中资产');
      check(q('#asset-batch-delete-btn').disabled,'搜索清除隐藏选择');
      setValue('#asset-search','');
      click('#asset-batch-toggle');
    } finally {api.assets=original}
  }
  if(part==='toggle'){
    await route('overview');
    click('[data-prep-toggle]');
    await until(()=>!q('[data-prep]')&&q('[data-prep-toggle]'));
    check(!q('[data-recent]'),'切回原版');
    click('[data-prep-toggle]');
    await until(()=>q('[data-recent]'));
    await route('writing',2);
    check(!q('#prep-query').value&&!q('[data-pick-shot]:checked'),'重启试用时清除选择');
  }
  return true;
};
