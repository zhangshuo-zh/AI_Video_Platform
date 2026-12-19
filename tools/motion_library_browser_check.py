"""从原片选段入库，另一镜复用节奏，切换对照方案并验证原始时长。"""

import argparse
from pathlib import Path

import production_browser_check as bc
from shot_continuity_browser_check import seed

MUTATIONS = {"用途丢失": "节奏用途丢失"}


def verify(c, token, args):
    from repositories.content import shots
    from repositories.projects import projects

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=16), (expr, c.eval("document.body.innerText.slice(-380)"),
                                                 c.eval("window.__errs"))

    pid = bc.api("/api/projects", token, "POST", dict(name="动作素材验收"))["id"]
    projects.mark_opened(pid)
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", dict(title="海岸"))["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    source, register = seed(pid, eid, args.media, "tide")
    register(source, args.video)
    target = shots.create(eid, "正面行走后停步", "固定机位，行走后停步", 2, [])["id"]
    sid = source["id"]
    c.cmd("Page.navigate", url=bc.BASE+f"/?motion={sid}#shot/0/a{sid}")
    wait("!!q('#sw-segment')")
    c.eval("q('[data-panel=review]').click();q('#sw-segment').click()")
    wait("!!q('#sr-in')?.value && !q('#sr-save-motion')?.disabled")
    c.eval("""q('.sw-clip-form').open=true;
        q('#sr-in').value=2;q('#sr-out').value=21;
        q('#sr-out').dispatchEvent(new Event('input'));
        q('#sr-cue').value='stop';q('#sr-purpose').value='timing';
        q('#sr-label').value='末步 · 仅取节拍';q('#sr-save-motion').click()""")
    wait("q('.sr-status').textContent.includes('已收藏')")
    url = f"/api/shots/{target}/segment-rework/motions"
    row, = bc.api(url, token)["items"]
    assert row["purpose"] == "timing", "节奏用途丢失"
    assert (row["code"], row["start_frame"], row["end_frame"]) == ("stop", 1, 21)
    c.eval("q('#sr-close').click()")
    c.cmd("Page.navigate", url=bc.BASE+f"/?motion={target}#shot/0/a{target}")
    wait("!!q('[data-motion-shelf]')")
    c.eval("q('[data-motion-shelf]').open=true")
    wait("!!q('[data-time]')")
    assert c.eval("q('#sw-cue').value==='stop' && q('#sw-motion').checked")
    orig = c.eval("q('[data-motion-size]').innerText")
    c.eval("q('[data-time]').click()")
    wait("!q('[data-motion-timing]').hidden && q('[data-motion-video]').readyState>=2")
    assert orig != c.eval("q('[data-motion-size]').innerText")
    args.out.mkdir(exist_ok=True, parents=True)
    for width in (1360, 390):
        bc.viewport(c, width, 940)
        c.eval("q('#sw-video-plan').scrollIntoView({block:'center'})")
        assert c.eval("q('#sw-video-plan').scrollWidth<=q('#sw-video-plan').clientWidth+1")
        bc.capture(c, args.out, f"motion-{width}")
    c.eval("q('[data-motion-timing] button').click()")
    assert orig == c.eval("q('[data-motion-size]').innerText")
    c.eval("q('#sw-route').value='alt';q('#sw-route').dispatchEvent(new Event('change'))")
    assert c.eval("q('[data-motion-preview]').innerText.includes('floating feet')")
    assert "33 帧" in c.eval("q('[data-motion-size]').innerText")
    c.eval("window.confirm=()=>true;q('[data-remove]').click()")
    wait("q('[data-motion-message]').textContent.includes('尚未收藏')")
    assert not bc.api(url, token)["items"]
    assert not c.eval("window.__errs?.length"), c.eval("window.__errs")
    print("PASS 收藏、跨镜回看、节奏带入与恢复、工作流对照、移出、双视口")


def main(args, frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER+"\nwindow.q=s=>document.querySelector(s);",
                             frontend=frontend) as (c, token):
        verify(c, token, args)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--media", type=Path, required=True)
    p.add_argument("--video", type=Path, required=True, help="至少 21 帧的 16fps 开场")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutation", action="store_true")
    args = p.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/segment-rework.js", "purpose: q('#sr-purpose').value",
                                 "purpose: 'review'") as changed:
            try:
                main(args, changed)
            except AssertionError as exc:
                assert "节奏用途丢失" in str(exc), exc
                print("PASS 已拦截节奏用途丢失")
            else:
                raise AssertionError("未拦截节奏用途丢失")
    else:
        main(args)
