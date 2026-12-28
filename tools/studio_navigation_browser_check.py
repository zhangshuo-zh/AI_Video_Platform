"""隔离项目的工作区上下文、文档深链和触屏导航回归。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc


def run(c, token, output, shell):
    def post(url, **data):
        return bc.api(url, token, "POST", data)["id"]

    pid = post("/api/projects", name="潮汐异动 · 顶栏与文档")
    first, second = [
        post(f"/api/projects/{pid}/episodes", title=name) for name in ("海岸六镜", "远潮")
    ]
    doc = post(
        f"/api/projects/{pid}/documents", kind="novel", title="远潮初稿", content="月光洒在潮面。"
    )
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": first})
    js = c.eval

    def wait(expr):
        assert bc.wait_for(c, f"Boolean({expr})") is True, (
            expr,
            js("[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,240)]"),
        )

    def check(label, ok):
        detail = js(
            "[location.hash,document.body.dataset.view,q('#cur-episode').textContent,window.__errs]"
        )
        bc.check(label, bool(ok) and not detail[-1], str(detail))

    def click(sel, *, touch=False):
        point = bc.wait_for(
            c,
            """(() => {
          const el=q(%s);if(!el)return null;
          el.scrollIntoView({block:'nearest',inline:'nearest',behavior:'instant'});
          const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
          return el.contains(document.elementFromPoint(x,y)) ? {x,y}: null;
        })()"""
            % json.dumps(sel),
        )
        assert point, (sel, js("[innerWidth,innerHeight,location.hash]"))
        if touch:
            c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
            c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        else:
            for action in ("mousePressed", "mouseReleased"):
                c.cmd("Input.dispatchMouseEvent", type=action, **point, button="left", clickCount=1)

    bc.viewport(c, 1280, 720)
    c.cmd("Page.navigate", url=bc.BASE + "/#delivery/0")
    wait(f"window.q && q('.ship-desk')?.dataset.episode==='{first}'")
    click("#ep-pick")
    choice = f'#ep-menu [data-id="{second}"]'
    wait("!!q('#ep-menu:not([hidden]) [data-id]')")
    click(choice)
    wait(f"q('.ship-desk')?.dataset.episode==='{second}' || document.body.dataset.view==='writing'")
    wait("q('#cur-episode')?.textContent.includes('2')")
    js("(async()=>{window.contextStore=(await import('/js/store.js')).store})()")
    wait("!contextStore.pendingEpisodeWrite && contextStore.currentEpisodeId===" + str(second))
    saved = bc.api("/api/context", token)
    check(
        "顶栏换集保留交付中心",
        js(f"""location.hash==='#delivery' && document.body.dataset.view==='delivery'
          && q('[data-film-episode]')?.value==='{second}'""")
        and saved["episode_id"] == second,
    )
    bc.capture(c, output, "delivery")
    js("location.hash='#review/0'")
    wait(f"!!q('[data-open-review=\"{doc}\"]')")
    click(f'[data-open-review="{doc}"]')
    wait("!!q('#review-first')")
    address = f"#review/0/adoc-{doc}"
    assert js("location.hash") == address
    bc.mc.reload_document(c, f'[data-open-review="{doc}"]', ignore_cache=False)
    opened = bc.wait_for(c, "!!q('#review-first') || location.hash==='#review/0'")
    check(
        "重载审核文档恢复原版",
        opened is True
        and js(f"""location.hash==='{address}' &&
      q('#review-detail h2')?.textContent==='远潮初稿' && q('tr.sel')?.dataset.reviewDoc==='{doc}'"""),
    )
    bc.capture(c, output, "doc")
    js("location.hash='#review/0/adoc-9007199254740993'")
    wait("location.hash==='#review/0'")
    check("超大文档编号应退回列表", js("!q('#review-detail') && !q('tr[data-review-doc].sel')"))
    if shell:
        check_shell(c, wait, click, check, output)


def check_shell(c, wait, click, check, output):
    bc.viewport(c, 390, 844)
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    wait("!!q('#module-menu')?.offsetWidth")
    check(
        "手机腾出常驻侧栏",
        c.eval("!q('#sidebar').offsetWidth && q('main').offsetWidth>=innerWidth-12"),
    )
    click("#module-menu", touch=True)
    wait("!!q('#module-sheet[open]')")
    bc.capture(c, output, "modules")
    click('#module-sheet [data-v="delivery"]', touch=True)
    wait("!!q('.ship-desk')")
    check("触控导航到交付并关闭面板", c.eval("!q('#module-sheet[open]') && !!q('#sidebar #nav')"))
    click("#module-menu", touch=True)
    wait("!!q('#module-sheet[open]')")
    bc.viewport(c, 1440, 900)
    wait("!q('#module-sheet[open]')")
    check(
        "横向扩窗恢复同一个侧栏",
        c.eval("!!q('#sidebar #nav') && document.querySelectorAll('#nav').length===1"),
    )


MUTATIONS = {
    "episode": (
        "js/router.js",
        "return renderView(currentId, { param: undefined });",
        "return renderView('writing', { param: undefined });",
        "顶栏换集保留交付中心",
    ),
    "doc": (
        "js/app.js",
        "if (reviewDoc && Number.isSafeInteger(Number(reviewDoc[1])))",
        "if (false)",
        "重载审核文档恢复原版",
    ),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--routes-only", action="store_true")
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "0"
    mutation = MUTATIONS.get(args.mutation)
    source = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(args.frontend)
    with (
        source as frontend,
        bc.isolated_browser("window.q=s=>document.querySelector(s)", frontend=frontend) as (
            c,
            token,
        ),
        closing(c.s),
    ):
        run(c, token, args.screenshots, not args.routes_only)
    failed = [name for name, ok, _ in bc.results if not ok]
    assert failed == ([mutation[3]] if mutation else []), failed
    print("反向验证命中" if mutation else "检查通过", len(bc.results), failed)


if __name__ == "__main__":
    main()
