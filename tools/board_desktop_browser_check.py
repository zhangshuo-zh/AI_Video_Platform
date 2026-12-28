"""桌面默认模块地图、当集待办、九阶段及制作成本。空库，按可见和命中断言。"""

import argparse
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
from desktop_workspace_browser_check import seed

PROBE = """
(() => {
 const root=document.documentElement;
 const box=e=>e.getBoundingClientRect();
 const hit=e=>{
   const r=box(e);
   return r.width>0 && r.height>0 && r.left>=0 && r.right<=root.clientWidth &&
     r.top>=box(q('.topbar')).bottom && r.bottom<=innerHeight &&
     e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
 };
 const stages=qa('[data-plan-stage]'), table=q('[data-records=stages]');
 const maps=qa('button.mod[data-go]');
 const tasks=q('.pt-queue'), summary=q('[data-records=episodes]');
 const aside=q('#pcost-ledger'), line=q('.pcost-item');
 return {
   modules:maps.length, shown:maps.filter(hit).length,
   stages:stages.length, entries:stages.filter(hit).length,
   together:tasks && table && box(table).left>box(tasks).right,
   next:!!q('[data-plan-start]') && hit(q('[data-plan-start]')),
   stats:summary && table && box(summary).left>box(table).right && hit(q('[data-project-costs]')),
   wrapped:stages.filter(e=>box(e).height>38).length,
   costs:!!line && hit(line) && hit(q('#pcost-open')) && box(aside).left>box(q('#pcost-overview')).right,
   wide:qa('.studio-progress .table-wrap, .pcost-item, .pcost-dialog .modal-body').filter(
     e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.className),
   // 弹窗锁定滚动时，预留的滚动条槽可能让内容更窄。只统计超出可用宽度的像素。
   spill:Math.max(0,root.scrollWidth-root.clientWidth),
   errors:window.__errs
 };
})()
"""
MUTATIONS = {
    "stages": (
        "studio.css",
        ".studio-progress{display:grid;",
        ".studio-progress{display:block;",
        "当集待办与九阶段",
    ),
    "summary": (
        "studio.css",
        ".studio-summary{grid-column:auto}",
        ".studio-summary{grid-column:1/-1}",
        "大屏各集进度与统计",
    ),
    "cost": (
        "production-cost.css",
        "display:grid; grid-template-columns:minmax(0,37fr)",
        "display:block; grid-template-columns:minmax(0,37fr)",
        "成本明细",
    ),
}


def run(frontend, record):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token), closing(c.s):
        seed(token)

        def check(ok, label):
            if not ok and not record:
                raise AssertionError(label)

        def measure(w, h):
            bc.viewport(c, w, h)
            c.eval(
                "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))"
            )
            row = c.eval(PROBE)
            print(w, h, row, flush=True)
            assert not row["errors"] and not row["spill"] and not row["wide"], row
            return row

        for theme in ("day", "night"):
            bc.viewport(c, 1280, 685)
            bc.mc.go(c, bc.BASE + "/#overview")
            assert bc.wait_for(c, "qa('button.mod[data-go]').length>0 && !!q('.wb-card')")
            c.eval(f"document.documentElement.dataset.theme='{theme}'")
            m = measure(1280, 685)
            check(m["modules"] == m["shown"] and m["shown"] >= 11, "模块地图入口")
            c.eval("q('button.mod[data-go=production]').click()")
            assert bc.wait_for(c, "qa('[data-plan-stage]').length===9 && !!q('[data-plan-start]')")
            c.eval("window.stageNode=q('[data-records=stages]')")
            for w, h in (
                (1280, 685),
                (1280, 720),
                (1440, 800),
                (1710, 984),
                (2560, 1320),
                (2560, 1440),
                (5120, 2880),
            ):
                r = measure(w, h)
                assert (
                    r["stages"] == 9
                    and r["next"]
                    and c.eval("stageNode===q('[data-records=stages]')")
                )
                check(r["together"] and r["entries"] == 9 and not r["wrapped"], "当集待办与九阶段")
                if w >= 2560:
                    check(r["stats"], "大屏各集进度与统计")
            assert bc.wait_for(c, "document.documentElement.dataset.sidebar==='pinned'")
            bc.viewport(c, 1440, 720)
            assert bc.wait_for(c, "document.documentElement.dataset.sidebar==='compact'")
            c.eval("q('#sidebar-toggle').click()")
            assert bc.wait_for(c, "document.documentElement.dataset.sidebar==='pinned'")
            for w in (2560, 1440, 1280):
                r = measure(w, 720)
                assert r["stages"] == 9 and r["next"]
            c.eval("q('#sidebar-toggle').click()")
            assert bc.wait_for(c, "document.documentElement.dataset.sidebar==='compact'")
            c.eval("q('#pb-production-cost').click()")
            assert bc.wait_for(c, "!!q('.pcost-item') && !q('.pcost-dialog .modal-body').inert")
            for w, h in ((1280, 685), (2560, 1320)):
                check(measure(w, h)["costs"], "成本明细")
            c.eval("q('#pcost-close').click()")
            assert bc.wait_for(c, "!q('.pcost-dialog')")
    print("完成桌面默认工作台双主题检查")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("不能禁用断言")
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--mutation", choices=MUTATIONS)
    mode.add_argument("--baseline", type=Path)
    args = p.parse_args()
    if args.mutation:
        css, before, after, label = MUTATIONS[args.mutation]
        with bc.mutated_frontend("css/" + css, before, after) as copy:
            try:
                run(copy, False)
            except AssertionError as exc:
                if str(exc) != label:
                    raise
                print("捕获预期回归", label)
            else:
                raise AssertionError("未捕获布局回归")
    else:
        run(args.baseline, bool(args.baseline))
