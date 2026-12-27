"""真实 Chromium + 临时库。分镜批量核对、增量写入和草稿交接，不启动 Worker。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc

FILE = "js/views/storyboard-batch.js"
SHOTS = "/api/episodes/1/shots"
RECORD = (
    desk.RECORD
    + r"""
window.edits=()=>sent.filter(([p])=>p.startsWith('/api/shots/')).map(([p,b])=>[p,JSON.parse(b)]);
window.layoutOK=()=>qa('#shot-plan .modal-box,#shot-plan .modal-body,#shot-plan li,#shot-plan button,#shot-batch-fields')
  .filter(visible).every(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().left>=-1 && el.getBoundingClientRect().right<=innerWidth+1);
"""
)


def seed(token):
    from db import get_conn

    def create(path, **data):
        return bc.api(path, token, "POST", data)["id"]

    assert create("/api/projects", name="海上来信") == 1
    assert create("/api/projects/1/episodes", title="潮钟初响") == 1
    assert create("/api/projects/1/assets", kind="prop", name="青铜灯") == 1
    create(
        SHOTS,
        summary="岑听澜提灯走上望潮台。",
        prompt="海雾笼罩，远景",
        shot_size="远景",
        camera_move="慢推",
        style="水墨",
        duration=4.5,
    )
    create(
        SHOTS,
        summary="潮钟轻颤，水滴落下。",
        prompt="特写，水滴落下",
        shot_size="特写",
        asset_ids=[1],
    )
    create(SHOTS, summary="纸船停在台阶下。", prompt="潮" * 1999, shot_size="近景")
    create(SHOTS, summary="一束光映亮她的侧脸。")
    create(SHOTS, summary="远处海面升起一盏灯。", prompt="🌅" * 1994, shot_size="近景")
    assert create("/api/projects/1/episodes", title="回航") == 2
    assert create("/api/episodes/2/shots", summary="海岸线逐渐消失。") == 6
    bc.api("/api/context", token, "PUT", {"project_id": 1, "episode_id": 1})
    # 仅存一条历史记录供最近作业跳转，不向任务队列发送请求。
    with get_conn() as db:
        db.execute("""INSERT INTO job (project_id,episode_id,shot_id,capability,kind,execution_mode,provider_code,model_code,status)
            VALUES (1,1,1,'video','video_local','local','mock','mock-1','failed')""")


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        from db import get_conn

        js = c.eval

        def jobs():
            with get_conn() as db:
                return [dict(row) for row in db.execute("SELECT * FROM job ORDER BY id")]

        def rows():
            return bc.api(SHOTS, token)

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,document.activeElement.id,
                  q('.modal:not([hidden])')?.innerText.slice(0,300),q('#shot-batch-report')?.textContent,edits().map(([p])=>p),
                  q('#shot-batch-bar')?.innerText.slice(0,90), q('#view-root')?.innerText.slice(0,300),window.oldBar?.isConnected]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def select_all():
            lib.wait(c, "visible(q('#shot-pick-all'))")
            js("if(!q('#shot-pick-all').checked)q('#shot-pick-all').click()")
            lib.wait(c, "qa('[data-pick-shot]:checked').length===5")

        def snap(name):
            bc.capture(c, shots, "批量-" + name, delay=180)

        def shot_page():
            c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
            lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
            lib.wait(c, "!!q('#shot-batch-style')")

        def refresh(action):
            js("window.oldBar=q('#shot-batch-bar');" + action)
            test("确认后刷新", "!oldBar.isConnected && !!q('#shot-batch-bar')")

        fixture = jobs()
        assert len(fixture) == 1
        bc.viewport(c, 1440, 900)
        shot_page()
        select_all()
        js("q('#shot-batch-bar').scrollIntoView({block:'center',behavior:'instant'})")
        snap("改前-选择" if old else "改后-选择")
        if old:
            return
        before = rows()
        click("#shot-batch-apply-style")
        test(
            "空风格定位",
            "document.activeElement===q('#shot-batch-style') && q('#shot-batch-style').getAttribute('aria-invalid')==='true' && !edits().length",
        )
        js("q('#shot-batch-style').value='长'.repeat(61);q('#shot-batch-apply-style').click()")
        test(
            "过长风格禁止写入",
            "q('#shot-batch-fields .field-issue')?.textContent.includes('60') && !edits().length",
        )
        js("""q('#shot-batch-style').value='电影写实';q('#shot-batch-style').dispatchEvent(new Event('input',{bubbles:true}));
            q('#shot-batch-asset').value='1';q('#shot-batch-asset').dispatchEvent(new Event('change',{bubbles:true}))""")
        click("#shot-batch-preview")
        test(
            "核对所选",
            "visible(q('#shot-plan')) && qa('[data-plan-id]').length===5 && q('[data-plan-id=\"1\"]').innerText.includes('水墨 → 电影写实') && q('[data-plan-id=\"2\"]').innerText.includes('已经绑定')",
        )
        test(
            "按码点统计超限",
            "q('[data-plan-filter=over]').textContent.includes('1') && q('[data-plan-filter=add]').textContent.includes('2') && q('[data-plan-id=\"3\"]').innerText.includes('超出 5 字') && !q('[data-plan-id=\"5\"] .sb-plan-alert')",
        )
        test(
            "新增取自已保存设定",
            "q('[data-plan-id=\"1\"] .sb-plan-add').textContent==='拟新增 · 运镜：慢推；风格：水墨' && !q('[data-plan-id=\"2\"] .sb-plan-add') && !edits().length",
        )
        snap("桌面-逐镜核对")
        for width, height, theme in [
            (2560, 1440, "day"),
            (1280, 720, "night"),
            (820, 1180, "night"),
            (390, 844, "day"),
            (320, 568, "day"),
            (844, 390, "night"),
        ]:
            lib.size(c, width, height, theme)
            test(f"{width} × {height} 核对无横溢", "layoutOK() && visible(q('[data-plan-close]'))")
            if width in (390, 820):
                snap(f"{width}-逐镜核对")
            if width == 390:
                lib.tap(c, "[data-plan-filter=over]")
                test(
                    "触屏定位超限镜头",
                    "qa('[data-plan-id]:not([hidden])').length===1 && visible(q('[data-plan-id=\"3\"]'))",
                )
                lib.tap(c, "[data-plan-filter=all]")
                lib.tap(c, '[data-plan-id="5"] summary')
                test(
                    "超长原文安全换行",
                    "visible(q('[data-plan-id=\"5\"] details[open]')) && layoutOK()",
                )
        lib.size(c, 390, 844)
        lib.tap(c, "[data-plan-close]")
        test("返回保留选择", "!q('#shot-plan') && qa('[data-pick-shot]:checked').length===5")
        if not js("visible(q('#shot-batch-preview'))"):
            lib.tap(c, "#shot-batch-bar .selection-toggle")
        test("手机批量工具栏", "visible(q('#shot-batch-preview')) && layoutOK()")
        lib.tap(c, "#shot-batch-preview")
        lib.tap(c, "[data-plan-filter=blank]")
        test(
            "触屏定位空提示词",
            "qa('[data-plan-id]:not([hidden])').length===1 && visible(q('[data-plan-id=\"4\"]'))",
        )
        lib.tap(c, '[data-plan-id="4"] [data-plan-action=edit]')
        test(
            "返回单镜编辑",
            "q('#sm-summary')?.value==='一束光映亮她的侧脸。' && !q('#shot-plan') && !edits().length",
        )
        lib.key(c, "Escape", 27)
        lib.wait(c, "!visible(q('#sm-summary'))")
        lib.size(c, 1440, 900)
        test("核对不写库", "!edits().length && !window.__errs.length")
        click("#shot-batch-media")
        test(
            "视频匹配提示整集范围",
            "visible(q('#bm-body')) && q('#bm-body').innerText.includes('本集全部 5 镜')",
        )
        click("#bm-close")
        assert rows() == before

        js(
            "window.hold='/api/shots/1';window.oldBar=q('#shot-batch-bar');q('#shot-batch-merge-spec').click()"
        )
        test(
            "经典直接应用并锁定",
            "!!window.resumeWrite && q('#shot-batch-merge-spec').getAttribute('aria-busy')==='true' && q('[data-shot-list]').inert && !visible(q('.ui-confirm'))",
        )
        js(
            "q('#shot-batch-merge-spec').click();q('#shot-batch-apply-style').click();hold='';resumeWrite()"
        )
        lib.wait(c, "!oldBar.isConnected && !!q('#shot-batch-bar')")
        test(
            "逐镜跳过与失败保留",
            "edits().length===2 && qa('[data-pick-shot]:checked').length===1 && q('[data-pick-shot=\"3\"]').checked && q('#shot-batch-report')?.textContent.includes('超出 5 字')",
        )
        body1 = {
            "expected_revision": before[0]["revision"],
            "prompt": "海雾笼罩，远景；运镜：慢推；风格：水墨",
        }
        body5 = {"expected_revision": before[4]["revision"], "prompt": "🌅" * 1994 + "；景别：近景"}
        assert js("edits()") == [["/api/shots/1", body1], ["/api/shots/5", body5]]
        after = rows()
        for i in (0, 4):
            assert after[i]["prompt"] == (body1 if not i else body5)["prompt"]
            for key in (
                "summary",
                "style",
                "asset_ids",
                "camera_move",
                "shot_size",
                "negative_prompt",
                "reference_requirements",
                "duration",
            ):
                assert after[i][key] == before[i][key], key
        assert before[1:4] == after[1:4]
        print("通过 仅写差异字段，2000 字完整保存且保留超限原文")
        click('#shot-batch-report [data-fix-shot="3"]')
        test(
            "报告直达超长原文",
            "visible(q('#sm-summary')) && q('#sm-summary').value==='纸船停在台阶下。' && edits().length===2",
        )
        lib.key(c, "Escape", 27)
        lib.wait(c, "!visible(q('#sm-summary'))")
        click("#shot-batch-clear")
        select_all()
        js("window.sent=[];q('#shot-batch-asset').value='1';")
        js(
            "import('/js/store.js').then(m=>{m.store.pilots.desktop_preparation=true;window.store=m.store})"
        )
        click("#shot-batch-add-asset")
        test(
            "试点逐镜确认",
            "visible(q('[data-shot-plan]')) && qa('[data-shot-plan] li').length===5 && q('[data-shot-plan]').innerText.includes('跳过 · 已经绑定') && !edits().length",
        )
        js("q('[data-d-cancel]').click();q('#shot-batch-add-asset').click()")
        test(
            "取消后可立即重开",
            "visible(q('[data-shot-plan]')) && qa('[data-shot-plan] li').length===5 && !edits().length",
        )
        click("[data-d-cancel]")
        test("取消保留勾选", "qa('[data-pick-shot]:checked').length===5 && !edits().length")
        click("#shot-batch-add-asset")
        lib.wait(c, "visible(q('[data-shot-plan]'))")
        js("""q('[data-pick-shot="5"]').click(); q('[data-d-ok]').click()""")
        test(
            "确认期间选择变化禁止写入",
            "qa('[data-pick-shot]:checked').length===4 && !edits().length && !visible(q('[data-shot-plan]'))",
        )
        select_all()
        click("#shot-batch-add-asset")
        lib.wait(c, "visible(q('[data-shot-plan]'))")
        bc.api(
            "/api/shots/3",
            token,
            "PATCH",
            {"expected_revision": after[2]["revision"], "style": "已在别处更新"},
        )
        refresh("q('[data-d-ok]').click()")
        test(
            "只留下冲突镜头",
            "edits().length===4 && qa('[data-pick-shot]:checked').length===1 && q('[data-pick-shot=\"3\"]').checked && q('#shot-batch-asset').value==='1' && q('#shot-batch-report')?.textContent.includes('第 3 镜')",
        )
        snap("试点-版本冲突")
        click("#shot-batch-add-asset")
        test(
            "仅重试冲突项",
            "visible(q('[data-shot-plan]')) && qa('[data-shot-plan] li').length===1 && q('[data-shot-plan]').innerText.includes('第 3 镜')",
        )
        refresh("q('[data-d-ok]').click()")
        test(
            "重读后再确认",
            "!qa('[data-pick-shot]:checked').length && edits().length===5 && edits().at(-1)[0]==='/api/shots/3'",
        )
        test(
            "追加绑定只清除资产选择",
            "q('#shot-batch-style').value==='电影写实' && !q('#shot-batch-asset').value",
        )
        final = rows()
        assert [s["asset_ids"] for s in final] == [[1]] * 5
        assert final[2]["style"] == "已在别处更新"
        assert final[1] == before[1]
        js("window.store.pilots.desktop_preparation=false")
        # 只给第 2 镜写入。合成 503 后必须保留风格和勾选，且不能自动再投。
        select_all()
        js("""q('#prep-query').value='#2';
            q('#prep-query').dispatchEvent(new Event('input',{bubbles:true}))""")
        test(
            "筛选后批量条只计仍可见的勾选",
            """q('#prep-results').textContent.includes('已取消 4 镜')
            && q('#shot-batch-count').innerText==='已选 1 镜'
            && qa('[data-pick-shot]:checked').length===1 && q('[data-pick-shot="2"]').checked""",
        )
        click("#shot-batch-preview")
        test(
            "筛选后核对清单排除隐藏镜头",
            """qa('#shot-plan [data-plan-id]').length===1 && visible(q('[data-plan-id="2"]'))""",
        )
        click("[data-plan-close]")
        js("""sent=[];offline='/api/shots/2';q('#shot-batch-style').value='🌅'.repeat(60);
            q('#shot-batch-style').dispatchEvent(new Event('input',{bubbles:true}));
            q('#shot-batch-asset').value='1';q('#shot-batch-asset').dispatchEvent(new Event('change',{bubbles:true}))""")
        refresh("q('#shot-batch-apply-style').click()")
        test(
            "网络失败原样保留批次",
            """edits().length===1 && q('#shot-batch-style').value==='🌅'.repeat(60)
            && q('#shot-batch-asset').value==='1' && q('[data-pick-shot="2"]').checked && visible(q('#shot-batch-report'))""",
        )
        assert rows() == final
        # 故意停住提交之后的 GET。旧列表仍在，不能再次点旧镜头、改选或调序。
        js("""offline='';hold='/api/episodes/1/shots';window.resumeWrite=null;
            window.oldBar=q('#shot-batch-bar');q('#shot-batch-apply-style').click()""")
        lib.wait(c, "!!window.resumeWrite")
        test(
            "回读完成前保持锁定",
            """oldBar.isConnected && q('#shot-batch-apply-style').disabled
            && q('#shot-pick-all').disabled && q('#shot-filter').disabled && q('[data-shot-list]').inert
            && edits().length===2""",
        )
        js("q('#shot-batch-apply-style').click();hold='';resumeWrite()")
        lib.wait(c, "!oldBar.isConnected && !!q('#shot-batch-bar')")
        manual = ["/api/shots/2", {"style": "🌅" * 60, "expected_revision": final[1]["revision"]}]
        assert js("edits()") == [manual, manual]
        assert rows()[1]["style"] == "🌅" * 60
        final = rows()
        print("通过 60 码点风格手动重试，未重复操作")
        test(
            "设置风格只清除风格输入",
            """!qa('[data-pick-shot]:checked').length && !q('#shot-batch-style').value
            && q('#shot-batch-asset').value==='1'""",
        )
        click("[data-query-clear]")
        test("清除筛选不会重新勾选", """visible(q('[data-pick-shot="4"]')) && !qa('[data-pick-shot]:checked').length""")
        # 第 4 镜没有已保存的景别、运镜或风格。合并时应跳过，不消耗另外两项的草稿。
        click('[data-pick-shot="4"]')
        js("""q('#shot-batch-style').value='海风';
            q('#shot-batch-style').dispatchEvent(new Event('input',{bubbles:true}))""")
        refresh("q('#shot-batch-merge-spec').click()")
        test(
            "并入提示词保留风格和资产",
            """edits().length===2 && !qa('[data-pick-shot]:checked').length
            && q('#shot-batch-style').value==='海风' && q('#shot-batch-asset').value==='1'""",
        )
        click('[data-pick-shot="4"]')
        for episode, sid in [(2, 6), (1, 4)]:
            click(f'#shot-episodes [data-pick="{episode}"]')
            lib.wait(c, f"""!!q('[data-pick-shot="{sid}"]')""")
            test(
                f"切到第 {episode} 集不带入批量输入或勾选",
                """!qa('[data-pick-shot]:checked').length && !q('#shot-batch-style').value
                && !q('#shot-batch-asset').value && edits().length===2""",
            )
        select_all()
        click("#shot-batch-preview")
        click('[data-plan-id="1"] [data-plan-action=job]')
        test(
            "最近作业定位",
            "visible(q('#gen-drawer')) && q('#gen-drawer')?.innerText.includes('#1')",
        )
        click("#gen-drawer-close")
        shot_page()
        select_all()
        click("#shot-batch-preview")
        click('[data-plan-id="4"] [data-plan-action=gen]')
        test(
            "空提示词交接画面描述",
            "visible(q('#jm-prompt')) && q('#jm-prompt').value==='一束光映亮她的侧脸。' && q('#jm-link').textContent.includes('镜 ID 4')",
        )
        test(
            "无脚本异常或生成请求",
            "!window.__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs'))",
        )
        assert rows() == final and jobs() == fixture
        print("通过 作业与镜头完整回读，未提交生成")


MUTATIONS = [
    ("if (length > 2000)", "if (length > 1999)", "按码点统计超限"),
    (
        "mergeShotSpecsToPrompt(current, shot)",
        "mergeShotSpecsToPrompt(current, {...shot, style: shot.style && style || shot.style})",
        "新增取自已保存设定",
    ),
    ("retry.forEach(id => selected.add(id))", "selected.clear()", "逐镜跳过与失败保留"),
    ("await refresh();", "refresh();", "回读完成前保持锁定"),
    (
        "if (preparation() && !await batchPreview(kind, plan, bar, button)) return;",
        "if (preparation()) { busy=true; const ok=await batchPreview(kind, plan, bar, button); busy=false; if (!ok) return; }",
        "取消后可立即重开",
    ),
    (
        "delete saved[kind];",
        "delete saved.style; delete saved.asset;",
        "追加绑定只清除资产选择",
    ),
    ("delete saved[kind];", "delete saved.asset;", "设置风格只清除风格输入"),
    (
        "if (kind === 'style' || kind === 'asset') delete saved[kind];",
        "if (kind === 'prompt') delete saved.style; else delete saved[kind];",
        "并入提示词保留风格和资产",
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
        src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(FILE, src, bad) as front:
            try:
                exercise(front)
            except AssertionError as err:
                if not err.args or not isinstance(err.args[0], tuple) or err.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots)
