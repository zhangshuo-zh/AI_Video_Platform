"""Only explicitly bound queued jobs can be attributed to an instance."""
import json
from itertools import count

import pytest

from db import get_conn
from repositories.engine_instances import engine_instances, engine_probe_log
from repositories.jobs import jobs
from repositories.jobs_parts.observations import engine_queue_impacts


_PORTS = count(46780)


@pytest.fixture
def instance(clean_queue, monkeypatch):
    # 只登记测试端点，不进行网络探活。测试共用库，结束后清掉本用例的实例。
    import config
    monkeypatch.setattr(config, "ENGINE_IMPACT_WINDOW_SECONDS", 900)
    created = []

    def make():
        url = f"http://127.0.0.1:{next(_PORTS)}"
        row = engine_instances.create(dict(engine_code="comfyui", display_name="测试引擎", endpoint=url))
        created.append(row["id"])
        return row

    yield make
    with get_conn() as db:
        for iid in created:
            db.execute("UPDATE job SET status='cancelled' WHERE engine_instance_id=? AND status='queued'", (iid,))
            db.execute("DELETE FROM engine_instance WHERE id=?", (iid,))


def enqueue(pid, row=None):
    return jobs.create(dict(project_id=pid, capability="image", kind="image",
                            model_code="test", provider_code="comfyui", execution_mode="local",
                            engine_instance_id=row["id"] if row else None))["id"]


def probe(row, state, *, endpoint=None):
    engine_probe_log.record(row["id"], {"state": state, "detail": "diagnostic private"},
                            engine_code=row["engine_code"], endpoint=endpoint or row["endpoint"])


def test_only_queued_bound_jobs_and_visible_projects(fresh_project, as_role, instance):
    p, private = fresh_project(), fresh_project("admin")
    a, b = instance(), instance()
    first = enqueue(p, a)
    enqueue(p, a)
    enqueue(p)
    enqueue(p, b)
    other = enqueue(private, a)
    for item in [a, b]:
        probe(item, "missing")
    assert not engine_queue_impacts(None, 900)
    probe(a, "missing")
    probe(b, "ok")
    assert len(engine_queue_impacts(None, 900)) == 2
    assert engine_queue_impacts(set(), 900) == []
    assert engine_queue_impacts({p}, 900) == [
        dict(project_id=p, engine_instance_id=a["id"], job_id=first, affected_count=2)]
    client = as_role("editor")
    for _ in range(2):
        alerts = client.get("/api/worker/status").json()["alerts"]
        matches = [a for a in alerts if a["code"] == "engine_queue_impact"]
        assert len(matches) == 1
        assert matches[0]["job_id"] == first and matches[0]["affected_count"] == 2
        assert "diagnostic private" not in json.dumps(matches) and "127.0.0.1" not in json.dumps(matches)
    assert len(engine_probe_log.recent(a["id"])) == 2
    assert jobs.get(other)["status"] == "queued"
    with get_conn() as db:
        db.execute("UPDATE job SET status='cancelled' WHERE id=?", (first,))
    assert engine_queue_impacts({p}, 900)[0]["affected_count"] == 1
    probe(a, "ok")
    assert not engine_queue_impacts(None, 900)


@pytest.mark.parametrize("interruption", ["ok", "unknown", "old", "different", "disabled"])
def test_temporary_failure_or_changed_endpoint_is_not_an_outage(interruption, fresh_project, instance):
    a = instance()
    pid = fresh_project()
    enqueue(pid, a)
    probe(a, "missing")
    if interruption in ("ok", "unknown"):
        probe(a, interruption)
    elif interruption == "old":
        with get_conn() as db:
            db.execute("UPDATE engine_probe_log SET created_at='2000-01-01' WHERE instance_id=?", (a["id"],))
    elif interruption == "different":
        probe(a, "missing", endpoint="http://127.0.0.1:8999")
    else:
        engine_instances.update(a["id"], {"enabled": False})
    probe(a, "missing")
    assert engine_queue_impacts(None, 900) == []


def test_recovery_is_scoped_to_exact_instance(fresh_project, instance):
    a, b = instance(), instance()
    pid = fresh_project()
    for row in (a, b):
        enqueue(pid, row)
        probe(row, "missing")
        probe(row, "missing")
    assert len(engine_queue_impacts({pid}, 900)) == 2
    probe(a, "ok")
    assert [r["engine_instance_id"] for r in engine_queue_impacts({pid}, 900)] == [b["id"]]
