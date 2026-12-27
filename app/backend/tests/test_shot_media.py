"""镜头原件经过完整解码后送审。真实媒体、权限、并发、事务、旧签字与来源。"""
import hashlib
import io
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi import HTTPException, UploadFile

import jobfiles
import media_upload
import reviewkit
import services
from config import FFMPEG_BIN, JOBS_DIR
from db import in_transaction
from repositories.content import shots
from repositories.jobs import jobs
from services.jobs_pkg import media_import
from services.jobs_pkg.local_results import register_local_result
from test_m3_features import _has_ffmpeg, _write_test_png
from test_shots import _episode, _shot

has_media = pytest.mark.skipif(not _has_ffmpeg(), reason="本机没有 ffmpeg")


def _upload(client, sid, payload, name="shot.mp4", key="one", revision=1):
    return client.post(f"/api/shots/{sid}/media",
                       data={"expected_revision": revision, "request_key": key},
                       files={"file": (name, payload, "application/octet-stream")})


@has_media
@pytest.mark.parametrize("kind", ["image", "video"])
def test_import_and_review(as_role, fresh_project, tmp_path, kind):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid, duration=1)["id"]
    if kind == "image":
        path = _write_test_png(tmp_path / "原画.png")
    else:
        path = tmp_path / "原片.mp4"
        subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i",
                        "color=c=orange:s=320x180:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(path)], check=True)
    raw = path.read_bytes()
    name = "../" + path.name
    assert _upload(as_role("outsider"), sid, raw).status_code == 404
    assert _upload(as_role("viewer"), sid, raw).status_code == 403
    assert _upload(c, sid, raw, name, revision=99).status_code == 409
    saved = _upload(c, sid, raw, name)
    assert saved.status_code == 201, saved.text
    assert _upload(c, sid, raw, name).json() == saved.json()
    assert _upload(c, sid, raw, "other.mp4").status_code == 409
    assert len(jobs.ids_for_project(pid)) == 1
    jid = saved.json()["job_id"]
    job = jobs.get(jid)
    assert (job["project_id"], job["episode_id"], job["shot_id"], job["capability"]) == (pid, eid, sid, kind)
    assert job["status"] == "succeeded" and job["provider_code"] == "local-import" and not job["worker_id"]
    assert job["source_version"] == services.shot_source_version(shots.get(sid))
    assert job["billable_status"] == "not_billable" and not job["cost_micros"]
    params = json.loads(job["params_json"])
    assert params["filename"] == path.name and params["sha256"] == hashlib.sha256(raw).hexdigest()
    assert params["width"] == 320 and params["height"] == 180
    assert jobfiles.artifact_at(job["result_paths_json"], 0).read_bytes() == raw
    detail = f"/api/jobs/{jid}/review"
    assert c.get(detail).json()["signatures"] == []
    workbench = f"/api/shots/{sid}/workbench"
    section = "videos" if kind == "video" else "keyframes"
    assert c.get(workbench).json()[section]["formal_job_id"] is None
    checks = [{"code": item["code"], "state": "pass"} for item in reviewkit.HUMAN_ITEMS[kind]]
    assert c.post(detail + "-checklist", json={"items": checks}).json()["can_approve"]
    response = c.post(detail + "-sign", json={"base_version": services.artifact_version(job),
                                                "decision": "approved", "anchor": "artifact"})
    assert response.status_code == 200, response.text
    second = _upload(c, sid, raw, name, key="two").json()["job_id"]
    assert second != jid and not c.get(f"/api/jobs/{second}/review").json()["signatures"]
    assert c.get(workbench).json()[section]["formal_job_id"] == jid
    assert c.get(detail).json()["signatures"][0]["decision"] == "approved"
    assert c.patch(f"/api/shots/{sid}", json={"expected_revision": 1, "summary": "换剧情"}).status_code == 200
    assert services.job_source_stale(job)


@has_media
def test_bad_media_and_size_do_not_register(as_role, fresh_project, tmp_path, monkeypatch):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid)["id"]
    png = _write_test_png(tmp_path / "valid.png").read_bytes()
    for data in (b"invalid", png[:43], b"\0\0\0\20ftypisomBAD"):
        assert _upload(c, sid, data).status_code == 422
    short = tmp_path / "short.mp4"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:d=0.04",
                    "-c:v", "libx264", str(short)], check=True)
    assert _upload(c, sid, short.read_bytes()).status_code == 422
    monkeypatch.setattr(media_import.imagetypes, "MAX_IMAGE_BYTES", len(png) - 1)
    assert _upload(c, sid, png).status_code == 413
    assert not jobs.ids_for_project(pid)
    assert not list(JOBS_DIR.glob(".shot-media-*"))


def test_stream_limit_ignores_false_size(tmp_path):
    upload = UploadFile(io.BytesIO(b"abcdefgh"), size=3)
    with pytest.raises(HTTPException) as fail:
        media_upload.save_upload(upload, tmp_path / "large", 4, "超限")
    assert fail.value.status_code == 413


def test_decode_wait_and_thread_budget(monkeypatch, tmp_path):
    path = tmp_path / "original.mp4"
    info = {"duration_ms": 1000, "video_codec": "h264", "has_audio": False}
    monkeypatch.setattr(media_import.validators, "inspect", lambda *a, **k: info)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    for ext, width, height, cpus, expected in [
        ("mp4", 640, 360, 8, 2), ("mp4", 1280, 720, 8, 4), ("mp4", 2160, 3840, 8, 4),
        ("mp4", 4096, 2160, 8, 2), ("mp4", 1920, 1080, 2, 2), ("png", 1920, 1080, 8, 2),
    ]:
        monkeypatch.setattr("os.cpu_count", lambda: cpus)
        info.update(width=width, height=height)
        media_import._validate(path, ext)
        command, options = calls.pop()
        assert options == {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "check": True, "timeout": 90}
        assert command == [
            FFMPEG_BIN, "-nostdin", "-v", "error", "-xerror", "-abort_on", "empty_output",
            "-protocol_whitelist", "file", "-threads", str(expected), "-f", media_import._DEMUXERS[ext],
            "-i", str(path), "-map", "0:v:0", "-f", "null", "-",
        ]


@pytest.mark.parametrize(("failure", "status", "detail"), [
    (FileNotFoundError(), 503, "未安装 FFmpeg"),
    (subprocess.TimeoutExpired(FFMPEG_BIN, 90), 422, "超时"),
])
def test_decoder_unavailable_cleans_up(as_role, fresh_project, monkeypatch, failure, status, detail):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid, duration=1)["id"]
    info = {"width": 1920, "height": 1080, "duration_ms": 1000, "video_codec": "h264", "has_audio": False}
    monkeypatch.setattr(media_import.validators, "inspect", lambda *a, **k: info)

    def fail_decode(cmd, **kwargs):
        assert "-abort_on" in cmd and kwargs["timeout"] == 90
        raise failure

    monkeypatch.setattr(subprocess, "run", fail_decode)
    response = _upload(c, sid, b"\x00\x00\x00\x18ftypisom" + bytes(20))
    assert response.status_code == status and detail in response.text
    assert not jobs.ids_for_project(pid)
    assert not list(JOBS_DIR.glob(".shot-media-*"))


@has_media
def test_batch_rejects_decodable_header_with_truncated_tail(as_role, fresh_project, tmp_path, monkeypatch):
    pid, eid = _episode(fresh_project)
    c = as_role("editor")
    sid = _shot(c, eid, duration=1)["id"]
    path = tmp_path / "truncated.mp4"
    subprocess.run([FFMPEG_BIN, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=12:d=1",
                    "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                    "-movflags", "+faststart", str(path)], check=True)
    path.write_bytes(path.read_bytes()[:path.stat().st_size * 3 // 4])
    assert media_import.validators.inspect(path, demuxer="mov")["duration_ms"] == 1000
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    response = c.post(f"/api/shots/{sid}/media", data={
        "expected_revision": 1, "expected_seq": 1, "expected_episode_id": eid, "expected_episode_seq": 1,
    }, files={"file": ("Shot001.mp4", path.read_bytes(), "video/mp4")})
    assert response.status_code == 422 and "解码失败" in response.text
    assert not jobs.ids_for_project(pid)
    assert not list(JOBS_DIR.glob(".shot-media-*"))


def test_register_cleanup_on_error_does_not_unlink_previous_import(fresh_project, as_role):
    pid = fresh_project("editor")
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=JOBS_DIR) as tmp:
        staged = Path(tmp) / "original.json"
        staged.write_bytes(b"[]")
        args = dict(project_id=pid, uid=as_role.id("editor"), capability="text", staged=staged,
                    params={"sha256": hashlib.sha256(staged.read_bytes()).hexdigest()},
                    key=f"readback:{pid}")

        with pytest.raises(RuntimeError, match="关联失败"):
            with register_local_result(**args) as failed:
                assert in_transaction()
                assert jobfiles.artifact_at(jobs.get(failed)["result_paths_json"], 0).is_file()
                raise RuntimeError("关联失败")
        assert not jobs.get(failed) and not jobfiles.job_dir(failed).exists() and staged.exists()
        with register_local_result(**args) as original:
            pass
        with pytest.raises(RuntimeError, match="重试失败"):
            with register_local_result(**args) as retry:
                assert retry == original
                raise RuntimeError("重试失败")
    assert jobfiles.artifact_at(jobs.get(original)["result_paths_json"], 0).read_bytes() == b"[]"
    assert len(jobs.ids_for_project(pid)) == 1
