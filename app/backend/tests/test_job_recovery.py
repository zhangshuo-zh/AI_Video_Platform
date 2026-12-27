"""从历史尝试到当前待办，验证工作台、队列分页、详情及重投边界。"""
import json

import services
from db import get_conn
from repositories.jobs import jobs


def _job(pid, status="failed", *, mode="local", code="adapter_unavailable", parent=None):
    if parent is None:
        row = jobs.create(dict(project_id=pid, capability="image", kind="image",
                               execution_mode=mode, provider_code="mock", model_code="m"))
    else:
        row = jobs.retry(jobs.get(parent), None)
    with get_conn() as db:
        db.execute("UPDATE job SET status=?,error_code=? WHERE id=?",
                   (status, code if status in ("failed", "needs_attention") else None, row["id"]))
    return row["id"]


def _stats(c, pid):
    response = c.get(f"/api/projects/{pid}/production")
    assert response.status_code == 200, response.text
    return response.json()["stats"]


def _ids(c, pid, outcome, **params):
    r = c.get("/api/jobs", params=dict(project_id=pid, recovery=outcome, **params))
    assert r.status_code == 200, r.text
    return [j["id"] for j in r.json()], int(r.headers["X-Total-Count"])


def test_失败次数与恢复组数分开且只认本项目重试关系(as_role, fresh_project, clean_queue):
    c = as_role("admin")
    pid = fresh_project()
    old = _job(pid)
    second = _job(pid, parent=old)
    end = _job(pid, "succeeded", parent=second)
    _job(pid, "succeeded")
    _job(fresh_project())
    stats = _stats(c, pid)
    assert stats["by_status"]["failed"] == 2
    rec = stats["recovery"]
    assert rec["counts"] == dict(failed=0, attention=0, recovered=1, retrying=0,
                                 cancelled=0, history=2, unverified=0)
    assert rec["current_errors"] == []
    assert _ids(c, pid, "recovered") == ([end], 1)
    assert _ids(c, pid, "history", limit=1) == ([second], 2)
    assert _ids(c, pid, "history", limit=1, offset=1) == ([old], 2)
    assert _ids(c, pid, "history", before_id=second) == ([old], 2)
    assert _ids(c, pid, "history", execution_mode="cloud") == ([], 0)
    assert _ids(c, pid, "history", q=str(second)) == ([second], 1)
    assert _ids(c, pid, "failed") == ([], 0)
    detail = c.get(f"/api/jobs/{old}").json()
    assert [x["id"] for x in detail["retry_chain"]] == [old, second, end]
    assert not detail["retryable"]
    assert c.get(f"/api/jobs?project_id={pid}&recovery=other").status_code == 422


def test_只保留末次失败且恢复过程不冒充成功(as_role, fresh_project, clean_queue):
    c, pid = as_role("editor"), fresh_project()
    old = _job(pid)
    failed = _job(pid, parent=old, code="worker_lost")
    _job(pid, "succeeded")  # 同项目同能力的新作业不能证明这次失败已解决
    cancel = _job(pid, "cancelled", parent=_job(pid))
    _job(pid, "cancelled")
    rec = _stats(c, pid)["recovery"]
    assert rec["counts"]["failed"] == rec["counts"]["cancelled"] == 1
    assert [(v["error_code"], v["n"]) for v in rec["current_errors"]] == [("worker_lost", 1)]
    assert _ids(c, pid, "cancelled") == ([cancel], 1)
    assert _ids(c, pid, "failed") == ([failed], 1)
    r = c.post(f"/api/jobs/{failed}/retry")
    assert r.status_code == 202
    latest = r.json()["id"]
    assert _ids(c, pid, "retrying") == ([latest], 1)
    assert _ids(c, pid, "recovered") == ([], 0)
    assert _ids(c, pid, "failed") == ([], 0)
    assert c.post(f"/api/jobs/{failed}/retry").json()["id"] == latest
    assert jobs.retry_count(failed) == 1
    jobs.request_cancel(latest)


def test_云端结果不明即使后续成功也要核对原单(as_role, fresh_project, clean_queue):
    c, pid = as_role("admin"), fresh_project()
    original = _job(pid, "needs_attention", mode="cloud", code="provider_network")
    _job(pid, "succeeded", parent=original)
    assert _ids(c, pid, "attention") == ([original], 1)
    listed = c.get(f"/api/jobs?project_id={pid}&status=needs_attention&hide_superseded=true")
    assert [j["id"] for j in listed.json()] == [original]
    assert _stats(c, pid)["recovery"]["counts"]["attention"] == 1
    assert _ids(c, pid, "recovered") == ([], 0)
    assert c.post(f"/api/projects/{pid}/jobs/retry-failed", json={}).json()["retried_count"] == 0
    jobs.reconcile(original, "failed", 0, "已核实", None)
    assert _ids(c, pid, "attention") == ([], 0)
    assert _stats(c, pid)["recovery"]["counts"]["recovered"] == 1


def test_异常链路不跨项目不死循环(as_role, fresh_project, clean_queue):
    c, pid = as_role("admin"), fresh_project()
    bad, loop, other = _job(pid), _job(pid), _job(fresh_project(), "succeeded")
    with get_conn() as db:
        for parent, child in [(bad, other), (loop, loop)]:
            db.execute("UPDATE job SET superseded_by_job_id=? WHERE id=?", (child, parent))
            db.execute("UPDATE job SET retry_of_job_id=? WHERE id=?", (parent, child))
    assert _ids(c, pid, "unverified") == ([loop, bad], 2)
    assert _ids(c, pid, "recovered") == ([], 0)
    assert c.post(f"/api/jobs/{bad}/retry").status_code == 409
    assert [j["id"] for j in jobs.retry_chain(bad)] == [bad]
    assert [j["id"] for j in jobs.retry_chain(loop)] == [loop]
    assert _stats(c, pid)["recovery"]["counts"]["unverified"] == 2


def test_空项目与缺少错误码(as_role, fresh_project, clean_queue):
    c, pid = as_role("admin"), fresh_project()
    assert not any(_stats(c, pid)["recovery"]["counts"].values())
    _job(pid, code=None)
    rec = _stats(c, pid)["recovery"]
    assert rec["counts"]["failed"] == 1 and rec["current_errors"][0]["n"] == 1


def test_无主筛选先于翻页且保留恢复与搜索范围(as_role, fresh_project, clean_queue):
    c, pid = as_role("admin"), fresh_project()
    tag = f"孤立作业-{pid}-"

    def page(**kwargs):
        r = c.get("/api/jobs", params=dict(orphan_only=True, q=tag, limit=20, **kwargs))
        assert r.status_code == 200, r.text
        return [j["id"] for j in r.json()], int(r.headers["X-Total-Count"])

    old = _job(pid)
    latest = _job(pid, "succeeded", parent=old)
    other = [_job(pid) for _ in range(20)]
    with get_conn() as db:
        db.execute("UPDATE job SET prompt_snapshot=? WHERE project_id=?", (tag, pid))
    assert page() == ([], 0)
    with get_conn() as db:
        db.execute("UPDATE job SET project_id=NULL WHERE id IN (?,?)", (old, latest))
    assert page() == ([latest, old], 2)
    assert page(execution_mode="cloud") == ([], 0)
    assert page(hide_superseded=True) == ([latest], 1)
    assert page(recovery="history", hide_superseded=True) == ([old], 1)
    assert page(recovery="recovered") == ([latest], 1)
    assert page(status="failed", capability="image") == ([old], 1)
    for n in (1, 20, 21):
        with get_conn() as db:
            db.execute("UPDATE job SET project_id=NULL WHERE id IN (SELECT id FROM job "
                       "WHERE project_id=? ORDER BY id LIMIT ?)", (pid, n - 1))
        assert page(status="failed")[1] == n
        if n == 20:
            assert page(status="failed", offset=20) == ([], 20)
    assert page(status="failed") == (list(reversed(other)), 21)
    assert page(status="failed", offset=20) == ([old], 21)
    assert page(status="failed", before_id=other[0]) == ([old], 21)
    with get_conn() as db:
        db.execute("UPDATE job SET project_id=? WHERE prompt_snapshot=?", (pid, tag))


def test_无主筛选拒绝越权与混用范围(as_role, fresh_project):
    pid = fresh_project()
    manager = as_role("admin")
    for key in ("project_id", "episode_id", "shot_id"):
        r = manager.get(f"/api/jobs?orphan_only=true&{key}={pid}")
        assert r.status_code == 422 and "X-Total-Count" not in r.headers
    assert manager.get("/api/jobs?orphan_only=true&active_only=true").status_code == 422
    c = as_role("editor")
    r = c.get("/api/jobs?orphan_only=true")
    assert r.status_code == 403 and "X-Total-Count" not in r.headers
    assert c.get("/api/jobs?orphan_only=false").status_code == 200


def test_在产累计失败与工作台同范围并保留重投原单(as_role, fresh_project, clean_queue):
    manager, editor = as_role("admin"), as_role("editor")
    # outsider 是整套权限测试中固定的无项目账号，不能给它留下任何可见作业。
    pid, archived, private = fresh_project(), fresh_project(), fresh_project("admin")
    tag = f"累计失败-{pid}-"

    def costs(client, **params):
        return client.get("/api/jobs/costs", params=dict(active_only=True, **params)).json()["total_jobs"]

    def page(client, **params):
        r = client.get("/api/jobs", params=dict(active_only=True, status="failed", q=tag, limit=1, **params))
        assert r.status_code == 200, r.text
        return [j["id"] for j in r.json()], int(r.headers["X-Total-Count"])

    before = costs(manager), costs(editor)
    old = _job(pid)
    _job(pid, "succeeded", parent=old)
    current = _job(pid)
    hidden = _job(private)
    _job(archived)
    orphan = _job(pid)
    with get_conn() as db:
        db.execute("UPDATE job SET prompt_snapshot=? WHERE project_id IN (?,?,?)", (tag, pid, private, archived))
        db.execute("UPDATE project SET status='archived' WHERE id=?", (archived,))
        db.execute("UPDATE job SET project_id=NULL WHERE id=?", (orphan,))
    try:
        assert page(manager) == ([hidden], 3)
        assert page(editor) == ([current], 2)
        assert page(editor, before_id=current) == ([old], 2)
        assert page(editor, recovery="failed") == ([current], 1)
        assert page(editor, hide_superseded=True) == ([current], 1)
        assert page(editor, project_id=archived) == ([], 0)
        assert editor.get(f"/api/jobs?active_only=true&project_id={private}").status_code == 404
        assert (costs(manager), costs(editor)) == (before[0] + 4, before[1] + 3)
        assert costs(manager, project_id=archived) == 0
        for client in (manager, editor):
            r = client.get("/api/jobs?active_only=true&status=failed&limit=1")
            assert int(r.headers["X-Total-Count"]) == client.get("/api/workbench").json()["counts"]["jobs_failed"]
    finally:
        with get_conn() as db:
            db.execute("UPDATE job SET project_id=? WHERE id=?", (pid, orphan))


def test_删项目后实时快照保留空归属且仅管理员可见(as_role, fresh_project, clean_queue):
    keep, drop = fresh_project(), fresh_project()
    kept = _job(keep, "succeeded")
    orphan = _job(drop, "succeeded")
    services.delete_project_cascade(drop, "实时队列测试")

    def snapshot(role, scope=""):
        response = as_role(role).get(f"/api/events/stream?once=1{scope}")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert len(frames) == 1
        return {row["id"]: row["project_id"] for row in frames[0]["jobs"]}

    all_jobs = snapshot("admin")
    assert all_jobs[orphan] is None and all_jobs[kept] == keep
    assert snapshot("admin", f"&project_id={keep}") == {kept: keep}
    visible = snapshot("editor")
    assert kept in visible and orphan not in visible
    assert orphan not in snapshot("outsider")
