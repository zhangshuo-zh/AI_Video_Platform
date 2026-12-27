"""剧本改编范围、原章引用、改稿确认。临时服务真读写文稿，报价、提交、预览和应用全部本地模拟。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import novel_ai_browser_check as ai
import production_browser_check as bc

LINE = "灯灭之前，别回头。"
SCENE = f"""第二场 · 白塔内 · 夜
岑听澜将青铜灯放在窗台上，灯芯微微一跳。
岑听澜：{LINE}
她收回手，望向门边的影子。"""
SCRIPT = (
    f"""第一场 · 雾港 · 黄昏
🌊 潮声从远处传来。
船夫 {LINE}

{SCENE}

第三场 · 堤岸 · 黎明
岸边空无一人。"""
    + "\n风从堤岸缓缓吹过。" * 30
)
REPLY = f"""第二场 · 白塔内 · 夜
青铜灯落上窗台。灯芯一跳。
岑听澜（低声） {LINE}
她撤回手，目光停在门边那道影子上。"""
NOVEL = "海风渐紧，远处的雾笛响了两声。\n" * 390 + "他把那盏灯交给岑听澜。"
REF = '[data-ai-ref-doc="1"]'


def seed(token):
    import services

    pid = bc.api("/api/projects", token, "POST", {"name": "白塔来信"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "海雾"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    for i, (ep, kind, title, text) in enumerate(
        [
            (eid, "novel", "原章 · 海雾深处", NOVEL),
            (eid, "script", "白塔来信 · 改编稿", SCRIPT),
            (None, "novel", "人物小传", "岑听澜是白塔的守灯人。"),
            (None, "novel", "灯塔设定", "灯塔每晚点灯。"),
        ],
        start=1,
    ):
        doc = services.create_document(pid, ep, kind, title, text, "验收")
        assert doc["row"]["id"] == i


def exercise(frontend=None, shots=None):
    with bc.isolated_browser(ai.RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval

        def test(label, cond, timeout=5):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                bc.capture(c, shots, "AI-异常", delay=100)
                raise AssertionError(
                    (
                        label,
                        js("""[location.hash,__errs,window.blocked,
                    q('#doc-editor-title')?.textContent,q('#ai-modal')?.innerText.slice(-550),
                    q('#ai-body')?.clientHeight,q('#ai-body')?.scrollWidth,q('#ai-body')?.clientWidth,
                    window.sim?.options.at(-1),window.sim?.submissions,window.sim?.writes]"""),
                    )
                )
            print("通过", label, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def pointer(start, end=None):
            x, y = start
            c.cmd(
                "Input.dispatchMouseEvent",
                type="mousePressed",
                x=x,
                y=y,
                button="left",
                buttons=1,
                clickCount=1,
            )
            if end:
                x, y = end
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type="mouseMoved",
                    x=x,
                    y=y,
                    button="left",
                    buttons=1,
                )
            c.cmd(
                "Input.dispatchMouseEvent",
                type="mouseReleased",
                x=x,
                y=y,
                button="left",
                buttons=0,
                clickCount=1,
            )

        def open_from_reader():
            # 真正按下按钮会改变网页焦点。单调 .click() 无法发现拖选后范围丢失。
            pointer(
                js("""(()=>{
              const el=q('#doc-ai');el.scrollIntoView({block:'nearest',behavior:'instant'});
              const r=el.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2];
            })()""")
            )
            test("从排版阅读打开改编", "q('#ai-submit') && !q('#ai-modal').hidden")

        def size(w, h, theme, shot=None):
            lib.size(c, w, h, theme)
            test(f"弹窗 {w}×{h} {theme} 无横溢且按钮可达", ai.FITS)
            if shot:
                bc.capture(c, shots, f"AI-{shot}-{w}")

        def update(doc_id, text):
            path = f"/api/documents/{doc_id}/content"
            content = bc.api(path, token)
            bc.api(path, token, "PUT", {"content": text, "expected_version": content["version"]})

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#writing/1")
        test(
            "剧本已载入",
            "q('.sp-view #doc-text')?.dataset.focusKey==='2' && q('#doc-ai') && q('#doc-ref-toggle')",
            12,
        )
        js(ai.SETUP)
        js("sim.reply=" + json.dumps(REPLY))
        js("if(q('#ref-drawer-panel').hidden)q('#doc-ref-toggle').click()")
        test(
            "同屏对照原章已读取",
            "q('#ref-drawer-doc')?.value==='1' && q('#ref-drawer-body').value.length>6000",
        )
        js(f"""(()=>{{
           const text=q('#doc-text'), ref=q('#ref-drawer-body'), line={json.dumps(LINE)};
           ref.setSelectionRange(6001,6009);
           ref.dispatchEvent(new Event('select'));
           const start=text.value.lastIndexOf(line);
           text.focus(); text.setSelectionRange(start,start+line.length);
           text.dispatchEvent(new Event('select'));
        }})()""")
        click("#doc-ai")
        test(
            "对照原章置顶，超界有提示且未授权不发送",
            """q('#ai-head').innerText==='AI 改编' && q('[data-ai-ref-doc]')?.dataset.aiRefDoc==='1' &&
             q('#script-ai-note')?.innerText.includes('超出') && !q('[data-ai-ref-doc]').checked &&
             !sim.options.at(-1).ref_doc_ids.length && !q('#ai-submit').disabled""",
        )
        test(
            "重复台词只选中第二处",
            f"""sim.options.at(-1).start==={SCRIPT.rindex(LINE)} &&
             q('#ai-source').textContent==={json.dumps(LINE)} && q('#script-ai-write').innerText.includes('替换选段')""",
        )
        click("[data-ai-op=continue]")
        test(
            "剧本续写不会自动引用共用原文",
            """sim.options.at(-1).scope==='document' && !sim.options.at(-1).ref_doc_ids.length &&
                q('[data-ai-scope=scene]').disabled && q('#script-ai-write').innerText.includes('追加到文末')""",
        )
        click("[data-ai-op=polish]")
        click("[data-ai-scope=scene]")
        scene_start = SCRIPT.index(SCENE)
        full_scene = f"""sim.options.at(-1).scope==='selection' && sim.options.at(-1).selection_text==={json.dumps(SCENE)}
            && sim.options.at(-1).start==={scene_start} && sim.options.at(-1).end==={scene_start + len(SCENE)}
            && q('#script-ai-write').innerText.includes('替换本场') && q('#ai-source-label').innerText.includes('白塔内')"""
        test("整场按码点计价并保留分场空行", full_scene)
        click("[data-ai-scope=selection]")
        test("切回手选台词仍是原位置", f"sim.options.at(-1).start==={SCRIPT.rindex(LINE)}")
        click("[data-ai-scope=scene]")
        click("[data-ai-op=continue]")
        click("[data-ai-op=polish]")
        test("从续写返回后恢复整场", full_scene)
        click("[data-ai-model=cloud]")
        test(
            "模拟云端确认条显示预估金额，未确认不可提交",
            """!q('#ai-confirm').disabled && q('#ai-submit').disabled &&
            q('#script-ai-estimate').innerText.includes('0.09') &&
            q('#script-ai-estimate').innerText.includes(q('#ai-price .ai-price-cost b').textContent)""",
        )
        click("#ai-confirm")
        click('[data-preset-short="对白去解释"]')
        test(
            "明确点选改编要求并撤销旧授权",
            "q('#ai-instruction').value.includes('信息差') && !q('#ai-confirm').checked && q('#ai-submit').disabled",
        )
        click(".script-ai-more summary")
        click('[data-preset-short="打磨画面感"]')
        test(
            "可叠加原有通用要求",
            "q('#ai-instruction').value.includes('信息差') && q('#ai-instruction').value.includes('感官描写')",
        )
        click('[data-preset-short="打磨画面感"]')
        click(".script-ai-more summary")
        click("#ai-confirm")
        js("sim.holdQuote=true")
        click(REF)
        test(
            "更新参考期间隐藏旧金额并禁止授权",
            "sim.releaseQuote && !q('#script-ai-estimate').innerText && q('#ai-confirm').disabled",
        )
        js("sim.releaseQuote()")
        test(
            "手选原章触发重新计价，旧授权作废",
            """!q('#ai-confirm').checked && !q('#ai-confirm').disabled && q('#ai-submit').disabled &&
             sim.options.at(-1).ref_doc_ids.join()==='1' && q('#script-ai-note').innerText.includes('已勾选')""",
        )
        click('[data-ai-ref-doc="3"]')
        test("对照原章与其他参考共用两篇上限", "q('[data-ai-ref-doc=\"4\"]').disabled")
        click('[data-ai-ref-doc="3"]')
        size(2560, 1440, "night")
        size(820, 1180, "day")
        size(390, 844, "night", "改编范围")
        size(320, 568, "day")
        size(1280, 800, "day", "改编范围")
        update(1, NOVEL + "原章变更")
        click("#ai-confirm")
        click("#ai-submit")
        test(
            "原章实际改版阻止付费提交",
            """q('#ai-error').innerText.includes('对照原章已变化') && !sim.submissions.length &&
            !q('#ai-confirm').checked && q('#ai-instruction').value.includes('信息差')""",
        )
        update(1, NOVEL)
        click("#ai-confirm")
        js("sim.holdSubmit=true;q('#ai-submit').click();q('#ai-submit').click()")
        test("提交中连点只发一次", "sim.releaseSubmit && sim.submissions.length===1")
        js("sim.releaseSubmit()")
        test(
            "原章只按文档编号提交，范围和要求保持独立",
            f"""q('#ai-compare') && sim.submissions.length===1 && sim.submissions[0].ref_doc_ids.join()==='1' &&
            sim.submissions[0].scope==='selection' && sim.submissions[0].selection_text==={json.dumps(SCENE)} &&
            sim.submissions[0].start==={scene_start} && sim.submissions[0].end==={scene_start + len(SCENE)} &&
            sim.submissions[0].user_confirmed_cloud && sim.submissions[0].estimate.quantity===0.01 &&
            sim.submissions[0].instruction==='删去对白里复述画面的解释，保留人物各自的措辞、语气和信息差'""",
        )
        test(
            "回稿指明整场、原章和剧本版本，尚未写入",
            """q('#ai-apply')?.innerText.includes('替换本场') && q('.script-ai-receipt').innerText.includes('海雾深处') &&
            q('.script-ai-receipt').innerText.includes(sim.job.base_version.replace(/^sha256:/,'').slice(0,8)) &&
            q('#ai-compare .rewrite-copy').textContent===sim.submissions[0].selection_text &&
            q('#ai-diff').textContent.includes(sim.reply) && !sim.writes.length""",
        )
        size(390, 844, "day", "回稿")
        size(1440, 900, "night", "回稿")
        update(1, NOVEL + "改稿")
        click("#ai-apply")
        test(
            "回稿后原章又变更阻止写入",
            "q('#ai-error').innerText.includes('对照原章已变化') && q('#ai-copy-result') && !sim.writes.length",
        )
        update(1, NOVEL)
        update(2, SCRIPT + "改稿")
        click("#ai-apply")
        test(
            "回稿后剧本变更阻止写入",
            "q('#ai-error').innerText.includes('剧本正文已变化') && !sim.writes.length",
        )
        update(2, SCRIPT)
        click("#ai-again")
        click("[data-ai-model=local]")
        click(REF)
        click("[data-ai-op=scriptify]")
        test(
            "取消原章且切本地，保留改编范围和指令",
            """q('#ai-confirm-wrap').hidden && !q('#ai-submit').disabled && !sim.options.at(-1).ref_doc_ids.length &&
              q('#ai-instruction').value.includes('信息差') && q('[data-ai-scope=scene]').ariaPressed==='true'""",
        )
        click("#ai-submit")
        test(
            "剧本化允许单独另存",
            "q('#ai-save-script') && q('#ai-script-title').value.includes('改编稿')",
        )
        click("#ai-again")
        js("""(async()=>{const {api}=await import('/js/api.js'), submit=api.docAiSubmit;
               api.docAiSubmit=async(...args)=>{api.docAiSubmit=submit;const job=await submit(...args);job.apply_mode='replace_document';return job}
        })()""")
        click("#ai-submit")
        test(
            "回包写入模式错位，禁止写入及另存",
            """q('#ai-copy-result') && !q('#ai-save-script') && !q('#ai-apply') &&
                q('#ai-body').innerText.includes('写入方式不符')""",
        )
        click("#ai-close")
        click("#ref-drawer-close")
        js("q('#doc-text').setSelectionRange(0,2)")
        click("[data-sp-read]")
        js("if(q('#np-notes').hidden)q('[data-np-notes]').click()")
        click('[data-sp-scene="1"]')
        test(
            "排版阅读定位第二场",
            """q('[data-sp-scene="1"][aria-current]') && visible(q('#sp-paper'))""",
        )
        start, end = js("""(()=>{
          const name=q('#sp-paper .sp-dialogue strong'), next=name.parentElement.nextElementSibling;
          function caret(node,offset) {
            const r=document.createRange();
            r.setStart(node,offset);r.collapse(true);
            const b=r.getBoundingClientRect();return [b.left+1,b.top+b.height/2];
          }
          return [caret(name.firstChild,1),caret(next.firstChild,4)];
        })()""")
        pointer(start, end)
        part = f"听澜：{LINE}\n她收回手"
        test("鼠标跨说话人和动作行拖选", f"getSelection().toString().includes({json.dumps(LINE)})")
        open_from_reader()
        test(
            "阅读选段跨行按原正文范围计价",
            f"""sim.options.at(-1)?.selection_text==={json.dumps(part)} &&
             sim.options.at(-1).start==={SCRIPT.index(part)} && q('#ai-source').textContent==={json.dumps(part)}""",
        )
        click("#ai-cancel")
        js("q('#doc-text').setSelectionRange(0,2)")
        click("[data-sp-read]")
        js("if(q('#np-notes').hidden)q('[data-np-notes]').click()")
        click('[data-sp-scene="1"]')
        open_from_reader()
        click("[data-ai-scope=scene]")
        test("阅读跳场后按可见场次改编", full_scene)
        click("#ai-cancel")
        js("q('#doc-text').setSelectionRange(0,0)")
        click("#doc-ai")
        test(
            "收起对照后无关联且未选段保留全文默认",
            """!q('#script-ai-note') && q('[data-ai-ref-doc]') && q('[data-ai-scope=selection]').disabled &&
             sim.options.at(-1).scope==='document' && q('#script-ai-write').innerText.includes('替换全文')""",
        )
        click("[data-ai-scope=scene]")
        test(
            "无手选台词也可使用整场",
            "q('[data-ai-scope=selection]').disabled && sim.options.at(-1).selection_text.startsWith('第一场')",
        )
        click("#ai-submit")
        test("版本匹配后可提交本场", "q('#ai-apply')?.innerText.includes('替换本场')")
        js("sim.holdWrite=true;q('#ai-apply').click();q('#ai-apply').click()")
        test("写入中停用重复操作", "sim.releaseWrite && q('#ai-apply').disabled")
        js("sim.releaseWrite()")
        test(
            "确认写入仅发出一次模拟请求",
            "sim.completed && sim.writes.length===1 && sim.writes[0][0]===2",
        )
        test("无真实生成调用和浏览器异常", "!blocked.length && !__errs.length")


MUTATIONS = [
    (
        "writing-rewrite",
        "if (ai.script || ai.refDocsTouched",
        "if (ai.refDocsTouched",
        "剧本续写不会自动引用共用原文",
    ),
    (
        "script-ai",
        "scope === 'scene' ? 'selection' : scope;",
        "scope === 'scene' ? 'document' : scope;",
        "整场按码点计价并保留分场空行",
    ),
    ("script-ai", "content.version !== source.version", "false", "原章实际改版阻止付费提交"),
    (
        "writing-rewrite",
        "owner.script && job.apply_mode !== writeMode(owner)",
        "false",
        "回包写入模式错位，禁止写入及另存",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        module, src, bad, label = MUTATIONS[args.case]
        with bc.mutated_frontend(f"js/views/{module}.js", src, bad) as frontend:
            try:
                exercise(frontend)
            except AssertionError as err:
                if not err.args or err.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("漏拦 " + label)
    else:
        if args.mutations:
            for index in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(index)], check=True)
        exercise(shots=args.screenshots)
