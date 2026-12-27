"""用临时项目与 FFmpeg 色卡验证交付质检、同版定位与异常恢复。"""

import argparse
import json
import shutil
from tempfile import TemporaryDirectory
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
import library_touch_browser_check as lib

PROBE = (
    lib.RECORD
    + r"""
window.failConfirm=false;window.wrongVersion=false;window.holdQuality=false;
const originalFetch=window.fetch.bind(window);
window.fetch=async(input,init)=>{
 const path=new URL(input.url||input,location.href).pathname;
 if(window.failConfirm && path.endsWith('/quality/confirm'))return new Response('{}',{status:503});
 const response=await originalFetch(input,init);
 if(!path.endsWith('/quality'))return response;
 if(window.holdQuality) await new Promise(r=>window.resumeQuality=r);
 if(window.wrongVersion) { const data=await response.json();data.version++;return Response.json(data); }
 return response;
};
"""
)


def sample(token):
    import worker
    from tests.test_m3_features import _make_approved_video

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)

    uid = bc.mc._admin_id()
    pid = post("/api/projects", name="暮色航线")["id"]
    eid = post(f"/api/projects/{pid}/episodes", title="片尾转黑")["id"]
    for color in ["0x2a677e", "black", "0x1c3440", "black"]:
        sid = post(f"/api/episodes/{eid}/shots", summary=color, prompt=color, duration=2)["id"]
        _make_approved_video(pid, eid, sid, uid, color, seconds=2)
    movie = post(f"/api/projects/{pid}/compositions", episode_id=eid, width=640, height=360, fps=24)
    assert worker.run_once("inspection") == movie["job_id"]
    route = f"/api/compositions/{movie['id']}/quality"
    report = post(route)["report"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return movie, route, report


def exercise(c, token, fixture, old=False, shots=None):
    movie, route, report = fixture
    js = c.eval

    def test(label, expr, timeout=7):
        if bc.wait_for(c, f"Boolean({expr})", timeout=timeout) is not True:
            raise AssertionError(
                (
                    label,
                    js(
                        """[location.hash,window.__errs,q('.dq-dialog')?.innerText?.slice(0,500),q('[data-ship-inspection]')?.innerText,q('[data-ship-next]')?.textContent,q('video')?.readyState,document.activeElement.outerHTML.slice(0,110)]"""
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(sel):
        if sel == "[data-quality-open]":
            assert bc.wait_for(c, "q('[data-quality-open]')?.disabled===false") is True, (
                "质检入口未就绪"
            )
        js(f"q({json.dumps(sel)}).click()")

    def snap(name):
        bc.capture(c, shots, "质检-" + ("改前-" if old else "改后-") + str(name))

    print(
        json.dumps(
            {"metrics": report["metrics"], "findings": report["findings"]}, ensure_ascii=False
        )
    )
    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + "/#delivery")
    test("交付页签字与质检可用", "window.q && q('[data-quality-open]')?.disabled===false", 12)
    # 播放器只预读元数据。明确请求预览后仍须等浏览器解出首帧。
    js("q('.ship-screen video').currentTime=0.08")
    test(
        "交付入口已核对",
        "window.q && q('[data-quality-open]')?.disabled===false && q('.ship-screen video')?.readyState>=2 && !q('.ship-screen video').seeking",
        12,
    )
    snap("概览")
    click("[data-quality-open]")
    test(
        "打开只读报告",
        "qa('[data-dq-section]').length===6 && !!q('[data-dq-confirm]') && !!q('[data-dq-code=black]')",
    )
    for w, h, theme in [
        (2560, 1440, "day"),
        (1440, 900, "day"),
        (1280, 800, "night"),
        (1024, 768, "day"),
        (820, 1180, "night"),
        (390, 844, "day"),
        (320, 568, "night"),
        (640, 360, "night"),
    ]:
        lib.size(c, w, h, theme)
        if not old:
            test(
                f"{w} 报告不越界",
                "qa('.dq-dialog .modal-box,.dq-dialog .modal-body,.dq-dialog .modal-actions').every(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().right<=document.documentElement.clientWidth+1 && el.getBoundingClientRect().bottom<=innerHeight+1)",
            )
            test(
                f"{w} 首屏可达问题与复核",
                "qa('[data-dq-jump],[data-dq-write]').length===2 && qa('[data-dq-jump],[data-dq-write]').every(el=>el.getBoundingClientRect().bottom<=q('.dq-dialog .modal-body').getBoundingClientRect().bottom+1)",
            )
        if shots:
            snap(w)
    if old:
        return
    lib.size(c, 1440, 900)

    test(
        "刷新后概览可读",
        "!!q('[data-ship-inspection] .dq-strip') && !q('[data-ship-refresh]').disabled",
    )
    n = report["metrics"]["decoded_frames"]
    findings = report["findings"]
    blacks = [(i, f) for i, f in enumerate(findings) if f["code"] == "black"]
    assert len(blacks) == 2 and report["warnings"] and not report["errors"], findings
    index, black = blacks[-1]
    test(
        "真实解码数据和静音边界",
        f"""q('[data-ship-inspection]').textContent.includes('解码 {n} 帧') && q('[data-ship-inspection]').textContent.includes('无音轨') && !q('[data-ship-inspection]').textContent.includes('对齐')""",
    )
    js("""(async()=>{
      const {inspectionSummary}=await import('/js/delivery-quality.js');
      let data={proof:'a',sound:true,quality:{sections:{timing:'warning'},metrics:{decoded_frames:230,av_start_ms:-15,av_end_ms:135,max_db:0}}};
      window.testMetrics=inspectionSummary(data);
      window.emptyMetrics=inspectionSummary({...data,proof:null});
    })()""")
    test(
        "音画差值方向与峰值零",
        "testMetrics.includes('声音起点早 15 ms') && testMetrics.includes('终点晚 135 ms') && testMetrics.includes('0.0 dBFS') && emptyMetrics===''",
    )
    test("未主动启动质检", "!calls.some(x=>x.includes('/quality'))")

    first_index, first = blacks[0]
    pixel = """(()=>{
         const canvas=document.createElement('canvas'); canvas.width=canvas.height=1;
         const ctx=canvas.getContext('2d');ctx.drawImage(q('.ship-screen video'),0,0,1,1);
         return [...ctx.getImageData(0,0,1,1).data].slice(0,3)
       })()"""
    test("起始色卡有色", f"Math.max(...{pixel})>70")
    print("初始色卡中心", js(pixel))
    click(f'[data-dq-seek="{first_index}"]')
    test(
        "黑场首帧定位",
        f"q('.dq-dialog').hidden && !q('.ship-screen video').seeking && Math.abs(q('.ship-screen video').currentTime*1000-{first['start_ms']})<10",
    )
    print(
        "黑场起点",
        first["start_ms"],
        "播放器定位",
        js("q('.ship-screen video').currentTime"),
        "实测中心颜色",
        js(pixel),
    )
    test("黑场起点实测画面", f"{pixel}.every(v=>v<12)")
    click("[data-quality-open]")
    test("回看首帧后重开", "!!q('[data-dq-target]') && !q('.dq-dialog').hidden")

    click("[data-dq-jump]")
    test("一键到问题", "q('[data-dq-search]')===document.activeElement")
    rows = "qa('[data-dq-index]:not([hidden])')"

    def search(value):
        js(
            f"""(()=>{{let s=q('[data-dq-search]');s.value={json.dumps(value)};s.dispatchEvent(new Event('input',{{bubbles:true}}));}})()"""
        )

    search("黑场")
    test(
        "按标题筛出两段黑场",
        f"{rows}.length===2 && {rows}.every(el=>el.dataset.dqCode==='black')",
    )
    test("部分提示不能整份复核", "q('.dq-confirm').hidden && !q('[data-dq-partial]').hidden")
    click("[data-dq-confirm]")
    test("隐藏复核不能提交", "!calls.some(x=>x.includes('/quality/confirm'))")
    snap("黑场")
    click('[data-dq-filter="error"]')
    test("异常空态保留重置", f"!{rows}.length && !q('[data-dq-empty]').hidden")
    click("[data-dq-reset]")
    test("重置显示全部", f"{rows}.length==={len(findings)} && !q('.dq-confirm').hidden")
    search("第 4 镜")
    shot = [i for i, f in enumerate(findings) if 4 in f["shots"]]
    test(
        "精确镜号保留原索引",
        f"JSON.stringify({rows}.map(r=>+r.dataset.dqIndex))==='{json.dumps(shot, separators=(',', ':'))}'",
    )
    click("[data-dq-write]")
    test(
        "填写复核回到整份",
        f"{rows}.length==={len(findings)} && q('[data-dq-reason]')===document.activeElement",
    )
    js("q('[data-dq-reason]').value='按导演要求保留黑场'")
    search("黑场")
    click(f'[data-dq-seek="{index}"]')
    test(
        "筛选后定位原始毫秒",
        f"q('.dq-dialog').hidden && !q('.ship-screen video').seeking && Math.abs(q('.ship-screen video').currentTime*1000-{black['start_ms']})<10",
    )
    click("[data-quality-open]")
    test(
        "回到上一疑点",
        f"""!!q('[data-dq-target][data-dq-index="{index}"]') && !q('.dq-dialog').hidden""",
    )
    test("同版理由恢复", "q('[data-dq-reason]')?.value==='按导演要求保留黑场'")
    js("window.failConfirm=true")
    click("[data-dq-confirm]")
    test("确认失败可重读", "!!q('[data-dq-reload]') && !q('[data-dq-confirm]')")
    js("window.failConfirm=false")
    click("[data-dq-reload]")
    test(
        "网络恢复保留输入",
        "q('[data-dq-reason]')?.value==='按导演要求保留黑场' && !q('.dq-note')",
    )
    snap("保留理由")
    click("[data-dq-close]")
    js("window.wrongVersion=true")
    click("[data-quality-open]")
    test(
        "错版拒绝下载和复核",
        "!!q('[data-dq-reload]') && q('.dq-dialog').textContent.includes('版本不符') && !q('[data-dq-download]') && !q('[data-dq-confirm]')",
    )
    js("window.wrongVersion=false;window.holdQuality=true")
    click("[data-dq-reload]")
    test("延迟时不可重复发起", "typeof resumeQuality==='function' && q('[data-dq-run]').disabled")
    click("[data-dq-close]")
    fresh = bc.api(route, token, "POST", {})["report"]
    assert fresh["token"] != report["token"]
    js("window.holdQuality=false")
    click("[data-quality-open]")
    test("重检不带旧理由与定位", "q('[data-dq-reason]')?.value==='' && !q('[data-dq-target]')")
    js("window.resumeQuality();new Promise(ok=>setTimeout(ok,200))")
    test(
        "过期报告不得覆盖",
        "q('[data-dq-reason]')?.value==='' && !q('[data-dq-target]') && !q('[data-dq-reload]')",
    )
    js("q('[data-dq-reason]').value='确认设计需要保留静帧和黑场'")
    click("[data-dq-confirm]")
    test(
        "新报告人工复核成功",
        "!!q('.dq-note') && !q('[data-dq-confirm]') && q('.dq-note').textContent.includes('确认设计需要保留静帧和黑场')",
    )
    click("[data-dq-close]")
    test(
        "复核不替代整片签字",
        "q('[data-ship-checks]').textContent.includes('等待签字') && q('[data-ship-build]').disabled && q('[data-ship-inspection]').textContent.includes('已复核') && !window.__errs.length",
    )
    assert not bc.api(f"/api/jobs/{movie['job_id']}/review", token)["signatures"]
    confirmed = bc.api(route, token)["report"]
    assert confirmed["confirmed_at"] and confirmed["reason"] == "确认设计需要保留静帧和黑场"


MUTATIONS = [
    ("requested = Math.ceil(frameMs);", "requested = f.start_ms;", "黑场起点实测画面"),
    ("value>0?'晚 ':'早 '", "value>0?'早 ':'晚 '", "音画差值方向与峰值零"),
    ("f.shots.includes(Number(seq[1]))", "true", "精确镜号保留原索引"),
    ("confirm.hidden = count!==rows.length;", "confirm.hidden = false;", "部分提示不能整份复核"),
    (
        "data.version !== comp.version || !comp.sha256",
        "false || !comp.sha256",
        "错版拒绝下载和复核",
    ),
    (
        "if (saved?.token!==data.report?.token) saved=null;",
        "if (false) saved=null;",
        "重检不带旧理由与定位",
    ),
]


def mutations(c, token, fixture, frontend, indexes):
    # 临时副本只供当前服务使用。复用同一份测试成片，每次换新文档和独立 JS 状态。
    target = frontend / "js/delivery-quality.js"
    source = target.read_text()
    c.cmd("Network.setCacheDisabled", cacheDisabled=True)
    movie, route, _ = fixture
    for i in indexes:
        old, bad, label = MUTATIONS[i]
        assert source.count(old) == 1, old
        c.cmd("Page.navigate", url="about:blank")
        assert (
            bc.wait_for(c, "location.href==='about:blank' && document.readyState==='complete'")
            is True
        )
        target.write_text(source.replace(old, bad))
        record = bc.api(route, token)["report"]
        assert not record["confirmed_at"]
        try:
            exercise(c, token, (movie, route, record))
        except AssertionError as e:
            if not e.args or e.args[0][0] != label:
                raise
            assert not c.eval("window.__errs")
            assert not bc.api(route, token)["report"]["confirmed_at"]
            print("精确拦截", label, flush=True)
        else:
            raise AssertionError("漏拦 " + label)
        finally:
            target.write_text(source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None or args.mutations:
        if args.before:
            parser.error("改前截图与变异不能共用一份页面")
        with TemporaryDirectory(prefix="fv-inspection-") as tmp:
            front = Path(tmp) / "frontend"
            shutil.copytree(bc.mc.H.FRONTEND, front)
            with bc.isolated_browser(PROBE, frontend=front) as (c, token), closing(c.s):
                fixture = sample(token)
                indexes = range(len(MUTATIONS)) if args.mutations else [args.case]
                mutations(c, token, fixture, front, indexes)
                if args.mutations:
                    c.cmd("Page.navigate", url="about:blank")
                    assert (
                        bc.wait_for(
                            c, "location.href==='about:blank' && document.readyState==='complete'"
                        )
                        is True
                    )
                    movie, route, _ = fixture
                    exercise(
                        c,
                        token,
                        (movie, route, bc.api(route, token)["report"]),
                        shots=args.screenshots,
                    )
    else:
        with bc.isolated_browser(PROBE, frontend=args.before) as (c, token), closing(c.s):
            exercise(c, token, sample(token), bool(args.before), args.screenshots)
