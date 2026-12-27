"""管理区页内布局回归。隔离账号和临时库，禁止启动任务或写运行时路径。

直接执行验收日夜模式。--screens 留存展开后的截图，--mutations 在副本回退对齐规则。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import operations_browser_check as op

bc = op.bc

# 固定相邻只读、已配置和空路径三种记录，不依赖运行机器的环境或用户文件。
RECORDER = (
    op.REC
    + """
(() => {
  const request = window.fetch;
  window.fetch = async (url, opts) => {
    const response = await request(url, opts);
    const {pathname,searchParams} = new URL(url.url || url, location.href);
    if (pathname === '/api/secret-values') {
      return Response.json({kek_ready:true,items:[
        {env_name:'TEST_TOKEN_A',present:false,source:'none'},
        {env_name:'TEST_TOKEN_B',present:true,source:'db',preview:'…abcd',length:20}
      ]});
    }
    if (pathname === '/api/worker/overview' || pathname === '/api/worker/status') {
      const data = await response.json();
      (data.status || data).history_count = 1;
      return Response.json(data);
    }
    if (pathname === '/api/providers/validations' && searchParams.get('date_from') === '2026-01-15') {
      const rows = [2,1].map(id=>({
        id,created_at:'2026-01-15 09:20',kind_label:'环境检查',state:'ok',job_id:id,
        model:'test-model-for-long-wrapped-lines-'+id,capability:'视频',backend:'测试',
        provider:'本机',detail:'第一段说明和第二段说明需要跨行展示，以便确认窄屏的行高。'
      }));
      return Response.json(rows,{headers:{'X-Total-Count':'2'}});
    }
    if (pathname !== '/api/runtime-paths') return response;
    const data = await response.json();
    data.items = data.items.map(({env_name,label,hint}, i) => ({
      env_name,label,hint,locked:i===0,state:i<2?'ok':'unknown',detail:'',
      effective:i<2?'/fixtures/runtime':'',saved_value:i===1?'/fixtures/runtime':'',
      source:i===0?'env':i===1?'web':'default'
    }));
    return Response.json(data);
  };
  window.box = el => {
    const target = el.closest('.fv-pick')?.querySelector('.fv-pick-btn') || el;
    const r = target.getBoundingClientRect();
    if (!target.checkVisibility() || !r.width || !r.height) throw Error('控件不可见 ' + el.outerHTML);
    return [r.left,r.top,r.width,r.height].map(Math.round);
  };
})();
"""
)

PAGES = (
    (
        "system-config",
        2,
        "tr:has([data-rp-clear])",
        "[data-rp-input],[data-rp-save],[data-rp-clear]",
    ),
    ("models", 0, ".ml-library .filters", "#repo-search,#repo-source"),
    (
        "models",
        3,
        ".mc-val-filterbar",
        "#mc-val-filter-state,#mc-val-filter-kind,#mc-val-reset,#mc-val-extra > summary,#mc-val-provider,#mc-val-model,#mc-val-from,#mc-val-to,#mc-val-apply",
    ),
    (
        "models",
        4,
        ".ls-tools:has([data-find-sample])",
        "[data-owner-filter],[data-find-sample],[data-set=assets]",
    ),
    (
        "agents",
        0,
        ".chatgpt-usage-controls",
        "[data-usage-days],[data-usage-scope],[data-usage-refresh]",
    ),
)


def aligned(*items):
    return max(r[1] for r in items) - min(r[1] for r in items) <= 1


def check_monitor(c, check, tag, width, rects, screens):
    # 只测进程工具条几何，禁止触发进程操作。
    worker = c.eval(
        "['#mc-wp-count','#mc-wp-start','#mc-daemon-desired','#mc-daemon-sync'].map(s=>box(q(s)))"
    )
    check("worker-height", len({r[3] for r in worker}) == 1)
    assert c.eval("!!q('#mc-worker-history')"), tag
    check(
        "offline-fit",
        c.eval("q('.mc-offline-bar').scrollWidth<=q('.mc-offline-bar').clientWidth+1"),
    )
    if width <= 760:
        check(
            "empty-inset",
            abs(c.eval("box(q('#mc-val-rows td[colspan]'))[0]") - rects[0][0]) <= 1,
        )
    if width >= 380:
        check("date-line", aligned(*rects[-3:-1]))
    if width == 390:
        check(
            "date-columns",
            all(a[::2] == b[::2] for a, b in zip(rects[4:6], rects[6:8])),
        )
    if width <= 760:
        check(
            "empty-height",
            c.eval(
                "q('.mc-val-scroll').scrollHeight <= q('.mc-val-scroll').clientHeight+1"
            ),
        )
        c.eval("q('#mc-val-from').value='2026-01-15';q('#mc-val-apply').click()")
        assert bc.wait_for(
            c,
            "document.querySelectorAll('#mc-val-rows .mc-val-slot').length===2",
        ), tag
        check(
            "history-rows",
            c.eval("""qa('#mc-val-rows tr').every(row=>{
          const outer=row.getBoundingClientRect();
          return [...row.cells].every(cell=>cell.getBoundingClientRect().bottom <= outer.bottom+1 &&
            cell.scrollHeight <= cell.clientHeight+1 && cell.scrollWidth <= cell.clientWidth+1);
        })"""),
        )
        check(
            "history-inset",
            abs(c.eval("box(q('#mc-val-rows .mc-val-slot'))[0]") - rects[0][0]) <= 1,
        )
        if screens:
            c.eval(
                "q('#mc-val-rows').scrollIntoView({block:'center',behavior:'instant'})"
            )
            bc.capture(c, screens, tag + "-history", delay=50)
        bc.P.click(c, "#mc-val-reset")
        assert (
            bc.wait_for(
                c,
                "document.querySelector('#mc-val-rows')?.innerText.includes('还没有验证记录')",
            )
            is True
        ), tag


def measure(c, page, sub, anchor, selectors, width, touch, theme, screens):
    tag = f"{theme}-{width}-{page}{sub}"
    c.eval(
        f"(async()=>{{await (await import('/js/router.js')).renderView('{page}',{{sub:{sub}}})}})()"
    )
    assert (
        bc.wait_for(
            c,
            f"document.body?.dataset.view==='{page}' && !!document.querySelector('{anchor}')",
        )
        is True
    ), (
        tag,
        c.eval(
            "[location.hash,document.body.dataset.view,errors,document.body.innerText.slice(0,200)]"
        ),
    )
    if page == "agents":
        for panel in ("[data-chatgpt-plan]", "[data-cg-usage]"):
            bc.P.click(c, panel + " > summary")
        assert bc.wait_for(
            c, "!!document.querySelector('[data-cg-usage][open] .usage-chart')"
        ), tag
    if sub == 3:
        bc.P.click(c, "#mc-val-extra > summary")
        assert c.eval("q('#mc-val-extra').open"), tag
    c.eval(f"""(async()=>{{
      await document.fonts.ready;
      q('{anchor}').scrollIntoView({{block:'center',behavior:'instant'}});
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
    }})()""")
    if screens:
        bc.capture(c, screens, tag, delay=50)
    rects = c.eval(
        f"'{selectors}'.split(',').map(s=>box(q('{anchor}').querySelector(s)))"
    )
    assert c.eval(
        "!errors.length && !writes.length && document.documentElement.scrollWidth <= innerWidth + 1"
    ), (
        tag,
        c.eval("[errors,writes,document.documentElement.scrollWidth]"),
    )
    assert all(x >= 0 and x + w <= width + 1 for x, y, w, h in rects), (tag, rects)
    failures = []

    def check(name, ok):
        if not ok:
            failures.append(name)

    if page == "agents":
        check(
            "usage-gap",
            c.eval("""(() => {
              const [summary,chart,detail]=qa('[data-usage-content] > div').map(box);
              const before=chart[1]-summary[1]-summary[3], after=detail[1]-chart[1]-chart[3];
              return before >= 8 && Math.abs(before-after) <= 1;
            })()"""),
        )
        check(
            "usage-title",
            c.eval("""(() => {
              const title=q('.chatgpt-usage-summary > span');
              return title.offsetHeight <= parseFloat(getComputedStyle(title).lineHeight) + 1;
            })()"""),
        )

    heights = [r[3] for r in rects]
    if page == "system-config":
        assert c.eval("qa('[data-sv]').length === 2"), tag
        check(
            "secret-cells",
            c.eval("qa('[data-sv] td').every(td=>td.scrollWidth<=td.clientWidth+1)"),
        )
        check(
            "path-size",
            len(set(heights)) == 1 and min(heights) >= (42 if width <= 1200 else 28),
        )
        check("path-line", aligned(*rects))
        if width == 820:
            left, right = c.eval(
                "qa('tr[data-rp]').slice(0,2).map(tr=>[...tr.cells].map(box))"
            )
            check(
                "path-cards",
                right[0][0] > left[0][0]
                and all(aligned(a, b) for a, b in zip(left, right)),
            )
    else:
        check(
            f"{page}{sub}-size",
            len(set(heights)) == 1 and min(heights) >= (40 if touch else 34),
        )
        if sub == 3:
            check_monitor(c, check, tag, width, rects, screens)
        elif sub == 4:
            check("sample-line", aligned(*rects[-2:]))
        elif page == "models" and width == 320:
            check("catalog-width", rects[0][::2] == rects[1][::2])
        elif width >= 820:
            check("filter-line", aligned(*rects))
    if screens and width in (320, 390, 820) and page == "system-config":
        c.eval(
            "q('#mc-secret-values').scrollIntoView({block:'center',behavior:'instant'})"
        )
        bc.capture(c, screens, tag + "-secrets", delay=50)
    if screens and width == 320 and sub == 3:
        c.eval(
            "q('.mc-offline-bar').scrollIntoView({block:'center',behavior:'instant'})"
        )
        bc.capture(c, screens, tag + "-offline", delay=50)
    print(tag, failures or "PASS", rects, flush=True)
    return failures


def run(frontend, screens):
    failures = set()
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        project = bc.api("/api/projects", token, "POST", {"name": "清江渡", "tags": []})
        episode = bc.api(
            f"/api/projects/{project['id']}/episodes", token, "POST", {"title": "归舟"}
        )
        bc.api(
            "/api/context",
            token,
            "PUT",
            {"project_id": project["id"], "episode_id": episode["id"]},
        )
        print(c.cmd("Browser.getVersion")["product"])
        for theme in ("night", "day"):
            setting = c.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source=f"localStorage.setItem('fv.theme','{theme}')",
            )
            # 直接从待测页进入，先确认路由已挂载，避免刚进入应用就与启动导航抢占视图。
            c.cmd("Page.navigate", url=bc.BASE + f"/?layout={theme}#system-config/2")
            assert (
                bc.wait_for(
                    c,
                    f"document.readyState==='complete' && document.documentElement?.dataset.theme==='{theme}' && "
                    "document.body?.dataset.view==='system-config' && !!document.querySelector('[data-rp-clear]')",
                )
                is True
            ), theme
            c.cmd(
                "Page.removeScriptToEvaluateOnNewDocument",
                identifier=setting["identifier"],
            )
            for width, height, touch in (
                (820, 1180, True),
                (390, 844, True),
                (320, 680, True),
                (800, 960, False),
                (1440, 900, False),
                (2560, 1440, False),
            ):
                c.cmd("Emulation.setTouchEmulationEnabled", enabled=touch)
                bc.viewport(c, width, height)
                for page in PAGES:
                    failures.update(measure(c, *page, width, touch, theme, screens))
    print(json.dumps(sorted(failures)), flush=True)
    return bool(failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--mutations", action="store_true")
    args = parser.parse_args()
    if not __debug__ or (args.mutations and args.frontend != bc.mc.H.FRONTEND):
        parser.error("变异仅用于当前源码，所有检查必须启用断言")
    if run(args.frontend.resolve(strict=True), args.screens):
        return 1
    if args.mutations:
        original = ":is([data-rp-input],[data-rp-save],[data-rp-clear])"
        with bc.mutated_frontend(
            "css/parameter-touch.css", original, ":is([data-rp-input],[data-rp-clear])"
        ) as altered:
            test = subprocess.run(
                [sys.executable, __file__, "--frontend", str(altered)],
                check=False,
                text=True,
                stdout=subprocess.PIPE,
                timeout=150,
            )
            assert (
                test.returncode == 1
                and test.stdout.splitlines()[-1] == '["path-line", "path-size"]'
            ), test.stdout
            print("PASS 保存按钮高度回退命中路径尺寸和行对齐断言")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
