"""分镜脚本回归。使用本地静帧或色块，不调用模型。"""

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


def seed(token):
    import services
    from repositories.content import assets

    pid = bc.api("/api/projects", token, "POST", {"name": "海上来信"})["id"]
    names = [
        "潮汐异动",
        "无名来客",
        "渡口旧事",
        "空船",
        "灯下重逢",
        "向北的船",
        "深海回响",
        "孤岛",
        "风暴将至",
        "未寄出的信",
        "尾声",
    ]
    for i, name in enumerate(names, 1):
        assert bc.api("/api/projects/1/episodes", token, "POST", {"title": name})["id"] == i
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=1))
    assets.create(pid, "character", "岑听澜", "守潮人", "墨蓝长袍", aliases=["阿澜"])
    assets.create(pid, "prop", "青铜灯", "旧灯", "")
    assets.create(pid, "scene", "望潮台", "海岸边的古塔", "")
    body = """1-1  望潮台  ·  黎明  外

△ 岑听澜背对镜头，站在暮色中的海岸。
   潮钟轻颤。海面静得像一块玻璃。

岑听澜（轻声）：今年的第一声潮，怎么晚了？
远处的声音：阿澜，你听。

△ 一只纸船逆风靠岸。船身写着一行熟悉的字。
   特写——天亮之前，别让灯灭了。

1-2  灯塔石阶  ·  清晨  外

△ 风把灯火吹向海面。岑听澜展开信纸，指腹停在最后一捺。

岑听澜：这是……父亲的字。
阿澜（画外音）：七年前，他走的那天，海也这样安静。

△ 岸边的浪头忽然静止。🌊

第三场  旧灯室  ·  清晨  内

△ 青铜灯亮了一瞬。墙上的海图浮出一条金线。
岑听澜：逆流？难道他还在等我？

场景 04 · 北岸渡口  日  外

△ 浓雾深处传来汽笛声。一艘旧船缓缓驶入港湾。

INT. LIGHTHOUSE - NIGHT

△ 墙上的钟开始倒转。

## 尾声 · 灯火

△ 她听见了第二声钟响。"""
    services.create_document(pid, 1, "script", "守潮人 · 潮钟初响", body, "验收")
    import desktop_workspace_browser_check as cinema
    import shutil

    items = [
        "岑听澜背对镜头，站在暮色中的海岸。",
        "海风掠过，少女忽然垂下眼帘。",
        "掌心的潮汐盘泛起金色微光。",
        "她警觉地回眸，望向远处的礁石。",
        "岑听澜抬手，指尖牵起一缕蓝光。",
        "潮阵渐开，海雾中浮现一艘船。",
        "海浪拍向石阶，留下一串脚印。",
        "青铜灯无声熄灭。",
        "她俯身捡起一封信。",
        "信纸上是父亲熟悉的笔迹。",
        "岑听澜走向望潮台，推开木门。",
        "天际亮起第一道晨光。",
    ]
    assets.create(pid, "prop", "潮汐盘", "古老的星盘", "")
    for i, summary in enumerate(items):
        ref = ""
        if i < 6:
            ref = f"shots/{pid}/frame-{i}.png"
            image = bc.mc.TMP / "files" / ref
            image.parent.mkdir(exist_ok=True, parents=True)
            art = Path("deliverables/岑听澜/CK2海岸六镜121104") / (cinema.STILLS[i] + ".png")
            if art.is_file():
                shutil.copyfile(art, image)
            else:
                cinema.ff("-f", "lavfi", "-i", "color=c=teal:s=320x176", "-frames:v", 1, image)
            if i in (0, 2, 3):
                assets.add_image({0: 3, 2: 4, 3: 1}[i], ref)
        bc.api(
            "/api/episodes/1/shots",
            token,
            "POST",
            dict(
                summary=summary,
                duration=[4, 3.5, 2, 4, 5, 6][i % 6],
                shot_size=["远景", "中景", "特写", "近景", "中景", "全景"][i % 6],
                camera_move=["推近", "跟随", "固定", "环绕", "横移", "拉远"][i % 6],
                prompt="暖金色逆光，" + summary if i < 8 else "",
                first_frame_image=ref,
                asset_ids=[[1, 3], [1], [4], [1], [1, 4], [3], [], [2], [1], [], [1, 3], []][i],
                aspect="16:9",
            ),
        )


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,document.activeElement.outerHTML.slice(0,116),q('.cs-current')?.dataset.sid,q('#shot-filter')?.value,q('[data-sid="9"]')?.hidden,q('#sm-error')?.textContent,q('#shot-order-status')?.textContent,q('#view-root').innerText.slice(345,710),q('dialog[open], .modal:not([hidden])')?.innerText.slice(0,120)]"""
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
            bc.capture(c, shots, ("改前" if old else "改后") + "-" + str(name), delay=125)

        bc.viewport(c, 1440, 900)

        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        test("分镜首屏", "qa('[data-shot-list] [data-sid]').length===12")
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
                  if(q('#shot-filter'))mod.enhanceSelect(q('#shot-filter'));
                } else mod.restorePicks();
                scrollTo(0,0)})()""")
            snap(w)
            stats = js(
                """(()=>{let rows=qa('[data-shot-list] [data-sid]').map(x=>x.getBoundingClientRect());return [innerWidth,document.documentElement.scrollWidth-innerWidth,Math.round(rows[0].top),rows.filter(r=>r.bottom<=innerHeight).length,...['#shot-ref-toggle','#prep-query','#shot-batch-media'].map(sel=>+!!q(sel)?.offsetWidth)]})()"""
            )
            print("首屏", stats)
            if not old:
                assert stats[1] <= 0, stats
        for w, h, theme in [(1440, 900, "day"), (390, 844, "night")]:
            lib.size(c, w, h, theme)
            click("[data-shot-view=grid]")
            test("画廊就绪", "qa('.sb-card').length===12 && !!q('.sb-card img')?.naturalWidth")
            js("scrollTo(0,0)")
            snap("画廊" + str(w))
            thumbs = js("qa('.sb-avatar-pill img').map(img=>[img.offsetWidth,img.offsetHeight])")
            print("资产缩略图", w, thumbs[0])
            if not old:
                test(
                    "资产头像高度受控",
                    "qa('.sb-avatar-pill img').length>0 && qa('.sb-avatar-pill img').every(i=>i.offsetWidth===24 && i.offsetHeight===24)",
                )
                test(
                    "画廊不横溢",
                    "document.documentElement.scrollWidth<=innerWidth && qa('.sb-card').every(el=>el.scrollWidth<=el.clientWidth+1)",
                )
            click("[data-shot-view=table]")
            test("列表就绪", "qa('tr[data-sid]').length===12")
        if old:
            return

        test(
            "对照和查找直达",
            "['#shot-ref-toggle','#prep-query','#shot-filter','#shot-batch-media'].every(s=>visible(q(s)?.closest('.fv-pick')?.querySelector('button')||q(s)))",
        )
        lib.size(c, 1440, 900)
        js("""window.order=()=>qa('[data-sid]:not([hidden])').map(r=>r.dataset.sid).join(',')
            window.reorders=()=>sent.filter(([p])=>p.endsWith('/shots/reorder'))
            window.errorsFound=()=>window.__errs.length||sent.some(([p])=>p.startsWith('/api/jobs')||p.includes('asset-generations'))
        """)
        click('[data-pick-shot="2"]')
        click('[data-pick-shot="3"]')
        setval("#prep-query", "潮汐盘", "input")
        test(
            "绑定道具也可检索",
            "order()==='3,5' && q('#prep-results').textContent.includes('已取消 1 镜') && !q('[data-pick-shot=\"2\"]').checked && q('[data-pick-shot=\"3\"]').checked",
        )
        test(
            "定位器只列可见镜头",
            """qa('[data-cs-index]').map(b=>b.textContent).join()==='003,005'
                && qa('.cs-address option:enabled').map(o=>o.value).join()===order()
                && qa('.cs-address option:enabled').map(o=>o.textContent.split(' · ')[0]).join()==='003,005'""",
        )
        click('[data-cs-step="1"]')
        test(
            "跳过隐藏镜仍按原时码定位",
            "q('.cs-current').dataset.sid==='5' && q('.cs-time').innerText.includes('00:13.500') && q('[data-cs-step=\"1\"]').disabled",
        )
        click("#shot-more-5")
        test(
            "筛选时关闭更多菜单调序",
            "!q('[data-dir]') && !!q('[data-dup-shot]') && q('#shot-sort-5').disabled",
        )
        click("#shot-more-5")
        click("#shot-pick-all")
        click("[data-shot-view=grid]")
        test(
            "画廊沿用筛选和可见选择",
            "q('.sb-card') && order()==='3,5' && q('#shot-pick-all').checked && qa('[data-pick-shot]:checked').length===2 && !q('video')",
        )
        click('[data-sid="3"] .sb-prompt-detail summary')
        test(
            "画廊可原位读词",
            "q('details.sb-prompt-detail[open]')?.innerText.includes('暖金色逆光')",
        )
        snap("画廊筛选")
        setval("#shot-filter", "asset")
        test(
            "组合筛选无结果不残留勾选",
            "order()==='' && q('#shot-pick-all').disabled && !q('[data-pick-shot]:checked') && !q('.cs-current') && !q('.cs-preview img') && q('#shot-batch-bar').hidden",
        )
        click("[data-query-clear]")
        test(
            "清空筛选恢复定位",
            "q('#shot-filter').value==='' && !q('#prep-query').value && !!q('.cs-current') && !q('[data-pick-shot]:checked')",
        )
        setval("#shot-filter", "prompt")
        test("提示词缺口", "order()==='9,10,11,12' && !!q('[data-sid=\"9\"] .sb-use-summary')")
        setval("#shot-filter", "asset")
        test("未关联资产", "order()==='7,10,12'")
        setval("#shot-filter", "frame")
        test("首尾参考缺口", "order()==='7,8,9,10,11,12'")
        setval("#shot-filter", "idle")
        test("作业未提交", "qa('.sb-card:not([hidden])').length===12")
        click("[data-query-clear]")
        setval("#prep-query", "第 1 镜", "input")
        test("精确镜号不串十位", "order()==='1'")
        setval("#prep-query", "阿澜", "input")
        test("按角色别名检索", "order()==='1,2,4,5,9,11'")
        click('[data-sid="4"] [data-goto-asset="1"]')
        test(
            "按资产编号进入详情",
            "location.hash==='#assets/0/a1' && q('#ad-name')?.value==='岑听澜'",
        )
        lib.route(c, "writing", 2)
        test("回分镜保留筛选", "q('#prep-query')?.value==='阿澜' && order()==='1,2,4,5,9,11'")
        click("[data-query-clear]")
        click("[data-shot-view=table]")
        test("返回列表", "!!q('tr[data-sid]') && !q('[data-shot-grip]').disabled")
        setval("#shot-filter", "prompt")
        click('[data-edit-shot="9"]')
        test("定位未填词的镜头", "visible(q('#sm-prompt')) && !q('#sm-prompt').value")
        test(
            "等本镜引用读取完成",
            "!!q('#sm-reference-fields [data-reference-asset]') && visible(q('#sm-save'))",
        )
        setval("#sm-prompt", "潮汐线上的来信", "input")
        click("#sm-save")
        test(
            "填好提示词后保留原筛选并告知去向",
            "order()==='10,11,12' && visible(q('#shot-order-status button')) && q('#shot-filter').value==='prompt'",
        )
        # 后台页 focusin 不一定送达，主动模拟；定位仍须更新左侧预览。
        js("""const area=q('[data-shot-list]');
            function skip(e){e.stopImmediatePropagation()}
            area.addEventListener('focusin',skip,true);
            q('#shot-order-status button').click();
            area.removeEventListener('focusin',skip,true)""")
        test(
            "一键找回刚保存的镜头",
            "q('.cs-current')?.dataset.sid==='9' && document.activeElement.dataset.editShot==='9' && q('#shot-filter').value===''",
        )
        lib.size(c, 390, 844, "night")
        lib.tap(c, "#shot-sort-2")
        lib.tap(c, "[data-shift-to]")
        test(
            "调序默认不写回",
            "visible(q('#sb-move-number')) && q('.sb-destination [data-apply]').disabled",
        )
        for n in ["", "0", "13", "3.5", "2"]:
            setval("#sb-move-number", n, "input")
            assert js("q('.sb-destination [data-apply]').disabled && reorders().length===0")
        setval("#sb-move-number", 11, "input")
        test(
            "目标相邻镜头预告",
            "q('#sb-move-preview').textContent.includes('望潮台') && q('#sb-move-preview').textContent.includes('晨光')",
        )
        snap("调序")
        lib.tap(c, ".sb-destination [data-cancel]")
        test(
            "取消还焦不写入",
            "!q('#sb-move-number') && !reorders().length && document.activeElement.id==='shot-sort-2'",
        )
        click("#shot-sort-2")
        click("[data-shift-to]")
        setval("#sb-move-number", 11, "input")
        js("window.hold='/api/episodes/1/shots/reorder'")
        click(".sb-destination [data-apply]")
        test(
            "移动请求在途", "typeof resumeWrite==='function' && !!q('[data-shot-list][aria-busy]')"
        )
        click("#shot-more-3")
        test("在途不接受重复调序", "q('#shot-list-menu').hidden && reorders().length===1")
        js("hold='';resumeWrite();window.resumeWrite=null")
        test(
            "移动后跟随同一镜头",
            "order()==='1,3,4,5,6,7,8,9,10,11,2,12' && q('#shot-order-status')?.textContent.includes('第 11 镜') && q('.cs-current')?.dataset.sid==='2' && document.activeElement.id==='shot-sort-2'",
        )
        truth = bc.api("/api/episodes/1/shots", token)
        assert truth[10]["id"] == 2 and truth[10]["seq"] == 11 and truth[10]["asset_ids"] == [1]
        lib.size(c, 1440, 900)
        js("window.offline='/api/episodes/1/shots'")
        click('[data-gen-shot="3"]')
        test("核验离线停在分镜", "visible(q('[data-a-ok]')) && !q('#jm-prompt')")
        click("[data-a-ok]")
        js("offline=''")
        bc.api(
            "/api/shots/3",
            token,
            "PATCH",
            dict(expected_revision=truth[1]["revision"], prompt="海风吹动金色刻度"),
        )
        click('[data-gen-shot="3"]')
        test(
            "过期版本不交接",
            "visible(q('[data-d-ok]')) && q('[data-d-title]').textContent.includes('镜头已有更新') && !q('#jm-prompt')",
        )
        click("[data-d-ok]")
        test(
            "主动刷新读回最新提示词",
            "q('[data-sid=\"3\"] .shot-prompt')?.textContent.includes('吹动金色刻度')",
        )
        # 模拟已发出、无法随页面卸载取消的响应，要求返回后仍检查所属集。
        js("""window.gets=[];window.hold='/api/episodes/1/shots';window.doneHeld=false;
             const real=window.fetch;
             window.fetch=(input,opts={})=>new URL(input.url||input,location.href).pathname===hold
                 ? real(input,{...opts,signal:undefined}) : real(input,opts)""")
        click('[data-gen-shot="3"]')
        click('[data-gen-shot="5"]')
        test(
            "连点只读一次", "typeof resumeWrite==='function' && gets.filter(p=>p===hold).length===1"
        )
        click('#shot-episodes [data-pick="2"]')
        test("切到空集不带选择", "!!q('#shot-new-empty') && !q('#prep-query')")
        js("resumeWrite();window.resumeWrite=null")
        test("旧集响应已返回", "!!window.doneHeld")
        js("hold=''")
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        test(
            "切集后不被旧回包劫持",
            "!!q('#shot-new-empty') && location.hash.startsWith('#writing/2') && !q('#jm-prompt')",
        )
        click('#shot-episodes [data-pick="1"]')
        test("返回原集", "!!q('[data-gen-shot=\"3\"]')")
        click('[data-gen-shot="3"]')
        test(
            "生成只预填本镜最新词",
            "visible(q('#jm-prompt')) && q('#jm-prompt').value==='海风吹动金色刻度' && q('#jm-link').textContent.includes('镜 ID 3')",
        )
        test("无脚本错误、无生成、仅一次排序", "!errorsFound() && reorders().length===1")
        from db import get_conn

        with get_conn() as db:
            assert db.execute("SELECT count(*) FROM job").fetchone()[0] == 0


MUTATIONS = [
    (
        "js/views/writing-shots.js",
        "row.dispatchEvent(new CustomEvent('shots:locate', { bubbles:true }));",
        "void 0;",
        "一键找回刚保存的镜头",
    ),
    (
        "css/storyboard-workspace.css",
        "flex:none; width:24px; height:24px;",
        "flex:none; width:300px; height:160px;",
        "资产头像高度受控",
    ),
    (
        "js/views/writing-shot-actions.js",
        "rows.length > 1 && sortable() ?",
        "rows.length > 1 ?",
        "筛选时关闭更多菜单调序",
    ),
    (
        "js/views/writing-cut-reader.js",
        "visible[step + Number(btn.dataset.csStep)]",
        "current + Number(btn.dataset.csStep)",
        "跳过隐藏镜仍按原时码定位",
    ),
    ("js/views/writing-shots.js", "original.revision !== shot.revision", "false", "过期版本不交接"),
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
