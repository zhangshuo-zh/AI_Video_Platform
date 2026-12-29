"""小说目录与正文操作回归。在临时库使用离线提取结果，不调用模型。"""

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
    doc = services.create_document(
        pid,
        1,
        "novel",
        "第一章 · 守潮人",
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
        services.create_document(pid, i, "novel", name, "正文 · " + name, "验收")
    services.create_document(pid, None, "novel", "海上来信 · 故事总纲", "全书提纲", "验收")
    return bc.api(
        "/api/projects/1/extract/import",
        token,
        "POST",
        dict(
            doc_id=doc["row"]["id"],
            base_version=doc["version"],
            raw=json.dumps(
                {"characters": [{"name": "岑听澜", "role": "守潮人", "evidence": quote}]},
                ensure_ascii=False,
            ),
        ),
    )


def check_reader_directory(c, admin):
    """在同一隔离项目中让编辑持锁、只读成员打开目录。"""
    from operations_browser_check import session
    from repositories.users import users

    editor, reader = session("novel.editor", "editor"), session("novel.reader", "viewer")
    name = "海上来信项目工作室 · 文稿联合编导与校对小组"
    for member in (editor, reader):
        uid = bc.api("/api/auth/me", member)["user"]["id"]
        bc.api("/api/projects/1/members", admin, "POST", {"user_id": uid})
        if member == editor:
            users.set_display_name(uid, name)
    # 编号 3 的稿件位于第二集，未在前面的暂存和移集测试中改写。
    lock = bc.api("/api/documents/3/lock", editor, "POST", {})
    assert lock["state"] == "acquired" and lock["holder_name"] == name
    bc.api("/api/context", reader, "PUT", {"project_id": 1, "episode_id": 2})
    lib.size(c, 1440, 900)
    c.cmd("Network.setCookie", name="fv_session", value=reader, url=bc.BASE, path="/", httpOnly=True)
    try:
        previous = c.eval("performance.timeOrigin")
        c.cmd("Page.navigate", url=bc.BASE + "/?case=reader#writing/0/a3")
        bc.mc.wait_document(c, "#writing/0/a3", '#doc-directory [data-doc="3"]', previous)
        selector = '#doc-directory [data-doc="3"] .doc-tree-title'
        c.eval(f"q({json.dumps(selector)}).scrollIntoView({{block:'center',behavior:'instant'}})")
        c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
        layout = """(() => {
            const row = q('#doc-directory [data-doc="3"]'), title = row.querySelector('.doc-tree-title');
            const lock = row.querySelector('.doc-tree-lock'), label = lock?.querySelector('span');
            if (!label || !visible(lock) || !lock.title.includes(label.textContent) ||
                !lock.innerText.includes('在改') || !label.clientWidth || !title.clientWidth ||
                lock.getBoundingClientRect().top < title.getBoundingClientRect().bottom ||
                lock.scrollWidth > lock.clientWidth + 1 || row.scrollWidth > row.clientWidth + 1) return null;
            return [label.textContent, ...[row,title,lock].map(el =>
                [el.offsetLeft,el.offsetTop,el.offsetWidth,el.offsetHeight])];
        })()"""
        initial = c.eval(layout)
        assert initial and initial[0] == name, ("长姓名锁提示保留在标题下方", initial)
        lib.hover(c, selector)
        actions = '#doc-directory :is([data-del-doc],[data-tree-doc-rename],[data-tree-ep-del])'
        assert c.eval(f"!q({json.dumps(actions)})") is True, ("只读成员不显示写操作",)
        assert c.eval(layout) == initial, ("悬停不挤动长姓名锁提示", initial, c.eval(layout))
        print("通过 只读成员悬停无写操作，锁提示保留姓名与在改状态", flush=True)
    finally:
        c.cmd("Network.setCookie", name="fv_session", value=admin, url=bc.BASE, path="/", httpOnly=True)


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        run = seed(token)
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

        bc.mc.go(c, bc.BASE + "/#writing/0/a1")
        test(
            "原文",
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
                    ['#doc-ai','#doc-hist','#doc-save','#doc-extract','[data-novel-script]'].every(s=>visible(q(s)) &&
                      q(s).getBoundingClientRect().right<=innerWidth)""",
                )
        if old:
            return
        test("无额外资产加载", """gets.filter(p=>p.endsWith('/assets')).length===1""")
        click("[data-np-notes]")
        test("触屏资料", "visible(q('#doc-brief-edit')) && qa('[data-np-index] button').length===3")
        click("[data-np-index] button:last-child")
        selected = (
            "q('#doc-text').value.slice(q('#doc-text').selectionStart,q('#doc-text').selectionEnd)"
        )
        test(
            "篇尾跳转",
            f"{selected}==='## 回声' && q('#doc-text').scrollTop>300 && !visible(q('#np-notes'))",
        )
        click("[data-np-find]")
        setval("[data-np-term]", "青铜灯", "input")
        test("字面查找", "q('[data-np-results]').textContent==='2 处'")
        click('[data-np-hit="-1"]')
        test(
            "相同短语与表情",
            f"""{selected}==='青铜灯' && q('#doc-text').selectionStart===q('#doc-text').value.lastIndexOf('青铜灯')""",
        )
        setval("[data-np-font]", "20px")
        setval("[data-np-leading]", "1.65")
        test(
            "调字号行距不溢出",
            """document.documentElement.scrollWidth<=innerWidth &&
          getComputedStyle(q('#doc-text')).fontSize==='20px' && getComputedStyle(q('#doc-text')).lineHeight==='33px'""",
        )
        snap("手机查找")
        click("[data-np-close]")
        js(
            "window.nodeBefore=q('#doc-text');window.savedText=nodeBefore.value;window.start=nodeBefore.selectionStart"
        )
        click("[data-np-focus]")
        test(
            "专注保留原选区",
            """!visible(q('[aria-controls="doc-directory"].lib-fold')) && q('#doc-text')===nodeBefore &&
             nodeBefore.value===savedText && nodeBefore.selectionStart===start""",
        )
        click("[data-np-focus]")
        lib.size(c, 1440, 900)
        js("window.scrollTo(0,0)")
        if js("q('#np-notes').hidden"):
            click("[data-np-notes]")
        test(
            "本稿待校对",
            "visible(q('[data-np-batch]')) && q('[data-np-batch]').textContent.includes('1 条')",
        )
        test(
            "按码点统计",
            r"""q('#doc-count').textContent===Array.from(savedText.replace(/\n+$/,'')).length+' 字'""",
        )
        test("命中三类", "qa('[data-matched-asset]').length===3")
        js("window.offline='/api/projects/1/extract/runs'")
        click("[data-np-batch]")
        test(
            "校对断网可重试",
            "!q('[data-np-batch]').disabled && visible(q('[data-np-hint]')) && q('#doc-text')===nodeBefore",
        )
        js("window.offline=''")
        click("[data-np-batch]")
        test(
            "原稿直达批次",
            """location.hash==='#assets/2' && q('#xc-run')?.value==='1' && visible(q('[data-proof-for]'))""",
        )
        click("[data-proof-for]")
        test("证据入口", "qa('[data-proof-link=source]').some(visible)")
        js("qa('[data-proof-link=source]').find(visible).click()")
        test(
            "证据覆盖上次位置",
            f"""q('#doc-text') && {selected}==='岑听澜提着青铜灯，沿着石阶走上望潮台。'""",
        )
        setval("[data-manuscript-search]", "第七章", "input")
        test(
            "按章名筛选",
            """qa('[data-doc]').filter(visible).length===1 && visible(q('[data-doc="8"]'))""",
        )
        click('[data-doc="8"]')
        test(
            "跨集选稿联动",
            """q('#doc-text')?.value.includes('逆潮之夜') && q('#cur-episode').innerText==='第 7 集'""",
        )
        click('[data-np-step="1"]')
        test(
            "下一篇跨集",
            """q('#doc-text')?.value.includes('孤岛') && q('#cur-episode').innerText==='第 8 集'""",
        )
        js(
            """(async()=>{const {store}=await import('/js/store.js');await store.selectEpisode(1)})()"""
        )
        test(
            "顶栏选集回到该集",
            """q('#doc-editor-title')?.dataset.docEp==='1' && q('#cur-episode').innerText==='第 1 集'""",
        )
        setval("[data-np-stage]", "here")
        test("本集两稿", "qa('[data-doc]').filter(visible).length===2")
        click('[data-drop-ep="1"] .np-group')
        test(
            "折叠不换稿",
            "qa('[data-doc]').filter(visible).length===0 && q('#doc-editor-title').dataset.docEp==='1'",
        )
        click('[data-drop-ep="1"] .np-group')
        if js("!q('[data-doc=\"1\"]').classList.contains('on')"):
            click('[data-doc="1"]')
        test("选回第一章", "q('#doc-text')?.value===savedText")
        click('[data-tree-doc-rename="2"]')
        setval("#dm-episode", "2")
        click("#dm-save")
        test(
            "移集二次确认",
            "visible(q('[data-d-ok]')) && q('[data-d-body]').textContent.includes('无名来客')",
        )
        click("[data-d-cancel]")
        test("取消不移集", "visible(q('#dm-modal')) && q('[data-doc=\"2\"]').dataset.docEp==='1'")
        click("#dm-save")
        test("重新确认", 'visible(q("[data-d-ok]"))')
        click("[data-d-ok]")
        test(
            "移集不串稿",
            """q('[data-doc="2"]')?.dataset.docEp==='2' && q('#doc-text')?.value===savedText""",
        )
        setval("#doc-text", "🌊这里还在写", "input")
        click('[data-del-doc="1"]')
        click('[data-tree-ep-del="1"]')
        test(
            "未保存稿不误删", "!visible(q('[data-d-ok]')) && q('#doc-text').value==='🌊这里还在写'"
        )
        test(
            "正文变化藏起旧批次",
            "q('#doc-dirty').textContent==='未保存' && q('[data-np-batch]').hidden",
        )
        setval("#doc-text", js("savedText"), "input")
        test("撤回原文清除脏标记", "q('#doc-dirty').textContent==='与盘上一致'")
        setval("#doc-text", "第一稿", "input")
        js("hold='/api/documents/1/content';q('#doc-save').click();q('#doc-save').click()")
        test("保存中锁定", "window.resumeWrite && q('#doc-save').disabled")
        setval("#doc-text", js("savedText"), "input")
        test("回执前撤销仍保留草稿", "q('#doc-dirty').textContent==='未保存'")
        setval("#doc-text", "保存时继续写", "input")
        js("resumeWrite()")
        test(
            "保留新草稿",
            """!q('#doc-save').disabled && q('#doc-dirty').textContent==='未保存' &&
             sent.filter(([p])=>p==='/api/documents/1/content').length===1 && q('#doc-text').value==='保存时继续写'""",
        )
        test("切页前无异常", "!__errs.length")
        old_origin = bc.mc.reload_document(c, "#doc-text", timeout=12)
        test(
            "刷新恢复草稿",
            f"performance.timeOrigin!=={old_origin} && window.q && q('#doc-text')?.value==='保存时继续写' && !q('#doc-conflict-refresh')",
            12,
        )
        js("window.offline='/api/context';window.oldFailed=q('#doc-text')")
        click('[data-doc="3"]')
        test("断网切集保护", "visible(q('[data-keep]'))")
        click("[data-keep]")
        test(
            "切集失败恢复原稿",
            """q('#doc-text')!==oldFailed && q('#doc-text')?.value==='保存时继续写' && q('#doc-dirty').textContent==='未保存'""",
        )
        js("window.offline='';window.hold='/api/documents/3/content'")
        click('[data-doc="3"]')
        test("切集保护", "visible(q('[data-keep]'))")
        click("[data-keep]")
        test("目标正文加载中", "typeof window.resumeWrite==='function'")
        setval("#doc-text", "切换时最后一笔", "input")
        js("hold='';resumeWrite()")
        test("暂存后切集", "q('#doc-editor-title')?.dataset.docEp==='2'")
        click('[data-del-doc="1"]')
        test(
            "暂存正文不可误删",
            "!visible(q('[data-d-ok]')) && document.body.innerText.includes('本稿有暂存')",
        )
        click('[data-tree-ep-del="1"]')
        test(
            "暂存稿所属集不可误删",
            "!visible(q('[data-d-ok]')) && document.body.innerText.includes('请先打开并保存，再删除分集')",
        )
        click('[data-doc="1"]')
        test("回到原稿恢复暂存", "q('#doc-text')?.value==='切换时最后一笔'")
        setval("#doc-text", "保存时继续写", "input")
        click("#doc-save")
        test("保存成功", "q('#doc-dirty').textContent==='与盘上一致' && !q('#doc-save').disabled")
        test("过期批次不跳转", "q('[data-np-batch]').hidden")
        js(
            """(async()=>{const {store}=await import('/js/store.js');await store.selectEpisode(11)})()"""
        )
        test(
            "空集不误开共用稿",
            """!q('#doc-text') && visible(q('.empty [data-tree-ep-add="11"]'))""",
        )
        click('[data-doc="11"]')
        test(
            "手选共用稿保留集号",
            """q('#doc-text')?.value.includes('全书提纲') && q('#cur-episode').innerText==='第 11 集'""",
        )
        click('[data-doc="1"]')
        test("原稿重载最新正文", """q('#doc-text')?.value.startsWith('保存时继续写')""")
        click('[data-tree-doc-rename="1"]')
        setval("#dm-episode", "3")
        click("#dm-save")
        test("移动当前稿需确认", 'visible(q("[data-d-ok]"))')
        click("[data-d-ok]")
        test(
            "移动当前稿保持定位",
            """q('#doc-editor-title')?.dataset.docEp==='3'&& q('#cur-episode').innerText==='第 3 集' && q('#doc-text').value.startsWith('保存时继续写')""",
        )
        test(
            "第一项目无异常",
            "!__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.endsWith('/extract/runs'))",
        )
        check_reader_directory(c, token)
        pid = bc.api("/api/projects", token, "POST", {"name": "只有共用稿"})["id"]
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "薄雾"})["id"]
        did = bc.api(
            f"/api/projects/{pid}/documents",
            token,
            "POST",
            {"title": "唯一共用稿", "kind": "novel", "content": "共同设定"},
        )["id"]
        bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
        c.cmd("Page.navigate", url=bc.BASE + "/?case=shared#writing/0")
        test(
            "仅有共用稿仍可阅读",
            """window.q && q('#doc-text')?.value.startsWith('共同设定') && visible(q('.np-shared button')) &&
          q('#doc-work-wrap .card-head').innerText.includes('全项目共用')""",
            12,
        )
        js(
            f"window.hold='/api/documents/{did}/content';window.novelBefore=q('#doc-text'); window.dispatchEvent(new CustomEvent('app:refresh'))"
        )
        test("刷新延迟", "typeof window.resumeWrite==='function'")
        # 暂存失败还有内存兜底。除正文外也要确认这次没有走错误的覆盖后恢复路径。
        js("""window.writeDraft=Storage.prototype.setItem;
           Storage.prototype.setItem=function(key,value){
             if(key.includes('draft-document')){window.blockedDraft=true;throw new DOMException('quota','QuotaExceededError')}
             return writeDraft.call(this,key,value);
           }""")
        setval("#doc-text", "延迟返回时刚输入的段落", "input")
        test("禁止依赖标签暂存兜底", "window.blockedDraft===true")
        js("Storage.prototype.setItem=window.writeDraft")
        js("resumeWrite()")
        test(
            "慢刷新不覆盖新输入",
            """q('#doc-text')!==novelBefore && q('#doc-text')?.value==='延迟返回时刚输入的段落' &&
               q('#doc-dirty').textContent==='未保存' && !q('#doc-work-wrap').innerText.includes('已从本标签页恢复草稿')""",
        )
        test(
            "无生成与脚本错误",
            """!__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.endsWith('/extract/runs'))""",
        )


MUTATIONS = [
    (
        "css/app.css",
        '.tree .doc-tree-row[draggable="true"]{cursor:grab}',
        ".tree .doc-tree-row:hover{padding-block:12px}",
        "目录悬停位置稳定",
    ),
    (
        "js/views/writing-editor.js",
        "bodyBox.write({ text: ta.value, version: mountedVersion })",
        "bodyBox.write({ text: ta.value, version: editor.draftVersion })",
        "回到原稿恢复暂存",
    ),
    (
        "js/views/writing-editor.js",
        "setDirty(saving || editor.serverCopy",
        "setDirty(editor.serverCopy",
        "回执前撤销仍保留草稿",
    ),
    (
        "js/views/writing-documents.js",
        "if (editor.draftFor !== current.id || !editor.dirty) {",
        "if (true) {",
        "慢刷新不覆盖新输入",
    ),
    ("js/views/novel-reader.js", "direction > 0 ? 0 : hits.length - 1", "0", "相同短语与表情"),
    (
        "js/views/novel-chapters.js",
        "const term = search.value.trim().toLowerCase();",
        "const term = '';",
        "按章名筛选",
    ),
    (
        "js/workspace/writing-path.js",
        "const episode = store.currentEpisodeId;",
        "if (!preparation()) return docs[0]; const episode = store.currentEpisodeId;",
        "顶栏选集回到该集",
    ),
    (
        "js/views/writing-documents.js",
        '<span class="doc-tree-actions">',
        '<span class="doc-tree-actions">${canWrite ? "" : "<button data-del-doc disabled>删</button>"}',
        "只读成员不显示写操作",
    ),
    (
        "css/app.css",
        ".tree .doc-tree-lock{grid-column:2/-1;",
        ".tree .doc-tree-lock{grid-column:2/-1;grid-row:1;",
        "长姓名锁提示保留在标题下方",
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
