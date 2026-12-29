"""项目、当前页、通知与两个作业抽屉使用同一份真实 API 数据，禁止向供应商发请求。"""
import argparse
from pathlib import Path

import production_browser_check as bc
from platform_ui_browser_check import RECORDER, key, select, wait


def seed(token):
    from db import get_conn
    from repositories.jobs import jobs

    def project(name):
        return bc.api("/api/projects", token, "POST", {"name": name})["id"]

    pid = project("账单对照")
    other = project("其他项目")

    def add(p, status, price, currency, actual=None):
        jid = jobs.create({"project_id": p, "execution_mode": "cloud", "provider_code": "mock", "model_code": "test",
                               "kind": "video_cloud", "capability": "video", "cost_micros": price, "currency": currency,
                               "unit_price_micros": price, "quantity": 1, "unit": "second",
                               "billable_status": "known" if actual is not None else "pending_reconciliation"})["id"]
        with get_conn() as db:
            db.execute("""UPDATE job SET status=?,actual_cost_micros=?,error_code=?,error_message=? WHERE id=?""",
                       (status, actual, "adapter_unavailable" if status == "failed" else None,
                        "<b>错误原文</b>" * 20 if status == "failed" else "", jid))
        return jid

    def local(p, status, hours=0):
        jid = jobs.create({"project_id": p, "execution_mode": "local", "provider_code": "mock", "model_code": "test",
                               "kind": "video_local", "capability": "video"})["id"]
        with get_conn() as db:
            db.execute("UPDATE job SET status=?,elapsed_ms=? WHERE id=?", (status, hours * 3_600_000, jid))

    local(other, "queued")
    local(other, "succeeded", 2)
    usd = add(other, "needs_attention", None, "USD")
    no_unit = add(pid, "needs_attention", None, None)
    for _ in range(13):
        add(pid, "succeeded", 200, "CNY", 0)
    local(pid, "succeeded", 1)
    for status in ("queued", "starting", "running", "cancel_requested"):
        local(pid, status)
    actual = add(pid, "failed", 2_000_000, "USD", 250_000)
    missing = add(pid, "needs_attention", None, "CNY")
    local(None, "running", 4)  # 管理员可见。即使折叠，也算在本页和全部可见机时里。
    return pid, other, actual, missing, usd, no_unit


def check_currency(c, jid, unit, screens):
    wait(c, f"!!q('#gen-row-reconcile-{jid}')", "原单核对按钮")
    c.eval(f"q('#gen-row-reconcile-{jid}').click()")
    wait(c, f"!q('#reconcile-modal').hidden && q('#rc-title').innerText.endsWith('#{jid}')", "当前核对单号")
    assert c.eval("q('#rc-amount').labels[0].textContent") == f"实际金额（{unit}）", f"原单单位 {unit}"
    assert c.eval("q('#rc-amount').value==='' && q('#rc-decision').value==='pending'")
    bc.capture(c, screens, f"核对-{unit}")
    c.eval("q('#rc-cancel').click()")


def check_page(c, size, active, matching, *, folded=False):
    stats = c.eval("""q('#gen-stats').innerText""")
    activity = c.eval("""visible(q('[data-page-activity]')) && q('[data-page-activity]').innerText""")
    expected = f"本页 {size} 条 · 活跃 {active}" + ("（含折叠项）" if folded else "")
    assert activity == expected, ("本页活跃数", activity, expected)
    assert c.eval("q('#gen-stats .gen-stat:nth-child(3) b').innerText") == str(matching) and "当前匹配" in stats, stats
    assert c.eval("""qa('#gen-stats [data-queue-filter]').map(el => el.innerText.trim())""") == [
        "2 全机等待", "4 全机运行"], ("全机队列", stats)


def check_ledger(c, scope, hours, pending, total, name=None):
    wait(c, "visible(q('[data-ledger-counts]'))", "成本账已返回")
    heading, counts, timing = c.eval("""['#gen-cost-scope','[data-ledger-counts]','#gen-stats [data-machine-time]']
      .map(s => visible(q(s)) ? q(s).innerText : '')""")
    assert scope + "累计" in heading and scope + "累计" in counts, ("累计范围", heading, counts)
    if name:
        assert name in heading, ("所选项目名称", heading, name)
    assert c.eval("visible(q('[data-cost-basis]'))"), "累计范围说明"
    assert f"结果待核对 {pending} 条 · 费用待对账 {pending} 笔 · 未定价 {pending} 条" in counts, counts
    prefix = scope.removesuffix("作业") + "累计机时"
    assert prefix in timing and timing.replace(prefix, "").strip() == f"{hours:.2f} 小时", (
        "累计机时", timing, prefix, hours)
    assert f"{scope}累计 {total} 条" in counts, ("累计作业数", counts, total)


def check_scopes(c, pid, other):
    check_ledger(c, "全部可见作业", 7, 3, 25)
    check_page(c, 20, 5, 25, folded=True)
    assert c.eval("visible(q('#gen-orphan-toggle')) && qa('#gen-rows [data-job]').length===19")
    c.eval("q('#gen-orphan-toggle').click()")
    wait(c, "qa('#gen-rows [data-job]').length===20", "展开无主作业")
    check_page(c, 20, 5, 25)
    select(c, "project", "__active__")
    check_ledger(c, "在产项目", 3, 3, 24)
    check_page(c, 20, 4, 24)
    c.eval("q('#gen-project').addEventListener('change',()=>window.beforeOrphans=moneyReads,{capture:true,once:true})")
    select(c, "project", "__orphan__")
    wait(c, "q('#gen-cost').innerText.includes('不汇总')", "无主只查原单")
    assert c.eval("""visible(q('#gen-cost-scope')) && q('#gen-cost-scope').innerText.includes('无主作业 · 仅查原单')
        && !visible(q('[data-cost-basis]')) && moneyReads===beforeOrphans
        && !q('[data-machine-time],[data-ledger-counts],#gen-cost .cost-tile')""")
    check_page(c, 1, 1, 1)
    select(c, "project", other)
    check_ledger(c, "所选项目", 2, 1, 3, "其他项目")
    check_page(c, 3, 1, 3)
    select(c, "project", pid)
    check_ledger(c, "所选项目", 1, 2, 21, "账单对照")
    select(c, "status", "cancelled")
    wait(c, "visible(q('[data-clear-filters]'))", "状态筛选无匹配")
    check_page(c, 0, 0, 0)
    check_ledger(c, "所选项目", 1, 2, 21, "账单对照")
    c.eval("q('[data-clear-filters]').click()")
    check_ledger(c, "全部可见作业", 7, 3, 25)
    check_page(c, 20, 5, 25, folded=True)
    c.eval("failCosts=true;q('#gen-refresh').click()")
    wait(c, "visible(q('[data-retry-cost]'))", "费用读取失败可重试")
    assert c.eval("!q('[data-machine-time],[data-ledger-counts],#gen-cost .cost-tile')"), ("费用失败不留旧账",)
    check_page(c, 20, 5, 25, folded=True)
    c.eval("failCosts=false;q('[data-retry-cost]').click()")
    check_ledger(c, "全部可见作业", 7, 3, 25)
    print("全机与本页活跃、所选/在产/全部累计机时 1/3/7 小时、无主、清除筛选及费用失败重试通过", flush=True)


def run(screens, frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        pid, other, actual, missing, usd, no_unit = seed(token)
        bc.viewport(c, 1280, 720)
        bc.mc.go(c, bc.BASE + "/#generate")
        wait(c, "!!q('[data-ledger-counts]')", "读取全机可见作业")
        c.eval("""window.changes=0; window.failCosts=false; const original=window.fetch;
          window.fetch=(input, init={})=>{
            const path=new URL(input.url || input, location.href).pathname;
            if (failCosts && path==='/api/jobs/costs') return Promise.resolve(new Response('{}',{status:503}));
            if (path.startsWith('/api/jobs')
                && (init.method || 'GET')!=='GET') { changes++; throw Error('禁止提交'); }
            return original(input,init);
          }; q('#bell-btn').click()""")
        wait(c, "!!q('[data-notice-costs]')", "通知可见作业")
        assert "结果待核对 3 条 · 费用待对账 3 笔 · 未定价 3 条" in c.eval("q('[data-notice-costs]').textContent")
        c.eval("q('#bell-btn').click()")
        check_scopes(c, pid, other)
        select(c, "status", "needs_attention")
        check_currency(c, usd, "USD", screens)
        select(c, "status", "")
        select(c, "project", pid)
        wait(c, """q('[data-ledger-counts]')?.textContent.includes('所选项目')
             && q('[data-ledger-counts]')?.textContent.includes('结果待核对 2 条')
             && q('[data-page-costs]')?.textContent.includes('未定价 1 条')""", "项目与当前页独立")
        check_page(c, 20, 4, 21)
        project = c.eval("q('[data-ledger-counts]').textContent")
        assert "费用待对账 2 笔 · 未定价 2 条" in project
        assert c.eval("""q('#gen-cost').innerText.includes('$0.25') && q('#gen-cost').innerText.includes('¥0.00')""")
        wait(c, """!!q('[data-page="2"]:not(:disabled)')""", "有第二页")
        c.eval("""q('[data-page="2"]').click()""")
        wait(c, "qa('#gen-rows [data-job]').length===1", "第二页只有一条")
        check_page(c, 1, 0, 21)
        check_ledger(c, "所选项目", 1, 2, 21, "账单对照")
        assert "当前页 · 结果待核对 1 条 · 费用待对账 1 笔 · 未定价 1 条" in c.eval("q('[data-page-costs]').textContent")
        assert c.eval("q('[data-ledger-counts]').textContent") == project
        check_currency(c, no_unit, "币种未登记", screens)
        c.eval("""q('[data-page="1"]').click()""")
        wait(c, "qa('#gen-rows [data-job]').length===20", "返回第一页")
        c.eval(f"""q('[data-job="{missing}"] [data-open]').click()""")
        wait(c, "!!q('#gen-drawer-body [data-reconcile]')", "缺价原单")
        assert c.eval("""!q('#gen-drawer-body [data-retry]') && q('#gen-drawer-body').innerText.includes('未定价')""")
        c.eval("q('#gen-drawer-body [data-reconcile]').click()")
        assert c.eval("q('#rc-amount').value==='' && q('#rc-decision').value==='pending'")
        assert c.eval("q('#rc-amount').labels[0].textContent") == "实际金额（CNY）", "复用后显示 CNY"
        print("原单 USD、缺失币种和 CNY 切换通过", flush=True)
        key(c, "Escape")
        c.eval(f"""q('#gen-drawer-close').click();q('[data-job="{actual}"] [data-open]').click()""")
        wait(c, "!!q('#gen-drawer-body [data-retry]')", "已核对失败可逐条重试")
        c.eval("""(async()=>{
          const {bindAssetJobDrawer}=await import('/js/views/asset-job-drawer.js');
          const root=document.createElement('section');
          document.body.append(root);
          root.innerHTML='<div data-ad-gens-fold><button data-ad-job-open="ACTUAL">查看</button></div>'
            +'<div id="ad-job-drawer" hidden tabindex="-1"><button id="ad-job-drawer-close">关闭</button>'
            +'<div id="ad-job-drawer-body"></div></div>';
          bindAssetJobDrawer(root,()=>{});
        })()""".replace("ACTUAL", str(actual)))
        confirmations = []
        for prefix, retry in (("gen", "data-retry"), ("ad-job", "data-ad-retry-job")):
            if prefix == "ad-job":
                c.eval("q('[data-ad-job-open]').click()")
            body = f"#{prefix}-drawer-body"
            button = f"{body} [{retry}]"
            wait(c, f"!!q('{button}')", "重试入口")
            text = c.eval(f"q('{body}').textContent")
            assert all(value in text for value in ("实付已核对", "$0.25", "$2.00", "较预计 −$1.75", "查看完整错误"))
            assert c.eval(f"q('{body} .drawer-err details p').innerHTML.includes('&lt;b&gt;')")
            c.eval(f"q('{button}').click()")
            wait(c, "!!q('.ui-confirm:not([hidden]) .retry-chain')", "确认框展示重试链")
            assert c.eval("document.activeElement === q('[data-d-cancel]')")
            assert c.eval("q('[data-d-ok]').textContent.includes('可能再计费')")
            confirmations.append(c.eval("q('[data-d-body]').innerText"))
            bc.capture(c, screens, f"{prefix}-费用确认")
            if prefix == "gen":
                c.eval("window.originButton=q('#gen-drawer-body [data-retry]');document.dispatchEvent(new Event('visibilitychange'))")
                wait(c, "originButton !== q('#gen-drawer-body [data-retry]')", "轮询确实更新过按钮")
            key(c, "Escape")
            if not bc.wait_for(c, f"document.activeElement === q('{button}')", timeout=2):
                raise AssertionError((prefix, "取消回焦", c.eval("""[document.activeElement.outerHTML.slice(0,130),
                    q('.ui-confirm').hidden, q('#gen-drawer').hidden, q('#ad-job-drawer').hidden]""")))
            c.eval(f"q('#{prefix}-drawer-close').click()")
        assert confirmations[0] == confirmations[1] and "$0.25" in confirmations[0]
        # 确认期间该原单变为不可重试，不能把焦点交给同页的另一笔。
        c.eval(f"""q('[data-job="{actual}"] [data-open]').click()""")
        wait(c, "!!q('#gen-drawer-body [data-retry]')", "再次打开原单")
        c.eval("q('#gen-drawer-body [data-retry]').click()")
        wait(c, "!!q('.ui-confirm:not([hidden]) .retry-chain')", "再次预览")
        from db import get_conn
        with get_conn() as db:
            db.execute("UPDATE job SET status='needs_attention' WHERE id=?", (actual,))
        c.eval("document.dispatchEvent(new Event('visibilitychange'))")
        wait(c, "!!q('#gen-drawer-body [data-reconcile]') && !q('#gen-drawer-body [data-retry]')", "重试失效")
        key(c, "Escape")
        wait(c, "q('.ui-confirm').hidden", "关闭过期确认")
        assert c.eval("!document.activeElement.closest('[data-retry],[data-reconcile],[data-open]')")
        assert c.eval("changes") == 0, "取消后不能写入作业"
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("全机可见 3、项目 2、当前页 1，双抽屉实付、负差额、缺价、转义与取消回焦通过，未跳到其他作业，前端零写请求")


MUTATIONS = {
    "total": ("costs.total_jobs ?? '—'", "state.total", "累计作业数"),
    "page": ("本页 ${state.jobs.length} 条 · 活跃", "本页 ${state.total} 条 · 活跃", "本页活跃数"),
    "project": ("specific ? ' · ' + projectName", "false ? ' · ' + projectName", "所选项目名称"),
    "active": ("activeOnly: query.active_only", "activeOnly: false", "累计机时"),
    "stale": ("? costsResult.value : null;", "? costsResult.value : state.costs;", "费用失败不留旧账"),
}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("需要开启断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    if args.mutation:
        old, new, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/views/generate.js", old, new) as copy:
            try:
                run(args.screenshots, copy)
            except AssertionError as exc:
                if not exc.args or not isinstance(exc.args[0], tuple) or exc.args[0][0] != expected:
                    raise
                print("精确拦截", exc)
            else:
                raise AssertionError("变异未检出 " + expected)
    else:
        run(args.screenshots)
