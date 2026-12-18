"""审核页应只在所见版本上签字，旧调用方不传版本时仍可操作。"""
import pytest

import jobfiles
import services
from db import get_conn
from pipeline_pkg.graph import _find_approval
from repositories.compositions import compositions
from repositories.jobs import jobs
from repositories.reviews import reviews
from schemas.review import ReviewSignIn
from test_job_review import _run_one
from test_production import _succeeded_video_job


@pytest.mark.parametrize("decision", ["approved", "rejected", "returned"])
def test_replaced_artifact_rejects_stale_signature(as_role, clean_queue, seeded, decision):
    client = as_role("editor")
    jid = _run_one(client, seeded["project_id"], "video")
    endpoint = f"/api/jobs/{jid}/review"
    version = client.get(endpoint).json()["base_version"]
    body = {"anchor": "artifact", "decision": decision, "base_version": version}
    job = jobs.get(jid)
    with jobfiles.artifact_at(job["result_paths_json"], 0).open("ab") as stream:
        stream.write(b"changed")
    stale = client.post(endpoint + "-sign", json=body)
    assert stale.status_code == 409 and "版本" in stale.json()["detail"]
    assert not reviews.signs(reviews.JOB, jid)
    current = client.get(endpoint).json()["base_version"]
    assert current != version
    fresh = client.post(endpoint + "-sign", json={**body, "base_version": current})
    assert fresh.status_code == 200 and fresh.json()["signatures"][0]["decision"] == decision
    legacy = client.post(endpoint + "-sign", json={"anchor": "artifact:0", "decision": "returned"})
    assert legacy.status_code == 200 and len(legacy.json()["signatures"]) == 2


def test_recheck_registered_path_inside_signature_transaction(as_role, clean_queue, seeded, people):
    """即使原文件还在，路由读到的作业行也不能代替事务内最新登记。"""
    client = as_role("editor")
    jid = _run_one(client, seeded["project_id"], "video")
    original = jobs.get(jid)
    payload = ReviewSignIn(anchor="artifact", decision="approved",
                           base_version=services.artifact_version(original))
    other = jobs.get(_run_one(client, seeded["project_id"], "video"))
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?", (other["result_paths_json"], jid))
    with pytest.raises(services.ReviewNotReviewable, match="版本"):
        services.job_review_sign(original, payload, people["editor"])
    assert not reviews.signs(reviews.JOB, jid)


@pytest.mark.parametrize("mode", ["standard", "animatic"])
def test_only_whole_composition_sign_can_deliver(as_role, fresh_project, clean_queue, mode):
    client = as_role("editor")
    pid = fresh_project()
    uri = f"/api/projects/{pid}"
    assert client.put(uri, json={"name": "成片审核", "delivery_mode": mode}).status_code == 200
    eid = client.post(uri + "/episodes", json={"title": "雨歇"}).json()["id"]
    job = _succeeded_video_job(pid, eid, None)
    jid = job["id"]
    compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None, version=1,
                        timeline={"mode": mode}, params={"mode": mode}, job_id=jid, created_by=None)
    node = {"node_type": "export_review", "job_id": jid}

    def sign(anchor, decision, expected):
        res = client.post(f"/api/jobs/{jid}/review-sign", json={
            "base_version": services.artifact_version(job), "anchor": anchor, "decision": decision,
        })
        assert res.status_code == 200, res.text
        data = client.get(uri + f"/production?episode_id={eid}").json()
        assert data["overview"]["per_episode"][0]["delivered"] is expected
        assert data["overview"]["current"]["preview_confirmed"] is (mode == "animatic" and expected)
        assert bool(data["board"]["stages"][-1]["done"]) is expected

    sign("artifact:0", "approved", False)
    assert _find_approval(node, {}) is None
    sign("artifact", "rejected", False)
    assert _find_approval(node, {})["decision"] == "rejected"
    sign("artifact", "approved", True)
    assert _find_approval(node, {})["anchor"] == "artifact"
    sign("artifact", "returned", False)
    assert _find_approval(node, {}) is None
