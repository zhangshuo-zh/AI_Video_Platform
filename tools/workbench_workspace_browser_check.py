"""镜头工作台回归。使用本地样片或测试图案，不调用模型。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = desk.RECORD


def seed(token, samples):
    import desktop_workspace_browser_check as cinema
    import services
    from repositories.jobs import jobs
    from repositories.content import assets
    from repositories.reviews import reviews

    folder = Path(__file__).resolve().parents[1] / "deliverables/岑听澜"
    pid, eid, _ = cinema.seed(
        token, folder if samples and (folder / "CK2回眸视频121104/tide-v4.mp4").is_file() else None
    )
    a = assets.create(pid, "character", "岑听澜", "守潮人", "墨蓝长袍", aliases=["阿澜"])
    assets.add_image(a["id"], "shots/1/frame-4.png")
    assets.create(pid, "prop", "潮汐盘", "古铜色的圆盘", "")
    bc.api(
        "/api/shots/4",
        token,
        "PATCH",
        dict(
            expected_revision=1,
            asset_ids=[1, 2],
            last_frame_image="shots/1/frame-4.png",
            negative_prompt="镜头抖动，手指变形，过度锐化",
        ),
    )
    row = jobs.get(4)
    reviews.upsert_sign(
        project_id=pid,
        target_kind=reviews.JOB,
        target_id=4,
        gate_id=None,
        base_version=services.artifact_version(row),
        anchor="artifact",
        decision="approved",
        note="ok",
        user_id=bc.mc._admin_id(),
    )
    for title in ("海潮冲上望潮台，浪花打湿了石阶。", "古塔深处，潮钟响起。"):
        bc.api(
            "/api/episodes/1/shots",
            token,
            "POST",
            dict(summary=title, duration=0.5 if title.startswith("古塔") else 4, prompt=title),
        )


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token, shots)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),q('#view-root')?.innerText.slice(0,480)]"""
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

        c.cmd("Page.navigate", url=bc.BASE + "/#shot/0/a4")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        test("播放就绪", "q('#sw-stage-player')?.readyState>=2 && !!q('[data-jump]')")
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
            js("""(async()=>{const mod=await import('/js/pick.js');
                if(document.documentElement.dataset.theme==='night'){
                  if(q('#sw-transition'))mod.enhanceSelect(q('#sw-transition'));
                } else mod.restorePicks();
                scrollTo(0,0)})()""")
            # 等首帧实际合成，再验切面板后仍在当前位置。
            test(
                "首帧解码",
                "q('#sw-stage-player')?.readyState>=2 && q('#sw-stage-player').videoWidth>0 && !q('#sw-stage-player').seeking",
            )
            js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            snap(w)
            stats = js(
                """[innerWidth,document.documentElement.scrollWidth-innerWidth,...['#sw-stage-player','#sw-edit','#sw-generate', '.swi-toggle','[data-open-refs]','#sw-edit-refs'].map(k=>{let el=q(k);return el?.offsetWidth ? Math.round(el.getBoundingClientRect().bottom) : null})]"""
            )
            print("首屏", stats)
            if old:
                continue
            assert stats[1] <= 0 and stats[2] <= h + 14, stats
            if w <= 960:
                lib.tap(c, ".swi-toggle")
            test(
                "配置可见",
                "visible(q('.swi-box')) && visible(q('[data-open-refs]')) && q('.swi-box').scrollWidth<=q('.swi-box').clientWidth+1 && document.documentElement.scrollWidth<=innerWidth",
            )
            test("双帧就绪", "qa('.swi-frame img').filter(img=>img.naturalWidth).length===2")
            if w <= 960:
                js("scrollTo(0,0)")
                snap("配置" + str(w))
                if w == 390:
                    lib.tap(c, "[data-view-frames]")
                    test(
                        "首帧大图",
                        "q('dialog.image-gallery [data-picture] img')?.naturalWidth>0 && q('dialog.image-gallery [role=status]').textContent.includes('首帧')",
                    )
                    lib.tap(c, "dialog.image-gallery [data-next]")
                    test(
                        "尾帧大图",
                        "q('dialog.image-gallery [data-picture] img')?.naturalWidth>0 && q('dialog.image-gallery [data-original]').href.endsWith('frame-4.png')",
                    )
                    lib.tap(c, "dialog.image-gallery [data-dismiss]")
                    lib.tap(c, "[data-sw-prompt]")
                    test("编辑提示词", "document.activeElement.id==='sw-prompt'")
                    click('[data-close="sw-modal"]')
                    lib.tap(c, ".swi-box [data-add-frame=last]")
                    test(
                        "替换尾帧",
                        "document.activeElement.id==='sw-last-frame' && q('#sw-last-frame').value.endsWith('frame-4.png')",
                    )
                    click('[data-close="sw-modal"]')
                lib.tap(c, ".swi-toggle")
                test(
                    "收起配置保留播放器",
                    "!visible(q('.swi-box')) && q('#sw-stage-player').readyState>=2",
                )

        lib.size(c, 1440, 900, "day")
        c.cmd("Page.navigate", url=bc.BASE + "/#shot/0/a7")
        test("新镜", "!!q('#sw-back') && !q('#sw-stage-player')")
        snap("新镜")
        c.cmd("Page.navigate", url=bc.BASE + "/?list=1#shot")
        test("选镜", "!!q('[data-open-shot]')")
        snap("选镜")
        if old:
            return

        test(
            "时长精度",
            "q('[data-open-shot]').innerText.includes('2.708 秒') && !q('[data-open-shot]').innerText.includes('2.70833')",
        )
        setval("#sw-search", "第 4 镜", "input")
        test(
            "精确镜号",
            "qa('[data-open-shot]:not([hidden])').length===1 && visible(q('[data-open-shot=\"4\"]'))",
        )
        click("#sw-no-first")
        test(
            "筛选叠加",
            "!qa('[data-open-shot]:not([hidden])').length && visible(q('.swi-picker .empty'))",
        )
        setval("#sw-search", "", "input")
        test("只看缺首帧", "qa('[data-open-shot]:not([hidden])').length===2")
        click("#sw-clear")
        click('[data-open-shot="4"]')
        test("回到同镜", "q('#sw-stage-player')?.readyState>=2 && location.hash==='#shot/0/a4'")
        click("[data-sw-focus=params]")
        test(
            "本镜参数",
            "document.activeElement.id==='sw-video-plan' && q('[data-plan-positive]').textContent.includes('回眸') && q('[data-plan-input]').textContent.includes('尾帧已带入')",
        )
        click(".swi-recipe summary")
        snap("参数")
        click("[data-sw-focus=history]")
        test("历史展开", "q('.sw-other-sections').open && visible(q('[data-task-job=\"4\"]'))")
        click('[data-task-job="4"]')
        test("任务溯源", "location.hash.startsWith('#generate/') && location.hash.endsWith('/a4')")

        def route(sid=None):
            js(lib.NAVIGATE + '("shot",' + json.dumps({"sub": 0, "param": sid}) + ")")

        route(8)
        test(
            "半秒镜头按真实时长粗剪",
            "q('#sw-trim-out-range')?.max==='500' && q('#sw-trim-out-range').value==='500'",
        )
        route(4)
        click('.swi-box [data-asset="1"]')
        test("资产详情", "location.hash==='#assets/0/a1' && q('#ad-name')?.value==='岑听澜'")
        route(4)
        click("#sw-back")
        test(
            "返回分镜原位",
            "location.hash.startsWith('#writing/2') && q('[data-shot-list] .cs-current')?.dataset.sid==='4'",
        )
        js("window.offline='/api/episodes/1/shots'")
        route()
        test("区分读取失败与空集", "visible(q('#sw-retry')) && !q('[data-open-shot]')")
        js("window.offline=''")
        click("#sw-retry")
        test("重试恢复", "qa('[data-open-shot]').length===8")
        route(4)
        # 在真实浏览器请求层控制顺序，分镜、工作台与预填表单走实际页面。
        js("""window.checkPath='/api/precheck/shot/4';window.originalFetch=fetch;
        window.mockCheck=null;window.toasts=[];
        window.addEventListener('app:toast',e=>toasts.push(e.detail.text));
        window.fetch=async (...args)=>{
          if(mockCheck && new URL(args[0].url||args[0],location.href).pathname===checkPath)
            return new Response(JSON.stringify(mockCheck),{headers:{'content-type':'application/json'}});
          return originalFetch(...args);
        };window.offline=checkPath;""")
        click("#sw-generate")
        test(
            "网络异常恢复",
            "!q('#sw-generate')?.disabled && toasts.some(t=>t.includes('重试')) && !q('#jm-prompt')",
        )
        js("offline='';hold=checkPath;gets=[];q('#sw-generate').click();q('#sw-generate').click()")
        test(
            "连点只预检一次",
            "typeof resumeWrite==='function' && gets.filter(p=>p===hold).length===1 && q('#sw-generate').disabled",
        )
        js("hold='';resumeWrite();window.resumeWrite=null")
        test(
            "实测默认模型未配置时拦截",
            "toasts.some(t=>t.includes('预检阻塞')) && !q('#sw-generate')?.disabled",
        )
        js(
            "window.mockCheck={status:'通过',total:1,blocking:0,items:[{level:'阻塞',text:'异常结果'}]}"
        )
        click("#sw-generate")
        test("矛盾预检不得放行", "toasts.some(t=>t.includes('异常结果')) && !q('#jm-prompt')")
        js("mockCheck.items[0].level='通过';hold='/api/shots/4/workbench';gets=[]")
        click("#sw-generate")
        test("发起版本复核", "typeof resumeWrite==='function' && gets.includes(hold)")
        click("[data-open-refs]")
        test("延迟预检中仍可编辑", "visible(q('[data-swr-asset]')) && !q('#swr-save').disabled")
        click('[data-swr-asset="2"]')
        js("hold='';resumeWrite();window.resumeWrite=null")
        test("预检返回", "!q('#sw-generate')?.disabled || !!q('#jm-prompt')")
        js("new Promise(r=>setTimeout(r,250))")
        test(
            "未保存引用不被迟到跳转覆盖",
            "visible(q('#swr-cancel')) && q('[data-swr-asset=\"2\"]').getAttribute('aria-pressed')==='false' && !q('#jm-prompt')",
        )
        click('[data-swr-asset="2"]')
        click("#swr-cancel")
        test("返回原镜", "!visible(q('#swr-cancel')) && visible(q('#sw-generate'))")
        js("hold='/api/shots/4/workbench';gets=[]")
        click("#sw-generate")
        test("切镜前复核在途", "typeof resumeWrite==='function' && gets.includes(hold)")
        click("[data-step=next]")
        test(
            "先切镜",
            "location.hash.endsWith('/a5') && !!q('.sd-rail [aria-current][data-jump=\"5\"]')",
        )
        js("hold='';resumeWrite();window.resumeWrite=null")
        js("new Promise(r=>setTimeout(r,250))")
        test("切镜忽略过期结果", "location.hash.endsWith('/a5') && !q('#jm-prompt')")
        route(4)
        js("window.hold='/api/episodes/1/shots';window.gets=[]")
        click("#sw-back")
        test("分镜页面等待接口", "typeof resumeWrite==='function' && gets.includes(hold)")
        click("#sw-generate")
        js("new Promise(r=>setTimeout(r,250))")
        test("离开期间不抢导航", "!gets.includes('/api/shots/4/workbench') && !q('#jm-prompt')")
        js("hold='';resumeWrite();window.resumeWrite=null")
        test(
            "延迟返回分镜原位",
            "location.hash.startsWith('#writing/2') && q('[data-shot-list] .cs-current')?.dataset.sid==='4'",
        )
        route(4)
        bc.api(
            "/api/shots/4",
            token,
            "PATCH",
            dict(expected_revision=2, prompt="海风停下，光落在潮汐盘上。"),
        )
        click("#sw-generate")
        test(
            "过期镜头禁止预填",
            "visible(q('[data-d-ok]')) && q('[data-d-title]').textContent.includes('已有更新') && !q('#jm-prompt')",
        )
        snap("版本变动")
        click("[data-d-ok]")
        test("刷新取新稿", "q('.swi-prompt')?.textContent.includes('海风停下')")
        click("#sw-generate")
        test(
            "正确版本进入生成表单",
            "visible(q('#jm-prompt')) && q('#jm-prompt').value==='海风停下，光落在潮汐盘上。' && q('#jm-link').textContent.includes('镜 ID 4')",
        )
        test(
            "未提交且无浏览器异常",
            "!window.__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.includes('asset-generations'))",
        )


MUTATIONS = [
    (
        "js/workbench-generation.js",
        "!document.querySelector('.modal:not([hidden]), dialog[open]')",
        "true",
        "未保存引用不被迟到跳转覆盖",
    ),
    ("js/workbench-generation.js", "sameView() && current()", "current()", "离开期间不抢导航"),
    (
        "js/workbench-workspace.js",
        "if (details) details.open = true;",
        "if (details) details.open = false;",
        "历史展开",
    ),
    (
        "js/workbench-generation.js",
        "latest.setting.revision !== d.setting.revision",
        "false",
        "过期镜头禁止预填",
    ),
    (
        "js/views/shot-workbench.js",
        "error = err.message || '请检查网络后重试。';",
        "error = '';",
        "区分读取失败与空集",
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
