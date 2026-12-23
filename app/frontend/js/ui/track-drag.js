/** 已选片段沿时间轴平移。游标的位移按轨道实际宽度换算，缩放、滚动都不改时长。
 * 只给出草稿值。松开后调用者重画，取消或丢失捕获时还原。
 */
export function bindTrackDrag(root, selector, rangeFor, apply, signal) {
  let drag=null;
  function cancel() {
    if (!drag) return;
    const {button,id}=drag;
    drag=null;
    button.style.removeProperty('transform');
    if (button.hasPointerCapture(id)) button.releasePointerCapture(id);
  }
  signal.addEventListener('abort',cancel,{once:true});
  root.addEventListener('pointerdown',e=>{
    const button=e.target.closest(selector);
    if (drag || !button || e.button!==0 || !e.isPrimary) return;
    const range=rangeFor(button);
    if (!range || range.max<range.min) return;
    button.setPointerCapture(e.pointerId);
    drag={button,range,x:e.clientX,id:e.pointerId,px:button.parentElement.getBoundingClientRect().width/range.total};
  },{signal});
  root.addEventListener('pointermove',e=>{
    if (e.pointerId!==drag?.id) return;
    const {range,x,px}=drag;
    if (Math.abs(e.clientX-x)<4 && drag.value==null) return;
    drag.value=Math.max(range.min,Math.min(range.max,range.start+Math.round((e.clientX-x)/px)));
    drag.button.style.transform=`translateX(${(drag.value-range.start)*px}px)`;
  },{signal});
  root.addEventListener('pointerup',e=>{
    if (e.pointerId!==drag?.id) return;
    const {button,range,value}=drag;
    cancel();
    if (value!=null && value!==range.start) apply(button,value);
  },{signal});
  for (const ev of ['lostpointercapture','pointercancel']) {
    root.addEventListener(ev,e=>{ if (drag?.id===e.pointerId) cancel(); },{signal});
  }
}
