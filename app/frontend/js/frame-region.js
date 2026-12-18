/** 以画面本身为准的千分比选框。指针、键盘和预览共用左上至右下的边界。 */
import { pictureBox } from './video-frames.js';

const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
const fit = ([l, t, r, b], dx, dy) => {
  dx = clamp(dx, -l, 1000-r);
  dy = clamp(dy, -t, 1000-b);
  return [l+dx, t+dy, r+dx, b+dy];
};
export const centerBox = () => [250, 100, 750, 900];

function point(img, event) {
  const box = pictureBox(img);
  if (!box) return null;
  return [clamp(Math.round((event.clientX-box.left)*1000/box.width), 0, 1000),
    clamp(Math.round((event.clientY-box.top)*1000/box.height), 0, 1000)];
}

export function drawRegion(canvas, img, [l, t, r, b]) {
  if (!img?.naturalWidth) return;
  const x = v => Math.floor(v * img.naturalWidth / 1000);
  const y = v => Math.floor(v * img.naturalHeight / 1000);
  canvas.width = Math.max(1, x(r)-x(l));
  canvas.height = Math.max(1, y(b)-y(t));
  canvas.getContext('2d').drawImage(img, x(l), y(t), canvas.width, canvas.height,
    0, 0, canvas.width, canvas.height);
}

export function bindRegion(stage, canvas, onChange) {
  const img = stage.querySelector('img'), border = stage.querySelector('span');
  let box = centerBox(), drag = null;
  function paint() {
    const [l, t, r, b] = box;
    Object.assign(border.style, { left: l/10+'%', top: t/10+'%', width: (r-l)/10+'%', height: (b-t)/10+'%' });
    stage.setAttribute('aria-description', `左 ${l/10}% 上 ${t/10}% 宽 ${(r-l)/10}% 高 ${(b-t)/10}%`);
    drawRegion(canvas, img, box);
  }
  function set(next) {
    box = [...next];
    paint();
  }
  function move(e, final) {
    if (!drag || drag.id !== e.pointerId || stage.disabled) return;
    const pt = point(img, e);
    if (!pt) return;
    const [x, y] = pt, { start: [a, b], original: [l, t, r, bottom] } = drag;
    if (Math.abs(x-a) >= 60 && Math.abs(y-b) >= 60) {
      set([Math.min(a,x), Math.min(b,y), Math.max(a,x), Math.max(b,y)]);
    } else if (final) set(fit(drag.original, Math.round(x-(l+r)/2), Math.round(y-(t+bottom)/2)));
  }
  stage.onpointerdown = e => {
    if (stage.disabled || e.button !== 0 || drag) return;
    const start = point(img, e);
    if (!start) return;
    drag = { start, id: e.pointerId, original: box };
    stage.setPointerCapture(e.pointerId);
  };
  stage.onpointermove = e => move(e, false);
  stage.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    move(e, true);
    drag = null;
  };
  stage.onlostpointercapture = e => {
    if (drag?.id === e.pointerId) { set(drag.original); drag = null; }
  };
  stage.onkeydown = e => {
    const delta = { ArrowLeft: [-10,0], ArrowRight: [10,0], ArrowUp: [0,-10], ArrowDown: [0,10] }[e.key];
    if (!delta) return;
    e.preventDefault();
    const [l,t,r,b] = box;
    set(e.shiftKey ? [l,t,clamp(r+delta[0],l+60,1000),clamp(b+delta[1],t+60,1000)] : fit(box, ...delta));
  };
  img.onload = () => { paint(); onChange(); };
  return {
    set, get: () => [...box],
    ready: () => !!img.naturalWidth && img.complete,
    source(url) {
      drag = null;
      img.removeAttribute('src');
      canvas.width = 1;
      canvas.height = 1;
      if (url) img.src = url;
      paint();
    },
  };
}
