// Chrome 和 Safari 运行同一份 D2 检查。不发起生成、签收或付费操作。
window.prepParts = ['overview','production','projects','assets','studio','gap','shots','review','return','affixes','extraction','source','knowledge','reading','manuscript','references','storyboard','world','relations','timeline','storyIssue','queue','compare','compose','gallery','pipeline','branches','budget','voices','mix','score','effects','sync','screen','linked','monitor','cues','handback'];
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
    case 'assembly': {
      await route('composition',0,null);
      await until(()=>q('[data-film] video')?.readyState>=1 && !q('[data-film]').inert);
      click('[data-lenses] [data-shot="'+sid+'"]');
      await until(()=>q('[data-monitor] video')?.readyState>=2 && q('[data-inspector]').innerText.includes('第 4 镜'));
      check(!q('[name=first]').disabled && !q('[name=first]').matches(':disabled') &&
        !q('[name=transition]').matches(':disabled') && !!q('[data-write=cut]'),'已签镜头必须可调整剪点和转场');
      check(qa('[data-film] .film-track').length===6 && qa('[data-lenses] button').length===6,'工作版六镜与多轨');
      check(q('[data-lenses] [aria-pressed=true]').dataset.shot===String(sid),'第 4 镜绑定');
      status.start=q('[data-readout]').textContent;
      const v=q('[data-monitor] video');
      v.currentTime=1.958;
      await until(()=>v.readyState>=2 && !v.seeking && Math.abs(v.currentTime-1.958)<.075);
      status.at=v.currentTime;
      break;
    }
    case 'levels': {
      click('[data-sound="'+sample.sounds.a+'"]');
      await until(()=>q('[name=gain]')&&q('[data-monitor] video')?.readyState>=1);
      check(q('[name=enabled]').checked && Number(q('[name=gain]').value)===-2,'独立混音读数');
      click('[data-listen]');
      await until(()=>visible(q('[data-original]')));
      check(q('[data-monitor] video').muted,'同步试听不可混入源片');
      click('[data-original]');
      check(!q('[data-monitor] video').muted,'恢复源片');
      break;
    }
    case 'subtitles': {
      click('[data-panel=titles]');
      await until(()=>visible(q('[data-add]')));
      click('[data-add]');
      setValue('[name=text]','等一下，潮水的方向变了。');
      check(q('[data-sub-preview]').textContent.includes('潮水'),'预览校时');
      check(qa('[data-cue]').length===1,'字幕轨定位');
      click('[data-revert]');
      check(!q('[data-cue]'),'撤销字幕草稿');
      break;
    }
    case 'estimate': {
      click('.film-desk .page-head [data-new-comp]');
      await until(()=>q('[data-film-plan] [data-render-mode=incremental]'));
      check(q('[data-film-plan]').innerText.includes('6 镜'),'复用六镜');
      click('[data-force-full]');
      await until(()=>q('[data-film-plan] [data-render-mode=full]'));
      check(q('[data-film-plan]').innerText.includes('整片重算'),'可强制全量');
      click('[data-force-full]');
      await until(()=>q('[data-film-plan] [data-render-mode=incremental]'));
      q('[data-film-plan]').scrollIntoView({block:'center'});
      break;
    }
    case 'receipt': {
      click('[data-cp-cancel]');
      setValue('[data-film-version]',String(sample.version));
      q('[data-film-version]').dispatchEvent(new Event('change',{bubbles:true}));
      await until(()=>q('.cp-video')?.readyState>=1 && q('[data-render-shot]'));
      check(q('.cp-video').preload==='auto' && q('.cp-video').playsInline,'成片允许行内预载');
      check(q('[data-render-shot]').dataset.renderShot==='4'&&qa('[data-render-shot]').length===1,'回执只有第四镜重算');
      check(q('[data-quality-open]')&&q('[data-export-composition]')&&q('[data-review-composition]'),'质检、导出、审核同版');
      click('[data-render-shot]');
      await until(()=>q('.cp-video').readyState>=2 && Math.abs(q('.cp-video').currentTime-6.709)<.075 && !q('.cp-video').seeking);
      status.at=q('.cp-video').currentTime;
      break;
    }
    case 'signoff': {
      click('[data-review-composition]');
      await until(()=>q('[data-return-composition]'));
      check(Number(q('[data-return-composition]').dataset.returnComposition)===sample.version,'整条签字回到指定版本');
      click('[data-return-composition]');
      await until(()=>q('.cp-video')?.readyState>=1);
      check(Number(q('[data-composition-id]').dataset.compositionId)===sample.version,'审核返回成片');
      break;
    }
    case 'deliver': {
      click('[data-project-delivery]');
      await until(()=>visible(q('#panel-deliver')));
      check(q('#tab-deliver').getAttribute('aria-selected')==='true' && location.hash==='#production/deliver','按项目打开最终交付');
      break;
    }
    case 'screen': {
      await route('review',1,sample.review.primary);
      await until(()=>q('[data-issue-screen] video')?.readyState>=1 && qa('[data-rv-cue]').length===2);
      click('[data-rv-filter="2"]');
      check(qa('.rv-job:not([hidden])').length===1 && q('.rv-job[data-current]')?.innerText.includes('第 4 镜'),'第 4 镜待解决队列');
      click('[data-rv-filter="0"]');
      const options=[...q('[data-rv-compare]').options];
      check(options.length===2 && options[1].value===sample.review.secondary+'.0','不能对照其他镜头');
      setValue('[data-rv-seek]',1958);
      await until(()=>!q('[data-issue-screen] video').seeking);
      break;
    }
    case 'linked': {
      const a=q('[data-issue-screen] video');
      const picker=q('[data-rv-compare]');
      picker.value=sample.review.secondary+'.0';
      picker.dispatchEvent(new Event('change',{bubbles:true}));
      await until(()=>q('[data-rv-other] video')?.readyState>=1);
      const b=q('[data-rv-other] video');
      setValue('[data-rv-seek]',1350);
      await until(()=>!a.seeking && !b.seeking && Math.abs(b.currentTime-1.35)<.04);
      click('[data-rv-hear=b]');
      check(a.muted && !b.muted,'只听 B 时 A 必须静音');
      click('[data-rv-note=sync]');
      check(!q('.ri-editor form')&&q('[data-rv-message]').textContent.includes('A 原声'),'避免错记到 A');
      click('[data-rv-hear=a]');
      check(!a.muted && b.muted && a.src.includes('/jobs/'+sample.review.primary+'/'),'切回 A 版本');
      check(!q('[data-rv-message]').textContent && !q('.ri-message').textContent,'切回 A 清除声音来源提醒');
      status.offsetMs=Math.abs(a.currentTime-b.currentTime)*1000;
      check(status.offsetMs<42,'两版定位差小于一帧');
      q('.rv-head').scrollIntoView({block:'start'});
      break;
    }
    case 'monitor': {
      click('[data-rv-close]');
      setValue('[data-rv-seek]',0);
      click('[data-rv-mix]');
      try { await until(()=>q('[data-rv-other] audio')?.readyState>=1); }
      catch(e) {
        const track=q('[data-rv-other] audio');
        throw Error([e,document.visibilityState,q('[data-rv-message]')?.textContent,
          track?.readyState,track?.networkState,track?.error?.code].join(' · '));
      }
      const a=q('[data-issue-screen] video'), b=q('[data-rv-other] audio');
      setValue('[data-rv-seek]',520);
      await until(()=>!a.seeking&&!b.seeking && Math.abs(b.currentTime-.52)<.04);
      check(a.muted && !b.muted && b.src.startsWith('blob:'),'核对独立工作混音');
      status.offsetMs=Math.abs(a.currentTime-b.currentTime)*1000;
      click('[data-rv-note=sync]');
      check(q('.ri-layer').hidden && q('.ri-editor').textContent.includes('工作混音') && q('.rv-check').inert,'混音批注不需要坐标，编辑期间禁止误签');
      break;
    }
    case 'cues': {
      click('[data-ri-cancel]');
      click('[data-rv-close]');
      const v=q('[data-issue-screen] video');
      click('[data-rv-cue="'+sample.review.cue+'"]');
      await until(()=>!v.seeking&&Math.abs(v.currentTime-.42)<.04);
      check(q('.ri-pin').hidden&&!v.muted&&q('.ri-selected').dataset.riId==sample.review.cue,'声音问题按时间定位，不显示画面图钉');
      click('[data-rv-cue="'+sample.review.pin+'"]');
      await until(()=>!v.seeking&&!q('.ri-pin').hidden);
      check(Math.abs(v.currentTime-1.97)<.04&&q('.ri-selected').dataset.riId==sample.review.pin,'画面标记回到原帧');
      break;
    }
    case 'handback': {
      click('[data-ri-id="'+sample.review.cue+'"] [data-ri-work]');
      await until(()=>visible(q('.iw-dialog [data-iw-dispatch]')));
      check(q('.iw-dialog [data-iw-shot]:checked')?.dataset.iwShot==sid&&q('.iw-dialog').innerText.includes('音画同步'),'派发定位原镜和问题类型');
      click('.iw-dialog [data-iw-close]');
      click('[data-rv-audio]');
      await until(()=>visible(q('[data-scope]')));
      check(q('[data-scope]').textContent.includes('第 4 镜'),'审片交还同一镜配音');
      const at=Number(q('#au-start').value);
      check(!q('[data-review-cursor]').hidden && Math.abs(at-(161/24+1.97))<.075,'单镜批注换算到本集声音时间线');
      status.at=at;
      click('[data-return-review]');
      await until(()=>q('[data-issue-screen] video')?.readyState>=1 && Math.abs(q('[data-issue-screen] video').currentTime-1.97)<.04);
      check(q('[data-issue-screen] video').src.includes('/jobs/'+sample.review.primary+'/'),'还原审片原文件和时间');
      break;
    }
    case 'voices': {
      if(visible(q('#pl-modal')))click('[data-pl-cancel]');
      await route('audio',0,sid);
      const {a,b}=sample.sound;
      check(visible(q('[data-voice="'+aid+'"]'))&&q('.au-bound')?.textContent.includes('清亮女声'),'本镜绑定的角色声线');
      check(q('[data-scope]').textContent.includes('第 4 镜') && q('[data-fill]'),'本镜台词定位');
      check(q('[data-lane=dialogue] [data-level="'+a+'"]')&&!q('[data-lane=dialogue] [data-level="'+b+'"]')&&
        q('[data-record="'+b+'"]')?.innerText.includes('备选'),'第 4 镜只混入选用的 A 版，保留 B 版试听');
      click('[data-fill]');
      check(q('#audio-speaker').value==='岑听澜' && q('#audio-text').value==='等一下，潮水的方向变了。','填入本镜台词');
      q('#audio-speaker').value=q('#audio-text').value='';
      const player=q('[data-listener]');
      player.muted=true;
      click('[data-hear="0"]');
      await until(()=>player.readyState>=1);
      check(player.currentSrc.endsWith((await (await import('/js/api.js')).api.audioClips(pid)).find(c=>c.id===a).path),'A 原件');
      player.pause();player.currentTime=0.75;
      await until(()=>!player.seeking);
      click('[data-hear="1"]');
      await until(()=>player.readyState>=1 && player.currentTime>=.70);
      player.pause();
      check(q('[data-listener-label]').innerText.includes('#'+b+' ·') && player.duration>2.5,'B 同位置试听');
      status.secondDuration=player.duration;
      break;
    }
    case 'mix': {
      click('[data-mix-listen]');
      await until(()=>q('[data-listener]').src.startsWith('blob:') && q('[data-listener]').readyState>=1);
      q('[data-listener]').pause();
      status.mixSeconds=q('[data-listener]').duration;
      check(status.mixSeconds>1 && status.mixSeconds<=12.01,'本镜起点混音可读且有时限');
      click('[data-lane=sfx] [data-level="'+sample.sound.chime+'"]');
      check(q('.au-modal [name=enabled]').checked && q('.au-modal').innerText.includes('第 3 镜起点'),'音效锚点');
      break;
    }
    case 'score': {
      click('.au-modal [data-dismiss]');
      await route('audio',1);
      check(q('#audio-kind').value==='music'&&q('[data-record="'+sample.sound.bed+'"]').innerText.includes('潮声渐起'),'配乐登记与整集音轨');
      break;
    }
    case 'effects': {
      await route('audio',3);
      check(q('#audio-kind').value==='sfx'&&qa('[data-lane=sfx] [data-level]').length===2,'两条动作音效分镜摆位');
      break;
    }
    case 'sync': {
      await route('audio',2,sid);
      check(visible(q('[data-audio-lipsync="'+sample.sound.a+'"]'))&&!q('[data-audio-lipsync="'+sample.sound.b+'"]'),'仅已采用台词可提交音画合成');
      break;
    }
    case 'pipeline': {
      if(visible(q('#job-modal'))) { click('#jm-cancel'); await frame(); }
      await route('pipeline');
      await until(()=>q('[data-current-detail] [data-retry-node]'));
      check(q('[data-open-run][aria-pressed=true]').dataset.openRun===String(sample.failedRun)
        && q('[data-current-detail] [data-retry-node]').dataset.retryNode===String(sample.brokenNode)
        && q('[data-current-node]').dataset.currentNode==='check_shots','失败定位运行和节点');
      check(q('[data-current-detail]').innerText.includes('04')&&!q('[data-pause]'),'已收尾失败仅重试原节点');
      click('[data-run-filter=live]');
      check(visible(q('[data-flow-empty]'))&&!visible(q('[data-open-run]')),'已收尾不占活动运行');
      click('[data-run-filter=all]');
      click('[data-graph-key=check_assets]');
      check(!q('[data-current-detail] [data-retry-node]'),'前置未完不能重试下游');
      click('[data-graph-key=check_shots]');
      check(visible(q('[data-current-detail] [data-retry-node]')),'回到失败节点');
      break;
    }
    case 'branches': {
      await route('pipeline',1);
      const standard='[data-flow-template="'+sample.standard+'"]';
      if(q(standard).getAttribute('aria-pressed')!=='true')click(standard);
      await until(()=>visible(q('[data-new-run="'+sample.standard+'"]')));
      click('[data-new-run="'+sample.standard+'"]');
      const ready=()=>q('[data-pl-ok]')&&!q('[data-pl-ok]').disabled;
      await until(ready);
      check(q('#pl-ep').value===String(sample.episode)&&!q('[data-include]'),'指定本集，整线不允许漏镜');
      click('[data-sequence=proof]');
      await until(ready);
      click('[data-target-shot="'+sid+'"]');
      const lens=q('#pl-modal .dep-lens');
      check(q('#pl-modal [data-current-node]').dataset.currentNode==='keyframe#s'+sid
         &&lens.querySelector('[data-graph-key="review_shot#s'+other+'"]')
         &&lens.querySelectorAll('[data-graph-key^="review_shot#s"]').length===1,
         '第 4 镜必须等待第 1 镜审核，不能误连第 3 镜');
      click('[data-target-shot="'+other+'"]');
      check(q('[data-wait-for="'+sid+'"]').disabled,'反向连接禁用');
      click('[data-target-shot="'+sid+'"]');
      check(q('[data-budget-cost]').textContent.includes('13 次作业'),'6 镜的图、视频和整集合成归集');
      break;
    }
    case 'budget': {
      const ready=()=>!q('[data-pl-ok]').disabled;
      for(const [key,seconds] of [['keyframe',60],['shot_video',530],['compose',60]]){
        setValue('[data-unit="'+key+'"]',String(seconds));
      }
      setValue('[data-rate]','1.58');
      check(!ready(),'编辑预算立即撤销旧预演');
      await until(ready);
      check(q('[data-budget-cost]').innerText.includes('1.58')&&!q('[data-budget-cost]').innerText.includes('待估'),'累计 1 小时机时试算');
      check(q('[data-pl-ok]').getBoundingClientRect().bottom<=innerHeight && q('#pl-modal .modal-box').scrollWidth<=q('#pl-modal .modal-box').clientWidth+2,'提交按钮可见');
      status.total=q('[data-budget-cost]').textContent;
      break;
    }
    case 'queue': {
      await route('generate');
      click('[data-queue-scope="succeeded"]');
      const row='tr[data-job="'+sample.job+'"]';
      await until(()=>visible(q(row+' [data-inspect-job]')));
      check(q(row).innerText.includes('第 4 镜')&&!q(row).innerText.includes('第 1 镜'),'队列定位第 4 镜并排除第 1 镜');
      click(row+' [data-inspect-job]');
      await until(()=>q('[data-job-inspector] video')?.src.includes('/jobs/'+sample.job+'/'));
      check(visible(q('[data-gd-pin]'))&&q('#gen-status').value==='succeeded','成功筛选与预览');
      break;
    }
    case 'compare': {
      click('[data-gd-pin]');
      click('[data-inspect-job="'+sample.other_job+'"]');
      await until(()=>visible(q('[data-gd-compare]')));
      click('[data-gd-compare]');
      const clips=qa('.ac-pair video');
      check(clips.length===2&&[sample.job,sample.other_job].every((id,i)=>clips[i].src.includes('/jobs/'+id+'/')),'对比顺序 A/B 与产物归属');
      await until(()=>visible(q('.ac-tools input')));
      setValue('.ac-tools input','0.1');
      await until(()=>clips.every(c=>c.readyState>=2&&!c.seeking));
      check(clips.every(c=>Math.abs(c.currentTime-0.1)<0.04)&&q('.artifact-compare table').innerText.includes('提示词'),'同时间点与提示词差异');
      break;
    }
    case 'compose': {
      click('.artifact-compare .modal-foot button');
      await frame();
      click('#gen-new');
      await until(()=>visible(q('[data-gp-check="'+sid+'"]')));
      await until(()=>visible(q('[data-gp-model]')));
      click('[data-gp-model]');
      click('[data-gp-check="'+other+'"]');
      setValue('#jm-prompt','海岸远景 · 推进');
      click('[data-gp-check="'+sid+'"]');
      check(q('#jm-prompt').value.includes('岑听澜')&&q('#jm-submit').innerText.includes('2 镜'),'逐镜提示词与任务数量');
      click('[data-gp-edit="'+other+'"]');
      check(q('#jm-prompt').value==='海岸远景 · 推进','保留独立修改');
      click('[data-gp-edit="'+sid+'"]');
      check(q('#gp-cost').innerText.includes('2 项')&&q('#jm-mode').value==='local','按所选路线汇总整组成本');
      check(q('#jm-submit').getBoundingClientRect().bottom<=innerHeight&&visible(q('#gp-cost')),'费用与提交同屏');
      break;
    }
    case 'gallery': {
      click('[data-gp-tool="refs"]');
      const lib='#gp-gallery ';
      await until(()=>visible(q(lib+'[data-lib-asset="'+aid+'"]')));
      click(lib+'[data-lib-asset="'+aid+'"]');
      click(lib+'[data-lib-form="'+sample.formId+'"]');
      const img=q(lib+'[data-lib-image] img');
      await until(()=>img?.complete&&img.naturalWidth);
      check(img.src.includes('frame-1.png')&&!img.src.includes('frame-3.png'),'编排工具按形态定位海岸暮色');
      break;
    }
    case 'overview':
      if(visible(q('#pl-modal'))) { click('[data-pl-cancel]'); await frame(); }
      if (visible(q('#job-modal'))) { click('#jm-cancel'); await frame(); }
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
        check(q('.sw-task-actions').innerText.includes('第 4 镜') && location.hash==='#shot/0/a'+sid,'首页优先直达有未解决问题的第 4 镜');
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
        click('.ac-item [data-asset-source="'+aid+'"]');
        await until(()=>visible(q('.asset-sources [data-receipts]')) && !q('.asset-sources').innerText.includes('正在读取'));
        check(q('.asset-sources h2').innerText==='岑听澜' && !q('.asset-sources [role=alert]'),'当前资产的来源与相关生成记录');
        click('[data-source-close]');
        await until(()=>!q('.asset-sources'));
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
      click('[data-as-tab=looks]');
      await until(()=>q('[data-look-group] option:nth-child(2)'));
      const group = q('[data-look-group]'), original = q('#as-img-variant').value;
      group.selectedIndex=1;
      group.dispatchEvent(new Event('change',{bubbles:true}));
      check(q('[data-look-group]').selectedIndex===1 && q('#as-img-variant').value===original,'查看形态不改变生成目标');
      click('[data-as-tab=picks]');
      check(!q('[data-as-panel=picks]').hidden && q('[data-as-panel=looks]').hidden,'候选独立切换');
      click('[data-as-tab=looks]');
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
      if (visible(q('.wr-path .lib-fold')) && !visible(q('#doc-directory'))) click('.wr-path .lib-fold');
      check(visible(q('.doc-tree-row.on')),'筛选前当前稿件可见');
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
      const script=q('#doc-text'), original=script.value;
      click('[data-sp-read]');
      await until(()=>visible(q('#sp-paper h3'))&&visible(q('#sp-paper strong')));
      check(!visible(script)&&q('#sp-paper h3').textContent.includes('外景')&&
        q('#sp-paper strong').textContent==='传令官：','排版区分场头与台词');
      click('#sp-paper strong');
      check(q('#doc-text')===script&&visible(script)&&script.value===original&&
        script.value.slice(script.selectionStart,script.selectionEnd)==='传令官：潮汐异动！','读稿定位原行且不改正文');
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
