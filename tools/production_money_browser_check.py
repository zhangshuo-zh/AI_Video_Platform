"""生产工作台成本回归。默认只造历史账目，--snapshot 只读复制指定 SQLite 库。"""

from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import production_browser_check as bc


def seed(token):
    """造历史账目，在测试副本里直接完成记录，不调用供应商。"""
    from db import get_conn
    from repositories.jobs import jobs

    pid = bc.api("/api/projects", token, "POST", {"name": "计费校验"})["id"]
    bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "第一集"})
    for currency, micros, status in [
        ("CNY", 250_000, "known"),
        ("EUR", 1_000_000, "known"),
        ("JPY", 2_000_000, "known"),
        ("CNY", 423_000, "pending_reconciliation"),
        ("USD", 13_500, "known"),
        ("USD", 9_000_000, "not_billable"),
        (None, None, "pending_reconciliation"),
    ]:
        job = jobs.create(
            dict(
                project_id=pid,
                capability="video",
                kind="video_cloud",
                execution_mode="cloud",
                provider_code="mock",
                model_code="mock-1",
                currency=currency,
                cost_micros=micros,
                billable_status=status,
            )
        )
        with get_conn() as db:
            actual = {"EUR": 1, "JPY": 0}.get(currency)
            db.execute("UPDATE job SET status='succeeded', actual_cost_micros=? WHERE id=?", (actual, job["id"]))
    bc.api("/api/projects", token, "POST", {"name": "空白项目"})


def expected(db, pid):
    """从逐笔金额独立重算，不引用被测代码的 SQL 或汇总函数。"""
    amounts = {}
    count = unpriced = 0
    for mode, code, micros, status, actual in db.execute(
        "SELECT execution_mode,currency,cost_micros,billable_status,actual_cost_micros FROM job WHERE project_id=?",
        (pid,),
    ):
        count += 1
        if actual is not None:
            micros = actual
        if not (code or "").strip() or micros is None:
            unpriced += int(mode == "cloud")
        elif mode == "cloud" and status in ("known", "pending_reconciliation"):
            amounts[code] = amounts.get(code, 0) + micros
    return count, unpriced, dict(sorted(amounts.items()))


def check_project(c, token, db, project, screenshots):
    from repositories.projects import projects

    pid = project["id"]
    count, unpriced, micros = expected(db, pid)
    amounts = {key: round(value / 1_000_000, 4) for key, value in micros.items()}
    base = f"/api/projects/{pid}"
    ledger = bc.api(f"/api/jobs/costs?project_id={pid}", token)
    dash = bc.api(base + "/dashboard", token)
    for rows, field in [
        (ledger["currencies"], "total_micros"),
        (project["costs"], "total_micros"),
        (dash["costs"], "micros"),
    ]:
        assert {row["currency"]: row[field] for row in rows} == micros, (pid, field)
    assert ledger["unpriced_jobs"] == unpriced
    episodes = bc.api(base + "/episodes", token)
    stages = {}
    for suffix in [
        "",
        *[f"?episode_id={ep['id']}&include_shot_tasks=true" for ep in episodes],
    ]:
        data = bc.api(base + "/production" + suffix, token, timeout=30)
        stats = data["stats"]
        assert (
            stats["jobs_total"] == count
            and stats["money"]["unpriced_cloud"] == unpriced
        )
        assert stats["money"]["by_currency_micros"] == micros, (pid, "币种微单位")
        assert stats["money"]["by_currency"] == amounts, (pid, "币种金额")
        assert "stages" in data["board"] and "next_tasks" in data["board"]
        stages[data["board"]["episode_id"]] = data["board"]["stages"]
    eid = episodes[0]["id"] if episodes else None
    projects.mark_opened(pid)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    bc.mc.go(c, bc.BASE + "/#production")
    # 夜间主题隐藏原生 select，显示同一个分集选择器的 .fv-pick-btn。
    assert (
        bc.wait_for(
            c,
            """visible(q('.pt-queue')) &&
        (visible(q('#pb-episode')) ||
         visible(q('#pb-episode')?.closest('.fv-pick')?.querySelector('.fv-pick-btn')))""",
            timeout=12,
        )
        is True
    ), (pid, "制作待办与分集选择")
    assert c.eval("q('#pb-episode').value") == (str(eid) if eid else "")
    assert (
        c.eval("q('#pb-episode').closest('.page-head').querySelector('p').textContent")
        == project["name"] + " · 生产进度"
    )
    assert c.eval("qa('.view.on h2').some(h=>h.textContent==='各集进度')")
    # 绑定当前分集进度卡，逐行对照接口，不能把等行数的其它表格当作阶段。
    assert c.eval("""qa('.view.on .card').filter(node =>
        node.querySelector('.card-head h2')?.textContent === '本集制作进度').length""") == 1, "分集进度标题"
    stage_rows = c.eval("""(() => {
      const card = qa('.view.on .card').find(node =>
        node.querySelector('.card-head h2')?.textContent === '本集制作进度');
      return [...card.querySelectorAll('table[data-records=stages] tbody tr')].map(row => {
        const button = row.querySelector('[data-plan-stage]');
        return [[...row.cells].slice(0,7).map(td => td.textContent),button.dataset.planStage,
                JSON.parse(button.dataset.goto)];
      });
    })()""")
    assert len(stage_rows) == len(stages[eid]), (pid, "生产阶段数量")
    expected_rows = [
        [[f"{i:02}{stage['label']}", stage["status"], f"{stage['done']}／{stage['total']}",
          *(str(stage[key] or "—") for key in ("pending", "failed", "blocked")), stage.get("note") or ""],
         stage["key"], stage["entry"]]
        for i, stage in enumerate(stages[eid], start=1)
    ]
    assert stage_rows == expected_rows, "生产阶段内容"
    if count:
        line = c.eval("q('[data-project-costs]')?.textContent.replace(/\\s+/g,' ')")
        text = " ｜ ".join(
            f"{amount / 1_000_000:.6f}".rstrip("0").rstrip(".") + " " + code
            for code, amount in micros.items()
        )
        label = "项目计费"
        assert (
            line
            and f"{label} {text or '暂无可汇总金额（本地作业不计价）'}。" in line
        ), "工作台币种与金额"
        assert f"结果待核对 {ledger['result_attention']} 条" in line, "结果待核对笔数"
        assert f"费用待对账 {ledger['pending_cloud']} 笔" in line, "费用待对账笔数"
        assert f"未定价 {unpriced} 条" in line, "未定价笔数"
        c.eval("q('[data-project-costs]').scrollIntoView({block:'center'})")
    else:
        assert c.eval(
            "qa('.view.on .hint').some(h=>h.textContent.includes('这个项目还没有作业记录'))"
        )
    assert not c.eval("window.__errs"), (pid, "浏览器异常")
    bc.capture(c, screenshots, f"production-money-{pid}")
    print(
        f"通过 项目 {pid}，{count} 条作业，{len(episodes)} 集，{len(micros)} 个币种，未定价 {unpriced}",
        flush=True,
    )


def run(snapshot=None, screenshots=None, frontend=None, theme=None):
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    with bc.isolated_browser(
        bc.FORM_RECORDER, frontend=frontend, snapshot=snapshot
    ) as (c, token):
        if theme:
            c.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source=f"localStorage.setItem('fv.theme', '{theme}')",
            )
        if snapshot is None:
            seed(token)
        with closing(
            sqlite3.connect((bc.mc.TMP / "platform.db").as_uri() + "?mode=ro", uri=True)
        ) as db:
            projects = bc.api("/api/projects", token)
            assert projects, "未找到可验收的项目"
            for project in sorted(projects, key=lambda p: p["id"]):
                check_project(c, token, db, project, screenshots)
                if theme:
                    assert c.eval("document.documentElement.dataset.theme") == theme
            print(f"全部 {len(projects)} 个项目通过", flush=True)


MUTATIONS = {
    "amount": ("js/job-money.js", "micros / 1e6", "micros / 1e4", "工作台币种与金额"),
    "unpriced": ("js/views/production.js", "countText(money)", "countText({ ...money, unpriced_cloud: 0 })", "未定价笔数"),
    "stage": ("js/views/production.js", "escapeHtml(s.label)}</", "escapeHtml('错位')}</", "生产阶段内容"),
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, help="可选的数据库路径，原件只读")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--theme", choices=["day", "night"])
    args = parser.parse_args()
    if args.mutation:
        target, old, new, expected_error = MUTATIONS[args.mutation]
        with bc.mutated_frontend(target, old, new) as copy:
            try:
                run(frontend=copy)
            except AssertionError as error:
                if str(error) != expected_error:
                    raise
                print("已拦截", expected_error)
            else:
                raise AssertionError("未发现变异")
    else:
        run(args.snapshot, args.screenshots, theme=args.theme)
