"""审核放映台。隔离库中复用本地海岸视频，缺素材时使用 CI 色片。"""

import argparse
import json
import os
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc
import workbench_compare_browser_check as takes

RECORD = (
    desk.RECORD
    + """
window.A=()=>q('[data-issue-screen] video');
window.B=()=>q('[data-rv-other] video');
window.change=(sel,v,e="change")=>{const input=q(sel);input.value=v;input.dispatchEvent(new Event(e,{bubbles:true}));};
window.pickB=v=>change('[data-rv-compare]',v);
window.fit=sel=>qa(sel).length>0&&qa(sel).every(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth+1);
window.stageTop=()=>q('.rv-versions').scrollIntoView({block:'start',behavior:'instant'});
window.at=t=>Math.abs(A().currentTime-t)<.001&&!A().seeking&&A().readyState>=2;
"""
)


def run(frontend=None, old=False, shots=None, classic=False):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
        FASTVIDEO_AUTO_START_WORKER="0",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        takes.seed(token)
        c.cmd("Page.bringToFront")
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        js = c.eval

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                    q('#job-review-detail')?.innerText.slice(0,430),q('#view-root')?.innerText.slice(0,200)]"""),
                    )
                )
            print("通过", name, flush=True)

        def snap(name):
            js("stageTop()")
            bc.capture(
                c,
                shots,
                "放映-" + ("改前-" if old else "改后-") + ("经典-" if classic else "") + name,
                delay=440,
            )

        def click(sel):
            assert js(f"visible(q('{sel}'))"), sel
            js(f"q('{sel}').click()")

        lib.size(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#review/1/a7")
        test("视频可读", "A()?.readyState>=2")
        # 下拉框增强后，原生 select 仅保存值，用户操作的是紧邻的按钮。
        test(
            "对照版本可选",
            """(() => {
                const select = q('[data-rv-compare]');
                const control = select?.dataset.fvPick
                    ? q('[data-rv-compare] + .fv-pick-btn') : select;
                return visible(control) && select.options.length > 1;
            })()""",
        )
        if old:
            js("pickB('5.0')")
        else:
            test("返工优先原版", "q('[data-rv-quick]')?.textContent.includes('原版')")
            click("[data-rv-quick]")
        test("原版可读", "B()?.readyState>=2&&q('[data-rv-source]').textContent.includes('#5')")
        snap("返工对照")
        if old:
            lib.size(c, 390, 844, "night")
            snap("手机对照")
            return
        checks(c, test, click, snap)


def touch_control(c, selector):
    """滚动结束后由 Chromium 发出一次触屏点按，同时核对真实事件和命中元素。"""
    point = c.eval("""(async selector=>{
        const el=q(selector);
        if(!visible(el)) return null;
        el.scrollIntoView({block:'nearest',behavior:'instant'});
        const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
        await frame();
        await frame();
        const r=el.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        if(!el.contains(document.elementFromPoint(x,y))) return null;
        window.tapLog=[];
        for(const type of ['pointerdown','pointerup','click']) {
            document.addEventListener(type,e=>tapLog.push([type,e.pointerType,e.isTrusted,
                el.contains(e.target),e.target.tagName,e.clientX,e.clientY]),{once:true,capture:true});
        }
        return {x,y};
    })(""" + json.dumps(selector) + ")")
    assert point, ("触控不可达", selector)
    c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[dict(point,id=2)])
    time.sleep(.09)
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert bc.wait_for(c, """tapLog.map(e=>e[0]).join()==='pointerdown,pointerup,click' && tapLog.every(
        ([,pointer,trusted,hit])=>pointer==='touch' && trusted && hit)""") is True, (
        selector, point, c.eval("tapLog")
    )


def checks(c, test, click, snap):
    js = c.eval
    test(
        "A/B 只读归属与规格",
        """q('[data-rv-b-meta]').textContent.includes('只读') &&
        q('[data-rv-a-meta]').textContent.includes('×') && A().src.includes('/7/artifacts/0') && B().src.includes('/5/artifacts/0')""",
    )
    test(
        "默认帧率明确标注",
        "q('[data-rv-number]').textContent.startsWith('默认 24 fps')&&q('[data-rv-fps]').dataset.basis==='default'",
    )
    js("window.source=A();change('[data-rv-fps]','16');")
    click('[data-rv-frame="1"]')
    test("按帧定位", "at(1.5/16)&&q('[data-rv-number]').textContent.startsWith('2 / ')")
    js("""for(let i=0;i<9;i++) q('[data-rv-frame="1"]').click();
        for(let i=0;i<5;i++) q('[data-rv-frame="-1"]').click();""")
    test(
        "连续步进与联动",
        "at(5.5/16) && !B().seeking && Math.abs(A().currentTime-B().currentTime)<.003",
    )
    js("change('[data-rv-rate]','0.5')")
    test("联动慢放", "A().playbackRate===.5&&B().playbackRate===.5")
    click("[data-rv-split]")
    js("change('[data-rv-wipe] input',57,'input')")
    test(
        "滑动对照仅裁切 B",
        """getComputedStyle(q('[data-rv-other]')).clipPath.includes('57%') && !A().controls &&
        getComputedStyle(q('[data-issue-screen]')).clipPath==='none' &&
        q('[data-issue-screen]').offsetTop===q('[data-rv-other]').offsetTop &&
        q('[data-issue-screen]').offsetWidth===q('[data-rv-other]').offsetWidth && A()===source""",
    )
    snap("滑动对比")
    click("[data-rv-in]")
    click('[data-rv-frame="1"]')
    test("区间终点", "at(6.5/16)")
    click("[data-rv-note=picture]")
    test(
        "标注仅操作 A",
        """visible(q('.ri-editor form'))&&q('.rv-versions').inert &&
        !visible(q('[data-rv-other]')) && !visible(q('[data-rv-wipe]')) &&
        q('.ri-editor [name=start]').valueAsNumber===.344 && q('.ri-editor [name=end]').valueAsNumber===.406""",
    )
    click("[data-ri-cancel]")
    test("取消标注恢复对照", "visible(q('[data-rv-other]'))&&!q('.rv-versions').inert")
    for w, h in [
        (2560, 1440),
        (1280, 800),
        (1024, 768),
        (820, 1180),
        (640, 390),
        (320, 640),
        (390, 844),
    ]:
        theme = "night" if w < 1280 else "day"
        lib.size(c, w, h, theme)
        js("""(async()=>{
            const mod=await import('/js/pick.js');
            if(document.documentElement.dataset.theme==='night') mod.applyPicks(q('#job-review-detail'));
            else mod.restorePicks(q('#job-review-detail'));
        })()""")
        test(
            f"{w} 放映控件可达",
            """fit('.rv-monitor,.rv-versions,.rv-transport,.rv-frame-step,.rv-frames,.rv-stage,.rv-media-meta')
           && qa('[data-rv-frame]').every(e=>visible(e)&&e.scrollWidth<=e.clientWidth+1&&e.offsetHeight>=(innerWidth<=440?40:28))""",
        )
        if w in (1280, 820, 390):
            snap({1280: "小屏", 820: "平板", 390: "手机对照"}[w])
    test("区间标注定位至起点", "at(.344)")
    left, top, width, height = js("""(()=>{
        const divider=q('[data-rv-divider]');
        window.dividerReleased=false;
        divider.addEventListener('lostpointercapture',()=>{
            requestAnimationFrame(()=>window.dividerReleased=true);
        },{once:true});
        const el=q('[data-rv-screen]');
        el.scrollIntoView({block:'center',behavior:'instant'});
        const r=el.getBoundingClientRect();return [r.x,r.y,r.width,r.height];
    })()""")
    # 模拟按住、平拖、停稳、抬手。瞬时发送大幅位移会被浏览器识别为甩动。
    for i, fraction in enumerate([.57, .51, .45, .39, .33, .27]):
        c.cmd(
            "Input.dispatchTouchEvent",
            type="touchStart" if i == 0 else "touchMove",
            touchPoints=[{"x": left + fraction * width, "y": top + height / 2, "id": 1}],
        )
        time.sleep(.05)
    time.sleep(.2)
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    # 最后一次移动即可到达 27%，须等拖动真正释放指针再发下一次触控。
    test("手机画面拖动分界线", "window.dividerReleased && Math.abs(q('[data-rv-wipe] input').valueAsNumber-27)<=1")
    touch_control(c, '[data-rv-frame="-1"]')
    test("手机触控逐帧", "at(4.5/16)")
    touch_control(c, ".rv-frames .fv-pick:has([data-rv-fps]) button")
    test("手机帧率菜单可达", "visible(q('.fv-pick-list:not([hidden])'))")
    option = js("[...q('[data-rv-fps]').options].findIndex(o=>o.value==='25')")
    touch_control(c, f'.fv-pick-list:not([hidden]) [data-i="{option}"]')
    test(
        "手动帧率不改变当前时间",
        "at(4.5/16)&&q('[data-rv-fps]').dataset.base==='25'&&!q('.fv-pick-list:not([hidden])')",
    )
    js("change('[data-rv-fps]','16')")
    touch_control(c, "[data-rv-split]")
    test("并排恢复", "!visible(q('[data-rv-wipe]'))&&A().controls")
    if js("A().duration<=B().duration"):
        js("Object.defineProperty(B(),'duration',{value:.5,configurable:true})")
    click("[data-rv-frame=last]")
    test(
        "短版结束不显示过期帧",
        """q('[data-rv-screen]').classList.contains('rv-short') &&
        getComputedStyle(B()).visibility==='hidden' && A().duration>A().currentTime &&
        A().duration-A().currentTime<1/16&&q('[data-rv-frame="1"]').disabled""",
    )
    click("[data-rv-frame=first]")
    test(
        "首帧恢复 B",
        """at(0)&&getComputedStyle(B()).visibility==='visible'&&q('[data-rv-frame="-1"]').disabled""",
    )
    lib.size(c, 1440, 900)
    js("hold='/api/jobs/4/review';pickB('4.0')")
    test("新旧对照请求交叠", "window.resumeWrite")
    js("pickB('6.0')")
    test("最新对照就绪", "B()?.readyState>=2&&B().src.includes('/6/artifacts/0')")
    js("window.latest=B();resumeWrite()")
    test("先选版本延迟响应返回", "window.doneHeld")
    js("new Promise(r=>setTimeout(r,140))")
    test("晚到响应不覆盖新版本", "B()===latest&&A()===source")
    js("""hold='';window.savedFetch=window.fetch;window.fetch=async(...args)=>{
        const r=await savedFetch(...args);
        if (!r.url.endsWith('/4/review'))return r;
        return new Response(JSON.stringify({...await r.json(),base_version:'changed'}),{headers:{'Content-Type':'application/json'}});
    };pickB('4.0')""")
    test(
        "版本变化拒绝联播",
        "!B() && q('[data-rv-message]').textContent.includes('已变化')&&A()===source",
    )
    js("window.fetch=savedFetch;A().src='data:video/mp4;base64,AA==';")
    test(
        "损坏媒体禁用步进",
        """visible(q('.rv-retry'))&&q('[data-rv-play]').disabled&&q('[data-rv-frame="1"]').disabled""",
    )
    js("offline='/api/jobs/7/review'")
    click("[data-rv-retry]")
    test(
        "恢复前核对清单失败不换源",
        "A().error && !q('[data-rv-retry]').disabled && visible(q('.rv-retry'))&&A().src.startsWith('data:')",
    )
    js("offline=''")
    click("[data-rv-retry]")
    test("恢复 A 首帧", "at(0)&&!visible(q('.rv-retry'))&&!q('[data-rv-play]').disabled")
    test(
        "旋转回桌面对照工具恢复同行",
        """Math.abs(q('[data-rv-quick]').offsetTop-q('[data-rv-audio]').offsetTop)<5""",
    )
    js("""change('[data-rv-fps]',String(24000/1001));
        for (let i=0;i<20;i++)q('[data-rv-frame="1"]').click();""")
    test("非整帧率连续定位", "at(20.5*1001/24000)&&q('[data-rv-fps]').dataset.basis==='manual'")
    click("[data-rv-frame=first]")
    test("手动切回首帧", "at(0)")
    js("change('[data-rv-rate]','1');change('[data-rv-fps]','');A().muted=true;A().play()")
    test(
        "播放中估测稳定帧率",
        """q('[data-rv-fps]').dataset.basis==='estimated' &&
      ['16','25'].includes(q('[data-rv-fps]').dataset.base)&&q('[data-rv-number]').textContent.startsWith('估测 ')""",
    )
    print("实片帧率", js("q('[data-rv-number]').textContent"), flush=True)
    js("A().pause()")
    snap("逐帧")
    js(lib.NAVIGATE + "('review',{sub:1,param:3})")
    test(
        "多件图片保留原下标",
        """q('[data-issue-screen] img')?.naturalWidth>0&&q('[data-issue-screen] img').src.includes('/3/artifacts/1')""",
    )
    js("pickB('3.2')")
    test(
        "同批第 3 件只读",
        "q('[data-rv-other] img')?.naturalWidth>0&&q('[data-rv-other] img').src.includes('/3/artifacts/2')",
    )
    click("[data-rv-split]")
    snap("多件图片")
    click("[data-rv-close]")
    test("关闭对照释放媒体", "!B()&&!q('[data-rv-other] img')&&!visible(q('[data-rv-wipe]'))")
    test(
        "无脚本异常或业务写入",
        "!window.__errs.length&&!sent.some(([p])=>p.startsWith('/api/jobs'))",
    )


SOURCES = "js/workspace/review-sources.js"
MUTATIONS = [
    (
        "js/review-transport.js",
        "position() + Number(action)",
        "position() + 2*Number(action)",
        "按帧定位",
    ),
    (
        "css/review-stage-upgrade.css",
        "clip-path:inset(0 0 0 var(--rv-divider))",
        "clip-path:none",
        "滑动对照仅裁切 B",
    ),
    (SOURCES, "primary.currentTime>=secondary.duration", "false", "短版结束不显示过期帧"),
    (SOURCES, "id===ticket && !signal.aborted", "!signal.aborted", "晚到响应不覆盖新版本"),
    (SOURCES, "check.base_version !== job.base_version", "false", "版本变化拒绝联播"),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--classic", action="store_true")
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        path, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(path, src, bad) as front:
            try:
                run(front)
            except AssertionError as exc:
                if not exc.args or exc.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        run(args.before, bool(args.before), args.screenshots, args.classic)
