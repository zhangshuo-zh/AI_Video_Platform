// All repair comparisons use half-open source coordinates. Bound canvas memory on Safari.
export function drawRepairCrop(canvas,image,[left,top,right,bottom]){
  const w=right-left,h=bottom-top,scale=Math.min(3,1200/Math.max(w,h));
  canvas.width=Math.max(1,Math.round(w*scale));
  canvas.height=Math.max(1,Math.round(h*scale));
  canvas.getContext('2d').drawImage(image,left,top,w,h,0,0,canvas.width,canvas.height);
  canvas.dataset.loaded='true';
}

export async function repairImage(blob,{width,height}){
  const url=URL.createObjectURL(blob), image=new Image();
  try{
    image.src=url;
    await image.decode();
    if(image.naturalWidth!==width||image.naturalHeight!==height)throw Error('预览尺寸与核验结果不同，请检查图片方向。');
    return image;
  }finally{URL.revokeObjectURL(url);}
}

// Map a click through object-fit:contain into the displayed source rectangle.
export function containedPoint(event,[l,t,r,b]){
  const frame=event.currentTarget.getBoundingClientRect();
  const scale=Math.min(frame.width/(r-l),frame.height/(b-t));
  if(!(scale>0))return null;
  const x=(l+r)/2+(event.clientX-frame.left-frame.width/2)/scale;
  const y=(t+b)/2+(event.clientY-frame.top-frame.height/2)/scale;
  return x>=l&&x<r&&y>=t&&y<b?[x,y]:null;
}

function difference(before,after,output){
  const {width,height}=before;
  output.width=width;
  output.height=height;
  const pixels=canvas=>canvas.getContext('2d').getImageData(0,0,width,height);
  const a=pixels(before),b=pixels(after);
  for(let i=0;i<a.data.length;i++){
    if(i%4!==3)a.data[i]=Math.abs(a.data[i]-b.data[i])*5;
  }
  output.getContext('2d').putImageData(a,0,0);
}

export function repairViews(panel,images,{width,height,box}){
  const [x,y,r,b]=box;
  const pad=Math.max(12,Math.round(Math.max(r-x,b-y)*.15));
  const views={
    bounds:box,full:[0,0,width,height],
    context:[Math.max(0,x-pad),Math.max(0,y-pad),Math.min(width,r+pad),Math.min(height,b+pad)],
  };
  const zoom=panel.querySelector('[data-pair-zoom]'), mode=panel.querySelector('[data-pair-layer]');
  const [before,after,details]=panel.querySelectorAll('canvas');
  const span=Math.min(120,Math.max(16,Math.round(Math.max(r-x,b-y)/3)));
  const clamp=(n,max)=>Math.max(0,Math.min(n,max));
  function focusAt(cx,cy){
    const l=clamp(Math.round(cx-span/2),width-span),t=clamp(Math.round(cy-span/2),height-span);
    views.focus=[l,t,l+span,t+span];
  }
  focusAt((x+r)/2,(y+b)/2);
  function draw(){
    const rect=views[zoom.value];
    drawRepairCrop(before,images[0],rect);
    drawRepairCrop(after,images[1],rect);
    if(mode.value==='mask')drawRepairCrop(details,images[2],rect);
    else difference(before,after,details);
    const label=mode.selectedOptions[0].textContent;
    details.previousElementSibling.textContent=label;
    details.setAttribute('aria-label',label);
  }
  function magnify(cx,cy){
    focusAt(cx,cy);
    zoom.value='focus';
    draw();
  }
  for(const canvas of [before,after,details]){
    // object-fit:contain can leave blank space on either axis. Ignore clicks in the bars.
    canvas.onclick=e=>{
      const point=containedPoint(e,views[zoom.value]);
      if(point)magnify(...point);
    };
    canvas.onkeydown=e=>{
      const move={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0],Enter:[0,0],' ':[0,0]};
      if(!Object.hasOwn(move,e.key))return;
      e.preventDefault();
      const [dx,dy]=move[e.key],[l,t]=views.focus;
      magnify(l+span*(.5+dx/4),t+span*(.5+dy/4));
    };
  }
  zoom.onchange=mode.onchange=draw;
  draw();
}
