"""隔离成片放映、对照与来源交接。两版均由真实 FFmpeg 从本地样片或测试图案合成。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import desktop_workspace_browser_check as cinema
import library_touch_browser_check as lib
import production_browser_check as bc
from desktop_composition_sample import seed_cut

RECORD = (
    lib.RECORD
    + """
const original=window.fetch.bind(window);
window.holdCompare=false;
window.badCut=false;
window.fetch=async(input,init)=>{
  const path=new URL(input.url||input,location.href).pathname;
  const response=await original(input,init);
  if(path.endsWith('/compare') && window.holdCompare){
    window.holdCompare=false;
    await new Promise(resolve=>window.resumeCompare=resolve);
  }
  if(path==='/api/compositions/1' && window.badCut){
    const data=await response.json();
    return new Response(JSON.stringify({...data,episode_id:data.episode_id+1}),{headers:{'Content-Type':'application/json'}});
  }
  return response;
};
window.A=()=>q('#cp-detail-host .cp-video');
window.B=()=>q('[data-fp-b] video');
"""
)


def exercise(frontend=None, old=False, shots=None, classic=False):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
    )
    for key in ["FASTVIDEO_CHECK_VOICES", "FASTVIDEO_CUT_EVIDENCE"]:
        os.environ.pop(key, None)
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        tide = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
        pid, eid, rows = cinema.seed(
            token, tide if shots and (tide / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
        )
        sample = seed_cut(token, pid, eid, rows, with_subtitle=True)
        assert sample["first"] == 1 and sample["version"] == 2
        js = c.eval

        def test(label, cond, timeout=8):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        label,
                        js(
                            """[location.hash,window.__errs,innerWidth,A()?.currentTime,B()?.currentTime,q('[data-fp-info]')?.innerText,q('#sw-review-target video')?.src,q('#sw-review-target video')?.currentTime,q('#view-root')?.innerText.slice(0,460)]"""
                        ),
                    )
                )
            print("通过", label, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, val, event="change"):
            js(
                f"(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(val))};s.dispatchEvent(new Event('{event}',{{bubbles:true}}));}})()"
            )

        def snap(name):
            if shots:
                bc.capture(
                    c,
                    shots,
                    "预览-" + ("改前-" if old else "改后-") + ("经典-" if classic else "") + name,
                    delay=400,
                )

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#composition/0/a2")
        test(
            "两版可选",
            "window.q && A()?.readyState>=2 && q('[data-cut-other]')?.options.length===2 && !!q('[data-cut-summary]')",
            18,
        )
        js("A().muted=true;A().currentTime=8.25")
        test("第4镜定位", "!A().seeking && q('[data-cp-shot]').selectedIndex===3")
        setval("[data-cut-other]", 1)
        test("版本对照第4镜", "!!q('[data-diff-shot=\"4\"]')")
        if shots:
            for w, h, theme in [(1440, 900, "day"), (1280, 800, "night"), (390, 844, "night")]:
                lib.size(c, w, h, theme)
                js("q('.cp-video').scrollIntoView({block:'start'})")
                snap(str(w))
            lib.size(c, 1440, 900)
        if old:
            return

        test(
            "显示来源与帧号",
            """q('[data-fp-source]').dataset.jumpShot==='4' &&
            q('[data-fp-fps]').textContent.includes('199 / 438') &&
            q('.cp-track-seg[aria-current=true]')?.dataset.jumpShot==='4'""",
        )
        click('[data-fp-frame="-1"]')
        test("逐帧定位", "!A().seeking && Math.abs(A().currentTime-197.5/24)<.002", 3)
        click('[data-fp-skip="1"]')
        test(
            "按剪点跳到下一镜",
            "!A().seeking && q('[data-fp-source]').dataset.jumpShot==='5' && q('[data-cp-shot]').selectedIndex===4",
        )
        js("A().currentTime=161/24")
        test(
            "整数帧剪点",
            "!A().seeking && q('[data-fp-source]').dataset.jumpShot==='4' && Math.abs(A().currentTime-161/24)<.0001",
        )
        click('[data-fp-locate="4"]')
        test("定位版本差异", "!A().seeking && Math.abs(A().currentTime-6.709)<.0001")
        setval("[data-fp-seek]", 8250, "input")
        test("按毫秒停帧", "!A().seeking && Math.abs(A().currentTime-8.25)<.002")
        click("[data-fp-compare]")
        pair = """B()?.readyState>=2 && !B().seeking && Math.abs(B().currentTime-8.25)<.015 &&
           !!q('.fp-pair') && q('[data-fp-b] span').innerText.includes("v1") && !A().controls"""
        test("联播同一时间码", pair)
        click("[data-fp-hear=b]")
        test("切声互斥", "A().muted && !B().muted")
        js("q('.fp-view').scrollIntoView({block:'start'})")
        snap("并排")
        click("[data-fp-wipe]")
        setval(".fp-inspect input", 63, "input")
        test("划像裁剪", "getComputedStyle(q('[data-fp-b]')).clipPath.includes('63%')", 3)
        snap("划像")
        for w, h in [
            (2560, 1440),
            (1440, 900),
            (1280, 800),
            (1024, 768),
            (820, 1180),
            (640, 360),
            (390, 844),
            (320, 720),
        ]:
            lib.size(c, w, h, "night" if w in (390, 1280, 820) else "day")
            js("q('.fp-view').scrollIntoView({block:'start'})")
            test(
                f"{w} 放映控件可达",
                """[...document.querySelectorAll('.fp-console button,.fp-console input,.fp-inspect button,.fp-inspect input,.cut-compare button')].every(el=>{
            if(!el.getClientRects().length) return true;
            const r=el.getBoundingClientRect();
            return r.left>=-1 && r.right<=innerWidth+1 && r.width>=25 && el.scrollWidth<=el.clientWidth+1;
            }) && A().getBoundingClientRect().width===B().getBoundingClientRect().width &&
                q('.cp-playhead').getBoundingClientRect().top >= q('.cp-track-head').getBoundingClientRect().bottom""",
            )
            if w in (390, 820):
                snap(f"划像-{w}")
        lib.size(c, 390, 844)
        lib.tap(c, "[data-fp-pair]")
        lib.tap(c, "[data-fp-play]")
        test(
            "双片播放",
            "!A().paused && !B().paused && A().currentTime>8.56 && Math.abs(A().currentTime-B().currentTime)<.1",
        )
        lib.tap(c, "[data-fp-play]")
        test(
            "双片同步暂停",
            "A().paused && B().paused && !B().seeking && Math.abs(A().currentTime-B().currentTime)<.01",
        )
        lib.size(c, 1440, 900)
        js("window.oldB=B()")
        click("[data-fp-close]")
        single = (
            "!B() && !oldB.src && oldB.paused && A().controls && A().muted && !q('.fp-inspect')"
        )
        test("释放对照资源并还原静音", single)
        js("window.badCut=true")
        click("[data-fp-compare]")
        test("拒绝其他集", single + " && q('[data-fp-info]').textContent.includes('与本集不符')", 3)
        js("window.badCut=false")
        setval("[data-fp-seek]", 8250, "input")
        click("[data-fp-compare]")
        test("重试画面对比", pair)
        js("window.holdCompare=true;window.oldB=B()")
        click("[data-cut-reload]")
        test("挂起旧对照", "!!window.resumeCompare")
        setval("[data-cut-other]", "")
        fresh = single + " && q('[data-cut-summary]')?.innerText.includes('工作版')"
        test("切回工作版关闭联播", fresh)
        js("window.resumeCompare();new Promise(r=>setTimeout(r,220))")
        test("旧对照不会覆盖新结果", fresh, 3)
        click("[data-fp-compare]")
        test("一键对照上一版", pair + " && q('[data-cut-other]').value==='1'")
        js("window.oldB=B()")
        for version, job in [(2, 8), (1, 4)]:
            if version == 1:
                click('[data-open-comp="1"]')
                test(
                    "打开原版",
                    "A()?.readyState>=2 && !!q('[data-composition-id=\"1\"] [data-fp-source]')",
                )
            setval("[data-fp-seek]", 8250, "input")
            test(
                f"原片 # {job}",
                f"!A().seeking && q('[data-fp-source]').textContent.includes('#{job}')",
            )
            click("[data-fp-source]" if version == 2 else '.cp-track-seg[data-jump-shot="4"]')
            test(
                "同帧原片定位",
                f"""q('#sw-review-target video')?.src.includes('/jobs/{job}/artifacts/0') &&
                Math.abs(q('#sw-review-target video').currentTime-37/24)<.0005""",
                6,
            )
            if version == 2:
                test("打开工作台释放对照画面", "!window.oldB.src && oldB.paused")
            if version == 1:
                snap("来源")
            click("#sw-back")
            test(
                f"返回第 {version} 版原时间码",
                f"""A()?.readyState>=2 &&
                  !!q('[data-composition-id="{version}"]') && !A().seeking && Math.abs(A().currentTime-8.25)<.002""",
            )
        test(
            "仅比对无写入",
            "window.calls.every(path=>['/api/compositions/1/compare','/api/compositions/2/compare'].includes(path))",
        )
        test("无脚本异常", "!window.__errs.length")


MUTATIONS = [
    ("js/composition-playback.js", "(index+.5)/fps", "index/fps", "逐帧定位"),
    ("js/film-compare.js", "other.episode_id!==d.episode_id", "false", "拒绝其他集"),
    (
        "css/film-preview.css",
        "clip-path:inset(0 0 0 var(--fp-split,50%))",
        "clip-path:none",
        "划像裁剪",
    ),
    (
        "js/composition-playback.js",
        "(Number(shot.trim_in_ms || 0) + offset) / 1000",
        "0",
        "同帧原片定位",
    ),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    parser.add_argument("--classic", action="store_true")
    args = parser.parse_args()
    if args.case is not None:
        file, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(file, src, bad) as front:
            try:
                exercise(front)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots, args.classic)
