"""按实际输入复核，采用和历史签字不被人工决定改写。"""
import json

import pytest

import jobfiles
import services
from composition import service, timeline
from config import FILES_DIR
from db import get_conn
from repositories.content import assets, shots
from repositories.jobs import jobs
from runners_pkg.protocol import RunnerUnavailable
from services.jobs_pkg.dependencies import snapshot, verify_images
from test_composition import _approve, _clip, _has_ffmpeg
from test_composition_binding import _render
from test_m3_features import _write_test_png
from test_shots import _episode

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


@pytest.fixture
def scene(fresh_project, as_role, clean_queue):
    pid, eid = _episode(fresh_project)
    uid = as_role.id("editor")
    aid = assets.create(pid, "character", "听澜", "", "青衣", [])["id"]
    sid = shots.create(eid, "码头", "回头", 1, [aid])["id"]
    path = f"{aid}/first.png"
    _write_test_png(FILES_DIR / path)
    with get_conn() as conn:
        conn.execute("UPDATE asset SET ref_images=? WHERE id=?", (json.dumps([path]), aid))
    shots.set_frame_image(sid, first_frame_image=path)
    job = _clip(pid, eid, sid, uid, "blue")
    _approve(job, pid, uid)
    return as_role("editor"), pid, eid, sid, uid, aid, path, job["id"]


def record(scene, params, *, imported=False):
    _, pid, _, sid, _, _, _, jid = scene
    shot = shots.get(sid)
    raw = snapshot(shot, pid, params, imported=imported)
    with get_conn() as conn:
        conn.execute("UPDATE job SET source_version=?,source_inputs_json=? WHERE id=?",
                     (services.shot_source_version(shot), raw, jid))
    return jobs.get(jid)


def endpoint(scene):
    return f"/api/episodes/{scene[2]}/change-impact"


def items(scene):
    response = scene[0].get(endpoint(scene))
    assert response.status_code == 200, response.text
    return response.json()["items"]


def action(scene, item, choice="reuse"):
    return dict(shot_id=scene[3], token=item["token"], action=choice, reason="逐帧确认道具未变")


def test_freeze_on_submission_and_retry(scene, monkeypatch):
    from services.jobs_pkg import admission

    c, pid, eid, sid, _, _, path, _ = scene
    monkeypatch.setattr(admission.registration_repo, "resolve_registration", lambda *a, **k: {"enabled": 1})
    response = c.post("/api/jobs", json={"project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "prompt": "回眸", "execution_mode": "local",
        "provider_code": "mlx-video", "model_code": "wan2.2-i2v-a14b",
        "params": {"image": path, "last_frame_image": path}})
    assert response.status_code == 202, response.text
    job = jobs.get(response.json()["id"])
    source = job["source_inputs_json"]
    assert [i["key"] for i in json.loads(source)["images"]] == ["image", "last_frame_image"]
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed' WHERE id=?", (job["id"],))
    retry = c.post(f"/api/jobs/{job['id']}/retry", json={})
    assert retry.status_code == 202, retry.text
    assert jobs.get(retry.json()["id"])["source_inputs_json"] == source


def test_only_used_frames_block_and_reuse_is_specific(scene, as_role):
    c, pid, eid, sid, _, aid, path, jid = scene
    url = endpoint(scene)
    job = record(scene, {"image": "/files/" + path})
    assert not items(scene)
    with get_conn() as conn:
        conn.execute("UPDATE asset SET summary='只改备注', updated_at='later', ref_images=? WHERE id=?",
                     (json.dumps([path, "other.png"]), aid))
    shots.set_frame_image(sid, last_frame_image="unused.png")
    assert not services.job_source_stale(job)
    shots.set_frame_image(sid, first_frame_image="changed.png")
    assert services.job_source_stale(job)
    item, = items(scene)
    assert item["changes"] == ["首帧（已换图）"] and item["can_reuse"] and item["evidence"][0]["members"]
    body = action(scene, item)
    assert as_role("viewer").post(url, json=body).status_code == 403
    assert c.post(url, json={**body, "reason": "   "}).status_code == 422
    with pytest.raises(timeline.CompositionInvalid):
        timeline.build(pid, eid)
    shots.set_frame_image(sid, first_frame_image="another.png")
    assert c.post(url, json=body).status_code == 409
    body = action(scene, items(scene)[0])
    assert c.post(url, json=body).status_code == 200
    assert c.post(url, json=body).status_code == 409
    assert items(scene)[0]["decision"]["reason"] == body["reason"]
    assert timeline.build(pid, eid)["shots"][0]["video"]["job_id"] == jid
    assert not c.get(f"/api/episodes/{eid}/shots?include_jobs=true").json()[0]["source_stale"]
    shots.set_frame_image(sid, first_frame_image="again.png")
    assert services.job_source_stale(jobs.get(jid))
    assert items(scene)[0]["decision"] is None


def test_only_bound_reference_and_tail_follow_changes(scene):
    _, pid, _, sid, _, aid, path, _ = scene
    shots.set_frame_image(sid, first_frame_image="other.png", last_frame_image=path)
    job = record(scene, {"last_frame_image": path})
    shots.set_frame_image(sid, last_frame_image="tail.png")
    assert services.job_source_stale(job)
    assert items(scene)[0]["changes"] == ["尾帧（已换图）"]
    job = record(scene, {"image": path})
    assert not services.job_source_stale(job)
    with get_conn() as conn:
        conn.execute("UPDATE asset SET ref_images='[]' WHERE id=?", (aid,))
    assert items(scene)[0]["changes"] == ["参考图（已移除）"]
    assert services.job_source_stale(job)
    prior = json.loads(snapshot(shots.get(sid), pid, {"source_video": "v.mp4", "source_image": path}))
    assert prior["images"] == []


def test_verify_precedes_ffmpeg_launch(scene, tmp_path):
    from worker_pkg.helpers import JobFailure, _validate

    path = scene[6]
    params = {"source_image": path}
    job = record(scene, params)
    (FILES_DIR / path).write_bytes(b"replacement")
    with pytest.raises(JobFailure, match="输入图片") as failure:
        _validate({**dict(job), "provider_code": "ffmpeg", "params_json": json.dumps(params)}, tmp_path)
    assert failure.value.code == "bad_params"


def test_reference_replaced_in_place_and_missing_signature(scene):
    c, _, _, _, _, _, path, jid = scene
    job = record(scene, {"image": path})
    verify_images(job, {"image": path})
    file = FILES_DIR / path
    file.write_bytes(b"x" * file.stat().st_size)
    with pytest.raises(RunnerUnavailable):
        verify_images(job, {"image": path})
    item, = items(scene)
    assert item["changes"] == ["首帧（内容变化）"]
    body = action(scene, item)
    assert c.post(endpoint(scene), json=body).status_code == 200
    movie = jobfiles.artifact_at(job["result_paths_json"], 0)
    movie.write_bytes(b"x" * movie.stat().st_size)
    assert services.job_source_stale(jobs.get(jid))
    assert not items(scene)[0]["can_reuse"]


def test_import_does_not_follow_frames_and_trim_compares_last_signed(scene):
    _, pid, eid, sid, uid, _, _, _ = scene
    record(scene, {}, imported=True)
    shots.set_frame_image(sid, first_frame_image="new.png")
    assert not items(scene)
    base = service.create(pid, eid, uid)
    _render(base)
    _approve(jobs.get(base["job_id"]), pid, uid)
    assert not items(scene)
    with get_conn() as conn:
        conn.execute("UPDATE shot SET trim_in_ms=300 WHERE id=?", (sid,))
    service.create(pid, eid, uid)
    item, = items(scene)
    assert item["edits"] == ["剪点"] and not item["changes"]
    assert item["trim"] == {"trim_in_ms": [0, 300]}
    assert not item["can_reuse"] and not item["can_rework"]
    assert scene[0].get(endpoint(scene)).json()["baseline"]["id"] == base["id"]


def test_legacy_confirmation_invalidated_by_frame_change_without_false_expiry(scene):
    c, _, _, sid, _, _, _, jid = scene
    item, = items(scene)
    assert c.post(endpoint(scene), json=action(scene, item)).status_code == 200
    assert items(scene)[0]["decision"]
    shots.set_frame_image(sid, first_frame_image="changed.png")
    assert items(scene)[0]["decision"] is None
    assert not services.job_source_stale(jobs.get(jid))


def test_unknown_history_dispatches_once_without_spending(scene):
    c, pid, eid, sid, _, _, _, jid = scene
    item, = items(scene)
    assert item["unknown"] and item["can_rework"]
    body = action(scene, item, "rework")
    resp = c.post(endpoint(scene), json=body)
    assert resp.status_code == 200, resp.text
    assert c.post(endpoint(scene), json=body).status_code == 409
    data = c.get(f"/api/episodes/{eid}/issue-work").json()["items"]
    assert len(data) == 1 and data[0]["dispatched"] and data[0]["targets"][0]["shot_id"] == sid
    assert items(scene)[0]["decision"]["issue_id"] == resp.json()["issue_id"]
    assert [j["id"] for j in jobs.list([pid])] == [jid]
