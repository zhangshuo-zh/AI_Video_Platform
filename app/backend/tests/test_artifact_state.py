"""同一作业在镜头、资产、审核、首页与成片中应得到同一份当版结论。"""
import json

import pytest

import jobfiles
import precheck
import production
import services
from composition import timeline
from db import get_conn
from repositories.content import assets, episodes, shots, variants
from repositories.jobs import jobs
from repositories.reviews import reviews
from test_m3_features import _has_ffmpeg, _make_approved_video
from test_shot_workbench import _setup, _video_job


def _review(job, user_id, *, decision="approved", version=None, anchor="artifact"):
    reviews.upsert_sign(
        project_id=job["project_id"], target_kind="job", target_id=job["id"],
        gate_id=None, base_version=services.artifact_version(job) if version is None else version,
        anchor=anchor, decision=decision, note="测试", user_id=user_id,
    )


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg 生成可合成的视频")
def test_成片按当版签字及媒体取片且不依赖重新生成模型(as_role, fresh_project, clean_queue, monkeypatch):
    pid = fresh_project("editor")
    user = as_role.id("editor")
    eid = episodes.create(pid, "第 1 集")["id"]
    asset_id = assets.create(pid, "character", "阿昭", "", "", [])["id"]
    variant = variants.create(asset_id=asset_id, variant_type="outfit", name="常服", prompt="青衣")
    sid = shots.create(eid, "一镜", "提示词", 5, [asset_id], [variant["id"]])["id"]
    job = _make_approved_video(pid, eid, sid, user, "blue")
    target = jobfiles.artifact_at(job["result_paths_json"], 0)
    blocker = {"code": "model.route", "level": precheck.BLOCK, "text": "缺少生成模型", "locate": {}}
    monkeypatch.setattr(precheck, "shot_precheck", lambda *_: {"items": [blocker]})
    view = production.shot_workbench(sid)
    ready = view["compose_ready"]
    assert timeline.build(pid, eid)["shots"][0]["video"]["job_id"] == job["id"]
    assert ready["can_compose"] and not ready["blockers"]
    assert not ready["can_generate"] and ready["generation_blockers"] == [blocker]
    assert view["refs"]["variants"][0]["prompt"] == "青衣"
    assert production.asset_impact(asset_id)["shots"][0]["signed"]
    # 变长后文件仍然可解码。先前签字只作为历史展示。
    with target.open("ab") as stream:
        stream.write(b"updated")
    view = production.shot_workbench(sid)
    assert view["videos"]["jobs"][0]["sign"] is None
    assert view["preview"]["formal_video"] is None
    assert view["review"]["signs"][0]["current"] is False
    assert view["review"]["pending"][0]["job_id"] == job["id"]
    assert not view["compose_ready"]["signed_ok"] and not view["compose_ready"]["can_compose"]
    assert services.job_review_state(job)["stale"]
    assert not production.asset_impact(asset_id)["shots"][0]["signed"]
    assert services._signed_ready_for([pid]) == {}
    with pytest.raises(timeline.CompositionInvalid) as exc:
        timeline.build(pid, eid)
    assert "签字" in str(exc.value.reasons)
    # 结论矛盾必须停下。保留原意见，明确改判后再取片。
    _review(job, user, anchor="artifact:0")
    _review(job, user, decision="rejected")
    view = production.shot_workbench(sid)
    assert not view["compose_ready"]["can_compose"]
    assert "冲突" in view["videos"]["jobs"][0]["block_reason"]
    assert services._signed_ready_for([pid]) == {}
    with pytest.raises(timeline.CompositionInvalid):
        timeline.build(pid, eid)
    assert services.job_review_state(job)["counts"] == {"approved": 1, "rejected": 1, "returned": 0}
    _review(job, user)
    assert timeline.build(pid, eid)["shots"][0]["video"]["review"] == "approved"


def test_最新作业没有可用视频时不回落到旧作业(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    old = _video_job(pid, eid, sid, c)
    _review(old, uid)
    current = _video_job(pid, eid, sid, c)
    video = jobfiles.artifact_at(current["result_paths_json"], 0)
    video.write_bytes(b"")
    _review(current, uid)
    view = production.shot_workbench(sid)
    assert view["videos"]["formal_job_id"] == old["id"]
    assert not view["compose_ready"]["can_compose"] and not view["compose_ready"]["media_ok"]
    assert view["compose_ready"]["job_id"] == current["id"]
    assert services._signed_ready_for([pid]) == {}


def test_选择实际媒体且过期或越界签字不计入当前(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    job = _video_job(pid, eid, sid, c)
    video = jobfiles.artifact_at(job["result_paths_json"], 0)
    metadata = video.with_suffix(".json")
    metadata.write_text("{}")
    paths = [jobfiles.relative(metadata), jobfiles.relative(video)]
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json = ? WHERE id = ?", (json.dumps(paths), job["id"]))
    job = jobs.get(job["id"])
    _review(job, uid, anchor="artifact:2")
    _review(job, uid, version="old")
    assert services.job_review_state(job)["counts"]["approved"] == 0
    assert services._signed_ready_for([pid]) == {}
    _review(job, uid, anchor="artifact:1")
    _review(job, uid, decision="returned", version="past")
    view = production.shot_workbench(sid)
    assert view["videos"]["jobs"][0]["sign"]["decision"] == "approved"
    assert view["videos"]["jobs"][0]["media_index"] == 1
    assert services._signed_ready_for([pid]) == {pid: 1}


def test_单条审核与批量清单对旧路径和无效媒体一致(tmp_path, monkeypatch):
    root = tmp_path / "jobs"
    outputs = root / "10" / "outputs"
    outputs.mkdir(parents=True)
    monkeypatch.setattr(jobfiles, "JOBS_DIR", root)
    (outputs / "clip.mp4").write_bytes(b"video")
    (outputs / "folder.mp4").mkdir()
    outside = tmp_path / "other.mp4"
    outside.write_bytes(b"outside")
    (outputs / "link.mp4").symlink_to(outside)
    paths = [r"10\outputs\clip.mp4", "10/outputs/folder.mp4", "10/outputs/link.mp4", "bad\x00.mp4"]
    raw = json.dumps(paths)
    expected = [{"path": path, "exists": i == 0, "size": 5 if i == 0 else 0} for i, path in enumerate(paths)]
    assert jobfiles.artifacts_many([raw]) == [expected]
    assert jobfiles.artifacts(raw) == expected


def test_产线审核使用当版有效锚点并选取视频而非元数据(as_role, clean_queue):
    from pipeline_pkg.graph import _find_approval, _upstream_video

    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    job = _video_job(pid, eid, sid, c)
    video = jobfiles.artifact_at(job["result_paths_json"], 0)
    metadata = video.with_suffix(".json")
    metadata.write_text("{}")
    paths = [jobfiles.relative(metadata), jobfiles.relative(video)]
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json = ? WHERE id = ?", (json.dumps(paths), job["id"]))
    job = jobs.get(job["id"])
    node = {"node_type": "shot_review", "job_id": job["id"], "depends_on_json": '["generate"]'}
    by_key = {"generate": {"node_type": "video_generate", "job_id": job["id"]}}
    _review(job, uid, decision="rejected")
    _review(job, uid, anchor="artifact:1")
    assert _find_approval(node, {})["decision"] == "rejected"
    assert _upstream_video(node, by_key) is None
    _review(job, uid)
    assert _find_approval(node, {})["decision"] == "approved"
    assert _upstream_video(node, by_key) == paths[1]


def test_首页只由符合项目交付目标的版本抵扣待合成(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    job = _video_job(pid, eid, sid, c)
    _review(job, uid)
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO composition
                 (project_id, episode_id, version, timeline_json, params_json, created_by, created_at, updated_at)
               VALUES (?,?,?,?,?,?, datetime('now','localtime','+2 seconds'), datetime('now','localtime','+2 seconds'))""",
            (pid, eid, 1, '{"mode":"animatic"}', "{}", uid))
    assert services._signed_ready_for([pid]) == {pid: 1}
    with get_conn() as conn:
        conn.execute("UPDATE project SET delivery_mode = 'animatic' WHERE id = ?", (pid,))
    assert services._signed_ready_for([pid]) == {}


def test_五十条窗口以外的正式预览不顶替最新成功作业(as_role, clean_queue, monkeypatch):
    from db import transaction

    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    approved = _video_job(pid, eid, sid, c)
    _review(approved, as_role.id("editor"))
    newer = _video_job(pid, eid, sid, c)
    with transaction() as conn:
        for _ in range(50):
            jobs.create({"project_id": pid, "episode_id": eid, "shot_id": sid,
                         "capability": "video", "kind": "video_local", "execution_mode": "local",
                         "provider_code": "mock", "model_code": "mock-1"})
        conn.execute("UPDATE job SET status = 'cancelled' WHERE project_id = ? AND status = 'queued'", (pid,))
    scans = []
    original = jobfiles.artifacts_many

    def scan(manifests):
        scans.append(manifests)
        return original(manifests)

    monkeypatch.setattr(jobfiles, "artifacts_many", scan)
    view = production.shot_workbench(sid)
    assert view["videos"]["formal_job_id"] == approved["id"]
    assert view["preview"]["formal_video"]["job_id"] == approved["id"]
    assert view["compose_ready"]["job_id"] == newer["id"]
    assert not view["compose_ready"]["can_compose"]
    assert len(scans) == 1 and len(scans[0]) == 52
