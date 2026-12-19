"""隔离空库测 Chromium 的视频合成首帧与恢复帧。每种主题首轮单列，随后重复入镜。"""

import argparse
import json
import os
import statistics
from pathlib import Path

from desktop_workspace_browser_check import SCRIPT, TIME, bc, seed

MEASURE = r"""
(async (sid,at,first)=>{
  const open=async (button, selector, target)=>{
    const old=q('.ws video');
    const start=performance.now();
    let mounted, decode, ready, frame, pts, alreadyDecoded=false;
    const observer=new MutationObserver(()=>{
      const video=q(selector);
      if(!video)return;
      observer.disconnect();
      mounted=performance.now();
      if(video.readyState>=2 && !video.seeking && Math.abs(video.currentTime-target)<1/24){
        alreadyDecoded=true;
        decode=mounted;
        requestAnimationFrame(()=>{frame=performance.now();pts=video.currentTime});
        return;
      }
      video.addEventListener('loadeddata',()=>{decode=performance.now()},{once:true});
      const onframe=(now,meta)=>{
        if(Math.abs(meta.mediaTime-target)<1/24){
          frame=performance.now();pts=meta.mediaTime;
        }else video.requestVideoFrameCallback(onframe);
      };
      video.requestVideoFrameCallback(onframe);
    });
    observer.observe(q('#view-root'),{childList:true});
    q(button).click();
    await until(()=>visible(q(selector))&&visible(q('.ws [data-play]'))
      &&!q('.ws [data-play]').disabled&&q(selector).readyState>=2&&!q(selector).seeking
      &&Math.abs(q(selector).currentTime-target)<1/24);
    ready=performance.now();
    await until(()=>frame);
    const video=q(selector);
    if(Math.abs(video.currentTime-target)>=1/24)throw Error('播放器定位偏移');
    const times=[mounted,decode,ready,frame].map(t=>Math.round(t-start));
    return {reused:old===video,alreadyDecoded,mount:times[0],decoded:times[1],ready:times[2],frame:times[3],pts};
  };
  const sel='.ws-board [data-shot="'+sid+'"]';
  const desk=await open(sel,'[data-workspace=shot] video',first?0:at);
  const v=q('.ws video'), source=v.src;
  if(first){
    v.currentTime=at;
    await until(()=>!v.seeking&&Math.abs(v.currentTime-at)<1/24);
  }
  const review=await open('[data-review]','[data-workspace=review] video',at);
  if(!v.paused||source!==q('.ws video').src||qa('video').length!==1) throw Error('交接文件不符');
  if(q('.ws video').currentTime<at-1/24)throw Error('审核丢帧');
  q('[data-board]').click();
  await until(()=>visible(q(sel)));
  if(v.hasAttribute('src')||v.isConnected||q('video')||q(sel)!==document.activeElement)throw Error('返回分镜墙失败');
  return {desk,review};
})
"""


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
        trials = []
        for i in range(count + 1):
            try:
                if restart and i:
                    bc.P.click(c, "[data-exit]")
                    assert bc.wait_for(c, "visible(q('[data-desktop-start]'))")
                    bc.P.click(c, "[data-desktop-start]")
                    assert bc.wait_for(c, "qa('.ws-card').length===6")
                row = c.eval(f"{MEASURE}({sid},{TIME},{json.dumps(i == 0 or restart)})")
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
    with bc.isolated_browser(SCRIPT, frontend=args.frontend) as (c, token):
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
