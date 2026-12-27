"""剧本原文对照。临时空库、独立 Chromium、真实阅读写入与窄屏触控，不启动生成服务。"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + """
const request = window.fetch;
window.fetch=(input,init={})=>{
  const path=new URL(input.url||input,location.href).pathname;
  if ((init.method||'GET')!=='GET' && (path.includes('jobs')||path.includes('generations')))
    throw Error('禁止生成');
  return request(input,init);
};
window.ref=()=>q('#ref-drawer-body');
window.choice=()=>q('#ref-drawer-doc');
window.draft=()=>q('#doc-text');
window.selected=el=>el.value.slice(el.selectionStart,el.selectionEnd);
window.atEnd=el=>el.scrollTop>0 && Math.abs(el.scrollHeight-el.clientHeight-el.scrollTop)<2;
window.choose=id=>{choice().value=String(id);choice().dispatchEvent(new Event('change',{bubbles:true}))};
window.findText=text=>{
  const input=q('#script-source-find');input.value=text;input.dispatchEvent(new Event('input',{bubbles:true}));
};
window.inside=el=>{
  const r=el.getBoundingClientRect(), x=r.left+r.width/2, y=r.top+r.height/2;
  return r.width>1 && r.left>=0 && r.right<=innerWidth+1 && el.contains(document.elementFromPoint(x,y));
};
"""
)
ORIGINAL = (
    "第二章 · 潮汐来信\n\n港口的第一盏灯在雾里熄灭。🌊\n\n"
    + "潮水把小船推向堤岸，又悄悄拖回深处。她用手指沿着地图的折痕慢慢向北，直到指尖停在最末一座小岛。\n\n"
    * 26
    + "她终于看见了第二盏灯。风把船帆吹得很满。\n"
)
SCRIPT = "1. 外景 · 海堤 · 清晨\n浪花打湿堤岸。远处的灯闪了两次。\n\n小满：有人在那边吗？\n"
SOURCE = "#doc-ref-toggle"


def seed(token):
    api = bc.api
    assert api("/api/projects", token, "POST", {"name": "潮汐来信"})["id"] == 1
    for seq in (1, 2):
        assert api("/api/projects/1/episodes", token, "POST", {"title": f"海岸 {seq}"})["id"] == seq
    api("/api/context", token, "PUT", {"project_id": 1, "episode_id": 1})
    for doc_id, (ep, kind, title, text) in enumerate(
        [
            (1, "script", "潮汐来信 · 正稿", SCRIPT),
            (1, "script", "潮汐来信 · 备稿", "旧稿"),
            (None, "novel", "航海日记" + "Islands" * 10, "共用海图"),
            (2, "novel", "潮汐来信", "下一集"),
            (1, "novel", "潮汐来信", "第一章 · 天光"),
            (1, "novel", "潮汐来信", ORIGINAL),
        ],
        1,
    ):
        doc = api(
            "/api/projects/1/documents",
            token,
            "POST",
            {
                "episode_id": ep,
                "kind": kind,
                "title": title,
                "content": text,
            },
        )
        assert doc["id"] == doc_id
    return api("/api/documents/6/content", token)


def exercise(pilot, frontend=None, screenshots=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(pilot)), FASTVIDEO_AUTO_START_WORKER="0"
    )
    layout = "试点" if pilot else "经典"
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        original = seed(token)
        js = c.eval

        def snap(name):
            bc.capture(c, screenshots, f"原文对照-{layout}-{name}")

        def check(name, condition):
            if not bc.wait_for(c, f"Boolean({condition})", timeout=6):
                raise AssertionError(
                    (
                        name,
                        js("""[location.hash,window.__errs,innerWidth,
                    q('#view-root')?.innerText.slice(0,240),choice()?.value,ref()?.value.slice(0,64),
                    q('.script-source')?.innerText.slice(0,180),draft()?.value.slice(0,48),
                    document.activeElement.id]"""),
                    )
                )
            print("通过", layout, name, flush=True)

        def click(selector):
            point = js(f"""(async()=>{{
                const button=q({json.dumps(selector)});
                if(!visible(button))return null;
                button.scrollIntoView({{block:'center',behavior:'instant'}});
                await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                const rect=button.getBoundingClientRect();
                return inside(button)?[rect.left+rect.width/2,rect.top+rect.height/2]:null;
            }})()""")
            assert point, (
                selector,
                js("[window.__errs,document.activeElement.id,q('.script-source')?.innerText]"),
            )
            for event in ("mousePressed", "mouseReleased"):
                c.cmd(
                    "Input.dispatchMouseEvent",
                    type=event,
                    x=point[0],
                    y=point[1],
                    button="left",
                    clickCount=1,
                )

        bc.viewport(c, 1440, 900)
        # 新浏览器首次整页导航。先等页面本身和壳层就绪，避免并行冷启动时半途强制重载。
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/1/a2")
        lib.wait(c, "window.q && document.readyState==='complete' && !!q('.nav-section-t')")
        check("剧本编辑器", "visible(q('#doc-ref-toggle')) && draft()?.value.includes('旧稿')")
        js("""(async()=>{
           const mod=await import('/js/views/script-source.js');
           window.now=()=>mod.currentScriptSource(q('#view-root'));
           const {api}=await import('/js/api.js');
           window.docs=api.documents;window.content=api.docContent;window.apiKit=api;
           api.documents=async(...args)=>(await docs(...args)).filter(d=>d.id<5);
        })()""")
        click(SOURCE)
        check(
            "同集无小说时共用原文优先于其他剧本",
            "now()?.id===3 && ref().value.includes('共用海图')",
        )
        js("apiKit.documents=async(...args)=>(await docs(...args)).filter(d=>d.id!==3)")
        click("[data-source-refresh]")
        check(
            "共用稿移走不回退另一份同名稿",
            "!now() && !choice().value && ref().value.includes('原章已移走') && !visible(q('[data-open-manuscript]'))",
        )
        click("#ref-drawer-close")
        check("收起后不再提供 AI 参考", "!now() && document.activeElement.id==='doc-ref-toggle'")
        js("apiKit.documents=docs")
        js(lib.NAVIGATE + '("writing",{sub:1,param:1})')
        check("另一份剧本", "visible(q('#doc-ref-toggle')) && draft()?.value.includes('海堤')")
        js("apiKit.documents=async(...args)=>(await docs(...args)).filter(d=>d.id<3 || d.id===4)")
        click(SOURCE)
        check(
            "仅有其他集小说时等待手动选择",
            "!now() && !choice().value && ref().value.includes('没有本集或共用小说')",
        )
        js("apiKit.documents=docs")
        click("[data-source-refresh]")
        check(
            "本集优先并区分同名原文",
            """now()?.id===5 && ref().readOnly &&
            choice().selectedOptions[0].textContent.includes('#5') &&
            choice().querySelector('[value="6"]').textContent.includes('#6')""",
        )
        js("choose(4)")
        check(
            "跨集可读不可写且不送 AI",
            "ref().value.includes('下一集') && !visible(q('[data-use-excerpt]')) && !now()",
        )
        js("""window.meta=apiKit.document;
              apiKit.document=async(id,...args)=>({...await meta(id,...args),episode_id:2});
              choose(6)""")
        check(
            "稿件已移集不可用旧菜单插入",
            """!now() && ref().value.includes('归属') &&
            !visible(q('[data-use-excerpt]')) && !visible(q('[data-open-manuscript]'))""",
        )
        js("apiKit.document=meta")
        click("[data-source-refresh]")
        check(
            "同名稿正文与短版本一致",
            f"now()?.id===6 && q('#ref-drawer-chars').innerText.includes('{original['version'][7:15]}')",
        )
        click("#script-source-find")
        c.cmd("Input.insertText", text="盏灯")
        check("匹配计数", "q('[data-source-count]').innerText==='2 处'")
        click("[data-source-prev]")
        check(
            "从末处定位长文含表情",
            """selected(ref())==='盏灯' && ref().scrollTop>0 &&
           now().start===ref().value.lastIndexOf('盏灯') && q('[data-source-count]').innerText==='2/2'""",
        )
        check("长文末处选中后实际滚到末段", "atEnd(ref())")
        print(
            "末段滚动实测 [屏宽, 滚动位置, 最大值]",
            js("[innerWidth,ref().scrollTop,ref().scrollHeight-ref().clientHeight]"),
        )
        snap("宽屏选段")
        click("[data-source-next]")
        check(
            "循环定位首处",
            "ref().selectionStart===ref().value.indexOf('盏灯') && ref().scrollTop===0",
        )
        js("findText('不可命中')")
        check(
            "无匹配时禁用",
            "q('[data-source-prev]').disabled && q('[data-source-next]').disabled && !selected(ref())",
        )
        js(
            """apiKit.docContent=(id,...args)=>id===5?new Promise(r=>window.resumeSource=r):content(id,...args);choose(5)"""
        )
        check(
            "切稿立即收回原选段",
            "!!window.resumeSource && !now() && !visible(q('[data-use-excerpt]'))",
        )
        js("choose(3)")
        check("可越过等待改读共用稿", "now()?.id===3")
        js("""(async()=>{resumeSource({id:5,title:'潮汐来信',content:'迟到的旧稿',version:'old'});apiKit.docContent=content;
            await new Promise(r=>requestAnimationFrame(r))})()""")
        check(
            "迟到结果不覆盖",
            "now()?.id===3 && ref().value.includes('共用海图') && !q('#script-source-find').value",
        )
        for w, h, theme in [
            (2560, 1440, "day"),
            (1280, 760, "night"),
            (820, 1024, "day"),
            (768, 1024, "night"),
            (767, 900, "day"),
            (390, 844, "night"),
            (320, 640, "day"),
        ]:
            lib.size(c, w, h, theme)
            if js("now()?.id===6"):
                js("choose(3)")
                lib.wait(c, "now()?.id===3")
            js("q('.script-source').scrollIntoView({block:'start',behavior:'instant'})")
            check(
                f"{w} 长标题无横溢",
                """q('.script-source').scrollWidth<=q('.script-source').clientWidth+1 &&
               q('#view-root').scrollWidth<=q('#view-root').clientWidth+1 &&
               [q('#script-source-find'),q('[data-open-manuscript]'),q('#ref-drawer-close')].every(inside)""",
            )
            if w == 820:
                snap("平板共用原文")
            js("choose(6)")
            lib.wait(c, "now()?.id===6")
            js("findText('盏灯');q('[data-source-prev]').click()")
            check(f"{w} 末段确实可见", "atEnd(ref()) && selected(ref())==='盏灯'")
            print(
                "末段滚动实测 [屏宽, 滚动位置, 最大值]",
                js("[innerWidth,ref().scrollTop,ref().scrollHeight-ref().clientHeight]"),
            )
        lib.size(c, 390, 844, "night")
        js("choose(6)")
        check("切回指定原文", "now()?.id===6")
        lib.type_text(c, "#script-source-find", "盏灯")
        lib.tap(c, "[data-source-prev]")
        check("触控选中末处", "selected(ref())==='盏灯' && atEnd(ref())")
        snap("手机查找")
        lib.tap(c, "[data-open-manuscript]")
        check(
            "精确返回同名原章和对应选区",
            """location.hash==='#writing/0/a6' && selected(draft())==='盏灯' &&
            draft().selectionStart===draft().value.lastIndexOf('盏灯') && atEnd(draft())""",
        )
        lib.size(c, 1440, 900)
        click("[data-novel-script]")
        check("从该章再改编", """visible(q('[data-open-script="1"]'))""")
        click('[data-open-script="1"]')
        check("恢复该章对照", "now()?.id===6 && visible(q('[data-return-novel]'))")
        js("draft().setSelectionRange(2,5);findText('盏灯')")
        click("[data-sp-read]")
        check("可排版对照", "visible(q('#sp-paper')) && draft().hidden && now()?.id===6")
        click("[data-source-next]")
        click("[data-use-excerpt]")
        check(
            "插在选区后保留原字且不保存",
            f"""draft().value==={json.dumps(SCRIPT[:5] + "盏灯" + SCRIPT[5:])} &&
          selected(draft())==='盏灯' && q('#doc-dirty').innerText==='未保存' && !draft().hidden""",
        )
        assert bc.api("/api/documents/1/content", token)["content"] == SCRIPT
        assert bc.api("/api/documents/6/content", token) == original
        click("[data-open-manuscript]")
        check("返回受未保存守卫保护", "visible(q('.modal [data-cancel]'))")
        click(".modal [data-cancel]")
        check(
            "取消后保留校对内容",
            "now()?.id===6 && draft().value.includes('盏灯') && !q('.modal [data-keep]')",
        )
        bc.api(
            "/api/documents/6/content",
            token,
            "PUT",
            {"expected_version": original["version"], "content": "新版本\n" + ORIGINAL},
        )
        click("[data-return-novel]")
        check("原章入口再次核对草稿", "visible(q('.modal [data-keep]'))")
        click(".modal [data-keep]")
        check(
            "原文版本变化不套用旧选区",
            """location.hash==='#writing/0/a6' && draft()?.value.includes('新版本') &&
           !selected(draft()) && document.body.innerText.includes('正文已变化')""",
        )
        assert not js("window.__errs"), js("window.__errs")
        assert not js("calls.some(p=>p.includes('jobs')||p.includes('generations'))")
        print(layout, "对照回归通过，未生成", flush=True)


MUTATIONS = [
    (
        "views/writing-references.js",
        "(remembered || same || suggested)?.id",
        "(remembered || same || docs[0])?.id",
        "同集无小说时共用原文优先于其他剧本",
    ),
    (
        "views/script-source.js",
        "at < 0 && step < 0 ? hits.length - 1",
        "at < 0 && step < 0 ? 0",
        "从末处定位长文含表情",
    ),
    (
        "ui/text-evidence.js",
        "mirror.style[key] = style[key];",
        "mirror.style[key] = key === 'fontSize' ? '13px' : style[key];",
        "长文末处选中后实际滚到末段",
    ),
]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=["classic", "pilot"])
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--fault", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.mutations:
        for index in range(len(MUTATIONS)):
            subprocess.run([sys.executable, "-u", __file__, "--fault", str(index)], check=True)
    if args.fault is not None:
        file, before, after, name = MUTATIONS[args.fault]
        with bc.mutated_frontend("js/" + file, before, after) as frontend:
            try:
                exercise(True, frontend)
            except AssertionError as err:
                if not err.args or err.args[0][0] != name:
                    raise
                print("精确拦截", name, flush=True)
            else:
                raise AssertionError("漏拦 " + name)
    elif args.layout:
        exercise(args.layout == "pilot", screenshots=args.screenshots)
    else:
        for layout in ["classic", "pilot"]:
            cmd = [sys.executable, "-u", __file__, "--layout", layout]
            if args.screenshots:
                cmd.extend(["--screenshots", str(args.screenshots)])
            subprocess.run(cmd, check=True)
