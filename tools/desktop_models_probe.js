window.probePreparation = async (args,name,mode) => {
  const {renderView}=await import('/js/router.js');
  const check=(ok,message)=>{if(!ok)throw Error(message);};
  const click=s=>{const el=q(s);check(visible(el)&&!el.disabled,'无法点击 '+s);el.click();};
  const change=(s,value)=>{const el=q(s);el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}));};
  const workflow='tr[data-key="comfyui/comfyui-workflow"]';
  const a='[data-column="0"] ', b='[data-column="1"] ';
  const ready=()=>until(()=>q('[data-lab-msg]')?.textContent==='' && !!q(a+'[data-try]'));
  for(let i=0;i<3&&document.documentElement.dataset.theme!==mode;i++)click('.topbar [data-theme-toggle]');
  check(document.documentElement.dataset.theme===mode,'切换主题');
  if(name==='catalogue') {
    await renderView('models',{sub:0});
    await ready();
    click('[data-reset-models]');
    click('[data-cap-filter="image"]');
    await until(()=>qa('#repo-rows tr').filter(visible).every(tr=>tr.dataset.cap==='image'));
    click(workflow+' [data-select]');
    if(q('[data-remove]'))click('[data-remove]');
    change(a+'[data-node]',args.left);
    await until(()=>q(a+'img')?.naturalWidth>0);
    check(q(a+'[data-risk="room"]'),'有余量');
  } else if(name==='compare') {
    click(workflow+' [data-compare]');
    await until(()=>q(b+'[data-sample]'));
    check(Number(q(b+'[data-sample]').dataset.sample)===args.rightJob,'对照必须使用所选实例的样本');
    await until(()=>q(b+'img')?.naturalWidth>0 && q(a+'img')?.naturalWidth>0);
    check(q(b+'[data-risk="over"]') && q(a+'[data-risk="room"]'),'容量不足与有余量');
    check(q(b+'[data-output] img').src.includes('/'+args.rightJob+'/artifacts/0'),'正确产物下标');
    check(q('[data-conclusion]').textContent.includes('参数有差异'),'不同种子需要提示');
    const prompt=q('#ml-prompt');
    prompt.value='海风吹起发梢，少女回望潮水。';
    prompt.dispatchEvent(new Event('input',{bubbles:true}));
    check(q(a+'[data-cost]').textContent.includes('0.026333'),'按执行时间计算租金');
    check(q(b+'[data-cost]').textContent.includes('0.04'),'第二实例独立计价');
    const rate=q(b+'[data-meter="rate"]');
    rate.value='';rate.dispatchEvent(new Event('input',{bubbles:true}));
    check(q(b+'[data-cost]').textContent.includes('填写'),'缺费率不能算免费');
    rate.value='2.4';rate.dispatchEvent(new Event('input',{bubbles:true}));
    if (innerWidth>1210) q('.ml-desk').scrollIntoView({block:'start'});
  } else if(name==='price') {
    click('[data-cap-filter="video"]');
    click('[data-key="wan/wan2.7-t2v"] [data-compare]');
    const qty=q(b+'[data-meter="qty"]');
    check(qty,'云端条件价目');
    qty.value='2';qty.dispatchEvent(new Event('input',{bubbles:true}));
    check(q(b+'[data-cost]').textContent.startsWith('预计'),'有效数量报价');
    qty.value='-1';qty.dispatchEvent(new Event('input',{bubbles:true}));
    check(!q(b+'[data-cost]').textContent.startsWith('预计'),'拒绝负数量');
    qty.value='5';qty.dispatchEvent(new Event('input',{bubbles:true}));
    check(q(a+'[data-node]').value==args.left,'切换筛选保留 A');
  } else if(name==='trial') {
    click(a+'[data-try]');
    await until(()=>visible(q('#job-modal')) && q('#jm-comfy-instance')?.value==args.left);
    check(q('#jm-project').disabled && q('#jm-mode').value==='local' && q('#jm-engine').value==='comfyui','独立试用锁定执行路线');
    check(q('#job-modal').innerText.includes('AutoDL · RTX 3090'),'生成确认框要标明实际执行位置');
    check(q('#jm-prompt').value.startsWith('海风吹起')&&q('#jm-comfy-instance').disabled,'实例和提示词一致');
  } else if(name==='devices') {
    click('#job-modal [data-trial-only]');
    await ready();
    check(q('#ml-prompt').value.startsWith('海风吹起'),'返回后保留试用草稿');
    click('[data-instances]');
    await until(()=>visible(q('.engine-inst')));
    check(Number(q('[data-eng-tab="instances"] .ad-sec-cnt').textContent)===qa('.engine-inst').length,'实例标签计数');
    check(!q('[data-act-launch="'+args.left+'"]') && q('[data-act-launch="'+args.right+'"]'),'云隧道不可启动本机进程');
    click('[data-host="cloud"]');
    check(qa('.engine-inst').filter(visible).length===1 && visible(q('[data-inst="'+args.left+'"]')),'隧道仍按部署方分组');
    click('[data-host="off"]');
    check(visible(q('[data-inst="'+args.off+'"]'))&&!visible(q('[data-inst="'+args.left+'"]')),'停用实例单列');
    click('[data-host="all"]');
  } else if(name==='disabled') {
    await renderView('models',{sub:0});
    await ready();
    click('[data-cap-filter="image"]');
    click('tr[data-rid="'+args.disabled+'"] [data-select]');
    check(q(a+'[data-try]').disabled&&q(a.trim()).innerText.includes('启用该登记'),'停用不允许试用');
    check(q('[data-try="B"]'),'保留 B');
  } else throw Error(name);
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  for (const row of qa('.engine-inst,.repo-row').filter(visible)) {
    const r=row.getBoundingClientRect();
    for (const cell of [...row.cells].filter(visible)) {
      const b=cell.getBoundingClientRect();
      check(b.top>=r.top-1 && b.bottom<=r.bottom+1 && b.right<=r.right+1 && b.left>=r.left-1,'卡片内容必须在边界内 '+row.className);
    }
  }
  const m=window.readPrepView();
  check(!m.errors.length&&!m.spill,'脚本或页面溢出 '+JSON.stringify(m.errors)+' '+m.spill);
  return {name,mode,small:m.under12,spill:m.spill,smallExamples:m.examples};
};
