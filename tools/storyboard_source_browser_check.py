"""在独立项目验证剧本对照、选段建镜与读稿回跳。禁用真实模型。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
from script_source_browser_check import RECORD

SCRIPT = (
    "1-1 望潮台 · 黎明 外\n\n"
    "△ 岑听澜提着青铜灯，沿着石阶走上望潮台。\n"
    "　 风绕过檐角，远处传来三声短笛。\n\n"
    "岑听澜：是你吗？\n\n"
    "△ 潮钟轻颤。她伸手去接一只逆风而来的纸船。🌊\n\n"
    "第二场 灯塔石阶 · 清晨 外\n\n"
    "△ 信纸沾着潮气。折痕里有一行淡蓝色的字。\n"
    "　 天亮之前，别让灯灭了。\n\n"
    "岑听澜（轻声）：这是……父亲的字。\n\n"
    "第三场 灯塔石阶 · 清晨 外\n\n"
    "△ 海面静得像一面玻璃。铜灯忽然亮起，照出一道暗门。\n\n"
    "岑听澜：是你吗？\n\n"
    "△ 海鸥掠过，灯火向门里偏去。\n"
)
SOURCE = "#shot-ref-toggle"
SHOTS = "/api/episodes/1/shots"


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    assert post("/api/projects", name="海上来信") == 1
    for i, title in enumerate(["潮汐异动", "无名来客"], 1):
        assert post("/api/projects/1/episodes", title=title) == i
    bc.api("/api/context", token, "PUT", dict(project_id=1, episode_id=1))
    for i, (episode, kind, title, content) in enumerate(
        [
            (1, "novel", "守潮人 · 原章", "同集小说"),
            (None, "script", "灯塔序曲", "共用剧本"),
            (2, "script", "守潮人 · 潮钟初响", "异集参考"),
            (1, "script", "守潮人 · 潮钟初响", SCRIPT),
            (1, "script", "守潮人 · 潮钟初响", "同名备稿\n" + "微" * 501 + "🌊"),
            (1, "script", "未填写", ""),
        ],
        1,
    ):
        assert (
            post(
                "/api/projects/1/documents",
                episode_id=episode,
                kind=kind,
                title=title,
                content=content,
            )
            == i
        )
    for i, summary in enumerate(
        [
            "雾港全景，远处的潮钟静静矗立。",
            "岑听澜提着青铜灯，沿着石阶走上望潮台。",
            "她忽然停下来，侧耳细听。",
            "信纸展开，折痕里透出蓝光。",
            "一滴水落下，墨迹在纸上晕开。",
        ],
        1,
    ):
        assert (
            post(
                SHOTS,
                summary=summary,
                duration=3 + i / 2,
                prompt="海边的薄雾，柔和逆光，墨蓝与琥珀色",
            )
            == i
        )
    return bc.api("/api/documents/4/content", token)


def exercise(pilot, frontend=None, screenshots=None, old=False):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)), FASTVIDEO_AUTO_START_WORKER="0"
    )
    layout = "试点" if pilot else "经典"
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        original = seed(token)
        js = c.eval

        def snap(name):
            stage = "改前" if old else "改后"
            bc.capture(c, screenshots, f"对照-{layout}-{stage}-{name}", delay=140)

        def check(name, condition):
            if not bc.wait_for(c, f"Boolean({condition})", timeout=7):
                snap("失败")
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                    q('#view-root')?.innerText.slice(0,135),choice()?.value,ref()?.value.slice(0,64),
                    q('.storyboard-source')?.innerText.slice(0,212),q('#sm-error')?.innerText.slice(0,88),
                    document.activeElement.id,document.documentElement.scrollWidth,
                  ...['.storyboard-source','.shot-list-panel','[data-source-line]'].map(s=>{
                    const el=q(s); if(!el)return null;
                    const {x,y,width,height}=el.getBoundingClientRect();return [x,y,width,height,el.scrollWidth,el.clientWidth]
                  })]"""),
                    )
                )
            print("通过", layout, name, flush=True)

        def click(selector):
            if js("innerWidth <= 860"):
                return lib.tap(c, selector)
            point = js(f"""(async()=>{{
                const button=q({json.dumps(selector)});
                if(!visible(button))return null;
                button.scrollIntoView({{block:'center',behavior:'instant'}});
                await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                const rect=button.getBoundingClientRect();
                return inside(button)?[rect.left+rect.width/2,rect.top+rect.height/2]:null;
            }})()""")
            assert point, (
                selector,
                js("[window.__errs,document.activeElement.id,q('.script-source')?.innerText]"),
            )
            for event in ("mousePressed", "mouseReleased"):
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type=event,
                    x=point[0],
                    y=point[1],
                    button="left",
                    clickCount=1,
                )

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        check(
            "分镜表",
            "visible(q('#shot-ref-toggle')) && qa('[data-shot-list] [data-sid]').length===5",
        )
        click(SOURCE)
        check(
            "同集剧本优先",
            f"choice()?.value==='4' && ref()?.value==={json.dumps(SCRIPT)} && ref().readOnly",
        )
        if old:
            snap("1440")
            lib.size(c, 390, 844, "night")
            js("q('#ref-drawer-panel').scrollIntoView({block:'start',behavior:'instant'})")
            snap("390")
            return

        js("""window.useText=()=>q('[data-use-excerpt]');
           window.selectText=(from,to)=>{ref().setSelectionRange(from,to); ref().onselect?.()};
           window.scenes=()=>q('[data-source-scene]');
           window.sceneControl=()=>scenes().dataset.fvPick ? q('[data-source-scene] + .fv-pick-btn') : scenes();
           window.scene=n=>{scenes().value=String(n);scenes().dispatchEvent(new Event('change',{bubbles:true}))};
           window.panel=()=>q('.storyboard-source');
           window.see=()=>panel().scrollIntoView({block:'start',behavior:'instant'});
           window.picked=()=>selected(ref())==='是你吗' && ref().selectionStart===ref().value.lastIndexOf('是你吗');
        """)
        check(
            "同名稿件可辨",
            """[4,5].every(id=>[...choice().options].some(o=>o.value===String(id) && o.text.includes('#'+id))) && scenes().options.length===4""",
        )
        js("scene(1)")
        check(
            "按场选中准确台词",
            """selected(ref())===ref().value.slice(ref().value.indexOf('第二场'),ref().value.indexOf('第三场')).trimEnd() && !useText().disabled""",
        )
        js("findText('是你吗')")
        click("[data-source-prev]")
        check(
            "重复台词末次匹配",
            "picked() && q('[data-source-count]').textContent==='2/2' && scenes().options[0].text.startsWith('3/3')",
        )
        click("[data-source-line]")
        check("台词扩至整行", "selected(ref())==='岑听澜：是你吗？' && !useText().disabled")
        js("document.documentElement.scrollTop=0")
        snap("1440")
        for w, h, theme in [
            (2560, 1440, "day"),
            (1280, 800, "night"),
            (1024, 768, "day"),
            (981, 750, "night"),
            (980, 1024, "day"),
            (820, 1180, "day"),
            (320, 568, "day"),
            (390, 844, "night"),
        ]:
            lib.size(c, w, h, theme)
            js("see()")
            check(
                f"{w} 对照列可用",
                """document.documentElement.scrollWidth<=innerWidth+1 && panel().scrollWidth<=panel().clientWidth+1 &&
                 inside(useText()) && inside(q('[data-open-manuscript]')) && useText().getBoundingClientRect().bottom<=innerHeight+1 &&
                 visible(sceneControl()) && inside(sceneControl()) &&
                 [useText(),ref(),q('[data-source-line]'),q('[data-source-next]'),q('[data-open-manuscript]')].every(el=>{
                    const r=el.getBoundingClientRect();
                    return r.width>1 && r.left>=0 && r.right<=innerWidth+1
                 }) &&
                 (innerWidth>980 ? panel().getBoundingClientRect().left >= q('.shot-list-panel').getBoundingClientRect().right
                       : panel().getBoundingClientRect().bottom <= q('.shot-list-panel').getBoundingClientRect().top + 1)""",
            )
            if w in (2560, 1280, 981, 820, 390, 320):
                snap(str(w))
        check("转屏后保留末段可见", "selected(ref())==='岑听澜：是你吗？' && atEnd(ref())")
        js("findText('是你吗')")
        click("[data-source-prev]")
        check("手机可点选末处", "picked()")
        click("[data-open-manuscript]")
        check(
            "回到同一剧本同一处",
            """location.hash==='#writing/1/a4' && draft() && selected(draft())==='是你吗' &&
            draft().selectionStart===draft().value.lastIndexOf('是你吗')""",
        )
        js("""(async()=>{
           const {renderView}=await import('/js/router.js');
           const {api}=await import('/js/api.js');
           const {store}=await import('/js/store.js');
           const {localPosition,preparation}=await import('/js/workspace/preparation.js');
           window.backBoard=()=>renderView('writing',{sub:2});
           window.testApi=api; window.testStore=store; window.getDocs=api.documents;window.getContent=api.docContent;
           window.refState=()=>localPosition('writing-ref-2-'+preparation());
           await backBoard();
        })()""")
        check("切页保留对照定位", "choice()?.value==='4' && picked()")
        js("choose(3)")
        check(
            "跨集只读",
            "ref().value.trim()==='异集参考' && q('#ref-drawer-chars').textContent.includes('跨集只读') && !visible(useText())",
        )
        js("choose(5)")
        check("切换到同名备稿", "ref().value.startsWith('同名备稿') && scenes().disabled")
        js("selectText(ref().value.indexOf('微'),ref().value.indexOf('微')+501)")
        check(
            "超长建镜拦截", "useText().disabled && q('.wr-send .hint').textContent.includes('500')"
        )
        js("selectText(ref().value.indexOf('微'),ref().value.indexOf('微')+500)")
        check("上限内可建镜", "!useText().disabled")
        js("selectText(ref().value.indexOf('微')+2,ref().value.indexOf('🌊')+2)")
        check(
            "含非 BMP 字符的五百字选段",
            "!useText().disabled && q('.wr-send .hint').textContent.includes('500')",
        )
        js("choose(6)")
        check(
            "空稿禁用查找与建镜",
            "ref().value.includes('空文档') && !visible(useText()) && q('#script-source-find').disabled",
        )

        js(
            "testApi.docContent=(id,...args)=>id===5?new Promise(r=>window.resumeSource=r):getContent(id,...args);choose(5)"
        )
        check(
            "换稿等待期间清空选段",
            "window.resumeSource && !visible(useText()) && q('[data-open-manuscript]').disabled",
        )
        js("choose(2)")
        check("手选共用剧本", "ref().value.trim()==='共用剧本' && choice().value==='2'")
        js("""(async()=>{resumeSource({id:5,title:'守潮人 · 潮钟初响',content:'迟到的稿',version:'old'});
           testApi.docContent=getContent; await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))})()""")
        check("过期响应不覆盖新稿", "ref().value.trim()==='共用剧本' && choice().value==='2'")
        js("testApi.documents=async(...a)=>(await getDocs(...a)).filter(d=>d.id!==2)")
        click("[data-source-refresh]")
        check(
            "移走稿件不静默换稿",
            "!choice().value && ref().value.includes('已移走') && !visible(useText())",
        )
        js(
            "delete refState().docId;testApi.documents=async(...a)=>(await getDocs(...a)).filter(d=>d.id<4)"
        )
        click("[data-source-refresh]")
        check("无本集剧本先选共用剧本", "choice().value==='2' && ref().value.trim()==='共用剧本'")
        js(
            "delete refState().docId;testApi.documents=async(...a)=>(await getDocs(...a)).filter(d=>[1,3].includes(d.id))"
        )
        click("[data-source-refresh]")
        check(
            "只余异集和小说等待手选",
            "!choice().value && ref().value.includes('没有本集或共用剧本')",
        )
        js("choose(1)")
        check(
            "可手选本集小说",
            "ref().value.trim()==='同集小说' && q('[data-open-manuscript]').textContent==='去小说'",
        )
        js("""testApi.documents=getDocs;delete refState().docId;
           window.canDo=testStore.can;testStore.can=code=>code!=='doc:write' && canDo.call(testStore,code);backBoard()""")
        check(
            "只读账号可查不可建",
            "choice()?.value==='4' && ref()?.value.includes('潮钟轻颤') && !useText() && !q('[data-open-manuscript]').disabled",
        )
        js("testStore.can=canDo;backBoard()")
        check(
            "恢复编辑权限",
            "choice()?.value==='4' && ref()?.value.includes('潮钟轻颤') && useText() && !q('#script-source-find').disabled",
        )
        js("findText('是你吗')")
        click("[data-source-prev]")
        click("[data-source-line]")
        click("[data-use-excerpt]")
        check(
            "选段只预填内容与来源",
            """visible(q('#shot-modal')) && q('#sm-summary').value==='岑听澜：是你吗？' &&
          q('#sm-context').textContent.includes('对照稿 #4') && q('#sm-prompt').value===''""",
        )
        assert len(bc.api(SHOTS, token)) == 5
        click("#sm-save")
        check(
            "确认保存后恢复本稿",
            """!visible(q('#shot-modal')) && qa('[data-shot-list] [data-sid]').length===6 &&
           choice()?.value==='4' && selected(ref())==='岑听澜：是你吗？'""",
        )
        shots = bc.api(SHOTS, token)
        assert len(shots) == 6 and shots[-1]["summary"] == "岑听澜：是你吗？"
        assert (
            not shots[-1]["asset_ids"] and not shots[-1]["variant_ids"] and not shots[-1]["prompt"]
        )
        click("[data-source-line]")
        click("[data-use-excerpt]")
        check(
            "再次选段仍须确认",
            "visible(q('#shot-modal')) && q('#sm-summary').value==='岑听澜：是你吗？'",
        )
        js(
            "q('#sm-summary').value+='（回声）';q('#sm-summary').dispatchEvent(new Event('input',{bubbles:true}))"
        )

        # 另一位作者只改归属、正文哈希不变，也应阻止从旧集误建。
        def move_to(episode):
            bc.api(
                "/api/documents/4",
                token,
                "PUT",
                {"title": original["title"], "episode_id": episode},
            )

        move_to(2)
        assert bc.api("/api/documents/4/content", token)["version"] == original["version"]
        click("#sm-save")
        check(
            "正文未改但已移集阻止保存",
            """visible(q('#shot-modal')) && q('#sm-error').textContent.includes('归属') &&
           q('#sm-summary').value==='岑听澜：是你吗？（回声）' && !q('#sm-save').disabled""",
        )
        assert bc.api(SHOTS, token) == shots
        move_to(1)
        bc.api(
            "/api/documents/4/content",
            token,
            "PUT",
            {"expected_version": original["version"], "content": "新版本\n" + SCRIPT},
        )
        click("#sm-save")
        check(
            "原稿变化阻止保存",
            """visible(q('#shot-modal')) && q('#sm-error').textContent.includes('对照稿或目标集') &&
           q('#sm-summary').value==='岑听澜：是你吗？（回声）' && !q('#sm-save').disabled""",
        )
        assert bc.api(SHOTS, token) == shots
        check(
            "无模型调用或浏览器异常",
            "!__errs.length && !calls.some(p=>p.includes('jobs')||p.includes('generations'))",
        )


MUTATIONS = [
    (
        "views/storyboard-source.js",
        "scenes[menu.selectedIndex - 1]",
        "scenes[menu.selectedIndex]",
        "按场选中准确台词",
    ),
    (
        "views/script-source.js",
        "range:[area.selectionStart, area.selectionEnd]",
        "range:[0,1]",
        "回到同一剧本同一处",
    ),
    ("views/storyboard-source.js", "saved.version !== source.version", "false", "原稿变化阻止保存"),
    (
        "views/storyboard-source.js",
        "verifySource(source, signal),",
        "null,",
        "正文未改但已移集阻止保存",
    ),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=["classic", "pilot"])
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--fault", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mutations:
        for index in range(len(MUTATIONS)):
            subprocess.run([sys.executable, "-u", __file__, "--fault", str(index)], check=True)
    if args.fault is not None:
        file, before, after, name = MUTATIONS[args.fault]
        with bc.mutated_frontend("js/" + file, before, after) as frontend:
            try:
                exercise(True, frontend)
            except AssertionError as err:
                if not err.args or err.args[0][0] != name:
                    raise
                print("精确拦截", name, flush=True)
            else:
                raise AssertionError("漏拦 " + name)
    elif args.layout:
        exercise(
            args.layout == "pilot",
            frontend=args.before,
            screenshots=args.screenshots,
            old=bool(args.before),
        )
    else:
        for layout in ["classic", "pilot"]:
            cmd = [sys.executable, "-u", __file__, "--layout", layout]
            if args.before:
                cmd.extend(["--before", str(args.before)])
            if args.screenshots:
                cmd.extend(["--screenshots", str(args.screenshots)])
            subprocess.run(cmd, check=True)
