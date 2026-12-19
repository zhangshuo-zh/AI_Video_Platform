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
        jid = jobs.create(dict(project_id=p, execution_mode="cloud", provider_code="mock", model_code="test",
                               kind="video_cloud", capability="video", cost_micros=price, currency=currency,
                               unit_price_micros=price, quantity=1, unit="second",
                               billable_status="known" if actual is not None else "pending_reconciliation"))["id"]
        with get_conn() as db:
            db.execute("""UPDATE job SET status=?,actual_cost_micros=?,error_code=?,error_message=? WHERE id=?""",
                       (status, actual, "adapter_unavailable" if status == "failed" else None,
                        "<b>错误原文</b>" * 20 if status == "failed" else "", jid))
        return jid

    usd = add(other, "needs_attention", None, "USD")
    no_unit = add(pid, "needs_attention", None, None)
    for _ in range(18):
        add(pid, "succeeded", 200, "CNY", 0)
    actual = add(pid, "failed", 2_000_000, "USD", 250_000)
    missing = add(pid, "needs_attention", None, "CNY")
    return pid, actual, missing, usd, no_unit


def check_currency(c, jid, unit, screens):
    wait(c, f"!!q('#gen-row-reconcile-{jid}')", "原单核对按钮")
    c.eval(f"q('#gen-row-reconcile-{jid}').click()")
    wait(c, f"!q('#reconcile-modal').hidden && q('#rc-title').innerText.endsWith('#{jid}')", "当前核对单号")
    assert c.eval("q('#rc-amount').labels[0].textContent") == f"实际金额（{unit}）", f"原单单位 {unit}"
    assert c.eval("q('#rc-amount').value==='' && q('#rc-decision').value==='pending'")
    bc.capture(c, screens, f"核对-{unit}")
    c.eval("q('#rc-cancel').click()")


def run(screens):
    with bc.isolated_browser(RECORDER) as (c, token):
        pid, actual, missing, usd, no_unit = seed(token)
        bc.viewport(c, 1280, 720)
        bc.mc.go(c, bc.BASE + "/#generate")
        wait(c, "!!q('[data-ledger-counts]')", "读取全机可见作业")
        c.eval("""window.changes=0; const original=window.fetch;
          window.fetch=(input, init={})=>{
            if (new URL(input.url || input, location.href).pathname.startsWith('/api/jobs')
                && (init.method || 'GET')!=='GET') { changes++; throw Error('禁止提交'); }
            return original(input,init);
          }; q('#bell-btn').click()""")
        wait(c, "!!q('[data-notice-costs]')", "通知可见作业")
        assert "结果待核对 3 条 · 费用待对账 3 笔 · 未定价 3 条" in c.eval("q('[data-notice-costs]').textContent")
        c.eval("q('#bell-btn').click()")
        select(c, "status", "needs_attention")
        check_currency(c, usd, "USD", screens)
        select(c, "status", "")
        select(c, "project", pid)
        wait(c, """q('[data-ledger-counts]')?.textContent.includes('所选项目')
             && q('[data-ledger-counts]')?.textContent.includes('结果待核对 2 条')
             && q('[data-page-costs]')?.textContent.includes('未定价 1 条')""", "项目与当前页独立")
        project = c.eval("q('[data-ledger-counts]').textContent")
        assert "费用待对账 2 笔 · 未定价 2 条" in project
        assert c.eval("""q('#gen-cost').innerText.includes('$0.25') && q('#gen-cost').innerText.includes('¥0.00')""")
        wait(c, """!!q('[data-page="2"]:not(:disabled)')""", "有第二页")
        c.eval("""q('[data-page="2"]').click()""")
        wait(c, "qa('#gen-rows [data-job]').length===1", "第二页只有一条")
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    run(args.screenshots)
