"""实测页内布局。临时库写入本地样片和离线记录，覆盖正常队列、批选和展开态。"""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc
import shot_desk_browser_check as desk

SIZES = ((320, 690), (390, 844), (820, 1180), (1024, 768), (1440, 900), (2560, 1440))
MUTATIONS = {
    "header": (
        "css/cut-queue.css",
        ",\n .cq-layout .gen-table th.gen-sel-col[hidden]+th",
        "",
        "队列表头",
    ),
    "fields": (
        "css/cut-shot.css",
        ".wb-trim-bar,.wb-trim-controls,.sd-motion",
        ".wb-trim-bar,.sd-motion",
        "粗剪输入",
    ),
}
PROBE = """
(async (page, mode) => {
  await document.fonts.ready;
  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
  const rect = el=>el.getBoundingClientRect(), shown = el=>rect(el).width && rect(el).height;
  const left = el=>rect(el).left+parseFloat(getComputedStyle(el).paddingLeft);
  const near = (a,b)=>Math.abs(a-b)<=1;
  const issues=[];
  const check = (pass,key,detail)=>{if(!pass)issues.push([key,detail])};
  const same = (key,sel,n,min) => {
    const rows=qa(sel).filter(shown).map(rect);
    check(rows.length>=n && rows.every(r=>near(r.height,rows[0].height) && r.height>=min
      && r.width>0 && r.left>=0 && r.right<=innerWidth+1),key,rows.map(r=>[r.x,r.width,r.height]));
  };
  const small=innerWidth<=860;
  if(page==='production' && innerWidth<=540){
    const buttons=qa('[data-plan-filter]');
    same('待办按钮','[data-plan-filter],[data-plan-refresh]',4,40);
    const [a,b]=buttons.map(rect);
    check(near(a.y,b.y)&&near(a.width,b.width)&&b.left-a.right>=4,'待办间距',[a,b]);
    const cells=qa('table[data-records=episodes] tbody tr:first-child td').map(rect);
    const [s,v,c,status,action]=cells.slice(2);
    check(near(s.y,v.y)&&near(v.y,c.y)&&near(s.width,c.width)
      && status.top>=c.bottom && action.top>=c.bottom && status.right<=action.left,
      '分集统计与交付',cells.map(r=>[r.x,r.y,r.width]));
  }
  if(page==='projects' && small){
    const th=q('#pick-all').closest('th'), item=q('#proj-rows .row-pick');
    check(near(rect(th).width,rect(th.closest('table')).width)&&near(rect(q('#pick-all')).x,rect(item).x),
      '项目全选',[rect(th).width,rect(th.closest('table')).width,rect(q('#pick-all')).x,rect(item).x]);
  }
  if(page==='generate'){
    if(!small){
      const th=qa('.gen-table thead th').filter(shown),td=qa('#gen-rows tr:first-child td').filter(shown);
      const col=mode==='batch'?1:0;
      check(th.length===td.length && near(left(th[col]),left(td[col])),'队列表头',
        [mode,left(th[col]),left(td[col])]);
    }
    same('翻页控件','.gen-pager :is(button,input,select)',7,small?40:32);
    const nav=qa('.gen-pager-nav button');
    check(nav.length===5 && nav.every(el=>near(rect(el).top,rect(nav[0]).top)),
      '单页翻页换行',nav.map(el=>rect(el).top));
  }
  if(page==='shot'){
    const sel='.wb-trim-controls :is(input,select,.fv-pick-btn)';
    same('粗剪输入',sel,3,small?40:34);
    const fields=qa(sel).filter(shown).map(rect);
    check(fields.every(r=>near(r.width,fields[0].width) &&
      (innerWidth<=640 ? near(r.x,fields[0].x) : near(r.y,fields[0].y))),
      '粗剪输入',fields.map(r=>[r.x,r.y,r.width]));
    same('动作筛选','.sd-motion > .actions :is(select,button)',2,small?40:34);
  }
  if(page==='pipeline'){
    const row=q('#sp-worker-history').parentElement, note=row.querySelector('.t-desc');
    check([row,note].every(el=>el.scrollWidth<=el.clientWidth+1 && el.scrollHeight<=el.clientHeight+1)
      && rect(row).right<=innerWidth,'离线说明',[row.scrollWidth,row.clientWidth,note.scrollWidth,note.clientWidth]);
    check(!!q('[data-records=workers] tbody tr')===(mode==='expanded'),'离线记录展开',mode);
    check(q('#sp-worker-history').ariaExpanded===String(mode==='expanded'),'历史展开状态',mode);
  }
  check(document.documentElement.scrollWidth<=innerWidth+1,'横向溢出',document.documentElement.scrollWidth);
  check(!window.__errs.length,'脚本异常',window.__errs);
  return issues;
})
"""


def run(c, token):
    from db import get_conn

    shots = desk.seed(token)
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO worker_node(worker_id,pid,host,heartbeat_at,version)
               VALUES('layout',1,'offline',datetime('now','localtime','-1 day'),'fixture')"""
        )
    failures = []
    for theme in ("day", "night"):
        guard = c.cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            source=f"localStorage.setItem('fv.theme','{theme}')",
        )
        c.cmd("Page.navigate", url=bc.BASE + f"/?layout={theme}#production")
        assert bc.wait_for(
            c,
            f"location.search==='?layout={theme}' && !!window.q && !!q('#pb-episode')"
            f" && document.documentElement.dataset.theme==='{theme}'",
        )
        c.cmd(
            "Page.removeScriptToEvaluateOnNewDocument", identifier=guard["identifier"]
        )
        for w, h in SIZES:
            bc.viewport(c, w, h)
            c.cmd("Emulation.setTouchEmulationEnabled", enabled=w <= 820)
            for page, opt, ready in (
                ("production", {}, "[data-records=episodes] [data-ep]"),
                ("projects", {}, "#proj-rows .row-pick"),
                ("shot", {"param": str(shots[1][0])}, "#sw-trim-in-num"),
                ("pipeline", {"sub": 2}, "#sp-worker-history"),
                ("generate", {}, "#gen-rows [data-job]"),
            ):
                assert c.eval(f"""(async()=>{{const {{renderView}}=await import('/js/router.js');
                  return await renderView('{page}',{json.dumps(opt)})}})()""")
                assert bc.wait_for(c, f"!!q('{ready}')"), (
                    page,
                    w,
                    c.eval("window.__errs"),
                )
                if page == "shot":
                    c.eval(
                        "q('[data-panel=preview]').click();q('.sd-motion').open=true"
                    )
                modes = {
                    "pipeline": ("normal", "expanded"),
                    "generate": ("normal", "batch"),
                }
                for mode in modes.get(page, ("normal",)):
                    if mode == "batch":
                        c.eval("q('#gen-batch-toggle').click()")
                        assert bc.wait_for(c, "!!q('#gen-rows [data-select-job]')")
                    if mode == "expanded":
                        c.eval("q('#sp-worker-history').click()")
                        assert bc.wait_for(c, "!!q('[data-records=workers] tbody tr')")
                    for name, detail in c.eval(f"{PROBE}('{page}','{mode}')"):
                        failures.append((name, theme, w, mode, detail))
                if page in ("pipeline", "generate"):
                    selector = (
                        "#sp-worker-history"
                        if page == "pipeline"
                        else "#gen-batch-toggle"
                    )
                    c.eval(f"q('{selector}').click()")
                    assert bc.wait_for(
                        c,
                        "!!q('#sp-worker-history') && !q('[data-records=workers] tbody tr')"
                        if page == "pipeline"
                        else "!q('#gen-rows [data-select-job]') && !!q('#gen-rows [data-job]')",
                    )
            print(theme, w, "累计异常", len(failures))
    return failures


def main():
    if not __debug__:
        raise RuntimeError("禁止跳过断言")
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--frontend", type=Path)
    source.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    os.environ.update(
        FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_PILOT_DESKTOP_PREPARATION="0"
    )
    mutation = MUTATIONS.get(args.mutation)
    frontend = (
        bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(args.frontend)
    )
    with (
        frontend as root,
        bc.isolated_browser(bc.FORM_RECORDER, frontend=root) as (c, token),
        closing(c.s),
    ):
        failures = run(c, token)
    if mutation:
        assert {f[0] for f in failures} == {mutation[3]}, failures
        print("指定断言识别变异", mutation[3], len(failures))
    else:
        assert not failures, failures
        print("通过 · 2 主题 ×", len(SIZES), "档 × 7 个页面状态")


if __name__ == "__main__":
    main()
