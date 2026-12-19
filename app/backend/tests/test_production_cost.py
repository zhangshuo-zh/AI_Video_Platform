"""制作成本按成片快照追溯、按任务计量、按币种核算。"""
import json

import pytest

from db import get_conn
from repositories.compositions import compositions
from repositories.content import episodes, shots
from tests.test_shots import _episode, _shot, _submit


@pytest.fixture
def scene(fresh_project, as_role):
    pid, eid = _episode(fresh_project)
    client = as_role("editor")
    sid = _shot(client, eid)["id"]
    return client, pid, eid, sid, f"/api/episodes/{eid}/production-cost"


def _job(scene, **fields):
    c, pid, eid, sid, _ = scene
    response = _submit(c, pid, eid, sid)
    assert response.status_code < 300, response.text
    jid = response.json()["id"]
    data = {"status": "succeeded", "elapsed_ms": 3600, **fields}
    with get_conn() as conn:
        conn.execute("UPDATE job SET " + ",".join(f"{k}=?" for k in data) + " WHERE id=?", (*data.values(), jid))
    return jid


def _compose(scene, jid, version=1, measured=None, **trim):
    _, pid, eid, sid, _ = scene
    composition_job = _job(scene, provider_code="ffmpeg", shot_id=None, elapsed_ms=5000)
    timeline = {"shots": [{"shot_id": sid, "seq": 1, "duration_ms": 3500, "video": {"job_id": jid}, **trim}],
                "total_duration_ms": 3500}
    cid = compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None, version=version,
                              timeline=timeline, params={}, job_id=composition_job, created_by=None)["id"]
    if measured:
        with get_conn() as conn:
            conn.execute("UPDATE composition SET duration_ms=? WHERE id=?", (measured, cid))
    return cid


def _payload(scene):
    _, pid, eid, sid, _ = scene
    take = dict(submitted="2026-12-16T15:34:54.999881+08:00", execution_success="2026-12-16T15:36:15.845000+08:00",
                finished="2026-12-16T15:36:17.682941+08:00", execution={"seconds": 80.84, "cny": 9999})
    return dict(project_id=pid, episode_seq=episodes.get(eid)["seq"],
                shots=[dict(seq=1, shot_id=sid, revision=shots.get(sid)["revision"])],
                report=dict(currency="CNY", hourly_rate=1.58, shots={"01": {"takes": ["01a", "01b"]}},
                            takes={"01a": dict(take, prompt_id="test1"), "01b": dict(take, prompt_id="test2")}))


def test_snapshot_versions_and_no_double_billing(scene):
    c, _, _, sid, url = scene
    first = _job(scene, queued_at="2026-01-01 12:00:00", started_at="2026-01-01 12:00:01")
    base = c.get(url).json()
    assert base["duration_ms"] is None and base["rows"][0]["outcome"] == "unknown"
    assert base["summary"]["missing"] == 1 and base["summary"]["times"]["wait_us"]["sum"] == 1_000_000
    v1 = _compose(scene, first)
    second = _job(scene, shot_id=None, segment_source_json=json.dumps({"shot_id": sid}))
    patch = _job(scene, provider_code="local-import", params_json=json.dumps(
        {"segment": {"source_job_id": first, "replacement_job_id": second, "processing_ms": 400}}))
    v2 = _compose(scene, patch, 2, 3200)
    _job(scene, status="failed", rework_of_job_id=first)
    _job(scene)
    result = c.get(url + "?hourly_rate=1.58").json()
    assert result["chosen"]["id"] == v2 and result["duration_ms"] == 3200
    summary = result["summary"]
    assert summary["count"] == 4 and summary["outcomes"] == {"used": 2, "unused": 1, "failed": 1}
    assert summary["retakes"] == 2
    cost, = summary["currencies"]
    assert cost["micros"] == {"total": 6320, "manual": 6320, "retake": 3160,
                              "used": 3160, "unused": 1580, "failed": 1580}
    assert cost["per_second_micros"] == 1975 and cost["per_minute_micros"] == 118500
    split, = [r for r in result["rows"] if r["source"] == "splice"]
    assert split["execution_us"] == 400000 and split["cost_micros"] is None
    before = c.get(url + f"?composition_id={v1}&hourly_rate=1.58").json()
    assert before["duration_ms"] == 3500 and before["duration_source"] == "timeline"
    assert before["summary"]["outcomes"] == {"used": 1, "unused": 2, "failed": 1}


def test_currency_actual_estimate_missing_and_cancelled(scene):
    c, _, _, _, url = scene
    _job(scene, billable_status="known", execution_mode="cloud", actual_cost_micros=400,
         cost_micros=12, currency="USD")
    _job(scene, billable_status="known", actual_cost_micros=0, cost_micros=10000, currency="USD")
    _job(scene, billable_status="pending_reconciliation", execution_mode="cloud", cost_micros=121, currency="USD")
    _job(scene, status="cancelled", elapsed_ms=None, billable_status="pending_reconciliation", currency="USD",
         cost_micros=999)
    _job(scene, elapsed_ms=None)
    _job(scene, elapsed_ms=None, resources_json='{"wall_ms": 7200}')
    data = c.get(url + "?hourly_rate=1.58").json()
    cny, usd = data["summary"]["currencies"]
    assert cny["micros"]["manual"] == 3160 and cny["per_second_micros"] is None
    assert usd["micros"] == {"total": 521, "actual": 400, "pending": 121, "unknown": 521}
    assert data["summary"]["missing"] == 1
    assert c.get(url + "?hourly_rate=-1").status_code == 422


def test_nested_segment_uses_visible_frames_only(scene):
    c, _, _, sid, url = scene
    original = _job(scene)
    marker = dict(shot_id=None, segment_source_json=json.dumps({"shot_id": sid}))

    def replace(jid):
        replacement = _job(scene, **marker)
        params = dict(fps_num=16, fps_den=1, frame_count=64, segment=dict(start_frame=16, end_frame=32,
                      source_job_id=jid, replacement_job_id=replacement, processing_ms=100))
        return replacement, _job(scene, provider_code="local-import", params_json=json.dumps(params))

    previous, v1 = replace(original)
    newer, v2 = replace(v1)
    _compose(scene, v2)

    def adopted():
        rows = c.get(url).json()["rows"]
        return {r["job_id"] for r in rows if r["source"] in ("job", "segment") and r["outcome"] == "used"}

    assert adopted() == {original, newer} and previous not in adopted()
    _compose(scene, v2, version=2, trim_in_ms=1000, trim_out_ms=2000)
    assert adopted() == {newer}
    _compose(scene, v2, version=3, trim_out_ms=1000)
    assert adopted() == {original}
    assert not c.get(url).json()["imports"]
    assert c.post(url + "/receipts", json=_payload(scene)).status_code == 200
    receipt = c.get(url).json()["rows"][0]
    assert c.patch(url + f"/receipts/{receipt['receipt_id']}", json={"revision": 1, "job_id": v2}).status_code == 404


def test_same_provider_request_billed_once(scene):
    c, _, _, _, url = scene
    shared = dict(provider_request_id="retry", currency="CNY", execution_mode="cloud", cost_micros=10000)
    _job(scene, billable_status="known", actual_cost_micros=8300, **shared)
    _job(scene, billable_status="pending_reconciliation", **shared)
    _job(scene, billable_status="pending_reconciliation", provider_code="another", **shared)
    result = c.get(url).json()
    assert result["summary"]["count"] == 2 and result["duplicates"] == 1
    assert result["summary"]["currencies"][0]["micros"]["total"] == 18300


def test_receipt_replay_reprice_and_mapping(scene):
    c, pid, eid, sid, url = scene
    payload = _payload(scene)
    post = url + "/receipts"
    assert c.post(post, json=payload).json() == {"added": 2, "reused": 0}
    media = _job(scene, provider_code="local-import", params_json='{"filename":"rain.mp4"}')
    _compose(scene, media)
    data = c.get(url).json()
    first, second = data["rows"][:2]
    assert data["unpriced_imports"] == 1
    assert first["wait_us"] == 5119 and first["transfer_us"] == 1837941 and first["outcome"] == "unknown"
    assert data["summary"]["currencies"][0]["micros"]["receipt"] == 70960
    assert c.get(url + "?hourly_rate=3.6").json()["summary"]["currencies"][0]["micros"]["manual"] == 161680
    path = post + f"/{first['receipt_id']}"
    assert c.patch(path, json={"revision": 1, "job_id": media}).status_code == 200
    assert c.patch(path, json={"revision": 1, "job_id": None}).status_code == 409
    assert c.patch(post + f"/{second['receipt_id']}", json={"revision": 1, "job_id": None}).status_code == 200
    assert c.post(post, json=payload).json() == {"added": 0, "reused": 2}
    data = c.get(url).json()
    assert data["summary"]["outcomes"] == {"used": 1, "unused": 1}
    assert data["unpriced_imports"] == 0
    assert data["imports"] == [dict(job_id=media, shot_id=sid, filename="rain.mp4", selected=True)]
    bad = _job(scene, provider_code="local-import", shot_id=_shot(c, eid)["id"])
    assert c.patch(path, json={"revision": 2, "job_id": bad}).status_code == 404
    other_eid = episodes.create(pid, "另一集")["id"]
    assert c.patch(f"/api/episodes/{other_eid}/production-cost/receipts/{first['receipt_id']}",
                   json={"revision": 2, "job_id": None}).status_code == 404
    assert c.get(f"/api/episodes/{other_eid}/production-cost?composition_id={data['chosen']['id']}").status_code == 404


def test_receipt_permissions_and_scope(scene, as_role):
    c, _, _, _, url = scene
    post, payload = url + "/receipts", _payload(scene)
    assert as_role("outsider").get(url).status_code == 404
    assert as_role("outsider").post(post, json=payload).status_code == 404
    assert as_role("viewer").post(post, json=payload).status_code == 403
    assert c.post(post, json=dict(payload, project_id=payload["project_id"] + 1)).status_code == 409
    payload["shots"][0]["revision"] += 1
    assert c.post(post, json=payload).status_code == 409
    assert not c.get(url).json()["rows"]


def test_conflicting_replay_is_atomic(scene):
    c, _, _, _, url = scene
    post, payload = url + "/receipts", _payload(scene)
    assert c.post(post, json=payload).status_code == 200
    payload["report"]["takes"]["01a"]["prompt_id"] = "new"
    payload["report"]["hourly_rate"] = 2.0
    assert c.post(post, json=payload).status_code == 409
    assert c.get(url).json()["summary"]["count"] == 2
    _job(scene, provider_request_id="test2")
    assert c.post(post, json=payload).status_code == 409
    assert c.get(url).json()["duplicates"] == 1 and c.get(url).json()["summary"]["count"] == 2


@pytest.mark.parametrize("update", [
    {"prompt_id": "test1"}, {"finished": "bad"}, {"execution": {"seconds": 81}},
    {"execution": {"seconds": True}}, {"execution_success": "2026-12-16T15:33:00+08:00"},
])
def test_invalid_interval_fails_closed(scene, update):
    c, _, _, _, url = scene
    payload = _payload(scene)
    payload["report"]["takes"]["01b"].update(update)
    assert c.post(url + "/receipts", json=payload).status_code == 422
    assert not c.get(url).json()["rows"]


def test_episode_counts_separate_from_deduplicated_amounts(scene):
    c, _, _, _, url = scene
    shared = dict(execution_mode="cloud", billable_status="pending_reconciliation", currency="USD")
    _job(scene, **shared, cost_micros=210, provider_request_id="same")
    _job(scene, **shared, cost_micros=210, provider_request_id="same")
    _job(scene, **shared, cost_micros=None, status="needs_attention")
    _job(scene, execution_mode="cloud", currency="CNY", billable_status="known",
         actual_cost_micros=0, cost_micros=123000)
    data = c.get(url).json()["summary"]
    assert data["job_counts"] == {"result_attention": 1, "pending_cloud": 3, "unpriced": 1}
    assert {c["currency"]: c["micros"]["total"] for c in data["currencies"]} == {"USD": 210, "CNY": 0}
