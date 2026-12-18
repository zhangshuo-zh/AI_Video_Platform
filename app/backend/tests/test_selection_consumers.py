"""同一件通过的媒体贯穿首页、工作台、分镜预览、交接、对口型和产线。"""
import hashlib
import json

import pytest

import jobfiles
import production
import services
from db import get_conn
from pipeline_pkg.dispatch import _sync_review_nodes
from pipeline_pkg.execute import _commit_composition
from pipeline_pkg.graph import _find_approval, _upstream_video
from production_pkg.delivery import episode_deliveries
from repositories.audio import clips
from repositories.compositions import compositions
from repositories.content import shots
from repositories.jobs import jobs
from repositories.pipeline import NODE_REVIEW, pipeline_repo
from schemas.content import ShotExtractFrameIn
from services.content_operations import ContentOperationError, _frame_video
from services.media_selection import shot_input
from test_artifact_state import _review
from test_composition import _clip, _has_ffmpeg
from test_shot_workbench import _setup, _video_job


def _two_files(job):
    first = jobfiles.artifact_at(job["result_paths_json"], 0)
    second = first.with_name("second.mp4")
    second.write_bytes(b"second")
    paths = json.dumps([jobfiles.relative(p) for p in (first, second)])
    with get_conn() as conn:
        conn.execute("UPDATE job SET result_paths_json=? WHERE id=?", (paths, job["id"]))
    return jobs.get(job["id"]), second


@pytest.fixture
def selection(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job, second = _two_files(_video_job(pid, eid, sid, c))
    uid = as_role.id("editor")
    _review(job, uid, anchor="artifact:1")
    return c, pid, eid, sid, uid, job, second


def test_every_consumer_uses_selected_item(selection):
    c, pid, eid, sid, uid, job, second = selection
    _review(job, uid, anchor="artifact:0", decision="rejected")
    view = production.shot_workbench(sid)
    assert view["compose_ready"]["can_compose"]
    formal = view["preview"]["formal_video"]
    assert formal["media_index"] == 1 and not formal["block_reason"] and not formal["whole_approved"]
    assert len([s for s in view["review"]["signs"] if s["current"]]) == 2
    assert services._signed_ready_for([pid]) == {pid: 1}
    row, = c.get(f"/api/episodes/{eid}/shots?include_jobs=true").json()
    assert row["job_summary"]["preview"]["index"] == 1
    shot = shots.get(sid)
    assert _frame_video(shot, ShotExtractFrameIn(), pid)[1] == second
    assert shot_input(pid, shot) == ("video", jobfiles.relative(second))
    node = {"node_type": "shot_review", "job_id": job["id"], "depends_on_json": '["generate"]'}
    assert _find_approval(node, {})["binding"]["artifact_index"] == 1
    upstream = {"generate": {"node_type": "video_generate", "job_id": job["id"]}}
    assert _upstream_video(node, upstream) == jobfiles.relative(second)


@pytest.mark.parametrize("change", ["duplicate", "replace", "remove"])
def test_ambiguous_or_changed_media_cannot_be_used(selection, change):
    c, pid, eid, sid, uid, job, second = selection
    if change == "duplicate":
        _review(job, uid, anchor="artifact:0")
    elif change == "replace":
        second.write_bytes(b"xxxxxx")
    else:
        second.unlink()
    view = production.shot_workbench(sid)
    reason = view["videos"]["jobs"][0]["block_reason"]
    assert reason and not view["compose_ready"]["can_compose"]
    assert any(reason in row["text"] for row in view["compose_ready"]["blockers"])
    assert not view["preview"]["formal_video"]
    assert services._signed_ready_for([pid]) == {}
    row, = c.get(f"/api/episodes/{eid}/shots?include_jobs=true").json()
    assert row["job_summary"]["preview"] is None
    assert _find_approval({"node_type": "shot_review", "job_id": job["id"]}, {}) is None
    assert shot_input(pid, shots.get(sid)) == ("", "")
    with pytest.raises(ContentOperationError):
        _frame_video(shots.get(sid), ShotExtractFrameIn(), pid)


def test_old_signature_without_proof_returns_to_pending(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    uid = as_role.id("editor")
    _review(job, uid)
    assert services._pending_artifacts_for([pid]) == {pid: 0}
    with get_conn() as conn:
        conn.execute("UPDATE review_item SET artifact_sha256_json=NULL WHERE target_kind='job' AND target_id=?",
                     (job["id"],))
    assert services._pending_artifacts_for([pid]) == {pid: 1}
    assert services._signed_ready_for([pid]) == {}
    _review(job, uid)
    assert services._pending_artifacts_for([pid]) == {pid: 0}
    assert services._signed_ready_for([pid]) == {pid: 1}


@pytest.mark.parametrize("imported", [False, True])
def test_unsigned_preview_checks_the_original_file(as_role, clean_queue, imported):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    job = _video_job(pid, eid, sid, c)
    output = jobfiles.artifact_at(job["result_paths_json"], 0)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    with get_conn() as conn:
        conn.execute("UPDATE job SET provider_code=?, params_json=?, resources_json=? WHERE id=?",
                     ("local-import" if imported else job["provider_code"],
                      json.dumps({"sha256": digest, "secret": "private prompt"}),
                      json.dumps({"artifact_sha256": [digest], "samples": ["private log"]}), job["id"]))
    narrow, = jobs.shot_job_aggregates(eid, pid)
    assert "private" not in narrow["params_json"] + narrow["resources_json"]
    opts = ShotExtractFrameIn(job_id=job["id"], artifact_index=0)
    assert _frame_video(shots.get(sid), opts, pid)[1] == output
    url = f"/api/episodes/{eid}/shots?include_jobs=true"
    assert c.get(url).json()[0]["job_summary"]["preview"]["index"] == 0
    output.write_bytes(b"X" * output.stat().st_size)
    assert c.get(url).json()[0]["job_summary"]["preview"] is None
    assert shot_input(pid, shots.get(sid)) == ("", "")
    with pytest.raises(ContentOperationError) as exc:
        _frame_video(shots.get(sid), opts, pid)
    assert exc.value.status_code == 409
    # 模拟库内写入绕过 API 的通过结论，列表仍要核实生成回执。
    _review(job, as_role.id("editor"))
    assert not services._signed_ready_for([pid])


def test_delivery_checks_output_against_composition_record(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, _ = _setup(c)
    job = _video_job(pid, eid, None, c)
    uid = as_role.id("editor")
    output = jobfiles.artifact_at(job["result_paths_json"], 0)
    comp = compositions.create(project_id=pid, episode_id=eid, pipeline_run_id=None, version=1,
                               timeline={}, params={}, job_id=job["id"], created_by=uid)
    compositions.record_output(comp["id"], output_path=jobfiles.relative(output),
                               sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                               bytes_=output.stat().st_size, duration_ms=1000, width=320, height=320)
    _review(job, uid)
    node = {"node_type": "export_review", "job_id": job["id"]}
    assert episode_deliveries(pid, eid)[eid]["delivered"]
    assert _find_approval(node, {})["decision"] == "approved"
    output.write_bytes(b"Z" * output.stat().st_size)
    _review(job, uid)
    assert not episode_deliveries(pid, eid)[eid]["delivered"]
    assert _find_approval(node, {}) is None


def test_audio_waits_for_the_signed_track(as_role, clean_queue):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    clip = clips.create(project_id=pid, episode_id=eid, shot_id=sid, kind="dialogue",
                        speaker="阿澜", text="再来一条。", created_by=uid)
    job = jobs.create({"project_id": pid, "episode_id": eid, "shot_id": sid,
                       "capability": "tts", "kind": "tts", "execution_mode": "local",
                       "provider_code": "mock", "model_code": "mock-1"})
    jid = job["id"]
    clips.set_job(clip["id"], jid)
    assert jobs.claim_next("audio-select", 60)["id"] == jid
    _, folder = jobfiles.ensure_dirs(jid)
    paths = [folder / name for name in ("timestamps.json", "take-a.wav", "take-b.wav")]
    for file in paths:
        file.write_bytes(file.name.encode())
    jobs.succeed(jid, "audio-select", "", [jobfiles.relative(p) for p in paths], 5)
    pending = services.audio_sync(clips.get(clip["id"]))
    assert pending["status"] == "queued" and not pending["path"] and pending["job_error"]
    _review(jobs.get(jid), uid, anchor="artifact:2")
    ready = services.audio_sync(clips.get(clip["id"]))
    assert ready["status"] == "ready" and ready["path"] == jobfiles.relative(paths[2])


@pytest.mark.skipif(not _has_ffmpeg(), reason="需要 FFmpeg 生成真实视频")
@pytest.mark.parametrize("change", [True, False])
def test_pipeline_detects_new_selection_after_review(as_role, clean_queue, change):
    c = as_role("editor")
    pid, eid, (sid,) = _setup(c)
    uid = as_role.id("editor")
    job, second = _two_files(_clip(pid, eid, sid, uid, "red"))
    second.write_bytes(jobfiles.artifact_at(job["result_paths_json"], 0).read_bytes())
    _review(job, uid, anchor="artifact:1")
    template = pipeline_repo.latest_templates()[0]
    run = pipeline_repo.create_run(
        project_id=pid, episode_id=eid, template_id=template["id"], template_version=template["version"],
        input_snapshot={}, idempotency_key=None, created_by=uid, started_at="2026-12-16 10:00:00")
    key = f"review#s{sid}"
    pipeline_repo.create_nodes(run["id"], [
        {"node_key": key, "node_type": "shot_review", "depends_on": [], "input": {"job_id": job["id"]}},
        {"node_key": "compose", "node_type": "export_compose", "depends_on": [key]},
    ])
    review, compose = pipeline_repo.nodes_for_run(run["id"])
    assert pipeline_repo.try_begin(review["id"])
    assert pipeline_repo.finish_node(review["id"], NODE_REVIEW)
    _sync_review_nodes(run, pipeline_repo.nodes_for_run(run["id"]))
    reviewed = pipeline_repo.get_node(review["id"])
    assert json.loads(reviewed["output_json"])["artifact_index"] == 1
    assert _upstream_video(compose, {key: reviewed}) == jobfiles.relative(second)
    # 即使文件内容相同，改签另一件也不能偷换当时审核的选件。
    if change:
        _review(job, uid, decision="returned", anchor="artifact:1")
        _review(job, uid, anchor="artifact:0")
        assert _upstream_video(compose, {key: reviewed}) is None
    _commit_composition(run, compose, f"test-selection-{run['id']}")
    result = pipeline_repo.get_node(compose["id"])
    if change:
        assert result["error_code"] == "composition_precheck" and "采用的文件" in result["error_message"]
        assert compositions.count_for_project(pid) == 0
    else:
        timeline = json.loads(compositions.by_job(result["job_id"])["timeline_json"])
        assert timeline["shots"][0]["video"]["artifact_index"] == 1
