"""在临时项目实测交付历史、文件核对与原生下载，不对本机项目写入。"""

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
from contextlib import closing
from pathlib import Path

import desktop_delivery_browser_check as delivery
import library_touch_browser_check as lib
import production_browser_check as bc

SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "day"),
    (820, 1180, "night"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def seed(token, photos):
    tide = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    args = delivery.seed_delivery(
        token,
        *delivery.seed(
            token, tide if photos and (tide / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
        ),
    )
    route = f"/api/compositions/{args['version']}"
    desk = bc.api(route + "/delivery", token)
    data = dict(
        proof=desk["proof"],
        label="声画对照",
        profiles=[],
        subtitles=["srt", "vtt"],
        mix=True,
        stems=["dialogue", "sfx"],
    )
    last = bc.api(route + "/deliveries", token, "POST", data, timeout=120)
    assert last["revision"] == 3
    bc.api("/api/context", token, "PUT", {"project_id": args["pid"], "episode_id": args["episode"]})
    return args, last


def inspect_history(c, token, args, last, old, photos, case):
    js = c.eval
    target = last["id"]
    batch = f'[data-batch="{target}"]'

    def test(name, expr, timeout=5):
        if bc.wait_for(c, "Boolean(" + expr + ")", timeout=timeout) is not True:
            raise AssertionError(
                (
                    name,
                    js(
                        """[location.hash,window.__errs,q('[data-ship-list]')?.innerText.slice(0,520),q('[data-ship-next]')?.innerText]"""
                    ),
                )
            )
        print("通过", name, flush=True)

    def click(selector):
        js(f"q({json.dumps(selector)}).click()")

    def fill(selector, value):
        js(
            f"(()=>{{const input=q({json.dumps(selector)});input.value={json.dumps(value)};input.dispatchEvent(new Event('input',{{bubbles:true}}))}})()"
        )

    def snap(name):
        bc.capture(c, photos, ("清单-改前-" if old else "清单-改后-") + str(name))

    bc.viewport(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?history={case}#delivery/a{args['version']}")
    lib.wait(
        c,
        f"location.search==='?history={case}' && window.q && !!q('[data-ship-list] [data-batch]')",
    )
    test("同集三批", "qa('[data-batch]').length===3")
    test(
        "D03 精确地址",
        f"""q('{batch} [data-ship-download]')?.getAttribute('href')==='/api/deliveries/{target}/package.zip'""",
    )
    click(batch + " summary")
    test(
        "D03 清单可读",
        f"""q('{batch} .ship-proof')?.innerText.includes('audio/dialogue.wav')""",
    )
    for w, h, theme in SIZES:
        lib.size(c, w, h, theme)
        js("q('.ship-history').scrollIntoView({block:'start'})")
        snap(w)
        if not old:
            if w <= 820:
                test(
                    f"{w} 触控目标",
                    """[...qa('.dh-root :is(.btn,summary)')].every(e=>!e.getClientRects().length || e.getBoundingClientRect().height>=39.5)""",
                )
            test(
                f"{w} 不横溢",
                """document.documentElement.scrollWidth<=document.documentElement.clientWidth+1 && [...qa('.ship-history :is(button,summary,a,input)')].every(e=>!e.getClientRects().length || (e.getBoundingClientRect().left>=-1 && e.getBoundingClientRect().right<=document.documentElement.clientWidth+1))""",
            )
    if old:
        return
    lib.size(c, 1440, 900)

    prefix = batch + " "
    manifest = last["manifest"]
    count = len(manifest["files"])
    test("明细按需装载", "qa('[data-batch] .dh-files').length===1")
    test(
        "三批变化和移除",
        f"""q('{prefix}summary').textContent.includes("减少 1 份") && q('{prefix}[data-dh-removed]').textContent.includes("review.mp4")""",
    )
    test("清单精确条数", f"""qa('{prefix}[data-dh-file]').length==={count}""")
    for t, expected in [("audio", 3), ("subtitles", 2), ("video", 1), ("changes", 4)]:
        click(prefix + f'[data-dh-group="{t}"]')
        test(
            "筛选 " + t,
            f"""qa('{prefix}[data-dh-file]:not([hidden])').length==={expected} && q('{prefix}[data-dh-group="{t}"]').ariaPressed==='true'""",
        )
    click(prefix + '[data-dh-group=""]')
    click(prefix + "[data-dh-check]")
    fill(prefix + "[data-dh-verify]", last["sha256"].upper())
    test("ZIP 摘要精确匹配", f"""q('{prefix}[data-dh-result]').textContent==='摘要一致'""")
    fill(prefix + "[data-dh-verify]", "0" * 64)
    test("拒绝错包摘要", f"""q('{prefix}[data-dh-result]').textContent.includes('不一致')""")
    fill(prefix + "[data-dh-verify]", "A")
    test("拒绝不完整摘要", f"""q('{prefix}[data-dh-result]').textContent.includes('64 位')""")
    fill(prefix + "[data-dh-verify]", last["sha256"])
    js(
        "Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText: async text=>{window.copied=text}}})"
    )
    click(prefix + ".dh-sum [data-dh-copy]")
    test("复制 ZIP 摘要", f"window.copied==='{last['sha256']}'")
    click(prefix + ".dh-files [data-dh-copy]")
    test("复制母版摘要", f"window.copied==='{manifest['source_sha256']}'")
    test("切换摘要清除旧反馈", f"q('{prefix}.dh-sum [data-dh-copy]').textContent==='复制'")
    js("navigator.clipboard.writeText=()=>Promise.reject(new Error('离线'))")
    click(prefix + ".dh-files li:last-child [data-dh-copy]")
    test(
        "复制失败手动选择",
        f"""window.getSelection().toString()==='{manifest["files"][-1]["sha256"]}' && q('{prefix}[data-dh-note]').textContent.includes('手动')""",
    )
    js("window.getSelection().removeAllRanges()")
    click(prefix + ".dh-shots summary")
    test("6 镜来源", f"qa('{prefix}.dh-shots li').length===6")
    js(f"q('{prefix}.ship-proof').scrollIntoView({{block:'start'}})")
    snap("来源")
    click(prefix + ".dh-shots summary")
    click(prefix + "[data-dh-check]")
    rows = "qa('[data-batch]:not([hidden])')"
    fill("[data-dh-search]", "D02")
    test("精确批次筛选", f"{rows}.length===1 && {rows}[0].dataset.batch==='{args['d2']}'")
    fill("[data-dh-search]", " v2 ")
    test("合成版本筛选", f"{rows}.length===2 && !q('{batch}').hidden")
    fill("[data-dh-search]", "Master.Vtt")
    test("文件名筛选", f"{rows}.length===1 && !q('{batch}').hidden")
    fill("[data-dh-search]", "初次交付")
    test("按备注查批次", f"{rows}.length===1 && {rows}[0].dataset.batch==='{args['d1']}'")
    click("[data-dh-current]")
    test("无结果可重置", f"!{rows}.length && q('[data-dh-count]').textContent.includes('重置')")
    click("[data-dh-reset]")
    test("重置返回三批", f"{rows}.length===3 && q('{prefix}[data-dh-manifest]').open")
    click("[data-dh-available]")
    test(
        "仅看可下载",
        f"{rows}.length===2 && !q('[data-batch=\"{args['d1']}\"] [data-ship-download]')",
    )
    click("[data-dh-reset]")
    base = bc.api(f"/api/compositions/{args['version']}/delivery", token)
    js("window.base=" + json.dumps(base, ensure_ascii=False))
    js("""(async()=>{
    const {historyPanel}=await import('/js/ui/delivery-list.js');
    window.probeDesk=patch=>{
        const desk=structuredClone(window.base);
        patch(desk,desk.history[0],desk.history[0].manifest);
        const ui=document.createElement('div');
        ui.innerHTML=historyPanel(desk);
        return !!ui.querySelector('[data-batch="'+desk.history[0].id+'"] [data-ship-download]');
    };
    })()""")
    test("有效包允许下载", "window.probeDesk(()=>{})")
    for patch, name in [
        ("m.source_sha256='x'", "拒绝错源片"),
        ("m.episode_id++", "拒绝错集"),
        ("m.sign_id++", "拒绝旧签字"),
        ("p.present=false", "拒绝损坏包"),
        ("d.blockers=['待复核']", "拒绝未复核"),
    ]:
        test(name, "!window.probeDesk((d,p,m)=>{" + patch + "})")
    test("查看不产生发起记录", "q('[data-dh-log-count]').textContent==='0'")
    directory = bc.mc.TMP / f"history-download-{case}"
    directory.mkdir(exist_ok=True)
    c.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(directory))
    js(f"q('{prefix}[data-ship-download]').scrollIntoView({{block:'center'}})")
    x, y = js(
        f"""new Promise(r=>requestAnimationFrame(()=>{{const el=q('{prefix}[data-ship-download]').getBoundingClientRect();r([el.left+el.width/2,el.top+el.height/2])}}))"""
    )
    for event in ("mousePressed", "mouseReleased"):
        c.cmd("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)
    test(
        "原生下载发起计数",
        "q('[data-dh-log-count]').textContent==='1' && q('[data-dh-download-note]').textContent.includes('已发起 D03')",
    )
    end = time.monotonic() + 12
    download = directory / "EP001_v2_D03.zip"
    while time.monotonic() < end and not download.is_file():
        time.sleep(0.08)
    assert download.is_file(), list(directory.iterdir())
    assert hashlib.sha256(download.read_bytes()).hexdigest() == last["sha256"]
    print("通过 原生 ZIP 下载、批次与摘要", download.stat().st_size, last["sha256"], flush=True)
    click("[data-dh-log]")
    test(
        "发起记录标识限制",
        """q('.dh-log').innerText.includes('是否保存成功') && q('.dh-log li').textContent.includes('D03 · v2')""",
    )
    js("q('.ship-history').scrollIntoView({block:'start'})")
    snap("发起记录")
    fill("[data-dh-search]", "D01")
    click("[data-dh-locate]")
    test(
        "从记录直达原批次",
        f"""!q('{batch}').hidden && q('{prefix}details').open && q('[data-dh-search]').value===''""",
    )
    test(
        "记录仅含最小字段",
        """(()=>{
      const keys=Object.keys(localStorage).filter(k=>k.startsWith('fv.delivery.attempts.1.'));
      const records=JSON.parse(localStorage.getItem(keys[0]));
      return keys.length===1 && records.length===1 && Object.keys(records[0]).sort().join(',')==='at,digest,id';
    })()""",
    )
    js("""(async()=>{
      const {store}=await import('/js/store.js');
      const key='fv.delivery.attempts.1.'+[store.user.id,store.currentId,store.currentEpisodeId].join('.');
      const data=localStorage.getItem(key);
      if (!data) return;
      window.record={key,data};
      localStorage.setItem(key,JSON.stringify([{...JSON.parse(data)[0],digest:'stale'}]));
      localStorage.setItem('fv.delivery.attempts.1.'+[store.user.id+1,store.currentId,store.currentEpisodeId].join('.'),data);
    })()""")
    click("[data-dh-log]")
    click("[data-dh-log]")
    test(
        "其他账号与摘要过期记录均不展示",
        "window.record && q('[data-dh-log-count]').textContent==='0'",
    )
    js("localStorage.setItem(window.record.key,window.record.data)")
    click("[data-dh-log]")
    click("[data-dh-log]")
    test("打开记录同步同账号新操作", "q('[data-dh-log-count]').textContent==='1'")
    old = js("performance.timeOrigin")
    c.cmd("Page.reload", ignoreCache=True)
    test(
        "重载保留本浏览器记录",
        f"""performance.timeOrigin!=={old} && window.q && q('[data-dh-log-count]')?.textContent==='1'""",
        12,
    )
    click(f'[data-batch="{args["d1"]}"] [data-history-target]')
    test(
        "跨版本直达 D01",
        f"""!!q('[data-ship="{args["first"]}"] [data-batch="{args["d1"]}"] details[open]') && !!q('[data-ship-download="{args["d1"]}"]') && !q('[data-ship-download="{target}"]')""",
        10,
    )
    test(
        "回到旧版仅查看不误记",
        "q('[data-dh-log-count]').textContent==='1' && !window.__errs.length",
    )

    # 限制浏览器本地存储，发起动作仍保留原生下载。
    js("""(()=>{
       const write=Storage.prototype.setItem;
       Storage.prototype.setItem=function(key,v){
          if(key.startsWith('fv.delivery.attempts.')) throw new Error('测试配额不足');
          return write.call(this,key,v);
       };
       q('[data-ship-download]').scrollIntoView({block:'center'});
    })()""")
    x, y = js(
        """new Promise(r=>requestAnimationFrame(()=>{const el=q('[data-ship-download]').getBoundingClientRect();r([el.left+el.width/2,el.top+el.height/2])}))"""
    )
    for event in ("mousePressed", "mouseReleased"):
        c.cmd("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)
    test(
        "本地存储不可用时明示临时记录",
        "q('[data-dh-download-note]').textContent.includes('仅在当前页面') && q('[data-dh-log-count]').textContent==='2' && !window.__errs.length",
    )
    original = directory / "EP001_v1_D01.zip"
    end = time.monotonic() + 12
    while time.monotonic() < end and not original.is_file():
        time.sleep(0.08)
    earlier = next(x for x in base["history"] if x["id"] == args["d1"])
    assert (
        original.is_file()
        and hashlib.sha256(original.read_bytes()).hexdigest() == earlier["sha256"]
    )
    print("通过 禁用本地存储不影响原生旧版下载", flush=True)


MUTATIONS = [
    ("js/ui/delivery-list.js", "Number(batch[1])===p.revision", "true", "精确批次筛选"),
    ("js/ui/delivery-list.js", "m.source_sha256===d.sha256", "true", "拒绝错源片"),
    ("js/ui/delivery-list.js", "m.sign_id===d.sign_id", "true", "拒绝旧签字"),
    (
        "js/ui/delivery-manifest.js",
        "const match=value===p.sha256;",
        "const match=true;",
        "拒绝错包摘要",
    ),
    (
        "js/ui/delivery-downloads.js",
        "attempts.unshift({id:p.id,digest:p.sha256,at:Date.now()});",
        "void p;",
        "原生下载发起计数",
    ),
]


def run(frontend, old, photos, mutations):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1"
    )
    with bc.isolated_browser(lib.RECORD, frontend=frontend) as (c, token), closing(c.s):
        args, last = seed(token, photos)
        # 同一隔离库只合成一次。每次切换一次性前端副本，强制加载全新文档，并在最后重跑原版。
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        for case in mutations:
            path, src, bad, name = MUTATIONS[case]
            target = (frontend / path).resolve(strict=True)
            assert target.is_relative_to(frontend.resolve())
            clean = target.read_text()
            assert clean.count(src) == 1, path
            target.write_text(clean.replace(src, bad))
            try:
                inspect_history(c, token, args, last, False, None, case)
            except AssertionError as exc:
                if not exc.args or exc.args[0][0] != name:
                    raise
                print("精确拦截", name, flush=True)
            else:
                raise AssertionError("漏拦 " + name)
            finally:
                target.write_text(clean)
        inspect_history(c, token, args, last, old, photos, "final")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    group.add_argument("--case", type=int, choices=range(len(MUTATIONS)))
    opts = parser.parse_args()
    if opts.mutations or opts.case is not None:
        with tempfile.TemporaryDirectory(prefix="fv-dh-") as tmp:
            front = Path(tmp) / "frontend"
            shutil.copytree(bc.mc.H.FRONTEND, front)
            run(
                front,
                False,
                opts.screenshots,
                range(len(MUTATIONS)) if opts.mutations else [opts.case],
            )
    else:
        run(opts.before, bool(opts.before), opts.screenshots, [])
