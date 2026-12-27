"""真实 Chromium 验证镜头工作台的资产、形态和参考用途。临时库与服务，不启动 Worker 或生成模型。"""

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
import overlay_layout_browser_check as overlay
import production_browser_check as bc
import storyboard_editor_browser_check as source


def seed(token):
    source.seed(token)
    from repositories.content import assets, variants

    for i, (repo, key) in enumerate(
        [(assets, 1), (variants, 1), (variants, 2), (assets, 2), (assets, 3)]
    ):
        ref = f"shots/1/frame-{i}.png"
        image = bc.mc.TMP / "files" / ref
        image.parent.mkdir(parents=True, exist_ok=True)
        art = Path("deliverables/岑听澜") / (
            [
                "01-正面母版",
                "03-右侧面",
                "B3-换装",
                "CK2海岸六镜121104/" + cinema.STILLS[0],
                "A4-听潮瓶",
            ][i]
            + ".png"
        )
        if art.is_file():
            shutil.copyfile(art, image)
        else:
            cinema.ff("-f", "lavfi", "-i", "color=c=teal:s=320x176", "-frames:v", 1, image)
        if i == 0:
            repo.replace_image_slot(key, ref, "侧脸")
        elif i == 1:
            repo.replace_image_slot(key, ref, "侧脸", None)
        else:
            repo.add_image(key, ref)


def exercise(frontend=None, old=False, shots=None):
    recorder = overlay.PROBE.replace(bc.FORM_RECORDER, desk.RECORD, 1)
    with bc.isolated_browser(recorder, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,q('#sw-refs-modal')?.innerText.slice(0,215),q('#swr-error')?.textContent]"""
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

        def snap(name):
            bc.capture(c, shots, ("引用-改前-" if old else "引用-改后-") + str(name), delay=180)

        bc.viewport(c, 1440, 900)
        c.cmd("Page.navigate", url=bc.BASE + "/#shot/0/a1")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('#sw-edit-refs')")
        js("gets.length=0")
        click("#sw-edit-refs")
        test("打开资产与形态", "!!q('[data-swr-variant]') && !q('#swr-save').disabled")
        print("首次打开形态请求数", js("gets.filter(p=>p.endsWith('/variants')).length"))
        if not old:
            test("未重复读取空形态", "gets.filter(p=>p.endsWith('/variants')).length===1", 1)
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (820, 1180, "night"),
            (640, 360, "day"),
            (390, 844, "day"),
            (320, 568, "night"),
        ]:
            lib.size(c, w, h, theme)
            snap(w)
            stats = js(
                """[document.documentElement.scrollWidth-innerWidth,...qa('#sw-refs-modal .modal-box,#swr-variants,#swr-assets').map(el=>el.scrollWidth-el.clientWidth),...['top','bottom'].map(s=>q('#swr-save').getBoundingClientRect()[s])]"""
            )
            print(w, stats)
            if not old:
                assert max(stats[:-2]) <= 1 and stats[-2] >= 0 and stats[-1] <= h + 1, stats
            if old:
                continue
            test(
                f"{w} 保存区无遮挡",
                """(()=>{const b=q('#swr-save'),r=b.getBoundingClientRect();return b.contains(document.elementFromPoint(r.x+6,r.y+7))})()""",
            )
            if w <= 760:
                lib.tap(c, '[data-swr-pane="picked"]')
                test(
                    f"{w} 触控切换已选",
                    """visible(q('[data-swr-variant="1"]')) && !visible(q('#swr-q'))""",
                )
                snap(f"{w}-形态")
                lib.tap(c, '[data-swr-pane="catalog"]')
        if old:
            return
        test("只按需读取本集用途", "!gets.includes('/api/episodes/1/shots')")
        lib.size(c, 390, 844)
        setval("#swr-q", "远行斗篷")
        test(
            "形态名反查资产",
            """qa('[data-swr-asset]').length===1 && !!q('[data-swr-asset="1"]')""",
            1,
        )
        setval("#swr-q", "阿澜")
        test("角色别名搜索", """qa('[data-swr-asset]').length===1 && !!q('[data-swr-asset="1"]')""")
        setval("#swr-q", "#4")
        test("编号搜索", """qa('[data-swr-asset]').length===1 && !!q('[data-swr-asset="4"]')""")
        setval("#swr-q", "")
        lib.tap(c, "[data-swr-kind=prop]")
        test(
            "分类保留已有引用",
            "qa('[data-swr-asset]').length===3 && qa('[data-swr-unpick]').length===3",
        )
        lib.tap(c, "[data-swr-kind=all]")
        lib.tap(c, '[data-swr-view="1"]')
        test(
            "形态图直达预览",
            """q('dialog.image-gallery [role=status]')?.textContent.includes('守潮礼服') && q('dialog.image-gallery [data-picture] img')?.naturalWidth>0""",
        )
        test(
            "编辑弹窗内图库可触控",
            """(()=>{const el=q('dialog.image-gallery [data-compare]'),r=el.getBoundingClientRect();
             return !el.closest('[inert]') && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))})()""",
            2,
        )
        snap("390-图库")
        lib.tap(c, "dialog.image-gallery [data-compare]")
        test(
            "双图对照不改勾选",
            """qa('dialog.image-gallery [data-picture] img').length===2 && qa('[data-swr-variant][aria-pressed=true]').length===1 && qa('[data-swr-unpick]').length===3""",
        )
        snap("390-对照")
        lib.tap(c, "dialog.image-gallery [data-dismiss]")
        test("图册关闭留在原编辑", "!q('dialog.image-gallery') && !q('#sw-refs-modal').hidden")
        lib.tap(c, "[data-swr-pane=picked]")
        lib.tap(c, '[data-swr-variant="2"]')
        js("offline='/api/episodes/1/shots'")
        lib.tap(c, "[data-swr-pane=needs]")
        test(
            "用途断网保留已选",
            "!!q('[data-swr-reload-needs]') && !q('[data-swr-need]') && qa('[data-swr-variant][aria-pressed=true]').length===2",
        )
        js("offline=''")
        lib.tap(c, "[data-swr-reload-needs]")
        test(
            "用途重试还原",
            """q('[data-swr-form="1"]')?.value==='侧脸' && qa('[data-swr-need]').length===5""",
        )
        snap("390-用途")
        use = '[data-swr-form="2"]'
        js(
            """window.entry=q('[data-swr-form="2"]');entry.focus();entry.scrollIntoView({block:'center',behavior:'instant'});frame()"""
        )
        js("area(318,61)")
        print(
            "可见区 61–379，面板、输入与保存范围",
            js(
                """[q('#swr-needs'),entry,q('#swr-save')].map(el=>[el.getBoundingClientRect().top,el.getBoundingClientRect().bottom])"""
            ),
        )
        test(
            "软键盘平移时用途与保存可见",
            """within(entry,q('#swr-needs')) && hit(entry) && within(q('#swr-save')) && hit(q('#swr-save'))""",
            1,
        )
        js("entry.blur();area(0,0)")
        setval(use, "反" * 31)
        lib.tap(c, "[data-swr-pane=picked]")
        click("#swr-save")
        test(
            "用途超长定位",
            """document.activeElement.matches('[data-swr-form="2"][aria-invalid=true]') && !sent.some(([p])=>p==='/api/shots/1')""",
            1,
        )
        setval(use, "背影\n侧脸")
        click("#swr-cancel")
        test("引用退出确认", "visible(q('[data-d-cancel]')) && !q('#sw-refs-modal').hidden", 1)
        click("[data-d-cancel]")
        test("拒绝放弃保留填写", r"""q('[data-swr-form="2"]').value==='背影\n侧脸'""")
        lib.size(c, 1440, 900)
        snap("1440-用途")
        click("[data-swr-mode=forms]")
        js("""q('#swr-variants [data-swr-view="1"]').focus()""")
        click('#swr-variants [data-swr-view="1"]')
        test("已选预览保留原图入口", "!!q('dialog.image-gallery [data-original][href]')")
        click("dialog.image-gallery [data-compare]")
        test(
            "基础图与形态图都可解码",
            "qa('dialog.image-gallery [data-picture] img').filter(i=>i.naturalWidth>0).length===2",
        )
        snap("1440-对照")
        lib.key(c, "ArrowRight", 39)
        test(
            "键盘切换图库内容",
            "q('dialog.image-gallery [role=status]').textContent.includes('远行斗篷')",
        )
        lib.key(c, "Escape", 27)
        test(
            "Esc 只关闭图库，焦点回到看图按钮",
            """!q('dialog.image-gallery') && !q('#sw-refs-modal').hidden &&
             document.activeElement.matches('#swr-variants [data-swr-view="1"]')""",
        )
        js(
            "sent.length=0;window.old=q('#sw-refs-modal'); q('#swr-save').click(); q('#swr-save').click()"
        )
        test(
            "保存连点只写一次",
            "!old.isConnected && !!q('#sw-refs-modal') && sent.filter(([p])=>p==='/api/shots/1').length===1",
        )

        def first():
            return bc.api("/api/episodes/1/shots", token)[0]

        saved = first()
        assert sorted(saved["variant_ids"]) == [1, 2] and sorted(saved["asset_ids"]) == [1, 2, 3]
        assert [(r["variant_id"], r["purpose"]) for r in saved["reference_requirements"]] == [
            (1, "侧脸"),
            (2, "背影"),
            (2, "侧脸"),
        ]
        print("通过 真实接口回读已选资产、形态与用途")
        js("offline='/api/projects/1/assets';sent.length=0")
        click("#sw-edit-refs")
        test(
            "清单读取失败阻止误清空",
            "visible(q('[data-swr-reload]')) && q('#swr-save').disabled && !q('[data-swr-asset]')",
        )
        js("offline='/api/assets/1/variants'")
        click("[data-swr-reload]")
        test(
            "清单重试形态失败仍保留",
            """!!q('[data-swr-retry="1"]') && qa('[data-swr-variant][aria-pressed=true]').length===2""",
        )
        snap("1440-重试")
        js("offline='';gets.length=0;hold='/api/assets/1/variants'")
        click('[data-swr-retry="1"]')
        test("形态在途锁定保存", "!!window.resumeWrite && q('#swr-save').disabled")
        click('[data-swr-asset="1"]')
        click('[data-swr-asset="1"]')
        test("形态在途只读一次", "gets.filter(p=>p===hold).length===1", 1)
        js("hold='';resumeWrite()")
        test(
            "重试后不复活已移除形态",
            "qa('[data-swr-variant]').length===2 && !qa('[data-swr-variant][aria-pressed=true]').length && !q('#swr-save').disabled",
            2,
        )
        click("#swr-cancel")
        test("清空形态需确认", "visible(q('[data-d-ok]'))")
        click("[data-d-ok]")
        test(
            "放弃改动无写入", "q('#sw-refs-modal').hidden && !sent.some(([p])=>p==='/api/shots/1')"
        )
        click("#sw-edit-refs")
        test(
            "重新打开保留两形态",
            "qa('[data-swr-variant][aria-pressed=true]').length===2 && !q('#swr-save').disabled",
        )
        click("[data-swr-mode=needs]")
        test("读回基础图和两条形态用途", """qa('[data-swr-need]').length===5""")
        click("[data-swr-mode=forms]")
        click("[data-swr-mode=needs]")
        test("同编辑不重复读取用途", "gets.filter(p=>p==='/api/episodes/1/shots').length===1")
        click('[data-swr-asset="4"]')
        test("额外资产就绪", "qa('[data-swr-unpick]').length===4 && !q('#swr-save').disabled")
        js("window.old=q('#sw-refs-modal'); q('#swr-save').click()")
        test(
            "未改用途只提交资产",
            """!old.isConnected && !!q('#sw-refs-modal') && Object.keys(JSON.parse(sent.find(([p])=>p==='/api/shots/1')[1])).sort().join(',')==='asset_ids,expected_revision'""",
            3,
        )
        assert first()["reference_requirements"] == saved["reference_requirements"]
        click("#sw-edit-refs")
        test("核对分镜旧版本", "!!q('[data-swr-variant]') && !q('#swr-save').disabled")
        bc.api(
            "/api/shots/1",
            token,
            "PATCH",
            dict(expected_revision=first()["revision"], summary="其它页面已修改"),
        )
        click("[data-swr-mode=needs]")
        test(
            "旧版分镜禁止覆盖用途",
            "!q('[data-swr-need]') && q('#swr-needs').textContent.includes('分镜版本已变化')",
            2,
        )
        click("#swr-cancel")
        # 仅在浏览器收到的单次旧数据里模拟两个缺失项，真实数据库和保存端保持不变。
        js("""(async()=>{
            const {api}=await import('/js/api.js');
            const read=api.shotWorkbench;
            api.shotWorkbench=async(...args)=>{
              const payload=await read(...args);
              api.shotWorkbench=read;
              payload.refs.missing_assets.push(88888);payload.refs.missing_variants.push(99999);
              return payload;
            };
            sent.length=0;window.dispatchEvent(new CustomEvent('app:refresh'));
          })()""")
        test(
            "工作台提醒核对失效引用",
            "q('.swr-summary')?.textContent.includes('88888') && q('.swr-summary')?.textContent.includes('99999')",
        )
        click("#sw-edit-refs")
        test(
            "缺失项不静默删除",
            """!!q('[data-swr-unpick="88888"]') && !!q('[data-swr-variant="99999"]') && !q('#swr-save').disabled""",
            2,
        )
        js("window.old=q('#sw-refs-modal'); q('#swr-save').click()")
        test(
            "未编辑不重写失效引用",
            """!old.isConnected && !!q('#sw-edit-refs') && !sent.some(([p])=>p==='/api/shots/1')""",
            3,
        )
        js("""(async()=>{
            const {store}=await import('/js/store.js');
            const permissions=store.permissions;
            try{
              store.permissions=permissions.filter(p=>p!=='asset:read');
              gets.length=0;q('#sw-edit-refs').click();
              window.readBlocked=q('#sw-refs-modal').hidden && !gets.includes('/api/projects/1/assets');
            }finally{store.permissions=permissions}
          })()""")
        test("权限撤回禁止载入清单", "window.readBlocked")
        lib.size(c, 390, 844)
        if not js("visible(q('.swi-box'))"):
            lib.tap(c, ".swi-toggle")
        lib.tap(c, "[data-open-refs]")
        test("手机本镜配置直达引用", """visible(q('#swr-q')) && visible(q('#swr-save'))""")
        lib.tap(c, "#swr-cancel")
        test("关闭引用回到本镜配置", "q('#sw-refs-modal').hidden && visible(q('.swi-box'))")
        lib.tap(c, '[data-sw-focus="assets"]')
        test("本镜图册定位资产档案", """visible(q('.swr-summary [data-asset="1"]'))""")
        lib.tap(c, '.swr-summary [data-asset="1"]')
        test(
            "打开目标资产详情",
            "location.hash==='#assets/0/a1' && document.body.innerText.includes('岑听澜')",
        )
        test(
            "无生成提交或页面错误",
            "!sent.some(([p])=>p.startsWith('/api/jobs')||p.includes('asset-generations')) && !window.__errs.length",
        )


MODULE = "js/views/workbench-references.js"
MUTATIONS = [
    (
        MODULE,
        'id="swr-needs" class="ui-panel-body"',
        'id="swr-needs"',
        "软键盘平移时用途与保存可见",
    ),
    (MODULE, "if (a.library_forms?.length === 0)", "if (false)", "未重复读取空形态"),
    ("js/util.js", ", dialog.image-gallery[open]", "", "编辑弹窗内图库可触控"),
    (MODULE, "...list.map(v => v.name)", "", "形态名反查资产"),
    (MODULE, "if (dirty(edit) && !await", "if (false && !await", "引用退出确认"),
    (MODULE, "edit.pending.has(id) || edit.rows.has(id)", "edit.rows.has(id)", "形态在途只读一次"),
    (MODULE, "if (needsChanged(edit)) {", "if (edit.originalNeeds) {", "未改用途只提交资产"),
    (MODULE, "...(shot.refs.missing_variants || [])", "", "缺失项不静默删除"),
    (
        MODULE,
        "!source || source.revision !== shot.setting.revision",
        "!source",
        "旧版分镜禁止覆盖用途",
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
