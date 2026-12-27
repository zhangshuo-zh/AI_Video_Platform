"""审核凭据与按件选用，包含未重新渲染前的签字、清单和并发替换。"""
import hashlib
import json
import os

import pytest

import file_state
import jobfiles
import services
from schemas.review import ReviewSignIn
from db import get_conn
from repositories.jobs import jobs
from repositories.reviews import reviews
from test_review_checklist import _has_ffmpeg, _video_job as _real_video
from test_shot_workbench import _setup, _video_job


@pytest.fixture
def candidate(as_role, clean_queue):
    client = as_role("editor")
    pid, eid, (sid,) = _setup(client)
    row = _video_job(pid, eid, sid, client)
    src = jobfiles.artifact_at(row["result_paths_json"], 0)
    other = src.with_name("alternative.mp4")
    other.write_bytes(b"second")
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                     (json.dumps([jobfiles.relative(src), jobfiles.relative(other)]), row["id"]))
    return client, jobs.get(row["id"]), src, other


def _sign(c, job, anchor, decision="approved", version=None):
    return c.post(f"/api/jobs/{job['id']}/review-sign", json={
        "base_version": version or services.artifact_version(job), "decision": decision, "anchor": anchor})


def test_multifile_conflicts_are_resolved_explicitly(candidate):
    c, job, first, second = candidate
    result = _sign(c, job, "artifact").json()
    assert result["media_index"] is None and result["block_reason"] and not result["whole_approved"]
    result = _sign(c, job, "artifact:1").json()
    assert result["media_index"] == 1 and result["whole_approved"]
    sign = reviews.signs("job", job["id"])[1]
    assert json.loads(sign["artifact_sha256_json"]) == [
        hashlib.sha256(path.read_bytes()).hexdigest() for path in (first, second)]
    conflict = _sign(c, job, "artifact:0").json()
    assert conflict["media_index"] is None and "多件" in conflict["block_reason"]
    resolved = _sign(c, job, "artifact:0", "returned").json()
    assert resolved["media_index"] == 1 and not resolved["block_reason"]
    denied = _sign(c, job, "artifact", "returned").json()
    assert denied["media_index"] is None and "冲突" in denied["block_reason"]
    assert not denied["whole_approved"]


def test_missing_signed_media_never_falls_back_for_delivery(candidate):
    c, job, first, second = candidate
    assert _sign(c, job, "artifact:1").status_code == 200
    second.unlink()
    state = services.load_artifact_states([job])[job["id"]]
    assert not state.approved and state.block_reason and state.sign is None
    assert _sign(c, job, "artifact").status_code == 409
    assert _sign(c, job, "artifact:1").status_code == 409
    assert _sign(c, job, "artifact:0").json()["media_index"] == 0
    assert first.is_file()


def test_same_length_replacement_invalidates_checks_and_stale_batch(candidate):
    c, job, _, second = candidate
    url = f"/api/jobs/{job['id']}/review"
    body = {"items": [{"code": "content.matches_prompt", "state": "pass"}],
            "base_version": services.artifact_version(job)}
    assert c.post(url + "-checklist", json=body).json()["human"][0]["state"] == "pass"
    assert _sign(c, job, "artifact:1").status_code == 200
    stamp = second.stat()
    second.write_bytes(b"strike")
    os.utime(second, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    state = c.get(url).json()
    assert state["stale"] and not state["signatures"] and state["base_version"] != body["base_version"]
    assert c.get(url + "-checklist").json()["human"][0]["state"] is None
    assert c.post(url + "-checklist", json=body).status_code == 409
    assert _sign(c, job, "artifact:1", version=body["base_version"]).status_code == 409
    batch = c.post("/api/jobs/review-batch", json={
        "items": [{"job_id": job["id"], "anchor": "artifact:1", "base_version": body["base_version"]}],
        "decision": "rejected"}).json()
    assert batch["refused"] == 1 and "版本" in batch["results"][0]["reason"]


def test_review_while_file_changes_does_not_sign(candidate, monkeypatch, people):
    _, job, _, second = candidate
    original = jobs.get

    def swap(jid):
        row = original(jid)
        if jid == job["id"]:
            second.write_bytes(b"strike")
        return row

    old = services.artifact_version(job)
    monkeypatch.setattr(jobs, "get", swap)
    payload = ReviewSignIn(anchor="artifact:1", decision="approved", base_version=old)
    with pytest.raises(services.ReviewNotReviewable, match="版本"):
        services.job_review_sign(job, payload, people["editor"])
    assert not reviews.signs("job", job["id"])


def test_list_cache_cannot_skip_a_forced_content_check(candidate, monkeypatch):
    _, job, _, _ = candidate
    seen = []
    read = hashlib.file_digest

    def capture(file, name):
        seen.append(file.name)
        return read(file, name)

    monkeypatch.setattr(file_state.hashlib, "file_digest", capture)
    a = services.artifact_version(job, verify=True)
    assert services.artifact_version(job) == a and len(seen) == 2
    assert services.artifact_version(job, verify=True) == a and len(seen) == 4


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要真实 FFmpeg")
def test_checklist_probes_exact_file(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _real_video(c, pid, eid, sid)
    good = jobfiles.artifact_at(job["result_paths_json"], 0)
    bad = good.with_name("invalid.mp4")
    bad.write_bytes(b"bad")
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                     (json.dumps([jobfiles.relative(bad), jobfiles.relative(good)]), job["id"]))
    url = f"/api/jobs/{job['id']}/review-checklist"
    assert c.get(url + "?artifact_index=0").json()["counts"]["auto_blocking"] == 1
    assert c.get(url + "?artifact_index=1").json()["counts"]["auto_blocking"] == 0
    assert c.get(url + "?artifact_index=2").status_code == 422
    assert c.post(url + "?artifact_index=-1", json={}).status_code == 422
    assert c.get(url).json()["counts"]["auto_blocking"] == 1


@pytest.mark.parametrize("provider", ["local-import", "fastmetal"])
def test_changed_original_cannot_be_signed_over(as_role, clean_queue, provider):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    with get_conn() as conn:
        conn.execute("UPDATE job SET provider_code=?, params_json=?, resources_json=? WHERE id=?",
                     (provider, json.dumps({"sha256": sha}), json.dumps({"artifact_sha256": [sha]}), job["id"]))
    assert _sign(c, job, "artifact").status_code == 200
    path.write_bytes(b"z" * path.stat().st_size)
    assert _sign(c, job, "artifact").status_code == 409
    assert _sign(c, job, "artifact", "returned").status_code == 200


def test_proof_is_required_even_when_short_version_still_matches(candidate):
    c, job, _, _ = candidate
    assert _sign(c, job, "artifact:1").status_code == 200
    with get_conn() as conn:
        conn.execute("UPDATE review_item SET artifact_sha256_json=NULL WHERE target_kind='job' AND target_id=?",
                     (job["id"],))
    state = services.load_artifact_states([job])[job["id"]]
    assert not state.approved and len(state.history) == 1 and not state.current
    assert "历史" in state.block_reason
    assert _sign(c, job, "artifact:1").json()["media_index"] == 1


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要真实 FFmpeg")
def test_未齐清单复用单件原片探测且可签前重新检查(as_role, clean_queue, monkeypatch):
    import reviewkit
    from composition import validators
    from repositories.content import shots

    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    sample = _real_video(c, pid, eid, sid)
    media = jobfiles.artifact_at(sample["result_paths_json"], 0).read_bytes()
    saved = c.post(f"/api/shots/{sid}/media", data={"expected_revision": shots.get(sid)["revision"]},
                   files={"file": ("video.mp4", media, "video/mp4")})
    assert saved.status_code == 201, saved.text
    job = jobs.get(saved.json()["job_id"])
    path = jobfiles.artifact_at(job["result_paths_json"], 0)
    url = f"/api/jobs/{job['id']}/review-checklist"
    inspect = validators.inspect
    calls = []
    fail = False

    def counted(target):
        calls.append(target)
        if fail:
            raise validators.MediaInvalid("模拟媒体探测失败")
        return inspect(target)

    monkeypatch.setattr(validators, "inspect", counted)
    initial = c.get(url).json()
    required = [h["code"] for h in initial["human"] if h["required"]]

    def fill(code):
        return c.post(url, json={"base_version": initial["version"],
                                 "items": [{"code": code, "state": "pass"}]}).json()

    for i, code in enumerate(required[:-1], 1):
        data = fill(code)
        assert not data["can_approve"] and data["counts"]["human_done"] == i
        assert not data["counts"]["auto_blocking"]
    assert calls == [path]
    with monkeypatch.context() as limited:
        limited.setattr(reviewkit, "MAX_PENDING_PROBE_BYTES", len(media)-1)
        assert not c.get(url).json()["can_approve"]
        assert calls == [path] * 2
    fail = True
    last = fill(required[-1])
    assert not last["can_approve"] and last["counts"]["auto_blocking"] == 1
    batch = c.post("/api/jobs/review-batch", json={
        "items": [{"job_id": job["id"], "anchor": "artifact", "base_version": initial["version"]}],
        "decision": "approved"}).json()
    assert batch["refused"] == 1 and not reviews.signs("job", job["id"])
    fail = False
    assert c.get(url).json()["can_approve"]
    assert calls == [path] * 5

    stamp = path.stat()
    path.write_bytes(b"x" * len(media))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    changed = c.get(url).json()
    assert changed["version"] != initial["version"] and changed["counts"]["auto_blocking"] == 1
    assert not changed["can_approve"] and not changed["counts"]["human_done"]
    assert len(calls) == 6
