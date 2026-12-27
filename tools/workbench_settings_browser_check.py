"""镜头工作台设定弹窗离线回归。临时库、静帧和 Chromium，无模型调用。"""

import argparse
import json
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import desktop_workspace_browser_check as cinema
import library_touch_browser_check as lib
import production_browser_check as bc


def seed(token):
    from repositories.content import assets, variants

    pid = bc.api("/api/projects", token, "POST", {"name": "海上来信"})["id"]
    for title in ("潮汐异动", "无名来客"):
        bc.api("/api/projects/1/episodes", token, "POST", {"title": title})
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": 1})
    assets.create(pid, "character", "岑听澜", "守潮人", "墨蓝长袍")
    assets.create(pid, "prop", "未引用道具", "", "")
    for name in ("临海行装", "未引用造型"):
        variants.create(asset_id=1, variant_type="outfit", name=name)
    for i in range(6):
        path = f"shots/1/frame-{i}.png"
        image = bc.mc.TMP / "files" / path
        image.parent.mkdir(exist_ok=True, parents=True)
        art = Path("deliverables/岑听澜/CK2海岸六镜121104") / (
            cinema.STILLS[i] + ".png"
        )
        if art.is_file():
            shutil.copyfile(art, image)
        else:
            cinema.ff(
                "-f", "lavfi", "-i", "color=c=teal:s=320x176", "-frames:v", 1, image
            )
        if i in (1, 2, 5):
            assets.add_image(2 if i == 5 else 1, path)
        elif i in (3, 4):
            variants.add_image(i - 2, path)
    bc.api(
        "/api/episodes/1/shots",
        token,
        "POST",
        {
            "summary": "海风掠过，岑听澜回眸望向远处的礁石。",
            "prompt": "暖金色逆光，蓝色披风随风扬起，海面泛起细碎波光。镜头缓缓推近，聚焦少女回眸时的眼神。",
            "negative_prompt": "过曝，画面抖动，重复人物",
            "duration": 4.5,
            "shot_size": "中景",
            "camera_move": "推镜",
            "style": "电影感，柔光",
            "aspect": "16:9",
            "asset_ids": [1],
            "variant_ids": [1],
            "first_frame_image": "shots/1/frame-0.png",
            "last_frame_image": "shots/1/frame-3.png",
            "trim_in_ms": 50,
        },
    )
    bc.api(
        "/api/episodes/2/shots",
        token,
        "POST",
        {"summary": "第二集独立镜头", "duration": 5},
    )


def exercise(frontend=None, old=False, shots=None):
    with (
        bc.isolated_browser(desk.RECORD, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        seed(token)
        js = c.eval

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                document.activeElement.id,q('#sw-error')?.textContent,q('#sw-modal')?.innerText.slice(-310),
                window.gets?.slice(-3)]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(key, val, event="input"):
            js(f"""(()=>{{const el=q('#sw-{key}');el.value={json.dumps(str(val))};
            el.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()""")

        def snap(name):
            bc.capture(
                c,
                shots,
                "设定-" + ("改前" if old else "改后") + "-" + str(name),
                delay=200,
            )

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#shot/0/a1")
        test(
            "工作台打开",
            "window.q && document.readyState==='complete' && !!q('#sw-edit')",
        )
        click("#sw-edit")
        test("设定打开", "!q('#sw-modal').hidden")
        if not old:
            test(
                "首尾帧均已解码",
                "qa('#sw-modal [data-preview] img').filter(i=>i.complete && i.naturalWidth>0).length===2",
            )
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
            (640, 360, "night"),
        ]:
            lib.size(c, w, h, theme)
            js("q('#sw-modal .modal-body').scrollTop=0")
            snap(w)
            stats = js("""(()=>{let b=q('#sw-modal .modal-body'),s=q('#sw-save').getBoundingClientRect();
                return [innerWidth,b.clientWidth,b.clientHeight,b.scrollHeight-b.clientHeight,b.scrollWidth-b.clientWidth,
                 s.bottom<=innerHeight && s.right<=innerWidth && !!s.width && s.top>0,
                 qa('#sw-modal img').filter(i=>i.naturalWidth>0).length]})()""")
            print("视口宽、内容宽高、剩余滚动、横溢、可保存、帧预览数", stats)
            if not old:
                assert stats[4] <= 0 and stats[5] and stats[6] == 2, stats
                if w in (1280, 1440, 2560, 820):
                    assert stats[3] == 0, stats
        if old:
            return

        lib.size(c, 390, 844, "night")
        lib.tap(c, "[data-wse-go=frames]")
        test(
            "手机定位首尾帧",
            "document.activeElement===q('#wse-frames') && q('#sw-first-frame').getBoundingClientRect().bottom<q('#sw-save').getBoundingClientRect().top",
        )
        js(
            "window.original=q('#sw-prompt').value; window.gets=[]; window.offline='/api/projects/1/assets'"
        )
        lib.tap(c, "[data-pick-path=first]")
        test(
            "引用图离线可重试",
            "!!q('#sw-reference-list [data-retry]') && q('#sw-first-frame').value==='shots/1/frame-0.png'",
        )
        js("window.offline=''")
        lib.tap(c, "#sw-reference-list [data-retry]")
        test(
            "只列已关联的资产与形态",
            """qa('[data-reference-index]').length===3 && q('#sw-reference-list').innerText.includes('临海行装')
             && !q('#sw-reference-list').innerText.includes('未引用') && qa('[data-reference-index] img').every(i=>i.naturalWidth>0)""",
        )
        snap("引用图390")
        lib.tap(c, "[data-reference-index='1']")
        test(
            "选图只改首帧",
            "q('#sw-first-frame').value==='shots/1/frame-2.png' && q('#sw-last-frame').value==='shots/1/frame-3.png' && q('#sw-reference').hidden",
        )
        lib.tap(c, "[data-pick-path=last]")
        test(
            "本次编辑内复用列表",
            "gets.filter(path=>path==='/api/projects/1/assets').length===2 && q('#sw-reference-title').innerText.includes('尾帧')",
        )
        lib.tap(c, "[data-reference-index='0']")
        lib.tap(c, "#sw-swap-frames")
        test(
            "交换后路径与预览一致",
            """q('#sw-first-frame').value==='shots/1/frame-1.png' && q('#sw-last-frame').value==='shots/1/frame-2.png' &&
          q('[data-preview=last] img')?.src.includes('frame-2.png')""",
        )
        lib.tap(c, "[data-remove-path=last]")
        test(
            "清空尾帧不改首帧",
            "!q('#sw-last-frame').value && !q('[data-preview=last] img') && !!q('#sw-first-frame').value",
        )
        setval("last-frame", "https://example.invalid/hidden.png")
        test(
            "手填外部地址不触发预览",
            "q('[data-preview=last]').innerText.includes('仅预览平台内图片') && !q('[data-preview=last] img')",
        )
        setval("last-frame", "shots/1/frame-2.png")
        test("手填本地路径有缩略图", "q('[data-preview=last] img')?.naturalWidth>0")
        lib.tap(c, "[data-wse-go=words]")
        lib.tap(c, "#sw-merge-spec")
        lib.tap(c, "#sw-merge-spec")
        test(
            "合并设定不重复",
            """q('#sw-prompt').value===original+'；景别：中景；运镜：推镜；风格：电影感，柔光'""",
        )
        click("#sw-merge-summary")
        test("摘要追加", "q('#sw-prompt').value.endsWith(q('#sw-summary').value)")
        setval("prompt", "镜" * 1999 + "🎥")
        click("#sw-merge-spec")
        test(
            "合并越界原词不丢",
            "q('#sw-prompt').value==='镜'.repeat(1999)+'🎥' && q('#sw-merge-msg').innerText.includes('超出')",
        )
        setval("prompt", "镜" * 2000 + "🎥")
        click("#sw-save")
        test(
            "超长提示词定位",
            "document.activeElement===q('#sw-prompt') && q('#sw-error').innerText.includes('2000')",
        )
        setval("prompt", "潮声渐近")
        setval("duration", "0")
        click("#sw-save")
        test(
            "时长定位",
            "document.activeElement===q('#sw-duration') && q('#sw-duration').getAttribute('aria-invalid')==='true'",
        )
        setval("duration", "4.5")
        setval("trim-out", "1")
        click("#sw-save")
        test(
            "出点定位",
            "document.activeElement===q('#sw-trim-out') && q('#sw-error').innerText.includes('出点必须大于入点')",
        )
        setval("trim-out", "350")
        setval("transition", "crossfade", "change")
        click("[data-close=sw-modal]")
        test(
            "取消不提交",
            "q('#sw-modal').hidden && !sent.some(([path])=>path==='/api/shots/1')",
        )
        js("location.hash='#shot/0/a2'")
        test("切到第二集", "q('#sw-summary')?.value==='第二集独立镜头'")
        click("#sw-edit")
        test(
            "跨集不读旧稿",
            "!q('#sw-modal').hidden && !q('#sw-modal [data-draft-action]') && !q('#sw-first-frame').value",
        )
        click("[data-close=sw-modal]")
        js("location.hash='#shot/0/a1'")
        test("回到原镜", "q('#sw-summary')?.value.includes('海风掠过')")
        click("#sw-edit")
        test(
            "取消再开先显示已保存值",
            "q('#sw-prompt').value===original && q('#sw-first-frame').value==='shots/1/frame-0.png' && !!q('#sw-modal [data-draft-action=resume]')",
        )
        click("#sw-modal [data-draft-action=resume]")
        test(
            "恢复设定含首尾帧与转场",
            """q('#sw-prompt').value==='潮声渐近' && q('#sw-first-frame').value==='shots/1/frame-1.png'
            && q('#sw-last-frame').value==='shots/1/frame-2.png' && q('#sw-transition').value==='crossfade' &&
            q('#sw-trim-out').value==='350' && q('[data-preview=first] img')?.src.includes('frame-1.png')""",
        )
        lib.size(c, 1440, 900)
        js("window.offline='/api/shots/1'")
        click("#sw-save")
        test(
            "保存失败保留输入",
            "!!q('#sw-error').innerText && !q('#sw-save').disabled && q('#sw-prompt').value==='潮声渐近'",
        )
        js(
            "window.offline='';window.sent=[];window.hold='/api/shots/1';window.old=q('#sw-modal')"
        )
        click("#sw-save")
        click("#sw-save")
        click("[data-close=sw-modal]")
        test(
            "在途禁止取消与重复提交",
            "!old.hidden && typeof resumeWrite==='function' && sent.filter(([p])=>p===hold).length===1",
        )
        js("resumeWrite()")
        test(
            "提交成功刷新原镜",
            "!old.isConnected && q('#sw-prompt')?.value==='潮声渐近'",
        )
        row = bc.api("/api/episodes/1/shots", token)[0]
        patch = json.loads(js("sent.find(([p])=>p===hold)[1]"))
        assert set(patch) == {
            "prompt",
            "transition",
            "first_frame_image",
            "last_frame_image",
            "trim_out_ms",
            "expected_revision",
        }, patch
        assert row["asset_ids"] == [1] and row["variant_ids"] == [1]
        assert all(
            row[key] == val for key, val in patch.items() if key != "expected_revision"
        )
        click("#sw-edit")
        test("成功清空草稿", "!q('#sw-modal [data-draft-action]') && !__errs.length")
        setval("trim-out", "1600")
        setval("prompt", "停在潮汐盘上")
        click("[data-close=sw-modal]")
        setval("trim-out-num", "950")
        click("#sw-edit")
        test(
            "工作台粗剪随设定带入且明确提示冲突",
            """q('#sw-trim-out').value==='950' && q('#sw-cut-source').innerText.includes('一并提交') &&
               q('#sw-modal .draft-offer').innerText.includes('与工作台不同')""",
        )
        click("#sw-modal [data-draft-action=resume]")
        test(
            "采用设定草稿后提示覆盖并允许回选",
            """q('#sw-trim-out').value==='1600' && q('#sw-cut-source').innerText.includes('替换暂存')
               && q('#sw-use-cut').offsetWidth>0""",
        )
        snap("粗剪冲突1440")
        click("#sw-use-cut")
        test(
            "切回工作台粗剪保留提示词",
            "q('#sw-trim-out').value==='950' && q('#sw-prompt').value==='停在潮汐盘上'",
        )
        js("window.old=q('#sw-modal');window.hold=''")
        click("#sw-save")
        test(
            "保存时采用用户选择的粗剪",
            "!old.isConnected && q('#sw-trim-out-num')?.value==='950' && q('#sw-prompt')?.value==='停在潮汐盘上'",
        )
        assert bc.api("/api/episodes/1/shots", token)[0]["trim_out_ms"] == 950
        click("#sw-edit")
        test(
            "两类草稿均清除",
            "q('#sw-cut-source').hidden && !q('#sw-modal [data-draft-action]')",
        )
        js("""(async()=>{window.s=(await import('/js/store.js')).store;
            window.oldPerms=s.permissions;
            s.permissions=s.permissions.filter(x=>x!=='asset:read');window.gets=[]})()""")
        click("[data-pick-path=first]")
        test(
            "资产权限撤回不请求引用图",
            "q('#sw-reference').hidden && !gets.includes('/api/projects/1/assets')",
        )
        js("""window.s.permissions=oldPerms;window.hold='/api/projects/1/assets';window.resumeWrite=null;
            window.doneHeld=false;const next=window.fetch;window.fetch=(path,opts={}) =>
              String(path).includes('/api/projects/1/assets') ? next(path,{...opts,signal:undefined}) : next(path,opts)""")
        click("[data-pick-path=last]")
        test("引用图请求在途", "typeof resumeWrite==='function'")
        click("[data-close=sw-modal]")
        click("#sw-edit")
        js("resumeWrite()")
        test("已收到上次打开的旧回包", "window.doneHeld")
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        test(
            "旧回包不污染重开的引用图",
            "q('#sw-reference').hidden && !q('#sw-reference-list').childElementCount && !__errs.length",
        )
        from db import get_conn

        with get_conn() as db:
            assert db.execute("SELECT count(*) FROM job").fetchone()[0] == 0
        print("差异保存，引用不变，零生成", sorted(patch))


SETTINGS = "js/views/workbench-settings.js"
MUTATIONS = [
    (SETTINGS, "if (forms.has(form.id))", "if (true)", "只列已关联的资产与形态"),
    (SETTINGS, "count(next) > limits.prompt", "false", "合并越界原词不丢"),
    (
        SETTINGS,
        "el.value = saved[el.id];",
        "if (el.id !== 'sw-first-frame') el.value = saved[el.id];",
        "恢复设定含首尾帧与转场",
    ),
    (
        SETTINGS,
        "pendingCut = shotDraft(userId, d).read();",
        "pendingCut = null;",
        "工作台粗剪随设定带入且明确提示冲突",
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
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, bool(args.before), args.screenshots)
