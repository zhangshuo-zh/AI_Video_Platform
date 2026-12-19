"""用独立样片核实网页暂停、框选、检查、回放、保存和清空。"""

import argparse
import json
from pathlib import Path

import production_browser_check as bc
from shot_continuity_browser_check import seed

MUTATIONS = {"选框丢失": "局部选框未保存"}


def draw(c, rect):
    geo = c.eval("""(()=>{const a=q('[data-detail-canvas]'); a.scrollIntoView({block:'center'});
                    const r=a.getBoundingClientRect();return [r.left,r.top,r.width,r.height]})()""")
    x, y, w, h = geo
    a, b, dw, dh = rect
    for event, px, py, buttons in [("mousePressed", a, b, 1), ("mouseMoved", a+dw, b+dh, 1),
                                   ("mouseReleased", a+dw, b+dh, 0)]:
        c.cmd("Input.dispatchMouseEvent", type=event, x=x+px*w, y=y+py*h, button="left", buttons=buttons,
              clickCount=1)


def verify(c, token, args):
    from repositories.jobs import jobs
    from repositories.projects import projects

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=40), (expr, c.eval("document.body.innerText.slice(-380)"),
                                                 c.eval("window.__errs"))

    def click(sel):
        c.eval(f"q('{sel}').click()")

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    pid = bc.api("/api/projects", token, "POST", dict(name="镜头细查"))["id"]
    projects.mark_opened(pid)
    for name, kind, rect in [("tide", "prop", (296/640, 86/360, 120/640, 129/360)),
                             ("rain", "outfit", (318/640, 259/374, 79/640, 66/374))]:
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", dict(title=name))["id"]
        bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
        center, register = seed(pid, eid, args.media, name)
        sid = center["id"]
        row = register(center, args.media / (name+"1.mp4"))

        def saved():
            return json.loads(jobs.get(row["id"])["resources_json"])["continuity"]["0"]["detail"]

        c.cmd("Page.navigate", url=bc.BASE+f"/?detail={sid}#shot/0/a{sid}")
        wait("!!q('[data-cross-check]')")
        click("[data-panel=review]")
        c.eval("q('[data-continuity]').open=true;q('.sd-detail-edit').open=true")
        c.eval("window.v=q('#sw-review-target video');v.pause();v.currentTime=1.75")
        wait("v.readyState>=2 && !v.seeking && Math.abs(v.currentTime-1.75)<0.02")
        c.eval(f"q('[data-detail-kind]').value='{kind}';q('[data-detail-dialogue]').value='{int(name=='rain')}'")
        click("[data-detail-grab]")
        wait("q('[data-detail-canvas]').offsetWidth>0")
        draw(c, rect)
        wait("q('[data-detail-boxes]').textContent.includes('1.75')")
        bc.capture(c, out, name+"-selection")
        click("[data-cross-check]")
        wait("!!q('[data-detail-code=identity]')")
        data = saved()
        assert len(data["regions"]) == 1 and data["regions"][0]["kind"] == kind, "局部选框未保存"
        assert abs(data["regions"][0]["x"]-rect[0]) < .01
        checks = data["checks"]
        assert checks[kind]["state"] == "clear", checks[kind]["evidence"]
        assert checks["identity"]["state"] == ("unclear" if name == "tide" else "clear")
        assert ("av_sync" in checks) == (name == "rain")
        c.eval("q('[data-continuity]').open=true")
        if name == "rain" and args.lips:
            assert abs(checks["av_sync"]["lag_ms"]) < 125
            click("[data-detail-listen]")
            wait("q('#sw-review-target video').currentTime>0.7")
        (out/(name+".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2))
        for w in (1360, 390):
            bc.viewport(c, w, 940)
            c.eval("q('[data-detail-code=identity]').scrollIntoView({block:'center'})")
            assert c.eval("q('[data-continuity]').scrollWidth<=q('[data-continuity]').clientWidth+1")
            bc.capture(c, out, name+f"-detail-{w}")
        c.cmd("Emulation.clearDeviceMetricsOverride")
        c.eval(f"q('.sd-detail-edit').open=true;q('[data-detail-kind]').value='{kind}'")
        click("[data-detail-clear]")
        click("[data-cross-check]")
        wait(f"!!q('[data-detail-code=identity]') && !q('[data-detail-code={kind}]')")
        assert saved()["regions"] == []
        assert not c.eval("window.__errs?.length"), c.eval("window.__errs")
        print(name, {k: v["evidence"] for k, v in checks.items()}, "PASS", flush=True)


def main(args, frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER+"\nwindow.q=s=>document.querySelector(s);",
                             frontend=frontend) as (c, token):
        verify(c, token, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--media", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mutation", action="store_true")
    parser.add_argument("--lips", action="store_true", help="macOS 启用真实对白节奏断言")
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/shot-details.js", "regions: [...boxes.values()]", "regions: []") as changed:
            try:
                main(args, changed)
            except AssertionError as exc:
                assert "局部选框未保存" in str(exc), exc
                print("已拦截选框丢失")
            else:
                raise AssertionError("未拦截选框丢失")
    else:
        main(args)
