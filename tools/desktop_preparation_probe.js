// Chrome 和 Safari 运行同一份 D2 检查。不发起生成、签收或付费操作。
window.prepParts = ['overview','production','projects','assets','studio','gap','shots','review','return','affixes','extraction','source','knowledge','reading','manuscript','references','storyboard','world','relations','timeline','storyIssue'];
window.probePreparation = async (sample, name, mode, classic=false) => {
  const {pid,sid,other,aid,issue,time} = sample;
  const {renderView} = await import('/js/router.js');
  const route = async (id,sub=0,param=undefined) => {
    await renderView(id,{sub,param});
    if (!classic) await until(()=>q('[data-prep]')?.dataset.prep===id);
  };
  const check = (ok,label) => { if (!ok) throw Error(label); };
  const click = selector => {
    const b=q(selector);
    check(visible(b)&&!b.disabled,'无法点击 '+selector);
    b.click();
  };
  const frame = () => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  const pick = id=>'[data-pick-shot="'+id+'"]';
  const watch = '[data-screen-shot="'+sid+'"]';
  const select = id=>'[data-proof-for="'+id+'"]';
  const status={name,mode};
  for(let t=0;t<3&&document.documentElement.dataset.theme!==mode;t++) click('.topbar [data-theme-toggle]');
  check(document.documentElement.dataset.theme===mode,'主题');
  switch(name){
    case 'overview':
      await route('overview');
      if(!classic){
        check(visible(q('[data-map-project="'+pid+'"] [data-recent]'))&&
          visible(q('.prep-recent [data-recent="'+sample.recent+'"]'))&&qa('[data-recent="'+pid+'"]').length===1,'当前及最近项目');
        check(visible(q('[data-map-step]'))&&qa('[data-map-stage]').length===4&&
          q('[data-map-stage=video]').innerText.includes('6 / 6 镜')&&visible(q('[data-map-task=artifacts]')),'首页推荐、进度与待审');
        if(innerWidth>=1250&&innerHeight>=720)check(Math.abs(q('.map-project').getBoundingClientRect().top-q('.map-tasks').getBoundingClientRect().top)<1&&
          q('.prep-recent').getBoundingClientRect().bottom<innerHeight,'桌面首屏包含最近项目');
        const list=q('.map-list');
        const foreign=list.querySelector('[data-current=false]');
        check(visible(foreign),'显示其他项目待办');
        click('[data-map-filter=current]');
        check(!visible(foreign)&&visible(q('[data-current=true]'))&&q('.map-list')===list,'原地切换当前项目');
        check(q('[data-map-count]').textContent.includes('2 组'),'按项目和类别计组');
        click('[data-map-filter=all]');
        check(visible(foreign)&&!q('[data-map-report] a'),'全部项目和按需加载');
        click('.map-more summary');
        await until(()=>q('[data-map-report] a[download]'));
        click('[data-map-stage=video]');
        await until(()=>q('[data-project-desk]'));
        check(visible(q('#panel-video'))&&location.hash==='#production/video','首页进度直达对应项目阶段');
        await route('overview');
        click('[data-map-step]');
        await until(()=>visible(q('#sw-next-task')));
        check(q('.sw-task-actions').innerText.includes('第 1 镜'),'首页推荐直达第一镜');
        click('#sw-back');
        await until(()=>location.hash==='#production/tasks'&&visible(q('[data-plan-filter]')));
        await route('overview');
      }
      break;
    case 'production':
      if(classic) await route('production');
      else {
        click('[data-recent="'+pid+'"]');
        await until(()=>q('[data-cost-open]')&&qa('[data-stage-link]').length===9);
        check(q('.prep-cost').innerText.includes('待对账'),'分列费用');
        check(!q('#pb-episode')&&!visible(q('#ep-pick'))&&!q('[data-plan-filter]')&&visible(q('#panel-all [data-open-tasks]')),'默认全项目');
        const {store}=await import('/js/store.js');
        const before=store.currentEpisodeId;
        const tabs=qa('[data-stage-link]');
        for (const tab of tabs) {
          const key=tab.dataset.stageLink;
          tab.click();
          check(tab.getAttribute('aria-selected')==='true'&&tab.tabIndex===0&&location.hash==='#production/'+key&&
            qa('[data-project-panel]:not([hidden])').length===1&&visible(q('#panel-'+key+' .project-metrics'))&&
            store.currentEpisodeId===before,'阶段留在全项目统计');
        }
        if(innerWidth>=1050){
          const top=q('#panel-deliver').getBoundingClientRect().top;
          check(Math.abs(top-q('.prep-cost').getBoundingClientRect().top)<1,'阶段统计与计费对齐');
        }
        check(q('#panel-parse').textContent.includes('候选')&&q('#panel-assets').textContent.includes('跨集只计一次'),'阶段统计口径');
        tabs.at(-1).dispatchEvent(new KeyboardEvent('keydown',{key:'Home'}));
        check(location.hash==='#production'&&visible(q('#panel-all')),'键盘返回总览');
        click('[data-cost-open]');
        check(q('#project-stats').open&&!q('#pb-production-cost'),'项目费用不误开本集');
        q('#project-stats').open=false;
        window.scrollTo(0,0);
      }
      break;
    case 'projects':
      await route('projects');
      if(!classic){
        const item='#proj-rows tr[data-id="'+pid+'"]';
        const otherRow='#proj-rows tr[data-id="'+sample.recent+'"]';
        await until(()=>q(item+' .pc-stage')&&q(otherRow+' .pc-alert'));
        click('[data-list]');
        check(!q('.prep-projects-grid')&&visible(q(item+' .pc-art'))&&visible(q(item+' .pc-delivery')),'清单');
        click('[data-grid]');
        const art=q(item+' .prep-mark img');
        await until(()=>art?.complete&&art.naturalWidth>0);
        check(!q(otherRow+' .prep-mark img')&&q(otherRow+' .prep-mark').innerText.trim()==='海','无图显示首字');
        check(q(item+' .pc-stage').innerText.includes('审核验收')&&
          q(item+' .pc-stage').innerText.includes('0 / 6 镜'),'项目卡当前制作阶段');
        check(q(item+' .pc-delivery').innerText.includes('0 / 1 集')&&
          q(item+' .pc-bar i').style.width==='0%','未签项目不算已交付');
        check(q(otherRow+' .pc-alert').innerText.includes('当前失败 1')&&!q(item+' .pc-alert'),'项目间异常隔离');
        click('#pc-filter');
        await until(()=>!visible(q(item))&&visible(q(otherRow)));
        click('#pc-filter');
        await until(()=>visible(q(item)));
        click(item+' [data-project-cover]');
        await until(()=>visible(q('#pc-cover [data-cover-path]')));
        check(qa('#pc-cover [data-cover-path]').length===7,'自动和六张项目帧');
        click('[data-cover-cancel]');
        await frame();
        check(q('.prep-projects-grid'),'项目墙');
        const card=q('#proj-rows tr');
        check(card.scrollHeight<=card.clientHeight+2&&visible(card.querySelector('[data-pick]')),'项目卡文字越界');
      }
      break;
    case 'assets':
      await route('assets');
      if(!classic){
        setValue('#asset-search','');
        check(q('.is-prop')?.closest('.ac-item').innerText.includes('基础图 0/3'),'道具可选用途不计入三张基础图');
        click('[data-kind=scene]');
        check(qa('.ac-item').length===1&&q('.ac-item .is-scene'),'切场景仅筛当前范围');
        click('[data-kind=""]');
        setValue('#asset-search','雨夜行装');
        check(qa('.ac-item').length===1&&q('.ac-item').innerText.includes('2 个形态'),'形态搜索');
        setValue('#asset-search','岑听澜');
        click('[data-view-mode=list]');
        const button='[data-inspect-asset="'+aid+'"]';
        await until(()=>visible(q('.asset-list '+button)));
        click('[data-view-mode=grid]');
        await until(()=>visible(q('.asset-grid '+button)));
        check(q('#asset-search').value==='岑听澜','搜索保留');
        if(q(button).getAttribute('aria-expanded')!=='true')click(button);
        await until(()=>q('[data-slot][data-image]')&&q('.prep-affected'));
        check(q('[data-asset-pane]').innerText.includes('海岸暮色'),'形态');
        check(qa('.asset-foot').every(el=>el.scrollWidth<=el.clientWidth+2&&el.querySelector('.t-dim').offsetHeight<55),'资产卡按钮挤压统计');
        check(q('.ac-extra [data-image]')?.innerText.includes('腰间潮汐盘'),'保留槽位外的补充图');
        click('.ac-extra [data-image]');
        await until(()=>q('.image-gallery [data-picture] img')?.naturalWidth>0);
        check(q('.ig-caption').innerText.includes('2 / 3'),'补充图在完整图册中的位置');
        q('.image-gallery').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}));
        check(q('.ig-caption').innerText.includes('海岸暮色'),'键盘跨形态浏览');
        click('.image-gallery [data-compare]');
        await until(()=>qa('.image-gallery figure img').filter(im=>im.naturalWidth>0).length===2);
        click('.image-gallery [data-dismiss]');
        click('[data-switch-form="'+sample.formId+'"]');
        check(!q('.ac-extra')&&q('[data-slot][data-image]')?.dataset.form===String(sample.formId),'换装图与基础参考隔离');
        click('[data-switch-form="0"]');
        q('.prep-affected').open=true;
        check(q('.prep-affected').innerText.includes('第 4 镜'),'替换影响');
      }
      break;
    case 'studio':
      click('[data-studio="'+aid+'"]');
      await until(()=>q('[data-studio-refs]'));
      click('[data-studio-refs] summary');
      await until(()=>q('[data-studio-refs] [data-image]')&&q('.prep-affected'));
      check(q('[data-studio-refs]').innerText.includes('海岸暮色'),'创作形态对照');
      break;
    case 'gap':
      click('[data-studio-refs] [data-form="0"][data-slot]:not([data-image])');
      await until(()=>q('[data-ad-snap]'));
      check(q('.prep-affected'),'详情显示替换范围');
      break;
    case 'shots':
      await route('writing',2);
      if(!classic){
        click('[data-query-clear]');
        click('[data-shot-view=grid]');
        await until(()=>q('[data-shot-list=grid]'));
        if(q(pick(sid)).checked) click('#shot-batch-clear');
        click(pick(sid));
        click(pick(other));
        click('[data-shot-view=table]');
        await until(()=>q('[data-shot-list=table]')&&q(pick(sid)));
        check(q(pick(sid)).checked&&q(pick(other)).checked,'切表格保留勾选');
        setValue('#prep-query','回眸');
        check(q('#shot-batch-count').textContent.includes('已选 1 镜')&&!q(pick(other)).checked,'隐藏分镜退出批量范围');
        click('[data-shot-view=grid]');
        await until(()=>q('[data-shot-list=grid]'));
        check(q(pick(sid)).checked,'切网格保留勾选');
      }
      break;
    case 'review': {
      click(watch);
      await until(()=>q('[data-workspace=shot] video')?.readyState>=2&&!q('.ws [data-play]').disabled);
      const video=q('.ws video');
      video.currentTime=time;
      await until(()=>!video.seeking&&video.readyState>=2&&Math.abs(video.currentTime-time)<1/24);
      click('[data-review]');
      await until(()=>q('[data-workspace=review] video')?.readyState>=2&&!q('.ws video').seeking);
      check(video===q('.ws video')&&Math.abs(video.currentTime-time)<1/24,'第 4 镜审核定位');
      status.time=video.currentTime;
      break;
    }
    case 'return':
      click('[data-board]');
      await until(()=>visible(q('[data-query]')));
      check(q('[data-query]').value==='回眸','分镜墙保留查询');
      click('[data-exit]');
      await until(()=>visible(q(watch)));
      await frame();
      check(q('#prep-query').value==='回眸'&&q(pick(sid)).checked&&document.activeElement===q(watch),'返回原筛选、勾选和焦点');
      break;
    case 'affixes':
      await route('knowledge',0);
      if(!classic){
        click('[data-cat]:not([data-cat=""])');
        check(q('[data-cat]:not([data-cat=""])').getAttribute('aria-pressed')==='true','分类');
      }
      break;
    case 'extraction':
      await route('assets',2);
      if(!classic){
        await until(()=>q('[data-proof] mark'));
        check(q('[data-proof] mark').textContent==='岑听澜忽然回眸','抽取原文引文');
      }
      break;
    case 'source': {
      click('[data-proof-link=source]');
      await until(()=>q('#doc-text')&&q('.prep-back'));
      await frame();
      const ta=q('#doc-text');
      check(ta.value.slice(ta.selectionStart,ta.selectionEnd)==='岑听澜忽然回眸','跨 Unicode 字符定位');
      click('.prep-back');
      await until(()=>q('[data-proof] mark')&&q('[data-item]'));
      break;
    }
    case 'world': {
      await route('knowledge',2);
      check(q('.st-detail h2')?.innerText==='潮汐盘的规则'&&
        visible(q('[data-st-entry="'+sample.relation+'"]'))&&visible(q('[data-st-entry="'+sample.event+'"]')),'世界观关联角色与事件');
      const lib='[data-st-gallery] ';
      click(lib+'[data-lib-asset="'+aid+'"]');
      click(lib+'[data-lib-form="'+sample.formId+'"]');
      await until(()=>q(lib+'[data-lib-image] img')?.naturalWidth>0);
      check(qa(lib+'[data-lib-image]').length===1,'设定查看指定形态');
      click(lib+'[data-lib-back]');
      break;
    }
    case 'relations': {
      if (!q('[data-story=world]')) await route('knowledge',2);
      click('[data-st-entry="'+sample.relation+'"]');
      await until(()=>q('[data-story=relation]'));
      check(qa('.st-pair b').map(b=>b.innerText).join('/')==='守潮人/岑听澜','关系方向保持作者选择');
      click('[data-st-mode=pairs]');
      check(q('.st-detail h2').innerText==='同框线索'&&!!q('[data-st-create]')&&!q('[data-st-delete]'),'同框不自动登记');
      click('[data-st-mode=entries]');
      break;
    }
    case 'timeline': {
      await route('knowledge',4);
      click('[data-st-mode=entries]');
      check(q('[data-st-key]')?.dataset.stKey===String(sample.flashback),'倒叙按剧情顺序优先展示');
      click('[data-st-mode=shots]');
      check(q('[data-st-key] small').innerText.includes('第 1 镜'),'分镜顺序独立于剧情时间');
      click('[data-st-mode=entries]');
      click('[data-st-key="'+sample.event+'"]');
      check(q('[data-st-shot]')?.dataset.stShot===String(sid)&&q('[data-st-doc]')?.dataset.stDoc===String(sample.doc),'事件关联正确稿件和镜头');
      click('[data-st-doc]');
      await until(()=>q('#doc-text')?.value.includes('传令官')&&visible(q('.prep-back')));
      click('.prep-back');
      await until(()=>q('.st-detail h2')?.innerText==='潮汐盘停转');
      check(q('[data-st-key][aria-pressed=true]').dataset.stKey===String(sample.event),'回到选中事件');
      break;
    }
    case 'storyIssue': {
      click('[data-st-issue="'+issue+'"]');
      await until(()=>q('[data-proof] mark')?.textContent.includes('传令官'));
      check(visible(q('.st-flags [data-st-entry="'+sample.event+'"]'))&&
        visible(q('[data-proof] [data-st-entry="'+sample.event+'"]'))&&visible(q('[data-proof] [data-lib-asset="'+aid+'"]')),'剧情疑点和扫描证据双向关联');
      click('[data-proof] [data-st-entry="'+sample.event+'"]');
      await until(()=>q('.st-detail h2')?.innerText==='潮汐盘停转');
      click('[data-st-issue="'+issue+'"]');
      await until(()=>q('[data-proof] mark')?.textContent.includes('传令官'));
      break;
    }
    case 'knowledge':
      await route('knowledge',1);
      if(!classic){
        click(select(issue));
        await until(()=>q('[data-proof] mark')?.textContent.includes('传令官'));
      }
      break;
    case 'manuscript': {
      await route('writing',0,sample.novel);
      if (q('[data-read-mode]')?.getAttribute('aria-pressed')==='true') click('[data-read-mode]');
      check(q('#doc-text').value.includes('潮音')&&q('.wr-tabs [aria-current]').dataset.sub==='0','同集原文');
      setValue('[data-manuscript-search]','不存在的标题');
      check(!visible(q('.doc-tree-row')),'筛选目录不影响当前正文');
      setValue('[data-manuscript-search]','');
      const novel=q('#doc-text');
      novel.focus();
      novel.setSelectionRange(2,7);
      novel.dispatchEvent(new Event('select'));
      click('.wr-tabs [data-sub="1"]');
      await until(()=>q('#doc-text')!==novel&&q('#doc-text')?.value.includes('传令官'));
      if(q('#doc-ref-toggle').getAttribute('aria-expanded')!=='true') click('#doc-ref-toggle');
      await until(()=>q('#ref-drawer-body')?.value.includes('潮音'));
      check(q('#ref-drawer-doc').value===String(sample.novel)&&q('#ref-drawer-body').readOnly,'剧本优先对照同集原稿');
      click('[data-open-manuscript]');
      await until(()=>q('.wr-tabs [aria-current]')?.dataset.sub==='0');
      await frame();
      check(q('#doc-text').selectionStart===2&&q('#doc-text').selectionEnd===7,'切稿按版本恢复阅读位置');
      click('.wr-tabs [data-sub="1"]');
      await until(()=>q('#ref-drawer-body')?.value.includes('潮音'));
      break;
    }
    case 'references': {
      await route('writing',1,sample.doc);
      const ta=q('#doc-text');
      if(q('[data-open-library]').getAttribute('aria-expanded')!=='true')click('[data-open-library]');
      const lib='[data-writing-library] ';
      await until(()=>visible(q(lib+'[data-lib-asset="'+aid+'"]')));
      click(lib+'[data-lib-filter=related]');
      check(q(lib+'[data-lib-asset="'+aid+'"]')&&q(lib+'[data-lib-asset] small').innerText.includes('本文命中'),'只看正文命中');
      setValue(lib+'input','海岸暮色');
      check(qa(lib+'[data-lib-asset]').length===1,'形态名称可检索');
      click(lib+'[data-lib-asset="'+aid+'"]');
      check(q(lib+'[data-lib-form][aria-pressed=true]').dataset.libForm===String(sample.formId),'按形态打开正确参考图');
      click(lib+'[data-lib-image]');
      await until(()=>q('.image-gallery [data-picture] img')?.naturalWidth>0);
      check(q('.image-gallery [data-picture] img').src.includes('frame-1.png'),'换装图原图定位');
      click('.image-gallery [data-compare]');
      await until(()=>qa('.image-gallery figure img').filter(im=>im.naturalWidth>0).length===2);
      click('.image-gallery [data-dismiss]');
      await until(()=>!q('.image-gallery'));
      click(lib+'[data-lib-form]:not([data-lib-form="0"]):not([data-lib-form="'+sample.formId+'"])');
      check(!q(lib+'[data-lib-image]')&&q(lib+'[role=status]').innerText.includes('没有参考图'),'空形态不借用其他图');
      click(lib+'[data-lib-form="0"]');
      check(qa(lib+'[data-lib-image]').length===2&&q('#doc-text')===ta,'基础与补充图原地查看');
      await until(()=>q(lib+'[data-lib-image] img')?.naturalWidth>0);
      break;
    }
    case 'storyboard': {
      await route('writing',2);
      click('[data-query-clear]');
      const edit='[data-edit-shot="'+sid+'"]';
      await until(()=>visible(q(edit)));
      click('[data-sid="'+sid+'"] [data-ref-asset="'+aid+'"]');
      await until(()=>visible(q('[data-writing-library] [data-lib-image]')));
      check(q('[data-writing-library] [data-lib-form][aria-pressed=true]').dataset.libForm==='0','第 4 镜直接核对基础图');
      click('#ref-drawer-close');
      click(edit);
      click('.wr-shot-library summary');
      const lib='[data-shot-library] ';
      await until(()=>visible(q(lib+'[data-lib-asset]')));
      check(qa(lib+'[data-lib-asset]').length===1&&q(lib+'[data-lib-asset]').dataset.libAsset===String(aid),'第 4 镜只看本镜引用');
      const prompt=q('#sm-prompt').value;
      click(lib+'[data-lib-asset]');
      click(lib+'[data-lib-form="'+sample.formId+'"]');
      click(lib+'[data-lib-image]');
      await until(()=>q('.image-gallery [data-picture] img')?.naturalWidth>0);
      click('.image-gallery [data-dismiss]');
      await until(()=>!q('.image-gallery'));
      check(visible(q('#shot-modal'))&&q('#sm-prompt').value===prompt&&qa('#sm-assets [data-unpick]').length===1,'看图不改引用或提示词');
      click('#sm-cancel');
      if(q('#shot-ref-toggle').getAttribute('aria-expanded')!=='true')click('#shot-ref-toggle');
      const ref=q('#ref-drawer-body');
      await until(()=>ref.value.includes('传令官'));
      const line='岑听澜忽然回眸';
      const pos=ref.value.indexOf(line);
      ref.setSelectionRange(pos,pos+line.length);
      ref.dispatchEvent(new Event('select'));
      click('[data-use-excerpt]');
      check(visible(q('#shot-modal'))&&q('#sm-summary').value===line&&!q('#sm-prompt').value,'选段仅预填新镜头内容');
      click('#sm-cancel');
      check(q('#ref-drawer-doc').value===String(sample.doc)&&visible(q('#shot-work-wrap .shot-list-panel')),'同屏对照本集剧本');
      break;
    }
    case 'reading': {
      click('[data-proof-link=source]');
      await until(()=>q('#doc-text')&&q('.prep-back'));
      await frame();
      const ta=q('#doc-text');
      check(ta.value.slice(ta.selectionStart,ta.selectionEnd).includes('传令官'),'矛盾定位原文');
      if(q('[data-read-mode]').getAttribute('aria-pressed')!=='true')click('[data-read-mode]');
      check(!visible(q('#doc-split .tree'))&&ta.getBoundingClientRect().top<innerHeight/2,'专注写作首屏有正文');
      click('[data-read-diff]');
      check(!q('#prep-copy').hidden,'对照');
      break;
    }
  }
  await frame();
  const m=window.readPrepView();
  check(!m.errors.length&&m.spill<=2,'布局或脚本异常 '+JSON.stringify(m.errors)+' '+m.spill);
  if(m.under12)status.labels=qa('#view-root :is(h1,h2,h3,.page-title,.card-title,th,td,p,label,button,.hint,small)').filter(el=>visible(el)&&el.innerText.trim()&&parseFloat(getComputedStyle(el).fontSize)<12).map(el=>el.tagName+'.'+el.className).slice(0,8);
  return {...status,spill:m.spill,small:m.under12};
};
