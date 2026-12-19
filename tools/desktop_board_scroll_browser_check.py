"""固定侧栏下检查深列表回位。仅在临时浏览器扩展列表响应，不生成额外作业。"""

import os
import time
import production_browser_check as bc
from desktop_workspace_browser_check import SCRIPT, seed
from view_density_browser_check import MEASURE


def main():
    os.environ["FASTVIDEO_PILOT_DESKTOP_WORKSPACE"] = "1"
    with bc.isolated_browser(SCRIPT) as (c, token):
        _, _, rows = seed(token)
        sid, _ = rows[3]
        c.cmd("Page.bringToFront")
        bc.viewport(c, 1710, 984)
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        assert bc.wait_for(c, "Boolean(q('[data-desktop-start]'))", timeout=8) is True
        assert (
            c.eval("""(async()=>{
          const {api}=await import('/js/api.js');
          const shots=api.shots;
          api.shots=async(...a)=>{
            const rows=await shots(...a);
            const prefix=Array.from({length:194},(_,i)=>({...rows[0],id:8100+i,seq:i+7,summary:'回归样本 '+(i+7)}));
            return [...prefix,...rows];
          };
          q('[data-desktop-start]').click();return true;
        })()""")
            is True
        )
        assert bc.wait_for(c, "qa('.ws-card').length===200") is True
        print("200 镜，64 项筛选往返")
        raw = c.eval("""(async()=>{
          const delays=[];
          for(let i=0;i<64;i++) {
            const start=performance.now(); setValue('[data-query]',i%2?'':'回眸');
            await new Promise(requestAnimationFrame);
            delays.push(Math.round(performance.now()-start));
          }return delays.sort((a,b)=>a-b)
        })()""")
        assert len(raw) == 64
        print("输入事件到下一帧 p95 (ms)", raw[60])
        for w, h in ((1710, 984), (1280, 720), (1440, 900), (1024, 720), (2560, 1320)):
            bc.viewport(c, w, h)
            c.eval("document.documentElement.dataset.sidebar='pinned';true")
            time.sleep(0.15)
            sel = f'.ws-card[data-shot="{sid}"]'
            before = c.eval(
                f"""(()=>{{const b=q('{sel}'),s=q('.ws-scroll');b.scrollIntoView({{block:'center'}});return s.scrollTop}})()"""
            )
            assert before > 0, before
            bc.P.click(c, sel)
            assert (
                bc.wait_for(
                    c,
                    "Boolean(q('.ws [data-play]')&&!q('.ws [data-play]').disabled)",
                    timeout=10,
                )
                is True
            )
            desk = c.eval(MEASURE)
            assert not desk["errors"] and desk["spill"] <= 2
            bc.P.click(c, "[data-review]")
            assert (
                bc.wait_for(
                    c,
                    "Boolean(q('[data-workspace=review] [data-play]')&&!q('.ws [data-play]').disabled)",
                    timeout=10,
                )
                is True
            )
            review = c.eval(MEASURE)
            assert not review["errors"] and review["spill"] <= 2
            bc.P.click(c, "[data-board]")
            assert bc.wait_for(c, "qa('.ws-card').length===200") is True
            after = c.eval("q('.ws-scroll').scrollTop")
            print(w, h, before, after, desk["spill"], review["spill"], flush=True)
            assert abs(before - after) <= 1
            assert c.eval(f"document.activeElement===q('{sel}')") is True
        c.eval("window.dispatchEvent(new CustomEvent('app:unauthorized'));true")
        assert bc.wait_for(c, "!q('[data-workspace]') && !q('#gate').hidden")
        print("PASS 会话失效后退出工作区")


if __name__ == "__main__":
    main()
