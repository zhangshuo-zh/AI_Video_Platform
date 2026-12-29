"""剧本改编工作区回归。在临时库使用离线提取结果，不调用模型。"""

import argparse
import json
import os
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
    quote = "岑听澜提着青铜灯，沿着石阶走上望潮台。"
    body = (
        f"""一、雾港

    {quote}山下是整座沉睡的渔村，屋檐上积了一夜的水，偶尔落下一滴，敲在盛雨的陶缸里。

    月亮将沉未沉，悬在灰蓝的海面上。她把手掌贴上潮钟，指尖传来一阵细小的震动。

    “阿澜，你听。”

    她转过身。阶梯上什么人也没有，只有一张折成小船的信纸，逆着风，从海里漂到了她脚边。

    纸上只有一行字。

    “天亮之前，别让灯灭了。”

    她认得那笔迹。最后一捺总要往回收一点，像离岸的船舍不得松开最后一根缆绳。那是她的父亲，七年前和一整船水手一起消失在这片海上。

第二节 逆流

    岸边的浪头忽然静止。🌊

    青铜灯亮了一瞬。"""
        + "\n\n    晨雾渐渐稀薄，远处的灯塔在曙光里露出轮廓。" * 23
        + "\n\n## 回声\n\n    她听见了第二声钟响。"
    )
    novel = body
    body = f"""1-1  望潮台  ·  黎明  外

△ {quote}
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
    doc = services.create_document(
        pid,
        1,
        "script",
        "守潮人 · 潮钟初响",
        body,
        "验收",
        summary="守潮人在灯塔收到了一封迟到七年的信。",
    )
    for i, name in enumerate(
        [
            "雾港 · 序章",
            "第二章 · 来客",
            "第三章 · 渡口",
            "第四章 · 空船",
            "第五章 · 风灯",
            "第六章 · 北海",
            "第七章 · 逆潮之夜",
            "第八章 · 孤岛",
            "第九章 · 暗涌",
        ],
        1,
    ):
        services.create_document(pid, i, "script", name, "正文 · " + name, "验收")
    services.create_document(pid, None, "script", "海上来信 · 故事总纲", "全书提纲", "验收")
    services.create_document(pid, 1, "novel", "第一章 · 守潮人", novel, "验收")
    return bc.api(
        "/api/projects/1/extract/import",
        token,
        "POST",
        dict(
            doc_id=doc["row"]["id"],
            base_version=doc["version"],
            raw=json.dumps(
                {
                    "characters": [{"name": "岑听澜", "role": "守潮人", "evidence": quote}],
                    "shots": [
                        {
                            "index": 1,
                            "summary": "守潮人提灯登上望潮台",
                            "scene": "望潮台",
                            "evidence": quote,
                            "duration_hint": 4,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
        ),
    )


def mobile(frontend=None):
    """同一项目的小说和剧本都在试点布局里用真触控事件开合目录。"""
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "1"
    fold = '.lib-fold[aria-controls="doc-directory"]'
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval
        for tab, doc in [(0, 12), (1, 1)]:
            lib.size(c, 390, 844)
            bc.mc.go(c, f"{bc.BASE}/#writing/{tab}/a{doc}")
            loaded = f"visible(q('.prep-page #doc-text[data-focus-key=\"{doc}\"]')) && q('#doc-text').value.includes('逆流')"
            lib.wait(c, loaded)
            assert js("!!q('.prep-page.sp-view')") == bool(tab)
            js("document.fonts.ready.then(()=>true)")
            for w, h in [(390, 844), (320, 568), (375, 667), (820, 1180), (821, 1050), (920, 940)]:
                lib.size(c, w, h)
                js("window.scrollTo(0,0)")
                shown = js("""(()=>{const r=q('#doc-text').getBoundingClientRect();
                    return Math.max(0, Math.min(r.bottom,innerHeight)-Math.max(r.top,0))})()""")
                assert shown >= min(340, h / 4) and not js("visible(q('#doc-directory'))"), (
                    "窄屏正文首屏可读", tab, w, shown,
                )
                assert js(f"""visible(q('{fold}')) && q('{fold}').getAttribute('aria-expanded')==='false'
                    && document.documentElement.scrollWidth<=innerWidth && visible(q('#doc-save'))""") is True
                print("通过 试点首屏", tab, w, round(shown), flush=True)
            lib.size(c, 390, 844)
            expanded = f"visible(q('#doc-directory')) && q('{fold}').getAttribute('aria-expanded')==='true'"
            js(f"""window.offline='/api/documents/{doc}/content';
                   window.dispatchEvent(new CustomEvent('app:refresh'))""")
            lib.wait(c, expanded + " && !q('#doc-text') && q('#doc-work-wrap').innerText.includes('这份正文')")
            js("""window.offline='';window.dispatchEvent(new CustomEvent('app:refresh'))""")
            lib.wait(c, loaded + " && !visible(q('#doc-directory'))")
            js("import('/js/store.js').then(({store})=>store.selectEpisode(11))")
            lib.wait(c, expanded + " && visible(q('[data-create-here]')) && !q('#doc-text')")
            lib.tap(c, f'[data-doc="{doc}"] .doc-tree-title')
            lib.wait(c, loaded + " && !visible(q('#doc-directory'))")
            print("通过 空集、读取失败时目录展开，重读和点选正文后收起", flush=True)
            if tab:
                lib.size(c, 320, 568)
                lib.tap(c, fold)
                lib.tap(c, '[data-doc="11"] .doc-tree-title')
                lib.wait(c, "q('#doc-text')?.dataset.focusKey==='11' && !visible(q('#doc-directory'))")
                assert js("visible(q('.card-head .chip.blue')) && !visible(q('.wr-path > .chip.plain'))") is True
                js("window.scrollTo(0,0);q('#doc-editor-title').textContent='海边'.repeat(40)")
                assert js("""q('#doc-text').getBoundingClientRect().top<=innerHeight-48 &&
                    q('#doc-editor-title').scrollHeight<=q('#doc-editor-title').clientHeight &&
                    document.documentElement.scrollWidth<=innerWidth""") is True, "共用稿长标题须保留正文开头"
                lib.tap(c, fold)
                lib.tap(c, f'[data-doc="{doc}"] .doc-tree-title')
                lib.wait(c, loaded)
                lib.size(c, 390, 844)
                print("通过 共用稿标记与 80 字长标题", flush=True)
            lib.tap(c, "#doc-ref-toggle")
            lib.wait(c, f"visible(q('#ref-drawer-panel')) && !visible(q('{fold}'))")
            lib.tap(c, "#ref-drawer-close")
            lib.tap(c, "[data-read-mode]")
            lib.wait(c, f"!!q('#doc-split.prep-writing') && !visible(q('{fold}'))")
            lib.tap(c, "[data-read-mode]")
            lib.wait(c, f"visible(q('{fold}'))")
            if tab:
                lib.type_text(c, "#doc-text", "未保存内容")
            js("""window.area=q('#doc-text'); window.savedText=area.value;
                  area.setSelectionRange(2,5); area.scrollTop=60; window.savedTop=area.scrollTop""")
            lib.tap(c, fold)
            lib.wait(c, f"visible(q('#doc-directory')) && q('{fold}').getAttribute('aria-expanded')==='true'")
            assert js("""(()=>{const tree=q('#doc-directory'), active=tree.querySelector('.doc-tree-row.on');
                const r=active.getBoundingClientRect(), box=tree.getBoundingClientRect();
                return r.top>=box.top && r.bottom<=box.bottom && active.contains(
                  document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))})()""") is True
            lib.tap(c, fold)
            lib.wait(c, "!visible(q('#doc-directory'))")
            lib.size(c, 921, 940)
            assert js(f"visible(q('#doc-directory')) && !visible(q('{fold}'))") is True
            lib.size(c, 390, 844)
            assert js("""!visible(q('#doc-directory')) && area===q('#doc-text') && savedText===area.value
                && area.selectionStart===2 && area.selectionEnd===5 && area.scrollTop===savedTop""") is True
            assert not js("window.__errs")
        assert js("area.value.includes('未保存内容') && q('#doc-dirty').textContent==='未保存'") is True
        print("通过 试点目录开合、专注、对照和跨断点保持正文与选区", flush=True)


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        run = seed(token)
        from db import get_conn

        # 载入测试拆解时服务端登记一份已完成的本地结果。整轮不得新增、替换或修改这条记录。
        def job_snapshot():
            with get_conn() as db:
                return [dict(row) for row in db.execute("SELECT * FROM job ORDER BY id")]

        fixture = job_snapshot()
        assert len(fixture) == 1 and fixture[0]["id"] == run["job_id"]
        assert fixture[0]["status"] == "succeeded" and "extract-import" in str(fixture[0])
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,q('#view-root').innerText.slice(345,710),q('dialog[open], .modal:not([hidden])')?.innerText.slice(0,120)]"""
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

        c.cmd("Page.navigate", url=bc.BASE + "/#writing/1/a1")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        test(
            "剧本",
            "q('#doc-text')?.value.includes('逆流') && q('#doc-matched-count')?.textContent!=='…'",
            12,
        )
        assert run["id"] == 1
        if not old:
            lib.check_directory_actions(c)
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
            snap(w)
            print(
                w,
                js(
                    """(()=>{const a=q('#doc-text'),r=a.getBoundingClientRect();return [Math.round(r.top),Math.round(Math.min(innerHeight,r.bottom)-r.top),document.documentElement.scrollWidth-innerWidth,window.__errs]})()"""
                ),
                flush=True,
            )
            if not old:
                test(
                    f"{w} 可见无溢出",
                    """document.documentElement.scrollWidth<=innerWidth &&
                    q('#doc-text').getBoundingClientRect().top<innerHeight-140 &&
                    ['#doc-ai','#doc-hist','#doc-save','#doc-extract','#doc-ref-toggle'].every(s=>visible(q(s)) &&
                      q(s).getBoundingClientRect().right<=innerWidth)""",
                )
        if old:
            return

        js("""window.area=q('#doc-text');window.original=area.value;
        window.selection=()=>area.value.slice(area.selectionStart,area.selectionEnd);
        window.changeEpisode=async id=>(await import('/js/store.js')).store.selectEpisode(id)""")
        click("[data-np-notes]")
        test("窄屏场次索引", "visible(q('[data-sp-select]')) && qa('[data-sp-scene]').length===6")
        click('[data-sp-scene="2"]')
        test(
            "跨表情定位",
            "!visible(q('#np-notes')) && area.value.slice(area.selectionStart).startsWith('第三场') && area.scrollTop>0",
        )
        click("[data-np-notes]")
        click("[data-sp-select]")
        test(
            "选段保留场间空行",
            """selection()===original.slice(original.indexOf('第三场'),original.indexOf('场景 04')).trimEnd() &&
            q('#doc-dirty').textContent==='与盘上一致'""",
        )
        click("[data-sp-read]")
        test(
            "阅读无横溢",
            "visible(q('#sp-paper')) && !visible(area) && q('#sp-paper').scrollWidth<=q('#sp-paper').clientWidth && document.documentElement.scrollWidth<=innerWidth",
        )
        click("[data-sp-read]")
        test(
            "阅读后保留选区",
            "q('#doc-text')===area && selection().startsWith('第三场') && selection().endsWith('？')",
        )
        lib.size(c, 1440, 900, "day")
        if not js("visible(q('#np-notes'))"):
            click("[data-np-notes]")
        js("area.setSelectionRange(0,0);area.scrollTop=0;window.scrollTo(0,0)")
        click("[data-sp-read]")
        snap("排版阅读")
        test(
            "动作台词分层",
            """qa('#sp-paper h3').length===6 && qa('#sp-paper strong').length===5 &&
            q('#sp-paper strong').textContent==='岑听澜（轻声）：' && q('#sp-paper').scrollHeight>q('#sp-paper').clientHeight &&
            q('#sp-paper').clientHeight>=390 && visible(q('[data-sp-scene]'))""",
        )

        js("qa('#sp-paper p').find(p=>p.textContent.includes('逆流')).click()")
        test(
            "点按回原行",
            "selection()==='岑听澜：逆流？难道他还在等我？' && document.activeElement===area && area.value===original",
        )
        click("[data-np-find]")
        setval("[data-np-term]", "青铜灯", "input")
        click('[data-np-hit="-1"]')
        test(
            "反向查找更新场次",
            """selection()==='青铜灯' && q('[data-sp-scene="2"]').hasAttribute('aria-current')""",
        )
        click("[data-np-close]")
        click("#doc-ref-toggle")
        test(
            "小说原文并读",
            "visible(q('#ref-drawer-body')) && q('#ref-drawer-body').value.includes('笔迹') && selection()==='青铜灯'",
        )
        for w, h in [(1440, 900), (820, 1180), (390, 844)]:
            lib.size(c, w, h, "night" if w == 820 else "day")
            test(
                f"{w} 原文与剧本布局",
                """document.documentElement.scrollWidth<=innerWidth && !visible(q('#np-notes')) &&
             (innerWidth>=768 ? q('#ref-drawer-panel').getBoundingClientRect().left>=area.getBoundingClientRect().right &&
              area.clientWidth>300 : q('#ref-drawer-panel').getBoundingClientRect().bottom<=area.getBoundingClientRect().top)""",
            )
            js("q('#ref-drawer-body').scrollTop=0;area.scrollTop=0;window.scrollTo(0,0)")
            if w == 820:
                js("""(()=>{const ref=q('#ref-drawer-body'),pos=ref.value.indexOf('青铜灯');
                  ref.focus({preventScroll:true});ref.setSelectionRange(pos,pos+3);
                  ref.dispatchEvent(new Event('select'))})()""")
                test(
                    "平板插入按钮无需翻页",
                    """(()=>{const b=q('[data-use-excerpt]'),r=b.getBoundingClientRect();
                  return visible(b) && r.top>0 && r.bottom<=innerHeight && b.contains(document.elementFromPoint(
                      r.left+r.width/2, r.top+r.height/2)) && area.value===original})()""",
                )
                print(
                    "平板选段后按钮上下沿",
                    js(
                        "['top','bottom'].map(k=>q('[data-use-excerpt]').getBoundingClientRect()[k])"
                    ),
                )
            if w != 390:
                snap("双稿" + str(w))
        click("#ref-drawer-close")
        lib.size(c, 1440, 900, "day")
        test("对照收起后宽屏恢复资料", "visible(q('#np-notes'))")
        test(
            "同版分镜与资产入口",
            "visible(q('[data-script-shots]')) && visible(q('[data-np-batch]'))",
        )
        click("[data-script-shots]")
        test(
            "直达分镜候选",
            "visible(q('.ex-shot-chk')) && q('#ex-body').innerText.includes('守潮人提灯登上望潮台')",
        )
        # 资产匹配预览是只读 POST，需在关闭前等到真实响应，防止与 90 ms 防抖偶然错开。
        test(
            "核对本批只读匹配",
            """sent.some(([p])=>p==='/api/extract/runs/1/shot-matches') &&
             visible(q('#ex-import-shots')) && !q('#ex-import-shots').disabled""",
        )
        click("#ex-close")
        click("[data-np-batch]")
        test(
            "直达资产批次",
            "location.hash==='#assets/2' && q('#xc-run')?.value==='1' && visible(q('[data-proof-for]'))",
        )
        click("[data-proof-for]")
        js("qa('[data-proof-link=source]').find(visible).click()")
        test(
            "从资产证据回到原句",
            """location.hash.startsWith('#writing/1') && q('#doc-text')?.value.slice(q('#doc-text').selectionStart,q('#doc-text').selectionEnd)==='岑听澜提着青铜灯，沿着石阶走上望潮台。'""",
        )
        setval("[data-manuscript-search]", "逆潮", "input")
        test(
            "按标题找稿",
            """qa('[data-doc]').filter(visible).length===1 && visible(q('[data-doc="8"]'))""",
        )
        click('[data-doc="8"]')
        test(
            "从目录切集",
            "q('#doc-text')?.value.includes('逆潮之夜') && q('#cur-episode').innerText==='第 7 集'",
        )
        js("changeEpisode(2)")
        test(
            "顶栏选集与剧本同步",
            "q('#doc-editor-title')?.dataset.docEp==='2' && q('#doc-text')?.value.includes('来客')",
        )
        js("changeEpisode(11)")
        test("空集不借稿", """!q('#doc-text') && visible(q('.empty [data-tree-ep-add="11"]'))""")
        click('[data-doc="1"]')
        test(
            "返回第一集",
            "q('#doc-text')?.value===original && q('#cur-episode').innerText==='第 1 集'",
        )
        js("""window.area=q('#doc-text');window.draft=original.replace('逆流','回流').replace('第二声','第三声');
          area.value=draft;area.dispatchEvent(new Event('input',{bubbles:true}));""")
        test(
            "改稿隐藏旧批",
            "q('#doc-dirty').textContent==='未保存' && q('[data-script-shots]').hidden && q('[data-np-batch]').hidden",
        )
        click("[data-sp-read]")
        click("#doc-hist")
        click('[data-nv-tab="draft"]')
        test(
            "标注改动所在场",
            "q('[data-sp-change]')?.innerText.includes('第三场') && q('.nv-side:last-child mark')?.textContent==='回'",
        )
        snap("版本对比")
        lib.size(c, 320, 568, "day")
        test(
            "窄屏场次差异列表",
            """visible(q('[data-sp-changes]')) && q('[data-sp-changes]').options.length===2 &&
          q('.nv-view').scrollWidth<=q('.nv-view').clientWidth && q('[data-sp-changes]').options[1].textContent.includes('尾声')""",
        )
        setval("[data-sp-changes]", 1)
        test(
            "按场查看改动",
            "q('[data-sp-change]').innerText.includes('尾声') && q('[data-nv-next]').disabled",
        )
        snap("版本对比手机")
        click("[data-nv-prev]")
        test("回上处同步列表", "q('[data-sp-changes]').value==='0'")
        lib.size(c, 1440, 900, "day")
        click("[data-nv-next]")
        test(
            "第二处定位到尾声",
            "q('[data-sp-change]')?.innerText.includes('尾声') && q('.nv-side:last-child mark').textContent==='三'",
        )
        click("[data-nv-locate]")
        test(
            "从阅读回编辑定位差异",
            "visible(area) && selection()==='三' && area.value===draft && q('#doc-dirty').textContent==='未保存'",
        )
        click("#doc-save")
        test(
            "保存不复用上版候选",
            "!q('#doc-save').disabled && q('#doc-dirty').textContent==='与盘上一致' && q('[data-script-shots]').hidden",
        )
        click("#doc-hist")
        test(
            "历史补丁无虚构场次",
            "visible(q('.nv-side mark')) && !q('[data-sp-change]') && !q('[data-nv-locate]')",
        )
        click("[data-nv-close]")
        setval(
            "#doc-text",
            "旁白：第一场雨落下了。\n1. 外景 海边\n△ <img src=x>🌊\n1. 外景 海边\n小满：好。",
            "input",
        )
        test("重名场头区分", "qa('[data-sp-scene]').length===2")
        click('[data-sp-scene="1"]')
        click("[data-sp-select]")
        test("重名选对场", "selection()==='1. 外景 海边\\n小满：好。'")
        click("[data-sp-read]")
        test(
            "文本不得解析为标签",
            "!q('#sp-paper img') && q('#sp-paper').textContent.includes('<img src=x>')",
        )
        click("[data-sp-read]")
        setval("#doc-text", "这里没有明确场次。", "input")
        test("自由格式不猜场次", "!q('[data-sp-scene]') && q('[data-sp-select]').disabled")
        print("非 GET 路径", js("sent.map(([p])=>p)"))
        assert job_snapshot() == fixture
        with get_conn() as db:
            assert db.execute("SELECT COUNT(*) FROM shot").fetchone()[0] == 0
        test(
            "无异常及生成请求",
            """!window.__errs.length && !sent.some(([p])=>p.includes('jobs') || p.includes('asset-generations') ||
                 (p.includes('/extract') && p!=='/api/extract/runs/1/shot-matches'))""",
        )


MUTATIONS = [
    (exercise, "js/views/script-format.js", ".trimEnd().length;", ".length;", "选段保留场间空行"),
    (exercise, "js/views/script-reader.js", "from + line.textContent.length", "from + 1", "点按回原行"),
    (
        exercise, "js/workspace/writing-path.js",
        "  const candidates = docs.filter",
        "  if (kind==='script') return docs[0]; const candidates = docs.filter",
        "顶栏选集与剧本同步",
    ),
    (
        exercise, "js/views/novel-versions.js",
        "sceneAt(scriptChanges.scenes, group.offset + start)",
        "sceneAt(scriptChanges.scenes, 0)",
        "标注改动所在场",
    ),
    (
        mobile, "css/novel-workspace.css",
        ".np-view.prep-page:has(.lib-fold[aria-expanded=false]) #doc-directory { display:none }",
        ".np-view.prep-page:has(.lib-fold[aria-expanded=false]) #doc-directory { display:flex }",
        "窄屏正文首屏可读",
    ),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--mobile", action="store_true", help="只复验试点小说和剧本窄屏目录")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.mobile:
        mobile(args.before)
    elif args.case is not None:
        run, file, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(file, src, bad) as front:
            try:
                run(front)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            subprocess.run([sys.executable, "-u", __file__, "--mobile"], check=True)
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, bool(args.before), args.screenshots)
