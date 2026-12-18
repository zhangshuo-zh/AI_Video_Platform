"""从审核接口到实际画面、Worker 和工程包，始终复用同一件媒体。"""
import hashlib
import json
import os
from zipfile import ZipFile

import pytest

import jobfiles
import precheck
import reviewkit
import services
import worker
from composition import exporter, service, subtitles, timeline, validators
from config import FILES_DIR
from db import get_conn
from repositories.compositions import compositions
from repositories.content import shots
from repositories.jobs import jobs
from repositories.reviews import reviews
from test_composition import _approve, _clip, _has_ffmpeg
from test_foley_recipe import _coast, _put
from test_m3_features import _write_test_png
from test_segment_rework import _clip as _frames, _ffmpeg
from test_shot_media import _upload
from test_shots import _episode

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="需要真实 FFmpeg")


@pytest.fixture
def scene(fresh_project, as_role, clean_queue):
    pid, eid = _episode(fresh_project)
    sid = shots.create(eid, "雨夜", "", 1.0, [])["id"]
    return pid, eid, sid, as_role.id("editor")


def _decide(job, uid, decision="approved", anchor="artifact"):
    return reviews.upsert_sign(
        project_id=job["project_id"], target_kind=reviews.JOB, target_id=job["id"],
        gate_id=None, base_version=services.artifact_version(job),
        anchor=anchor, decision=decision, note="复核", user_id=uid)


def _render(comp):
    assert worker.run_once("binding") == comp["job_id"]
    stored = compositions.get(comp["id"])
    assert stored["output_path"] and stored["sha256"], jobs.get(comp["job_id"])["error_message"]
    result = service.view(comp["id"])
    assert result["status"] == "succeeded", result["error_message"]
    return jobfiles.resolve_artifact(result["output_path"])


def _rgb(path):
    return _ffmpeg("-i", str(path), "-vf", "scale=1:1,format=rgb24",
                   "-frames:v", "1", "-f", "rawvideo", "-")


def _multivideo(scene):
    pid, eid, sid, uid = scene
    job = jobs.create({
        "project_id": pid, "episode_id": eid, "shot_id": sid,
        "capability": "video", "kind": "video_local", "execution_mode": "local",
        "provider_code": "mock", "model_code": "mock-1", "created_by": uid,
        "prompt_snapshot": "同一作业的两条候选", "params": {}, "input_refs": [],
    })
    jid = job["id"]
    assert jobs.claim_next("binding", 60)["id"] == jid
    _, folder = jobfiles.ensure_dirs(jid)
    red = _frames(folder / "red.mp4", 12, rate="24", pattern="color=c=red:s=640x360")
    blue = _frames(folder / "blue.mp4", 24, rate="24", pattern="color=c=blue:s=640x360")
    jobs.succeed(jid, "binding", "", [jobfiles.relative(red), jobfiles.relative(blue)], 1)
    return jobs.get(jid), red, blue


def test_single_approved_file_is_the_actual_output_and_draft_source(scene, as_role, tmp_path):
    pid, eid, sid, uid = scene
    job, red, blue = _multivideo(scene)
    jid = job["id"]
    c = as_role("editor")
    url = f"/api/jobs/{jid}/review"
    checks = [{"code": i["code"], "state": "pass"} for i in reviewkit.HUMAN_ITEMS["video"]]
    assert c.post(url + "-checklist", json={"items": checks}).json()["can_approve"]
    response = c.post(url + "-sign", json={
        "base_version": services.artifact_version(job), "decision": "approved", "anchor": "artifact:1",
    })
    assert response.status_code == 200, response.text
    assert not precheck.composition_precheck(pid, eid)["blocking"]
    comp = service.create(pid, eid, uid)
    video = comp["timeline"]["shots"][0]["video"]
    assert video["artifact_index"] == 1 and video["review_anchor"] == "artifact:1"
    assert video["review_id"] and video["artifact_version"] == services.artifact_version(job)
    assert video["sha256"] == hashlib.sha256(blue.read_bytes()).hexdigest()
    assert timeline.build(pid, eid, shot_jobs={sid: jid})["shots"][0]["video"] == video
    assert _rgb(_render(comp)) == _rgb(blue) != _rgb(red)
    assert "00:00:01,000" in subtitles.build_srt_text(pid, eid)
    # 新试拍不能改变历史工程包的片段、字幕和切点。
    _clip(pid, eid, sid, uid, "yellow", 2.0)
    target = tmp_path / "draft.zip"
    exporter.build_export_bundle_zip(comp["id"], target)
    with ZipFile(target) as archive:
        assert archive.read("media/S01E01_Shot001.mp4") == blue.read_bytes()
        assert b"00:00:01,000" in archive.read("subtitles/S01E01.srt")
    blue.unlink()
    with pytest.raises(service.CompositionInvalid, match="第 1 镜"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "missing.zip")


@pytest.mark.parametrize("change", ["replace", "revoke", "switch"])
def test_worker_and_export_refuse_a_changed_or_resigned_source(scene, change, tmp_path):
    pid, eid, _, uid = scene
    job, red, blue = _multivideo(scene)
    _decide(job, uid, anchor="artifact:1")
    comp = service.create(pid, eid, uid)
    if change == "replace":
        before = blue.stat()
        # 模拟同路径、同大小、同 mtime 改写，替换文件仍可正常解码。
        blue.write_bytes(red.read_bytes().ljust(before.st_size, b"\0"))
        os.utime(blue, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert blue.stat().st_size == before.st_size and _rgb(blue) == _rgb(red)
        assert precheck.composition_precheck(pid, eid)["blocking"]
    else:
        _decide(job, uid, "returned", "artifact:1")
        if change == "switch":
            _decide(job, uid, anchor="artifact:0")
            assert timeline.build(pid, eid)["shots"][0]["video"]["artifact_index"] == 0
    assert worker.run_once("binding") == comp["job_id"]
    view = service.view(comp["id"])
    assert view["status"] == "failed" and "第 1 镜" in view["error_message"]
    assert not view["output_path"]
    with pytest.raises(service.CompositionInvalid, match="第 1 镜"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "draft.zip")


@pytest.mark.parametrize("decision", ["returned", "rejected"])
def test_animatic_precheck_and_worker_exclude_declined_jobs(scene, as_role, decision, tmp_path):
    pid, eid, sid, uid = scene
    c = as_role("editor")
    slot = f"shots/{sid}/first.png"
    green = _write_test_png(FILES_DIR / slot, "green")
    shots.set_frame_image(sid, first_frame_image=slot)
    red = _write_test_png(tmp_path / "red.png", "red")
    image = _upload(c, sid, red.read_bytes(), name="red.png", revision=shots.get(sid)["revision"])
    job = jobs.get(image.json()["job_id"])
    url = f"/api/projects/{pid}/composition-precheck?episode_id={eid}"
    assert c.get(url).json()["blocking"]
    assert c.get(url + "&mode=unsupported").status_code == 422
    draft = timeline.build(pid, eid, mode="animatic")["shots"][0]["video"]
    assert draft["review"] == "missing" and "没有审核签字" in draft["review_note"]
    _decide(job, uid, decision)
    _decide(_clip(*scene, "red"), uid, decision)
    check = c.get(url + "&mode=animatic").json()
    assert check["mode"] == "animatic" and not check["blocking"]
    assert any(row["code"] == "timeline.preview" and "首帧" in row["text"] for row in check["items"])
    comp = service.create(pid, eid, uid, params={"mode": "animatic"})
    ref = comp["timeline"]["shots"][0]["video"]
    assert ref["path"] == slot and ref["job_id"] is None
    assert ref["sha256"] == hashlib.sha256(green.read_bytes()).hexdigest()
    assert _rgb(_render(comp))[1] > 100
    green.write_bytes(red.read_bytes())
    with pytest.raises(service.CompositionInvalid, match="第 1 镜"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "changed.zip")
    green.unlink()
    assert c.get(url + "&mode=animatic").json()["blocking"]


def test_legacy_snapshot_remains_readable_without_retrospective_approval(scene, tmp_path):
    pid, eid, _, uid = scene
    _approve(_clip(*scene, "red"), pid, uid)
    comp = service.create(pid, eid, uid)
    old = {**comp["timeline"], "schema": 1}
    old["shots"][0]["video"].pop("sha256")
    with get_conn() as conn:
        conn.execute("UPDATE composition SET timeline_json=? WHERE id=?", (json.dumps(old), comp["id"]))
    assert service.view(comp["id"])["timeline"]["schema"] == 1
    with pytest.raises(validators.MediaInvalid, match="旧版时间线"):
        validators.verify_inputs(old)
    with pytest.raises(service.CompositionInvalid, match="旧版时间线"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "legacy.zip")


def test_worker_checks_again_if_the_reviewer_returns_a_shot_while_rendering(scene, monkeypatch):
    pid, eid, _, uid = scene
    job = _clip(*scene, "blue")
    _approve(job, pid, uid)
    comp = service.create(pid, eid, uid)
    verify = validators.verify_output

    def change_verdict(path, expected):
        info = verify(path, expected)
        _decide(job, uid, "returned")
        return info

    monkeypatch.setattr(validators, "verify_output", change_verdict)
    assert worker.run_once("binding") == comp["job_id"]
    view = service.view(comp["id"])
    assert view["status"] == "failed" and "签字" in view["error_message"]
    assert not view["output_path"]


def test_zip_checks_the_bytes_written_after_preflight(scene, monkeypatch, tmp_path):
    pid, eid, _, uid = scene
    job, red, _ = _multivideo(scene)
    _decide(job, uid, anchor="artifact:1")
    comp = service.create(pid, eid, uid)
    write = exporter.write_media

    def swap_after_check(zf, src, name, digest):
        src.write_bytes(red.read_bytes())
        write(zf, src, name, digest)

    monkeypatch.setattr(exporter, "write_media", swap_after_check)
    with pytest.raises(service.CompositionInvalid, match="内容已变更"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "swapped.zip")


def test_foley_package_requires_whole_approval_and_original_render(scene, as_role, tmp_path):
    pid, eid, _, uid = scene
    job, _, _ = _multivideo(scene)
    _decide(job, uid, anchor="artifact:1")
    recipe = _coast()
    recipe["duration"] = 1
    revision = _put(as_role("editor"), f"/api/projects/{pid}/foley", recipe).json()["revision"]
    comp = service.create(pid, eid, uid, params={"foley_revision": revision})
    output = _render(comp)
    composition_job = jobs.get(comp["job_id"])
    _decide(composition_job, uid, anchor="artifact:0")
    package = tmp_path / "foley.zip"
    with pytest.raises(service.CompositionInvalid, match="整条"):
        exporter.build_export_bundle_zip(comp["id"], package)
    _approve(composition_job, pid, uid)
    exporter.build_export_bundle_zip(comp["id"], package)
    with ZipFile(package) as archive:
        assert archive.read("S01E01.mp4") == output.read_bytes()
    raw = output.read_bytes()
    output.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    _approve(composition_job, pid, uid)
    with pytest.raises(service.CompositionInvalid, match="已变更"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "substituted.zip")


def test_animatic_finds_signed_still_beyond_the_first_page_and_skips_changed_uploads(
    scene, as_role, tmp_path, monkeypatch,
):
    from repositories.jobs_parts import crud

    pid, eid, sid, uid = scene
    c = as_role("editor")
    paths = [_write_test_png(tmp_path / f"{color}.png", color) for color in ("blue", "red")]
    old, new = [
        jobs.get(_upload(c, sid, path.read_bytes(), name=path.name, key=path.stem).json()["job_id"])
        for path in paths
    ]
    _approve(old, pid, uid)
    monkeypatch.setattr(crud, "clamp_limit", lambda n: 1)
    selected = timeline.build(pid, eid, mode="animatic")["shots"][0]["video"]
    assert selected["job_id"] == old["id"] and selected["review_anchor"] == "artifact"
    _decide(old, uid, "returned")
    new_path = jobfiles.artifact_at(new["result_paths_json"], 0)
    new_path.write_bytes(paths[0].read_bytes())
    with pytest.raises(timeline.CompositionInvalid):
        timeline.build(pid, eid, mode="animatic")


def test_recover_metadata_checks_worker_digest_even_when_original_record_was_not_written(scene):
    pid, eid, _, uid = scene
    _approve(_clip(*scene, "red"), pid, uid)
    comp = service.create(pid, eid, uid)
    output = _render(comp)
    record = compositions.get(comp["id"])
    proof = json.loads(jobs.get(comp["job_id"])["resources_json"])["artifact_sha256"]
    assert proof == [record["sha256"]]
    with get_conn() as conn:
        conn.execute("UPDATE composition SET output_path='', sha256='', bytes=0 WHERE id=?", (comp["id"],))
    original = output.read_bytes()
    output.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    assert not service.view(comp["id"])["output_path"]
    output.write_bytes(original)
    assert service.view(comp["id"])["sha256"] == proof[0]


def test_registered_voice_is_frozen_and_checked_by_worker_and_export(scene, tmp_path):
    from repositories.audio import clips
    from test_m3_features import _write_test_wav

    pid, eid, sid, uid = scene
    job = _clip(*scene, "green")
    _approve(job, pid, uid)
    _, outputs = jobfiles.ensure_dirs(job["id"])
    voice = _write_test_wav(outputs / "voice.wav", freq=440)
    clip = clips.create(project_id=pid, episode_id=eid, shot_id=sid,
                        kind="dialogue", speaker="岑听澜", text="等一下。", created_by=uid)
    clips.finish(clip["id"], status="ready", path=jobfiles.relative(voice), duration_ms=1000)
    comp = service.create(pid, eid, uid)
    assert comp["audio"][0]["sha256"] == hashlib.sha256(voice.read_bytes()).hexdigest()
    _write_test_wav(voice, freq=660)
    assert worker.run_once("binding") == comp["job_id"]
    view = service.view(comp["id"])
    assert view["status"] == "failed" and "音频素材" in view["error_message"]
    with pytest.raises(service.CompositionInvalid, match="音频素材"):
        exporter.build_export_bundle_zip(comp["id"], tmp_path / "changed-voice.zip")
