"""工作版校时回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.sent=[];window.requests=[];window.taken=[];
const nativeAudio=window.Audio;
window.Audio=function (url) {const a=new nativeAudio(url);window.taken.push(a);return a;};
 window.hold='';window.offline='';
const monitor=window.fetch.bind(window);
window.fetch=async(input,opt={})=>{
const path=new URL(input.url||input,location.href).pathname;
if((opt.method||'GET')!=='GET') sent.push([path,opt.body]);
if(path.endsWith('/audition'))requests.push(JSON.parse(opt.body));
if(hold===path)await new Promise(r=>window.resume=r);
if(offline===path)return new Response('{}',{status:503});
return monitor(input,opt)};
"""
)


def seed(token, samples):
    import desktop_workspace_browser_check as cinema

    from repositories.jobs import jobs
    from tests.test_composition import _approve, _subtitle
    from repositories.audio import clips
    from services.audio import audio_upload
    from desktop_audio_sample import _sample

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, rows = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    uid = bc.mc._admin_id()
    for _, jid in rows:
        _approve(jobs.get(jid), pid, uid)
    item = clips.create(
        project_id=pid,
        episode_id=eid,
        shot_id=rows[3][0],
        kind="dialogue",
        speaker="岑听澜",
        text="听，潮水的方向变了。",
        created_by=uid,
    )
    audio_upload(item, _sample("sync-pulse", 1.25, 440))
    uri = f"/api/projects/{pid}/episodes/{eid}/audio"
    data = bc.api(uri + "/desk", token)
    track = data["tracks"][0]
    bc.api(
        uri + "/mix",
        token,
        "PATCH",
        {
            "changes": [
                {
                    "clip_id": track["clip_id"],
                    "revision": track["revision"],
                    "enabled": True,
                    "offset_ms": 100,
                    "gain_db": -1,
                }
            ]
        },
    )
    cut = data["shots"][3]
    stamp = cut["start_ms"]

    def time(ms):
        return f"00:00:{ms // 1000:02d},{ms % 1000:03d}"

    sub = _subtitle(
        pid,
        f"1\n{time(stamp + 100)} --> {time(stamp + 960)}\n听，潮水的方向变了。\n\n2\n{time(stamp + 1250)} --> {time(stamp + 2150)}\n回头看！\n",
    )
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return sub, uri, stamp


def exercise(frontend=None, old=False, shots=None, classic=False):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        sub, uri, stamp = seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),qa('dialog[open],.modal:not([hidden]),.toast,.toast-wrap,[role=alert]').filter(visible).map(e=>e.innerText.slice(0,200)),q('#view-root')?.innerText.slice(0,140),q('[data-monitor] video')?.currentTime,q('[data-sync-tools]')?.innerText,q('[data-note]')?.innerText]"""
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
                ("同步-改前" if old else "同步-普通" if classic else "同步-改后") + "-" + str(name),
                delay=1100 if name == 1440 else 380,
            )

        bc.viewport(c, 1440, 900)

        c.cmd("Page.navigate", url=bc.BASE + "/#composition")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")

        js(
            f"window.stamp={stamp};window.sub={json.dumps(sub)};window.audioUri={json.dumps(uri)};window.pid={int(uri.split('/')[3])}"
        )
        test("载入工作版", "visible(q('[data-sound]')) && !q('[data-film]').inert")
        click("[data-sound]")
        test(
            "入混片段",
            "q('[data-monitor] video')?.readyState>=2 && q('[name=offset]')?.value==='100'",
        )
        snap("声音")
        click("[data-panel=titles]")
        setval("[data-library]", sub)
        test(
            "两条字幕",
            "qa('[data-cue]').length===2 && q('[data-sub-preview]')?.textContent.includes('方向')",
        )
        snap("字幕")
        if old:
            return
        js("""window.field=k=>q('[data-inspector] [name='+k+']')?.valueAsNumber;
        window.video=()=>q('[data-monitor] video');
        window.ready=()=>video()?.readyState>=2 && !video().seeking && !q('[data-film]').inert;
        window.seek=t=>video().currentTime=t;""")
        test("校时工具可见", "visible(q('[data-align-playhead]'))")
        click('[data-nudge="100"]')
        test("平移保留字幕时长", "field('first')===stamp+200 && field('last')===stamp+1060")
        setval("[data-inspector] [name=text]", "风停了。", "input")
        click("[data-next-cue]")
        test("换句联动播放头", "ready() && Math.abs(video().currentTime-1.25)<.01")
        click("[data-prev-cue]")
        test(
            "保留前句编辑",
            "ready() && q('[data-inspector] [name=text]').value==='风停了。' && field('first')===stamp+200",
        )
        js("seek(.55)")
        test("预览草稿", "ready() && q('[data-sub-preview]').innerText==='风停了。'")
        click("[data-align-playhead]")
        test(
            "字幕重叠时提醒",
            "field('first')===stamp+550 && field('last')===stamp+1410 && q('[data-sync-hint]').innerText.includes('重叠')",
        )
        setval("[data-inspector] [name=last]", stamp + 550, "input")
        test(
            "空区间禁用",
            "q('[data-sync-hint]').innerText.includes('结束') && q('[data-nudge]').disabled",
        )
        setval("[data-inspector] [name=last]", stamp + 1200, "input")
        for w, h in [
            (2560, 1440),
            (1280, 800),
            (1024, 768),
            (820, 1180),
            (640, 360),
            (320, 568),
            (390, 844),
        ]:
            lib.size(c, w, h, "night")
            test(
                f"校时区边界 {w}",
                "document.documentElement.scrollWidth<=innerWidth+1 && qa('[data-sync-tools] button').every(b=>b.getBoundingClientRect().right<=innerWidth+1 && b.getBoundingClientRect().left>=0)",
            )
        test(
            "触屏校时按钮至少 40px",
            "qa('[data-sync-tools] button').every(b=>b.getBoundingClientRect().height>=40)",
        )
        js("q('[data-sync-tools]').scrollIntoView({block:'center'})")
        test(
            "工作区与校时条保留间距",
            "q('[data-sync-tools]').getBoundingClientRect().top-q('.film-layout').getBoundingClientRect().bottom>=10",
        )
        snap("手机校时")
        lib.tap(c, '[data-nudge="-100"]')
        test("触控提前", "field('first')===stamp+450 && field('last')===stamp+1100")
        click("[data-find-sync]")
        test("定位新入点", "ready() && Math.abs(video().currentTime-.45)<.01")
        lib.size(c, 1440, 900)
        click("[data-write=titles]")
        test(
            "另存字幕",
            "ready() && q('[data-library]').value!==sub && q('[data-library]').value && !q('[data-film]').hasAttribute('data-editing') && q('[data-sub-preview]').innerText==='风停了。'",
        )
        js("window.edited=q('[data-library]').value")
        js("""(async()=>{const {api}=await import('/js/api.js');
          const docs=await Promise.all([sub,edited].map(file=>api.subtitleCues(pid,file)));
          window.traces=docs.map(d=>d.cues)})()""")
        test(
            "原字幕和另存内容独立",
            "window.traces?.[0][0].text.includes('潮水') && traces[0][0].start_ms===stamp+100 && traces[1].length===2 && traces[1][0].start_ms===stamp+450 && traces[1][0].end_ms===stamp+1100 && traces[1][0].text==='风停了。'",
        )
        click("[data-new-comp]")
        if classic:
            test(
                "普通版默认不烧录",
                "visible(q('[data-sub-output]')) && !q('[data-sub-selection]')?.value",
            )
        else:
            test(
                "交付沿用独立字幕",
                "visible(q('[data-sub-output]')) && q('[data-sub-selection]')?.value===edited && q('[data-sub-output]').innerText.includes('独立字幕')",
            )
        setval("[data-sub-selection]", "")
        test("保留工作版选择", "visible(q('[data-use-film-sub]'))")
        click("[data-use-film-sub]")
        test("恢复字幕", "q('[data-sub-selection]').value===edited")
        if classic:
            test(
                "普通版说明实际字幕去向",
                "/烧进画面|仅供下载/.test(q('[data-sub-output]').innerText)",
            )
        if js("!!q('[data-burn]')"):
            click("[data-burn]")
            test("烧录提醒", "q('[data-sub-output]').innerText.includes('烧进画面')")
        click("[data-cp-cancel]")
        click("[data-sound]")
        test("音频入点", "ready() && field('offset')===100")
        js("seek(.55)")
        test("播放头就绪", "ready()")
        click("[data-align-playhead]")
        test("声音偏移换算", "field('offset')===550 && field('gain')===-1")
        click("[data-listen]")
        test("未保存不试听", "!requests.length && q('[data-note]').innerText.includes('还原')")
        click("[data-revert]")
        js("seek(.2);window.hold=audioUri+'/audition';window.resume=null")
        test("还原偏移", "ready() && field('offset')===100")
        click("[data-listen]")
        test(
            "等待试听",
            "!!window.resume && q('[data-listen]').disabled && requests[0].start_ms===stamp+200",
        )
        js("seek(.6)")
        test("丢弃过期试听", "ready() && !video().muted && !q('[data-listen]').disabled")
        js("window.offline=hold;window.hold='';resume()")
        click("[data-listen]")
        test("试听失败可重试", "q('[data-audible]').innerText.includes('可重试') && !video().muted")
        js("window.offline=''")
        click("[data-listen]")
        test(
            "混音独听",
            "taken.at(-1)?.readyState>=1 && video().muted && visible(q('[data-original]')) && q('[data-audible]').textContent.includes('独立音轨') && requests.at(-1).start_ms===stamp+600 && !!requests.at(-1).revision",
            12,
        )
        js("q('[data-monitor]').scrollIntoView({block:'center'})")
        snap("试听")
        click("[data-listen]")
        test(
            "双轨同步播放",
            "!video().paused && !taken.at(-1).paused && video().currentTime>.7 && Math.abs(video().currentTime-.6-taken.at(-1).currentTime)<.10",
        )
        test(
            "播放跨字幕边界",
            "video().currentTime>1.25 && video().currentTime<2.15 && q('[data-sub-preview]').innerText==='回头看！'",
        )
        click("[data-original]")
        test(
            "还原源轨并释放音频",
            "!video().muted && taken.at(-1).paused && !taken.at(-1).hasAttribute('src')",
        )
        js("video().pause();seek(.48)")
        test("出发位置", "ready() && Math.abs(video().currentTime-.48)<.01")
        click("[data-to=audio]")
        if classic:
            test("普通音频页保留返回", "visible(q('[data-return-film]')) && !q('#au-start')")
        else:
            test(
                "音频中心复位",
                "visible(q('[data-return-film]')) && Math.abs(Number(q('#au-start')?.value)-(stamp+480)/1000)<.001",
            )
        snap("音频定位")
        click("[data-return-film]")
        test(
            "原镜返回",
            "location.hash.startsWith('#composition') && ready() && Math.abs(video().currentTime-.48)<.01",
        )
        js("video().dispatchEvent(new Event('error'))")
        test(
            "读片失败可重载",
            "visible(q('[data-reload-film]')) && q('[data-listen]').disabled && q('[data-preview]').disabled",
        )
        click("[data-reload-film]")
        test(
            "重载画面恢复",
            "ready() && !visible(q('[data-reload-film]')) && !q('[data-preview]').disabled && !q('[data-listen]').disabled",
        )
        test("无运行错误", "!window.__errs.length && !sent.some(([p])=>p==='/api/jobs')")


MUTATIONS = [
    (
        "js/workspace/film-sync.js",
        "write('last',to+duration);",
        "write('last',to+duration+100);",
        "平移保留字幕时长",
    ),
    ("js/workspace/film-monitor.js", "(!link && t!==loadedFrom)", "false", "丢弃过期试听"),
    ("js/workspace/film-monitor.js", "link.hear('b');", "link.hear('a');", "混音独听"),
    (
        "js/workspace/film-monitor.js",
        "if (ms != null && ms >= 0 && ms < desk.total_ms) return ms;",
        "if (ms != null) return shot.start_ms;",
        "原镜返回",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--classic", action="store_true")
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
        exercise(args.before, bool(args.before), args.screenshots, args.classic)
