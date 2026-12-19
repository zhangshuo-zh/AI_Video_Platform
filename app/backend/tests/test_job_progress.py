"""在正常续租下区分有效进度、日志噪声和无信号。"""
import io
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

import pytest

import jobfiles
import services
from db import get_conn
from repositories.jobs import jobs


def running(pid, wid="progress-reader"):
    row = jobs.create(dict(project_id=pid, capability="video", kind="video_local", model_code="test",
                           provider_code="mock", execution_mode="local"))
    assert jobs.claim_next(wid, 60)["id"] == row["id"]
    assert jobs.set_running(row["id"], wid)
    jobs.heartbeat(wid, os.getpid(), row["id"], "test")
    return row["id"]


def current(jid):
    status = services.worker_status()
    job = next(j for j in status["running_jobs"] if j["id"] == jid)
    codes = {a["code"] for a in status["alerts"] if a.get("job_id") == jid}
    return job["progress_signal"], codes


def old():
    return (datetime.now() - timedelta(minutes=45)).strftime("%Y-%m-%d %H:%M:%S")


def test_missing_log_and_renewal_are_not_real_progress(fresh_project, clean_queue):
    jid = running(fresh_project())
    with get_conn() as db:
        db.execute("UPDATE job SET started_at=? WHERE id=?", (old(), jid))
    assert jobs.renew(jid, "progress-reader", 60)
    signal, codes = current(jid)
    assert codes == {"log_silent"}
    assert signal == {"state": "unknown"}


@pytest.mark.parametrize("phase,line,value", [
    ("download", b"Downloading:  24%|##        | 24/100\r", 24),
    ("encode", b"frame=   53 fps=12.7 q=3.0 size=  100KiB\r", 53),
    ("inference", b"Sampling:  35%|###     | 14/40\n", 35),
])
def test_measured_progress_suppresses_only_silence(fresh_project, clean_queue, phase, line, value):
    from worker_pkg.output import OutputLog
    from worker_pkg.progress import ProgressObserver

    jid = running(fresh_project())
    log = jobfiles.ensure_dirs(jid)[0] / "run.log"
    log.write_text("测试")
    os.utime(log, (time.time() - 2700,) * 2)
    with get_conn() as db:
        db.execute("UPDATE job SET log_path=? WHERE id=?", (jobfiles.relative(log), jid))
    assert current(jid)[1] == {"log_silent"}
    stream = OutputLog(io.StringIO(), (), observe=ProgressObserver(jid, "progress-reader"))
    for i in range(0, len(line), 3):
        stream.write(line[i:i + 3])
    stream.finish()
    signal, codes = current(jid)
    assert (signal["state"], signal["phase"], signal["value"], codes) == ("recent", phase, value, set())
    assert "test" not in json.dumps(signal)
    with get_conn() as db:
        db.execute("UPDATE job SET started_at=datetime('now','localtime','-5 hours') WHERE id=?", (jid,))
    assert current(jid)[1] == {"run_timeout"}
    assert jobs.get(jid)["status"] == "running"


def test_stuck_noisy_output_and_expired_owner(fresh_project, clean_queue):
    jid = running(fresh_project())
    wid = "progress-reader"
    assert not jobs.record_progress(jid, "other", "encode", 12)
    assert jobs.record_progress(jid, wid, "encode", 12)
    with get_conn() as db:
        db.execute("UPDATE job SET resources_json=json_set(resources_json,'$.progress_signal.at',?) WHERE id=?",
                   (old(), jid))
    assert not jobs.record_progress(jid, wid, "encode", 12)
    assert not jobs.record_progress(jid, wid, "encode", 10)
    assert jobs.renew(jid, wid, 60)
    signal, codes = current(jid)
    assert signal["state"] == "stale" and codes == {"progress_stalled"}
    assert jobs.record_progress(jid, wid, "inference", 5)
    assert current(jid)[1] == set()
    with get_conn() as db:
        db.execute("UPDATE job SET lease_until='2001-01-01 00:00:00',lease_deadline=0 WHERE id=?", (jid,))
    assert not jobs.record_progress(jid, wid, "inference", 6)


def test_task_progress_preserves_resources_and_does_not_cross_projects(fresh_project, clean_queue, as_role):
    jid = running(fresh_project("admin"))
    with get_conn() as db:
        db.execute("UPDATE job SET resources_json=? WHERE id=?", ('{"runner":"x"}', jid))
    assert jobs.splice_progress(jid, "progress-reader", .25)
    row = jobs.get(jid)
    assert row["progress"] == .25 and json.loads(row["resources_json"])["runner"] == "x"
    assert current(jid)[0]["value"] == 25
    assert not any(j["id"] == jid for j in as_role("editor").get("/api/worker/status").json()["running_jobs"])
    jobs.succeed(jid, "progress-reader", "", [], 2, resources={"runner": "final"})
    assert "progress_signal" not in json.loads(jobs.get(jid)["resources_json"])
    assert not jobs.record_progress(jid, "progress-reader", "inference", 78)


def test_filtered_output_throttle_and_untrusted_text(monkeypatch):
    from worker_pkg.output import OutputLog
    from worker_pkg.progress import ProgressObserver

    seen = []
    monkeypatch.setattr(jobs, "record_progress", lambda *args: seen.append(args) or True)
    stream = OutputLog(io.StringIO(), ("Sampling: 27%",), observe=ProgressObserver(5, "w"))
    stream.write(b"note: 33%\nSampling: 27%\rDownloading: 102%\rframe=oops\n")
    assert not seen
    stream.write(b"frame=1 fps=25\rframe=2 fps=25\rframe=3 fps=25\r")
    assert seen == [(5, "w", "encode", 1)]
    stream.write(b"Sampling: 10%|#\n")
    assert seen[-1] == (5, "w", "inference", 10)
    assert len(seen) == 2



def test_process_records_progress_while_running(fresh_project, clean_queue, monkeypatch):
    import worker

    pid, wid = fresh_project(), "live-telemetry"
    row = jobs.create(dict(project_id=pid, capability="video", kind="video_local", model_code="test",
                           provider_code="mock", execution_mode="local"))
    job = jobs.claim_next(wid, 60)
    assert job["id"] == row["id"]
    monkeypatch.setattr(worker, "STOP", False)
    monkeypatch.setattr(worker, "_validate", lambda *args: ({}, None))
    observations = []

    def run(job, params, log, worker_id, db):
        with subprocess.Popen([sys.executable, "-c", "print('frame=42 fps=20')"],
                              stdout=subprocess.PIPE, start_new_session=True) as proc:
            worker._pump(proc, log, job, worker_id, deadline=time.monotonic() + 10)
        state = jobs.get(job["id"])
        observations.append((state["status"], jobfiles.stat_log(state["log_path"])["exists"],
                             current(job["id"])[0]["value"]))
        return [], 20

    monkeypatch.setattr(worker, "_run_mock", run)
    worker.process(job, wid)
    assert observations == [("running", True, 42)]
    assert jobs.get(job["id"])["status"] == "succeeded"
