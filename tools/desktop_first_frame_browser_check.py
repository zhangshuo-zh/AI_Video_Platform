"""隔离空库测 Chromium 的视频合成首帧与恢复帧。每种主题首轮单列，随后重复入镜。"""

import argparse
import base64
import json
import os
import statistics
from contextlib import closing
from io import BytesIO
from pathlib import Path

from desktop_workspace_browser_check import SCRIPT, TIME, bc, seed

# 每次只测一次跳转。分开测工作台和审核，便于在跳转间从 Chromium 合成表面取证。
MEASURE = r"""
(async (sid,at,first,review,seekSource)=>{
  const card='.ws-board [data-shot="'+sid+'"]';
  const selector=review?'[data-workspace=review] video':'[data-workspace=shot] video';
  const old=q('.ws video'), source=old?.src;
  const target=first && !review ? 0 : at;
  const start=performance.now();
  const matches=pts=>Math.abs(pts-target)<1/24 && Math.round(pts*24)===Math.round(target*24);
  const readyAt=(v,t)=>v && !v.error && v.readyState>=2 && !v.seeking
    && Math.abs(v.currentTime-t)<1/24;
  const timestamp=v=>{
    const current=new VideoFrame(v);
    try { return current.timestamp/1e6; } finally { current.close(); }
  };
  const paint=()=>new Promise(requestAnimationFrame);
  const rect=(v,picture=false)=>{
    const r=v.getBoundingClientRect();
    const scale=Math.min(r.width/v.videoWidth,r.height/v.videoHeight);
    const dx=picture?(r.width-v.videoWidth*scale)/2:0;
    const dy=picture?(r.height-v.videoHeight*scale)/2:0;
    const x=Math.ceil(r.left+dx), y=Math.ceil(r.top+dy);
    return {x,y,width:Math.floor(r.right-dx)-x,height:Math.floor(r.bottom-dy)-y,scale:1};
  };
  // 先由调用方截取首帧，再手动定位。不能拿第 47 帧的截图证明第 0 帧可见。
  if(seekSource){
    const v=q(selector);
    if(!v?.paused || v.currentSrc!==seekSource || !readyAt(v,0) || Math.round(timestamp(v)*24)!==0)
      throw Error('首帧取证期间播放器发生变化');
    v.currentTime=at;
    await until(()=>readyAt(v,at) && Math.round(timestamp(v)*24)===Math.round(at*24));
    await paint();
    if(!v.paused || q(selector)!==v || v.currentSrc!==seekSource || !readyAt(v,at)
       || Math.round(timestamp(v)*24)!==Math.round(at*24))throw Error('手动定位对照帧错误');
    return rect(v);
  }
  let video, mounted, decode, frame, pts, callback, animation, alreadyDecoded=false;
  const callbacks=[];
  // preparePreview 在工作台查询期间便给脱离文档的 video 赋值。首帧只送一次，
  // 挂载时 readyState 尚未更新也可能已经错过它。只在首次进镜时提前订阅。
  const previews=new Map();
  const proto=HTMLVideoElement.prototype;
  const ownSrc=Object.getOwnPropertyDescriptor(proto,'src');
  const watchPreview=first && !review;
  const subscribe=()=>{
    const src=ownSrc || Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype,'src');
    Object.defineProperty(proto,'src',{...src,set(value){
      const old=previews.get(this);
      if(old){
        this.cancelVideoFrameCallback(old.id);
        previews.delete(this);
      }
      src.set.call(this,value);
      if(this.isConnected || !this.src)return;
      const item={source:this.src};
      previews.set(this,item);
      item.id=this.requestVideoFrameCallback((_,meta)=>{
        if(this.currentSrc===item.source)item.pts=meta.mediaTime;
      });
    }});
  };
  const ondata=()=>{decode=performance.now()};
  const onframe=(now,meta)=>{
    callbacks.push(meta.mediaTime);
    if(matches(meta.mediaTime)){
      frame=performance.now();
      pts=meta.mediaTime;
    }else callback=video.requestVideoFrameCallback(onframe);
  };
  const observer=new MutationObserver(()=>{
    video=q(selector);
    if(!video)return;
    observer.disconnect();
    mounted=performance.now();
    alreadyDecoded=readyAt(video,target);
    if(alreadyDecoded){
      decode=mounted;
      animation=requestAnimationFrame(()=>{frame=performance.now()});
      return;
    }
    video.addEventListener('loadeddata',ondata,{once:true});
    callback=video.requestVideoFrameCallback(onframe);
  });
  observer.observe(q('#view-root'),{childList:true});
  let ready, method, deadline;
  try {
    if(watchPreview)subscribe();
    q(review?'[data-review]':card).click();
    await until(()=>video===q(selector) && readyAt(video,target) && visible(video) && visible(q('.ws [data-play]')));
    ready=performance.now();
    deadline=ready+6000;
    // 第 0 帧回调与续订之间若已送出目标帧，暂停的视频不会再送下一帧。
    // 只允许这一种竞态走合成表面比对。无回调、其他错帧仍按原超时失败。
    let paints=0;
    const preview=previews.get(video);
    let usedPreview=false;
    await until(()=>{
      if(frame)return true;
      // 不把离屏解码时间当可见首帧。只有同一节点、同源、真实的目标帧通知
      // 才能补上挂载后漏掉的事件，画面时间戳和播放控件仍逐一验证。
      if(!alreadyDecoded && !callbacks.length && preview && matches(preview.pts)
          && video.src===preview.source && video.currentSrc===preview.source && video.paused){
        usedPreview=true;
        callbacks.push(preview.pts);
        pts=preview.pts;
        frame=performance.now();
        return true;
      }
      if(first || review || callbacks.length!==1 || callbacks[0]!==0)return false;
      return ++paints>=3 && video.paused && readyAt(video,target) && matches(timestamp(video));
    });
    method=alreadyDecoded?'mounted':usedPreview?'preload':frame?'callback':'surface';
    const actual=timestamp(video);
    pts??=actual;
    if(!readyAt(video,target) || !visible(video) || q(selector)!==video || !matches(pts) || !matches(actual)
       || !visible(q('.ws [data-play]')))throw Error('播放器定位或视频帧偏移');
  }catch(e){
    throw Error(JSON.stringify({target,callbacks,preview:previews.get(video)?.pts??null,ready:!!ready,selector,readyState:video?.readyState,
      time:video?.currentTime,seeking:video?.seeking,paused:video?.paused})+' '+e);
  }finally{
    if(watchPreview){
      if(ownSrc)Object.defineProperty(proto,'src',ownSrc);
      else delete proto.src;
      for(const [candidate,item] of previews)candidate.cancelVideoFrameCallback(item.id);
    }
    observer.disconnect();
    video?.removeEventListener('loadeddata',ondata);
    if(callback!==undefined)video.cancelVideoFrameCallback(callback);
    if(animation!==undefined)cancelAnimationFrame(animation);
  }
  const ms=t=>Math.round(t-start);
  const row={reused:old===video,alreadyDecoded,mount:ms(mounted),decoded:ms(decode??ready),
    ready:ms(ready),frame:frame?ms(frame):null,pts,method,callbacks};
  if(review){
    if(!old.paused||source!==video.src||qa('video').length!==1)throw Error('交接文件不符');
    if(video.currentTime<at-1/24)throw Error('审核丢帧');
    q('[data-board]').click();
    await until(()=>visible(q(card)));
    if(video.hasAttribute('src')||video.isConnected||q('video')||q(card)!==document.activeElement)
      throw Error('返回分镜墙失败');
  }else if(first){
    await paint();
    if(q(selector)!==video || !video.paused || !readyAt(video,0) || !matches(timestamp(video)))
      throw Error('首帧取证位置错误');
    // object-fit:contain 的实际画面与解码帧对照，忽略播放器边带，允许素材真实黑场。
    const canvas=document.createElement('canvas');
    canvas.width=160;
    canvas.height=90;
    const ctx=canvas.getContext('2d');
    ctx.imageSmoothingQuality='high';
    ctx.drawImage(video,0,0,canvas.width,canvas.height);
    row.decodedImage=canvas.toDataURL().split(',')[1];
    row.clip=rect(video,true);
    row.source=video.currentSrc;
    row.deadline=deadline;
  }else if(method==='surface'){
    if(!video.paused || !readyAt(video,at) || Math.round(timestamp(video)*24)!==Math.round(at*24))
      throw Error('合成画面取证位置错误');
    Object.assign(row,{clip:rect(video),source:video.currentSrc,start,deadline});
  }
  return row;
})
"""


def check_first_picture(c, desk, clip):
    from PIL import Image, ImageChops, ImageStat

    def sample(png):
        with Image.open(BytesIO(base64.b64decode(png))) as image:
            return image.convert("RGB").resize((16, 9), Image.Resampling.BOX)

    actual = c.cmd("Page.captureScreenshot", format="png", fromSurface=True, clip=clip)["data"]
    delta = ImageChops.difference(sample(actual), sample(desk.pop("decodedImage")))
    # 两条缩放与色彩转换路径不保证逐像素相等。只检出明显遮挡，帧号另行严格核对。
    error = max(ImageStat.Stat(delta).mean)
    assert error <= 12, f"首帧合成画面与解码画面不一致，通道平均差最大 {error:.2f}"
    assert c.eval("performance.now()") <= desk.pop("deadline"), "首帧合成画面核验超时"


def measure(c, sid, first, reference):
    desk = c.eval(f"{MEASURE}({sid},{TIME},{json.dumps(first)},false)")
    clip = desk.pop("clip", None)
    source = desk.pop("source", None)
    if first:
        assert source and clip["width"] > 0 and clip["height"] > 0, "首帧不可见"
        check_first_picture(c, desk, clip)
        clip = c.eval(f"{MEASURE}({sid},{TIME},true,false,{json.dumps(source)})")
    if reference is None or desk["method"] == "surface":
        assert clip["width"] > 0 and clip["height"] > 0 and source, "工作台视频不可见"
        # 同一主题首轮从零手动定位，作为后续自动恢复的独立对照。PNG 无损且仅截播放器。
        image = c.cmd("Page.captureScreenshot", format="png", fromSurface=True, clip=clip)["data"]
        assert image, "未取得工作台合成画面"
        if reference is None:
            assert first, "缺少手动定位的对照帧"
            reference = (source, clip, image)
        else:
            assert (source, clip, image) == reference, "恢复画面与手动定位帧不一致"
        if desk["method"] == "surface":
            observed = c.eval("performance.now()")
            assert observed <= desk.pop("deadline"), "合成画面核验超时"
            desk["frame"] = round(observed - desk.pop("start"))
    review = c.eval(f"{MEASURE}({sid},{TIME},false,true)")
    return {"desk": desk, "review": review}, reference


def run(c, sid, count, *, baseline=False, restart=False):
    c.cmd("Page.bringToFront")
    c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
    bc.viewport(c, 1710, 984)
    c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
    assert bc.wait_for(c, "visible(q('[data-desktop-start]'))")
    results = {}
    for theme in ("day", "night"):
        if c.eval("document.documentElement.dataset.theme") != theme:
            bc.P.click(c, ".topbar [data-theme-toggle]")
        assert c.eval("document.documentElement.dataset.theme") == theme
        bc.P.click(c, "[data-desktop-start]")
        assert bc.wait_for(c, "qa('.ws-card').length===6")
        reference = None
        trials = []
        for i in range(count + 1):
            try:
                if restart and i:
                    bc.P.click(c, "[data-exit]")
                    assert bc.wait_for(c, "visible(q('[data-desktop-start]'))")
                    bc.P.click(c, "[data-desktop-start]")
                    assert bc.wait_for(c, "qa('.ws-card').length===6")
                row, reference = measure(c, sid, i == 0 or restart, reference)
            except Exception:
                print(
                    i,
                    c.eval(
                        "[window.__errs,location.hash,q('#view-root').innerText.slice(0,300),qa('video').map(v=>[v.readyState,v.currentTime,v.error?.message,v.seeking]) ]"
                    ),
                )
                raise
            assert row and not c.eval("window.__errs"), (row, c.eval("window.__errs"))
            if not baseline:
                assert row["review"]["reused"] and not row["desk"]["reused"], row
            trials.append(row)
        results[theme] = trials
        for k in ("desk", "review"):
            print(
                theme,
                k,
                "surface checks",
                sum(row[k]["method"] == "surface" for row in trials),
                "first",
                trials[0][k],
                "medians",
                {
                    m: statistics.median(row[k][m] for row in trials[1:])
                    for m in ("mount", "decoded", "ready", "frame")
                },
                flush=True,
            )
        bc.P.click(c, "[data-exit]")
        assert bc.wait_for(c, "visible(q('[data-desktop-start]'))")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tide", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--count", type=int, default=15)
    parser.add_argument("--frontend", type=Path)
    parser.add_argument(
        "--restart",
        action="store_true",
        help="每轮新建工作区，从 0 秒测首帧。浏览器进程和磁盘缓存不清空。",
    )
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count 至少为 1")
    os.environ["FASTVIDEO_PILOT_DESKTOP_WORKSPACE"] = "1"
    with bc.isolated_browser(SCRIPT, frontend=args.frontend) as (c, token), closing(c.s):
        _, _, rows = seed(token, args.tide)
        results = run(
            c,
            rows[3][0],
            args.count,
            baseline=bool(args.frontend),
            restart=args.restart,
        )
        if args.report:
            args.report.write_text(json.dumps(results, indent=2))
