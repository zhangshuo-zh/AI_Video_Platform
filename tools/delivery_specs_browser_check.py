"""交付设置的真实 Chromium 回归。使用隔离项目、真实合成与质检，禁止访问其他服务。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import desktop_delivery_browser_check as delivery
import library_touch_browser_check as lib
import production_browser_check as bc


RECORD = (
    lib.RECORD
    + r"""
window.submissions=[];
const original=window.fetch.bind(window);
window.fetch=async(input,opts={})=>{
 const path=new URL(input.url||input, location.href).pathname;
 if((opts.method||'GET')==='POST' && path.endsWith('/deliveries')) {
   submissions.push(JSON.parse(opts.body));
   return Response.json({detail:'模拟网络异常'},{status:503});
 }
 return original(input,opts)
};
"""
)

SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def exercise(c, sample, desk, cycle=0, before=False, shots=None):
    cid = sample["version"]
    old = sample["first"]
    js = c.eval

    def check(name, expr):
        if bc.wait_for(c, f"Boolean({expr})", timeout=6) is not True:
            raise AssertionError(
                (
                    name,
                    js(
                        "[location.hash,window.__errs,innerWidth,q('.ship-form')?.innerText.slice(0,560)]"
                    ),
                )
            )
        print("通过", name, flush=True)

    def click(selector):
        js(f"q({json.dumps(selector)}).click()")

    def snap(name):
        bc.capture(c, shots, "规格-" + ("改前" if before else "改后") + "-" + str(name), delay=320)

    def mounted(version=cid):
        return f"""!!q('[data-ship="{version}"] [name=profiles]') && !q('[data-ship-refresh]').disabled"""

    bc.viewport(c, 1440, 900)
    url = f"?spec={cycle}"
    c.cmd("Page.navigate", url=bc.BASE + f"/{url}#delivery/0/a{cid}")
    lib.wait(c, f"location.search==='{url}' && window.q && " + mounted())
    check(
        "默认随包 SRT",
        """q('[name=subtitles][value=srt]').checked && !q('[name=subtitles][value=vtt]').checked && !q('[name=profiles]:checked') && !q('[name=stems]:checked') && !q('[name=mix]').checked && !q('[name=older]')""",
    )
    check(
        "母版与单条随包字幕",
        "q('[data-ship-estimate]').textContent.includes('2 份媒体 + 2 份清单')",
    )
    check("原版可打包", "!q('[data-ship-build]').disabled")
    check("母版准备完毕", "q('.ship-screen video')?.readyState>=2")
    js("q('.ship-screen video').currentTime=7.8")
    check(
        "同素材位置",
        "!q('.ship-screen video').seeking && Math.abs(q('.ship-screen video').currentTime-7.8)<0.05",
    )
    for sel in [
        "[name=profiles][value=portrait]",
        "[name=subtitles][value=vtt]",
        "[name=mix]",
        "[name=stems][value=dialogue]",
    ]:
        click(sel)
    check("组合六份媒体", "q('[data-ship-estimate]').textContent.includes('6 份媒体 + 2 份清单')")
    for w, h, theme in SIZES:
        lib.size(c, w, h, theme)
        js("q('.ship-form').scrollIntoView({block:'start'})")
        print(
            w,
            js(
                """(()=>{const o=q('[data-options]'),last=q('[data-ship-build]').getBoundingClientRect();return [o.scrollHeight-o.clientHeight,Math.round(last.bottom-innerHeight),document.documentElement.scrollWidth-document.documentElement.clientWidth]})()"""
            ),
        )
        if not before:
            check(
                f"{w} 无横溢",
                "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1 && q('.spec-sheet').scrollWidth<=q('.spec-sheet').clientWidth+1",
            )
            check(
                f"{w} 交付设置直达后主按钮可见",
                """(()=>{
                const btn=q('[data-ship-build]');
                const r=btn.getBoundingClientRect();
                return r.bottom<=document.documentElement.clientHeight+1 && r.top>=0 &&
                    btn.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2));
            })()""",
            )
            if w <= 820:
                check(
                    f"{w} 触控目标",
                    "qa('.spec-quick button,.spec-sheet .ship-row label').every(el=>el.getBoundingClientRect().height>=40)",
                )
        snap(w)
        if not before and w == 320:
            js("q('[data-options]').scrollTop=q('[data-options]').scrollHeight")
            check(
                "小屏仍能填写备注与查看估算",
                """(()=>{
                const r=q('.ship-name input').getBoundingClientRect();
                const s=q('[data-options]').getBoundingClientRect();
                return r.top>=s.top && r.bottom<=s.bottom+1 &&
                    q('[data-ship-estimate]').getBoundingClientRect().bottom<innerHeight;
            })()""",
            )
            snap("手机混音")
            js("q('[data-options]').scrollTop=0")
    if before:
        return
    lib.size(c, 1440, 900)
    click(".spec-preview summary")
    js("q('.spec-preview').scrollIntoView({block:'center'})")
    check(
        "字幕与声音逐项匹配",
        """JSON.stringify(qa('[data-spec-files] li').map(el=>el.textContent))===JSON.stringify(['video/master.mp4','video/portrait.mp4','subtitles/master.srt','subtitles/master.vtt','audio/mix.wav','audio/dialogue.wav','manifest.json','交付清单.txt'])""",
    )
    check("两条 WAV 空间估算", "q('[data-ship-estimate]').textContent.includes('WAV 约 10.0 MB')")
    check(
        "来源与分轨限制",
        "q('[data-spec-files]').innerText.includes('总混音取自母版') && q('[data-spec-files]').innerText.includes('相加可能与总混音不同')",
    )
    check(
        "竖屏等比上下补边",
        "q('[data-scale-note]').textContent.includes('竖屏上下补边') && parseFloat(q('[value=portrait]').parentElement.querySelector('i i').style.height)<35",
    )
    snap("预览")
    click("[data-spec-set=master]")
    check(
        "仅母版无额外附件",
        "!q('.spec-sheet input:checked') && q('[data-ship-estimate]').textContent==='1 份媒体 + 2 份清单' && q('[data-spec-files]').textContent.includes('未选独立字幕')",
    )
    click("[data-spec-set=review]")
    check(
        "审看快捷选择",
        "q('[value=review]').checked && q('[value=srt]').checked && qa('.spec-sheet input:checked').length===2 && q('[data-spec-set=review]').ariaPressed==='true'",
    )
    click("[data-spec-set=all]")
    stems = sorted(desk["stems"])
    assert set(stems) >= {"dialogue", "sfx", "narration", "music"}
    files = 1 + len(desk["profiles"]) + 2 + len(stems) + int(desk["sound"])
    check(
        "全选仅含可用规格",
        f"q('[data-ship-estimate]').textContent.includes('{files} 份媒体 + 2 份清单') && qa('[data-spec-files] li').length==={files + 2} && JSON.stringify(qa('[name=stems]:checked').map(e=>e.value).sort())===JSON.stringify({json.dumps(stems)})",
    )
    click("[data-spec-set=default]")
    check(
        "重置回本版默认",
        "qa('.spec-sheet input:checked').length===1 && q('[value=srt]').checked && q('[data-spec-set=default]').ariaPressed==='true'",
    )
    check(
        "选规格不创建交付与不下载",
        "!window.submissions.length && !window.calls.some(p=>p.endsWith('/deliveries'))",
    )
    click("[name=profiles][value=square]")
    js(
        "q('[name=label]').value='私有备注，绝不入存储';q('[name=label]').dispatchEvent(new Event('input',{bubbles:true}))"
    )
    check(
        "备注与审核凭据不存储",
        """(()=>{const entries=Object.entries(sessionStorage).filter(([k])=>k.startsWith('fv:room4:delivery-options:'));return entries.length===1 && JSON.stringify(JSON.parse(entries[0][1]).value)==='["profiles/square","subtitles/srt"]'})()""",
    )
    click(f'.ship-versions [data-ship-version="{old}"]')
    check(
        "旧版隔离且须确认",
        mounted(old)
        + " && !q('[value=square]').checked && q('[data-resume-spec]').hidden && !q('[name=older]').checked && q('[data-ship-build]').disabled",
    )
    click("[data-spec-set=all]")
    check("全选不代替历史版确认", "q('[data-ship-build]').disabled && !q('[name=older]').checked")
    click("[name=older]")
    check("明确确认后允许打包", "!q('[data-ship-build]').disabled")
    click(f'.ship-versions [data-ship-version="{cid}"]')
    check(
        "新版本不自动套用历史选择",
        mounted()
        + " && !q('[data-resume-spec]').hidden && !q('[value=square]').checked && !q('[name=label]').value",
    )
    click("[data-resume-spec]")
    check(
        "恢复精确到本账号本版",
        "q('[value=square]').checked && q('[value=srt]').checked && qa('.spec-sheet input:checked').length===2 && q('[data-resume-spec]').hidden",
    )
    click(f'.ship-versions [data-ship-version="{old}"]')
    check("旧版有选择记录", mounted(old) + " && !q('[data-resume-spec]').hidden")
    click("[data-resume-spec]")
    check(
        "恢复绝不勾选旧版许可",
        f"q('[data-ship-build]').disabled && !q('[name=older]').checked && q('[data-ship-estimate]').textContent.includes('{files} 份媒体')",
    )
    js("q('[name=older]').scrollIntoView({block:'center'})")
    snap("历史版")
    click("[name=older]")
    js(
        "q('[name=label]').value='  验收样包  '; q('[name=label]').dispatchEvent(new Event('input',{bubbles:true}))"
    )
    click("[data-ship-build]")
    check(
        "请求按当前包配置发出",
        """window.submissions.length===1 && (()=>{const p=submissions[0];return p.proof.length===64 && p.mix && p.allow_older && p.label==='验收样包' && p.profiles.length===4 && JSON.stringify(p.stems.sort())===JSON.stringify(EXPECTED_STEMS) && p.subtitles.length===2})()""".replace(
            "EXPECTED_STEMS", json.dumps(stems)
        ),
    )
    check(
        "打包失败后保留选择",
        mounted(old)
        + " && q('[name=label]').value.trim()==='验收样包' && q('[value=music]').checked && q('[value=vtt]').checked",
    )
    check("无脚本异常", "!window.__errs.length")
    # 只测试表单组件的能力分支，不能替代服务端实际烧录、编码或鉴权。
    js("""(async()=>{
      const opts=await import('/js/workspace/delivery-options.js');
      const row={id:999999,version:42,episode_id:11,project_id:9,width:800,height:1200,sha256:'mock'};
      const base={profiles:{portrait:[1080,1920],landscape:[1920,1080]},stems:{},caption_source:'invalid',sound:false};
      window.makeSpec=(changes,canBuild=true)=>{
        const d={...base,...changes};
        const f=document.createElement('form');
        f.innerHTML=opts.packageOptions(d,row);
        opts.mountSpecs(f,d,row,new AbortController().signal,canBuild);
        opts.updateSpecs(f,opts.chosen(f),d,row,canBuild);
        return f
      };
    })()""")
    check(
        "无效字幕和静音不提供空选项",
        """(()=>{const f=window.makeSpec({});return !f.querySelector('[name=subtitles],[name=mix],[name=stems]') && f.textContent.includes('请回成片中心校时') && f.querySelector('[value=landscape]').parentElement.dataset.fit==='左右补边'})()""",
    )
    check(
        "已烧录时不默认叠加外挂",
        """(()=>{const f=window.makeSpec({caption_source:'burn',cue_count:7});return f.textContent.includes('画面已烧录') && !f.querySelector('[name=subtitles]:checked') && f.querySelectorAll('[name=subtitles]').length===2})()""",
    )
    check(
        "只读账户仅查看默认清单",
        """(()=>{const f=window.makeSpec({caption_source:'sidecar',cue_count:3},false);return !f.querySelector('input:enabled,button:enabled') && f.querySelector('[data-spec-count]').textContent.includes('字幕 1')})()""",
    )


MUTATIONS = [
    ("ms * 288 * wav", "ms * 144 * wav", "两条 WAV 空间估算"),
    (
        "Math.min(width/row.width, height/row.height)",
        "Math.max(width/row.width, height/row.height)",
        "竖屏等比上下补边",
    ),
    ("input[type=checkbox]:not([name=older])", "input[type=checkbox]", "全选不代替历史版确认"),
    ("d.caption_source==='sidecar')}", "d.caption_source!=='none')}", "已烧录时不默认叠加外挂"),
]


def run(args, frontend=None):
    before, shots = args.before, args.screenshots
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1"
    )
    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    real = folder if shots and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        sample = delivery.seed_delivery(token, *delivery.seed(token, real))
        desk = bc.api(f"/api/compositions/{sample['version']}/delivery", token)
        if args.mutations or args.rounds > 1:
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        if args.mutations:
            # 所有故障注入使用同一对不可变成片。不同文档重新读取临时前端，避免重复生成。
            target = frontend / "js/workspace/delivery-options.js"
            source = target.read_text()
            for cycle, (src, bad, name) in enumerate(MUTATIONS, 1):
                assert source.count(src) == 1, src
                target.write_text(source.replace(src, bad))
                try:
                    exercise(c, sample, desk, cycle)
                except AssertionError as exc:
                    if exc.args[0][0] != name:
                        raise
                    print("精确拦截", name, flush=True)
                else:
                    raise AssertionError("漏拦 " + name)
                finally:
                    target.write_text(source)
                c.eval(
                    "Object.keys(sessionStorage).filter(k=>k.startsWith('fv:room4:delivery-options:')).forEach(k=>sessionStorage.removeItem(k))"
                )
        for n in range(args.rounds):
            print("正向回归", n + 1, flush=True)
            exercise(
                c,
                sample,
                desk,
                cycle=100 + n,
                before=bool(before),
                shots=shots if n == args.rounds - 1 else None,
            )
            if n + 1 < args.rounds:
                c.eval(
                    "Object.keys(sessionStorage).filter(k=>k.startsWith('fv:room4:delivery-options:')).forEach(k=>sessionStorage.removeItem(k))"
                )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--before", type=Path)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--mutations", action="store_true")
    p.add_argument("--rounds", type=int, choices=(1, 2, 3), default=1)
    args = p.parse_args()
    if args.mutations:
        if args.before:
            p.error("改前样张与变异不能混用")
        with tempfile.TemporaryDirectory(prefix="fv-specs-") as work:
            front = shutil.copytree(bc.mc.H.FRONTEND, Path(work) / "frontend")
            run(args, front)
    else:
        run(args, args.before)
