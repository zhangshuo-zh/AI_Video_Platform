"""无须修改系统时间，验证同一租约在写入、监控、回收时的判定。"""
import sqlite3
import threading

import pytest

from db import get_conn
import lease_clock
from lease_heartbeat import heartbeat
from repositories.jobs import jobs, JobOwnershipLost
from services.jobs_pkg.views import job_detail_view
import worker


@pytest.fixture
def leased(clean_queue, fresh_project, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(lease_clock, "BOOT_ID", "test-boot")
    monkeypatch.setattr(lease_clock, "monotonic", lambda: clock[0])
    row = jobs.create({"project_id": fresh_project(), "capability": "text", "kind": "text",
                       "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1"})
    claimed = jobs.claim_next("holder", 60)
    assert claimed["id"] == row["id"] and claimed["lease_deadline"] == 160
    return row["id"], clock


def test_clock_jump_and_expired_owner(leased):
    jid, clock = leased
    assert jobs.set_running(jid, "holder")
    # 模拟墙钟已越过显示日期，但实际只过去 30 秒。
    with get_conn() as conn:
        conn.execute("UPDATE job SET lease_until='2000-01-01', lease_wall_snapshot='2000-01-01' WHERE id=?", (jid,))
    clock[0] = 130
    assert not job_detail_view(jobs.get(jid))["lease_expired"]
    assert jobs.queue_health(600)["expired_leases"] == 0
    assert jobs.recover_stale()["failed"] == 0
    assert not jobs.renew(jid, "other", 60)
    assert jobs.renew_running(jid, "holder", 60)
    assert jobs.get(jid)["lease_deadline"] == 190
    # 墙钟仍在未来，单调时钟恰好到期。回收前也禁止复活或提交。
    clock[0] = 190
    assert jobs.queue_health(600)["expired_leases"] == 1
    assert job_detail_view(jobs.get(jid))["lease_expired"]
    assert not jobs.renew(jid, "holder", 60)
    assert not jobs.renew_running(jid, "holder", 60)
    with pytest.raises(JobOwnershipLost):
        jobs.succeed(jid, "holder", "", [], 1)
    with pytest.raises(JobOwnershipLost):
        jobs.fail(jid, "holder", "error", "failed")
    with pytest.raises(JobOwnershipLost):
        jobs.needs_attention(jid, "holder", "unknown", "unknown", "verify")
    with pytest.raises(JobOwnershipLost):
        jobs.cancelled(jid, "holder")
    assert jobs.recover_stale()["failed"] == 1
    assert jobs.get(jid)["lease_deadline"] is None
    assert jobs.recover_stale()["failed"] == 0


@pytest.mark.parametrize("boot", [None, "new-boot"])
def test_clock_fallback_after_restart(leased, monkeypatch, boot):
    jid, clock = leased
    clock[0] = 999
    monkeypatch.setattr(lease_clock, "BOOT_ID", boot)
    assert jobs.recover_stale()["failed"] == 0
    with get_conn() as conn:
        conn.execute("UPDATE job SET lease_until='2000-01-01', lease_wall_snapshot='2000-01-01' WHERE id=?", (jid,))
    clock[0] = 1
    assert jobs.recover_stale()["failed"] == 1


def test_expired_claim_never_starts(leased, monkeypatch):
    jid, clock = leased
    clock[0] = 161
    monkeypatch.setattr(worker, "_validate", lambda *_: pytest.fail("失效作业不能开始执行"))
    worker.process(jobs.get(jid), "holder")
    assert jobs.status_of(jid) == "starting"
    assert jobs.recover_stale()["failed"] == 1


def test_heartbeat_recovers_then_stops_on_lost_owner(leased):
    jid, clock = leased
    clock[0] = 120
    done = threading.Event()
    calls = []

    def renew():
        calls.append(threading.current_thread())
        if len(calls) == 1:
            raise sqlite3.DatabaseError("synthetic")
        if len(calls) == 2:
            return jobs.renew(jid, "holder", 60)
        done.set()
        return jobs.renew(jid, "old-owner", 60)

    with heartbeat(0.01, renew):
        assert done.wait(3)
        calls[0].join(1)
        assert not calls[0].is_alive()
    assert len(calls) == 3 and len(set(calls)) == 1
    assert jobs.get(jid)["lease_deadline"] == 180


def test_mock_renew_recovers_then_loses_ownership(leased, monkeypatch):
    jid, _ = leased
    calls = []

    def renew(*args):
        calls.append(args)
        if len(calls) == 1:
            raise sqlite3.DatabaseError("private-details")
        return False

    monkeypatch.setattr(worker.jobs, "renew", renew)
    monkeypatch.setattr(worker, "_validate", lambda *_: ({"sleep": .35, "text": "test"}, None))
    worker.process(jobs.get(jid), "holder")
    assert len(calls) == 2 and jobs.status_of(jid) == "running"
    logs, outputs = worker.jobfiles.ensure_dirs(jid)
    assert not list(outputs.iterdir())
    text = (logs / "run.log").read_text()
    assert "DatabaseError" in text and "private-details" not in text


def test_worker_initial_probe_recovery(monkeypatch):
    calls = []

    def recover():
        calls.append("probe")
        if len(calls) == 1:
            raise sqlite3.DatabaseError("synthetic")
        return {"failed": 0, "cancelled": 0}

    monkeypatch.setattr(worker, "_install_signals", lambda: None)
    monkeypatch.setattr(worker, "STOP", False)
    monkeypatch.setattr(worker.jobs, "recover_stale", recover)
    for module in (worker.pipeline, worker.seasons, worker.agents, worker.asset_batches):
        monkeypatch.setattr(module, "tick", lambda: None)
    monkeypatch.setattr(worker, "run_once", lambda *a, **kw: calls.append("ran"))
    assert worker.main(["--once"]) == 0
    assert calls == ["probe", "probe", "ran"]


@pytest.mark.parametrize("persistent", [False, True])
def test_terminal_retry_never_reexecutes(leased, monkeypatch, persistent):
    jid, clock = leased
    attempts, executions = [], []
    succeed = jobs.succeed

    def finish(*args, **kwargs):
        attempts.append(args[0])
        if persistent or len(attempts) == 1:
            raise sqlite3.DatabaseError("private")
        return succeed(*args, **kwargs)

    def run(*args):
        executions.append(jid)
        return [], 1

    monkeypatch.setattr(worker, "_validate", lambda *_: ({}, None))
    monkeypatch.setattr(worker, "_run_mock", run)
    monkeypatch.setattr(jobs, "succeed", finish)
    worker.process(jobs.get(jid), "holder")
    assert executions == [jid]
    assert len(attempts) == (3 if persistent else 2)
    if persistent:
        assert jobs.status_of(jid) == "running"
        clock[0] = 200
        assert jobs.recover_stale()["failed"] == 1
        assert jobs.get(jid)["error_code"] == "worker_lost"
    else:
        assert jobs.status_of(jid) == "succeeded"


def test_upgrade_preserves_live_legacy_lease(tmp_path, monkeypatch):
    import db
    import migrate

    path = tmp_path / "legacy.db"
    monkeypatch.setattr(migrate, "DB_PATH", path)
    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(lease_clock, "BOOT_ID", "current-boot")
    migrations = migrate._discover()
    with monkeypatch.context() as patch:
        patch.setattr(migrate, "_discover", lambda: [(v, p) for v, p in migrations if v < 80])
        migrate.migrate(verbose=False)
    with get_conn() as conn:
        conn.execute("INSERT INTO app_user(username,display_name,password_hash) VALUES('old','Old','test')")
        conn.execute("INSERT INTO project(name,owner_id) VALUES('legacy',1)")
        conn.execute("""INSERT INTO job(project_id,capability,kind,execution_mode,provider_code,model_code,
                                        status,worker_id,lease_until)
                        VALUES(1,'text','text','local','mock','mock-1','running','old',
                               datetime('now','localtime','+60 seconds'))""")
    assert migrate.migrate(verbose=False) >= 1
    assert migrate.migrate(verbose=False) == 0
    assert jobs.get(1)["lease_deadline"] is None
    assert jobs.recover_stale()["failed"] == 0
    assert jobs.renew(1, "old", 60)
    row = jobs.get(1)
    assert row["lease_boot_id"] == "current-boot" and row["lease_deadline"] > lease_clock.monotonic()
    assert row["lease_wall_snapshot"] == row["lease_until"]
