"""多端清单、触屏选择和模块地图降级。真实浏览器同一页面连续变宽和变窄。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc

RECORDER = (
    bc.FORM_RECORDER
    + """
window.readFailure=false; window.failedLoads=0;
const get=window.fetch;
window.fetch=async(input, init)=>{
  const route=new URL(input.url||input, location.href);
  if(readFailure && route.pathname==='/api/workbench') {
    failedLoads++;
    return new Response('{"detail":"模拟待办读取中断"}', {status:503,headers:{'Content-Type':'application/json'}});
  }
  return get(input,init);
};
window.viewportReport=()=> {
  const root=q('#view-root'), w=document.documentElement.clientWidth;
  const tables=[...root.querySelectorAll('table[data-records]')].filter(t=>t.offsetWidth);
  const row=[...root.querySelectorAll('table[data-records] tbody tr')].find(tr=>tr.offsetWidth);
  const misfit=tables.filter(t=>t.parentElement.scrollWidth>t.parentElement.clientWidth+1).map(t=>t.dataset.records);
  return {w, url:location.hash, count:tables.length, misfit, stage:qa('[data-plan-stage]').length,
    top:Math.round(q('.pt-lead')?.getBoundingClientRect().top||0),
    rail:q('#sidebar').offsetWidth, page:document.documentElement.scrollWidth-w,
    labeled:!!row?.querySelector('td[data-record-label]'),mode:row?getComputedStyle(row).display:'',
    errors:window.__errs};
};
"""
)
WIDTHS = [
    1440,
    1361,
    1360,
    1359,
    1280,
    1024,
    861,
    860,
    859,
    834,
    768,
    640,
    480,
    414,
    390,
    360,
    320,
    568,
    860,
    861,
    1440,
    2560,
]


def run(c, token, dest, compact):
    pid = bc.api("/api/projects", token, "POST", {"name": "潮汐异动 · 临时项目"})["id"]
    eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "海岸六镜"})["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    bc.api(f"/api/episodes/{eid}/shots", token, "POST", {"summary": "逆光回眸", "duration": 3})
    for n in range(11):
        bc.api(
            f"/api/projects/{pid}/documents",
            token,
            "POST",
            {"kind": "novel", "title": f"原稿 · {n}", "content": "暮色将近。"},
        )
    js = c.eval

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=8), (
            expr,
            js("[location.hash,window.__errs,q('#view-root')?.innerText.slice(0,120)]"),
        )

    def hit(sel):
        pt = bc.wait_for(
            c,
            """(()=>{const b=q(%s);if(!b)return null;
          b.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
          const r=b.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
          return b.contains(document.elementFromPoint(x,y))?{x,y}:null})()"""
            % json.dumps(sel),
        )
        assert pt, sel
        c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[pt])
        c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])

    def size(w, h):
        c.cmd(
            "Emulation.setDeviceMetricsOverride",
            width=w,
            height=h,
            deviceScaleFactor=2 if w in (1280, 2560) else 1,
            mobile=w <= 860,
        )
        c.cmd(
            "Emulation.setTouchEmulationEnabled",
            enabled=w <= 860,
            maxTouchPoints=5 if w <= 860 else 1,
        )
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")

    size(390, 844)
    c.cmd("Page.navigate", url=bc.BASE + "/#production")
    wait("qa('[data-plan-stage]').length===9 && !!q('.pt-lead')")
    js("window.firstList=q('[data-records=stages]')")
    results = []
    for mode in ("day", "night"):
        js(f"document.documentElement.dataset.theme='{mode}'")
        for w in WIDTHS:
            h = 1440 if w == 2560 else 720 if w >= 1000 else 390 if w == 568 else 844
            size(w, h)
            row = js("viewportReport()")
            results.append(dict(theme=mode, width=w, height=h, **row))
            assert (
                row["page"] == 0 and row["stage"] == 9 and row["count"] >= 2 and not row["errors"]
            ), row
            assert js("firstList===q('[data-records=stages]')"), "跨断点重复创建清单"
            if w <= 860:
                if row["misfit"] or not row["labeled"] or row["mode"] != "grid":
                    if compact:
                        raise AssertionError("窄屏阶段字段和操作未完整重排")
                    raise AssertionError(row)
                assert not row["rail"]
            else:
                assert row["mode"] == "table-row", row
            if w in (320, 390, 1280, 1440, 2560) and not compact:
                bc.capture(c, dest, f"{mode}-{w}", delay=60)
        for w, h in [(568, 320), (667, 375), (844, 390), (915, 412)]:
            size(w, h)
            js("window.scrollTo(0,0)")
            wait("!!q('[data-plan-start]') && !q('.pt-filters [role=status]').innerText.includes('正在')")
            box = js("""(() => {
              const button=q('[data-plan-start]'), r=button.getBoundingClientRect();
              return {top:r.top,bottom:r.bottom,hit:button.contains(
                document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)),spill:viewportReport().page};
            })()""")
            bc.capture(c, dest, f"{mode}-wide-{w}", delay=60)
            assert box["top"] >= 52 and box["bottom"] <= h and box["hit"] and not box["spill"], (
                "横屏推荐操作在首屏", mode, w, h, box,
            )
        print("通过 · 横屏重新进入本集待办", mode, flush=True)
    assert not compact, "未能识别窄屏布局回退"
    size(390, 844)
    js("readFailure=true;location.hash='#overview'")
    wait("failedLoads===1 && !!q('[data-reload-board]') && !!q('.mod-board .mod')")
    bc.capture(c, dest, "retry")
    js("readFailure=false")
    hit("[data-reload-board]")
    wait("!q('[data-reload-board]') && !!q('.wb-card')")
    print("待办读取失败后保留模块，触控重试恢复", flush=True)
    js("location.hash='#projects'")
    wait("!!q('#proj-rows .row-pick')")
    hit("#proj-rows .row-pick")
    wait("q('#proj-rows .row-pick').checked")
    for w, h in [(844, 390), (1200, 720), (320, 568)]:
        size(w, h)
        assert js("q('#proj-rows .row-pick').checked && !viewportReport().misfit.length")
    print("旋转与收放窗口保留批选", flush=True)
    js("location.hash='#review/0'")
    wait("qa('[data-open-review]').length===11")
    hit("[data-open-review]")
    wait("!!q('#review-first')")
    wait("""(()=>{const r=q('#review-first').getBoundingClientRect();
      return r.top>=52 && r.bottom<=innerHeight})()""")
    assert not js("window.__errs"), js("window.__errs")
    bc.capture(c, dest, "report")
    print("长审核队列触控查看，原报告入口在可视区", flush=True)
    from repositories.jobs import jobs

    jobs.create(
        {
            "project_id": pid,
            "capability": "image",
            "kind": "image",
            "model_code": "test",
            "provider_code": "mock",
            "execution_mode": "local",
        }
    )
    js("location.hash='#generate'")
    wait("!!q('#gen-rows [data-job]')")
    for columns in (9, 10, 9):
        if columns != 9 or js("!!q('#gen-rows [data-select-job]')"):
            hit("#gen-batch-toggle")
        wait(f"q('#gen-rows [data-job]').cells.length==={columns}")
        labels = js("Array.from(q('#gen-rows [data-job]').cells,td=>td.dataset.recordLabel||'')")
        assert labels[-8:-1] == ["项目", "能力", "执行", "状态", "成本", "耗时", "入队"], labels
        assert not js("window.__errs"), js("window.__errs")
    print("队列增删批选列后每个字段仍有正确的标签", flush=True)
    if dest:
        (dest / "matrix.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print("通过", len(results), "次视口定位", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "0"
    patch = (
        bc.mutated_frontend(
            "js/router.js", "  mountRecordLists(root, owner.signal);", "  void mountRecordLists;"
        )
        if args.mutation
        else nullcontext()
    )
    with (
        patch as frontend,
        bc.isolated_browser(RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        try:
            run(c, token, args.screenshots, args.mutation)
        except AssertionError as error:
            if not args.mutation or str(error) != "窄屏阶段字段和操作未完整重排":
                raise
            print("反向验证命中", error)


if __name__ == "__main__":
    main()
