"""成片中心回归。使用本地样片或测试图案，不调用模型。"""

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
const response=await monitor(input,opt);
if(window.changedSign===path){
 const data=await response.json();
 data.signed=!data.signed;
 return Response.json(data);
}
if(window.wrongEpisode===path){
 const data=await response.json();
 data.episode_id+=1;
 return Response.json(data);
}
if(window.mismatch===path){
 const data=await response.json();
 data.sha256='0'.repeat(64);
 return new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});
}
return response};
"""
)


def seed(token, samples):
    from desktop_composition_sample import seed_cut
    import desktop_workspace_browser_check as cinema

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, rows = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    sample = seed_cut(token, pid, eid, rows, with_subtitle=True)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return sample


def exercise(frontend=None, old=False, shots=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
        FASTVIDEO_COMPOSE_INCREMENTAL="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        fixture = seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),qa('dialog[open],.modal:not([hidden]),.toast,.toast-wrap,[role=alert]').filter(visible).map(e=>e.innerText.slice(0,200)),q('#view-root')?.innerText.slice(0,140),q('.cp-video')?.currentTime]"""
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
                ("改前" if old else "改后") + "-" + str(name),
                delay=1100 if name == 1440 else 380,
            )

        bc.viewport(c, 1440, 900)

        version = fixture["version"]
        c.cmd("Page.navigate", url=bc.BASE + "/#composition")
        lib.wait(c, "window.q && !!q('[data-open-comp]') && !!q('.nav-section-t')")
        test("两个版本", "qa('[data-open-comp]').length===2")
        if not old:
            test("普通入口加载多轨", "!!q('.film-reel')", 15)
        if shots:
            snap("工作版")
        click(f'[data-open-comp="{version}"]')
        test(
            "播放就绪",
            f"q('[data-composition-id=\"{version}\"] .cp-video')?.readyState>=2 && !!q('[data-return-composition],[data-review-composition]')",
        )
        js("q('.cp-video').currentTime=7.8")
        test(
            "同素材定位", "!q('.cp-video').seeking && Math.abs(q('.cp-video').currentTime-7.8)<0.04"
        )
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
            js(
                "q('#cp-detail-host').scrollIntoView({block:'start'})"
                if old
                else "q('.fc-desk .page-head').scrollIntoView({block:'start'})"
            )
            if not old and w <= 390:
                test(
                    f"{w} 分集和版本同排",
                    """(()=>{
                    const rect=s=>{const el=q(s);return (el.closest('.fv-pick')||el).getBoundingClientRect()};
                    const e=rect('[data-film-episode]'), v=rect('[data-film-version]');
                    return Math.abs(e.top-v.top)<2 && e.width>96 && v.width>96 && e.right<=v.left && v.right<=document.documentElement.clientWidth;
                })()""",
                )
                click("[data-fc-actions]")
                test(
                    f"{w} 审核与导出直达",
                    "document.activeElement===q('.fc-side') && q('[data-review-composition]').getBoundingClientRect().bottom<=innerHeight",
                )
                click("[data-fc-preview]")
            if shots:
                snap(w)
            if not old:
                test(
                    f"{w} 根节点无横溢",
                    "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1",
                )
        if old:
            return
        lib.size(c, 1440, 900)

        media = bc.api(f"/api/compositions/{version}", token)
        n = len(media["audio"])
        assert n > 0, media.keys()
        js("q('.film-sources').open=true")
        print(
            "音频记录",
            n,
            js(
                "[qa('.film-sources .cp-sub').map(e=>e.textContent),q('.film-sources .cp-audios')?.children.length]"
            ),
        )
        test(
            "音频数按实际记录",
            f"""q('.film-sources .cp-audios')?.children.length==={n} && [...qa('.film-sources .cp-sub')].some(el=>el.textContent==='音频（{n}）')""",
        )
        js("q('.film-sources').open=false")
        test("字幕随包与烧录区分", "q('.fc-foot').textContent.includes('MP4 未烧录')")
        js("window.original=q('.cp-video')")
        click("[data-fc-browse]")
        test("一键到版本库", "document.activeElement===q('[data-fc-search]')")
        setval("[data-fc-search]", " v1 ", "input")
        rows = "qa('[data-comp-list] tr:not([hidden])')"
        test("精确版本筛选", f"{rows}.length===1 && {rows}[0].dataset.cutId==='{fixture['first']}'")
        setval("[data-fc-status]", "active")
        test(
            "空筛选可恢复", f"!{rows}.length && q('[data-fc-count]').innerText.includes('没有匹配')"
        )
        click("[data-fc-reset]")
        click("[data-fc-here]")
        setval("[data-fc-search]", "第 1 集", "input")
        test("集名和仅本集", f"{rows}.length===2 && q('[data-fc-here]').ariaPressed==='true'")
        snap("版本库")
        setval("[data-fc-search]", "#" + str(fixture["job"]), "input")
        test("作业号精确筛选", f"{rows}.length===1 && {rows}[0].dataset.cutId==='{version}'")
        click("[data-fc-reset]")
        click("[data-fc-top]")
        test(
            "筛选不重建播放器",
            "q('.cp-video')===original && Math.abs(original.currentTime-7.8)<0.04",
        )
        delivery = f"/api/compositions/{version}/delivery"
        js(f"window.offline='{delivery}'")
        click("[data-fc-check]")
        test(
            "断网不误报可交付",
            "q('[data-fc-proof]').textContent.includes('未能核对') && !q('.fc-proof') && !q('[data-fc-check]').disabled",
        )
        js(f"window.offline='';window.mismatch='{delivery}'")
        click("[data-fc-check]")
        test(
            "拒绝错版交付凭证",
            "q('[data-fc-proof]').textContent.includes('来源已变化') && !q('.fc-proof')",
        )
        js("window.mismatch=''")
        click("[data-fc-check]")
        test(
            "可重试且普通下载不替代整条签字",
            f"""q('.fc-proof')?.textContent.includes('等待签字') && !!q('[data-export-composition="{version}"]') && !!q('[data-download-composition]')""",
        )
        snap("交付核对")
        js(f"window.changedSign='{delivery}'")
        click("[data-fc-check]")
        test(
            "签字已变时收起旧导出",
            "q('[data-fc-proof]').textContent.includes('签字已变化') && !q('[data-export-composition]').getClientRects().length",
        )
        js("window.changedSign=''")
        click("[data-fc-check]")
        test(
            "重读原版恢复入口和播放位置",
            "q('[data-go-delivery]')?.getClientRects().length>0 && Math.abs(q('.cp-video')?.currentTime-7.8)<0.04 && q('.cp-video')!==original",
        )

        click("[data-go-delivery]")
        ship = ".ship-screen video"
        test(
            "交付中心锁定原版",
            f"""!!q('[data-ship="{version}"]') && q('{ship}')?.readyState>=2 && q('[data-ship-build]').disabled && q('[data-ship-checks]').innerText.includes('等待签字')""",
        )
        test("交付中心恢复播放头", f"Math.abs(q('{ship}').currentTime-7.8)<0.04")
        snap("交付中心")
        js(f"q('{ship}').currentTime=8.1")
        test("交付中心微调", f"!q('{ship}').seeking && Math.abs(q('{ship}').currentTime-8.1)<0.04")
        js(f"window.offline='/api/jobs/{fixture['job']}/review'")
        click("[data-compose]")
        test(
            "签字读取失败可重试",
            "!!q('[data-fc-review-retry]') && q('.cp-video')?.readyState>=2 && q('.fc-actions').textContent.includes('签字状态未知')",
        )
        test("交付返回保留播放头", "Math.abs(q('.cp-video').currentTime-8.1)<0.04")
        js("window.offline=''")
        click("[data-fc-review-retry]")
        test(
            "恢复签字后仍是原片原时刻",
            f"""!!q('[data-composition-id="{version}"] [data-review-composition]') && !q('[data-fc-review-retry]') && Math.abs(q('.cp-video')?.currentTime-8.1)<0.04""",
        )
        click("[data-review-composition]")
        test(
            "送审保留位置",
            f"""!!q('[data-return-composition="{version}"]') && Math.abs(q('#job-review-detail video')?.currentTime-8.1)<0.04""",
        )
        click("[data-return-composition]")
        test(
            "审核返回播放头",
            "!!q('[data-go-delivery]') && Math.abs(q('.cp-video')?.currentTime-8.1)<0.04",
        )
        js(f"window.hold='{delivery}'")
        click("[data-fc-check]")
        test("请求中防连击", "typeof window.resume==='function' && q('[data-fc-check]').disabled")
        setval("[data-film-version]", fixture["first"])
        test("切到另一版", f"""!!q('[data-composition-id="{fixture["first"]}"] [data-fc-check]')""")
        js("window.hold='';window.resume();new Promise(resolve=>setTimeout(resolve,250))")
        test(
            "同集切版保持时间，迟到结果不覆盖新版本",
            "!q('.fc-proof') && !q('[data-fc-check]').disabled && Math.abs(q('.cp-video').currentTime-8.1)<0.04",
        )
        click("[data-fc-check]")
        test(
            "旧版需另行确认",
            "q('[data-fc-proof]').textContent.includes('仍用 v1 需在交付设置中确认')",
        )
        js(f"window.wrongEpisode='/api/compositions/{version}'")
        setval("[data-film-version]", version)
        test(
            "详情拒绝错集回包",
            "!!q('#cp-detail-host [data-retry]') && !q('.cp-video') && !q('[data-go-delivery]') && q('#cp-detail-host').innerText.includes('分集不符')",
        )
        js("window.wrongEpisode=''")
        click("#cp-detail-host [data-retry]")
        test("详情重试核准版本", f"""!!q('[data-composition-id="{version}"] .cp-video')""")
        click("[data-fc-work]")
        test(
            "普通入口可回多轨工作版",
            "!!q('[data-film] .film-reel') && !q('#cp-detail-host') && q('[data-film-version]').value===''",
        )
        js(f"window.offline='/api/projects/{fixture['pid']}/composition-precheck'")
        click("[data-new-comp]")
        test("预检异常可重试", "!!q('[data-fc-precheck]')")
        js("window.offline=''")
        click("[data-fc-precheck]")
        test("合成预检恢复", "!!q('#cp-pre .chip') && !q('[data-fc-precheck]')")
        test(
            "无隐式生成签字打包或前端异常",
            "!window.sent.some(([p])=>/\\/(jobs|compositions|deliveries|review-sign|delivery)$/.test(p)) && !window.__errs.length",
        )

        other = bc.api(
            f"/api/projects/{fixture['pid']}/episodes", token, "POST", {"title": "另一集"}
        )
        bc.api(
            "/api/context", token, "PUT", {"project_id": fixture["pid"], "episode_id": other["id"]}
        )
        c.cmd("Page.navigate", url=bc.BASE + f"/?deep=1#composition/0/a{version}")
        lib.wait(c, "window.q && !!q('[data-go-delivery]')")
        test(
            "跨集深链以本版为准",
            f"q('#cp-ep')?.options.length===2 && q('#cp-ep').value==='{fixture['episode']}' && q('[data-film-episode]').value==='{fixture['episode']}'",
        )
        click("[data-fc-here]")
        test(
            "仅本集与合成目标一致",
            f"{rows}.length===2 && q('[data-fc-here]').ariaPressed==='true' && !window.__errs.length",
        )

        test("跨集深链同步顶栏", "q('#cur-episode').textContent.includes('第 1 集')")
        click("#ep-pick")
        other_row = f'#ep-menu [data-id="{other["id"]}"]'
        test("全局切集菜单", f"!!q('{other_row}')")
        click(other_row)
        test(
            "全局换集离开旧成片",
            f"!!q('[data-film]') && !q('[data-composition-id]') && q('#cp-ep')?.value==='{other['id']}' && q('[data-film-version]')?.value==='' && !location.hash.includes('/a') && !window.__errs.length",
        )


MUTATIONS = [
    (
        "js/views/composition.js",
        "音频（${d.audio.length}）",
        "音频（${audio.length}）",
        "音频数按实际记录",
    ),
    ("js/film-library.js", "Number(d.cutVersion)===Number(version[1])", "true", "精确版本筛选"),
    ("js/film-library.js", "desk.sha256!==d.sha256", "false", "拒绝错版交付凭证"),
    (
        "js/views/delivery.js",
        "seekMedia(video,from.time,signal);",
        "seekMedia(video,0,signal);",
        "交付中心恢复播放头",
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
