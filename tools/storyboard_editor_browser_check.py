"""真实 Chromium 验证分镜编辑和引用。临时库与服务，不启动 Worker 或生成模型。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="海上来信")
    eid = post(f"/api/projects/{pid}/episodes", title="潮钟初响")
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    assert pid == eid == 1
    url = "/api/projects/1/assets"
    assert post(url, kind="character", name="岑听澜", aliases=["阿澜"]) == 1
    for i, (kind, name) in enumerate(
        [
            ("scene", "望潮台"),
            ("prop", "青铜灯"),
            ("character", "渡船人"),
            ("character", "小满"),
            ("scene", "旧港"),
            ("scene", "钟楼"),
            ("prop", "信笺"),
            ("prop", "潮钟"),
        ],
        2,
    ):
        assert post(url, kind=kind, name=name) == i
    assert (
        post(
            "/api/assets/1/variants",
            variant_type="outfit",
            name="守潮礼服",
            prompt="墨蓝衣袍，青玉发簪",
        )
        == 1
    )
    post("/api/assets/1/variants", variant_type="outfit", name="远行斗篷", prompt="织金斗篷")
    assert (
        post(
            "/api/episodes/1/shots",
            summary="岑听澜提着青铜灯，沿着石阶走上望潮台。风向变了，她侧过脸，望向灯火渐熄的旧港。",
            prompt="薄雾笼罩海岸，海风吹动鬓发与衣角，青铜灯里一抹橙红映亮她的眼睛。",
            duration=4.5,
            shot_size="中景",
            camera_move="跟随",
            style="冷暖对照，手绘水彩",
            asset_ids=[1, 2, 3],
            variant_ids=[1],
            reference_requirements=[dict(asset_id=1, variant_id=1, purpose="侧脸")],
        )
        == 1
    )
    post("/api/episodes/1/shots", summary="潮钟轻响，山下传来一声短促的汽笛。")


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(desk.RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,q('#shot-modal')?.innerText.slice(0,215),q('#sm-error')?.textContent]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, value):
            js(
                f"""(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(value))};s.dispatchEvent(new Event('input',{{bubbles:true}}))}})()"""
            )

        def insert(selector, text):
            # 通过浏览器编辑路径插入内容，直接赋值无法暴露原生 maxlength 截断。
            assert js(
                f"""(()=>{{const el=q({json.dumps(selector)});el.focus();el.select();return document.activeElement===el}})()"""
            )
            c.cmd("Input.insertText", text=text)

        def snap(name):
            bc.capture(c, shots, ("编辑-改前-" if old else "编辑-改后-") + str(name), delay=175)

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        edit = '[data-edit-shot="1"]'
        test("打开第一镜", "!!q('[data-edit-shot=\"1\"]')", 12)
        click(edit)
        test(
            "镜头引用与形态还原",
            "q('#sm-reference-fields [data-reference-variant=\"1\"]')?.value==='侧脸' && qa('#sm-assets [data-unpick]').length===3",
        )
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "day"),
            (820, 1180, "night"),
            (640, 360, "day"),
            (390, 844, "day"),
            (320, 568, "night"),
        ]:
            lib.size(c, w, h, theme)
            js("q('#shot-modal .modal-body').scrollTop=0")
            snap(w)
            layout = js("""(()=>{
              const area=q('#shot-modal .modal-body');
              const visibleInPanel = sel => qa(sel).filter(el => {
                const box=el.getBoundingClientRect(),clip=area.getBoundingClientRect();
                return box.height>0 && box.top>=clip.top && box.bottom<=clip.bottom;
              }).length;
              return {
                contentWidth:q('#sm-summary').clientWidth,
                scrollRemaining:area.scrollHeight-area.clientHeight,
                variantsVisible:visibleInPanel('[data-pick-variant]'),
                usesVisible:visibleInPanel('[data-reference-asset]')
              };
            })()""")
            print(f"首屏 {w}×{h}", layout, flush=True)
            if old:
                continue
            if w >= 1440 or w == 820:
                assert layout["variantsVisible"] == 2 and layout["usesVisible"] == 4, layout
            test(
                f"{w}×{h} 内容无横溢，保存区始终可用",
                """(()=>{
              const panel=q('#shot-modal .modal-body'),save=q('#sm-save');
              const rect=save.getBoundingClientRect();
              return panel.scrollWidth<=panel.clientWidth+1 && rect.bottom<=innerHeight+1 &&
                rect.top>=panel.getBoundingClientRect().bottom-1 && save.contains(document.elementFromPoint(rect.x+5,rect.y+10));
            })()""",
            )
            if w <= 820:
                for key, id in [
                    ("提示词", "sm-wording"),
                    ("引用", "sm-links"),
                    ("镜头", "sm-composition"),
                ]:
                    lib.tap(c, f'[data-sm-to="{id}"]')
                    test(
                        f"{w} 触控定位{key}",
                        f"""(()=>{{
                      const target=q('#{id}').getBoundingClientRect();
                      const panel=q('#shot-modal .modal-body').getBoundingClientRect();
                      return target.top>=panel.top-1 && target.top+42<=panel.bottom;
                    }})()""",
                    )
                    if id == "sm-links":
                        snap(f"{w}-引用")
        if old:
            return
        lib.size(c, 390, 844)
        lib.tap(c, '[data-sm-to="sm-links"]')
        setval("#sm-asset-q", "远行斗篷")
        test(
            "用形态名反查人物",
            "qa('[data-pick-asset]').length===1 && q('[data-pick-asset]').dataset.pickAsset==='1'",
        )
        setval("#sm-asset-q", "阿澜")
        test("别名命中", "q('[data-pick-asset]')?.dataset.pickAsset==='1'")
        setval("#sm-asset-q", "")
        lib.tap(c, '[data-sm-filter="prop"]')
        test(
            "类别筛选不丢引用",
            "qa('[data-pick-asset]').length===3 && qa('#sm-assets [data-unpick]').length===3",
        )
        lib.tap(c, '[data-sm-inspect="1"]')
        test(
            "所选形态直达图库",
            "visible(q('[data-shot-library] [data-lib-form=\"1\"][aria-pressed=true]'))",
        )
        test(
            "查看图库不改引用或提示词",
            "qa('#sm-assets [data-unpick]').length===3 && q('#sm-prompt').value.endsWith('的眼睛。')",
        )
        snap("390-图库")
        lib.tap(c, ".wr-shot-library summary")
        lib.tap(c, "[data-merge-variant-prompt]")
        test("合入形态描述", "q('#sm-prompt').value.endsWith('；守潮礼服：墨蓝衣袍，青玉发簪')")
        click("[data-merge-variant-prompt]")
        test("形态描述只追加一次", "q('#sm-prompt').value.split('墨蓝衣袍').length===2", 1)
        click("#sm-cancel")
        click(edit)
        test("程序合并也能恢复草稿", "!!q('#shot-modal [data-draft-action=resume]')", 1)
        click("#shot-modal [data-draft-action=resume]")
        test(
            "恢复含追加后的提示词",
            "q('#sm-prompt').value.endsWith('青玉发簪') && q('#sm-prompt-count').textContent.startsWith(q('#sm-prompt').value.length+' /')",
        )
        click("#sm-merge-spec")
        click("#sm-merge-spec")
        test(
            "镜头参数合入且去重",
            "q('#sm-prompt').value.split('景别：中景').length===2 && q('#sm-prompt').value.endsWith('运镜：跟随；风格：冷暖对照，手绘水彩')",
        )
        setval("#sm-prompt", "甲" * 1999)
        click("#sm-merge-spec")
        test(
            "超长合并保留原文",
            "q('#sm-prompt').value==='甲'.repeat(1999) && q('#sm-error').textContent.includes('超出')",
            1,
        )
        setval("#sm-prompt", "")
        click("#sm-add-summary")
        test("加入镜头内容", "q('#sm-prompt').value===q('#sm-summary').value")
        test("形态组可编辑", "!!q('[data-pick-variant=\"2\"]')")
        click('[data-pick-variant="2"]')
        use = '[data-reference-variant="2"]'
        setval(use, "反" * 31)
        click("#sm-save")
        test(
            "用途超长自动定位",
            "document.activeElement.matches('[data-reference-variant=\"2\"][aria-invalid=true]') && !sent.some(([p])=>p.includes('/shots/'))",
        )
        setval(use, "背影\n侧脸")
        click("#sm-cancel")
        test("引用改动退出确认", "visible(q('[data-d-cancel]')) && !q('#shot-modal').hidden", 1)
        click("[data-d-cancel]")
        test("确认取消保留用途", r"""q('[data-reference-variant="2"]').value==='背影\n侧脸'""")
        lib.size(c, 1440, 900)
        click("[data-merge-variant-prompt]")
        js("q('#shot-modal .modal-body').scrollTop=0")
        snap("1440-合并")
        js("window.old=q('#shot-modal');q('#sm-save').click();q('#sm-save').click()")
        test(
            "只写入一次",
            "!old.isConnected && !!q('#shot-modal') && sent.filter(([p])=>p==='/api/shots/1').length===1",
        )

        def first():
            return bc.api("/api/episodes/1/shots", token)[0]

        saved = first()
        assert saved["variant_ids"] == [1, 2] and "织金斗篷" in saved["prompt"]
        assert [(row["variant_id"], row["purpose"]) for row in saved["reference_requirements"]] == [
            (1, "侧脸"),
            (2, "背影"),
            (2, "侧脸"),
        ]
        print("通过 真实接口回读形态、用途与提示词")
        js("window.offline='/api/assets/1/variants'")
        click(edit)
        test(
            "形态失败可重试",
            "visible(q('[data-retry-variant=\"1\"]')) && q('#sm-reference-fields [data-reference-variant=\"1\"]')?.value==='侧脸'",
        )
        snap("1440-重试")
        js("window.offline=''")
        click('[data-retry-variant="1"]')
        test(
            "重试还原两项选择",
            "qa('[data-pick-variant][aria-pressed=true]').length===2 && !q('[data-retry-variant]')",
        )
        click('[data-unpick="1"]')
        test(
            "去除角色同时解除形态和用途",
            "q('#sm-selected').textContent.includes('0 个形态') && !q('[data-reference-asset=\"1\"]')",
        )
        click("#sm-cancel")
        click("[data-d-ok]")
        test(
            "明确放弃不写入",
            "q('#shot-modal').hidden && sent.filter(([p])=>p==='/api/shots/1').length===1",
        )
        js("window.hold='/api/assets/1/variants';window.gets.length=0")
        click(edit)
        test("形态挂起", "!!window.resumeWrite")
        click('[data-pick-asset="4"]')
        test("在途形态只读一次", "gets.filter(p=>p===hold).length===1", 1)
        click("#sm-save")
        test(
            "在途不能提交",
            "q('#sm-error').textContent.includes('读取完成') && sent.filter(([p])=>p==='/api/shots/1').length===1",
        )
        click("#sm-cancel")
        click("[data-d-ok]")
        test("可放弃在途选择", "q('#shot-modal').hidden")
        click('[data-edit-shot="2"]')
        js(
            "hold='';resumeWrite();new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
        )
        test(
            "关闭后的回包不覆盖下一镜",
            "q('#sm-summary').value.startsWith('潮钟轻响') && !q('#sm-variants').childElementCount && !q('#sm-reference-fields').childElementCount",
        )
        click("#sm-cancel")
        js("window.offline='/api/projects/1/assets';window.gets.length=0")
        lib.route(c, "writing", 2)
        test("离线清单下继续编辑", "!!q('[data-edit-shot=\"1\"]')")
        click(edit)
        test(
            "清单失败保留关联，禁用空清单",
            "visible(q('#sm-assets-warning')) && q('#sm-picker').hidden && !gets.some(p=>p.endsWith('/variants'))",
        )
        setval("#sm-summary", "灯灭了，潮声响起。")
        js("window.old=q('#shot-modal');q('#sm-save').click()")
        test(
            "只保存文字",
            "!old.isConnected && !!q('#shot-modal') && sent.filter(([p])=>p==='/api/shots/1').length===2",
        )
        updated = first()
        assert updated["summary"] == "灯灭了，潮声响起。"
        assert all(
            updated[k] == saved[k]
            for k in ("asset_ids", "variant_ids", "reference_requirements", "prompt")
        )
        click(edit)
        setval("#sm-summary", "潮" * 501)
        click("#sm-save")
        test(
            "超长摘要不截断或写入",
            "q('#sm-summary').value.length===501 && q('#sm-summary').getAttribute('aria-invalid')==='true' && sent.filter(([p])=>p==='/api/shots/1').length===2",
        )
        setval("#sm-summary", "潮" * 500)
        assert bc.api("/api/projects/1/episodes", token, "POST", {"title": "北海"})["id"] == 2
        # 模拟切集写回已完成而路由尚未替换旧视图的间隙。
        assert js(
            "(async()=>{const {store}=await import('/js/store.js');return store.selectEpisode(2,{waitForSave:true})})()"
        )
        click("#sm-save")
        test(
            "切集后拒绝旧弹窗提交并保留修改",
            "q('#sm-error').textContent.includes('已变化') && q('#sm-summary').value.length===500 && sent.filter(([p])=>p==='/api/shots/1').length===2",
            1,
        )
        assert first() == updated and not bc.api("/api/episodes/2/shots", token)
        click("#sm-cancel")
        js("window.offline=''")
        for i in range(43):
            bc.api(
                "/api/projects/1/assets", token, "POST", dict(name=f"道具 {i + 1:02d}", kind="prop")
            )
        bc.api(
            "/api/episodes/2/asset-presets",
            token,
            "POST",
            dict(name="雾港", asset_ids=[1, 3], variant_ids=[1]),
        )
        lib.route(c, "writing", 2)
        test("新集打开新镜", "!!q('#shot-new')")
        click("#shot-new")
        test(
            "跨集不混入旧稿",
            "!q('#sm-summary').value && !q('#shot-modal [data-draft-action=resume]') && q('#sm-context').textContent.includes('北海')",
        )
        test(
            "长清单首屏按页渲染",
            "qa('#sm-assets [data-pick-asset]').length===48 && visible(q('#sm-assets [data-prep-page=\"2\"]'))",
        )
        click("#sm-assets [data-pick-asset]")
        click('#sm-assets [data-prep-page="2"]')
        test(
            "跨页保留勾选",
            "qa('#sm-assets [data-pick-asset]').length===4 && qa('#sm-assets [data-unpick]').length===1",
        )
        click(".shot-asset-presets summary")
        test("加载新集搭配", "q('#sm-preset').options.length===2")
        setval("#sm-preset", "0")
        click("#sm-apply-preset")
        test(
            "搭配同时还原资产和形态",
            "qa('#sm-assets [data-unpick]').map(b=>b.dataset.unpick).join(',')==='1,3' && q('[data-pick-variant=\"1\"]')?.ariaPressed==='true'",
        )
        assert not bc.api("/api/episodes/2/shots", token)
        insert("#sm-preset-name", "🌫" * 61)
        click("#sm-save-preset")
        test(
            "搭配名超限不截断",
            "q('#sm-preset-name').value==='🌫'.repeat(61) && q('#sm-preset-name').ariaInvalid==='true' && !sent.some(([p])=>p.endsWith('asset-presets'))",
        )
        insert("#sm-preset-name", "🌫" * 60)
        click("#sm-save-preset")
        test(
            "搭配名按码点保存",
            "q('#sm-preset').options.length===3 && q('#sm-preset').textContent.includes('🌫'.repeat(60))",
        )
        insert("#sm-summary", "🌊" * 500)
        insert("#sm-prompt", "🏮" * 2001)
        click("#sm-save")
        test(
            "提示词超限原样保留并定位",
            "q('#sm-prompt').value==='🏮'.repeat(2001) && q('#sm-prompt').ariaInvalid==='true' && !sent.some(([p])=>p==='/api/episodes/2/shots')",
        )
        insert("#sm-prompt", "🏮" * 1995)
        insert("#sm-size", "🌓")
        click("#sm-merge-spec")
        test(
            "合并按码点支持完整两千字",
            "q('#sm-prompt-count').textContent==='2000 / 2000' && q('#sm-prompt').value==='🏮'.repeat(1995)+'；景别：🌓' && q('#sm-summary-count').textContent==='500 / 500'",
            1,
        )
        insert("#sm-size", "📷" * 40)
        insert("#sm-move", "🎬" * 40)
        insert("#sm-style", "🌌" * 60)
        click("#sm-reference-needs summary")
        insert('[data-reference-variant="1"]', "💡" * 30)
        js("window.old=q('#shot-modal');q('#sm-save').click()")
        test(
            "新镜头 Unicode 边界实际提交",
            "!old.isConnected && !!q('#shot-modal') && sent.filter(([p])=>p==='/api/episodes/2/shots').length===1",
        )
        [shot] = bc.api("/api/episodes/2/shots", token)
        assert shot["summary"] == "🌊" * 500 and shot["prompt"] == "🏮" * 1995 + "；景别：🌓"
        assert (
            shot["shot_size"] == "📷" * 40
            and shot["camera_move"] == "🎬" * 40
            and shot["style"] == "🌌" * 60
        )
        assert shot["reference_requirements"][0]["purpose"] == "💡" * 30
        print("通过 Unicode 边界实际回读")
        test(
            "没有浏览器错误或生成请求",
            "!window.__errs.length && !sent.some(([p])=>p.includes('jobs')||p.includes('asset-generations')||p.includes('extract'))",
        )
        print("全部非 GET 路径", js("sent.map(([p])=>p)"))


MUTATIONS = [
    (
        "js/views/writing-shot-editor.js",
        "store.currentEpisodeId !== shotCache.episodeId || !store.can('doc:write')",
        "!store.can('doc:write')",
        "切集后拒绝旧弹窗提交并保留修改",
    ),
    (
        "js/views/storyboard-editor.js",
        "prompt.dispatchEvent(new Event('input', { bubbles: true }));",
        "",
        "程序合并也能恢复草稿",
    ),
    (
        "js/views/storyboard-editor.js",
        "length > shotLimits.prompt",
        "false",
        "超长合并保留原文",
    ),
    (
        "js/views/storyboard-editor.js",
        "const length = [...value].length;",
        "const length = value.length;",
        "合并按码点支持完整两千字",
    ),
    (
        "js/views/storyboard-picker.js",
        "if (edit.pending.has(id)) return edit.pending.get(id);",
        "",
        "在途形态只读一次",
    ),
    (
        "js/views/writing-shot-editor.js",
        "if (referencesChanged(edit)) {",
        "if (false) {",
        "引用改动退出确认",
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
