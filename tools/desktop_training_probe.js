window.probePreparation = async (args,name,mode) => {
  const {renderView}=await import('/js/router.js');
  const check=(ok,message)=>{if(!ok)throw Error(message);};
  const click=s=>{const el=q(s);check(visible(el)&&!el.disabled,'无法点击 '+s);el.click();};
  const set=(s,value)=>{const el=q(s);el.value=value;for(const type of ['input','change']) el.dispatchEvent(new Event(type,{bubbles:true}));};
  const wait=(s)=>until(()=>visible(q(s)));
  const point=step=>'[data-point="'+args.jid+'-'+step+'"]';
  for(let i=0;i<3&&document.documentElement.dataset.theme!==mode;i++)await click('.topbar [data-theme-toggle]');
  check(document.documentElement.dataset.theme===mode,'切换主题');
  if(name==='dataset'){
    await renderView('assets',{sub:0});
    const link='[data-train-asset="'+args.aid+'"]';
    await wait(link);await click(link);await wait('[data-owner-filter]');
    check(q('[data-owner-filter]').value==args.aid && !qa('[data-img]:checked').length,'从资产聚焦且不自动入选');
    await click('[data-hq-open]');
    await until(()=>q('[data-hq-run]')?.getClientRects().length>0);
    await until(()=>!q('[data-hq-tools]').disabled);
    check(q('[data-hq-run]').disabled&&q('[data-hq-status]').innerText.includes('还没有')&&
      window.readPrepView().spill===0,'手部检查空状态与宽度');
    await click('[data-hq-open]');
    check(!q('[data-hq-file]')&&q('[data-owner-filter]').value==args.aid,'关闭手部检查保留角色');
    if(args.atlas){
      await click('[data-atlas-open]');
      await wait('[data-atlas-sign]');
      const cards=[...qa('[data-atlas-enlarge]')];
      await until(()=>cards.every(c=>c.querySelector('img').naturalWidth));
      check(cards.length===6&&q('[data-atlas-content]').innerText.includes('待复核'),'图库只读复核');
      await click('[data-atlas-enlarge=reverse]');
      await wait('[data-atlas-detail]');
      const detail=q('[data-atlas-detail] img');
      check(detail.alt==='鞘身背面'&&window.readPrepView().spill===0,'图库展开应可见且无外溢');
      q('[data-atlas-content] .wb-motion').open=true;
      const bind=q('[data-atlas-content] [data-mv-holder]');
      check(bind && (bind.disabled!==bind.checked) && !!q('[data-atlas-content] [data-mv-identity]').textContent && window.readPrepView().spill===0,'角色绑定选项与说明');
      await click('[data-atlas-open]');
      check(!q('[data-atlas-content]')&&q('[data-owner-filter]').value==args.aid,'关闭图库保留原选择');
    }
    set('[data-find-sample]','不存在的用途');
    check(q('[data-set=all]').disabled,'禁止选择隐藏的样本');
    set('[data-find-sample]','');
    await click('[data-set=all]');
    for(const [i,v] of ['正面','侧身','表情'].entries())set('.wb-sample:nth-child('+(i+1)+') [data-wb-view]',v);
    check(qa('[data-img]:checked').length===args.count-3 && qa('[data-img]:disabled').length===3,'留出应退出训练');
    await click('[data-set=sweep]');
    check(q('[data-interval]').textContent.includes('100 / 200 / 300') && q('[data-duration]').placeholder==='905','三档与历史用时估算 '+q('[data-interval]').textContent+' / '+q('[data-duration]').placeholder);
    check(q('[data-cloud]').value==='', '默认本机，不自动外发');
    set('[data-cloud]','fixture');
    check(!visible(q('[data-rate]'))&&q('[data-device]').textContent.includes('0.1975')&&
      q('[data-op=train]').disabled,'云端单独试算且必须预检');
    // Intercept only this fixture's preflight. The cancel path must never submit or upload.
    const previous=window.fetch, vision=q('#wb-vision');
    const mock=new Option('隔离视觉模型','a'.repeat(64));vision.add(mock);
    let checked=0,submitted=0;
    try {
      set('#wb-vision',mock.value);
      window.fetch=async (url,init)=>{
        if(init?.method==='POST' && String(url).includes('/training')){
          if(!String(url).endsWith('/training/check')){submitted++;throw Error('意外提交');}
          const body=JSON.parse(init.body);
          check(body.cloud===true && body.profile==='fixture' && !body.confirm &&
            body.review.samples.length===3 && body.plan.samples.length===args.count-3,'预检数据边界');
          if(checked)check(body.adaptive===true&&body.plan.save_every===200,'确认双种子请求');
          checked++;
          return new Response(JSON.stringify({gpu:'测试 GPU',free_mib:16384,count:body.plan.samples.length,
            issues:[],hourly_micros:1580000,confirm:'b'.repeat(64)}),{headers:{'Content-Type':'application/json'}});
        }
        return previous.call(window,url,init);
      };
      await click('[data-op=check]');
      await until(()=>q('#wb-confirm').textContent.includes('测试 GPU')&&!q('#wb-note').textContent);
      await click('[data-op=train]');await wait('[data-d-cancel]');
      check(q('[data-d-body]').textContent.includes('留出图仅在本机')&&
        q('[data-d-body]').textContent.includes('1.5800'),'明确云端传输范围和时价');
      await click('[data-d-cancel]');await until(()=>!q('#wb-note').textContent);
      set('[data-cloud]','adaptive/fixture');
      check(q('[data-interval]').textContent.includes('200 / 300')&&q('[data-device]').textContent.includes('42 张')&&
        q('[data-device]').textContent.includes('0.2370')&&q('[data-op=train]').disabled,'切换评测须重检，费用不沿用三档');
      await click('[data-op=check]');
      await until(()=>!q('[data-op=train]').disabled&&!q('#wb-note').textContent);
      await click('[data-op=train]');await wait('[data-d-cancel]');
      check(q('[data-d-body]').textContent.includes('42 张')&&q('[data-d-body]').textContent.includes('36 次'),'双种子费用与评测数量');
      await click('[data-d-cancel]');await until(()=>!q('#wb-note').textContent);
      set('#wb-vision','');
      check(checked===2&&!submitted&&q('[data-op=train]').disabled,'取消不提交、变更审核模型必须重检');
    } finally {window.fetch=previous;mock.remove();}
    set('[data-cloud]','');
    check(visible(q('[data-rate]')),'本机估算恢复');
    set('[name=save_every]','10');
    check(q('[data-op=check]').disabled && q('[data-set=save]').disabled,'禁止过密保存');
    await click('[data-set=sweep]');
    set('[data-rate]','1.58');set('[data-duration]','60');
    check(q('[data-quote]').textContent.includes('0.026333'),'试算精度 '+q('[data-quote]').textContent);
    if(args.writable) {
      await click('[data-set=save]');
      await until(()=>q('[data-saved]').value && !q('#wb-note').textContent);
      await click('[data-set=clear]');await click('[data-set=pilot]');
      await click('[data-set=restore]');await wait('[data-d-ok]');await click('[data-d-ok]');
      await until(()=>!q('#wb-note').textContent);
      check(q('[name=steps]').value==='300' && qa('[data-img]:checked').length===args.count-3 && qa('[data-img]:disabled').length===3,'载入复原');
      await click('[data-set=forget]');await wait('[data-d-ok]');await click('[data-d-ok]');
      await until(()=>!q('[data-saved]').value && !q('#wb-note').textContent);
      check(qa('[data-img]').length===args.count,'移除记录保留原图');
    }
    await until(()=>q('.wb-sample img').naturalWidth);
  } else if(name==='diagnosis'){
    await click('[data-set=diagnose]');
    await wait('[data-diag-count]');
    check(q('[data-diag-count]').textContent.includes((args.count-3)+' 张'),'诊断排除留出图');
  } else if(name==='compare'){
    await click('[data-inspect="1"]');
    check(qa('#wb-report .wb-diag-row')[1].open,'缩略图定位校对项');
    await click('[data-near]');
    check(q('#wb-report [data-duplicates]').open,'相近构图证据');
    await click('[data-stage="2"]');
    set('[data-point-picker=A]',args.jid+'-100');set('[data-point-picker=B]',args.jid+'-200');
    await click('[data-angle="1"]');
    for(const [i,k] of ['A','B'].entries()){
      const img=q('[data-side='+k+'] img[alt^="叠加"]');
      check(img.src.endsWith('/'+args.cids[i]+'/artifacts/3'),'侧身必须读取当前检查点的第二组对照');
    }
    await until(()=>qa('.ls-columns img').every(el=>el.naturalWidth));
    check(q('[data-side=A] .wb-bad').textContent.includes('道具') && !q('[data-side=B] .wb-bad'),'独立审核结果');
    check(q('[data-side=A] [data-score="100"]').textContent.includes('175.0') &&
      q('[data-side=B] [data-score="200"]').textContent.includes('275.0') &&
      q('[data-side=A] [data-score]').textContent.includes('14/15'),'各档单独计时和计分');
    check(q('[data-caution]').textContent.includes('同一轮'),'同种子证据');
    const {comparisonImages}=await import('/js/views/models/training-review.js');
    const ordinary=document.createElement('div');
    ordinary.innerHTML=comparisonImages({id:args.cids[0]},0,{trainingRef:args.aid+'/ref0.png'});
    check(ordinary.querySelector('figcaption').textContent.includes('非留出图') &&
      ordinary.querySelectorAll('figure').length===3,'普通对照标清训练参考来源');
    const {correctionDraft}=await import('/js/workspace/training-correction.js');
    const src={asset:1,caption:'token, face',ref:'base'};
    const supplement={id:1,asset:1,status:'approved',ref:'left',slot:'left'};
    const holdouts=['a','b','c'].map(ref=>({...src,ref}));
    const draft=correctionDraft({plan:{name:'a',samples:[src]},points:[{comparison:{samples:holdouts}}]},
      [{...src,ref:'left'}],[supplement,{...supplement,asset:2,id:2},{...supplement,ref:'d',id:3,status:'pending'}]);
    check(draft.added.length===1&&draft.added[0].repeat===2&&draft.holdouts[1].view==='侧身'&&
      draft.plan.samples[0]===src&&draft.missing.length===2,'纠偏草稿限定已审同角色，不替换留出');
    set('[data-point-picker=A]',args.adaptive+'-200');set('[data-point-picker=B]',args.adaptive+'-0');
    await click('[data-side=A] [data-strength="65"]');await click('[data-seed-set="1"]');
    const sideImg=k=>q('[data-side='+k+'] img[alt^="叠加"]');
    check(sideImg('A').src.endsWith('/'+args.adaptive+'/artifacts/18')&&
      sideImg('B').src.endsWith('/'+args.adaptive+'/artifacts/42'),'强度切换必须读取当前种子和档位');
    check(!q('[data-side=A] .wb-bad')&&q('[data-side=B] .wb-bad').textContent.includes('道具')&&
      q('[data-side=A]').textContent.includes('1044'),'双种子标签联动');
    await until(()=>qa('.ls-columns img').every(el=>el.naturalWidth));
    const lab=s=>q('.ls-profile '+s), open=q('.ls-profile');
    open.open=true;
    check(lab('img').src===sideImg('A').src,'专项必须跟随当前侧身图');
    set('[data-profile-point]','B');
    check(lab('img').src===sideImg('B').src,'专项必须跟随当前侧身图');
    set('[data-profile-point]','A');
    set('[data-profile-side]','left');
    check(lab('[data-focus-hip]').disabled && lab('[data-profile-target]').textContent.includes('远侧'),'人物右腰与画面左独立');
    set('[data-profile-side]','right');
    set('.ls-profile [data-hip]','right');
    check(!lab('[data-focus-hip]').disabled,'近侧区域加强');
    const previous=window.fetch;
    let uploads=0, prepared=0;
    const reply=value=>new Response(JSON.stringify(value),{status:200,headers:{'Content-Type':'application/json'}});
    try{
      window.fetch=async (url,init)=>{
        if(String(url).endsWith('/training?vision=true'))return reply({models:{['a'.repeat(64)]:'隔离模型'}});
        if(String(url).endsWith('/training/profile-review')){
          const body=init.body;
          check(body.get('file').size>100&&body.get('side')==='right'&&body.get('hip')==='right','单图与目标绑定');
          uploads++;
          return reply({proof:'b'.repeat(64),model:'隔离模型',side:'right',hip:'right',near:true,
            checks:{people:'mismatch',direction:'uncertain',mount:'uncertain'},
            evidence:{people:'multiple',view:'unknown',body:'unknown',sword:'hidden',contact:'unknown',parts:'unknown'}});
        }
        if(String(url).includes('/profile-workflow?')){
          const body=JSON.parse(init.body);
          check(String(url).endsWith('/'+args.adaptive+'/profile-workflow?step=200')&&body.attributes.hair==='red hair'&&body.mode==='head','导出档与属性');
          prepared++;return reply({step:200,inputs:['depth-right.png','portrait.png'],adapter:'demo.safetensors',workflow:{},sha256:'f'.repeat(64)});
        }
        return previous(url,init);
      };
      await click('[data-lab=models]');
      await until(()=>lab('[data-profile-model]').value.length===64);
      await click('[data-lab=audit]');
      await until(()=>lab('[data-profile-output]').textContent.includes('多个人形'));
      lab('.ls-review-zoom').open=true;
      check([...lab('.ls-review-zoom').querySelectorAll('img')].every(i=>i.src===sideImg('A').src),'局部必须取当前图');
      lab('.ls-review-zoom').open=false;
      lab('[data-manual]').open=true;
      for(const key of ['people','direction','mount']) set('[data-observation='+key+']','uncertain');
      check(lab('[data-manual] a').hidden,'不能缺少目视依据');
      set('[data-manual] input','腰部被袖子挡住');
      const record=JSON.parse(decodeURIComponent(lab('[data-manual] a').href.split(',')[1]));
      check(!lab('[data-manual] a').hidden&&record.source.src.endsWith('/artifacts/18')&&record.auto.checks.people==='mismatch'&&record.manual.people==='uncertain','保留原判和当前图人工记录');
      check(uploads===1&&lab('[data-profile-output]').textContent.includes('待核对'),'多人不放行挂点');
      for(const el of qa('.ls-profile [data-attr]'))set('.ls-profile [data-attr='+el.dataset.attr+']',el.dataset.attr==='hair'?'red hair':'demo');
      await click('[data-lab=export]');
      await until(()=>lab('[data-profile-link] a[download]'));
      check(prepared===1&&lab('[data-profile-link] a[download]').download.includes('-200-right-'),'导出关联检查点');
      check(!lab('[data-manual] a').hidden,'生成工作流不应覆盖同一张图的目视记录');
      await click('[data-lab=audit]');
      await until(()=>lab('[data-profile-output]').textContent.includes('多个人形'));
      check(lab('[data-profile-link] a'),'单图复核不应清除已核验的工作流');
      await click('[data-seed-set="0"]');
      check(!lab('[data-profile-output]').textContent&&lab('img').src===sideImg('A').src,'换种子清除旧结论');
      await click('[data-seed-set="1"]');
      await probeMotion(args,check);
      await probeRepairPair({check,click,set});
      check(open.scrollWidth<=open.clientWidth+2,'专项区域不得横向溢出');
    }finally{window.fetch=previous;open.open=false;}
  } else if(name==='review'){
    set('[data-point-picker=A]',args.jid+'-100');set('[data-point-picker=B]',args.jid+'-200');
    await click('[data-side=A] [data-op=review]');
    check(visible(q(point(100))) && !q(point(100)+' [data-op=release]') && q(point(200)+' [data-op=release]') &&
      !q(point(200)+' [data-op=use]') && q(point(0)+' [data-op=use]'),'侧身道具不符拦截，试验版不能生成');
    check(q('[data-training="'+args.jid+'"]').textContent.includes('含轮询，不计价'),'本机执行与云端计时分开');
    check(q('.ls-meter').textContent.includes('0.1975')&&q('.ls-meter').textContent.includes('待对账'),'整轮金额不按步数重复计');
    q(point(100)+' details').open=false;
  } else if(name==='library'){
    await click('[data-op=models]');await wait('[data-lora-list]');
    await wait('[data-version="v'+args.jid+'-200"]');
    check(q('[data-lora-list]').getAttribute('aria-expanded')==='true','版本库直达展开当前项目');
    await click('[data-lora-list]');check(!visible(q('[data-lora-library]')),'收起版本不遮挡选型');
    await click('[data-lora-list]');
    await wait('[data-version="v'+args.jid+'-200"]');
  } else if(name==='draft'){
    await click('[data-version="v'+args.jid+'-200"]');
    await wait(point(200));check(q(point(200)+' details').open,'仓库定位到检查点');
    const {api}=await import('/js/api.js');
    const probe=api.comfyuiCheckpoints;
    try {
      let verified=false;
      api.comfyuiCheckpoints=async id=>({ok:id==args.node,loras_probed:verified,
        loras:['studio-0.safetensors'],checkpoints:[args.checkpoint]});
      await click(point(0)+' [data-op=use]');
      await until(()=>q('#wb-note')?.textContent.includes('未核验'));
      verified=true;await click(point(0)+' [data-op=use]');
      await until(()=>visible(q('#job-modal')) && q('#jm-comfy-instance')?.value==args.node &&
        q('#job-modal [data-param=lora]')?.value==='studio-0.safetensors');
      check(q('#job-modal [data-param=checkpoint]').value===args.checkpoint,'底模跟随正式版');
      await click('#job-modal [data-trial-only]');await wait(point(0));
      check(q(point(0)+' details').open,'返回同一版本');
    } finally {api.comfyuiCheckpoints=probe;}
  }
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const m=window.readPrepView();
  check(!m.errors.length&&!m.spill,'脚本或页面溢出 '+JSON.stringify(m.errors)+' '+m.spill);
  return {name,mode,small:m.under12,spill:m.spill,smallExamples:m.examples};
};

// The three images hit the real local, read-only evidence endpoint. No inference.
async function probeRepairPair({check,click,set}){
  const owner=q('[data-repair-pair]');
  owner.open=true;
  const image=async name=>{
    const canvas=document.createElement('canvas');
    canvas.width=canvas.height=320;
    const ctx=canvas.getContext('2d');
    ctx.fillStyle='#000';
    ctx.fillRect(0,0,320,320);
    ctx.fillStyle=name==='mask'?'#fff':'#f00';
    if(name!=='before')ctx.fillRect(152,152,16,16);
    if(name==='leak')ctx.fillRect(10,10,1,1);
    return new File([await new Promise(resolve=>canvas.toBlob(resolve))],name+'.png',{type:'image/png'});
  };
  const choose=async (s,name)=>{
    const input=q(s),files=new DataTransfer();
    files.items.add(await image(name));
    input.files=files.files;
    for(const type of ['input','change']) input.dispatchEvent(new Event(type,{bubbles:true}));
  };
  const run=async name=>{
    await choose('[data-pair-after]',name);
    check(!q('[data-pair-download]'),'更换修后文件即清空旧记录');
    await click('[data-pair-compare]');
    await until(()=>!q('[data-pair-compare]').disabled);
    check(q('[data-pair-download]'),'真实修复接口返回 '+q('[data-pair-status]').textContent);
  };
  const exported=()=>JSON.parse(decodeURIComponent(q('[data-pair-download]').href.split(',')[1]));
  check(q('[data-pair-source]').textContent.includes('A · #'),'跟随专项 A 栏');
  await choose('[data-profile-file]','before');
  await probePropLocate({check,click,set,choose});
  await choose('[data-pair-mask]','mask');
  check(q('[data-pair-source]').textContent==='before.png'&&q('[data-pair-compare]').disabled,'缺少修后图禁止对照');
  await run('after');
  const [left,right,helper]=qa('[data-pair-report] canvas');
  const rgb=c=>c.getContext('2d').getImageData(c.width/2,c.height/2,1,1).data;
  check(rgb(left)[0]===0&&left.width===right.width,'原图与局部边界');
  check(rgb(right)[0]===255&&rgb(right)[1]===0,'修后画面必须读取当前修后图');
  check(rgb(helper)[0]===255&&rgb(helper)[1]===0,'呈现差异');
  set('[data-pair-layer]','mask');
  check(rgb(helper)[1]===255,'允许区域应使用黑白掩膜');
  set('[data-pair-zoom]','bounds');
  check([left,right,helper].every(c=>c.width===48),'三张预览同选区缩放');
  set('[data-pair-zoom]','full');
  check([left,right,helper].every(c=>c.width===960),'全图联动');
  const box=right.getBoundingClientRect(),x=box.left+box.width/2,y=box.top+box.height/2;
  right.dispatchEvent(new MouseEvent('click',{clientX:x,clientY:y,bubbles:true}));
  check(q('[data-pair-zoom]').value==='focus'&&[left,right,helper].every(c=>c.width===48)&&
    rgb(right)[0]===255&&rgb(helper)[1]===255,'点击后对齐同一局部');
  for(let i=0;i<4;i++)left.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft'}));
  check(rgb(right)[0]===0&&rgb(helper)[1]===0,'键盘移动细节窗口同步');
  for(const k of ['guard','sheath','hanger','identity'])set('[data-pair-choice='+k+']','match');
  check(q('[data-pair-download]').hidden,'局部复核缺依据不能通过');
  set('[data-pair-note]','剑格及挂扣已复核');
  const result=exported();
  check(result.outcome==='match'&&result.auto.inside_changed===256&&result.auto.outside_changed===0&&
    result.source.file==='before.png'&&result.source.after==='after.png'&&result.source.mask==='mask.png'&&
    new Set(['before','after','mask'].map(k=>result.auto[k+'_proof'])).size===3,'结论关联三张不同图片和真实变化计数');
  set('[data-pair-choice=hanger]','uncertain');
  check(exported().outcome==='uncertain','看不清挂扣不能通过');
  check(owner.scrollWidth<=owner.clientWidth+2,'修复区域不得横向溢出');
  await run('leak');
  check(exported().outcome==='blocked'&&exported().auto.outside_changed===1&&!q('[data-pair-choice]'),'单像素越界也不能通过');
  await run('before');
  check(exported().outcome==='blocked'&&exported().auto.status==='unchanged'&&!q('[data-pair-choice]'),'未变化不能通过');
  set('[data-profile-point]','B');
  check(q('[data-pair-source]').textContent.includes('B · #')&&!q('[data-pair-download]')&&
    q('[data-pair-compare]').disabled&&!q('[data-pair-after]').files.length,'切到 B 栏清空旧图与复核记录');
  set('[data-profile-point]','A');
  owner.open=false;
}

// Only the locator response is controlled here. The real evidence request follows.
async function probePropLocate({check,click,set,choose}){
  const owner=q('[data-prop-locate]'),previous=window.fetch;
  const view=k=>q('[data-locate-'+k+']');
  const png=document.createElement('canvas');
  png.width=png.height=320;
  const ctx=png.getContext('2d');
  ctx.fillRect(0,0,320,320);
  ctx.fillStyle='#fff';
  ctx.fillRect(152,152,16,16);
  // image_digest of the 320 × 320 opaque black RGB source.
  let proof='f174fb6e07278d8cd8a7833bdebe7703689a6905854cb34dcf027b1b9fda8b58';
  const bytes=png.toDataURL().split(',')[1];
  let body,release,active;
  const run=async action=>{
    await click('[data-locate-'+action+']');
    await until(()=>!view('auto').disabled);
    check(view('record')&&visible(view('image'))&&view('image').naturalWidth===320,'显示定位叠图 '+view('status').textContent);
  };
  owner.open=true;
  try{
    window.fetch=async(url,init)=>{
      if(!String(url).endsWith('/training/prop-locate'))return previous(url,init);
      body=init.body;
      const guided=body.has('hints');
      const reply={proof,targets:guided?['guard']:[],reason:guided?'':'没有可靠剑格',width:320,height:320,pose:body.get('pose'),side:body.get('side'),hip:body.get('hip'),
        mode:guided?'guided':'auto',status:guided?'review':'abstain',overlay:bytes,mask:bytes,
        axis:guided?JSON.parse(body.get('hints')):null,protected:{hands:12,sleeves:31},
        parts:{guard:{state:guided?'found':'uncertain',note:'格口'},sheath:{state:'absent',note:'不在图中'},hanger:{state:'hidden',note:'袖口遮挡'}}};
      if(reply.pose==='swing'){
        active=init.signal;
        await new Promise(resolve=>{release=resolve;});
      }
      return new Response(JSON.stringify(reply),{status:200,headers:{'Content-Type':'application/json'}});
    };
    check(view('source').textContent==='before.png'&&view('pose').value==='carry','定位跟随修前原图');
    set('[data-locate-pose]','hold');
    await run('auto');
    check(body.get('file').size===q('[data-profile-file]').files[0].size&&!body.has('hints')&&
      body.get('side')==='right'&&body.get('hip')==='right'&&body.get('pose')==='hold','先自动定位，不提交旧标记');
    check(!view('mask'),'证据不足时即使返回蒙版也不能下载');
    check(!view('use')&&view('report').textContent.includes('没有可靠剑格'),'证据不足时不可直接带入');
    const parts=[...view('report').querySelectorAll('.ls-evidence>div')];
    check(parts[0].textContent.includes('剑格 · 待核对')&&parts[1].textContent.includes('剑鞘 · 未检出')&&
      parts[2].textContent.includes('腰带挂点 · 被遮挡')&&parts[2].textContent.includes('袖口遮挡')&&
      view('report').textContent.includes('手部 12 像素 · 衣袖 31 像素'),'定位分项与遮挡不可混淆');
    set('[data-locate-pose]','draw');
    check(!view('record')&&!visible(view('image')),'切换动作清空旧定位');
    await run('auto');
    await click('[data-locate-adjust]');
    const canvas=view('canvas');
    const tap=(x,y)=>{
      const b=canvas.getBoundingClientRect(),size=Math.min(b.width,b.height);
      canvas.dispatchEvent(new MouseEvent('click',{clientX:b.left+b.width/2+size*x,clientY:b.top+b.height/2+size*y,bubbles:true}));
    };
    tap(0,0);
    check(view('apply').disabled&&!view('record'),'单点不能重算，校正时清空下载');
    await click('[data-locate-reset]');
    tap(-.25,0);
    check(view('apply').disabled,'重置清空旧点位');
    tap(.25,.25);
    await run('apply');
    const record=JSON.parse(decodeURIComponent(view('record').href.split(',')[1]));
    check(body.get('pose')==='draw'&&record.mode==='guided'&&record.source.file==='before.png'&&
      !('mask' in record)&&!('overlay' in record)&&record.parts.guard.state==='found'&&
      body.get('hints')===JSON.stringify(record.hints)&&record.hints.flat().every((v,i)=>Math.abs(v-[80,160,240,240][i])<=3),
      '两点映射到原图坐标，定位记录关联正确原图且剔除位图');
    check(visible(view('mask'))&&view('mask').download.endsWith('.png')&&view('mask').href==='data:image/png;base64,'+bytes,
      '核对状态应能下载返回的蒙版');
    check(owner.scrollWidth<=owner.clientWidth+2,'定位不得横向溢出');
    const linked=()=>q('[data-pair-linked]').textContent;
    view('mask').href='about:blank';
    await click('[data-locate-use]');
    check(linked().includes('拔剑')&&q('[data-pair-compare]').disabled&&!q('[data-pair-download]'),'仅带入定位蒙版，不直接提交');
    await choose('[data-pair-after]','after');
    await click('[data-pair-compare]');
    await until(()=>!q('[data-pair-compare]').disabled);
    check(q('[data-pair-result=review]')&&linked(),'原图校验且不从可变链接读取蒙版 '+q('[data-pair-status]').textContent);
    await choose('[data-pair-mask]','mask');
    check(!linked()&&!q('[data-pair-download]')&&!q('[data-pair-compare]').disabled,'手选蒙版替换带入状态');
    await click('[data-locate-use]');
    await click('[data-locate-adjust]');
    check(!linked()&&q('[data-pair-compare]').disabled,'重新选点时清除旧蒙版');
    tap(-.25,0);tap(.25,.25);
    proof='f'.repeat(64);
    await run('apply');
    await click('[data-locate-use]');
    await click('[data-pair-compare]');
    await until(()=>q('[data-pair-status]').textContent.includes('摘要不一致'));
    check(!linked()&&q('[data-pair-compare]').disabled&&!q('[data-pair-download]'),'不接受错误原图摘要');
    await click('[data-locate-use]');
    set('[data-locate-pose]','swing');
    check(!linked()&&q('[data-pair-compare]').disabled,'切换动作清除定位关联');
    check(!view('mask'),'换姿态即移除旧蒙版');
    await click('[data-locate-auto]');
    await until(()=>release);
    await choose('[data-profile-file]','after');
    check(active.aborted&&view('source').textContent==='after.png','换图即取消在途定位');
    release();
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    check(!view('record')&&!view('mask')&&!visible(view('image'))&&!view('auto').disabled,'延迟返回不能覆盖新图');
    await choose('[data-profile-file]','before');
  }finally{
    release?.();
    window.fetch=previous;
    owner.open=false;
  }
}

async function probeMotion(args,check){
  const {motionEditor,mountMotion,disposeMotion,trackMotion}=await import('/js/views/models/training-motion.js');
  const src={ref:args.aid+'/ref0.png',corners:[[2,2],[28,2],[28,30],[2,30]]};
  const item={proof:'b'.repeat(64),templates:[{id:1,version:3,name:'试剑',parts:{guard:src,sheath:src}}]};
  const card=document.createElement('div'),prev=window.fetch;
  card.className='wb-repair';
  card.innerHTML=motionEditor(item);
  card.querySelector('details').open=true;
  document.querySelector('[data-point-picker=A]').parentElement.after(card);
  const get=k=>card.querySelector('[data-mv-'+k+']');
  const run=card.querySelector('[data-op=fill-track]');
  try{
    mountMotion(card,item);
    check(get('mode').value==='draw'&&run.disabled&&card.querySelector('[data-mv-manual]').hidden,'自动拔剑不能无片提交');
    if(!window.trainingVideo)return;
    const data=new DataTransfer();
    data.items.add(new File([Uint8Array.from(atob(window.trainingVideo),c=>c.charCodeAt(0))],'fixture.mp4',{type:'video/mp4'}));
    get('file').files=data.files;
    get('file').dispatchEvent(new Event('change'));
    await until(()=>!run.disabled);
    let sent;
    window.fetch=async(url,opt)=>{
      if(!String(url).endsWith('/motion-probe/repair/track'))return prev.call(window,url,opt);
      sent=JSON.parse(opt.body.get('spec'));
      const frames=Array.from({length:12},()=>({changed:1}));
      const track={rows:frames.map((f,i)=>i>=5&&i<=7?{...f,state:'reidentified',view:'side',reference:'main'}:f),
        spans:[{state:'recovered',first:3,last:4}]};
      return new Response(JSON.stringify({fixed:trainingVideo,review:trainingVideo,report:{
        frames,video:{count:12,fps:16,raster:{profile:['yuv420p','601',false,'planar8-q14-v1'],sha256:'ab'.repeat(32)}},
        tracks:{guard:track,sheath:{rows:frames.map((f,i)=>i<2?{...f,view:'end',reference:'observe'}:f),spans:[{state:'independent',first:9,last:11}]} },
        auto:{mode:'draw',candidates:[{component:'guard',frame:6,view:'side',applied:false}],mounts:frames.map((_,i)=>i<4?{state:'hidden'}:{point:[10,10],state:'seen'}),
          seams:frames.map((_,i)=>i===7?{painted:80}:null)}}}),{headers:{'Content-Type':'application/json'}});
    };
    await trackMotion({card,path:'/motion-probe',opts:{},valid:()=>true});
    check(sent?.auto==='draw'&&sent.tracks.length===2&&sent.tracks.every(t=>!t.marks.length),'拔剑请求须含两部件且零手动标记');
    await until(()=>get('review').readyState>0);
    get('stats').querySelectorAll('div')[1].querySelector('button').click();
    check(get('frame').value==='7'&&get('view').value==='review','接缝定位回到分层帧');
    check(get('stats').textContent.includes('BT.601 · 限幅 · RGB abababababab'),'解码摘要与范围');
    const btn=Array.from(get('stats').querySelectorAll('button')).find(el=>el.textContent==='鞘口独立跟踪 9–11');
    btn?.click();
    check(get('frame').value==='9'&&get('view').value==='review','独立跟踪定位回到鞘口分层帧');
    for(const [label,target] of [['重新识别 · 主视角 5–7','5'],['端面 · 仅定位 0–1','0'],['侧面建议 6','6']]){
      const jump=Array.from(get('stats').querySelectorAll('button')).find(el=>el.textContent===label);
      jump?.click();
      check(!!jump&&get('frame').value===target&&get('view').value==='review',label+'跳帧');
    }
    get('mode').value='';
    get('mode').dispatchEvent(new Event('change'));
    check(run.disabled&&get('result').hidden&&!get('log').hasAttribute('href'),'换模式必须失效');
  }finally{
    window.fetch=prev;disposeMotion(card);card.remove();
  }
}
