"""按实际产物、版本和时间判定。所有写操作只在隔离测试库。"""

import pytest

from db import get_conn
from test_audio import _make_clip
from test_audio_mix import sound
from test_m3_features import _has_ffmpeg
from test_review_issues import clip  # noqa: F401

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg")


def cue(payload, subject="sound"):
    return {k: v for k, v in dict(payload, subject=subject).items() if k not in ("x", "y")}


@pytest.mark.parametrize("subject", ["sound", "sync", "timing"])
def test_timed_feedback_without_a_pin(clip, subject):
    c, job, url, data = clip
    marked = c.post(url, json=cue(data, subject))
    assert marked.status_code == 201, marked.text
    item = marked.json()["items"][0]
    assert item["x"] is item["y"] is None and item["subject"] == subject
    assert (item["start_ms"], item["end_ms"]) == (420, 800)
    assert c.get(url).json()["items"] == [item]
    assert c.post(url, json={**data, "subject": subject}).status_code == 422
    assert c.post(url, json=cue(data, "picture")).status_code == 422
    assert c.post(url, json=cue(data, "other")).status_code == 422


def test_queue_tracks_actual_unresolved_version(clip, monkeypatch):
    c, job, url, data = clip

    def current():
        queue = c.get(f"/api/projects/{job['project_id']}/job-reviews").json()
        row = next(q for q in queue if q["job_id"] == job["id"])
        return row["pending_issues"], row["dispatched_issues"]

    assert current() == (0, 0)
    issue = c.post(url, json=cue(data)).json()["items"][0]
    assert current() == (1, 0)
    target = url + "/" + str(issue["id"])
    assert (
        c.patch(
            target, json={"action": "dispatch", "revision": 1, "shot_ids": [job["shot_id"]]}
        ).status_code
        == 200
    )
    assert current() == (1, 1)
    assert c.patch(target, json={"action": "resolve", "revision": 2}).status_code == 409
    monkeypatch.setenv("FASTVIDEO_PILOT_REVIEW_ISSUES", "0")
    assert current() == (0, 0)
    monkeypatch.setenv("FASTVIDEO_PILOT_REVIEW_ISSUES", "1")
    with get_conn() as conn:
        conn.execute("UPDATE review_issue SET base_version=? WHERE id=?", ("f" * 16, issue["id"]))
    assert current() == (0, 0)


def test_working_mix_and_trim_bound_to_actual_video(clip):
    c, job, url, data = clip
    pid, eid, sid = job["project_id"], job["episode_id"], job["shot_id"]
    audio = f"/api/projects/{pid}/episodes/{eid}/audio"
    draft = _make_clip(c, pid, eid, sid).json()["id"]
    assert c.post(
        f"/api/audio-clips/{draft}/upload",
        files={"file": ("speech.wav", sound(ms=1150), "audio/wav")},
    ).is_success
    with get_conn() as conn:
        conn.execute("UPDATE shot SET trim_in_ms=200 WHERE id=?", (sid,))
    desk = c.get(audio + "/desk").json()
    ref = next(s for s in desk["shots"] if s["shot_id"] == sid)
    assert ref["trim_in_ms"] == 200 and ref["binding"] == {
        "job_id": job["id"],
        "version": data["base_version"],
        "index": 0,
    }
    payload = dict(cue(data, "sync"), mix_revision=desk["revision"])
    assert c.post(url, json={**payload, "start_ms": 100}).status_code == 422
    assert c.post(url, json=payload).status_code == 201
    with get_conn() as conn:
        conn.execute("UPDATE audio_clip SET clip_gain_db=-4, mix_revision=1 WHERE id=?", (draft,))
    assert c.post(url, json=payload).status_code == 409
    assert len(c.get(url).json()["items"]) == 1


def test_mix_changed_after_preflight(clip, monkeypatch):
    import importlib

    review = importlib.import_module("services.review_issues")
    c, job, url, data = clip
    pid, eid, sid = job["project_id"], job["episode_id"], job["shot_id"]
    draft = _make_clip(c, pid, eid, sid).json()["id"]
    assert c.post(
        f"/api/audio-clips/{draft}/upload",
        files={"file": ("speech.wav", sound(ms=1150), "audio/wav")},
    ).is_success
    original = review.audio_overview
    revision = original(pid, eid, {"job:read"})["revision"]

    def change(*args):
        plan = original(*args)
        with get_conn() as conn:
            conn.execute("UPDATE audio_clip SET mix_enabled=0 WHERE id=?", (draft,))
        return plan

    monkeypatch.setattr(review, "audio_overview", change)
    assert c.post(url, json=dict(cue(data), mix_revision=revision)).status_code == 409
    assert c.get(url).json()["items"] == []
