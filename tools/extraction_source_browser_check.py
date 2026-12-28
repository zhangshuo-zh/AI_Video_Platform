"""用离线 JSON 验证抽取弹窗、历史批次、跨集原文和返回定位。经典与试点各自隔离。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc


def seed_history(token):
    import services

    desk.seed(token)
    second = bc.api("/api/projects/1/episodes", token, "POST", {"title": "夜航"})
    assert second["id"] == 2
    # 项目默认只列最近 30 批。第 2 批由文稿精确打开，第 33 批属于另一集的剧本。
    for batch in range(8, 34):
        script = batch == 33
        quote = "灯塔亮起，船长将缆绳系紧。" if script else f"雾港 {batch} 号灯塔"
        name = "夜航灯塔" if script else f"码头 {batch}"
        doc = services.create_document(
            1,
            2 if script else 1,
            "script" if script else "novel",
            name,
            "雾港 🌊\n" + quote,
            "验收",
        )
        raw = {"scenes": [{"name": name, "description": "离线测试", "evidence": quote}]}
        run = bc.api(
            "/api/projects/1/extract/import",
            token,
            "POST",
            {
                "doc_id": doc["row"]["id"],
                "base_version": doc["version"],
                "raw": json.dumps(raw, ensure_ascii=False),
            },
        )
        assert run["id"] == batch == run["doc_id"]
    latest = bc.api("/api/projects/1/extract/runs", token)
    assert (
        len(latest) == 30
        and latest[0]["id"] == 33
        and not any(r["id"] == 2 for r in latest)
    )


def exercise(pilot):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)),
        FASTVIDEO_AUTO_START_WORKER="0",
    )
    with bc.isolated_browser(desk.RECORD) as (c, token), closing(c.s):
        seed_history(token)
        js = c.eval

        def check(name, condition):
            result = bc.wait_for(c, f"Boolean({condition})", timeout=8)
            if result is not True:
                raise AssertionError(
                    (
                        name,
                        result,
                        js("""[location.hash,window.__errs,innerWidth,
                  q('#view-root')?.innerText.slice(0,300),q('#ex-modal:not([hidden])')?.innerText.slice(0,160),
                  q('#doc-text')?.value.slice(0,52),q('#xc-run')?.value,document.activeElement.id]"""),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            assert bc.P.click(c, selector) == "clicked", selector

        def activate(selector):
            # 验证关键按钮的点击点，防止窄屏被工具栏或模态背景盖住。
            x, y, hit = js(f"""(()=>{{
              const el=q({json.dumps(selector)});
              el.scrollIntoView({{block:'center',behavior:'instant'}});
              const b=el.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
              return [x,y,el.contains(document.elementFromPoint(x,y))];
            }})()""")
            assert hit, (selector, x, y)
            for event in ["mousePressed", "mouseReleased"]:
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type=event,
                    x=x,
                    y=y,
                    button="left",
                    clickCount=1,
                )

        def set_value(selector, value, event):
            js(f"""(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(value))};
              s.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()""")

        def enter(batch, phrase, total):
            check(
                f"创作中心选定原稿 #{batch}",
                f"""
              visible(q('#doc-extract')) && q('#doc-text')?.value.includes({json.dumps(phrase)})""",
            )
            check("普通进入无提取返回键", "!q('.prep-back')")
            # 连续切稿会填满浏览器的资源记录。只核对本次打开弹窗后的请求，
            # 防止重复进入同一文稿时，历史查询和旧的候选明细让断言误通过。
            js("performance.clearResourceTimings(); window.gets=[]")
            click("#doc-extract")
            check(
                "仅续用当前文稿离线抽取",
                f"""visible(q('#ex-resume')) &&
              gets.includes('/api/projects/1/extract/runs') &&
              performance.getEntriesByType('resource').some(
                r=>r.name===location.origin+'/api/projects/1/extract/runs?doc_id={batch}')""",
            )
            click("#ex-resume")
            check(
                "指定历史批次可校对",
                f"""visible(q('#ex-check-batch')) &&
              gets.includes('/api/extract/runs/{batch}/items')""",
            )
            check(
                "弹窗操作区无横向溢出",
                """['#ex-actions','#ex-body'].every(s=>
              q(s).scrollWidth<=q(s).clientWidth+1)""",
            )
            js("window.gets=[]")
            activate("#ex-check-batch")
            check(
                f"批次及候选准确 #{batch}",
                f"""location.hash==='#assets/2' &&
              !visible(q('#ex-modal')) && q('#xc-run')?.value==='{batch}' && qa('[data-item]').length==={total}
              && q('#as-items')?.innerText.includes({json.dumps(phrase)})""",
            )
            check(
                "只读取本批明细",
                f"""gets.filter(p=>p.endsWith('/items')).join(',')==='/api/extract/runs/{batch}/items'""",
            )
            if batch == 2:
                check(
                    "首屏 30 批以外补取该批",
                    """gets.includes('/api/extract/runs/2') && q('#xc-run').options.length===31""",
                )
            check("新批次不带旧筛选", """q('[data-search]')?.value===''""")

        def proof(batch, kind, phrase, quote):
            click(f'[data-filter="{kind}"]')
            set_value("[data-search]", phrase, "input")
            check(
                "定位候选",
                """qa('[data-item]').length===1 && visible(q('[data-proof-for]'))""",
            )
            item = js("q('[data-item]').dataset.item")
            click("[data-proof-for]")
            check("原文证据", """qa('[data-proof-link=source]').some(visible)""")
            js("qa('[data-proof-link=source]').find(visible).click()")
            sub, episode = (1, 2) if batch == 33 else (0, 1)
            check(
                "原文对应",
                f"""q('#doc-text')?.value.includes({json.dumps(quote)})
              && location.hash==='#writing/{sub}/a{batch}' && q('#cur-episode').innerText==='第 {episode} 集'""",
            )
            assert bc.api("/api/context", token)["episode_id"] == episode
            check(
                "仅试点显示阅读工具",
                f"""!!q('[data-read-mode]')==={json.dumps(pilot)} &&
              !!q('[data-read-diff]')==={json.dumps(pilot)} && !!q('.prep-page')==={json.dumps(pilot)}""",
            )
            check(
                "精确定位 Unicode 引文与回跳入口",
                f"""visible(q('.prep-back')) &&
              q('#doc-text').value.slice(q('#doc-text').selectionStart,q('#doc-text').selectionEnd)==={json.dumps(quote)}
              && document.documentElement.scrollWidth<=document.documentElement.clientWidth+1""",
            )
            activate(".prep-back")
            check(
                "返回原候选与筛选",
                f"""q('#xc-run')?.value==='{batch}' && q('[data-search]')?.value==={json.dumps(phrase)}
              && q('[data-filter="{kind}"]')?.getAttribute('aria-pressed')==='true'
              && qa('[data-item]').length===1 && !!document.activeElement.closest('#as-item-{item}')""",
            )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#writing/0/a2")
        enter(2, "渡口", 1)
        proof(2, "scene", "渡口", "渡口，暮色渐沉。")
        for width, height, theme, batch, kind, word, quote in [
            (
                390,
                844,
                "night",
                7,
                "character",
                "陆舟",
                "摆渡人陆舟收起长篙，手背上的旧疤在灯下泛白。",
            ),
            (820, 1180, "day", 2, "scene", "渡口", "渡口，暮色渐沉。"),
            (
                320,
                568,
                "day",
                7,
                "prop",
                "潮汐盘",
                "潮汐盘的铜针逆转，越过第三道刻痕。",
            ),
        ]:
            lib.size(c, width, height, theme)
            js(f"""(async()=>{{const {{gotoEntry}}=await import('/js/goto.js');
              return gotoEntry({{module:'writing',sub:0,param:{batch}}})}})()""")
            enter(batch, word, 1 if batch == 2 else 12)
            proof(batch, kind, word, quote)

        for batch, kind, phrase, quote in [
            (33, "scene", "夜航灯塔", "灯塔亮起，船长将缆绳系紧。"),
            (7, "character", "陆舟", "摆渡人陆舟收起长篙，手背上的旧疤在灯下泛白。"),
        ]:
            set_value("#xc-run", batch, "change")
            check(
                "选择跨集文稿",
                f"""!q('.xc-desk')?.inert && q('#as-items')?.innerText.includes({json.dumps(phrase)})""",
            )
            proof(batch, kind, phrase, quote)

        # 在用户查看证据期间，原始文档可能已在另一处被保存。禁止沿用旧偏移。
        click("[data-proof-for]")
        check("重新打开原文证据", """qa('[data-proof-link=source]').some(visible)""")
        path = "/api/documents/7/content"
        copy = bc.api(path, token)
        bc.api(
            path,
            token,
            "PUT",
            {
                "content": "另处修订\n" + copy["content"],
                "expected_version": copy["version"],
            },
        )
        js("qa('[data-proof-link=source]').find(visible).click()")
        check(
            "读取新版本",
            """q('#doc-text')?.value.startsWith('另处修订') && visible(q('.prep-back'))""",
        )
        check(
            "正文变化时提示重新核对",
            """(q('[data-read-status]') || q('#toast-host'))?.innerText.includes('正文已变化')""",
        )
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        assert js("q('#doc-text').selectionStart===q('#doc-text').selectionEnd")
        assert not js("window.__errs"), js("window.__errs")
        assert not js(
            "sent.some(([p])=>p.startsWith('/api/jobs')||p.endsWith('/extract/runs')||p.includes('asset-generations'))"
        )
        print("试点" if pilot else "经典", "往返完成，未发起生成")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=["classic", "pilot"])
    args = parser.parse_args()
    if args.layout:
        exercise(args.layout == "pilot")
    else:
        for layout in ["classic", "pilot"]:
            subprocess.run(
                [sys.executable, "-u", __file__, "--layout", layout], check=True
            )
