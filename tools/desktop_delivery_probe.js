// 详情页和实际包号都必须命中，防止同名文案把另一个版本误当成功。
window.probePreparation = async (args,name,mode) => {
  const {renderView} = await import('/js/router.js');
  const {version, first, d1, d2} = args;
  const check=(value,note)=>{ if (!value) throw Error(note) };
  const click=s=>{const el=q(s);check(visible(el)&&!el.disabled,'不能点击 '+s);el.click();};
  const build='[data-ship-build]', screen='.ship-screen video';
  const wait = async id=>until(()=>Number(q('[data-ship]')?.dataset.ship)===id &&
    !!q('[data-ship-list] [data-batch]') && !q('[data-ship-refresh]').disabled);
  for(let t=0;t<3&&document.documentElement.dataset.theme!==mode;t++) click('.topbar [data-theme-toggle]');
  check(document.documentElement.dataset.theme===mode,'主题');
  const result={name,mode};
  switch(name) {
    case 'origin':
      await renderView('composition',{sub:0,param:version});
      await until(()=>q('[data-go-delivery]'));
      click('[data-go-delivery="'+version+'"]');
      await wait(version);
      await until(()=>q(screen)?.readyState>=2);
      check(q(screen).playsInline&&q(screen).src.includes('/jobs/'+args.job+'/'),'成片与交付视频同版');
      check(!q(build).disabled && !q('[name=older]'),'新签互认与质检');
      check(q('[name=subtitles][value=srt]').checked && !!q('[name=stems][value=dialogue]'),'随包字幕和对白');
      q(screen).currentTime=7.2;
      await until(()=>!q(screen).seeking && q('[data-sub-preview]').textContent.includes('等一下'));
      result.picture=geometry(screen);
      break;
    case 'inspect':
      click('[data-quality-open]');
      await until(()=>visible(q('[data-dq-section=picture]')));
      check(q('#dq-title').parentElement.textContent.includes('v2')&&qa('[data-dq-section]').length>=6,'v2 质检报告');
      break;
    case 'options':
      click('[data-dq-close]');
      await wait(version);
      click('[name=profiles][value=portrait]');
      click('[name=subtitles][value=vtt]');
      click('[name=mix]');
      click('[name=stems][value=music]');
      check(q('[data-ship-estimate]').textContent.includes('6 份媒体'),'实时核对清单数量');
      break;
    case 'archive': {
      const batch='[data-batch="'+d2+'"]';
      check(q(batch+' [data-ship-download]').getAttribute('href')==='/api/deliveries/'+d2+'/package.zip','D02 精确下载地址');
      check(!q('[data-batch="'+d1+'"] [data-ship-download]'),'旧版先选来源');
      click(batch+' summary');
      check(q(batch+' .ship-proof').innerText.includes('video/review.mp4') && q(batch+' summary').textContent.includes('第 4 镜'),'历史变化定位');
      q(batch).scrollIntoView({block:'start'});
      break;
    }
    case 'earlier':
      click('[data-batch="'+d1+'"] [data-ship-version="'+first+'"]');
      await wait(first);
      check(q(build).disabled && !!q('[name=older]'),'历史版本必须先确认');
      check(q('[data-ship-next]').textContent.includes('需在交付设置中确认') &&
        !q('[data-ship-next]').textContent.includes('可打包'),'历史版不得提前宣称可打包');
      click('[name=older]');
      check(q('[data-ship-next]').textContent.includes('本版可打包'),'明确确认后更新打包提示');
      check(!q(build).disabled && q('[data-ship-download]').dataset.shipDownload==d1,'确认历史版本后可打包');
      break;
    case 'review':
      click('[data-ship-review]');
      await until(()=>q('[data-return-composition]'));
      check(Number(q('[data-return-composition]').dataset.returnComposition)===first,'v1 审核');
      click('[data-go-delivery="'+first+'"]');
      await wait(first);
      check(q(build).disabled,'重新进入历史版本要再次确认');
      break;
    case 'progress':
      click('[data-progress]');
      await until(()=>visible(q('#panel-deliver')));
      click('#panel-deliver [data-stage-action=deliver]');
      await wait(version);
      check(!q(build).disabled,'工作台按集直达最新交付版');
      window.scrollTo(0,0);
      break;
    default: throw Error(name);
  }
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const m=window.readPrepView();
  check(!m.errors.length&&!m.spill,'脚本或页面溢出 '+JSON.stringify(m.errors)+' '+m.spill);
  return {...result,small:m.under12,spill:m.spill};
};
window.prepareShipment=()=>{
  for(const input of qa('.ship-form input[type=checkbox]')) if (!input.checked) input.click();
  q('.ship-form [name=label]').value='完整交付';
  q('[data-ship-build]').click();
};
