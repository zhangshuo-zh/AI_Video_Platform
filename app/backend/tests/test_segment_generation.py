"""选段提取到通用生成入队的完整契约。使用真实路由，不启动模型。"""
import hashlib
import json

import pytest

import services
from db import get_conn
from repositories.content import shots
from repositories.jobs import jobs
from schemas.jobs import JobSubmitIn
from services.jobs_pkg.admission import prepare_job, submit_job
from test_model_center import clean_registrations  # noqa: F401
from test_segment_rework import _clip
from test_shot_media import _upload, has_media
from test_shots import _episode, _shot

pytestmark = has_media


@pytest.fixture
def draft(as_role, fresh_project, tmp_path, clean_registrations):  # noqa: F811
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    sid = _shot(client, eid, duration=1)["id"]
    data = _clip(tmp_path / "source.mp4", 16, pattern="testsrc2=s=160x96").read_bytes()
    jid = _upload(client, sid, data).json()["job_id"]
    source = dict(job_id=jid, artifact_index=0, expected_artifact_version=services.artifact_version(jobs.get(jid)),
                  expected_revision=1, start_frame=1, end_frame=9, source_sha256=hashlib.sha256(data).hexdigest())
    frames = client.post(f"/api/shots/{sid}/segment-rework/anchors", json=source).json()
    model = {"capability": "video", "backend": "local", "provider": "mlx-video",
             "model_code": "wan2.2-i2v-a14b", "artifact_path": str(tmp_path)}
    registered = as_role("admin").post("/api/models", json=model)
    assert registered.status_code == 201, registered.text
    body = dict(project_id=pid, episode_id=eid, capability="video", execution_mode="local",
                provider_code=model["provider"], model_code=model["model_code"], prompt="收好琴盒",
                params=dict(image=frames["first_frame_image"], last_frame_image=frames["last_frame_image"],
                            width=160, height=96, frames=9),
                segment_source=dict(source, shot_id=sid), idempotency_key=f"test-segment-{jid}")
    return client, body


def test_admission_retry_and_replay(draft):
    client, body = draft
    result = client.post("/api/jobs", json=body)
    assert result.status_code == 202, result.text
    jid = result.json()["id"]
    marker = body["segment_source"]
    assert jobs.get(jid)["shot_id"] is None
    assert client.get(f"/api/jobs/{jid}").json()["segment_source"] == marker
    replay = client.post("/api/jobs", json=body)
    assert replay.status_code == 200 and replay.json()["id"] == jid
    for changed in (None, dict(marker, start_frame=2)):
        assert client.post("/api/jobs", json=dict(body, segment_source=changed)).status_code == 409
    assert client.post("/api/jobs", json=dict(body, prompt="换一条")).status_code == 409
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed',error_code='adapter_unavailable' WHERE id=?", (jid,))
    retry = jobs.retry(jobs.get(jid), jobs.get(jid)["created_by"])
    assert json.loads(retry["segment_source_json"]) == marker
    assert retry["shot_id"] is None and retry["source_version"] == jobs.get(marker["job_id"])["source_version"]
    actual = client.get(f"/api/shots/{marker['shot_id']}/workbench").json()["videos"]["jobs"]
    assert [j["job_id"] for j in actual] == [marker["job_id"]]


def test_invalid_binding_and_no_queue(draft, as_role):
    client, body = draft
    marker, params = body["segment_source"], body["params"]
    for changes in (dict(shot_id=marker["shot_id"]), dict(episode_id=None), dict(params=dict(params, frames=7)),
                    dict(params=dict(params, frames=13)), dict(params=dict(params, width=176)),
                    dict(params=dict(params, last_frame_image=params["image"])),
                    dict(segment_source=dict(marker, source_sha256="a"*64)),
                    dict(segment_source=dict(marker, expected_revision=2)),
                    dict(segment_source=dict(marker, start_frame=False))):
        result = client.post("/api/jobs", json={**body, **changes})
        assert result.status_code in (409, 422), result.text
    assert as_role("outsider").post("/api/jobs", json=body).status_code == 404
    assert jobs.ids_for_project(body["project_id"]) == [marker["job_id"]]


def test_prepared_segment_rechecks_revision(draft):
    _, body = draft
    marker = body["segment_source"]
    uid = jobs.get(marker["job_id"])["created_by"]
    payload = JobSubmitIn(**body)
    ready = prepare_job(payload, uid)
    shots.update(marker["shot_id"], "另一个人改了镜头", "", 1, [])
    with pytest.raises(services.JobInvalid, match="变化"):
        submit_job(payload, uid, prepared=ready)
    assert jobs.ids_for_project(body["project_id"]) == [marker["job_id"]]
