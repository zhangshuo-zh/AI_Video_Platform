"""按集分镜作业摘要覆盖队列分页边界、权限和预览下标。"""
import json
import sqlite3

import pytest

import deps
import jobfiles
from db import transaction
from repositories.jobs import jobs
from test_shots import _episode, _shot


def _job(pid, eid, sid, capability="image", *, status="failed", paths=None):
    with transaction() as conn:
        job = jobs.create({
            "project_id": pid, "episode_id": eid, "shot_id": sid,
            "capability": capability, "kind": "video_local" if capability == "video" else capability, "execution_mode": "local",
            "provider_code": "test", "model_code": "test", "adapter_version": "test",
            "prompt_snapshot": "不应出现在作业摘要", "params": {}, "input_refs": [],
        })
        conn.execute("UPDATE job SET status=?, result_paths_json=? WHERE id=?",
                     (status, json.dumps(paths or []), job["id"]))
    return job["id"]


def _media(pid, eid, sid, capability):
    jid = _job(pid, eid, sid, capability, status="succeeded")
    _, out = jobfiles.ensure_dirs(jid)
    suffix = "mp4" if capability == "video" else "png"
    paths = [out / "report.json", out / f"missing.{suffix}", out / f"valid.{suffix}"]
    paths[0].write_bytes(b"{}")
    paths[2].write_bytes(b"preview")
    with transaction() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                     (json.dumps([jobfiles.relative(p) for p in paths]), jid))
    return jid, paths[2]


@pytest.mark.parametrize("count", [199, 200, 201, 422])
def test_shot_summary_not_truncated(as_role, fresh_project, monkeypatch, count):
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    first, second, third = [_shot(client, eid)["id"] for _ in range(3)]
    image, _ = _media(pid, eid, first, "image")
    video, _ = _media(pid, eid, second, "video")
    with transaction():
        for _ in range(count - 2):
            last = _job(pid, eid, second)
    url = f"/api/episodes/{eid}/shots"
    batches = []
    original = jobfiles.artifacts_many

    def track(manifests):
        batches.append(len(manifests))
        return original(manifests)

    monkeypatch.setattr(jobfiles, "artifacts_many", track)
    monkeypatch.setattr(jobs, "list", lambda *a, **k: pytest.fail("摘要不应读队列页"))
    assert client.get(url).json()[0].get("job_summary") is None
    assert not batches
    result = client.get(url, params={"include_jobs": True})
    assert result.status_code == 200, result.text
    assert "result_paths_json" not in result.text and "不应出现在作业摘要" not in result.text
    rows = {s["id"]: s["job_summary"] for s in result.json()}
    assert rows[first]["total"] == 1
    assert rows[first]["latest"] == {"id": image, "status": "succeeded", "capability": "image"}
    assert rows[first]["preview"].pop("artifact_version")
    assert rows[first]["preview"] == {"job_id": image, "capability": "image", "index": 2}
    assert rows[second]["total"] == count - 1
    assert rows[second]["latest"] == {"id": last, "status": "failed", "capability": "image"}
    assert rows[second]["by_capability"]["video"]["id"] == video
    assert rows[second]["by_capability"]["image"]["total"] == count - 2
    assert rows[second]["preview"].pop("artifact_version")
    assert rows[second]["preview"] == {"job_id": video, "capability": "video", "index": 2}
    assert rows[third] == {"total": 0, "latest": None, "by_capability": {}, "preview": None}
    assert batches == [2]


def test_preview_falls_back_to_image_and_preserves_latest_status(as_role, fresh_project):
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    sid = _shot(client, eid)["id"]
    video, path = _media(pid, eid, sid, "video")
    image, _ = _media(pid, eid, sid, "image")
    latest = _job(pid, eid, sid, "video", status="cancelled")
    url = f"/api/episodes/{eid}/shots?include_jobs=true"
    assert client.get(url).json()[0]["job_summary"]["preview"]["job_id"] == video
    path.unlink()
    summary = client.get(url).json()[0]["job_summary"]
    assert summary["latest"]["id"] == latest
    assert summary["preview"].pop("artifact_version")
    assert summary["preview"] == {"job_id": image, "capability": "image", "index": 2}


def test_summary_respects_permission_and_project(as_role, fresh_project, monkeypatch):
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    sid = _shot(client, eid)["id"]
    _job(pid, eid, sid)
    _job(fresh_project("admin"), eid, sid)
    url = f"/api/episodes/{eid}/shots?include_jobs=true"
    assert client.get(url).json()[0]["job_summary"]["total"] == 1
    original = deps.users.permissions_for
    monkeypatch.setattr(deps.users, "permissions_for", lambda user: original(user) - {"job:read"})
    assert client.get(url).json()[0]["job_summary"] is None


def test_summary_database_failure_is_unknown(as_role, fresh_project, monkeypatch):
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    sid = _shot(client, eid)["id"]
    _job(pid, eid, sid)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("摘要查询失败")

    monkeypatch.setattr(jobs, "shot_job_aggregates", fail)
    result = client.get(f"/api/episodes/{eid}/shots?include_jobs=true")
    assert result.status_code == 200
    assert result.json()[0]["id"] == sid
    assert result.json()[0]["job_summary"] is None
