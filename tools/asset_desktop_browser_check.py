"""常规资产中心与资产创作。临时空库、无声固定夹具、桌面 Chrome 双主题。"""

import argparse
import base64
import json
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
from gate_viewport_browser_check import click

SIZES = [
    (1280, 685),
    (1280, 720),
    (1440, 800),
    (1710, 984),
    (2560, 1320),
    (2560, 1440),
    (5120, 2880),
]
MEASURE = """(()=>{
 const r=e=>e.getBoundingClientRect(), pos=s=>r(q(s));
 const rows=qa('.lib-assets .asset-row').map(r);
 if(rows.length){
   return {columns:rows.filter(t=>t.top===rows[0].top).length,
     inView:rows.filter(t=>t.top>=0 && t.bottom<=innerHeight).length,
     height:Math.round(pos('.asset-list').height),
     ordered:rows.every((t,i)=>!i || t.top>rows[i-1].top || t.left>=rows[i-1].right)};
 }
 const fields=qa('.lib-studio [data-as-panel=text] textarea,.lib-studio [data-as-panel=text] input').filter(visible);
 return {inView:fields.filter(e=>r(e).top>=0 && r(e).bottom<=innerHeight).length,
    width:Math.round(pos('#as-f-biography').width),
    firstTop:Math.round(pos('#as-f-biography').top),
    saveBottom:Math.round(pos('[data-save-text]').bottom)};
})()"""


def seed(token):
    from repositories.content import assets

    lib.sample(token, None)
    pid = bc.api("/api/context", token)["project_id"]
    for i in range(33):
        kind, title = [
            ("character", "校对角色"),
            ("scene", "取景地"),
            ("prop", "道具"),
        ][i % 3]
        result = bc.api(
            f"/api/projects/{pid}/assets",
            token,
            "POST",
            {
                "kind": kind,
                "name": title + f" {i + 1:02d}" + ("沿海装备细节" * 6 if i == 0 else ""),
                "summary": "海岸六镜 · 夕阳逆光，海面薄雾",
                "consistency_prompt": "海岸六镜",
                "tags": ["光影关系" + str(k) for k in range(10)] if i == 0 else ["参考"],
                "scope": "project",
            },
        )
        assets.add_image(result["id"], f"shots/{pid}/frame-{i % 6}.png")


def size(c, w, h):
    c.cmd("Input.dispatchMouseEvent", type="mouseMoved", x=320, y=40)
    c.cmd(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=1 if w == 5120 else 2,
        mobile=False,
    )
    c.eval(
        "window.scrollTo(0,0);new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
    )


def verify(c):
    lib.wait(c, "!q('#right-dock.open')")
    info = c.eval(lib.METRICS)
    assert not any(info[k] for k in ("spill", "over", "errors")), info


def actions(c):
    click(c, "#asset-batch-toggle")
    lib.wait(c, "visible(q('[data-select-asset]'))")
    click(c, ".asset-row:nth-child(2) .asset-title")
    lib.wait(c, "qa('[data-select-asset]:checked').length===1")
    chosen = c.eval("q('[data-select-asset]:checked').dataset.selectAsset")
    click(c, "[data-view-mode=grid]")
    lib.wait(c, "!!q('.asset-card.is-selected')")
    assert c.eval("q('[data-select-asset]:checked').dataset.selectAsset") == chosen
    verify(c)
    click(c, "[data-view-mode=list]")
    lib.wait(c, "!!q('.asset-row.is-selected')")
    assert c.eval("q('[data-select-asset]:checked').dataset.selectAsset") == chosen
    click(c, "#asset-batch-clear-sel")
    click(c, "#asset-batch-toggle")
    lib.wait(c, "!q('[data-select-asset]')")


def run(frontend, out, baseline):
    if out:
        out.mkdir(parents=True, exist_ok=True)
    results = []
    with bc.isolated_browser(lib.RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        print(c.cmd("Browser.getVersion")["product"], flush=True)
        for theme in ("day", "night"):
            size(c, *SIZES[0])
            c.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source=f"localStorage.setItem('fv.theme','{theme}')",
            )
            bc.mc.go(c, bc.BASE + "/#assets/0")
            lib.wait(
                c,
                f"document.documentElement.dataset.theme==='{theme}' && qa('.asset-row').length===36",
            )
            # 两列列表与创作表单都依赖桌面输入能力，仅模拟大视口不会启用这组样式。
            desktop = c.eval("""({
                hover: matchMedia('(hover: hover)').matches,
                fine: matchMedia('(pointer: fine)').matches
            })""")
            print(theme, "桌面输入", desktop, flush=True)
            assert desktop["hover"] and desktop["fine"], ("资产桌面验收需要悬停和精确指针", desktop)
            for view in ("list", "studio"):
                if view == "studio":
                    lib.route(c, "assets", 1)
                    lib.wait(c, "visible(q('#as-f-biography'))")
                for w, h in SIZES:
                    size(c, w, h)
                    verify(c)
                    info = c.eval(MEASURE)
                    print(theme, view, w, h, info, flush=True)
                    results.append(dict(theme=theme, view=view, w=w, h=h, **info))
                    if out and h in (685, 1320, 2880):
                        shot = c.cmd("Page.captureScreenshot", format="jpeg", quality=88)
                        (out / f"{theme}-{view}-{w}.jpg").write_bytes(
                            base64.b64decode(shot["data"])
                        )
                    if view == "list":
                        assert info["ordered"], info
                        actions(c)
                    if baseline:
                        continue
                    if view == "list":
                        assert info["columns"] == (2 if w >= 2560 else 1), "资产列表列数"
                        assert info["inView"] >= (16 if w >= 2560 else 4), "资产首屏条数"
                    else:
                        assert info["inView"] >= 6, "资产创作首屏字段"
                        assert info["saveBottom"] <= (h if w >= 2560 else 1030), "资产创作保存距离"
                if view == "studio":
                    click(c, "#as-f-biography")
                    # 两套主题在同一标签页重进。第二轮需先验证上一轮草稿，再选中重写。
                    previous = c.eval("q('#as-f-biography').value")
                    if not baseline:
                        assert previous == ("履历草稿" if theme == "night" else ""), (theme, previous)
                    c.eval("q('#as-f-biography').select()")
                    c.cmd("Input.insertText", text="履历草稿")
                    lib.key(c, "Tab", 9)
                    lib.wait(c, "document.activeElement===q('#as-f-personality')")
                    size(c, *SIZES[0])
                    assert c.eval("q('#as-f-biography').value==='履历草稿'")
                    click(c, "[data-as-tab=image]")
                    lib.wait(c, "visible(q('#as-img-prompt'))")
                    verify(c)
                    click(c, "[data-as-tab=text]")
                    lib.wait(c, "visible(q('#as-f-biography'))")
                    assert c.eval("q('#as-f-biography').value==='履历草稿'")
            assert "/api/jobs" not in c.eval("window.calls")
    if out:
        (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print("通过", len(results), "组桌面资产检查")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--frontend", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--baseline",
        action="store_true",
        help="旧版仅记录布局数值，仍验交互、错误和溢出",
    )
    args = p.parse_args()
    run(args.frontend, args.out, args.baseline)
