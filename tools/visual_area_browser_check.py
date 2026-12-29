"""在临时数据库的真实页面回放键盘、工具栏与可见视口平移，不能替代实体输入法。

--screens 输出带标记的遮挡图与几何记录。--baseline --frontend 仅采集旧版对照。
--mutations 先用静态副本逐条反向验证，再以未改动版本执行所有场景。
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import parameter_touch_browser_check as params
import production_browser_check as bc
import production_cost_browser_check as cost
import shot_desk_browser_check as desk

# 只替代浏览器上报的几何值。页面布局、焦点、输入、点击和滚动均由浏览器完成。
RECORDER = (
    params.RECORDER
    + """
window.vv = visualViewport;
window.geometry = async (height, top, type='resize') => {
 for (const [k,v] of Object.entries({height,offsetTop:top})){
   if(height) Object.defineProperty(vv,k,{value:v,configurable:true});
   else delete vv[k];
 }
 vv.dispatchEvent(new Event(type));
 await settle(); await settle();
 return true;
};
window.metrics = el => {
 const r=el.getBoundingClientRect(),top=vv.offsetTop,bottom=top+vv.height;
 const body=el.closest('.modal-body,dialog');
 const box=body?.getBoundingClientRect();
 const clipTop=Math.max(top,box?.top??0);
 const clipBottom=Math.min(bottom,box?.bottom??innerHeight);
 const visible=r.top>=clipTop-1 && r.bottom<=clipBottom+1 && hit(el);
 return {top,bottom,y:Math.round(r.y),end:Math.round(r.bottom),
   clipTop,clipBottom,scroll:Math.round(scrollY),inner:body?.scrollTop??0,
   focus:el===document.activeElement,hit:hit(el),visible,font:parseFloat(getComputedStyle(el).fontSize)};
};
window.shade = on => {
 document.querySelectorAll('.qa-mask').forEach(s=>s.remove());
 if(!on)return;
 for(const [side,height] of [['top',vv.offsetTop],['bottom',innerHeight-vv.height-vv.offsetTop]]){
  if(height<1)continue;
  const s=document.createElement('div');s.className='qa-mask';
  s.style.cssText='pointer-events:none;position:fixed;left:0;right:0;'+side+':0;height:'+height+
   'px;z-index:2147483647;display:grid;place-items:center;overflow:hidden;color:#fff;background:#15202dd9;font:14px system-ui';
  if(height>30)s.textContent='模拟遮挡 · '+height+' px';
  (q('dialog[open]')||document.body).append(s);
 }
};
"""
)
CASES = [
    (390, 844, 346, 92),
    (834, 1194, 558, 105),
    (844, 390, 174, 62),
    (1194, 834, 365, 86),
    (320, 568, 227, 72),
]
TARGETS = {
    "secret": "[data-sv-input]",
    "paths": '[data-rp-input="FASTVIDEO_RIFE_WEIGHTS"]',
    "shot": "#sw-review-note",
    "review": "#job-review-note",
    "cost": "#pcost-rate",
}


def load(c, name, token, folder):
    # 两个设置场景共用定位控件，不能让上一个场景的节点提前满足断言。
    previous = c.eval("performance.timeOrigin")
    if name in ("paths", "secret"):
        c.cmd("Page.navigate", url=bc.BASE + f"/?case={name}#system-config/2")
        bc.mc.wait_document(c, "system-config/2", "[data-sv-edit]", previous)
        assert bc.wait_for(c, "visible(q('[data-sv-edit]'))") is True
        if name == "secret":
            c.eval("q('[data-sv-edit]').click()")
            c.eval("Promise.all(q('.sv-dialog').getAnimations().map(a=>a.finished)).then(settle)")
    elif name == "review":
        job = desk.seed(token)[0][1]
        c.cmd("Page.navigate", url=bc.BASE + f"/?case=review#review/1/a{job}")
        bc.mc.wait_document(c, "review", "#job-review-note", previous)
        assert bc.wait_for(c, "q('[data-rv-screen] video')?.readyState>=2") is True
    elif name == "shot":
        shots = desk.seed(token)
        c.cmd("Page.navigate", url=bc.BASE + f"/?case=shot#shot/0/a{shots[0][0]}")
        bc.mc.wait_document(c, "shot", "#sw-review-target video", previous)
        assert bc.wait_for(c, "q('#sw-review-target video')?.readyState>=2") is True, c.eval(
            "[location.hash,__errs,problem,document.body.innerText.slice(-330)]"
        )
    else:
        cost.seed(token, folder, None)
        c.cmd("Page.navigate", url=bc.BASE + "/?case=cost#production")
        bc.mc.wait_document(c, "production", "#pb-production-cost", previous)
        assert bc.wait_for(c, "visible(q('#pb-tools-toggle'))")
        c.eval("q('#pb-tools-toggle').click()")
        assert bc.wait_for(c, "visible(q('#pb-production-cost'))") is True
        c.eval("q('#pb-production-cost').click()")
    assert bc.wait_for(c, f"visible(q('{TARGETS[name]}'))"), (name, c.eval("window.__errs"))
    c.eval("document.fonts.ready.then(settle)")
    c.eval(f"window.field=q('{TARGETS[name]}');settle()")


def check(c, name, size, out):
    width, height, short, offset = size
    bc.viewport(c, width, height)
    js = c.eval
    js("settle().then(settle)")
    js(
        """field.blur();field.value='';field.scrollIntoView({block:'center',behavior:'instant'});settle()"""
    )
    point = js("""(()=>{const r=field.getBoundingClientRect();taps.length=0;
              return {x:r.left+r.width/2,y:r.top+r.height/2}})()""")
    assert js("hit(field)"), (name, width, "setup", js("metrics(field)"))
    c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert bc.wait_for(c, "taps.length===1 && taps[0]===field && document.activeElement===field"), (
        name,
        width,
        "focus",
    )
    text = {
        "secret": "qa-local-sample",
        "paths": "/draft/path",
        "shot": "逐镜核对",
        "review": "审核意见",
        "cost": "12.8",
    }[name]
    c.cmd("Input.insertText", text=text)
    js("settle()")
    record = {"name": name, "width": width, "height": height}

    def sample(stage):
        a = js("metrics(field)")
        assert a["focus"] and js("field.value") == text, (name, width, stage, "草稿")
        assert js("document.documentElement.scrollWidth<=innerWidth+1"), (name, width, "horizontal")
        record[stage] = a
        if out and stage in ("small", "shift", "return") and width in (390, 844, 834):
            js("shade(true)")
            bc.capture(c, out, f"{name}-{width}-{stage}", delay=30)
            js("shade(false)")

    sample("start")
    for h in (height - 42, height - 70, height - 42, height):
        js(f"geometry({h},0)")
    sample("toolbar")
    for h in ((height + short) // 2, short):
        js(f"geometry({h},0)")
    sample("small")
    if name in ("shot", "secret", "review"):
        record["action"] = js(
            """metrics(q('.sv-dialog [data-act=cancel], .sd-decisions [data-jsign=returned], .rv-check [data-jsign=returned]'))"""
        )
    js(f"geometry({short},{offset},'scroll')")
    sample("pan")
    js(f"geometry({short},{min(short + 16, height - short - 10)},'scroll')")
    sample("shift")
    js(f"geometry({short},0,'scroll')")
    sample("back")
    js(
        "vv.dispatchEvent(new Event('scroll'));vv.dispatchEvent(new Event('resize'));settle().then(settle)"
    )
    sample("stable")
    js("geometry(0,0)")
    sample("return")
    if name in ("shot", "paths", "review"):
        js(f"geometry({short},0)")
        js("window.scrollTo(0,0); settle()")
        assert js("field.getBoundingClientRect().top>vv.height"), (
            name,
            width,
            "move-away",
            js("metrics(field)"),
        )
        js(f"geometry({short - 18},0)")
        record["manual"] = js("scrollY")
        js("geometry(0,0)")
    js("field.blur();settle()")
    assert js("field.value") == text
    assert not js("window.__errs.length || problem.length || puts.length"), js(
        "[window.__errs,problem,puts]"
    )
    return record


MUTATIONS = (
    (
        "paths",
        "js/ui/visual-area.js",
        "view?.addEventListener('scroll', schedule);",
        "",
        "paths shift",
    ),
    ("shot", "js/views/review-checklist.js", "if (follow) revealField", "if (false) revealField", "shot small"),
    ("shot", "js/views/review-checklist.js", "if (follow) revealField", "if (true) revealField", "shot manual"),
    ("cost", "js/production-cost.js", "fitDialogArea(modal, area);", "", "cost shift"),
    ("secret", "js/ui/parameter-locator.js", "fitDialogArea(host, area);", "", "secret small"),
    (
        "secret",
        "js/ui/parameter-locator.js",
        "actions: current.nextElementSibling",
        "actions: null",
        "secret actions",
    ),
)


def verify(row):
    name = row["name"]
    for stage in ("start", "toolbar", "small", "pan", "shift", "back", "stable", "return"):
        assert row[stage]["visible"], f"{name} {stage}"
    if "action" in row:
        assert row["action"]["visible"], f"{name} actions"
    assert row["start"]["font"] >= 16, f"{name} font"
    assert abs(row["toolbar"]["y"] - row["start"]["y"]) <= 1, f"{name} toolbar"
    assert row["stable"] == row["back"], f"{name} stable"
    assert not row.get("manual"), f"{name} manual"


def reverse():
    for name, path, old, new, reason in MUTATIONS:
        with bc.mutated_frontend(path, old, new) as front:
            assert old not in (front / path).read_text()
            proc = subprocess.run(
                [sys.executable, "-B", __file__, "--frontend", str(front), "--module", name],
                check=False, capture_output=True,
                text=True,
                timeout=130,
            )
            assert proc.returncode and proc.stderr.rstrip().endswith("AssertionError: " + reason), (
                name,
                reason,
                proc.stderr,
            )
            print("拦截", reason, flush=True)


def run(args):
    out = args.screens
    if out:
        out.mkdir(exist_ok=True, parents=True)
    rows = []
    with (
        TemporaryDirectory() as tmp,
        bc.isolated_browser(RECORDER, frontend=args.frontend) as (c, token),
    ):
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source=f"localStorage.setItem('fv.theme','{args.theme}')",
        )
        for name in [args.module] if args.module else TARGETS:
            bc.viewport(c, 390, 844)
            load(c, name, token, Path(tmp))
            assert c.eval("document.documentElement.dataset.theme") == args.theme
            for size in CASES:
                row = check(c, name, size, out)
                rows.append(row)
                if not args.baseline:
                    verify(row)
                print(
                    name,
                    size[0],
                    [
                        (k, row[k]["y"], row[k]["end"], row[k]["visible"])
                        for k in ("start", "small", "pan", "shift", "back", "return")
                    ],
                    flush=True,
                )
                if out:
                    (out / "rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))
            if name == "secret":
                c.eval("q('.sv-dialog [data-act=cancel]').click()")
                assert c.eval("!q('.sv-dialog')&&!field.value&&!puts.length")
    return rows


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不允许关闭断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--frontend", type=Path)
    parser.add_argument("--module", choices=TARGETS)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--theme", choices=("day", "night"), default="day")
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if args.baseline and (not args.frontend or args.mutations):
        parser.error("基线仅用于采集静态快照，必须指定 --frontend 且不能与变异并用")
    if args.mutations:
        reverse()
    rows = run(args)
    print("已记录" if args.baseline else "通过", len(rows), args.theme, flush=True)
