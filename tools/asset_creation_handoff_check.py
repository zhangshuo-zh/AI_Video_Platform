"""隔离 Chrome 验证定妆板、角色质检、资产详情和生图配置的交接。无 Worker，禁止生成。"""

import argparse
import json
from contextlib import closing

import asset_creation_browser_check as studio
import production_browser_check as bc

RECORD = (
    studio.RECORD
    + """
window.handoffNotices = [];
addEventListener('app:toast', e => handoffNotices.push(e.detail.text));
"""
)


def check(frontend=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        pid = studio.seed(token, None)
        from repositories.content import assets
        from repositories.jobs import jobs

        # 再给角色 3 一张缺少用途的图片，确保全项目报告确实有第二个角色。
        files = bc.mc.TMP / "files"
        (files / "3").mkdir(exist_ok=True)
        (files / "3/other.png").write_bytes((files / "1/seed-0.png").read_bytes())
        assets.add_image(3, "3/other.png")
        report = bc.api(f"/api/projects/{pid}/assets/character-qa", token)
        assert {i["asset_id"] for i in report["items"]} == {3, 5}, report
        base = bc.api("/api/assets/5", token)
        index = base["ref_images"].index("5/front.png") + 1
        assert index != 1, "正面定妆照和首图必须分开，才能查出底图取错"
        js = c.eval
        bc.viewport(c, 1440, 900)

        def expect(label, condition):
            if not bc.wait_for(c, f"Boolean({condition})", timeout=7):
                raise AssertionError(
                    (
                        label,
                        js("""[location.hash, window.__errs, handoffNotices,
                    q('dialog[open]')?.innerText.slice(0,220),
                    q('#view-root')?.innerText.slice(0,430)]"""),
                    )
                )
            print("通过", label, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def group(fid):
            js(f"""(() => {{
                const el=q('[data-look-group]');
                el.value='{fid}';
                el.dispatchEvent(new Event('change',{{bubbles:true}}));
            }})()""")

        def dialog_sizes(label, cancel):
            for width, height in ((320, 568), (390, 844), (820, 1180), (1280, 685)):
                bc.viewport(c, width, height)
                expect(
                    f"{label} {width} 入口无遮挡并可退出",
                    f"""(() => {{
                    const dialog=q('dialog[open]'), back=q('[data-{cancel}-cancel]');
                    if (!dialog || !back || dialog.scrollWidth>dialog.clientWidth+1) return false;
                    const visibleCenter = (node) => {{
                      node.scrollIntoView({{block:'center',behavior:'instant'}});
                      const r=node.getBoundingClientRect();
                      return r.left>=0 && r.right<=innerWidth+1 &&
                        node.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
                    }};
                    return visibleCenter(dialog.querySelector('.gs-source img')) && visibleCenter(back);
                }})()""",
                )
            bc.viewport(c, 1440, 900)

        def clean():
            # 每次整页导航都会清空前页 JS 记录，先检查包括被保护层拦截的写入尝试。
            attempted = js("""writes.map(([path])=>path).filter(path =>
                path.includes('generation') || path.startsWith('/api/jobs'))""")
            assert not attempted, attempted
            assert not js("window.__errs.length"), js("window.__errs")

        def open_looks():
            bc.mc.go(c, bc.BASE + "/#assets/0")
            assert bc.wait_for(c, """visible(q('[data-studio="5"]'))""", timeout=12)
            click('[data-studio="5"]')
            assert bc.wait_for(
                c,
                """q('#as-target')?.value==='5'
                && visible(q('[data-look-plan]'))
                && q('[data-look-main] img')?.src.endsWith('/5/front.png')
                && !!q('[data-look-main] img')?.naturalWidth""",
                timeout=12,
            ), js("[location.hash,window.__errs,document.body.innerText.slice(-500)]")

        open_looks()
        c.cmd("Network.setBlockedURLs", urls=["*/js/views/asset-character-qa.js*"])
        click("[data-look-qa]")
        expect(
            "质检模块加载失败可在原位重试",
            """handoffNotices.some(m=>m.includes('质检面板加载失败'))
            && !q('#qa-summary') && !q('[data-look-qa]').hasAttribute('aria-busy')""",
        )
        c.cmd("Network.setBlockedURLs", urls=[])
        click("[data-look-qa]")
        expect(
            "项目中两名角色有问题，质检只列当前角色",
            """qa('[data-qa-open]').length===1
            && q('[data-qa-open]').dataset.qaOpen==='5'
            && q('#qa-summary').innerText.includes('仅列出当前角色')""",
        )
        click("#qa-close")
        expect(
            "关掉质检后解除背景锁定",
            "!q('#qa-summary') && !q('[data-look-qa]').closest('[inert]')",
        )
        click("[data-look-qa]")
        expect("重开质检仍定位角色 5", """!!q('[data-qa-open="5"]')""")
        click('[data-qa-open="5"]')
        expect(
            "从质检跳到本角色参考图",
            """location.hash==='#assets/0/a5'
            && visible(q('[data-ad-panel=refs]')) && !q('dialog[open]')""",
        )
        clean()

        open_looks()
        # 只替换详情重读的路径，数量、顺序和用途保持一致，不能靠单纯数图判断。
        (files / "5/replaced.png").write_bytes((files / "1/seed-0.png").read_bytes())
        js("""(async()=>{
            const {api}=await import('/js/api.js');
            const get=api.asset;
            api.asset=async(...args)=>{
                const row=await get(...args);
                row.ref_images=row.ref_images.map(p=>p==='5/front.png'?'5/replaced.png':p);
                row.image_purposes['5/replaced.png']=row.image_purposes['5/front.png'];
                delete row.image_purposes['5/front.png'];
                return row;
            };
        })()""")
        click("[data-look-plan]")
        expect(
            "参考图等量替换后阻止过期配置",
            """handoffNotices.some(m=>m.includes('参考图或形态已变化'))
            && !q('dialog[open]')""",
        )
        clean()

        open_looks()
        click('[data-look-slot="0"]')
        expect(
            "手动预览特写只改变看图位置",
            """!q('[data-look-main] img').src.endsWith('/5/front.png')
            && q('#as-img-variant').value==='0'""",
        )
        click("[data-look-plan]")
        expect(
            "基础多视角按登记用途选择正面图",
            f"""visible(q('dialog[open] [data-cc-cancel]'))
            && !q('[data-step-style]') && qa('[data-cc-purpose]').length===3
            && q('dialog[open]').innerText.includes('封面定妆 · 第 {index} 张')""",
        )
        expect(
            "基础组只预选缺少的两张",
            """qa('[data-cc-purpose]:checked').length===2 &&
            !q('[data-cc-purpose="面部特写"]').checked && q('dialog .gs-source img')?.naturalWidth>0""",
        )
        dialog_sizes("基础视角", "cc")
        click("[data-cc-cancel]")
        clean()

        open_looks()
        js("window.offline='/api/assets/5'")
        click("[data-look-plan]")
        expect("详情请求失败可重试", "visible(q('[data-ad-retry]'))")
        js("window.offline=null")
        click("[data-ad-retry]")
        expect("重试仍定位参考图分区", "visible(q('[data-complete-from-cover]'))")
        js(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))"
        )
        expect(
            "重试不会再次触发配置",
            "!q('dialog[open]') && visible(q('[data-ad-panel=refs]'))",
        )
        clean()

        open_looks()
        group(1)
        js(
            "window.offline='/api/assets/5/variants';window.dispatchEvent(new CustomEvent('app:refresh'))"
        )
        expect(
            "形态读取失败不回退到基础组",
            """visible(q('[data-look-retry]'))
            && !q('[data-look-plan],[data-look-use],[data-look-main]')""",
        )
        js("window.offline=null")
        click("[data-look-retry]")
        expect(
            "重试后恢复原形态",
            """q('[data-look-group]')?.value==='1'
            && !!q('[data-look-main] img')?.naturalWidth""",
        )
        js("""(async()=>{
            const {api}=await import('/js/api.js');
            api.assetVariants=async()=>[];
            window.dispatchEvent(new CustomEvent('app:refresh'));
        })()""")
        expect(
            "形态已移除需重新选择",
            """visible(q('[data-look-base]'))
            && !q('[data-look-plan],[data-look-use],[data-look-main]')""",
        )
        click("[data-look-base]")
        expect(
            "显式返回基础组",
            "q('[data-look-group]')?.value==='0' && visible(q('[data-look-main]'))",
        )
        clean()

        open_looks()
        group(1)
        click("[data-look-edit]")
        expect("形态编辑聚焦对应提示词", "document.activeElement.id==='as-vp-1'")
        js("""q('#as-vp-1').value='临时编辑';
              q('#as-vp-1').dispatchEvent(new Event('input',{bubbles:true}))""")
        click("[data-as-tab=looks]")
        click("[data-look-edit]")
        expect(
            "再次编辑不收起或清空草稿",
            """document.activeElement.id==='as-vp-1'
            && q('#as-vp-1').value==='临时编辑'""",
        )
        click("[data-as-tab=looks]")
        click("[data-look-plan]")
        expect(
            "有图形态打开临海行装补视角配置",
            """visible(q('dialog[open] [data-vv-cancel]'))
            && q('dialog[open]').innerText.includes('临海行装') && qa('[data-vv-key]').length>=3""",
        )
        expect(
            "服饰参考图可见且跳过已有特写",
            """q('dialog .gs-source img')?.naturalWidth>0 &&
          !q('[data-vv-key=closeup]').checked && qa('[data-vv-key]:checked').length===2 &&
          q('[data-vv-estimate]').textContent.includes('2')""",
        )
        click("[data-vv-key=closeup]")
        expect(
            "显式勾选重做会重算三项",
            """qa('[data-vv-key]:checked').length===3 &&
          q('[data-vv-estimate]').textContent.includes('3')""",
        )
        dialog_sizes("形态视角", "vv")
        click("[data-vv-cancel]")
        clean()

        open_looks()
        before = js("q('#as-img-variant').value")
        group(2)
        expect(
            "空形态不借用基础图预览",
            """!q('[data-look-main]')
            && q('[data-look-plan]')?.innerText.includes('配置形态生图')""",
        )
        assert before == js("q('#as-img-variant').value")
        click("[data-look-plan]")
        expect(
            "空形态打开月下礼服生图配置",
            """visible(q('dialog[open] [data-gv-cancel]'))
            && q('dialog[open]').innerText.includes('月下礼服') && !q('[data-vv-submit]')""",
        )
        click("[data-gv-cancel]")
        clean()

        revoke = """(async()=>{
            const {store}=await import('/js/store.js');
            store.permissions=store.permissions.filter(p=>p!=='job:submit');
        })()"""
        open_looks()
        js("window.stall='/api/assets/5'")
        click("[data-look-plan]")
        expect("详情交接等待重读", "typeof window.releaseBatch==='function'")
        js(revoke)
        js("window.stall=null;releaseBatch()")
        expect(
            "交接途中撤销权限不打开配置",
            """handoffNotices.some(m=>m.includes('当前无法打开配置'))
            && !q('dialog[open]')""",
        )
        clean()

        open_looks()
        js(revoke)
        js("q('[data-look-wall]').show()")
        expect(
            "撤销提交权限保留看图并隐藏生成入口",
            """visible(q('[data-look-main]'))
            && !q('[data-look-plan],[data-look-use]')""",
        )
        clean()
        assert jobs.get(4) and not jobs.get(5)
        print("通过 全程未尝试提交生成，隔离库仍只有 4 条种子作业")


MUTATIONS = {
    "gaps": (
        "js/views/asset-reference-actions.js",
        "!(fillGaps && exists)",
        "true",
        "基础组只预选缺少的两张",
    ),
    "qa": (
        "js/views/asset-character-qa.js",
        ".filter(item => !asset || item.asset_id === asset.id)",
        "",
        "项目中两名角色有问题，质检只列当前角色",
    ),
    "stale": (
        "js/views/asset-detail.js",
        "plan.source !== viewPlanSource(a, variant)",
        "false",
        "参考图等量替换后阻止过期配置",
    ),
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    mutation = parser.parse_args().mutation
    if not mutation:
        check()
    else:
        path, old, new, expected = MUTATIONS[mutation]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                check(copy)
            except AssertionError as exc:
                if (
                    not exc.args
                    or not isinstance(exc.args[0], tuple)
                    or exc.args[0][0] != expected
                ):
                    raise
                print("变异命中", expected)
            else:
                raise AssertionError("未拦截 " + expected)
