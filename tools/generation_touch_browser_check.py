"""生成中心触屏回归。临时空库、固定模型清单，不提交作业。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "label": (
        "css/generation-touch.css",
        ".param:focus-within > span { color:var(--accent) }",
        ".param:focus-within > span { color:var(--accent); font-weight:650 }",
        "聚焦改变参数标签排版",
    ),
    "locator": (
        "js/ui/generation-jumps.js",
        "key.slice(6)",
        "key.slice(5)",
        "未定位到指定模型参数",
    ),
    "bar": (
        "css/generation-touch.css",
        "position:sticky;",
        "position:static;",
        "队尾看不到重试操作",
    ),
    "clip": (
        "css/generation-touch.css",
        ".table-wrap:has(.gen-table) { max-height:none }",
        ".table-wrap:has(.gen-table) { max-height:410px }",
        "批选行字段不完整或队尾被裁切",
    ),
}
SIZES = ((390, 844), (834, 1194), (1194, 834), (844, 390), (320, 568))

RECORDER = r"""
const skin = new URL(location.href).searchParams.get('theme');
if (skin) localStorage.setItem('fv.theme',skin);
window.unexpectedWrites = [];
window.touchHits = 0;
document.addEventListener('click', e=>{ if(e.isTrusted) touchHits++; },true);
const request = window.fetch;
window.fetch = (input,init) => {
  const url = new URL(input.url || input, location.href);
  const reply = obj => Promise.resolve(new Response(JSON.stringify(obj),
                  {headers:{'Content-Type':'application/json'}}));
  if (url.pathname === '/api/providers/available') return reply(window.routes);
  if (url.pathname === '/api/providers/current') return reply(window.routes.slice(0,1));
  if ((init?.method || input.method || 'GET') !== 'GET' && /jobs|retry/.test(url.pathname)) {
    unexpectedWrites.push(url.pathname);
    throw new Error('不允许实际提交作业');
  }
  return request(input,init);
};
window.boxAt = selector => {
  const el = q(selector);
  if (!el || el.disabled || !el.getClientRects().length) return null;
  const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;
  if (!el.contains(document.elementFromPoint(x,y))) return null;
  return {x,y};
};
window.setValue = (sel,value) => {
  const el=q(sel); el.value=value;
  for(const type of ['input','change']) el.dispatchEvent(new Event(type,{bubbles:true}));
};
"""


def seed(c, token):
    from adapters_pkg.video import _COMFY_VIDEO
    from db import get_conn
    from repositories.jobs import jobs

    project = bc.api("/api/projects", token, "POST", {"name": "生成中心 · 演练"})
    pid = project["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "夜幕"})[
        "id"
    ]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    for i in range(6):
        bc.api(
            f"/api/episodes/{eid}/shots",
            token,
            "POST",
            {"summary": f"海边 · 第{i + 1}镜", "duration": 2},
        )
    ids = []
    for i in range(12):
        job = jobs.create(
            dict(
                project_id=pid,
                capability="video",
                kind="video_cloud" if i == 1 else "video_local",
                model_code="test",
                provider_code="mock",
                execution_mode="cloud" if i == 1 else "local",
            )
        )
        ids.append(job["id"])
    # 只构造历史失败记录，不触发 Worker。
    with get_conn() as conn:
        conn.executemany(
            "UPDATE job SET status='failed',error_code='adapter_unavailable' WHERE id=?",
            [(jid,) for jid in ids],
        )
    model = _COMFY_VIDEO.models[0].as_dict()
    cloud = dict(code="quote", params=[dict(name="duration", type="int", default=5)])
    routes = [
        dict(provider="comfyui", backend="local", model=model["code"], models=[model]),
        dict(provider="mock", backend="cloud", model="quote", models=[cloud]),
    ]
    for item in routes:
        item.update(
            capability="video", health_state="ok", backend_label=item["backend"]
        )
    c.cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        source="window.routes=" + json.dumps(routes),
    )
    return ids


def run(c, token, args):
    js = c.eval
    ids = seed(c, token)
    results = []
    baseline = bool(args.baseline)
    output = args.screenshots

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8) is True, (
            expr,
            js("[location.hash,window.__errs,document.body.innerText.slice(-180)]"),
        )

    def settle():
        js(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))"
        )

    def resize(w, h):
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=w,
            height=h,
            deviceScaleFactor=1,
            mobile=w < 1370,
        )
        c.cmd("Emulation.setTouchEmulationEnabled", enabled=w < 1370, maxTouchPoints=5)
        settle()

    def point(sel):
        return js(f"boxAt({json.dumps(sel)})")

    def bring(sel):
        if point(sel):
            return 0
        before = js("scrollY+q('#job-modal .modal-body').scrollTop")
        js(
            f"q({json.dumps(sel)}).scrollIntoView({{behavior:'instant',block:'center'}})"
        )
        settle()
        assert point(sel), (
            sel,
            js(f"JSON.stringify(q({json.dumps(sel)}).getBoundingClientRect())"),
        )
        return abs(before - js("scrollY+q('#job-modal .modal-body').scrollTop"))

    def tap(sel):
        pos = point(sel)
        assert pos, sel
        n = js("touchHits")
        c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[pos])
        c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        wait(f"touchHits>{n}")
        settle()

    def capture(tag):
        if output:
            bc.capture(c, output, f"{w}-{theme}-{tag}", delay=35)

    def value(sel, text):
        js(f"setValue({json.dumps(sel)},{json.dumps(text)})")
        settle()

    for w, h in SIZES[:1] if args.mutation else SIZES:
        resize(w, h)
        theme = "night" if w in (390, 1194) else "day"
        if args.invert_theme:
            theme = "night" if theme == "day" else "day"
        previous = js("performance.timeOrigin")
        c.cmd("Page.navigate", url=bc.BASE + f"/?touch={w}&theme={theme}#generate")
        bc.mc.wait_document(c, "generate", "#gen-new", previous)
        wait("qa('#gen-rows [data-job]').length===12 && visible(q('#gen-new'))")
        assert js("document.documentElement.dataset.theme") == theme
        assert js("!!q('#jm-mode+.fv-pick-btn')") == (theme == "night")
        settle()
        bring("#gen-new")
        tap("#gen-new")
        wait("visible(q('#jm-params [data-param=seed]'))")
        wait(
            "q('#job-modal').getAnimations({subtree:true}).every(a=>a.playState!=='running'||a.effect.getTiming().iterations===Infinity)"
        )
        if args.plan:
            wait("qa('[data-gp-edit]').length===6")
        else:
            assert not js("q('#job-modal').classList.contains('gp-modal')")
        capture("modal")
        assert js(
            "q('#job-modal .modal-body').scrollWidth<=q('#job-modal .modal-body').clientWidth+1"
        ), "表单横向溢出"
        if not baseline:
            # 不同系统字体换行的临界宽度不同，核对实际标签的字重和输入框位置。
            assert js("""(()=>{
                const input=q('#jm-params [data-param=output_node]');
                const label=input.closest('.param').querySelector('span');
                const layout=()=>[getComputedStyle(label).fontWeight,label.offsetHeight,input.offsetTop].join();
                input.blur();
                const before=layout();
                input.focus({preventScroll:true});
                const stable=input===document.activeElement && before===layout();
                input.blur();
                return stable;
            })()""") is True, "聚焦改变参数标签排版"
            assert (
                point(".jm-locator select")
                and point("[data-jump=prompt]")
                and not point("[data-jump=cost]")
            )
            assert js(
                "qa('.jm-locator option').length===qa('#jm-params [data-param]').length+2"
            )
        corrections = []
        jumps = []
        for field, text in [
            ("seed", "121104"),
            ("output_node", "42"),
            ("prompt", "日落，海风"),
            ("width", "1024"),
            ("prompt", "日落，海风，回眸"),
        ]:
            target = (
                "#jm-prompt"
                if field == "prompt"
                else f"#jm-params [data-param={field}]"
            )
            if not point(target) and not baseline:
                jumps.append(field)
                if field == "prompt":
                    tap("[data-jump=prompt]")
                else:
                    # 原生菜单在系统层；与页面入口一致地派发值变化，随后实际触控目标。
                    value(".jm-locator select", "param:" + field)
                assert point(target) and js(
                    f"document.activeElement===q('{target}')"
                ), "未定位到指定模型参数"
            corrections.append(bring(target))
            tap(target)
            value(target, text)
            if field == "seed":
                capture("seed")
        assert js(
            "q('[data-param=seed]').value==='121104' && q('[data-param=width]').value==='1024' && q('[data-param=output_node]').value==='42'"
        )
        if not baseline:
            resize(1440, 900)
            assert not js("q('.jm-jumps').offsetHeight"), "桌面不显示定位栏"
            resize(w, h)
            assert js(
                "q('#jm-prompt').value==='日落，海风，回眸' && q('[data-param=seed]').value==='121104'"
            )
            if args.plan:
                tap("[data-jump=scope]")
                assert point("[data-gp-edit]"), "无法返回分镜"
                tap("[data-gp-edit]")
                tap("[data-jump=prompt]")
                assert js("q('#jm-prompt').value==='海边 · 第1镜'")
                tap("[data-jump=tools]")
                assert point("[data-gp-tool=models]")
            tap("[data-jump=model]")
            assert js("!!boxAt('#jm-mode')||!!boxAt('#jm-mode+.fv-pick-btn')")
            value("#jm-mode", "cloud")
            wait("visible(q('#jm-confirm'))")
            assert js(
                "!q('.jm-locator option[value=\"param:seed\"]') && !!q('.jm-locator option[value=\"param:duration\"]')"
            )
            tap("[data-jump=cost]")
            capture("cost")
            assert point("#jm-qty") and not js("q('#jm-confirm').checked")
            value("#jm-price", "0.10")
            bring("#jm-confirm")
            tap("#jm-confirm")
            assert js("q('#jm-confirm').checked")
            value(".jm-locator select", "param:duration")
            assert js("q('#jm-confirm').checked"), "定位不应改动费用确认"
            value("[data-param=duration]", "7")
            assert not js("q('#jm-confirm').checked"), "改参数须重新确认"
        tap("#jm-cancel")
        wait("q('#job-modal').hidden")
        bring("#gen-batch-toggle")
        tap("#gen-batch-toggle")
        wait("qa('[data-select-job]').length===12")
        assert js(f"q('[data-select-job=\"{ids[1]}\"]').disabled")
        queue_height = js("q('#gen-rows').offsetHeight")
        if not baseline and w <= 860:
            assert js("""qa('#gen-rows tr').every(row=>{
              const cells=[...row.cells];
              return cells.length===10 && cells.every(x=>x.getClientRects().length)
                && cells[0].getBoundingClientRect().bottom<=cells[2].getBoundingClientRect().top
                && cells[0].getBoundingClientRect().right<=cells[1].getBoundingClientRect().left;
            }) && q('.gen-table').parentElement.clientHeight>=q('#gen-rows').offsetHeight"""), (
                "批选行字段不完整或队尾被裁切"
            )
        for idx in (11, 0):
            sel = f'[data-select-job="{ids[idx]}"]'
            bring(sel)
            tap(sel)
        wait("q('#gen-batch-selected-count').innerText.includes('2 项')")
        capture("selected")
        if not baseline:
            assert point("#gen-batch-retry-btn"), "队尾看不到重试操作"
        return_px = bring("#gen-batch-retry-btn")
        tap("#gen-batch-retry-btn")
        wait("visible(q('[data-d-cancel]'))")
        assert js(
            "q('[data-d-ok]').closest('.modal-box').innerText.includes('所选 2 条')"
        )
        tap("[data-d-cancel]")
        wait("!visible(q('[data-d-cancel]'))")
        if not baseline:
            tap("#gen-batch-clear-sel")
            assert js(
                "!q('[data-select-job]:checked') && q('#gen-batch-retry-btn').disabled"
            )
            tap("#gen-batch-select-shown")
            assert js("qa('[data-select-job]:checked').length===11")
            tap("#gen-batch-exit")
            assert js("q('#gen-batch-bar').hidden && !q('[data-select-job]')")
        assert not js("unexpectedWrites") and not js("__errs"), js(
            "[unexpectedWrites,__errs]"
        )
        row = dict(
            width=w,
            height=h,
            theme=theme,
            adjustments=corrections,
            jumps=jumps,
            queueHeight=queue_height,
            queueReturn=return_px,
        )
        results.append(row)
        print(row, flush=True)
    if output:
        (output / "metrics.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2)
        )


def main():
    if not __debug__:
        raise SystemExit("需要开启断言")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--invert-theme", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--mutation", choices=MUTATIONS)
    args = p.parse_args()
    if args.mutation == "clip":
        args.plan = True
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
        bc.isolated_browser(bc.FORM_RECORDER + RECORDER, frontend=frontend) as (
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
