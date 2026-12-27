"""制作待办在同一集的真实流转，隔离历史计费、签字和交付用途。"""
import pytest

import jobfiles
import services
from db import get_conn
from repositories.compositions import compositions
from repositories.jobs import jobs
from repositories.reviews import reviews
from tests.test_production import _episode, _shot, _succeeded_video_job, people_id


@pytest.fixture
def episode(as_role, fresh_project, clean_queue):
    c = as_role("editor")
    pid = fresh_project("editor")
    eid = _episode(c, pid)
    return c, pid, eid


def board(c, pid, eid, detailed=True):
    res = c.get(f"/api/projects/{pid}/production",
                params={"episode_id": eid, "include_shot_tasks": detailed})
    assert res.status_code == 200, res.text
    return res.json()["board"]


def sign(c, pid, job, decision):
    reviews.upsert_sign(project_id=pid, target_kind="job", target_id=job["id"],
                        gate_id=None, base_version=services.artifact_version(job), anchor="artifact",
                        decision=decision, note="", user_id=people_id(c))


@pytest.mark.parametrize("kinds,sub,hint", [
    ([], 0, "先导入小说或新建剧本"),
    (["novel"], 0, "可从小说提取候选，也可先改编为剧本"),
    (["script"], 1, "可从剧本提取分镜与资产"),
    (["novel", "script"], 0, "可从小说或剧本提取候选"),
])
def test_原稿准备与解析入口跟随本集材料(episode, kinds, sub, hint):
    c, pid, eid = episode
    for kind in kinds:
        services.create_document(pid, eid, kind, "夜航", "原稿", "editor")
    data = c.get(f"/api/projects/{pid}/production?episode_id={eid}&include_project_stages=true").json()
    source, parse = data["board"]["stages"][:2]
    assert source["label"] == "原稿准备" and source["done"] == int(bool(kinds))
    assert ("小说 1" in source["note"]) == ("novel" in kinds)
    assert ("剧本 1" in source["note"]) == ("script" in kinds)
    assert parse["note"] == hint
    if kinds == ["novel"]:
        first = board(*episode)["handoffs"][0]
        assert first["kind"] == "novel" and first["note"] == hint
    assert source["entry"] == parse["entry"] == {"module": "writing", "sub": sub}
    for stage in data["project_stages"][:2]:
        assert stage["per_episode"][0]["entry"] == source["entry"]


def test_空集原稿分镜待审到预检不重建作业(episode):
    c, pid, eid = episode
    assert not board(*episode, detailed=False)["handoffs"]
    assert board(*episode)["handoffs"][0]["kind"] == "script"
    services.create_document(pid, eid, "script", "夜航", "原稿", "editor")
    assert board(*episode)["handoffs"][0]["kind"] == "storyboard"
    sid = _shot(c, eid)["id"]
    item, = board(*episode)["handoffs"]
    assert item["shot_id"] == sid and "资产引用" in item["note"]
    job = _succeeded_video_job(pid, eid, sid)
    current = board(*episode)
    assert current["shot_tasks"][0]["job_id"] == job["id"] and not current["handoffs"]
    sign(c, pid, job, "approved")
    assert board(*episode)["handoffs"][0]["kind"] == "compose"
    assert len(jobs.list([pid], episode_id=eid)) == 1


def test_历史云端核对独立于最新作业且不跨集(episode):
    c, pid, eid = episode
    sid = _shot(c, eid)["id"]
    other = _episode(c, pid, "另一集")
    params = dict(project_id=pid, capability="video", kind="video_cloud", execution_mode="cloud",
                  provider_code="mock", model_code="mock-1")
    old, unknown, unrelated = [jobs.create({**params, "episode_id": ep, "shot_id": shot})["id"]
                               for ep, shot in [(eid, sid), (eid, sid), (other, None)]]
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed',billable_status='pending_reconciliation' WHERE id=?", (old,))
        conn.execute("UPDATE job SET status='needs_attention' WHERE id IN (?,?)", (unknown, unrelated))
    new = jobs.create({**params, "episode_id": eid, "shot_id": sid})
    current = board(*episode)
    assert current["counts"]["attention"] == 2
    assert [t["attention_kind"] for t in current["handoffs"][:2]] == ["billing", "result"]
    note = next(s["note"] for s in current["stages"] if s["key"] == "review")
    assert "1 条结果待核对" in note and "1 笔费用待对账" in note
    assert [(i["kind"], i["job_id"]) for i in current["handoffs"]] == [
        ("attention", old), ("attention", unknown), ("running", new["id"])]
    assert current["counts"]["videos_retryable"] == 0


def test_无台词不自动要求配音且只引导未完成的类型(episode):
    c, pid, eid = episode
    _shot(c, eid)
    with get_conn() as conn:
        for kind, state in [("music", "draft"), ("sfx", "ready"), ("music", "failed"), ("dialogue", "queued")]:
            conn.execute("INSERT INTO audio_clip(project_id, episode_id, kind, status) VALUES (?,?,?,?)",
                         (pid, eid, kind, state))
    state = board(*episode)
    stage = state["stages"][5]
    assert (stage["done"], stage["total"], stage["failed"], stage["pending"]) == (1, 4, 1, 2)
    waiting, = [h for h in state["handoffs"] if h["kind"] == "audio_running"]
    assert waiting["audio_kind"] == "dialogue"
    item, = [h for h in state["handoffs"] if h["kind"] == "audio"]
    assert item["audio_kind"] == "music" and item["note"] == "草稿 1 条，失败 1 条"


@pytest.mark.parametrize("decision,expected", [(None, "sign"), ("returned", "returned"), ("approved", "delivered")])
def test_目标当版与新版预演分开并识别失效文件(episode, decision, expected):
    c, pid, eid = episode
    _shot(c, eid)
    for i, mode in enumerate(("standard", "animatic"), start=1):
        job = _succeeded_video_job(pid, eid, None)
        comp = compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None, version=i,
                                   timeline={"mode": mode}, params={"mode": mode}, job_id=job["id"], created_by=None)
        if i == 1:
            formal, cid = job, comp["id"]
            if decision:
                sign(c, pid, job, decision)
    latest = board(*episode)["handoffs"][-1]
    assert (latest["kind"], latest["composition_id"], latest["job_id"]) == (expected, cid, formal["id"])
    current = c.get(f"/api/projects/{pid}/production?episode_id={eid}").json()["overview"]["current"]
    assert current["target_version"] == 1 and current["target_composition_id"] == cid
    assert current["quality_status"] == "unchecked" and current["package_revision"] is None
    if expected == "delivered":
        items = [item for item in board(*episode)["handoffs"] if item["composition_id"]]
        assert [i["kind"] for i in items] == ["quality", "delivered"]
        assert items[0]["composition_id"] == cid and "尚未质检" in items[0]["note"]
        assert "暂无批次" in latest["note"] and "已签字" in latest["note"]
    jobfiles.artifact_at(formal["result_paths_json"], 0).unlink()
    assert board(*episode)["handoffs"][-1]["kind"] == "diagnose"
    assert c.put(f"/api/projects/{pid}", json={"name": "预演", "delivery_mode": "animatic"}).is_success
    only, = board(*episode)["handoffs"]
    assert only["kind"] == "sign" and only["composition_id"] == comp["id"]


def test_交付目标预演可先检查静帧(episode):
    c, pid, eid = episode
    _shot(c, eid)
    c.put(f"/api/projects/{pid}", json={"name": "预演", "delivery_mode": "animatic"})
    item, = board(*episode)["handoffs"]
    assert item["kind"] == "compose" and item["mode"] == "animatic"


def test_素材建议随当版签字变化不掩盖未签缺口(episode):
    from repositories.content import assets

    c, pid, eid = episode
    asset = assets.create(pid, "prop", "琴盒", "", "黑色", [])
    ids = [_shot(c, eid, asset_ids=[asset["id"]])["id"] for _ in range(2)]
    job = _succeeded_video_job(pid, eid, ids[0])
    sign(c, pid, job, "approved")
    assert [(t["shot_id"], t["optional"]) for t in board(*episode)["shot_tasks"]] == [
        (ids[0], True), (ids[1], False)]
    jobfiles.artifact_at(job["result_paths_json"], 0).write_bytes(b"changed")
    assert not any(t["optional"] for t in board(*episode)["shot_tasks"])


def test_撤销权限不下发账单入口和音频分类(episode, monkeypatch):
    from repositories.users import users

    c, pid, eid = episode
    job = _succeeded_video_job(pid, eid, None)
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='needs_attention' WHERE id=?", (job["id"],))
        conn.execute("INSERT INTO audio_clip(project_id, episode_id, kind) VALUES (?,?,'sfx')", (pid, eid))
    assert {i["kind"] for i in board(*episode)["handoffs"]} == {"attention", "audio", "script"}
    actual = users.permissions_for
    monkeypatch.setattr(users, "permissions_for", lambda user: actual(user) - {"job:read", "audio:read"})
    assert [i["kind"] for i in board(*episode)["handoffs"]] == ["script"]
