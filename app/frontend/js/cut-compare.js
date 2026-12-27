import { frameUrl } from './ui/media-url.js';

/** 默认先看两份资产的封面，也允许对照同一资产的不同形态或用途。 */
export function comparisonItems(assets, coverOf) {
  const covers = [], other = [];
  for (const asset of assets) {
    const cover = coverOf(asset);
    let chosen = false;
    for (const image of asset.readiness.images) {
      const url = frameUrl(image.path);
      if (!url) continue;
      const main = !chosen && url === cover;
      (main ? covers : other).push({asset, url, label:image.name + ' · ' + image.label});
      chosen ||= main;
    }
  }
  return covers.concat(other);
}

export function compareCovers(opener, assets, coverOf, signal) {
  compareImages(opener, comparisonItems(assets,coverOf), signal);
}

/** 调用方提供经过校验的本地原图或作业产物地址，不依赖资产 ID 区分同组图片。 */
export function compareImages(opener, items, signal, title = '参考图对照') {
  const host = opener.closest('.lib-assets,.ac-page,.creation-room');
  if (!host || signal.aborted || items.length < 2 || host.querySelector('dialog.cc')) return;
  const dialog = document.createElement('dialog');
  dialog.className = 'cc';
  dialog.setAttribute('aria-labelledby','cc-title');
  dialog.innerHTML = `<header><h2 id="cc-title">参考图对照</h2>
    <div class="cc-modes"><button class="btn sm" type="button" aria-pressed="true" data-pair>并排</button>
    <button class="btn sm" type="button" aria-pressed="false" data-wipe>滑动</button></div>
    <button class="btn sm" autofocus data-close type="button">关闭</button></header>
    <div class="cc-picks"><label>A <select aria-label="参考图 A"></select></label>
      <button type="button" data-swap class="btn sm" aria-label="交换参考图">交换</button>
      <label>B <select aria-label="参考图 B"></select></label></div>
    <div class="cc-film"><figure></figure><figure></figure></div>
    <label class="cc-adjust" hidden>分界位置<input type="range" aria-label="分界位置" min="0" max="100" value="50"></label>
    <p role="status" class="cc-hint"></p>`;
  dialog.querySelector('#cc-title').textContent = title;
  const q = sel => dialog.querySelector(sel);
  const controls = [...dialog.querySelectorAll('select')];
  const film = q('.cc-film'), slider = q('input');
  const layers = [...film.children];
  let pair = [0,1];
  function draw() {
    pair.forEach((index,side) => {
      const {asset,url,label}=items[index];
      controls[side].selectedIndex=index;
      const layer=layers[side];
      if (layer.dataset.index===String(index)) return;
      layer.dataset.index=String(index);
      layer.dataset.id=String(asset.id);
      const image=new Image();
      image.alt=asset.name+' · '+label;
      image.decoding='async';
      const tip=document.createElement('span');
      tip.textContent='正在读取…';
      image.onload=()=>tip.remove();
      image.onerror=()=>{image.remove();tip.textContent='原图暂不可用，请更换图片';};
      layer.replaceChildren(tip,image);
      image.src=url;
    });
    q('.cc-hint').textContent=pair.map((i,j)=> (j?'B　':'A　')+items[i].asset.name+' · '+items[i].label).join('　 /　 ');
  }
  function wipe(on) {
    film.classList.toggle('wipe',on);
    q('[data-pair]').setAttribute('aria-pressed', String(!on));
    q('[data-wipe]').setAttribute('aria-pressed', String(on));
    q('.cc-adjust').hidden=!on;
  }
  controls.forEach((select,side)=>{
    items.forEach(({asset,label},i)=>select.add(new Option(asset.name+' · '+label+' · #'+asset.id,String(i))));
    select.onchange=()=>{
      const chosen=select.selectedIndex;
      if (chosen===pair[1-side]) pair.reverse();
      else pair[side]=chosen;
      draw();
    };
  });
  q('[data-swap]').onclick=()=>{pair.reverse();draw();};
  q('[data-pair]').onclick=()=>wipe(false);
  q('[data-wipe]').onclick=()=>wipe(true);
  slider.oninput=()=>film.style.setProperty('--split',slider.value+'%');
  slider.oninput();
  // 横向拖动图像与原生滑块共用一个值，垂直手势留给浏览器。
  function drag(event) {
    const rect=film.getBoundingClientRect();
    slider.value=String(Math.round(100*(event.clientX-rect.left)/rect.width));
    slider.oninput();
  }
  film.addEventListener('dragstart',event=>event.preventDefault());
  film.onpointerdown=event=>{
    if (!event.isPrimary || event.button!==0 || !film.classList.contains('wipe')) return;
    film.setPointerCapture(event.pointerId);
    drag(event);
  };
  film.onpointermove=event=>{
    if (film.hasPointerCapture(event.pointerId)) drag(event);
  };
  film.onpointerup=event=>{
    if (film.hasPointerCapture(event.pointerId)) film.releasePointerCapture(event.pointerId);
  };
  const stop=()=>{dialog.close();dialog.remove();};
  q('[data-close]').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>{
    signal.removeEventListener('abort',stop);
    dialog.remove();
    if (!signal.aborted && opener.isConnected) opener.focus({preventScroll:true});
  },{once:true});
  signal.addEventListener('abort',stop,{once:true});
  host.append(dialog);
  draw();
  dialog.showModal();
}
