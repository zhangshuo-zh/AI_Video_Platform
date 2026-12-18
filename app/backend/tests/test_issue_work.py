"""画面问题派发和复核。原片、返工镜头与复核版均使用可回读的版本凭据。"""
import json

import pytest

import deps
import jobfiles
import services
import worker
from composition import service
from db import get_conn
from repositories.content import episodes, shots
from repositories.jobs import jobs
from repositories.projects import projects
from repositories.reviews import reviews
from test_composition import _approve, stage  # noqa: F401
from test_m3_features import _make_approved_video
from test_shot_job_summary import _media
from test_shot_media import _upload, has_media
from test_shots import _episode, _shot


def _create(c, jid, start=0, end=None, index=0):
    url = f"/api/jobs/{jid}/review-issues"
    data = dict(base_version=c.get(url).json()["base_version"], artifact_index=index,
                x=.3, y=.7, start_ms=start, end_ms=end, note="琴盒的颜色不连续")
    resp = c.post(url, json=data)
    assert resp.status_code == 201, resp.text
    return f"{url}/{max(i['id'] for i in resp.json()['items'])}"


def _verify(job, revision=2):
    return dict(action="verify", revision=revision, verification_job_id=job["id"],
                verification_base_version=services.artifact_version(job))


def _sign(job, uid, decision, anchor="artifact"):
    reviews.upsert_sign(project_id=job["project_id"], target_kind=reviews.JOB, target_id=job["id"],
                        gate_id=None, base_version=services.artifact_version(job),
                        anchor=anchor, decision=decision, note="重新审核", user_id=uid)


@pytest.fixture
def image_issue(fresh_project, as_role):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    jid, _ = _media(pid, eid, sid, "image")
    url = _create(c, jid, index=2)
    return c, pid, eid, sid, jid, url, f"/api/episodes/{eid}/issue-work"


def test_issue_work_scope_and_permissions(image_issue, as_role, monkeypatch, fresh_project):
    c, pid, eid, sid, jid, url, work = image_issue
    assert as_role("outsider").get(work).status_code == 404
    other = episodes.create(pid, "另一集")["id"]
    wrong = _shot(c, other)["id"]
    another = _media(pid, other, wrong, "image")[0]
    _create(c, another, index=2)
    assert c.get(work, params={"job_id": another}).json()["items"] == []
    assert c.get(work, params={"job_id": 0}).status_code == 422
    dispatch = dict(action="dispatch", revision=1, shot_ids=[sid])
    for fields in (dict(shot_ids=[]), dict(shot_ids=[wrong]), dict(shot_ids=[sid, sid]), dict(shot_ids=[True]),
                   dict(shot_ids=None), dict(assignee_id=None), dict(verification_job_id=jid)):
        assert c.patch(url, json=dispatch | fields).status_code == 422
    assert as_role("outsider").patch(url, json=dispatch).status_code == 404
    assert as_role("viewer").patch(url, json=dispatch).status_code == 403
    permissions = deps.users.permissions_for
    with monkeypatch.context() as context:
        context.setattr(deps.users, "permissions_for", lambda user: permissions(user) - {"job:read"})
        assert c.get(work).status_code == c.patch(url, json=dispatch).status_code == 403
    with monkeypatch.context() as context:
        context.setenv("FASTVIDEO_PILOT_REVIEW_ISSUES", "0")
        assert c.get(work).status_code == c.patch(url, json=dispatch).status_code == 403
    # 模拟路由通过后、真正写入之前移除项目成员。
    import access

    actor = as_role.id("outsider")
    projects.add_member(pid, actor, as_role.id("editor"))
    check = access.recheck_permission
    with monkeypatch.context() as context:
        def revoked(uid, code):
            if code == "job:read":
                projects.remove_member(pid, actor)
            return check(uid, code)

        context.setattr(access, "recheck_permission", revoked)
        assert as_role("outsider").patch(url, json=dispatch).status_code == 404
    projects.remove_member(pid, actor)
    assert c.patch(url, json=dispatch).status_code == 200
    assert c.patch(url, json=dispatch).status_code == 409
    _media(fresh_project("admin"), eid, sid, "image")
    _media(pid, eid, sid, "video")
    row, = c.get(work).json()["items"]
    assert row["targets"][0]["candidate"] is None
    assert row["targets"][0]["artifact_index"] == 2
    payload = c.get(work).text
    for hidden in ("不应出现在作业摘要", "targets_json", "valid.png", "params_json"):
        assert hidden not in payload


def test_dispatch_checked_at_job_insert(image_issue, as_role, monkeypatch, clean_queue):
    from models import JobSubmitIn
    from services.jobs_pkg.admission import prepare_job, submit_job
    c, pid, eid, sid, jid, url, work = image_issue
    uid = as_role.id("editor")
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[sid])).status_code == 200
    issue_id = int(url.rsplit("/", 1)[1])
    payload = dict(project_id=pid, episode_id=eid, shot_id=sid, capability="image", prompt="重做关键帧",
                   provider_code="mock", model_code="mock-1", execution_mode="local", rework_of_job_id=jid,
                   rework_issue_id=issue_id, rework_issue_revision=2)
    other = _media(pid, eid, sid, "image")[0]
    for bad in ({"rework_issue_id": None}, {"rework_issue_revision": 1}, {"rework_of_job_id": other},
                {"episode_id": None}, {"rework_issue_revision": None}):
        assert c.post("/api/jobs", json=payload | bad).status_code == 422
    valid = payload | {"idempotency_key": f"issue:{issue_id}:2"}
    sent = c.post("/api/jobs", json=valid)
    assert sent.status_code == 202, sent.text
    new_id = sent.json()["id"]
    assert c.post("/api/jobs", json=valid).json()["id"] == new_id
    assert c.post("/api/jobs", json=valid | {"rework_issue_revision": 3}).status_code == 409
    detail = f"/api/jobs/{new_id}"
    assert c.get(detail).json()["rework_issue_id"] == issue_id
    with monkeypatch.context() as ctx:
        ctx.setenv("FASTVIDEO_PILOT_REVIEW_ISSUES", "0")
        assert c.get(detail).json()["rework_issue_id"] is None
        assert c.post("/api/jobs", json=payload).status_code == 422
    draft = JobSubmitIn(**payload)
    prepared = prepare_job(draft, uid)
    assert c.patch(url, json=dict(action="cancel_dispatch", revision=2)).status_code == 200
    with pytest.raises(services.JobInvalid, match="派发范围"):
        submit_job(draft, uid, prepared=prepared)
    assert c.post("/api/jobs", json=payload).status_code == 422
    assert not c.get(work).json()["items"][0]["dispatched"]
    assert [r["id"] for r in jobs.list([pid], shot_id=sid) if r["rework_of_job_id"]] == [new_id]


def test_issue_replay_race_never_returns_another_assignment(image_issue, as_role, monkeypatch, clean_queue):
    from models import JobSubmitIn
    c, pid, eid, sid, jid, url, _ = image_issue
    uid = as_role.id("editor")
    other = _create(c, jid, index=2)
    for link in (url, other):
        assert c.patch(link, json=dict(action="dispatch", revision=1, shot_ids=[sid])).status_code == 200
    payload = dict(project_id=pid, episode_id=eid, shot_id=sid, capability="image", prompt="调整颜色",
                   provider_code="mock", model_code="mock-1", execution_mode="local", rework_of_job_id=jid,
                   rework_issue_id=int(url.rsplit("/", 1)[1]), rework_issue_revision=2,
                   idempotency_key="same-key-two-issues")
    competing = payload | {"rework_issue_id": int(other.rsplit("/", 1)[1])}
    draft = JobSubmitIn(**competing)
    prepared = services.prepare_job(draft, uid)
    sent = c.post("/api/jobs", json=payload)
    assert sent.status_code == 202
    # 模拟先后在路由、服务层查键后才可见的并发写入。最后一种实际触发数据库唯一约束。
    original = jobs.by_key
    for misses in (0, 1, 2):
        hidden = iter(range(misses))
        with monkeypatch.context() as ctx:
            ctx.setattr(jobs, "by_key", lambda key: None if next(hidden, None) is not None else original(key))
            assert c.post("/api/jobs", json=competing).status_code == 409
    with pytest.raises(services.JobInvalid, match="返工问题"):
        services.submit_job(draft, uid, prepared=prepared)
    plain = {k: v for k, v in payload.items() if not k.startswith("rework_issue_")}
    assert c.post("/api/jobs", json=plain).status_code == 409
    assert c.post("/api/jobs", json=payload).json()["id"] == sent.json()["id"]
    assert [r["id"] for r in jobs.list([pid], shot_id=sid) if r["rework_of_job_id"]] == [sent.json()["id"]]


def test_single_shot_verification_and_history(image_issue, as_role):
    c, pid, eid, sid, jid, url, work = image_issue
    uid = as_role.id("editor")
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[sid])).status_code == 200
    assert c.patch(url, json=dict(action="resolve", revision=2)).status_code == 409
    assert c.patch(url, json=_verify(jobs.get(jid))).status_code == 409
    new_id, path = _media(pid, eid, sid, "image")
    new = jobs.get(new_id)
    payload = _verify(new)
    row, = c.get(work).json()["items"]
    assert row["verification"] is None and not row["targets"][0]["candidate"]["approved"]
    # 其他单件的签字不能使当前预览通过，整条已退回也不能复核。
    _sign(new, uid, "approved", "artifact:0")
    assert c.patch(url, json=payload).status_code == 409
    _sign(new, uid, "returned")
    assert c.patch(url, json=payload).status_code == 409
    _sign(new, uid, "approved")
    _sign(new, uid, "rejected", "artifact:2")
    assert c.patch(url, json=payload).status_code == 409
    _sign(new, uid, "approved", "artifact:2")
    row, = c.get(work).json()["items"]
    assert row["verification"]["job_id"] == new_id and row["verification"]["artifact_index"] == 2
    assert c.patch(url, json=dict(action="verify", revision=2)).status_code == 422
    assert c.patch(url, json=payload | {"verification_base_version": "0"*16}).status_code == 409
    # 文件更换与恢复，重新核对的签字始终独立于问题。
    previous = path.read_bytes()
    path.write_bytes(previous + b"new")
    assert c.patch(url, json=payload).status_code == 409
    path.write_bytes(previous)
    signed = c.get(f"/api/jobs/{new_id}/review").json()["signatures"]
    result = c.patch(url, json=payload)
    assert result.status_code == 200, result.text
    item, = result.json()["items"]
    assert item["resolved_at"] and item["verified_job_id"] == new_id and item["dispatched"]
    assert c.patch(url, json=payload).status_code == 409
    assert c.patch(url, json=dict(action="cancel_dispatch", revision=3)).status_code == 409
    next_id, _ = _media(pid, eid, sid, "image")
    assert c.get(work).json()["items"][0]["targets"][0]["candidate"]["job_id"] == new_id
    reopened = c.patch(url, json=dict(action="reopen", revision=3)).json()["items"][0]
    assert reopened["dispatched"] and not reopened["verified_job_id"] and not reopened["resolved_at"]
    assert c.get(work).json()["items"][0]["targets"][0]["candidate"]["job_id"] == next_id
    assert c.patch(url, json=dict(action="assign", revision=4, assignee_id=uid)).status_code == 200
    assert c.patch(url, json=_verify(new, 4)).status_code == 409
    assert c.patch(url, json=dict(action="cancel_dispatch", revision=5)).status_code == 200
    assert not c.get(work).json()["items"][0]["dispatched"]
    assert c.patch(url, json=dict(action="resolve", revision=6)).status_code == 200
    with get_conn() as conn:
        history = conn.execute("""SELECT action, verification_job_id FROM review_issue_work
            WHERE issue_id=? ORDER BY revision""", (int(url.split("/")[-1]),)).fetchall()
    assert [tuple(row) for row in history] == [
        ("dispatch", None), ("verify", new_id), ("reopen", None), ("cancel_dispatch", None)]
    assert c.get(f"/api/jobs/{new_id}/review").json()["signatures"] == signed
    assert not c.get(f"/api/jobs/{jid}/review").json()["signatures"]


def test_job_filter_versions_and_batch_reads(image_issue, monkeypatch, as_role):
    c, pid, eid, sid, jid, url, work = image_issue
    for _ in range(6):
        _create(c, jid, index=2)
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[sid])).status_code == 200
    older = jobs.get(_media(pid, eid, sid, "image")[0])
    _approve(older, pid, as_role.id("editor"))
    newer = jobs.get(_media(pid, eid, sid, "image")[0])
    read = jobfiles.artifacts_many
    batches = []

    def track(paths):
        batches.append(len(paths))
        return read(paths)

    monkeypatch.setattr(jobfiles, "artifacts_many", track)
    rows = c.get(work, params={"job_id": jid}).json()["items"]
    assert len(rows) == 7 and batches == [2]
    assert rows[0]["targets"][0]["candidate"]["job_id"] == newer["id"]
    assert c.patch(url, json=_verify(older)).status_code == 409
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?",
                     (jobs.get(jid)["result_paths_json"], newer["id"]))
    assert c.get(work).json()["items"][0]["targets"][0]["candidate"] is None
    shots.delete(sid)
    assert not c.get(work).json()["items"][0]["targets"][0]["available"]
    assert c.patch(url, json=_verify(newer)).status_code == 409


def _compose(stage):
    comp = service.create(stage["project_id"], stage["episode_id"], stage["user_id"], params={"fps": 24})
    assert worker.run_once("issue-work") == comp["job_id"]
    result = service.view(comp["id"])
    assert result["status"] == "succeeded", result["error_message"]
    return result


@has_media
def test_edited_intervals_crossfade_and_multishot_verification(stage, as_role):
    c = as_role("editor")
    pid, eid, uid = stage["project_id"], stage["episode_id"], stage["user_id"]
    s1, s2 = stage["shot_ids"]
    for src in stage["jobs"]:
        _approve(src, pid, uid)
    with get_conn() as conn:
        conn.execute("UPDATE shot SET trim_in_ms=200,trim_out_ms=900 WHERE id=?", (s1,))
        conn.execute("UPDATE shot SET transition='crossfade' WHERE id=?", (s2,))
    comp = _compose(stage)
    url = _create(c, comp["job_id"], 600)
    _create(c, comp["job_id"], 700)
    _create(c, comp["job_id"], 400, 900)
    _create(c, comp["job_id"], 0)
    work = f"/api/episodes/{eid}/issue-work"
    rows = c.get(work).json()["items"]
    assert [[t["shot_id"] for t in row["targets"] if t["suggested"]] for row in rows] == [
        [s1], [s1, s2], [s1, s2], [s2]]
    assert rows[0]["composition_id"] == comp["id"]
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[s2, s1])).status_code == 200
    replacement = _make_approved_video(pid, eid, s1, uid, "yellow")
    partial = _compose(stage)
    assert c.patch(url, json=_verify(jobs.get(partial["job_id"]))).status_code == 409
    row = c.get(work).json()["items"][2]
    assert row["targets"][0]["candidate"]["job_id"] == replacement["id"]
    assert not row["verification"] and row["targets"][1]["candidate"] is None
    _make_approved_video(pid, eid, s2, uid, "green")
    assert not c.get(work).json()["items"][2]["verification"]
    complete = _compose(stage)
    proof = jobs.get(complete["job_id"])
    row = c.get(work).json()["items"][2]
    assert row["verification"]["composition_id"] == complete["id"]
    assert row["verification"]["composition_version"] == 3
    assert c.patch(url, json=_verify(replacement)).status_code == 409
    _sign(proof, uid, "returned")
    assert c.patch(url, json=_verify(proof)).status_code == 409
    _sign(proof, uid, "approved")
    _sign(replacement, uid, "rejected")
    assert c.patch(url, json=_verify(proof)).status_code == 409
    _sign(replacement, uid, "approved")
    assert c.patch(url, json=_verify(proof)).status_code == 200
    closed = next(i for i in c.get(work).json()["items"] if i["issue"]["resolved_at"])
    assert closed["verified_job_id"] == complete["job_id"] and not closed["verification"]


@has_media
def test_original_timeline_after_reordering_and_bad_data(stage, as_role, fresh_project):
    c = as_role("editor")
    pid, eid, uid = stage["project_id"], stage["episode_id"], stage["user_id"]
    s1, s2 = stage["shot_ids"]
    for src in stage["jobs"]:
        _approve(src, pid, uid)
    comp = _compose(stage)
    row = comp["timeline"]["shots"][1]
    url = _create(c, comp["job_id"], row["start_ms"])
    work = f"/api/episodes/{eid}/issue-work"
    assert c.put(f"/api/episodes/{eid}/shots/reorder", json={"shot_ids": [s2, s1]}).status_code == 200
    targets = c.get(work).json()["items"][0]["targets"]
    assert [(t["shot_id"], t["suggested"]) for t in targets] == [(s1, False), (s2, True)]
    other = fresh_project("admin")
    row["video"]["job_id"] = _media(other, eid, s2, "video")[0]
    for bad in (json.dumps(comp["timeline"]), "null", "{"):
        with get_conn() as conn:
            conn.execute("UPDATE composition SET timeline_json=? WHERE id=?", (bad, comp["id"]))
        returned = c.get(work).json()["items"][0]["targets"]
        assert not returned or (not returned[1]["available"] and returned[1]["job_id"] is None)
        assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[s2])).status_code == 422


@has_media
def test_reimported_original_is_not_a_replacement(stage, as_role):
    c = as_role("editor")
    pid, uid, eid = stage["project_id"], stage["user_id"], stage["episode_id"]
    raw = [jobfiles.artifact_at(src["result_paths_json"], 0).read_bytes() for src in stage["jobs"]]
    shot = stage["shot_ids"][0]
    original = _upload(c, shot, raw[0], key="original").json()["job_id"]
    url = _create(c, original)
    work = f"/api/episodes/{eid}/issue-work"
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[shot])).status_code == 200
    same = jobs.get(_upload(c, shot, raw[0], key="same").json()["job_id"])
    _approve(same, pid, uid)
    assert not c.get(work).json()["items"][0]["targets"][0]["candidate"]
    new = jobs.get(_upload(c, shot, raw[1], key="replacement").json()["job_id"])
    _approve(new, pid, uid)
    assert c.get(work).json()["items"][0]["verification"]["job_id"] == new["id"]
    # 新版素材签字之后再改镜头来源，旧签字不再能证明这次返工。
    with get_conn() as conn:
        conn.execute("UPDATE shot SET summary='剧情发生变化' WHERE id=?", (shot,))
    assert c.patch(url, json=_verify(new)).status_code == 409


@has_media
def test_rework_submit_rechecks_picks_and_frozen_files(stage, as_role, monkeypatch):
    from test_episode_cut import _save

    c = as_role("editor")
    pid, eid, uid = stage["project_id"], stage["episode_id"], stage["user_id"]
    sid = stage["shot_ids"][0]
    for src in stage["jobs"]:
        _approve(src, pid, uid)
    original = _compose(stage)
    url = _create(c, original["job_id"])
    assert c.patch(url, json=dict(action="dispatch", revision=1, shot_ids=[sid])).status_code == 200
    newer = _make_approved_video(pid, eid, sid, uid, "yellow")
    pick = dict(shot_id=sid, job_id=newer["id"], artifact_index=0)
    plan = dict(issue_id=int(url.split("/")[-1]), revision=2, source_id=original["id"], picks=[pick])
    create = f"/api/projects/{pid}/compositions"
    body = {"episode_id": eid, "rework": plan, "idempotency_key": f"work-{newer['id']}"}
    for changes in ({"revision": 1}, {"source_id": 1001}, {"picks": [pick, pick]},
                    {"picks": [{**pick, "artifact_index": 1}]}, {"issue_id": 1001}):
        response = c.post(create, json={**body, "rework": {**plan, **changes}})
        assert response.status_code == 409, response.text
    with monkeypatch.context() as m:
        m.setattr("pilots.enabled", lambda _: False)
        assert c.post(create, json=body).status_code == 403
    assert _save(c, sid, stage["jobs"][0]).status_code == 200
    conflict = c.post(create, json=body)
    assert conflict.status_code == 409 and "第 1 镜没有取用" in conflict.text, conflict.text
    assert len(c.get(create).json()) == 1
    assert _save(c, sid, newer).status_code == 200
    created = c.post(create, json=body)
    assert created.status_code == 201, created.text
    assert created.json()["timeline"]["rework"] == plan
    assert worker.run_once("work-cut") == created.json()["job_id"]
    pending, = c.get(f"/api/episodes/{eid}/issue-work").json()["items"]
    assert pending["verification"]["job_id"] == created.json()["job_id"]
    assert not pending["issue"]["resolved_at"]
    assert c.post(create, json=body).json()["id"] == created.json()["id"]
    assert c.post(create, json={**body, "idempotency_key": None}).status_code == 409
    assert len(c.get(create).json()) == 2
