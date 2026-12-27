"""隔离项目中的长清单触控回归。用 --before 指向开工前的前端副本，以同一步骤计量旧版。"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from review_permission_browser_check import bc, sample_image

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "app/frontend"
RECORDER = (
    bc.FORM_RECORDER
    + r"""
window.batchResults=[];
const send = window.fetch;
window.fetch = async(input, init) => {
  const path = new URL(input.url || input, location.href).pathname;
  if (init?.method === 'POST' && path === '/api/jobs') throw Error('不得提交任务');
  if (path === '/api/jobs/review-batch' && window.failOnce) {
    window.failOnce = false;
    return Response.json({detail:'模拟签字中断'}, {status:503});
  }
  const res = await send(input, init);
  if (path.endsWith('/job-reviews') && window.stale) {
    const rows = await res.json();
    rows.find(row=>row.job_id===window.stale).base_version='新版本';
    window.stale = null;
    return Response.json(rows);
  }
  if (path === '/api/jobs/review-batch') {
    batchResults.push({request: JSON.parse(init.body), response: await res.clone().json()});
  }
  return res;
};
window.touchClicks = 0;
addEventListener('click', e=>{ if(e.isTrusted) touchClicks++; }, true);
window.point = sel => {
  const el = q(sel);
  if (!visible(el)) return null;
  const r = el.getBoundingClientRect();
  const x=r.left+r.width/2, y=r.top+r.height/2;
  return el.contains(document.elementFromPoint(x,y)) ? [x,y] : null;
};
"""
)
VIEWS = [(390, 844), (834, 1194), (1194, 834), (320, 568), (844, 390)]
MUTATIONS = [
    (
        "js/views/review.js",
        "if (!picked.size || picked.size < pickedBefore) draft.note",
        "if (!picked.size) draft.note",
        "版本变更清空旧备注",
    ),
    (
        "js/views/review.js",
        "batchReceipt(batchRefresh?.response)}${canSign ?",
        "batchReceipt(null)}${canSign ?",
        "刷新后就地查看批签结果",
    ),
    ("css/selection-touch.css", "position:sticky;", "position:static;", "批量栏必须就地可达"),
    (
        "js/views/review.js",
        "draft.note = event.target.value",
        "draft.note = ''",
        "增选时保留本批备注",
    ),
    ("js/ui/selection-tools.js", "items.indexOf(cursor) + 1", "0", "循环定位已选项"),
]


def wait(c, expr):
    assert bc.wait_for(c, f"!!({expr})", timeout=8), (
        expr,
        c.eval("[location.hash,__errs,scrollY]"),
    )


def settle(c):
    c.eval("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")


def escape(c):
    for action in ("keyDown", "keyUp"):
        c.cmd(
            "Input.dispatchKeyEvent",
            type=action,
            key="Escape",
            code="Escape",
            windowsVirtualKeyCode=27,
        )
    settle(c)


def size(c, w, h):
    c.cmd(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=1,
        mobile=w <= 860,
    )
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
    settle(c)


def tap(c, sel):
    key = json.dumps(sel)
    xy = c.eval(f"point({key})")
    assert xy, (
        "触控中心被挡",
        sel,
        c.eval(f"[scrollY,q({key})?.getBoundingClientRect().toJSON(),__errs]"),
    )
    old = c.eval("touchClicks")
    c.cmd(
        "Input.dispatchTouchEvent",
        type="touchStart",
        touchPoints=[{"x": xy[0], "y": xy[1], "id": 1}],
    )
    c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    wait(c, f"touchClicks>{old}")
    settle(c)
    assert c.eval("touchClicks") == old + 1


def reveal(c, sel):
    before = c.eval("scrollY")
    key = json.dumps(sel)
    if not c.eval(f"point({key})"):
        c.eval(f"q({key}).scrollIntoView({{block:'center',behavior:'instant'}})")
        settle(c)
    assert c.eval(f"!!point({key})"), (sel, "滚动后不可达")
    return abs(c.eval("scrollY") - before)


def capture(c, out, key):
    if out:
        png = c.cmd("Page.captureScreenshot", format="png", fromSurface=True)
        (out / f"{key}.png").write_bytes(base64.b64decode(png["data"]))


def seed(token):
    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    pid = post("/api/projects", name="雨霁 · 校对", description="", tags=[])
    eid = post(f"/api/projects/{pid}/episodes", title="第 1 集")
    post(f"/api/projects/{pid}/assets", kind="character", name="云阙")
    for i in range(1, 17):
        post(
            f"/api/episodes/{eid}/shots",
            summary=f"第 {i} 镜 · 雨过江面，回头看向岸边",
            prompt="远景，镜头缓慢推进",
            duration=4,
        )
        sample_image(pid)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    return eid


def route(c, review):
    module, sub = ("review", 1) if review else ("writing", 2)
    c.eval(
        f"(async()=>{{await (await import('/js/router.js')).renderView('{module}',{{sub:{sub},param:undefined}});await document.fonts.ready;window.scrollTo(0,0)}})()"
    )
    wait(
        c, "qa('input[data-pick]').length===16" if review else "qa('[data-pick-shot]').length===16"
    )
    settle(c)


def flow(c, token, eid, review, w, h, old, out, theme):
    route(c, review)
    for _ in range(3):
        if not c.eval("!!point('.toast-item:not(.toast-out) .toast-x')"):
            break
        tap(c, ".toast-item:not(.toast-out) .toast-x")
    wait(c, "!q('.toast-item')")
    key = f"{w}-{theme}-" + ("review" if review else "shots")
    attr = "data-pick" if review else "data-pick-shot"
    field = "#batch-review-note" if review else "#shot-batch-style"
    ids = c.eval(f"qa('input[{attr}]').map(b=>+b.getAttribute('{attr}'))")
    choices = [ids[13], ids[14]]
    a, b = [f'input[{attr}="{num}"]' for num in choices]
    value = f"烟雨 {w} {theme}"

    def select(row):
        c.eval(f"window.previous=q('{row}');void 0")
        tap(c, row)
        # 原布局用整页重挂表示完成。新版只有拉回队列并核过版本后才同步勾选和签字工具栏。
        ready = "!previous.isConnected" if old else "!q('[data-rq-verifying]') && !!q('#batch-review-note')"
        wait(c, f"q('{row}')?.checked" + (f" && {ready}" if review else ""))
        settle(c)

    def expanded():
        assert c.eval("!!point('.selection-toggle')"), ("批量栏必须就地可达", key)
        tap(c, ".selection-toggle")
        assert c.eval(f"!!point('{field}')"), (
            "批量输入必须就地可达",
            key,
            c.eval(f"[scrollY,q('{field}').getBoundingClientRect().toJSON()]"),
        )

    list_height = c.eval(
        f"Math.round(q('input[{attr}]').closest('table').getBoundingClientRect().height)"
    )
    reveal(c, a)
    select(a)
    start = c.eval("scrollY")
    capture(c, out, key + "-compact")
    if not old:
        assert c.eval("q('.selection-tools').offsetHeight<60"), "批选入口保持单行"
        expanded()
    to_field = reveal(c, field)
    tap(c, field)
    c.cmd("Input.insertText", text=value)
    assert c.eval(f"q('{field}').value") == value
    capture(c, out, key + "-expanded")
    if not old:
        tap(c, ".selection-toggle")
    to_list = reveal(c, a)
    result = {
        "case": key,
        "list_height": list_height,
        "to_field": to_field,
        "to_list": to_list,
        "roundtrip": to_field + to_list,
        "net": abs(c.eval("scrollY") - start),
    }
    reveal(c, b)
    select(b)
    result["retained"] = c.eval(f"q('{field}').value") == value
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if old:
        clear = "[data-batch=clear]" if review else "#shot-batch-clear"
        reveal(c, clear)
        tap(c, clear)
        wait(c, "!q('[data-batch]')" if review else "q('#shot-batch-bar').hidden")
        return result
    assert result["roundtrip"] == 0 and result["net"] <= 2, ("没有回页头", result)
    assert result["retained"], "增选时保留本批备注"
    assert c.eval("document.documentElement.scrollWidth<=innerWidth"), key
    for row in [a, b]:
        tap(c, ".selection-jump")
        assert c.eval(f"document.activeElement===q('{row}') && !!point('{row}')"), (
            "循环定位已选项",
            key,
            row,
        )
    expanded()
    if w == 390:
        if not review and theme == "night":
            tap(c, "#shot-batch-fields .fv-pick-btn")
            wait(c, "q('#shot-batch-fields .fv-pick-btn').getAttribute('aria-expanded')==='true'")
            escape(c)
            assert c.eval(
                "q('.selection-toggle').getAttribute('aria-expanded')==='true' && q('#shot-batch-fields .fv-pick-btn').getAttribute('aria-expanded')==='false'"
            )
        c.eval(f"q('{field}').focus({{preventScroll:true}})")
        escape(c)
        assert c.eval(
            "document.activeElement===q('.selection-toggle') && q('.selection-toggle').getAttribute('aria-expanded')==='false'"
        ), "收起后焦点返回原按钮"
        expanded()
        for width, height in [(844, 390), (1367, 900), (320, 568), (390, 844)]:
            size(c, width, height)
            assert c.eval(
                f"document.documentElement.scrollWidth<=innerWidth && q('{field}').value==={json.dumps(value)}"
            )
            assert c.eval(f"qa('input[{attr}]:checked').length===2")
        reveal(c, a)
    if review:
        expected = c.eval(
            "qa('input[data-pick]:checked').map(b=>({job_id:+b.dataset.pick,base_version:b.dataset.version}))"
        )
        previous = c.eval("batchResults.length")
        if w == 390:
            c.eval("window.failOnce=true")
            tap(c, "[data-batch=approved]")
            wait(c, "q('[data-selection-error]')?.innerText.includes('模拟签字中断')")
            assert c.eval(
                f"batchResults.length==={previous} && !!point('#batch-review-note') && q('#batch-review-note').value==={json.dumps(value)}"
            ), "签字中断可原位重试"
        tap(c, "[data-batch=approved]")
        wait(c, f"batchResults.length==={previous + 1} && !q('[data-batch]')")
        actual = c.eval("batchResults.at(-1)")
        assert actual["request"] == {"items": expected, "decision": "approved", "note": value}, actual
        assert actual["response"]["refused"] == 2 and not actual["response"]["signed"], actual
        assert c.eval("!!point('.selection-receipt summary')"), "刷新后就地查看批签结果"
        tap(c, ".selection-receipt summary")
        assert c.eval(
            "qa('.selection-receipt li').length===2 && qa('.selection-receipt li').every(l=>l.innerText.includes('还差'))"
        ), "提示未签原因"
        capture(c, out, key + "-receipt")
        tap(c, "[data-close-receipt]")
        wait(c, "!q('.selection-receipt')")
        if w == 390:
            # 仅改动下一次队列读取的一个版本。增选 B 后，A 和过期批注均不得带入。
            reveal(c, a)
            select(a)
            expanded()
            tap(c, field)
            c.cmd("Input.insertText", text="仅限旧版")
            tap(c, ".selection-toggle")
            c.eval(f"window.stale={choices[0]}")
            reveal(c, b)
            select(b)
            assert c.eval(
                f"!q('{a}').checked && q('{b}').checked && !q('#batch-review-note').value && q('.bar.warn').innerText.includes('重新核对')"
            ), "版本变更清空旧备注"
            tap(c, "[data-batch=clear]")
            wait(c, "!q('[data-batch]') && !q('[data-pick]:checked')")

    else:
        tap(c, "#shot-batch-apply-style")
        wait(c, "!q('[data-pick-shot]:checked') && q('#shot-batch-bar').hidden")
        changed = [
            row["id"]
            for row in bc.api(f"/api/episodes/{eid}/shots", token)
            if row["style"] == value
        ]
        assert changed == choices, (key, changed)
    assert not c.eval("__errs"), c.eval("__errs")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--theme", choices=["day", "night"], default="day")
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if not __debug__ or (args.before and args.mutations):
        parser.error("必须开启断言，变异不能在基线模式运行")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    if args.mutations:
        for path, original, altered, label in MUTATIONS:
            with tempfile.TemporaryDirectory(prefix="fv-touch-list-") as tmp:
                copy = Path(tmp) / "frontend"
                shutil.copytree(FRONTEND, copy)
                target = copy / path
                source = target.read_text()
                assert source.count(original) == 1, original
                target.write_text(source.replace(original, altered))
                result = subprocess.run(
                    [sys.executable, __file__, "--frontend", str(copy)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode and label in result.stderr.splitlines()[-1], (
                    label,
                    result.stderr[-950:],
                )
                print("变异命中", label, flush=True)
    rows = []
    with bc.isolated_browser(
        RECORDER, frontend=(args.before or args.frontend or FRONTEND).resolve()
    ) as (c, token):
        eid = seed(token)
        c.cmd("Page.navigate", url=bc.BASE + "/#review/1")
        wait(c, "window.q && q('[data-pick]')")
        c.eval(f"document.documentElement.dataset.theme='{args.theme}'")
        for w, h in VIEWS:
            size(c, w, h)
            for review in [True, False]:
                rows.append(
                    flow(c, token, eid, review, w, h, bool(args.before), args.out, args.theme)
                )
        print("通过", len(rows), c.cmd("Browser.getVersion")["product"])
    if args.out:
        (args.out / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
