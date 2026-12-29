"""生成中心桌面回归，隔离库与静态报价，拦截提交和重试请求。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import generation_touch_browser_check as touch
import production_browser_check as bc

SIZES = (
    (1280, 685, 2),
    (1280, 720, 2),
    (1440, 800, 2),
    (1710, 984, 2),
    (2560, 1320, 2),
    (2560, 1440, 2),
    (5120, 2880, 1),
)
MUTATIONS = {
    "release": (
        "js/views/generate-live.js",
        "suspended = true;\n    close();",
        "suspended = true;",
        "离开文档后队列连接未关闭",
    ),
    "resume": (
        "js/views/generate-live.js",
        "suspended = false;\n    connect();",
        "suspended = false;",
        "恢复文档时未按原范围重连一次",
    ),
    "bar": (
        "css/generation-touch.css",
        "position: sticky;",
        "position: static;",
        "队尾看不到重试操作",
    ),
    "locator": (
        "js/ui/generation-jumps.js",
        "key.slice(6)",
        "key.slice(5)",
        "未定位到指定模型参数",
    ),
    "split": (
        "css/generation-touch.css",
        "repeat(12,max-content) 1fr",
        "1fr",
        "提示词未进入首屏",
    ),
}

# 保留真实 EventSource 和 HTTP 请求。仅记录连接，不替应用关闭或重试。
STREAM_RECORDER = """
performance.setResourceTimingBufferSize(2048);
window.queueStreams = [];
window.EventSource = class extends EventSource {
  constructor(...args) {
    super(...args);
    if (new URL(this.url).pathname === '/api/events/stream') queueStreams.push(this);
  }
};
window.queueClosed = () => queueStreams.every(s => s.readyState === EventSource.CLOSED);
"""


def check_resume(js, wait):
    # 浏览器可自行逐出历史页。额外固定重放生命周期，保证恢复分支每轮都执行。
    js("""setValue('#gen-project',qa('#gen-project option').find(o=>Number(o.value)>0).value)""")
    wait("""queueStreams.length===2 && queueStreams[0].readyState===EventSource.CLOSED
        && queueStreams[1].readyState===EventSource.OPEN
        && new URL(queueStreams[1].url).searchParams.get('project_id')===q('#gen-project').value
        && q('#gen-sse-badge').textContent.includes('列表实时更新')""")
    js("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
    assert js("queueClosed()"), MUTATIONS["release"][3]
    js("""for (let i=0;i<2;i++)
        dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))""")
    assert js("queueStreams.length===3 && queueStreams[1].url===queueStreams[2].url"), MUTATIONS[
        "resume"
    ][3]
    wait(
        "queueStreams[2].readyState===EventSource.OPEN && q('#gen-sse-badge').textContent.includes('列表实时更新')"
    )
    js("queueStreams[1].dispatchEvent(new Event('error'))")
    assert js("q('#gen-sse-badge').textContent.includes('列表实时更新')"), "旧流覆盖新流状态"


def run(c, token, args):
    js = c.eval
    ids = touch.seed(c, token)
    results = []
    output = args.screenshots
    baseline = bool(args.baseline)
    continuous = args.navigation != "route"
    previous = 0

    def wait(expr):
        # eval_js 还会返回非空的 ERR:... 字符串，不能当成条件成立。
        assert bc.wait_for(c, expr, timeout=8) is True, (
            expr,
            js("[window.__errs,document.body.innerText.slice(-120)]"),
        )

    def point(sel):
        return js(f"boxAt({json.dumps(sel)})")

    def click(sel):
        pos = point(sel)
        assert pos, (
            sel,
            js(f"JSON.stringify(q({json.dumps(sel)}).getBoundingClientRect())"),
        )
        js(f"""(()=>{{
            window.fieldHit=false;
            q({json.dumps(sel)}).addEventListener('click',e=>{{fieldHit=e.isTrusted}},{{once:true}});
        }})()""")
        n = js("touchHits")
        for event in ("mousePressed", "mouseReleased"):
            c.cmd(
                "Input.dispatchMouseEvent",
                type=event,
                button="left",
                clickCount=1,
                **pos,
            )
        assert js("touchHits") > n and js("fieldHit"), sel

    def value(sel, text):
        js(f"setValue({json.dumps(sel)},{json.dumps(text)})")

    def bring(sel):
        if point(sel):
            return 0
        scroll = "scrollY+q('#job-modal .modal-body').scrollTop+q('.gen-form').scrollTop+q('.gen-table').parentElement.scrollTop"
        before = js(scroll)
        js(f"q({json.dumps(sel)}).scrollIntoView({{behavior:'instant',block:'center'}})")
        assert point(sel), sel
        return abs(js(scroll) - before)

    def capture(tag):
        if output and (w, h) in ((1280, 685), (1440, 800), (2560, 1320)):
            bc.capture(c, output, f"{w}-{theme}-{tag}", delay=20)

    sizes = SIZES[:1] if args.mutation else SIZES
    for i, (w, h, dpr) in enumerate(sizes):
        page = 0 if args.navigation == "reload" else i
        theme = "night" if (page % 2 == 1) ^ args.invert_theme else "day"
        search = f"?desktop={page}&theme={theme}"
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=w,
            height=h,
            deviceScaleFactor=dpr,
            mobile=False,
        )
        reload_page = i > 0 and args.navigation == "reload"
        if reload_page:
            bc.mc.reload_document(c, "#gen-new")
        else:
            c.cmd("Page.navigate", url=bc.BASE + f"/{search}#generate")
            bc.mc.wait_document(c, "generate", "#gen-new", previous)
        wait(
            f"performance.timeOrigin>{previous} && location.search==='{search}' && location.hash==='#generate'"
            " && document.readyState==='complete' && qa('#gen-rows [data-job]').length===12 && visible(q('#gen-new'))"
        )
        if continuous and previous:
            assert js("JSON.parse(sessionStorage.getItem('leftQueue'))") == [previous, True], (
                MUTATIONS["release"][3]
            )
        previous = js("performance.timeOrigin")
        assert js("performance.getEntriesByType('navigation')[0].type") == (
            "reload" if reload_page else "navigate"
        )
        js(
            "document.fonts.ready.then(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)))))"
        )
        assert js("document.documentElement.dataset.theme") == theme
        assert js("[innerWidth,innerHeight,devicePixelRatio]") == [w, h, dpr]
        bring("#gen-new")
        click("#gen-new")
        wait("visible(q('[data-param=seed]'))")
        if continuous:
            assert sorted(js("qa('#gen-rows [data-job]').map(e=>Number(e.dataset.job))")) == sorted(
                ids
            )
            wait("""performance.getEntriesByType('resource').some(r=>
                new URL(r.name).pathname==='/api/model-policies/scenes' && r.responseStatus===200)""")
            wait(
                "queueStreams.length===1 && queueStreams[0].readyState===EventSource.OPEN && q('#gen-sse-badge').textContent.includes('列表实时更新')"
            )
        wait(
            "q('#job-modal').getAnimations({subtree:true}).every(a=>a.playState!=='running'||a.effect.getTiming().iterations===Infinity)"
        )
        if args.plan:
            wait("qa('[data-gp-edit]').length===6")
        assert js("q('#job-modal').classList.contains('gp-modal')") == args.plan
        capture("modal")
        metrics = js("""(()=>{
            const scroller=q('#job-modal.gp-modal .gen-form')||q('#job-modal .modal-body');
            const box=q('#job-modal .modal-box');
            return {modalWidth:box.offsetWidth,verticalOverflow:scroller.scrollHeight-scroller.clientHeight,
                 promptTop:Math.round(q('#jm-prompt').getBoundingClientRect().top),
                 paramTop:Math.round(q('#jm-params').getBoundingClientRect().top)};
        })()""")
        locator = ".jm-desktop-locator select"
        if not baseline:
            assert point(locator) and not point("[data-field=cost]")
            js("q('.jm-desktop-locator button').focus()")
            for event in ("keyDown", "keyUp"):
                c.cmd(
                    "Input.dispatchKeyEvent",
                    type=event,
                    key="Tab",
                    code="Tab",
                    windowsVirtualKeyCode=9,
                )
            assert js("document.activeElement===q('.jm-desktop-locator select')")
            assert point("#jm-prompt"), "提示词未进入首屏"
            assert point("#jm-submit") and point("#jm-cancel")
            assert js(
                "qa('#job-modal .modal-body,#job-modal .gen-form,#jm-params').every(e=>e.scrollWidth<=e.clientWidth+1)"
            ), "表单横向溢出"
            if w >= 2560:
                assert metrics["verticalOverflow"] <= 1, metrics
            if args.plan:
                click("[data-gp-edit]")
                assert js("q('#jm-prompt').value==='海边 · 第1镜'")
        corrections = []
        jumps = []
        for field, text in [
            ("seed", "121104"),
            ("output_node", "42"),
            ("prompt", "海风"),
            ("width", "1024"),
            ("prompt", "海风与日落"),
        ]:
            sel = "#jm-prompt" if field == "prompt" else f"[data-param={field}]"
            if not baseline and (not point(sel) or field == "seed"):
                jumps.append(field)
                if field == "prompt":
                    click("[data-field=prompt]")
                else:
                    value(locator, "param:" + field)
                assert point(sel) and js(f"document.activeElement===q('{sel}')"), (
                    "未定位到指定模型参数"
                )
            corrections.append(bring(sel))
            click(sel)
            value(sel, text)
        assert js(
            "q('#jm-prompt').value==='海风与日落' && q('[data-param=seed]').value==='121104' && q('[data-param=width]').value==='1024' && q('[data-param=output_node]').value==='42'"
        )
        if not baseline:
            assert not any(corrections)
            click("[data-field=model]")
            assert point("#jm-mode") or point("#jm-mode+.fv-pick-btn")
        value("#jm-mode", "cloud")
        wait("visible(q('#jm-confirm'))")
        if not baseline:
            assert js(
                "!q('.jm-desktop-locator option[value=\"param:seed\"]') && !!q('.jm-desktop-locator option[value=\"param:duration\"]')"
            )
            click("[data-field=cost]")
            assert point("#jm-qty") and js("document.activeElement===q('#jm-qty')")
        cost_scroll = bring("#jm-qty")
        value("#jm-price", "0.10")
        assert not js("q('#jm-confirm').checked")
        cost_scroll += bring("#jm-confirm")
        click("#jm-confirm")
        assert js("q('#jm-confirm').checked")
        if not baseline:
            assert not cost_scroll, "费用确认被遮挡"
            value(locator, "param:duration")
            assert point("[data-param=duration]") and js("q('#jm-confirm').checked")
        value("[data-param=duration]", "7")
        assert not js("q('#jm-confirm').checked"), "改参数须重新确认"
        click("#jm-cancel")
        wait("q('#job-modal').hidden")
        bring("#gen-batch-toggle")
        click("#gen-batch-toggle")
        wait("qa('[data-select-job]').length===12")
        assert js(f"q('[data-select-job=\"{ids[1]}\"]').disabled")
        for idx in (11, 0):
            sel = f'[data-select-job="{ids[idx]}"]'
            bring(sel)
            click(sel)
        wait("q('#gen-batch-selected-count').innerText.includes('2 项')")
        if not baseline:
            assert point("#gen-batch-retry-btn"), "队尾看不到重试操作"
        queue_return = bring("#gen-batch-retry-btn")
        click("#gen-batch-retry-btn")
        wait("visible(q('[data-d-cancel]'))")
        assert js("q('[data-d-ok]').closest('.modal-box').innerText.includes('所选 2 条')")
        click("[data-d-cancel]")
        wait("!visible(q('[data-d-cancel]'))")
        if continuous and i + 1 < len(sizes):
            # 挂载后再监听，读出应用执行 pagehide 后的真实状态，由下一份文档核对。
            js("""addEventListener('pagehide',()=>sessionStorage.setItem('leftQueue',
                JSON.stringify([performance.timeOrigin,queueClosed()])),{once:true})""")
        else:
            if continuous:
                check_resume(js, wait)
            js("location.hash='overview'")
            wait("!q('#gen-new')")
            if continuous:
                assert js("queueClosed()")
                js("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
                assert js("queueStreams.length===3 && queueClosed()")
        assert not js("unexpectedWrites") and not js("__errs"), js("[unexpectedWrites,__errs]")
        row = dict(
            width=w,
            height=h,
            dpr=dpr,
            theme=theme,
            **metrics,
            adjustments=corrections,
            jumps=jumps,
            costScroll=cost_scroll,
            queueReturn=queue_return,
        )
        results.append(row)
        print(row, flush=True)
    if output:
        (output / "metrics.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        )


def main():
    if not __debug__:
        raise SystemExit("需要开启断言")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--invert-theme", action="store_true")
    p.add_argument(
        "--navigation",
        choices=("route", "direct", "reload"),
        default="route",
        help="逐次退出路由、连续跨文档导航或同址强制刷新",
    )
    group = p.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--mutation", choices=MUTATIONS)
    args = p.parse_args()
    if args.mutation in ("release", "resume"):
        args.navigation = "direct"
    recorder = bc.FORM_RECORDER + touch.RECORDER
    if args.navigation != "route":
        recorder += STREAM_RECORDER
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0",
        FASTVIDEO_PILOT_DESKTOP_PREPARATION=str(int(args.plan)),
    )
    patch = (
        bc.mutated_frontend(*MUTATIONS[args.mutation][:3])
        if args.mutation
        else nullcontext(args.baseline)
    )
    with (
        patch as frontend,
        bc.isolated_browser(recorder, frontend=frontend) as (
            c,
            token,
        ),
        closing(c.s),
    ):
        try:
            run(c, token, args)
        except AssertionError as exc:
            if not args.mutation or str(exc) != MUTATIONS[args.mutation][3]:
                raise
            print("已按预期拦截", exc)
        else:
            assert not args.mutation, "未拦截变异"
            print("通过")


if __name__ == "__main__":
    main()
