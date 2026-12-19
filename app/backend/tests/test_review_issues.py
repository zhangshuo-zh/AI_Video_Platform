"""画面标注始终属于当时所见版本，解决问题不改审核结论。"""
import pytest

import jobfiles
import services
from db import get_conn
from test_m3_features import _has_ffmpeg, _make_approved_video
from test_shots import _episode, _shot

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="本机没有 ffmpeg")


@pytest.fixture
def clip(fresh_project, people, as_role, clean_queue):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    uid = people["editor"]["id"]
    job = _make_approved_video(pid, eid, sid, uid, "blue")
    payload = dict(base_version=services.artifact_version(job), artifact_index=0, x=0.25, y=0.4,
                   start_ms=420, end_ms=800, note="  右肩浪纹  ", assignee_id=uid)
    return c, job, f"/api/jobs/{job['id']}/review-issues", payload


def test_issue_states_never_sign(clip, as_role, people):
    c, job, url, data = clip
    review = url.replace("review-issues", "review")
    signs = c.get(review).json()["signatures"]
    assert signs and signs[0]["decision"] == "approved"
    assert as_role("outsider").get(url).status_code == 404
    assert as_role("viewer").post(url, json=data).status_code == 403
    assert c.get(url).json()["items"] == []
    created = c.post(url, json=data)
    assert created.status_code == 201, created.text
    item = created.json()["items"][0]
    assert item["current"] and item["note"] == data["note"].strip()
    assert item["assignee"] == people["editor"]["name"] and item["revision"] == 1
    target = f"{url}/{item['id']}"
    assert c.patch(target, json=dict(action="assign", revision=1)).status_code == 422
    changed = c.patch(target, json=dict(action="assign", assignee_id=None, revision=1))
    assert changed.json()["items"][0]["assignee"] is None
    assert c.patch(target, json=dict(action="resolve", revision=1)).status_code == 409
    resolved = c.patch(target, json=dict(action="resolve", revision=2)).json()["items"][0]
    assert resolved["resolved_at"] and resolved["resolved_by"] == data["assignee_id"]
    reopened = c.patch(target, json=dict(action="reopen", revision=3)).json()["items"][0]
    assert reopened["resolved_at"] is None and reopened["resolved_by"] is None
    assert c.get(review).json()["signatures"] == signs


def test_issue_validation_switch_and_stale(clip, people, monkeypatch):
    c, job, url, data = clip
    for bad in (dict(x=-0.01), dict(y=1.2), dict(artifact_index=1), dict(note=" "),
                dict(end_ms=401), dict(start_ms=5555, end_ms=None), dict(assignee_id=people["outsider"]["id"]),
                dict(end_ms=9000), dict(decision="approved")):
        assert c.post(url, json=data | bad).status_code == 422, bad
    assert c.post(url, json=data | dict(base_version="0"*16)).status_code == 409
    item = c.post(url, json=data).json()["items"][0]
    target = f"{url}/{item['id']}"
    monkeypatch.setenv("FASTVIDEO_PILOT_REVIEW_ISSUES", "0")
    assert c.get(url).status_code == c.post(url, json=data).status_code == 403
    monkeypatch.delenv("FASTVIDEO_PILOT_DESKTOP_WORKSPACE", raising=False)
    monkeypatch.delenv("FASTVIDEO_PILOT_DESKTOP_PREPARATION", raising=False)
    expected = dict(scene_refs=True, review_issues=False, generation_steps=True, foley_v2=True,
                    desktop_workspace=False, desktop_preparation=False)
    assert c.get("/api/auth/me").json()["pilots"] == expected
    for value, active in (("1", True), ("off", False)):
        monkeypatch.setenv("FASTVIDEO_PILOT_DESKTOP_WORKSPACE", value)
        assert c.get("/api/auth/me").json()["pilots"] == dict(expected, desktop_workspace=active)
    monkeypatch.setenv("FASTVIDEO_PILOT_DESKTOP_PREPARATION", "1")
    assert c.get("/api/auth/me").json()["pilots"] == dict(expected, desktop_preparation=True)
    assert c.patch(target, json=dict(action="resolve", revision=1)).status_code == 403
    assert c.get(url.replace("review-issues", "review")).json()["signatures"]
    monkeypatch.delenv("FASTVIDEO_PILOT_REVIEW_ISSUES")
    assert c.get(url).json()["items"] == [item]
    with jobfiles.artifact_at(job["result_paths_json"], 0).open("ab") as out:
        out.write(b"version change")
    assert c.get(url).json()["items"][0]["current"] is False
    assert c.patch(target, json=dict(action="resolve", revision=1)).status_code == 409
    assert c.post(url, json=data).status_code == 409


def test_issue_source_is_read_only_and_same_shot(clip):
    c, job, url, data = clip
    item = c.post(url, json=data).json()["items"][0]
    second = _make_approved_video(job["project_id"], job["episode_id"], job["shot_id"],
                                  data["assignee_id"], "green")
    next_url = f"/api/jobs/{second['id']}/review-issues"
    with get_conn() as conn:
        conn.execute("UPDATE job SET rework_of_job_id=? WHERE id=?", (job["id"], second["id"]))
    assert c.get(next_url).json()["source"] == [item]
    assert c.patch(f"{next_url}/{item['id']}", json=dict(action="resolve", revision=1)).status_code == 404
    new = data | dict(base_version=services.artifact_version(second), x=0.94, source_issue_id=item["id"])
    assert c.post(next_url, json=new).json()["items"][0]["x"] == 0.94
    assert c.get(url).json()["items"] == [item]
    other = _shot(c, job["episode_id"])["id"]
    with get_conn() as conn:
        conn.execute("UPDATE job SET shot_id=? WHERE id=?", (other, second["id"]))
    assert not c.get(next_url).json()["source"]
    assert c.post(next_url, json=new).status_code == 404


def test_image_uses_exact_slot_no_time(clip):
    from test_shot_job_summary import _media
    c, job, _, _ = clip
    jid, _ = _media(job["project_id"], job["episode_id"], job["shot_id"], "image")
    url = f"/api/jobs/{jid}/review-issues"
    data = dict(base_version=c.get(url).json()["base_version"], artifact_index=2,
                start_ms=0, note="边缘", x=0, y=1)
    for bad in (dict(artifact_index=0), dict(artifact_index=1), dict(start_ms=1), dict(end_ms=1)):
        assert c.post(url, json=data | bad).status_code == 422
    created = c.post(url, json=data)
    assert created.status_code == 201, created.text
    assert created.json()["items"][0]["artifact_index"] == 2
