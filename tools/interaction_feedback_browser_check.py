"""以临时项目验证菜单图标、鼠标和触屏反馈及请求结束顺序。"""

import argparse
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "symbol": (
        "js/views/projects.js",
        'href="#ic-more"',
        'href="#ic-missing"',
        "更多图标",
    ),
    "current": (
        "css/navigation.css",
        "top:24%;height:52%;width:3px",
        "top:24%;height:0;width:3px",
        "当前页标记",
    ),
    "busy": (
        "css/studio-chrome.css",
        "cursor:progress;opacity:1",
        "cursor:default;opacity:1",
        "加载反馈",
    ),
    "disabled": (
        "css/studio.css",
        ".view .btn.primary:not(:disabled){border-color:transparent}",
        ".view .btn.primary:not(:disabled){border-color:transparent} #btn-new-project:disabled:hover{border-color:var(--accent)}",
        "禁用悬停",
    ),
    "restore": (
        "js/util.js",
        "btn.disabled = state.disabled",
        "btn.disabled = false",
        "原禁用状态",
    ),
    "overlap": ("js/util.js", "--state.count === 0", "--state.count <= 1", "请求交错"),
}

PROBE = (
    bc.FORM_RECORDER
    + r"""
window.inspectControl = selector => {
  const e=q(selector), s=getComputedStyle(e), r=e.getBoundingClientRect();
  const a=getComputedStyle(e,'::after');
  return {bg:s.backgroundColor, ink:s.color, line:s.borderColor, shadow:s.boxShadow,
    cursor:s.cursor,animation:s.animationName,paint:s.backgroundImage, transform:s.transform,
    marker:a.display!=='none' && parseFloat(a.height)>0 && a.content!=='none',
    width:r.width, height:r.height, outline:s.outlineStyle};
};
window.inspectMore = () => {
  const b=q('[data-more]'),svg=b.querySelector('svg');
  const href=svg?.querySelector('use')?.getAttribute('href');
  if(!href||href!=='#ic-more'||!document.getElementById(href.slice(1)))return false;
  const i=svg.getBoundingClientRect(),r=b.getBoundingClientRect();
  return svg.getAttribute('aria-hidden')==='true' && !!b.getAttribute('aria-label')
    && i.width===18 && i.height===18 && Math.abs(r.x+r.width/2-i.x-i.width/2)<1
    && Math.abs(r.y+r.height/2-i.y-i.height/2)<1;
};
window.feedbackView=async id=>{
  const {renderView}=await import('/js/router.js');
  if(!await renderView(id,{}))throw Error(id);
  await document.fonts.ready;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  return document.body.dataset.view;
};
window.startBusy=async()=>{
  const {withBusy}=await import('/js/util.js');
  const btn=q('#btn-new-project'), icon=q('[data-more]');
  const old=btn.textContent,child=icon.firstChild;
  let resolve,reject,unlock;
  const first=withBusy(btn,'新建中…',()=>new Promise(r=>resolve=r));
  const second=withBusy(btn,'新建中…',()=>new Promise((_,r)=>reject=r)).catch(e=>e.message);
  const menu=withBusy(icon,'请稍候…',()=>new Promise(r=>unlock=r));
  window.finishBusy=async()=>{
    resolve(); await first;
    const overlap=btn.disabled && btn.getAttribute('aria-busy')==='true' && btn.textContent==='新建中…';
    reject(new Error('fixture')); unlock(); await menu;
    const restored=await second==='fixture' && !btn.disabled && !btn.hasAttribute('aria-busy')
      && btn.textContent===old && !icon.disabled && icon.firstChild===child && !icon.hasAttribute('aria-busy');
    btn.disabled=true;
    await withBusy(btn,'读取中…',async()=>{});
    const disabled=btn.disabled;btn.disabled=false;
    return {overlap,restored,disabled};
  };
  return btn.disabled && icon.disabled && icon.firstChild===child;
};
"""
)


def check(c, token, screens):
    js = c.eval
    failures = set()

    def expect(ok, msg):
        if not ok:
            failures.add(msg)

    def wait():
        js("""(async()=>{
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
          await Promise.allSettled(document.getAnimations().filter(a=>{
            const t=a.effect?.getTiming();return t?.iterations===1 && t.duration<500;
          }).map(a=>a.finished))
        })()""")

    def state(selector):
        return js(f"inspectControl('{selector}')")

    def at(selector):
        return js(f"""(()=>{{const e=q('{selector}');e.scrollIntoView({{block:'center',behavior:'instant'}});
        const r=e.getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}}}})()""")

    def move(point):
        c.cmd("Input.dispatchMouseEvent", type="mouseMoved", **point)
        wait()

    def mouse(event, point):
        c.cmd(
            "Input.dispatchMouseEvent", type=event, button="left", clickCount=1, **point
        )
        wait()

    p = bc.api("/api/projects", token, "POST", {"name": "清晨 · 交互检查"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": p})
    bc.viewport(c, 1440, 900)
    bc.mc.go(c, bc.BASE + "/#production")
    assert bc.wait_for(c, "!!q('#nav .nav-item[aria-current]')")
    for theme in ("day", "night"):
        bc.viewport(c, 1440, 900)
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=False)
        js(f"document.documentElement.dataset.theme='{theme}'")
        assert js("feedbackView('production')") == "production"
        wait()
        hit = at("#nav .nav-item[data-v=assets]")
        move(hit)
        selected = state("#nav .nav-item[aria-current]")
        hovered = state("#nav .nav-item[data-v=assets]")
        expect(selected["marker"], "当前页标记")
        expect(selected["bg"] != hovered["bg"], "悬停区分")
        bc.capture(c, screens, theme + "-hover", 0)
        mouse("mousePressed", hit)
        expect(
            state("#nav .nav-item[data-v=assets]")["shadow"] != hovered["shadow"],
            "按下反馈",
        )
        bc.capture(c, screens, theme + "-press", 0)
        mouse("mouseReleased", hit)
        assert bc.wait_for(c, "!!q('[data-v=assets][aria-current]')")
        wait()
        move(at(".sub-chip:not([aria-current])"))
        expect(
            state(".sub-chip[aria-current]")["bg"] != state(".sub-chip:hover")["bg"],
            "子页悬停",
        )
        bc.capture(c, screens, theme + "-sub", 0)
        assert js("feedbackView('projects')") == "projects"
        assert bc.wait_for(c, "!!q('[data-more]')")
        wait()
        expect(js("inspectMore()"), "更多图标")
        b = at("[data-more]")
        move(b)
        mouse("mousePressed", b)
        mouse("mouseReleased", b)
        assert bc.wait_for(c, "q('[data-more]').getAttribute('aria-expanded')==='true'")
        bc.capture(c, screens, theme + "-open", 0)
        for event in ["keyDown", "keyUp"]:
            c.cmd(
                "Input.dispatchKeyEvent",
                type=event,
                key="Escape",
                code="Escape",
                windowsVirtualKeyCode=27,
            )
        assert bc.wait_for(
            c,
            "document.activeElement===q('[data-more]') && !q('[data-more][aria-expanded=true]')",
        )
        expect(state("[data-more]")["outline"] != "none", "键盘焦点")
        move({"x": 8, "y": 8})
        js("q('#btn-new-project').disabled=true")
        wait()
        disabled = state("#btn-new-project")
        move(at("#btn-new-project"))
        after = state("#btn-new-project")
        if disabled != after:
            print(
                "禁用差异",
                {k: (v, after[k]) for k, v in disabled.items() if v != after[k]},
                flush=True,
            )
        expect(disabled == after and disabled["cursor"] != "pointer", "禁用悬停")
        bc.capture(c, screens, theme + "-disabled", 0)
        js("q('#btn-new-project').disabled=false")
        expect(js("startBusy()"), "加载内容保留")
        wait()
        for sel in ("#btn-new-project", "[data-more]"):
            busy = state(sel)
            expect(
                busy["cursor"] == "progress"
                and busy["animation"] == "busy-sweep"
                and "gradient" in busy["paint"],
                "加载反馈",
            )
        bc.capture(c, screens, theme + "-busy", 0)
        c.cmd(
            "Emulation.setEmulatedMedia",
            features=[{"name": "prefers-reduced-motion", "value": "reduce"}],
        )
        wait()
        quiet = state("[data-more]")
        expect(
            quiet["animation"] == "none" and "gradient" in quiet["paint"], "减弱动态"
        )
        done = js("finishBusy()")
        expect(done["overlap"], "请求交错")
        expect(done["restored"], "失败恢复")
        expect(done["disabled"], "原禁用状态")
        c.cmd("Emulation.setEmulatedMedia", features=[])
        for w, h in [(390, 844), (820, 1180)]:
            bc.viewport(c, w, h)
            c.cmd("Emulation.setTouchEmulationEnabled", enabled=True)
            assert js("feedbackView('projects')") == "projects"
            wait()
            pt = at("[data-more]")
            wait()
            touch = state("[data-more]")
            expect(js("inspectMore()"), "更多图标")
            expect(min(touch["width"], touch["height"]) >= 38, "触屏更多")
            c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[pt])
            c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
            assert bc.wait_for(c, "!!q('[data-more][aria-expanded=true]')")
            js("document.body.click()")
        assert not js("window.__errs.length"), js("window.__errs")
        print(theme, selected["bg"], hovered["bg"], done, sorted(failures), flush=True)
    return failures


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("门禁需要启用断言")
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutation", choices=MUTATIONS)
    group.add_argument("--frontend", type=Path)
    parser.add_argument("--screens", type=Path)
    args = parser.parse_args()
    change = MUTATIONS.get(args.mutation)
    ctx = bc.mutated_frontend(*change[:3]) if change else nullcontext(args.frontend)
    with (
        ctx as frontend,
        bc.isolated_browser(PROBE, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        result = check(c, token, args.screens)
    assert result == ({change[3]} if change else set()), result
    print("已拦截 " + change[3] if change else "双主题交互反馈通过")
