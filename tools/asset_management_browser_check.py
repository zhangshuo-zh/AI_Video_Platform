"""资产库与生成中心。隔离空库、固定原图、真实导入记录，不启动 Worker。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import desktop_workspace_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.reads=[]; window.broken=''; window.delaySources=false;
const original=window.fetch;
window.fetch=async(input,init={})=>{
 const u=new URL(input.url||input,location.href);
 reads.push(u.pathname+u.search);
 if (u.pathname.endsWith('/assets') && u.pathname.includes('/projects/')) {
   if (broken==='list') return new Response('{}',{status:503});
   if (window.stress) {
     const rows=await (await original(input,init)).json();
     const template=rows.find(a=>a.id===3);
     return Response.json(Array.from({length:201},(_,i)=>({...template,id:1000+i,name:'备选角色 '+i})));
   }
 }
 if (u.searchParams.has('source_project_id')) {
   if (delaySources){window.oldRead=init.signal;await new Promise(resolve=>window.releaseRead=resolve)}
   if(broken==='source')return new Response('{}',{status:503});
 }
 if (broken==='records' && u.pathname.endsWith('/asset-generations'))return new Response('{}',{status:503});
 return original(input,init);
};
"""
)


def seed(token, tide):
    import jobfiles
    from repositories.content import assets, variants
    from repositories.jobs import jobs

    def post(path, **fields):
        return bc.api(path, token, "POST", fields)["id"]

    pid = post("/api/projects", name="潮汐异动")
    eid = post(f"/api/projects/{pid}/episodes", title="风起听潮")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    art = bc.mc.TMP / "files" / str(1)
    art.mkdir(parents=True, exist_ok=True)

    def still(i):
        if tide:
            return tide / "CK2海岸六镜121104" / (desk.STILLS[i] + ".png")
        target = art / f"seed-{i}.png"
        if not target.exists():
            desk.ff(
                "-f",
                "lavfi",
                "-i",
                f"color=c={['teal', 'olive', 'blue', 'purple', 'pink', 'green'][i]}:s=368x208",
                "-frames:v",
                1,
                target,
            )
        return target

    def image(aid, i):
        dst = bc.mc.TMP / "files" / str(aid) / f"plate-{i}.png"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(still(i).read_bytes())
        return f"{aid}/plate-{i}.png"

    data = [
        ("prop", "潮汐盘", "青铜刻度，盘心微光", ["近景", "法器"], 2),
        ("scene", "落潮海岸", "低机位远景，潮水退去", ["外景", "黄昏"], 0),
        ("character", "守潮人", "常年守在海岸的引路人", ["待定"], None),
        ("scene", "潮阵初现", "浪花间升起一圈青色水纹", ["外景", "特效"], 5),
        ("character", "岑听澜", "风吹衣袖，回望远处的海面", ["主角", "蓝衣"], None),
    ]
    for i, (kind, name, summary, tags, n) in enumerate(data, 1):
        aid = post(
            f"/api/projects/{pid}/assets",
            kind=kind,
            name=name,
            scope="global" if i == 2 else "project",
            summary=summary,
            aliases=["小澜"] if i == 5 else [],
            tags=tags,
            consistency_prompt="海风，青色光晕" if i != 3 else "",
        )
        assert aid == i
        if n is not None:
            assets.add_image(aid, image(aid, n))
    form = variants.create(asset_id=aid, variant_type="outfit", name="临海行装")["id"]

    def make(a, idx, variant=None, adopt=True):
        j = jobs.create(
            {
                "project_id": pid,
                "episode_id": eid,
                "capability": "image",
                "kind": "image",
                "execution_mode": "local",
                "provider_code": "mock",
                "model_code": "海岸定妆",
                "prompt_snapshot": "海风 · 回眸",
                "input_refs": ["op:asset_image", f"asset:{a}"]
                + ([f"variant:{variant}"] if variant else []),
            }
        )
        jid = j["id"]
        _, outputs = jobfiles.ensure_dirs(jid)
        out = outputs / "frame.png"
        out.write_bytes(still(idx).read_bytes())
        assert jobs.claim_next("check", 60)["id"] == jid
        jobs.set_running(jid, "check")
        jobs.succeed(jid, "check", "", [jobfiles.relative(out)], 10)
        if adopt:
            bc.api(
                f"/api/assets/{a}/generated-images",
                token,
                "POST",
                {
                    "job_id": jid,
                    "artifact_index": 0,
                    "variant_id": variant,
                    "replace_purpose": "面部特写",
                },
            )

    make(aid, 3)
    make(aid, 1, form)
    make(aid, 4, adopt=False)
    post(
        f"/api/episodes/{eid}/shots", summary="岑听澜回眸", duration=5, asset_ids=[aid]
    )
    return pid


def exercise(frontend=None, shots=None, tide=None, before=False):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        pid = seed(token, tide)
        js = c.eval

        def test(name, expr, timeout=5):
            if not bc.wait_for(c, expr, timeout=timeout):
                raise AssertionError(
                    (
                        name,
                        js(
                            "[location.hash,window.__errs,innerWidth,q('#view-root').innerText.slice(0,340),q('dialog[open]')?.innerText.slice(0,230)]"
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(s):
            js("q(" + json.dumps(s) + ").click()")

        def snap(name):
            bc.capture(c, shots, ("改前" if before else "改后") + "-" + name, delay=160)

        def search(s):
            js(
                f"""q('#asset-search').focus();q('#asset-search').value={json.dumps(s)};q('#asset-search').dispatchEvent(new Event('input',{{bubbles:true}}))"""
            )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#assets/0")
        test(
            "隔离资产",
            "qa('.asset-card').length===5 && q('.asset-cover img')?.naturalWidth>0",
            10,
        )
        if not before:
            # 相对于卡片测量，保留 Chromium 的 1/64 CSS 像素精度，排除上浮动画的浮点误差。
            layout = """(()=>{const b=q('.cut-print [data-gap-asset]'),card=b.closest('.asset-card');
                const origin=card.getBoundingClientRect();
                return [...b.parentElement.children,card.querySelector('.asset-foot')].map(el=>{
                    const r=el.getBoundingClientRect();
                    return [r.x-origin.x,r.y-origin.y,r.width,r.height].map(n=>Math.round(64*n));
                });
            })()"""
            for width, height in [(1440, 900), (1024, 768)]:
                lib.size(c, width, height)
                c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
                js("q('.cut-print [data-gap-asset]').scrollIntoView({block:'center',behavior:'instant'})")
                initial = js(layout)
                assert len(initial) >= 3
                lib.hover(c, ".cut-print [data-gap-asset]")
                assert js(layout) == initial, ("缺图按钮位置稳定", height, initial, js(layout))
                c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
                assert js(layout) == initial, ("移开缺图按钮位置稳定", height, initial, js(layout))
                print("通过 缺图按钮位置稳定", height, flush=True)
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
            js("window.scrollTo(0,0)")
            metrics = js(lib.METRICS)
            print(w, metrics["mediaTop"], metrics["spill"], flush=True)
            if not before:
                assert not any(metrics[k] for k in ("over", "spill", "errors")), metrics
            snap(str(w))
        lib.size(c, 1440, 900)
        click("#cut-compare")
        test("对照两图", "qa('.cc-film img').filter(im=>im.naturalWidth).length===2")
        snap("对照")
        click(".cc [data-close]")
        test(
            "关闭还焦", "!q('dialog.cc') && document.activeElement===q('#cut-compare')"
        )
        click("[data-view-mode=list]")
        test("列表", "qa('.asset-row').length===5")
        snap("列表")
        for group, count in (("character", 2), ("scene", 2), ("prop", 1), ("", 5)):
            click(f'[data-kind="{group}"]')
            test(
                "分类" + group,
                f"""q('[data-kind="{group}"]').getAttribute('aria-pressed')==='true' && qa('.asset-row').length==={count}""",
            )
        count = js("reads.filter(s=>s.split('?')[0]==='/api/projects/1/assets').length")
        print("分类含首次读取", count)
        search("小澜 临海")
        if before:
            test("旧版多词漏检", "!q('.asset-row')")
            return

        assert count == 1, count
        test(
            "跨字段组合搜索",
            "qa('.asset-row').length===1 && !!q('.asset-row[data-open=\"5\"]') && document.activeElement===q('#asset-search')",
        )
        click('[data-library-tag="蓝衣"]')
        test(
            "标签精确筛选",
            "!!q('[data-remove-filter=tag]') && !!q('[data-remove-filter=keyword]')",
        )
        click("[data-remove-filter=keyword]")
        test(
            "移除一项保留标签",
            "!q('#asset-search').value && qa('.asset-row').length===1 && !!q('[data-remove-filter=tag]')",
        )
        click("[data-clear-inline]")
        search("小澜 临海")
        test("再次输入相同关键词", "qa('.asset-row').length===1")
        test("同一资产的多张参考可对照", "visible(q('#cut-compare'))")
        click("#cut-compare")
        test(
            "基础图和形态图不同",
            """qa('.cc-film img').length===2 && qa('.cc-film img').every(i=>i.naturalWidth) &&
          new Set(qa('.cc-film img').map(i=>i.src)).size===2 && q('.cc-hint').innerText.includes('临海行装')""",
        )
        js("window.prevPic=q('.cc-film img').src")
        click(".cc [data-swap]")
        test(
            "同一资产切图",
            "q('.cc-film img').src!==prevPic && q('.cc-film img').naturalWidth>0",
        )
        click(".cc [data-wipe]")
        js(
            "q('.cc-adjust input').value=32;q('.cc-adjust input').dispatchEvent(new Event('input'))"
        )
        test(
            "滑动分界", "q('.cc-film.wipe')?.style.getPropertyValue('--split')==='32%'"
        )
        snap("形态对照")
        click(".cc [data-close]")
        test("对照退出", "!q('dialog.cc')")
        test(
            "来源按需读取",
            "!reads.some(p=>p.includes('source_project_id')||p.includes('/asset-generations'))",
        )
        click('[data-gallery="5"]')
        test(
            "预览图册",
            "qa('.ig-strip button').length===2 && q('[data-picture] img')?.naturalWidth>0",
        )
        lib.key(c, "ArrowRight", 39)
        test("键盘换形态", "q('.ig-caption').innerText.includes('临海行装')")
        click(".image-gallery [data-compare]")
        test(
            "图册同用途对照",
            "qa('.image-gallery figure img').filter(e=>e.naturalWidth).length===2",
        )
        click(".image-gallery [data-asset-source]")
        test(
            "精确入库来源",
            """qa('[data-receipt]').length===2 && !!q('[data-receipt="1"]') &&
         q('[data-receipt="2"]').innerText.includes('临海行装') && !q('[data-receipt="3"]')""",
        )
        test(
            "未采纳作业仅列为相关记录",
            """qa('[data-records] [data-source-job]').length===3 && !!q('[data-records] [data-source-job="3"]')""",
        )
        snap("生成来源")
        for w, h in [(820, 1180), (390, 844), (320, 568)]:
            lib.size(c, w, h, "night")
            test(
                f"{w} 来源布局",
                """qa('dialog[open],.source-scroll,[data-source-job]').every(el=>el.scrollWidth<=el.clientWidth+1) && q('[data-source-close]').getBoundingClientRect().top>=0""",
            )
            if w == 390:
                snap("手机来源")
        lib.tap(c, '[data-receipt="2"]')
        test(
            "生成中心对应作业",
            "q('#gen-drawer-title')?.innerText==='作业 #2' && visible(q('[data-back-library]')) && !q('.asset-sources')",
            8,
        )
        snap("作业回跳")
        click("[data-back-library]")
        test(
            "返回筛选和焦点",
            """q('#asset-search')?.value==='小澜 临海' && qa('.asset-row').length===1 &&
             document.activeElement===q('[data-asset-source="5"]')""",
            8,
        )
        lib.size(c, 1440, 900)
        js("window.broken='source'")
        click('[data-asset-source="5"]')
        test(
            "来源失败独立展示",
            """visible(q('[data-read-source=receipts]')) && qa('[data-records] button').length===3""",
        )
        js("window.broken=''")
        click("[data-read-source=receipts]")
        test("来源重读", "qa('[data-receipt]').length===2")
        click("[data-source-close]")
        test("来源关闭", "!q('.asset-sources')")
        js("window.broken='records'")
        click('[data-asset-source="5"]')
        test(
            "记录失败不抹掉入库凭据",
            "visible(q('[data-read-source=records]')) && qa('[data-receipt]').length===2",
        )
        js("window.broken=''")
        click("[data-read-source=records]")
        test("记录重读", "qa('[data-records] button').length===3")
        click("[data-source-close]")
        test("返回列表", "!q('.asset-sources')")
        click("[data-clear-inline]")
        js("window.delaySources=true")
        click('[data-asset-source="5"]')
        test("慢读取开始", "typeof releaseRead==='function'")
        click("[data-source-close]")
        test("关闭中止来源读取", "oldRead.aborted && !q('.asset-sources')")
        js("window.delaySources=false")
        click('[data-asset-source="1"]')
        test(
            "外部或旧图不推测来源",
            """q('[data-receipts]').innerText.includes('无法确定') && q('[data-records]').innerText.includes('暂时没有')""",
        )
        js("releaseRead();new Promise(r=>setTimeout(r,120))")
        test(
            "迟到来源隔离",
            "!q('[data-receipt]') && q('#asset-sources-title').innerText==='潮汐盘'",
        )
        click("[data-source-close]")
        test("原图返回", "!q('.asset-sources')")
        click("#asset-batch-toggle")
        click('[data-select-asset="5"]')
        test(
            "引用保护",
            "q('#asset-batch-delete-btn').disabled && q('#asset-batch-selected-count').innerText.includes('1 项受保护')",
        )
        click('[data-select-asset="1"]')
        test(
            "混合保护",
            "!q('#asset-batch-delete-btn').disabled && q('#asset-batch-delete-btn').innerText.includes('(1)') && !q('#asset-pair').disabled",
        )
        snap("批量")
        click("#asset-pair")
        test(
            "仅对照所选",
            """qa('.cc-film figure').map(e=>e.dataset.id).join(',')==='5,1' && qa('.cc-film img').every(i=>i.naturalWidth)""",
        )
        click(".cc [data-close]")
        test("批选回焦", "!q('dialog.cc') && document.activeElement===q('#asset-pair')")
        click("#asset-checklist")
        test(
            "所选清单",
            "qa('.ac-checklist section').length===2 && q('.ac-checklist').innerText.includes('潮汐盘') && !q('.ac-checklist').innerText.includes('守潮人')",
        )
        assert js(
            """(async()=>{const t=await (await fetch(q('dialog [download]').href)).text();return t.includes('潮汐盘')&&t.includes('岑听澜')&&!t.includes('守潮人')})()"""
        )
        js("q('.ac-checklist').closest('dialog').close()")
        test("清单关闭", "!q('.ac-checklist') && !q('dialog[open]')")
        click("[data-kind=character]")
        test(
            "取消隐藏勾选",
            "qa('[data-select-asset]:checked').length===1 && q('#asset-batch-selected-count').innerText.startsWith('已选 1 项') && q('#asset-batch-delete-btn').disabled",
        )
        test("明确本次取消数量", "q('#asset-batch-selected-count').innerText.includes('已取消 1 项勾选')")
        snap("筛选反馈")
        click('[data-kind=""]')
        test("重现不复选", "qa('[data-select-asset]:checked').length===1")
        test("还原筛选移除旧通知", "!q('#asset-batch-selected-count').innerText.includes('已取消')")
        click('[data-select-asset="1"]')
        click("#asset-batch-delete-btn")
        test(
            "确认范围只有未保护资产",
            """visible(q('[data-d-cancel]')) && q('.ui-confirm').innerText.includes('潮汐盘') && !q('.ui-confirm').innerText.includes('岑听澜')""",
        )
        click("[data-d-cancel]")
        test(
            "取消和追溯零写入",
            "!calls.some(p=>p.includes('/assets')||p.startsWith('/api/jobs')) && !window.__errs.length",
        )
        click("#asset-batch-delete-btn")
        test("进入确认", "visible(q('[data-d-ok]'))")
        click("[data-d-ok]")
        test(
            "临时库删除回执",
            """qa('.asset-row').length===4 && !!q('.asset-row[data-open="5"]') && !q('.asset-row[data-open="1"]') &&
           calls.filter(p=>p.endsWith('/assets/batch-delete')).length===1""",
        )
        active = {a["id"] for a in bc.api(f"/api/projects/{pid}/assets", token)}
        assert active == {2, 3, 4, 5}, active
        click("#asset-batch-toggle")
        lib.route(c, "generate", 0)
        test("独立作业行", """!!q('#gen-rows [data-open="2"]')""")
        click('#gen-rows [data-open="2"]')
        test(
            "队列反查目标资产",
            """!!q('[data-target-asset="5"]') && !q('[data-back-library]')""",
        )
        click('[data-target-asset="5"]')
        test(
            "目标资产正确",
            "q('#ad-name')?.value==='岑听澜' && !window.__errs.length",
            10,
        )
        js("window.broken='list'")
        js("import('/js/router.js').then(m=>m.renderView('assets',{sub:0,param:null}))")
        test("列表失败保留重试", "visible(q('#asset-grid-box [data-retry]'))")
        js("window.broken='';window.stress=true")
        click("#asset-grid-box [data-retry]")
        test("独立重试长列表", "qa('.asset-row').length===201", 10)
        search("没有这个名字")
        test("重绘空结果", "!!q('#asset-grid-box [data-clear]')")
        click("#asset-grid-box [data-clear]")
        test(
            "空结果清除恢复",
            "qa('.asset-row').length===201 && !q('#asset-search').value",
        )
        click("#asset-batch-toggle")
        click("#asset-pick-missing")
        test(
            "超限阻止提交",
            "qa('[data-select-asset]:checked').length===201 && q('#asset-batch-delete-btn').disabled && q('#asset-batch-selected-count').innerText.includes('最多删除 200 项')",
        )
        click('[data-select-asset="1001"]')
        test(
            "恢复到允许范围",
            "qa('[data-select-asset]:checked').length===200 && !q('#asset-batch-delete-btn').disabled && calls.filter(p=>p.endsWith('/assets/batch-delete')).length===1 && !window.__errs.length",
        )
        test("未创建生成作业", "!calls.some(p=>p.startsWith('/api/jobs'))")


MUTATIONS = [
    (
        "css/cut-assets.css",
        ".asset-gap-list button{padding:6px 10px}",
        ".asset-gap-list button:not(:hover){padding:6px 10px}",
        "缺图按钮位置稳定",
    ),
    (
        "js/views/assets.js",
        "if (!terms.every(term => a.searchText.includes(term)))",
        "if (!a.searchText.includes(terms.join(' ')))",
        "跨字段组合搜索",
    ),
    (
        "js/cut-compare.js",
        "if (layer.dataset.index===String(index)) return;",
        "if (layer.dataset.id===String(asset.id)) return;",
        "同一资产切图",
    ),
    (
        "js/views/asset-sources.js",
        "if (!pic || !frameUrl(pic.path)",
        "if (item.variant_id || !pic || !frameUrl(pic.path)",
        "精确入库来源",
    ),
    (
        "js/views/assets.js",
        "retainVisible(selectedAssetIds, visiblePage.map(a => a.id));",
        "void visiblePage;",
        "取消隐藏勾选",
    ),
    ("js/views/assets.js", "before - selectedAssetIds.size;", "0;", "明确本次取消数量"),
]
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("screenshots", "tide", "before"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        path, old, new, label = MUTATIONS[args.case]
        with bc.mutated_frontend(path, old, new) as copy:
            try:
                exercise(copy)
            except AssertionError as failure:
                if not failure.args or failure.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("未拦截 " + label)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, args.screenshots, args.tide, bool(args.before))
