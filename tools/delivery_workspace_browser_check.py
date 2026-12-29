"""交付中心版本与往返回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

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


if(window.mismatch===path){
 const data=await response.json();
 data.sha256='0'.repeat(64);
 return new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});
}
return response};
"""
)


def seed(token, samples):
    from desktop_delivery_browser_check import seed_delivery
    import desktop_workspace_browser_check as cinema

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, rows = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    sample = seed_delivery(token, pid, eid, rows)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return sample


def exercise(frontend=None, old=False, shots=None, mutations=(), pilot=False):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1" if pilot else "0",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
        FASTVIDEO_COMPOSE_INCREMENTAL="1",
    )
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        fixture = seed(token, shots)
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        for case in mutations:
            file, src, bad, name = MUTATIONS[case]
            target = (frontend / file).resolve(strict=True)
            assert target.is_relative_to(frontend.resolve())
            clean = target.read_text()
            assert clean.count(src) == 1, src
            target.write_text(clean.replace(src, bad))
            try:
                inspect(c, token, fixture, False, None, case)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name, flush=True)
            else:
                raise AssertionError("漏拦 " + name)
            finally:
                target.write_text(clean)
        inspect(c, token, fixture, old, shots, "final")


def inspect(c, token, fixture, old, shots, run):
    js = c.eval
    bc.api(
        "/api/context",
        token,
        "PUT",
        {"project_id": fixture["pid"], "episode_id": fixture["episode"]},
    )

    def test(name, cond, timeout=7):
        if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
            raise AssertionError(
                (
                    name,
                    js(
                        """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),qa('dialog[open],.modal:not([hidden]),.toast,.toast-wrap,[role=alert]').filter(visible).map(e=>e.innerText.slice(0,200)),q('#view-root')?.innerText.slice(0,140),q('.ship-screen video')?.currentTime]"""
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

    version, first = fixture["version"], fixture["first"]
    js_ready = "q('[data-ship-list] [data-batch]') && !q('[data-ship-refresh]').disabled"
    video = "q('.ship-screen video')"
    c.cmd("Page.navigate", url=bc.BASE + f"/?pass={run}#delivery/0/a{version}")
    lib.wait(
        c,
        f"location.search==='?pass={run}' && window.q && !!q('[data-ship]') && !!q('.nav-section-t')",
    )
    test(
        "锁定第二版",
        f"q('[data-ship]')?.dataset.ship==='{version}' && {js_ready} && {video}?.readyState>=2",
        18,
    )
    test(
        "双版与批次相符",
        f"qa('[data-batch]').length==={3 if 'd3' in fixture else 2} && qa('.ship-versions [data-ship-version]').length===2",
    )
    js(f"{video}.currentTime=7.8")
    test(
        "同帧定位",
        f"!{video}.seeking && Math.abs({video}.currentTime-7.8)<0.035 && q('[data-sub-preview]').textContent.includes('潮水')",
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
        js("window.scrollTo(0,0);q('.page-head').scrollIntoView({block:'start'})")
        snap(w)
        geom = js(
            """(()=>{const b=s=>Math.round(q(s).getBoundingClientRect().bottom);return [innerWidth,b('.ship-screen video'),b('[data-ship-build]'),b('.ship-history'),document.documentElement.scrollWidth-document.documentElement.clientWidth]})()"""
        )
        print("几何", geom)
        if not old:
            test(
                f"{w} 无横溢",
                "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1",
            )
            test(
                f"{w} 字幕避开播放控件",
                f"{video}.getBoundingClientRect().bottom - q('[data-sub-preview]').getBoundingClientRect().bottom >= 56",
            )
    if old:
        return
    lib.size(c, 1440, 900)

    js("window.original=q('.ship-screen video')")
    shown = "qa('.sv-list [data-ship-version]:not([hidden])')"
    # D01/v1 与 D02/v2 恰好同号。额外归档一次 v2，才能识别把批次误作版本的错误。
    if "d3" not in fixture:
        route = f"/api/compositions/{version}"
        proof = bc.api(route + "/delivery", token)["proof"]
        receipt = bc.api(
            route + "/deliveries",
            token,
            "POST",
            dict(proof=proof, label="第二版追加母版"),
            timeout=120,
        )
        assert receipt["revision"] == 3 and receipt["composition_id"] == version
        fixture["d3"] = receipt["id"]
        click("[data-ship-refresh]")
    test("追加批次就绪", f"{js_ready} && qa('[data-batch]').length===3")
    setval("[data-sv-search]", "D03", "input")
    test("D03 指向第二版", f"{shown}.length===1 && {shown}[0].dataset.shipVersion==='{version}'")
    snap("按批次查找")
    setval("[data-sv-search]", "D01", "input")
    test("D01 指向原版", f"{shown}.length===1 && {shown}[0].dataset.shipVersion==='{first}'")
    test(
        "筛选外版本禁止打包",
        """q('[data-ship-build]').disabled && visible(q('[data-sv-recover]'))
        && q('[data-sv-outside]').innerText.includes('v2') && q('[data-ship-build]').textContent.includes('筛选外')""",
    )
    js("q('.ship-form').requestSubmit()")
    test("看片与打包提示一致", "q('[data-ship-next]').textContent.includes('请找回本版')")
    snap("筛选外版本")
    for width, height in ((390, 844), (820, 1180), (320, 568)):
        lib.size(c, width, height)
        test(f"{width} 宽找回目标", "visible(q('[data-sv-recover]')) && document.documentElement.scrollWidth<=innerWidth+1")
    lib.size(c, 1440, 900)
    click("[data-sv-recover]")
    test(
        "找回原版不换片不封包",
        """document.activeElement.dataset.svNumber==='2' && !q('[data-sv-search]').value
        && q('[data-sv-outside]').hidden && !q('[data-ship-build]').disabled
        && !sent.some(([path])=>path.endsWith('/deliveries'))""",
    )
    setval("[data-sv-search]", f"#{fixture['job']}", "input")
    test("精确查作业号", f"{shown}.length===1 && {shown}[0].dataset.shipVersion==='{version}'")
    setval("[data-sv-search]", "v11", "input")
    test(
        "不存在不切版",
        f"{shown}.length===0 && q('[data-sv-count]').innerText.includes('未找到')",
    )
    click("[data-sv-reset]")
    click("[data-sv-target]")
    test("重置与仅项目目标", f"{shown}.length===2 && q('[data-sv-target]').ariaPressed==='true'")
    test("筛选不打断播放器", f"{video}===original && Math.abs(original.currentTime-7.8)<0.035")
    click("[data-ship-sub]")
    test(
        "隐藏叠字不取消交付字幕",
        """q('[data-sub-preview]').hidden && q('[name=subtitles][value=srt]').checked""",
    )
    click("[data-ship-sub]")
    test(
        "恢复预览字幕",
        """!q('[data-sub-preview]').hidden && q('[data-sub-preview]').textContent.includes('等一下')""",
    )
    path = f"/api/compositions/{version}/delivery"
    setval("[name=label]", "校样", "input")
    js(f"window.offline='{path}'")
    click("[data-ship-refresh]")
    test(
        "核对断网禁用旧凭据",
        """!q('[data-ship-refresh]').disabled && q('[data-ship-build]').disabled && q('[data-quality-open]').disabled && q('[data-ship-review]').disabled && !q('[data-ship-download]') && !q('[data-ship-checks]').children.length && q('[data-ship-next]').textContent.includes('请重新核对')""",
    )
    setval("[data-sv-search]", "D03", "input")
    test(
        "三个禁用操作关联可见的断网原因",
        """qa('#ship-gate-note').length===1 && visible(q('#ship-gate-note'))
        && q('#ship-gate-note').innerText.includes('请重新核对')
        && ['[data-ship-build]','[data-quality-open]','[data-ship-review]'].every(s=>
          q(s).disabled && q(s).getAttribute('aria-describedby')==='ship-gate-note')""",
    )
    test("离线批次不误报等待", "q('[data-sv-count]').innerText.includes('请重新核对')")
    js("window.offline=''")
    click("[data-ship-refresh]")
    test(
        "断网重试保留配置和时刻",
        f"{js_ready} && q('[name=label]').value==='校样' && !q('[data-ship-build]').disabled && Math.abs({video}.currentTime-7.8)<0.035",
    )
    test("恢复后批次重新匹配", f"{shown}.length===1 && {shown}[0].dataset.shipVersion==='{version}'")
    click("[data-sv-reset]")
    js(f"window.mismatch='{path}'")
    click("[data-ship-refresh]")
    test(
        "摘要错配禁止打包",
        "q('[data-ship-build]').disabled && !q('[data-ship-reopen]').hidden && !q('[data-ship-download]') && !q('[data-ship-refresh]').disabled",
    )
    js("window.mismatch=''")
    click("[data-ship-refresh]")
    test("凭据恢复", js_ready)
    click("[data-ship-review]")
    rev = "q('#job-review-detail video')"
    test(
        "送审核对版本并保留时间",
        f"""q('[data-go-delivery]')?.dataset.goDelivery==='{version}' && Math.abs({rev}?.currentTime-7.8)<0.035""",
    )
    snap("审核中心")
    js(f"{rev}.currentTime=8.25")
    test("审核微调", f"!{rev}.seeking && Math.abs({rev}.currentTime-8.25)<0.035")
    click("[data-go-delivery]")
    test(
        "返回交付同版同帧",
        f"!!q('[data-ship]') && {js_ready} && Math.abs({video}?.currentTime-8.25)<0.035",
    )
    click("[data-compose]")
    test(
        "成片中心同版同帧",
        f"""!!q('[data-composition-id="{version}"]') && Math.abs(q('.cp-video')?.currentTime-8.25)<0.035""",
    )
    click("[data-go-delivery]")
    test(
        "成片返回",
        f"!!q('[data-ship]') && {js_ready} && Math.abs({video}?.currentTime-8.25)<0.035",
    )
    js(f"window.hold='{path}'")
    click("[data-ship-refresh]")
    test(
        "重核中保护旧下载和表单",
        "typeof window.resume==='function' && q('[data-ship-list]').inert && q('[data-options]').inert && q('[data-ship-build]').disabled",
    )
    click(f'.sv-list [data-ship-version="{first}"]')
    test(
        "选历史版默认禁止打包",
        f"""q('[data-ship]')?.dataset.ship==='{first}' && {js_ready} && q('[data-ship-build]').disabled && !q('[name=older]').checked""",
    )
    js("window.hold='';window.resume();new Promise(ok=>setTimeout(ok,180))")
    test(
        "迟到响应不覆盖旧版",
        f"""q('[data-ship-download]')?.dataset.shipDownload==='{fixture["d1"]}' && q('[data-ship-next]').textContent.includes('仍用 v1')""",
    )
    js(f"{video}.currentTime=5.1")
    test("旧版播放就绪", f"{video}.readyState>=2 && Math.abs({video}.currentTime-5.1)<0.035")
    click("[name=older]")
    test("明确选旧版后才允许打包", "!q('[data-ship-build]').disabled")
    snap("历史版")
    click("[data-progress]")
    test(
        "项目工作台标明返回版",
        f"""q('[data-return-shipment]')?.dataset.returnShipment==='{first}'""",
    )
    snap("工作台")
    click("[data-return-shipment]")
    test(
        "返回历史交付保留时刻重新确认",
        f"q('[data-ship]')?.dataset.ship==='{first}' && {js_ready} && Math.abs({video}?.currentTime-5.1)<0.035 && !q('[name=older]').checked && q('[data-ship-build]').disabled",
    )
    test(
        "无自动打包与签字",
        "!window.sent.some(([p])=>/\\/(jobs|deliveries|review-sign|quality)$/.test(p)) && !window.__errs.length",
    )
    # 在已打开的 v2 之外提交 v3，不调 Worker，读真实排队状态和空摘要。
    click(f'.sv-list [data-ship-version="{version}"]')
    test(
        "切回第二版",
        f"{js_ready} && q('[data-ship]').dataset.ship==='{version}' && !q('[name=older]')",
    )
    setval("[name=label]", "待核样片", "input")
    click("[name=profiles][value=square]")
    setval("[data-sv-search]", "v3", "input")
    project = f"/api/projects/{fixture['pid']}"
    body = dict(episode_id=fixture["episode"], fps=24, source_audio="auto")
    plan = bc.api(project + "/composition-plan", token, "POST", body)
    queued = bc.api(
        project + "/compositions", token, "POST", dict(body, expected_timeline=plan["digest"])
    )
    assert queued["version"] == 3 and not queued["sha256"]
    click("[data-ship-refresh]")
    test(
        "补读新增版本保留筛选",
        f"{js_ready} && {shown}.length===1 && {shown}[0].dataset.svNumber==='3' && q('.sv-list em').closest('button').dataset.svNumber==='3' && qa('.sv-list em').length===1",
    )
    test(
        "新增版本保留选择但须确认",
        """q('[name=label]').value==='待核样片' && q('[value=square]').checked && !q('[name=older]').checked && q('[data-ship-build]').disabled""",
    )
    click('.sv-list [data-sv-number="3"]')
    test(
        "合成排队中仍可查同集交付",
        f"""{js_ready} && q('[data-ship]').dataset.ship==='{queued["id"]}' && qa('[data-batch]').length===3 && q('[data-ship-next]').innerText.includes('尚无可检查的成片') && q('[data-ship-reopen]').hidden && q('[data-ship-build]').disabled && !q('[data-ship-download]')""",
    )
    test(
        "未就绪不误报签字与可打包",
        """!q('[data-ship-checks]').children.length && !q('[data-ship-build]').classList.contains('primary') && q('[data-ship-build]').textContent==='暂不可打包'""",
    )
    snap("合成排队中")
    click('.sv-list [data-sv-number="2"]')
    test(
        "排队中可切回已有母版",
        f"{js_ready} && q('[data-ship]').dataset.ship==='{version}' && !q('[name=older]').checked && q('[data-ship-build]').disabled && !window.__errs.length",
    )
    # 在同一项目其他集启动，深链必须带回原分集。
    other = bc.api(f"/api/projects/{fixture['pid']}/episodes", token, "POST", {"title": "暂未交付"})
    bc.api("/api/context", token, "PUT", {"project_id": fixture["pid"], "episode_id": other["id"]})
    c.cmd("Page.navigate", url=bc.BASE + f"/?target=deep#delivery/0/a{version}")
    lib.wait(c, "location.search==='?target=deep' && window.q && !!q('[data-ship]')")
    test(
        "交付链接校准分集",
        f"q('#cur-episode').textContent.includes('第 1 集') && q('[data-film-episode]').value==='{fixture['episode']}' && {js_ready}",
    )
    click("#ep-pick")
    click(f'#ep-menu [data-id="{other["id"]}"]')
    test(
        "换集不保留旧版凭据",
        f"""q('[data-ship]')?.dataset.episode==='{other["id"]}' && !!q('.ship-start') && !q('[data-ship-download]') && !q('[data-ship-build]') && !window.__errs.length""",
    )
    snap("空分集")


MUTATIONS = [
    ("js/views/delivery.js", "busy || outside ||", "busy ||", "筛选外版本禁止打包"),
    ("js/workspace/delivery-versions.js", "match[1]==='d'", "false", "D03 指向第二版"),
    ("js/views/delivery.js", "comp.sha256!==data.sha256", "false", "摘要错配禁止打包"),
    (
        "js/views/delivery.js",
        "reviewReturn:exportPosition(row,video)}));\n      // 首次",
        "reviewReturn:null}));\n      // 首次",
        "送审核对版本并保留时间",
    ),
    (
        "js/views/production.js",
        "localPosition('film-transfer').from=back.position",
        "localPosition('film-transfer').from=null",
        "返回历史交付保留时刻重新确认",
    ),
    (
        "js/views/delivery.js",
        'data-ship-review aria-describedby="ship-gate-note"',
        'data-ship-review aria-describedby="missing-note"',
        "三个禁用操作关联可见的断网原因",
    ),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--pilot", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    group.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    args = parser.parse_args()
    if args.case is not None or args.mutations:
        with tempfile.TemporaryDirectory(prefix="fv-ship-") as tmp:
            front = Path(tmp) / "frontend"
            shutil.copytree(bc.mc.H.FRONTEND, front)
            exercise(
                front,
                False,
                args.screenshots,
                range(len(MUTATIONS)) if args.mutations else [args.case],
                args.pilot,
            )
    else:
        exercise(args.before, bool(args.before), args.screenshots, pilot=args.pilot)
