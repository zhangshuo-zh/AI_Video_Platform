"""普通创作准备页。在临时库中检查 Chromium 触控、键盘、焦点和跨断点复核。"""

import argparse
import base64
import hashlib
import json
import time
from contextlib import closing
from pathlib import Path

import desktop_workspace_browser_check as desk
import production_browser_check as bc

NAVIGATE = """(async (id,opts)=>{
 const {renderView}=await import('/js/router.js');
 await renderView(id,opts);
 await document.fonts.ready;
})"""


def wait(c, expression):
    if not bc.wait_for(c, expression, timeout=8):
        raise AssertionError((expression, c.eval("[location.hash,window.__errs]")))


def size(c, w, h, theme="day"):
    c.cmd(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=1,
        mobile=w <= 860,
    )
    c.cmd(
        "Emulation.setTouchEmulationEnabled",
        enabled=w <= 860,
        maxTouchPoints=5 if w <= 860 else 1,
    )
    c.eval(f"document.documentElement.dataset.theme='{theme}'")
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")


def screenshot(c, out, key):
    if out:
        image = c.cmd("Page.captureScreenshot", format="png", fromSurface=True)
        (out / (key + ".png")).write_bytes(base64.b64decode(image["data"]))


def sample(token, tide):
    from repositories.content import assets, shots

    pid, _eid, scene = desk.seed(token, tide)
    shots.set_frame_image(scene[1][0], first_frame_image="")
    for kind, name, image in (
        ("character", "岑听澜", 3),
        ("scene", "暮色海岸", 0),
        ("prop", "潮汐盘", 2),
    ):
        asset = bc.api(
            f"/api/projects/{pid}/assets",
            token,
            "POST",
            {
                "kind": kind,
                "name": name,
                "scope": "project",
                "summary": "海岸六镜",
                "aliases": [],
                "tags": [],
                "consistency_prompt": "夕阳逆光，海面薄雾",
            },
        )
        assets.add_image(asset["id"], f"shots/{pid}/frame-{image}.png")
    bc.api(
        f"/api/projects/{pid}/documents",
        token,
        "POST",
        {
            "kind": "novel",
            "title": "潮汐异动",
            "content": "海风忽然停了。岑听澜低头望向潮汐盘，一线微光正沿着刻痕游走。",
        },
    )


RECORD = (
    bc.FORM_RECORDER
    + """
window.calls=[];
const realFetch=window.fetch;
window.fetch=(input,init)=>{
  const path=new URL(input.url||input,location.href).pathname;
  if ((init?.method||'GET')!=='GET') window.calls.push(path);
  if (path==='/api/jobs' && init?.method==='POST') throw Error('验收不得创建生成任务');
  return realFetch(input,init);
};
"""
)
METRICS = """(()=>{
 const root=q('#view-root');
 const rect=el=>el.getBoundingClientRect();
 const over=[...root.querySelectorAll('button,input,textarea,select')].filter(el=>{
   if (!el.getClientRects().length || el.closest('.drawer,.modal,dialog,[hidden],[inert]')) return false;
   const r=rect(el);
   if (r.width<2 || (r.left>=-1 && r.right<=innerWidth+1)) return false;
   for(let parent=el.parentElement;parent && parent!==root;parent=parent.parentElement)
     if(['scroll','auto'].includes(getComputedStyle(parent).overflowX)) return false;
   return true;
 }).map(el=>[el.id||el.className,el.textContent.trim().slice(0,24),Math.round(rect(el).right)]);
 // 隐式第二列能把标签挤到输入框下方，同时整页不溢出。单列必须逐项检查。
 const stacked=innerWidth<=640?[...root.querySelectorAll('.lib-studio .form-grid > label[for^="as-f-"]')]
   .filter(label=>label.getClientRects().length).filter(label=>{
     const input=label.control;
     if(!input) return true;
     return rect(label).bottom>rect(input).top+1 || Math.abs(rect(input).width-label.parentElement.clientWidth)>1;
   }).map(label=>label.htmlFor):[];
 const media=root.querySelector('img,.lib-still,#doc-text');
 return {screen:[innerWidth,innerHeight],over,fieldOverlaps:stacked,
   spill:Math.max(0,root.scrollWidth-root.clientWidth,document.documentElement.scrollWidth-innerWidth),
   mediaTop:media?Math.round(rect(media).top):null,errors:window.__errs};
})()"""
WIDTHS = [
    320,
    350,
    375,
    390,
    412,
    480,
    540,
    600,
    640,
    660,
    710,
    759,
    760,
    761,
    780,
    812,
    820,
    834,
    859,
    860,
    861,
    900,
    919,
    920,
    921,
    960,
    1024,
    1079,
    1080,
    1081,
    1120,
    1194,
    1280,
    1366,
    1440,
    1920,
    2560,
]


def route(c, module, sub):
    c.eval(NAVIGATE + "(" + json.dumps(module) + "," + json.dumps({"sub": sub}) + ")")
    wait(c, f"document.body.dataset.view==='{module}'")
    time.sleep(0.32)


def drag_horizontal(c, start, end, y):
    # 模拟按住、平拖、停稳、抬手。瞬时发送大幅位移会被浏览器识别为甩动。
    for i in range(6):
        c.cmd(
            "Input.dispatchTouchEvent",
            type="touchStart" if i == 0 else "touchMove",
            touchPoints=[{"x": start + (end - start) * i / 5, "y": y, "id": 1}],
        )
        time.sleep(.05)
    time.sleep(.2)
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])


def touch_control(c, selector):
    """滚动结束后由 Chromium 发出一次触屏点按，同时核对真实事件和命中元素。"""
    point = c.eval("""(async selector=>{
        const el=q(selector);
        if(!visible(el)) return null;
        el.scrollIntoView({block:'nearest',behavior:'instant'});
        const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
        await frame();
        await frame();
        const r=el.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        if(!el.contains(document.elementFromPoint(x,y))) return null;
        window.tapLog=[];
        for(const type of ['pointerdown','pointerup','click']) {
            document.addEventListener(type,e=>tapLog.push([type,e.pointerType,e.isTrusted,
                el.contains(e.target),e.target.tagName,e.clientX,e.clientY]),{once:true,capture:true});
        }
        return {x,y};
    })(""" + json.dumps(selector) + ")")
    assert point, ("触控不可达", selector)
    c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[dict(point, id=2)])
    time.sleep(.09)
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert bc.wait_for(c, """tapLog.map(e=>e[0]).join()==='pointerdown,pointerup,click' && tapLog.every(
        ([,pointer,trusted,hit])=>pointer==='touch' && trusted && hit)""") is True, (
        selector, point, c.eval("tapLog")
    )


def hover(c, selector):
    point = c.eval("""(selector=>{
        const el=q(selector), r=el.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
        return el.contains(document.elementFromPoint(x,y)) ? [x,y] : null;
    })(""" + json.dumps(selector) + ")")
    assert point, ("鼠标无法命中", selector)
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=point[0], y=point[1])
    wait(c, f"q({json.dumps(selector)}).matches(':hover')")


def check_directory_actions(c):
    # 两个工作区均从首集第一份稿件开始，同集第二份用来检查后续条目的位移。
    layout = """(()=> {
        const row=q('.doc-tree-row.on'), group=row.closest('.doc-group-wrap').querySelector('.doc-group');
        return [group, group.querySelector('.doc-group-title'), row, row.querySelector('.doc-tree-title'),
            row.nextElementSibling].map(el=>[el.offsetLeft,el.offsetTop,el.offsetWidth,el.offsetHeight]);
    })()"""
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
    hidden = """!matchMedia('(hover:hover) and (pointer:fine)').matches ||
        qa('.doc-tree-row.on button,.np-current .doc-group-del').every(el=>
            getComputedStyle(el).opacity==='0' && getComputedStyle(el).pointerEvents==='none')"""
    assert c.eval(hidden)
    initial = c.eval(layout)
    assert initial[2][3] > 0 and c.eval("q('.doc-tree-row.on').nextElementSibling.matches('[data-doc]')")
    buttons = """(selector=>qa(selector).every(el=>visible(el) &&
        getComputedStyle(el).opacity==='1' && getComputedStyle(el).pointerEvents!=='none'))"""
    for target, actions in [
        ('.doc-tree-row.on .doc-tree-title', '.doc-tree-row.on button'),
        ('.np-current .doc-group-title', '.np-current .doc-group-del'),
    ]:
        hover(c, target)
        assert c.eval(layout) == initial, ("目录悬停位置稳定", target, initial, c.eval(layout))
        assert c.eval(f"q('{actions}') && {buttons}('{actions}')"), actions
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)
    c.eval("q('.doc-tree-row.on').focus()")
    key(c, "Tab", 9)
    assert c.eval("document.activeElement===q('.doc-tree-row.on .doc-row-rename')") and c.eval(
        f"{buttons}('.doc-tree-row.on button')"
    )
    assert c.eval(layout) == initial, ("目录聚焦位置稳定", initial, c.eval(layout))
    c.eval("document.activeElement.blur()")
    assert c.eval(hidden) and c.eval(layout) == initial
    print("通过 目录悬停、Tab 编辑与离开不挤动标题和下一行", flush=True)


def tap(c, selector):
    point = c.eval(
        """(async selector=>{
      const el=q(selector);
      if(!visible(el)) return null;
      el.scrollIntoView({block:'center',behavior:'instant'});
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
      const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
      return el.contains(document.elementFromPoint(x,y))?[x,y]:null;
    })("""
        + json.dumps(selector)
        + ")"
    )
    if not point:
        raise AssertionError("触控不可达 " + selector)
    c.cmd(
        "Input.dispatchTouchEvent",
        type="touchStart",
        touchPoints=[{"x": point[0], "y": point[1], "id": 1}],
    )
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    time.sleep(0.12)


def type_text(c, selector, value):
    tap(c, selector)
    wait(c, f"document.activeElement===q('{selector}')")
    c.cmd("Input.insertText", text=value)
    time.sleep(0.2)


def key(c, name, code):
    for action in ("keyDown", "keyUp"):
        c.cmd(
            "Input.dispatchKeyEvent",
            type=action,
            key=name,
            code=name,
            windowsVirtualKeyCode=code,
        )


def run(c, out, data):
    theme = "day"

    def record(name):
        wait(c, "!window.__errs.length")
        data["actions"].append(name)
        print("通过", name, flush=True)

    def check(key, widths=WIDTHS):
        rows = []
        data["sweep"][key] = rows
        for w in widths:
            h = 844 if w < 700 else 760
            size(c, w, h, theme)
            row = c.eval(METRICS)
            rows.append(row)
            if (
                row["spill"]
                or row["over"]
                or row["fieldOverlaps"]
                or row["errors"]
                or row["screen"] != [w, h]
            ):
                print("跨断点异常", key, w, str(row)[:240], flush=True)
                data["violations"].append([key, w])
        size(c, 390, 844, theme)
        c.eval("window.scrollTo(0,0)")
        time.sleep(0.15)
        screenshot(c, out, key)

    c.cmd(
        "Emulation.setEmulatedMedia",
        features=[{"name": "prefers-reduced-motion", "value": "reduce"}],
    )
    size(c, 390, 844)
    bc.mc.go(c, bc.BASE + "/#assets")
    check_assets(c, check, record)
    theme = "night"
    check_shots(c, check, record, data, out)
    check_knowledge(c, check, record)
    check_manuscripts(c, check, record)
    data["writes"] = c.eval("window.calls")
    assert "/api/jobs" not in data["writes"]


def check_assets(c, check, record):
    wait(c, "qa('.asset-row').length===3")
    check("assets")
    assert c.eval(
        "!visible(q('[data-complete=incomplete]')) && visible(q('[data-kind=scene]'))"
    )
    filter_button = "[aria-controls=asset-extra-filters]"
    tap(c, filter_button)
    wait(c, "visible(q('[data-complete=incomplete]'))")
    tap(c, "[data-complete=incomplete]")
    wait(c, "q('[data-complete=incomplete]').getAttribute('aria-pressed')==='true'")
    assert c.eval("visible(q('[data-complete=incomplete]'))")
    check("assets-expanded", [320, 390, 834, 1080, 1081])
    tap(c, filter_button)
    wait(
        c,
        "!visible(q('[data-complete=incomplete]')) && visible(q('[data-clear-inline]'))",
    )
    tap(c, "[data-clear-inline]")
    wait(c, "!q('[data-clear-inline]')")
    type_text(c, "#asset-search", "岑听澜")
    wait(
        c, "qa('.asset-row').length===1 && document.activeElement===q('#asset-search')"
    )
    tap(c, "[data-clear-inline]")
    wait(c, "qa('.asset-row').length===3")
    record("资产条件展开、刷新保留与清除，触控搜索保留焦点")
    tap(c, "#asset-batch-toggle")
    tap(c, ".asset-row .asset-title")
    wait(c, "qa('[data-select-asset]:checked').length===1")
    tap(c, "[data-view-mode=grid]")
    wait(
        c,
        "q('.asset-card.is-selected') && qa('[data-select-asset]:checked').length===1",
    )
    tap(c, "#asset-batch-select-shown")
    wait(c, "qa('[data-select-asset]:checked').length===3")
    check("assets-grid", [320, 390, 760, 860, 1081, 1440])
    tap(c, "#asset-batch-clear-sel")
    tap(c, "#asset-batch-toggle")
    wait(c, "!q('[data-select-asset]')")
    record("资产批量选择跨视图保留、全选和取消")
    for sub in [1, 2]:
        route(c, "assets", sub)
        if sub == 1:
            wait(c, "visible(q('#as-f-biography'))")
        check("assets-" + str(sub))


def check_shots(c, check, record, data, out):
    episodes_button = "[aria-controls=shot-episodes]"
    tools_button = "[aria-controls=shot-extra-tools]"
    batch_button = "#shot-batch-media"
    route(c, "writing", 2)
    wait(c, "qa('.lib-still img').length===5")
    check("shots")
    wait(c, "q('.lib-still img').naturalWidth>0")
    assert c.eval(
        "qa('.lib-still img').every(el=>el.loading==='lazy' && new URL(el.src).origin===location.origin)"
    )
    tap(c, episodes_button)
    wait(c, "visible(q('#shot-episodes'))")
    tap(c, episodes_button)
    tap(c, tools_button)
    wait(c, "visible(q('#shot-ref-toggle'))")
    check("shots-tools", [320, 390, 860, 920, 921])
    tap(c, tools_button)
    tap(c, batch_button)
    wait(c, "!q('#batch-media').hidden")
    key(c, "Escape", 27)
    wait(
        c, "q('#batch-media').hidden && document.activeElement===q('#shot-batch-media')"
    )
    record("本地首帧、分集切换入口、分镜工具、批量视频弹窗 Esc 还焦")
    tap(c, ".shot-pick")
    wait(c, "q('#shot-batch-count').textContent.includes('1 镜')")
    c.eval("performance.clearResourceTimings()")
    tap(c, "[data-shot-view=grid]")
    wait(c, "qa('.sb-card').length===6 && qa('.sb-card input:checked').length===1")
    tap(c, ".sb-card:nth-child(2) [data-pick-shot]")
    wait(c, "qa('.sb-card input:checked').length===2")
    check("shots-grid", [320, 390, 760, 860, 920, 921, 1280, 1440])
    data["videos"] = c.eval("""qa('.sb-card video').map(el=>({
      ready:el.readyState, w:el.videoWidth, h:el.videoHeight, preload:el.preload, error:el.error?.message,
      loaded:!!el.currentSrc,top:el.getBoundingClientRect().top, paused:el.paused,
    }))""")
    assert not data["videos"], "故事板不应提前挂载视频"
    assert c.eval("""qa('[data-preview-video]').length===6 &&
       q('.sb-card:first-child .lib-frame-label')?.innerText==='首帧参考' &&
       !q('.sb-card:nth-child(2) .lib-frame-label') &&
       !performance.getEntriesByType('resource').some(r=>r.initiatorType==='video')""")

    def check_player(n):
        tap(c, f".sb-card:nth-child({n}) [data-preview-video]")
        wait(
            c,
            f"""qa('.sb-card video').length===1 &&
            q('.sb-card:nth-child({n}) video')?.videoWidth>0 &&
            q('.sb-card video').currentTime>0 && q('.sb-card video').muted""",
        )

    check_player(1)
    screenshot(c, out, "sample-video")
    c.eval("window.oldPlayer=q('.sb-card video');void 0")
    check_player(2)
    assert c.eval(
        "!oldPlayer.isConnected && !oldPlayer.hasAttribute('src') && oldPlayer.paused"
    )
    # 故意仅让第三镜读到不可用的本机产物路径。恢复原路径后应能重新点播。
    third = ".sb-card:nth-child(3) [data-preview-video]"
    c.eval("""window.testVideo=q('.sb-card:nth-child(3) [data-preview-video]');
        window.realPath=testVideo.dataset.previewVideo;
        testVideo.dataset.previewVideo='/api/jobs/9999999/artifacts/0'""")
    tap(c, third)
    wait(
        c,
        "visible(testVideo) && testVideo.innerText.includes('重试') && !q('.sb-card video')",
    )
    c.eval("testVideo.dataset.previewVideo=realPath")
    check_player(3)
    assert c.eval("testVideo.querySelector('.lib-play-label').textContent==='播放样片'")
    c.eval("window.oldPlayer=q('.sb-card video');void 0")
    tap(c, "[data-shot-view=table]")
    wait(c, "qa('.shot-pick:checked').length===2")
    assert c.eval(
        "!oldPlayer.isConnected && !oldPlayer.hasAttribute('src') && oldPlayer.paused"
    )
    record("六镜进入画廊时视频请求为零，有图、无图、切镜、404 重试与离页释放")
    tap(c, "#shot-batch-clear")
    wait(c, "q('#shot-batch-bar').hidden && !q('.shot-pick:checked')")
    record("分镜表与画廊切换保留已选两镜并可清空")


def check_knowledge(c, check, record):
    route(c, "knowledge", 0)
    check("knowledge")
    type_text(c, "#kn-affix-name", "海岸逆光")
    tap(c, "#kn-affix-save")
    wait(c, "document.activeElement===q('#kn-affix-pos')")
    type_text(c, "#kn-affix-pos", "海面薄雾，落日晚霞")
    tap(c, "#kn-affix-save")
    wait(c, "!!q('[data-affix-edit]')")
    tap(c, "[data-affix-edit]")
    wait(c, "q('#kn-affix-name').value==='海岸逆光' && !!q('#kn-affix-cancel')")
    check("knowledge-edit", [320, 390, 860, 1120, 1440, 2560])
    tap(c, "#kn-affix-cancel")
    wait(c, "!q('#kn-affix-cancel')")
    record("词缀空提示阻止保存，临时库创建、加载编辑、取消")
    for sub in [1, 2, 3, 4]:
        route(c, "knowledge", sub)
        check("knowledge-" + str(sub))


def check_manuscripts(c, check, record):
    docs_button = "[aria-controls=doc-directory]"
    route(c, "writing", 1)
    check("script")
    route(c, "writing", 0)
    wait(c, "visible(q('#doc-text'))")
    check("novel")
    assert c.eval(
        "!visible(q('#doc-directory')) && q('#doc-text').getBoundingClientRect().top<innerHeight"
    )
    type_text(c, "#doc-text", "未保存内容")
    c.eval("""window.editorBefore=q('#doc-text');editorBefore.setSelectionRange(2,5);
       window.beforeText=editorBefore.value; void 0""")
    tap(c, docs_button)
    wait(c, "visible(q('#doc-directory'))")
    wait(c, """['.doc-row-rename','[data-del-doc]'].every(s=>{
        const el=q('#doc-directory '+s);
        return visible(el) && getComputedStyle(el).opacity==='1' && getComputedStyle(el).pointerEvents!=='none';
    })""")
    check("novel-directory", [320, 390, 834, 920, 921, 1080, 1280, 1440])
    tap(c, docs_button)
    wait(c, "!visible(q('#doc-directory'))")
    assert c.eval("""q('#doc-text')===editorBefore && editorBefore.value===beforeText &&
       editorBefore.value.includes('未保存内容') && editorBefore.selectionStart===2 && editorBefore.selectionEnd===5""")
    record("正文编辑后折叠目录与跨宽度往返，节点、草稿、输入选区原样保留")


def digest(frontend):
    h = hashlib.sha256()
    for path in sorted(frontend.rglob("*")):
        if path.is_file():
            h.update(path.relative_to(frontend).as_posix().encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def execute(frontend, out, tide):
    if out:
        out.mkdir(parents=True)
    data = {"sweep": {}, "actions": [], "violations": [], "source": digest(frontend)}
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        sample(token, tide)
        data["browser"] = c.cmd("Browser.getVersion")["product"]
        try:
            run(c, out, data)
        except Exception:
            screenshot(c, out, "failure")
            raise
        finally:
            if out:
                (out / "result.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=2)
                )
    print(
        "断点样本",
        sum(map(len, data["sweep"].values())),
        "问题",
        len(data["violations"]),
    )
    assert not data["violations"], data["violations"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--frontend", type=Path)
    choice.add_argument("--mutation", choices=("players",))
    p.add_argument("--screenshots", type=Path, help="需使用新的目录")
    p.add_argument("--tide", type=Path, help="可选本机六镜目录，默认生成无声固定夹具")
    args = p.parse_args()
    if args.mutation:
        with bc.mutated_frontend(
            "js/views/writing-shot-jobs.js",
            "release();\n    const player = document.createElement('video');",
            "const player = document.createElement('video');",
        ) as frontend:
            try:
                execute(frontend, args.screenshots, args.tide)
            except AssertionError as exc:
                assert "qa('.sb-card video').length===1" in str(exc), exc
                print("已拦截变异 · 切换样片未释放播放器")
            else:
                raise AssertionError("播放器重复挂载未被拦截")
    else:
        execute(args.frontend or bc.mc.H.FRONTEND, args.screenshots, args.tide)


if __name__ == "__main__":
    main()
