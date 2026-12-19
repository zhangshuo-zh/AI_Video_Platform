"""工作台到生成中心的异常恢复回归。默认造隔离作业，--snapshot 只读复制指定项目库。"""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

import production_browser_check as bc


def seed(token):
    from db import get_conn
    from repositories.jobs import jobs

    def add(project, status, parent=None, mode="local"):
        row = jobs.retry(jobs.get(parent), None) if parent else jobs.create({
            "project_id": project, "capability": "image", "kind": "image", "model_code": "test",
            "provider_code": "mock", "execution_mode": mode})
        with get_conn() as db:
            db.execute("UPDATE job SET status=?,error_code=? WHERE id=?",
                       (status, "adapter_unavailable" if status == "failed" else None, row["id"]))
        return row["id"]

    pid = bc.api("/api/projects", token, "POST", {"name": "恢复演练"})["id"]
    other = bc.api("/api/projects", token, "POST", {"name": "隔离对照"})["id"]
    add(other, "failed")
    old = add(pid, "failed")
    middle = add(pid, "failed", old)
    last = add(pid, "succeeded", middle)
    current = add(pid, "failed")
    cloud = add(pid, "needs_attention", mode="cloud")
    return pid, old, middle, last, current, cloud


def open_project(c, token, pid):
    from repositories.projects import projects

    projects.mark_opened(pid)
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
    bc.mc.go(c, bc.BASE + "/#production")
    assert bc.wait_for(c, "!!q('.pt-queue')", timeout=12), "工作台未就绪"


def enter(c, scope, pid):
    if scope in ("history", "recovered", "cancelled"):
        c.eval("q('.job-recovery details').open = true")
    c.eval(f"""q('[data-recovery="{scope}"]').click()""")
    assert bc.wait_for(c, f"""q('#gen-project')?.value === '{pid}' &&
        q('#gen-status')?.value === 'recovery-{scope}' && !!q('#gen-rows [data-job]')""", timeout=10), "项目与恢复筛选"
    assert c.eval("q('#gen-show-superseded').closest('label').hidden"), "历史开关冲突"
    return c.eval("qa('#gen-rows [data-job]').map(el=>Number(el.dataset.job))")


def check_flow(c, token):
    from repositories.jobs import jobs

    pid, old, middle, last, current, cloud = seed(token)
    open_project(c, token, pid)
    assert c.eval("q('.job-recovery details').open === false && !q('[data-recovery-clear]')")
    assert enter(c, "history", pid) == [middle, old], "历史记录范围"
    assert not c.eval(f"""q('[data-job="{old}"] [data-retry]') !== null"""), "历史重试保护"
    c.eval(f"""q('[data-job="{old}"] [data-open]').click()""")
    assert bc.wait_for(c, f"""!!q('.job-attempts > div [data-attempt="{last}"]')"""), "定位最终结果"
    c.eval("q('.job-attempts > div [data-attempt]').click()")
    assert bc.wait_for(c, f"q('#gen-drawer-title').textContent === '作业 #{last}'")
    open_project(c, token, pid)
    assert enter(c, "attention", pid) == [cloud]
    assert c.eval(f"""!!q('[data-reconcile="{cloud}"]') && !q('[data-retry="{cloud}"]')"""), "先核对原单"
    c.eval("q('[data-back-production]').click()")
    assert bc.wait_for(c, """!!q('[data-recovery="failed"]')""", timeout=10)
    assert enter(c, "failed", pid) == [current], "当前失败范围"
    c.eval("q('#gen-batch-toggle').click()")
    assert bc.wait_for(c, f"""visible(q('[data-select-job="{current}"]'))""")
    c.eval(f"""q('[data-select-job="{current}"]').click()""")
    assert c.eval("q('#gen-drawer').hidden && !q('#gen-batch-retry-btn').disabled"), "勾选只加入重试列表"
    c.eval("q('#gen-batch-toggle').click()")
    c.eval(f"""q('[data-retry="{current}"]').click()""")
    assert bc.wait_for(c, "visible(q('[data-d-ok]'))")
    c.eval("q('[data-d-ok]').click()")
    assert bc.wait_for(c, """!q('#gen-rows [data-job]') && !!q('#gen-drawer-body [data-attempt]')"""), "重试后打开新作业"
    new = jobs.get(current)["superseded_by_job_id"]
    assert new and jobs.get(new)["status"] == "queued"
    assert c.eval("q('#gen-drawer-title').textContent") == f"作业 #{new}"
    assert jobs.retry_count(cloud) == jobs.retry_count(last) == 0
    assert not c.eval("window.__errs")
    print("通过 历史折叠、项目筛选、重试记录、云端核对、单次确认后跟随新作业")


def check_batch(c, token):
    """两页勾选不同项目，逐个核对新作业的项目与原单，防止翻页后丢归属。"""
    from db import get_conn
    from repositories.jobs import jobs

    pid, other = [bc.api("/api/projects", token, "POST", {"name": f"跨页 {i}"})["id"] for i in range(2)]
    ids = [jobs.create({"project_id": project, "capability": "image", "kind": "image", "model_code": "test",
                            "provider_code": "mock", "execution_mode": "local"})["id"]
           for project in [pid] * 20 + [other]]
    with get_conn() as db:
        db.executemany("UPDATE job SET status='failed',error_code='adapter_unavailable' WHERE id=?",
                       [(jid,) for jid in ids])
    c.eval("localStorage.setItem('gen_page_size','20')")
    open_project(c, token, pid)
    enter(c, "failed", pid)
    c.eval("q('#gen-project').value='';q('#gen-project').dispatchEvent(new Event('change',{bubbles:true}))")
    assert bc.wait_for(c, f"""!!q('[data-job="{ids[-1]}"]') && !!q('[data-page="2"]:not(:disabled)')""")
    c.eval("q('#gen-batch-toggle').click()")
    c.eval(f"""q('[data-select-job="{ids[-1]}"]').click();q('[data-page="2"]:not(:disabled)').click()""")
    assert bc.wait_for(c, f"""!!q('[data-select-job="{ids[0]}"]') && !q('[data-select-job="{ids[-1]}"]')""")
    c.eval(f"""q('[data-select-job="{ids[0]}"]').click()""")
    assert "2 项" in c.eval("q('#gen-batch-selected-count').innerText")
    c.eval("q('#gen-batch-retry-btn').click()")
    assert bc.wait_for(c, "visible(q('[data-d-ok]'))")
    c.eval("q('[data-d-ok]').click()")
    assert bc.wait_for(c, "q('#gen-batch-bar').hidden")
    with get_conn() as db:
        actual = db.execute("SELECT project_id, retry_of_job_id FROM job WHERE id>? AND status='queued' "
                            "ORDER BY project_id", (ids[-1],)).fetchall()
    assert [tuple(row) for row in actual] == [(pid, ids[0]), (other, ids[-1])], "翻页后重试项目归属"
    assert not c.eval("window.__errs")
    print("通过 跨页选择保留原项目，未勾选的失败作业不重投")


def check_snapshot(c, token, screens):
    # 从链末反向追溯，独立于服务端正序汇总。在隔离库内只读业务行。
    with closing(sqlite3.connect((bc.mc.TMP / "platform.db").as_uri() + "?mode=ro", uri=True)) as db:
        projects = bc.api("/api/projects", token)
        assert projects
        for project in sorted(projects, key=lambda p: p["id"]):
            pid = project["id"]
            rows = {r[0]: r for r in db.execute(
                "SELECT id,status,retry_of_job_id,superseded_by_job_id FROM job WHERE project_id=?", (pid,))}
            groups = {k: set() for k in ("failed", "history", "recovered", "retrying", "cancelled", "attention", "unverified")}
            for jid, status, parent, child in rows.values():
                if status == "needs_attention":
                    groups["attention"].add(jid)
                if status == "failed":
                    groups["history" if child else "failed"].add(jid)
                if child or status in ("failed", "needs_attention"):
                    continue
                cursor = jid
                while parent:
                    assert parent < cursor and rows[parent][3] == cursor, "源库重试链需人工核实"
                    if rows[parent][1] == "failed":
                        key = {"succeeded": "recovered", "cancelled": "cancelled"}.get(status, "retrying")
                        groups[key].add(jid)
                        break
                    cursor, parent = parent, rows[parent][2]
            expected = {key: len(ids) for key, ids in groups.items()}
            response = bc.api(f"/api/projects/{pid}/production", token, timeout=30)
            stats = response["stats"]
            assert stats["recovery"]["counts"] == expected, (pid, expected)
            open_project(c, token, pid)
            checks = [item for item in response["board"]["handoffs"] if item["kind"] == "attention"]
            if checks:
                for reason, group in [("billing", "billing"), ("result", "attention")]:
                    n = sum(item["attention_kind"] == reason for item in checks)
                    if n:
                        assert bc.wait_for(c, f"""qa('[data-task-group="{group}"] li').length === {n}"""), "本集核对分类"
            populated = [key for key in groups if groups[key]]
            if not populated:
                assert not c.eval("!!q('.job-recovery')")
            else:
                assert c.eval("!!q('[data-recovery-clear]')") == (not groups["failed"] and not groups["attention"])
                for scope in populated:
                    assert c.eval(f"""Number(q('[data-recovery="{scope}"] b')?.textContent)""") == expected[scope]
                    items = bc.api(f"/api/jobs?project_id={pid}&recovery={scope}&limit=50", token)
                    assert [r["id"] for r in items] == sorted(groups[scope], reverse=True)[:50]
                c.eval("q('.job-recovery').scrollIntoView({block:'center'})")
                bc.capture(c, screens, f"summary-{pid}")
                scope = "attention" if groups["attention"] else "recovered" if groups["recovered"] else populated[0]
                ids = enter(c, scope, pid)
                assert ids == sorted(groups[scope], reverse=True)[:len(ids)]
                bc.capture(c, screens, f"queue-{pid}")
            assert not c.eval("window.__errs")
            print("通过", pid, len(rows), expected, flush=True)
        print(f"全部 {len(projects)} 个项目通过")


def run(snapshot=None, screens=None, theme="day", frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend, snapshot=snapshot) as (c, token):
        c.cmd("Page.addScriptToEvaluateOnNewDocument", source=f"localStorage.setItem('fv.theme','{theme}')")
        if snapshot:
            check_snapshot(c, token, screens)
        else:
            check_flow(c, token)
            check_batch(c, token)
        assert c.eval("document.documentElement.dataset.theme") == theme


MUTATIONS = {
    "last": ("const latest = chain.at(-1);", "const latest = chain[0];", "定位最终结果"),
    "attention": ("job.status !== 'needs_attention'", "true", "先核对原单"),
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--theme", choices=["day", "night"], default="day")
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        original, change, failure = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/job-recovery.js", original, change) as copy:
            try:
                run(frontend=copy)
            except AssertionError as exc:
                if str(exc) != failure:
                    raise
                print("已拦截", failure)
            else:
                raise AssertionError("未拦截错误页面")
    else:
        run(args.snapshot, args.screenshots, args.theme)
