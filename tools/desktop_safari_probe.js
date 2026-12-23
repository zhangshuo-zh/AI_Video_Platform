// 在临时前端内自检，不访问用户其他标签页。runLap 和 readView 复用 Chrome 的检查。
(async()=>{
  const results={platform:[navigator.userAgent,innerWidth,innerHeight,devicePixelRatio],steps:[],rows:[]};
  const checkpoint=step=>fetch('/checkpoint',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({step:step+' · '+document.visibilityState})}).catch(()=>{});
  let progress='';
  const notice=()=>{
    if(progress) document.title=progress+(document.hidden?' · 切回继续':' · 请保持可见');
    void checkpoint('可见性变化 '+location.hash);
  };
  document.addEventListener('visibilitychange',notice);
  const check=(ok,text)=>{if(!ok)throw Error(text);results.steps.push(text)};
  const wait=async p=>{for(let i=0;i<150;i++){if(p())return;await new Promise(r=>setTimeout(r,80));}throw Error('超时 '+String(p)+' '+location.hash)};
  const click=selector=>{if(!visible(q(selector)))throw Error('缺少'+selector);q(selector).click()};
  const snap=()=>{
    const m=readView();
    if(m.under12||m.spill>2||m.errors.length)throw Error(JSON.stringify(m));
    const v=q('.ws video');
    return {view:m.route,spill:m.spill,under12:m.under12,width:m.width,height:m.height,active:v?geometry('.ws video'):null,time:v?.currentTime};
  };
  const {time:at,shot:sid,job:jid}=qaSample;
  try {
    if(qaSample.onlyPreparation){
      void checkpoint('从根地址进入模块地图');
      await wait(()=>visible(q('[data-map-project]')));
      check(location.hash==='#overview','根地址打开模块地图');
    }else{
      void checkpoint('进入分镜');
      await wait(()=>visible(q('[data-desktop-start]')));
    }
    // Safari 在 preload="metadata" 的暂停视频上可能等待用户播放才交付首帧。
    // 两条路径以同一个「元数据可用」为入口，另断言定位后的实际画面已解码。
    const lap=pilot=>runLap(pilot,sid,jid,at,HTMLMediaElement.HAVE_METADATA);
    const enter=async()=>{
      click('[data-desktop-start]');
      await wait(()=>qa('.ws-card').length===6);
    };
    for(const mode of qaSample.onlyPreparation?[]:['day','night']){
      for(let t=0;t<3&&document.documentElement.dataset.theme!==mode;t++)click('.topbar [data-theme-toggle]');
      check(document.documentElement.dataset.theme===mode,'主题 '+mode);
      const row={mode,old:[],attempts:[]};
      results.rows.push(row);
      void checkpoint(mode+' · 原版');
      row.warmOld=await lap(false);
      for(let i=0;i<5;i++){
        void checkpoint(mode+' · 原版 '+(i+1));
        row.old.push(await lap(false));
      }
      await enter();
      row.atBoard=snap();
      check(qa('.ws-card').every(n=>n.getBoundingClientRect().bottom<=innerHeight+1),'六镜同屏');
      setValue('[data-query]','回眸');
      const sel='.ws-card[data-shot="'+sid+'"]';
      check(qa('.ws-card').filter(visible).length===1,'筛选');
      click(sel);
      await wait(()=>q('.ws video')?.readyState>=2&&!q('.ws [data-play]').disabled);
      const v=q('.ws video');
      setValue('[data-time]',at);
      await wait(()=>!v.seeking&&Math.abs(v.currentTime-at)<1/24);
      row.atDesk=snap();
      click('[data-compare]');
      setValue('.ws-division input',36);
      await wait(()=>visible(q('.ws-wipe'))&&q('.ws-wipe img').naturalWidth>0);
      click('[data-compare]');
      click('[data-clock]');
      await wait(()=>document.activeElement===q('.ws .modal input'));
      setValue('.ws .modal input','1.958');
      q('.ws .modal form').requestSubmit();
      await wait(()=>q('.ws .modal').hidden);
      click('.topbar [data-theme-toggle]');
      for(let t=0;t<3&&document.documentElement.dataset.theme!==mode;t++)click('.topbar [data-theme-toggle]');
      check(v===q('.ws video')&&Math.abs(v.currentTime-at)<1/24,'划像、弹窗和切主题');
      click('[data-review]');
      await wait(()=>q('[data-workspace=review] video')?.readyState>=2&&!q('.ws video').seeking&&!q('.ws [data-play]').disabled);
      row.atReview=snap();
      check(v.paused&&v===q('.ws video')&&Math.abs(row.atReview.time-at)<1/24,'核对版本后交接同一帧');
      click('[data-board]');
      await wait(()=>visible(q(sel)));
      check(!v.isConnected&&!v.hasAttribute('src'),'离开播放器释放视频');
      check(document.activeElement===q(sel)&&q('[data-query]').value==='回眸','焦点和筛选');
      click('[data-clear]');
      void checkpoint(mode+' · 同帧交接');
      row.warm=await lap(true);
      for(let i=0;i<5;i++)row.attempts.push(await lap(true));
      check(row.attempts.every(a=>a.restored&&Math.abs(a.time-at)<1/24),'五次重复定位');
      click(sel);
      await wait(()=>q('.ws video')?.readyState>=2&&!q('.ws [data-play]').disabled);
      click('[data-review]');
      await wait(()=>q('[data-workspace=review] video')?.readyState>=2&&!q('.ws [data-play]').disabled);
      click('[data-full]');
      await wait(()=>q('#job-review-detail video')?.readyState>=1);
      await wait(()=>Math.abs(q('#job-review-detail video').currentTime-at)<1/24);
      check(!q('.ws'),'进入完整审核页并保持时间');
      await (await import('/js/router.js')).renderView('writing',{sub:2});
      await enter();
      click('[data-exit]');
      await wait(()=>visible(q('[data-desktop-start]')));
      check(!q('.ws')&&!q('#ws-palette').offsetWidth,'退出试点');
    }
    if(qaSample.preparation){
      results.preparation=[];
      for(const mode of ['day','night']){
        for(const part of window.prepParts){
          progress='Safari 自检 '+(results.preparation.length+1)+'/'+(window.prepParts.length*2);
          document.title=progress+' · 请保持可见';
          if(document.hidden) await new Promise(resolve=>{
            const resume=()=>{
              if(document.hidden) return;
              document.removeEventListener('visibilitychange',resume);
              resolve();
            };
            document.addEventListener('visibilitychange',resume);
          });
          // 多次真实跨页会在 Safari 触发短时历史写入限流。按场景留出切页时间，不替换浏览器 API。
          await new Promise(resolve=>setTimeout(resolve,320));
          void checkpoint(mode+' · '+part);
          const row=await window.probePreparation(qaSample.preparation,part,mode);
          results.preparation.push(row);
          check(row.small===0,mode+' · '+part+' · '+(row.labels||'字号与边界正常'));
        }
      }
    }
  } catch(e) {
    results.error=String(e); results.details=[location.hash,q('.ws video')?.readyState,q('.ws video')?.error?.message,qa('video').map(v=>[v.readyState,v.preload,visible(v),v.error?.code]),q('#view-root')?.innerText.slice(0,95)];
  }
  document.removeEventListener('visibilitychange',notice);
  results.errors=window.__errs||[];
  const report=await fetch('/finished',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(results)});
  if(report.ok){
    const h=document.createElement('h1');h.textContent='桌面工作区 · Safari 自检已结束';
    const p=document.createElement('p');p.textContent='结果已保存在本机，临时服务已退出。可以关闭此测试标签页。';
    document.title='桌面自检完成';
    if(!results.error&&!results.errors.length){
      const passed=document.createElement('p');
      passed.textContent=(qaSample.onlyPreparation?'':'双主题往返 10 次均通过。')
        +(results.preparation?'创作准备 '+results.preparation.length+' 项通过。':'')
        +'浏览器可用区域 '+results.platform[1]+' × '+results.platform[2]+'。';
      document.body.replaceChildren(h,passed,p);
    }else document.body.replaceChildren(h,p);
    document.body.style='font-size:16px;display:block;padding:8vw';
    localStorage.removeItem('fv.theme');localStorage.removeItem('fv.sidebar');
    window.stop();
  }
})();
