"""工作版剪辑回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import os
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.sent=[]; window.hold='';window.offline='';
const monitor=window.fetch.bind(window);
window.fetch=async(input,opt={})=>{
const path=new URL(input.url||input,location.href).pathname;
if((opt.method||'GET')!=='GET') sent.push([path,opt.body]);
if(hold===path)await new Promise(r=>window.resume=r);
if(offline===path)return new Response('{}',{status:503});
return monitor(input,opt)};
"""
)


def seed(token, samples):
    import desktop_workspace_browser_check as cinema
    from desktop_audio_sample import seed_audio
    from repositories.content import assets
    from repositories.jobs import jobs
    from tests.test_composition import _approve

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, rows = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    admin = bc.mc._admin_id()
    aid = assets.create(pid, "character", "岑听澜", "海岸", "回眸")["id"]
    seed_audio(pid, eid, rows, aid, admin)
    for _, jid in rows:
        _approve(jobs.get(jid), pid, admin)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return pid, eid


def verify_timing(js):
    """连续叠化、首尾镜、80 ms 截断和 300 ms 上限均与服务端重算对照。"""
    from composition.timing import placements

    cases = []
    expected = []
    rows = [{"duration_ms": n, "transition": "crossfade"} for n in (2000, 1300, 960)]
    initial = placements(rows)
    model = {
        "shots": [{**r, "start_ms": pos.start_ms} for r, pos in zip(rows, initial, strict=True)],
        "total_ms": initial[-1].end_ms,
    }
    for i, r in enumerate(rows):
        for duration in (100, 319, 320, 321, 950, 1199, 1200, 2800):
            for transition in ("crossfade", "cut", "fade_black"):
                changed = list(rows)
                changed[i] = {**r, "duration_ms": duration, "transition": transition}
                cases.append([i, duration, transition])
                expected.append(placements(changed)[-1].end_ms)
    actual = js(
        """(async (model,cases)=>{
      const {cutTiming}=await import('/js/workspace/film-editing.js');
      return cases.map(([i,n,t])=>cutTiming(model,model.shots[i],25,n+25,t).total)
    })("""
        + json.dumps(model)
        + ","
        + json.dumps(cases)
        + ")"
    )
    assert actual == expected, (actual, expected)
    print("工作版预计时长与服务端一致", len(cases), "组")


def exercise(frontend=None, old=False, shots=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        pid, eid = seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),qa('dialog[open],.modal:not([hidden]),.toast,.toast-wrap,[role=alert]').filter(visible).map(e=>e.innerText.slice(0,200)),q('#view-root')?.innerText.slice(0,140),q('[data-note]')?.innerText]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, val, event="change"):
            js(
                f"(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(val))};s.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
            )

        def snap(name):
            bc.capture(
                c,
                shots,
                ("剪辑-改前" if old else "剪辑-改后") + "-" + str(name),
                delay=1100 if name == 1440 else 380,
            )

        bc.viewport(c, 1440, 900)

        c.cmd("Page.navigate", url=bc.BASE + "/#composition")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        ready = "q('[data-monitor] video')?.readyState>=2 && !q('[data-film]').inert"
        test("工作版就绪", ready)
        click('[data-lenses] [data-shot="4"]')
        test("第 4 镜", ready + " && q('[data-inspector]').innerText.includes('第 4 镜')")
        js("window.player=q('[data-monitor] video'); player.currentTime=.85")
        test("同一帧对比", "!player.seeking && Math.abs(player.currentTime-.85)<.02")
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            lib.size(c, w, h, theme)
            js("window.scrollTo(0,0);q('#view-root').scrollTop=0")
            if shots:
                snap(w)
                print(
                    w,
                    js(
                        """(()=>{const get=s=>q(s).getBoundingClientRect().bottom;return [get('[data-film]'),get('[data-write]'),q('[data-inspector]').scrollHeight-q('[data-inspector]').clientHeight,document.documentElement.scrollWidth-document.documentElement.clientWidth]})()"""
                    ),
                )
            if not old:
                test(
                    f"{w} 选中镜可见",
                    """(()=>{const strip=q('[data-lenses]').getBoundingClientRect(),pick=q('[data-lenses] [aria-pressed=true]').getBoundingClientRect();
                      return pick.left>=strip.left-1 && pick.right<=strip.right+1 && pick.top>=strip.top-1 && pick.bottom<=strip.bottom+1})()""",
                )
                if w == 390:
                    for target in (".film-timeline", "[data-inspector]", ".film-monitor"):
                        lib.tap(c, f'[data-film-target="{target}"]')
                        test(
                            f"触摸定位 {target}",
                            f"""q('{target}').getBoundingClientRect().top>=q('.film-quick').getBoundingClientRect().bottom-2 && q('{target}').getBoundingClientRect().top<innerHeight*.6""",
                        )
                        if target == "[data-inspector]":
                            x, y = js(
                                "(()=>{const r=q('[data-edge=in]').getBoundingClientRect();return [r.left+11,r.y+r.height/2]})()"
                            )
                            for action, dx in [
                                ("touchStart", 0),
                                ("touchMove", 32),
                                ("touchMove", 80),
                                ("touchEnd", None),
                            ]:
                                c.cmd(
                                    "Input.dispatchTouchEvent",
                                    type=action,
                                    touchPoints=[]
                                    if dx is None
                                    else [{"x": x + dx, "y": y, "id": 1}],
                                )
                            test(
                                "触摸拖动入点",
                                "q('[name=first]').valueAsNumber>200 && q('[name=first]').value===q('[data-edge=in]').value && !q('[data-pending]').hidden",
                            )
                            lib.tap(c, "[data-revert]")
                            test(
                                "触摸还原入点",
                                "q('[name=first]').value==='0' && q('[data-pending]').hidden",
                            )
                    for diff, number in [(1, 5), (-1, 4)]:
                        lib.tap(c, f'.film-quick [data-skip="{diff}"]')
                        test(
                            f"触摸切至第 {number} 镜",
                            ready
                            + f" && q('[data-lenses] [aria-pressed=true]').dataset.shot==='{number}'",
                        )
                    js("window.player=q('[data-monitor] video'); player.currentTime=.85")
                    test(
                        "触摸后恢复对比帧",
                        "!player.seeking && Math.abs(player.currentTime-.85)<.02",
                    )
                if js(
                    "document.documentElement.scrollWidth>document.documentElement.clientWidth+1"
                ):
                    print(
                        "越界元素",
                        js(
                            """[innerWidth,document.documentElement.clientWidth,visualViewport.scale,qa('body *').filter(e=>e.getBoundingClientRect().right>document.documentElement.clientWidth+1 && !e.closest('[data-beds],[data-lenses]')).slice(0,12).map(el=>[el.className,el.tagName,el.getBoundingClientRect().right])]"""
                        ),
                    )
                test(
                    f"{w} 无页面溢出",
                    "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1",
                )
        if old:
            return
        lib.size(c, 1440, 900)
        desk_path = f"/api/projects/{pid}/episodes/{eid}/audio/desk"

        def desk():
            return bc.api(desk_path, token)

        def actual(row):
            return (
                row["shot_id"],
                row["trim_in_ms"],
                row["duration_ms"],
                row["transition"],
                row["review_id"],
                row["binding"],
            )

        def picked(i):
            return ready + f""" && q('[data-lenses] [aria-pressed=true]').dataset.shot==='{i}'"""

        click('.film-reel [data-skip="1"]')
        test("下一镜", picked(5))
        click('.film-reel [data-skip="-1"]')
        test("上一镜", picked(4))
        js('window.player=q("[data-monitor] video");player.currentTime=.85')
        test("重新定位", "!player.seeking && Math.abs(player.currentTime-.85)<.02")
        js("""for (let i=0;i<5;i++) q('[data-zoom="1"]').click()""")
        test(
            "放大跟随播放头",
            """(()=>{
        const x=q('[data-pointer]').getBoundingClientRect().x,box=q('[data-beds]').getBoundingClientRect();
        return q('[data-zoom="1"]').disabled && x>=box.left+80 && x<box.right-10
        })()""",
        )
        js("""for (let i=0;i<5;i++) q('[data-zoom="-1"]').click()""")
        shot_sel = '[data-track=shot] [data-shot="4"]'
        js(
            """(el=>{const r=el.getBoundingClientRect();el.dispatchEvent(new MouseEvent('click',{bubbles:true,detail:1,clientX:Math.round(r.left+r.width*.5)}))})(q('"""
            + shot_sel
            + """'))"""
        )
        test(
            "点按镜内位置",
            "player.isConnected && !player.seeking && Math.abs(player.currentTime-1.5)<.04",
        )
        setval("[data-edge=in]", 500, "input")
        test(
            "移动入点预览",
            "q('[name=first]').value==='500' && !player.seeking && Math.abs(player.currentTime-.5)<.02",
        )
        setval("[data-edge=out]", 2400, "input")
        test(
            "移动出点预览",
            "q('[name=last]').value==='2400' && !player.seeking && Math.abs(player.currentTime-2.399)<.02",
        )
        setval("[name=transition]", "crossfade", "input")
        test(
            "叠化时长",
            "q('[data-cut-length]').innerText.includes('叠化 300 ms') && q('[data-cut-length]').innerText.includes('预计全片')",
        )
        if shots:
            snap("入出点")
        click(shot_sel)
        click("[data-panel=cut]")
        test(
            "同镜不丢草稿",
            "player.isConnected && q('[name=first]').value==='500' && !q('[data-pending]').hidden && !visible(q('[data-d-cancel]'))",
        )
        click('.film-reel [data-skip="1"]')
        test(
            "切镜放弃确认",
            "visible(q('[data-d-cancel]')) && q('[data-d-title]').innerText.includes('放弃')",
        )
        click("[data-d-cancel]")
        setval("[name=last]", 550, "input")
        test(
            "保留区间非法不可保存",
            "q('[data-write=cut]').disabled && q('[data-cut-length]').innerText.includes('100 ms')",
        )
        setval("[name=last]", 2400, "input")
        when = js("q('[data-cut-length]').innerText")
        original = desk()
        js("window.offline='/api/shots/4/cut'")
        click("[data-write=cut]")
        test(
            "故障保留输入",
            ready
            + " && q('[data-edit-message]').innerText.includes('未完成') && q('[name=first]').value==='500' && !q('[data-pending]').hidden",
        )
        assert original["shots"] == desk()["shots"]
        js("window.hold=offline;window.offline='';window.sent=[]")
        click("[data-write=cut]")
        click("[data-write=cut]")
        test(
            "只发一次保存",
            "q('[data-film]').inert && sent.length===1 && window.resume && JSON.parse(sent[0][1]).selection.review_id>0",
        )
        js("window.hold='';window.resume();window.resume=null")
        test(
            "入出点已存",
            picked(4)
            + " && !player.isConnected && q('[data-pending]').hidden && q('[name=first]').value==='500' && q('[name=last]').value==='2400' && q('[name=transition]').value==='crossfade'",
        )
        after = desk()
        assert after["total_ms"] == original["total_ms"] - 1400
        assert (4, 500, 1900, "crossfade", *actual(original["shots"][3])[4:]) == actual(
            after["shots"][3]
        )
        print("预计及读回", when, after["total_ms"])
        js("window.player=q('[data-monitor] video');player.currentTime=.85")
        test("工作版原片位置", "!player.seeking && Math.abs(player.currentTime-.85)<.02")
        click("[data-to=shot]")
        test(
            "工作台同源同帧",
            """(()=>{const v=q('#sw-review-target video');return v?.readyState>=2 && !v.seeking && Math.abs(v.currentTime-.85)<.02 && new URL(v.src).pathname==='/api/jobs/4/artifacts/0'})()""",
        )
        if shots:
            snap("镜头工作台")
        click("#sw-back")
        test(
            "返回工作版同镜同帧",
            picked(4) + " && Math.abs(q('[data-monitor] video').currentTime-.85)<.02",
        )
        js("window.sent=[]")
        click("[data-order-toggle]")
        setval("[data-order-slot]", 2)
        click("[data-apply-order]")
        test(
            "先说明影响",
            "visible(q('[data-d-ok]')) && q('[data-d-body]').innerText.includes('同时更改分镜脚本中的镜头顺序，已合成的版本保持原样') && !sent.length",
        )
        if shots:
            snap("确认调序")
        click("[data-d-cancel]")
        test("取消无写入", ready + " && !sent.length")
        click("[data-apply-order]")
        test("调序再确认", "visible(q('[data-d-ok]'))")
        click("[data-d-ok]")
        test(
            "精确调序",
            picked(4)
            + " && sent.length===1 && q('[data-film-index]').textContent==='2 / 6' && q('[name=first]').value==='500' && q('[name=last]').value==='2400'",
        )
        moved = desk()
        assert [actual(r) for r in moved["shots"]] == [
            actual(after["shots"][i - 1]) for i in (1, 4, 2, 3, 5, 6)
        ]
        if shots:
            snap("调序")
        # 第二个窗口先改顺序，已有工作版必须检测冲突。
        bc.api(
            f"/api/episodes/{eid}/shots/reorder",
            token,
            "PUT",
            {"shot_ids": [4, 1, 2, 3, 5, 6], "expected_shot_ids": [1, 4, 2, 3, 5, 6]},
        )
        click("[data-order-toggle]")
        setval("[data-order-slot]", 3)
        click("[data-apply-order]")
        test("旧序确认", "visible(q('[data-d-ok]'))")
        click("[data-d-ok]")
        test(
            "旧序拒绝覆盖",
            picked(4)
            + " && q('[data-film-index]').textContent==='1 / 6' && q('[data-note]').textContent.includes('镜序已变化')",
        )
        assert [r["shot_id"] for r in desk()["shots"]] == [4, 1, 2, 3, 5, 6]
        js(
            """(async()=>{const {store}=await import('/js/store.js');store.permissions=store.permissions.filter(p=>p!=='doc:write');q('[data-refresh-film]').click()})()"""
        )
        test(
            "只读禁止改序",
            picked(4)
            + " && !q('[data-order-toggle]') && !q('[data-write=cut]') && q('[data-inspector] fieldset').disabled",
        )
        verify_timing(js)
        assert not js("window.__errs"), js("window.__errs")


MUTATIONS = [
    ("js/workspace/film-desk.js", "revealTime(host,true);", ";", "放大跟随播放头"),
    (
        "js/workspace/film-editing.js",
        "Math.min(300,Math.floor(a/4)",
        "Math.min(250,Math.floor(a/4)",
        "叠化时长",
    ),
    (
        "js/workspace/film-desk.js",
        "s.start_ms+resume.fileMs-s.trim_in_ms",
        "s.start_ms+resume.fileMs",
        "返回工作版同镜同帧",
    ),
    (
        "js/workspace/film-desk.js",
        "api.reorderShots(eid,next,ids)",
        "api.reorderShots(eid,next,next)",
        "精确调序",
    ),
    (
        "js/workspace/film-editing.js",
        "store.can('doc:write') && shots.length>1",
        "shots.length>1",
        "只读禁止改序",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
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
        exercise(args.before, bool(args.before), args.screenshots)
