"""提交作业弹窗的可视区回归。模拟键盘和浏览器工具栏的几何变化，不操作系统菜单。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import generation_touch_browser_check as touch
import production_browser_check as bc

# 布局宽高、键盘打开后可见高度、页面上移量（CSS px）。
SIZES = (
    (390, 844, 407, 88),
    (834, 1194, 683, 128),
    (1194, 834, 426, 55),
    (844, 390, 166, 42),
    (320, 568, 238, 68),
)
MUTATIONS = {
    "height": (
        "js/ui/generation-jumps.js",
        "fitDialogArea(modal, area);",
        "false;",
        "操作按钮超出可见区",
    ),
    "pan": (
        "js/ui/generation-jumps.js",
        "fitDialogArea(modal, area);",
        "fitDialogArea(modal, {...area, top:0, bottom:area.height});",
        "参数菜单被可见区上边缘遮挡",
    ),
    "focus": (
        "js/ui/generation-jumps.js",
        "rect.bottom > bounds.bottom",
        "false",
        "焦点参数被遮挡",
    ),
    "scroll": (
        "js/ui/generation-jumps.js",
        "previous?.width === area.width",
        "false",
        "地址栏变化抢走手动滚动",
    ),
    "text": (
        "css/generation-touch.css",
        "#job-modal .modal-body :is(input.ctl,textarea,select.ctl,.fv-pick-btn)",
        "#job-modal .gen-form :is(input.ctl,textarea,select.ctl,.fv-pick-btn)",
        "编排侧栏字号小于表单",
    ),
}

PROBE = r"""
const vv = window.visualViewport;
const area = {};
window.resizeArea = (height, top, type='resize', scale=1) => {
  Object.assign(area,{height, offsetTop:top, scale});
  for(const name of Object.keys(area))
    Object.defineProperty(vv,name,{configurable:true,get:()=>area[name]});
  vv.dispatchEvent(new Event(type));
};
// 截图只给可视区外加上遮罩，命中测试不依赖遮罩。
window.shadeArea = on => {
  q('#probe-shade')?.remove();
  if(!on)return;
  const mask = document.createElement('div');
  mask.id='probe-shade';
  mask.style.cssText='position:fixed;inset:0;z-index:2147483647;pointer-events:none;'
      +'border-top:'+vv.offsetTop+'px solid #26303df0;'
      +'border-bottom:'+(innerHeight-vv.height-vv.offsetTop)+'px solid #26303df0;';
  mask.innerHTML='<span style="position:absolute;top:100%;left:10px;color:white">测试遮罩 · 可视区外</span>';
  document.body.append(mask);
};
window.measureArea = selector => {
  const body = q('#job-modal .modal-body').getBoundingClientRect();
  const visible = (sel, field=false) => {
    const e=q(sel),r=e.getBoundingClientRect();
    const top=Math.max(vv.offsetTop,field?body.top:0);
    const bottom=Math.min(vv.offsetTop+vv.height,field?body.bottom:innerHeight);
    return {y:[r.top,r.bottom].map(Math.round),
      visible:r.top>=top-1 && r.bottom<=bottom+1 && !!boxAt(sel)};
  };
  return {area:[vv.offsetTop,vv.offsetTop+vv.height],body:[body.top,body.bottom].map(Math.round),
    target:visible(selector,true),nav:visible('.jm-locator select'),
    submit:visible('#jm-submit'),cancel:visible('#jm-cancel'),
    scroll:[scrollY,q('#job-modal .modal-body').scrollTop,q('#job-modal .gen-form').scrollTop],
    focused:document.activeElement===q(selector),width:innerWidth,height:innerHeight};
};
"""


def exercise(c, token, args):
    touch.seed(c, token)
    js = c.eval
    rows = []
    output = args.output
    if output:
        output.mkdir(exist_ok=True, parents=True)

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8) is True, (expr, js("[location.hash,window.__errs]"))

    def settle():
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")

    def tap(selector):
        pos = js(f"boxAt({json.dumps(selector)})")
        assert pos, selector
        n = js("touchHits")
        c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[pos])
        c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        wait(f"touchHits>{n}")
        settle()

    def area(h, y=0, event="resize", scale=1):
        js(f"resizeArea({h},{y},'{event}',{scale})")
        settle()

    def layout(width, height):
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=height,
            deviceScaleFactor=1,
            mobile=True,
        )

    def observe(tag, selector, size=None):
        row = {"tag": tag, **js(f"measureArea({json.dumps(selector)})")}
        rows.append(row)
        if tag == "keyboard" and output:
            js("shadeArea(true)")
            bc.capture(c, output, f"{w}-{theme}-{tag}", delay=20)
            js("shadeArea(false)")
        assert (row["width"], row["height"]) == (size or (w, h))
        assert row["focused"] and row["scroll"][0] == original_page
        if not args.observe:
            if not all(row[key]["visible"] for key in ("target", "nav", "submit", "cancel")):
                print("遮挡现场", row, flush=True)
            assert row["submit"]["visible"] and row["cancel"]["visible"], "操作按钮超出可见区"
            assert row["nav"]["visible"], "参数菜单被可见区上边缘遮挡"
            assert row["target"]["visible"], "焦点参数被遮挡"
        return row

    for w, h, short, offset in SIZES[:1] if args.mutation else SIZES:
        layout(w, h)
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        theme = "day" if (w in (390, 1194)) != args.invert_theme else "night"
        previous = js("performance.timeOrigin")
        c.cmd("Page.navigate", url=bc.BASE + f"/?area={w}&theme={theme}#generate")
        bc.mc.wait_document(c, "generate", "#gen-new", previous)
        wait("qa('#gen-rows [data-job]').length===12 && visible(q('#gen-new'))")
        assert js("document.documentElement.dataset.theme") == theme
        js("q('#gen-new').scrollIntoView({block:'center'})")
        settle()
        tap("#gen-new")
        wait("visible(q('#jm-params [data-param=seed]'))")
        wait(
            "q('#job-modal').getAnimations({subtree:true}).every(a=>a.playState!=='running'||a.effect.getTiming().iterations===Infinity)"
        )
        assert js("q('#job-modal').classList.contains('gp-modal')") == args.plan
        if args.plan:
            wait("qa('[data-gp-edit]').length===6")
            sizes = js("""['#gp-episode','#gp-search','#gp-target','#gp-name'].map(id=>
                parseFloat(getComputedStyle(q(id)).fontSize))""")
            print("分集、搜索、用途、预设名字号", sizes, flush=True)
            if not args.observe:
                assert min(sizes) >= 16, "编排侧栏字号小于表单"
        original_page = js("scrollY")
        # 模拟原生菜单返回选项，随后用浏览器输入法事件编辑。系统菜单绘制须另用设备检查。
        seed = "#jm-params [data-param=seed]"
        js("setValue('.jm-locator select','param:seed')")
        settle()
        first = observe("locator", seed)
        assert js("q('.jm-locator select').value===''")
        js("q('[data-param=seed]').select()")
        c.cmd("Input.insertText", text="121104")
        area(short)
        keyboard = observe("keyboard", seed)
        area(short, offset, "scroll")
        shifted = observe("panned", seed)
        area(short, offset, "scroll")
        assert observe("stable", seed)["scroll"] == shifted["scroll"], "相同视口重复跳动"
        if w in (390, 834):
            layout(h, w)
            area(166 if w == 390 else 426, 42)
            observe("rotated", seed, (h, w))
            layout(w, h)
            area(short, offset)
            observe("upright", seed)
        area(h)
        observe("restored", seed)
        assert js("q('[data-param=seed]').value==='121104'")
        if w == 390:
            js("q('#job-modal .modal-body').scrollTop=0")
            settle()
            assert js(
                "document.activeElement===q('[data-param=seed]') && !boxAt('[data-param=seed]')"
            )
            area(h - 44)
            assert js("q('#job-modal .modal-body').scrollTop === 0"), "地址栏变化抢走手动滚动"
            area(h)
        tap("[data-jump=prompt]")
        c.cmd("Input.insertText", text="测试提示词")
        area(short, offset)
        observe("prompt", "#jm-prompt")
        area(h)
        observe("expanded", "#jm-prompt")
        if w in (844, 320) and not args.observe:
            previous = None
            for height in (316, 300, 298, 238, short, 288, 304, h):
                area(height)
                step = observe("transition", "#jm-prompt")
                if height == 298:
                    assert abs(previous["target"]["y"][0] - step["target"]["y"][0]) <= 4, (
                        "键盘动画布局跳动"
                    )
                previous = step
        # 菜单取消只失焦，不发送 change。地址栏高度往复时保持选项和滚动位置。
        js("q('.jm-locator select').focus({preventScroll:true})")
        settle()
        before = js("measureArea('#jm-prompt').scroll")
        area(h - 44)
        area(h)
        js("q('.jm-locator select').blur()")
        settle()
        assert js("measureArea('#jm-prompt').scroll") == before, "菜单取消后丢失滚动位置"
        assert js(
            "q('#jm-prompt').value.includes('测试提示词') && q('[data-param=seed]').value==='121104'"
        )
        # 页面缩放的视觉窗口不应反向改变模态框布局。
        reference = js("q('#job-modal .modal-box').offsetHeight")
        area(short, offset, scale=2)
        assert js("q('#job-modal .modal-box').offsetHeight") == reference, "缩放触发错误压缩"
        area(h)
        tap("#jm-cancel")
        wait("q('#job-modal').hidden")
        if w == 390:
            area(short, offset)
            tap("#gen-new")
            wait(
                "visible(q('#jm-params [data-param=seed]')) && q('#job-modal').getAnimations({subtree:true}).every(a=>a.playState!=='running'||a.effect.getTiming().iterations===Infinity)"
            )
            js("setValue('.jm-locator select','param:seed')")
            settle()
            observe("reopened", seed)
            tap("#jm-cancel")
            wait("q('#job-modal').hidden")
            area(h)
        assert not js("unexpectedWrites") and not js("__errs"), js("[unexpectedWrites,__errs]")
        print(w, theme, first["target"], keyboard["target"], keyboard["submit"], flush=True)
    if output:
        (output / "measurements.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))


def main():
    if not __debug__:
        raise SystemExit("必须启用断言")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--output", type=Path)
    p.add_argument("--invert-theme", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--observe", type=Path, help="只采集旧版可视区遮挡，不能用于验收")
    group.add_argument("--mutation", choices=MUTATIONS)
    args = p.parse_args()
    if args.mutation == "text":
        args.plan = True
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(args.plan))
    )
    patch = (
        bc.mutated_frontend(*MUTATIONS[args.mutation][:3])
        if args.mutation
        else nullcontext(args.observe)
    )
    with (
        patch as frontend,
        bc.isolated_browser(bc.FORM_RECORDER + touch.RECORDER + PROBE, frontend=frontend) as (
            c,
            token,
        ),
        closing(c.s),
    ):
        if args.mutation:
            path, original, replacement, _ = MUTATIONS[args.mutation]
            changed = (frontend / path).read_text()
            assert original not in changed and replacement in changed
        try:
            exercise(c, token, args)
        except AssertionError as exc:
            if not args.mutation or str(exc) != MUTATIONS[args.mutation][3]:
                raise
            print("已按预期拦截", exc)
        else:
            assert not args.mutation, "未拦截变异"
            print("只记录旧版几何数据" if args.observe else "通过")


if __name__ == "__main__":
    main()
