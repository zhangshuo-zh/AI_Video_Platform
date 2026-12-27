"""真实 FFmpeg 返工。逐帧比对、音轨、来源绑定、权限、签字、幂等和并发修改。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import subprocess
from threading import Barrier
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

import jobfiles
import services
from config import FILES_DIR, FFMPEG_BIN, FFPROBE_BIN, JOBS_DIR
from db import in_transaction
from repositories.content import shots
from repositories.jobs import jobs
from repositories.users import users
from services import segment_media, segment_rework
import worker
from services.production_pkg import segment_tasks
from test_shot_media import _upload, has_media
from test_shot_workbench import _sign
from test_shots import _episode, _shot

pytestmark = has_media


def _ffmpeg(*args):
    return subprocess.run([FFMPEG_BIN, "-v", "error", *args], check=True, stdout=subprocess.PIPE).stdout


def _clip(path, frames, rate="16", audio=False, pattern="color=c=green:s=96x72"):
    inputs = ["-f", "lavfi", "-i", f"{pattern}:r={rate}"]
    if audio:
        inputs += ["-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac"]
    _ffmpeg(*inputs, "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))
    return path


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("segment")
    return (_clip(folder / "source.mp4", 16, audio=True, pattern="testsrc2=s=160x90"),
            _clip(folder / "patch.mp4", 4))


@pytest.fixture
def scene(as_role, fresh_project, media, clean_queue):
    return _scene(as_role, fresh_project, *media)


def _scene(as_role, fresh_project, src, replacement):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid, duration=1)["id"]
    jid = _upload(c, sid, src.read_bytes()).json()["job_id"]
    target = {"job_id": jid, "artifact_index": 0, "expected_artifact_version": services.artifact_version(jobs.get(jid)),
              "expected_revision": 1}
    body = dict(target, start_frame=3, end_frame=7, source_sha256=hashlib.sha256(src.read_bytes()).hexdigest())
    url = f"/api/shots/{sid}/segment-rework"
    return SimpleNamespace(c=c, pid=pid, eid=eid, sid=sid, jid=jid, target=target, body=body, url=url,
                           src=src, patch=replacement.read_bytes())


def _replace(scene, data=None, key="one", **options):
    return scene.c.post(scene.url + "/replace", data=dict(scene.body, request_key=key, **options),
                        files={"file": ("短片.mp4", scene.patch if data is None else data, "video/mp4")})


def _execute(scene, response, status="succeeded"):
    assert response.status_code == 202, response.text
    jid = response.json()["job_id"]
    assert jobs.get(jid)["status"] == "queued"
    assert worker.run_once("splice-worker") == jid
    record = jobs.get(jid)
    assert record["status"] == status, record["error_message"]
    task = next(item for item in scene.c.get(scene.url + "/tasks").json()["items"] if item["job_id"] == jid)
    assert task["status"] == status
    if status != "succeeded":
        assert not json.loads(record["result_paths_json"])
    return task


def _pixels(path, i):
    return _ffmpeg("-i", str(path), "-vf", f"select='eq(n,{i})'", "-frames:v", "1",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-")


def test_describe_exact_anchors_and_generation_binding(scene, as_role, people):
    s = scene
    meta = s.c.get(s.url, params=s.target)
    assert meta.status_code == 200, meta.text
    assert meta.json() == {"shot_id": s.sid, "job_id": s.jid, "artifact_index": 0, "width": 160,
                           "height": 90, "fps": 16, "fps_num": 16, "fps_den": 1, "duration_ms": 1000,
                           "frame_count": 16, "has_audio": True, "source_sha256": s.body["source_sha256"],
                           "replacement_jobs": []}
    response = s.c.post(s.url + "/anchors", json=s.body)
    assert response.status_code == 200, response.text
    anchors = response.json()
    assert s.c.post(s.url + "/anchors", json=s.body).json() == anchors
    first, last = anchors["first_frame_image"], anchors["last_frame_image"]
    for kind, path, frame in (("first", first, 3), ("last", last, 6)):
        assert path.startswith(f"shots/{s.pid}/")
        assert _pixels(FILES_DIR / path, 0) == _pixels(s.src, frame)
        assert s.c.get(anchors[kind + "_frame_url"]).status_code == 200
        assert as_role("outsider").get(anchors[kind + "_frame_url"]).status_code == 404
    marker = dict(s.body, shot_id=s.sid)
    validate = segment_rework.validate_segment_source
    actor = users.get_by_id(people["editor"]["id"])
    version, info = validate(marker, actor, first, last)
    assert version == services.shot_source_version(shots.get(s.sid))
    assert info["fps_num"] == 16 and info["fps_den"] == 1
    assert validate(marker, actor, first) == (version, info)
    for changes, head, tail in (({}, last, first), ({"end_frame": 8}, first, last), ({}, "", last)):
        with pytest.raises(HTTPException):
            validate({**marker, **changes}, actor, head, tail)
    (FILES_DIR / last).write_bytes((FILES_DIR / first).read_bytes())
    with pytest.raises(HTTPException):
        validate(marker, actor, first, last)
    one = s.c.post(s.url + "/anchors", json=dict(s.body, end_frame=4)).json()
    assert one["first_frame_image"] == one["last_frame_image"]
    assert shots.get(s.sid)["revision"] == 1 and not shots.get(s.sid)["first_frame_image"]
    assert set(jobs.ids_for_project(s.pid)) == {s.jid}


def _yuv(path):
    pixels = _ffmpeg("-i", str(path), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-")
    size = 160 * 90 * 3 // 2
    return [pixels[i:i + size] for i in range(0, len(pixels), size)]


def test_replace_preserves_every_outside_frame_audio_and_signatures(scene, monkeypatch):
    s = scene
    _sign(s.pid, s.jid, s.c)
    response = _replace(s)
    assert _replace(s).json() == dict(response.json(), reused=True)
    result = {**_execute(s, response), "reused": response.json()["reused"]}
    new = jobs.get(result["job_id"])
    assert new["shot_id"] == s.sid and new["rework_of_job_id"] == s.jid
    assert new["status"] == "succeeded" and not result["reused"]
    assert new["source_version"] == jobs.get(s.jid)["source_version"]
    assert new["billable_status"] == "not_billable" and not new["cost_micros"]
    saved = jobfiles.artifact_at(new["result_paths_json"], 0)
    original, replaced = _yuv(s.src), _yuv(saved)
    assert len(original) == len(replaced) == 16
    assert [i for i in range(16) if original[i] != replaced[i]] == [3, 4, 5, 6]
    audio = ["-map", "0:a:0", "-c:a", "copy", "-f", "framehash", "-"]
    assert _ffmpeg("-i", str(s.src), *audio) == _ffmpeg("-i", str(saved), *audio)
    segment = result["segment"]
    assert segment == json.loads(new["params_json"])["segment"]
    assert segment["changed_frames"] == 4 and segment["retained_frames"] == 12
    assert segment["processing_ms"] == new["elapsed_ms"] > 0
    assert segment["replacement_sha256"] == hashlib.sha256(s.patch).hexdigest()
    assert s.c.get(f"/api/jobs/{new['id']}/review").json()["signatures"] == []
    assert s.c.get(f"/api/jobs/{s.jid}/review").json()["signatures"][0]["decision"] == "approved"
    assert s.c.get(f"/api/shots/{s.sid}/workbench").json()["videos"]["formal_job_id"] == s.jid
    assert jobfiles.artifact_at(jobs.get(s.jid)["result_paths_json"], 0).read_bytes() == s.src.read_bytes()
    monkeypatch.setattr(segment_media, "replace", lambda *a: pytest.fail("重放不应再次编码"))
    assert _replace(s).json() == dict(result, reused=True)
    assert _replace(s, b"different").status_code == 409
    assert _replace(s, start_frame=4).status_code == 409
    saved.write_bytes(bytes(saved.stat().st_size))
    assert _replace(s).status_code == 409
    assert len(jobs.ids_for_project(s.pid)) == 2


def test_invalid_scope_version_or_range_never_writes(scene, as_role):
    s = scene
    for role, status in (("viewer", 403), ("outsider", 404)):
        c = as_role(role)
        assert c.get(s.url, params=s.target).status_code == status
        assert c.post(s.url + "/anchors", json=s.body).status_code == status
        assert c.post(s.url + "/replace", data=dict(s.body, request_key="a"),
                      files={"file": ("test.mp4", s.patch)}).status_code == status
    for options in ({"expected_revision": 99}, {"expected_artifact_version": "0" * 16},
                    {"source_sha256": "0" * 64}, {"artifact_index": 2}):
        assert s.c.post(s.url + "/anchors", json={**s.body, **options}).status_code == 409
        assert _replace(s, **options).status_code == 409
    for bad in ({"start_frame": -1}, {"start_frame": True}, {"end_frame": 3}, {"end_frame": 17}):
        assert s.c.post(s.url + "/anchors", json={**s.body, **bad}).status_code == 422
    assert _replace(s, b"bogus").status_code == 422
    assert _replace(s, fit="stretch").status_code == 422
    assert _replace(s, replacement_job_id=s.jid).status_code == 422
    assert s.c.post(s.url + "/replace", data=dict(s.body, request_key="x")).status_code == 422
    assert _replace(s, s.src.read_bytes(), start_frame=0, end_frame=16).status_code == 422
    path = jobfiles.artifact_at(jobs.get(s.jid)["result_paths_json"], 0)
    path.write_bytes(bytes(path.stat().st_size))
    assert _replace(s).status_code == 409
    assert set(jobs.ids_for_project(s.pid)) == {s.jid}
    assert not list(JOBS_DIR.glob(".segment-*"))


def test_only_explicit_bounded_tail_trim_and_no_speed_change(scene, tmp_path):
    s = scene
    assert "帧" in _execute(s, _replace(s, end_frame=6), "failed")["error"]
    _execute(s, _replace(s, end_frame=8, key="short", fit="trim_tail"), "failed")
    _execute(s, _replace(s, _clip(tmp_path / "long.mp4", 9).read_bytes(), key="long", fit="trim_tail"), "failed")
    _execute(s, _replace(s, _clip(tmp_path / "rate.mp4", 4, "17").read_bytes(), key="rate"), "failed")
    cropped = _execute(s, _replace(s, end_frame=6, fit="trim_tail", key="trim"))
    assert cropped["segment"]["trimmed_frames"] == 1
    assert cropped["segment"]["changed_frames"] == 3


def test_commit_rechecks_after_media_processing(scene, monkeypatch):
    original = segment_media.replace

    def racing(*args):
        assert not in_transaction()
        result = original(*args)
        shots.update(scene.sid, "另一个人改了镜头", "", 1, [])
        return result

    monkeypatch.setattr(segment_media, "replace", racing)
    task = _execute(scene, _replace(scene), "failed")
    assert "镜头已更新" in task["error"]
    assert not (jobfiles.job_dir(task["job_id"]) / "outputs/segment.mp4").exists()
    assert not list(JOBS_DIR.glob(".segment-*"))


def test_only_matching_generated_clips_are_offered_and_accepted(scene, clean_queue):
    s = scene

    def create(marker):
        row = jobs.create({"project_id": s.pid, "episode_id": s.eid, "capability": "video", "kind": "video_local",
                           "execution_mode": "local", "provider_code": "mock", "model_code": "mock-1",
                           "source_version": jobs.get(s.jid)["source_version"],
                           "segment_source_json": json.dumps(marker) if marker else None})
        jid = row["id"]
        assert jobs.claim_next("segment-test", 60)["id"] == jid
        _, outputs = jobfiles.ensure_dirs(jid)
        path = outputs / "clip.mp4"
        path.write_bytes(s.patch)
        jobs.succeed(jid, "segment-test", "", [jobfiles.relative(path)], 1)
        return {"replacement_job_id": jid, "replacement_artifact_index": 0,
                "replacement_artifact_version": services.artifact_version(jobs.get(jid))}

    marker = dict(s.body, shot_id=s.sid)
    # 就算四帧短片曾被误作为整镜导入，仍不能使用这个整镜作业绕过来源校验。
    bound = _upload(s.c, s.sid, s.patch, key="bound").json()["job_id"]
    whole = dict(s.body, request_key="x", replacement_job_id=bound, replacement_artifact_index=0,
                 replacement_artifact_version=services.artifact_version(jobs.get(bound)))
    assert s.c.post(s.url + "/replace", data=whole).status_code == 409
    for bad in (None, dict(marker, shot_id=s.sid + 1), dict(marker, source_sha256="0" * 64)):
        wrong = create(bad)
        assert s.c.post(s.url + "/replace", data=dict(s.body, request_key="x", **wrong)).status_code == 409
    valid = create(marker)
    assert s.c.get(s.url, params=s.target).json()["replacement_jobs"] == [
        {"job_id": valid["replacement_job_id"], "artifact_index": 0,
         "artifact_version": valid["replacement_artifact_version"], "start_frame": 3, "end_frame": 7}]
    data = dict(s.body, request_key="chosen", **valid)
    assert s.c.post(s.url + "/replace", data=dict(data, end_frame=8)).status_code == 409
    assert s.c.post(s.url + "/replace", data=dict(data, replacement_artifact_version="0" * 16)).status_code == 409
    result = s.c.post(s.url + "/replace", data=data)
    _execute(s, result)
    assert result.json()["segment"]["replacement_job_id"] == valid["replacement_job_id"]

    # 页面打开后补拍片段被退回，旧表单也不能接入该片段。
    veto = s.c.post(f"/api/jobs/{valid['replacement_job_id']}/review-sign",
                    json={"anchor": "artifact", "decision": "returned"})
    assert veto.status_code == 200
    assert s.c.get(s.url, params=s.target).json()["replacement_jobs"] == []
    assert s.c.post(s.url + "/replace", data=dict(data, request_key="later")).status_code == 409


def test_concurrent_identical_requests_publish_once(scene, monkeypatch, as_role):
    ready = Barrier(2, timeout=12)
    original = segment_rework.save_upload

    def racing(*args):
        ready.wait()
        return original(*args)

    monkeypatch.setattr(segment_rework, "save_upload", racing)
    clients = [SimpleNamespace(**{**vars(scene), "c": as_role("editor")}) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(_replace, clients))
    assert all(r.status_code == 202 for r in responses), [r.text for r in responses]
    results = [r.json() for r in responses]
    assert {r["reused"] for r in results} == {True, False}
    assert results[0]["job_id"] == results[1]["job_id"]
    assert results[0]["segment"] == results[1]["segment"]
    assert len(jobs.ids_for_project(scene.pid)) == 2
    _execute(scene, responses[0])
    assert worker.run_once("no-duplicate") is None


def test_rollback_and_resource_release(scene, monkeypatch):
    original = segment_rework.transaction
    published = []

    @contextmanager
    def fail_commit():
        with original():
            yield
            row = jobs.by_key(f"segment:{jobs.get(scene.jid)['created_by']}:{scene.sid}:one")
            published.append(segment_tasks.input_path(row["id"]))
            assert published[0].is_file()
            raise HTTPException(409, "模拟晚到的事务冲突")

    monkeypatch.setattr(segment_rework, "transaction", fail_commit)
    assert _replace(scene).status_code == 409
    assert not published[0].exists()
    assert not list(JOBS_DIR.glob(".segment-*"))
    assert set(jobs.ids_for_project(scene.pid)) == {scene.jid}


def test_splice_lost_lease_retry_and_resource_slot(scene):
    response = _replace(scene)
    jid = response.json()["job_id"]
    assert not jobs.claim_next("disabled", 60, limits={"global": 3, "per": {"compose": 0}})
    old = jobs.claim_next("lost", -1)
    assert old["id"] == jid
    assert jobs.recover_stale()["failed"] == 1
    assert segment_tasks.input_path(jid).is_file()
    retry = scene.c.post(f"/api/jobs/{jid}/retry", json={})
    assert retry.status_code == 202, retry.text
    assert scene.c.post(f"/api/jobs/{jid}/retry", json={}).json()["id"] == retry.json()["id"]
    assert worker.run_once("resumed") == retry.json()["id"]
    new = jobs.get(retry.json()["id"])
    assert new["status"] == "succeeded", new["error_message"]
    assert new["rework_of_job_id"] == scene.jid
    assert not segment_tasks.input_path(jid).exists()
    assert len(scene.c.get(scene.url + "/tasks").json()["items"]) == 1
    replay = _replace(scene).json()
    assert replay["job_id"] == new["id"] and replay["reused"] and replay["status"] == "succeeded"
    assert worker.run_once("empty") is None


def test_splice_tampered_input_and_cancel(scene, monkeypatch):
    response = _replace(scene)
    segment_tasks.input_path(response.json()["job_id"]).write_bytes(b"other")
    assert "暂存片段" in _execute(scene, response, "failed")["error"]
    second = _replace(scene, key="other")
    original = segment_media.replace

    def cancel(*args):
        result = original(*args)
        assert scene.c.post(f"/api/jobs/{second.json()['job_id']}/cancel").is_success
        return result

    monkeypatch.setattr(segment_media, "replace", cancel)
    _execute(scene, second, "cancelled")
    assert jobs.get(scene.jid)["status"] == "succeeded"


def test_anchor_rollback_keeps_old_files(scene, monkeypatch):
    first = scene.c.post(scene.url + "/anchors", json=scene.body).json()
    directory = FILES_DIR / "shots" / str(scene.pid)
    existing = {directory / name.split("/")[-1] for name in (first["first_frame_image"], first["last_frame_image"])}
    original = segment_rework.publish_frame

    def fail_after_link(*args, **kwargs):
        original(*args, **kwargs)
        raise HTTPException(409, "模拟发布冲突")

    monkeypatch.setattr(segment_rework, "publish_frame", fail_after_link)
    for end in (7, 8):
        assert scene.c.post(scene.url + "/anchors", json=dict(scene.body, end_frame=end)).status_code == 409
    assert set(directory.iterdir()) == existing


@pytest.mark.parametrize("start,end", [(0, 1), (23, 24), (0, 24)])
def test_fractional_fps_no_audio_and_boundary_cuts(start, end, tmp_path):
    src = _clip(tmp_path / "src.mp4", 24, "24000/1001", pattern="testsrc2=s=160x90")
    patch = _clip(tmp_path / "clip.mp4", end - start, "24000/1001")
    out = tmp_path / "out.mp4"
    info, result = segment_media.replace(src, patch, out, start, end, "strict")
    assert info == segment_media.inspect(out) and str(info.fps) == "24000/1001" and not info.has_audio
    assert result["changed_frames"] == end - start


def test_65_frame_master_and_25_frame_patch_keep_color_and_intra_frames(tmp_path):
    # 复现真片的帧区间与 4n+1 补拍长度。普通 CRF=0 存在帧间预测，部分片源会出现亮度偏差。
    src = tmp_path / "src.mp4"
    patch = tmp_path / "patch.mp4"
    # 色彩空间一致时插入区无需转换，可直接逐像素比较；异色彩空间须在归一化后再核对。
    color = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    for path, frames in ((src, 65), (patch, 25)):
        _ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=160x90:r=16,{color}",
                "-frames:v", str(frames), "-c:v", "libx264", str(path))
    out = tmp_path / "out.mp4"
    info, result = segment_media.replace(src, patch, out, 41, 65, "trim_tail")
    assert info.frames == 65 and result["trimmed_frames"] == 1
    assert _yuv(out) == _yuv(src)[:41] + _yuv(patch)[:24]
    data = subprocess.check_output([FFPROBE_BIN, "-v", "error", "-select_streams", "v:0",
                                    "-show_entries", "frame=pict_type:stream=color_space,color_transfer,color_primaries",
                                    "-of", "json", str(out)])
    report = json.loads(data)
    assert [frame["pict_type"] for frame in report["frames"]] == ["I"] * 65
    assert all(report["streams"][0][key] == "bt709" for key in ("color_space", "color_transfer", "color_primaries"))


def test_variable_frame_timing_rejected(tmp_path):
    src = tmp_path / "variable.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=16:d=1",
            "-vf", "setpts='if(gte(N,8),N+1,N)'", "-fps_mode", "passthrough", "-c:v", "libx264", str(src))
    with pytest.raises(HTTPException) as fail:
        segment_media.inspect(src)
    assert fail.value.status_code == 422


def _audio_packets(path):
    return json.loads(subprocess.check_output([
        FFPROBE_BIN, "-v", "error", "-select_streams", "a", "-show_data_hash", "sha256",
        "-show_entries", "stream=index,codec_name,time_base,sample_rate,extradata_hash,duration_ts:"
        "packet=stream_index,pts,dts,duration,size,flags,data_hash:packet_side_data",
        "-of", "json", str(path)], timeout=8))


@pytest.mark.parametrize("legacy_track", [0, 1])
def test_splice_mixed_aac_packet_tails(as_role, fresh_project, clean_queue, media, tmp_path, legacy_track):
    """让同一文件同时携带旧短末包和新版完整末包，逐轨验证，禁止对全部 AAC 去填充。"""
    src = tmp_path / "两轨.mp4"
    # 9.1 能直接构造两种表述。旧版原生写短末包，仍跑同一套逐包比对。
    side_data = b"side_data" in _ffmpeg("-bsfs").split()
    legacy = [f"-bsf:a:{legacy_track}",
              r"side_data=remove=skip_samples,setts=duration=if(eq(NEXT_PTS\,NOPTS)\,768\,DURATION)"] if side_data else []
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=16:d=2",
            "-f", "lavfi", "-i", "sine=frequency=531:r=48000:d=2",
            "-map", "0:v", "-map", "1:a", "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-aac_coder", "twoloop", *legacy, str(src))
    before = _audio_packets(src)
    assert len(before["streams"]) == 2
    for i, stream in enumerate(before["streams"]):
        packets = [p for p in before["packets"] if p["stream_index"] == stream["index"]]
        assert len(packets) == 95 and packets[0]["pts"] == -1024
        assert packets[-1]["pts"] == 95232 and stream["duration_ts"] == 96000
        if side_data:
            assert packets[-1]["duration"] == (768 if i == legacy_track else 1024)
            assert packets[-1]["side_data_list"][0]["discard_padding"] == 256
    s = _scene(as_role, fresh_project, src, media[1])
    task = _execute(s, _replace(s))
    saved = jobfiles.artifact_at(jobs.get(task["job_id"])["result_paths_json"], 0)
    assert _audio_packets(saved) == before
    assert [i for i, (x, y) in enumerate(zip(_yuv(src), _yuv(saved), strict=True)) if x != y] == [3, 4, 5, 6]


@pytest.mark.parametrize("damage", ["duration", "content"])
def test_splice_rejects_damaged_audio_before_publish(scene, monkeypatch, damage):
    encode = segment_media._encode

    def corrupt(source, clip, target, *args):
        expected = encode(source, clip, target, *args)
        # 已合成的真实 H.264 保持不变。只换掉声音，或删掉后半段音频包。
        broken = target.with_name("damaged.mp4")
        audio = (["-t", "0.5", "-i", str(target), "-map", "0:v", "-map", "1:a", "-c:a", "copy"]
                 if damage == "duration" else
                 ["-f", "lavfi", "-i", "sine=frequency=990:d=1", "-map", "0:v", "-map", "1:a",
                  "-c:a", "aac", "-aac_coder", "twoloop"])
        _ffmpeg("-i", str(target), *audio, "-c:v", "copy", str(broken))
        assert _yuv(broken) == _yuv(target)
        assert _audio_packets(broken) != _audio_packets(target)
        broken.replace(target)
        return expected

    monkeypatch.setattr(segment_media, "_encode", corrupt)
    result = _execute(scene, _replace(scene), "failed")
    assert "逐帧或原音轨校验失败" in result["error"]
    assert not (jobfiles.job_dir(result["job_id"]) / "outputs/segment.mp4").exists()
    assert jobs.get(scene.jid)["status"] == "succeeded"
