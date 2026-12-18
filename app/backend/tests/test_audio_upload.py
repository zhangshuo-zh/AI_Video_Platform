"""导入本地录音后，旧作业回执和并发上传不能替换已选版本。"""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pytest
from fastapi import HTTPException

from config import FILES_DIR
from repositories.audio import clips
from repositories.jobs import jobs
from services import audio
from test_audio import _make_clip, audio_route as audio_route
from test_external_bridges import _tiny_wav


def test_uploaded_replacement_detaches_failed_job(as_role, seeded, audio_route, clean_queue):
    client = as_role("editor")
    pid = seeded["project_id"]
    cid = _make_clip(client, pid, seeded["episode_id"], seeded["shot_id"]).json()["id"]
    endpoint = f"/api/audio-clips/{cid}"
    jid = client.post(endpoint + "/submit").json()["job_id"]
    assert jobs.claim_next("upload-test", 60)["id"] == jid
    jobs.fail(jid, "upload-test", "tts_failed", "配音失败")
    delayed = clips.get(cid)
    assert audio.audio_sync(delayed)["status"] == "failed"
    result = client.post(endpoint + "/upload", files={"file": ("voice.wav", _tiny_wav(), "audio/wav")})
    assert result.status_code == 200, result.text
    row = result.json()
    assert row["status"] == "ready" and row["job_id"] is None
    assert not row["job_status"] and not row["job_error"]
    assert client.get("/files/" + row["path"]).content == _tiny_wav()
    assert audio.audio_sync(delayed)["path"] == row["path"]
    assert jobs.get(jid)["status"] == "failed"


def test_upload_reads_bounded_chunks_and_keeps_error_codes(as_role, fresh_project, monkeypatch):
    client = as_role("editor")
    pid = fresh_project()
    cid = _make_clip(client, pid, None, None, kind="music").json()["id"]
    endpoint = f"/api/audio-clips/{cid}/upload"
    monkeypatch.setattr(audio, "MAX_AUDIO_BYTES", len(_tiny_wav()))
    for data in (b"", _tiny_wav() + b"extra"):
        result = client.post(endpoint, files={"file": ("bad.wav", data, "audio/wav")})
        assert result.status_code == 422
    assert clips.get(cid)["status"] == "draft"
    assert not list((FILES_DIR / "audio" / str(pid)).glob("*"))

    class ShortReads(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 256 * 1024
            return super().read(min(size, 5))

    result = audio.audio_upload(clips.get(cid), ShortReads(_tiny_wav()))
    assert (FILES_DIR / result["path"]).read_bytes() == _tiny_wav()


def test_only_one_simultaneous_upload_wins(as_role, fresh_project):
    pid = fresh_project()
    cid = _make_clip(as_role("editor"), pid, None, None, kind="music").json()["id"]
    snapshot = clips.get(cid)
    both = Barrier(2, timeout=5)

    def put(data):
        both.wait()
        try:
            path = audio.audio_upload(snapshot, BytesIO(data))["path"]
        except HTTPException as exc:
            assert exc.status_code == 409
            return None
        return FILES_DIR / path, data

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(put, [_tiny_wav(), _tiny_wav()[:-1] + b"x"]))
    winner, = [entry for entry in results if entry]
    path, data = winner
    assert path == FILES_DIR / clips.get(cid)["path"]
    assert path.read_bytes() == data
    assert list(path.parent.iterdir()) == [path]


def test_delayed_synthesis_and_edit_cannot_replace_uploaded_audio(as_role, seeded, audio_route, clean_queue, monkeypatch):
    client = as_role("editor")
    clip = _make_clip(client, seeded["project_id"], seeded["episode_id"], seeded["shot_id"]).json()
    snapshot = clips.get(clip["id"])
    update = clips.update

    def upload_before_update(*args, **kwargs):
        audio.audio_upload(snapshot, BytesIO(_tiny_wav()))
        return update(*args, **kwargs)

    monkeypatch.setattr(clips, "update", upload_before_update)
    result = client.patch(f"/api/audio-clips/{clip['id']}", json={
        "kind": "dialogue", "speaker": "掌灯人", "text": "重录", "notes": ""})
    assert result.status_code == 409
    with pytest.raises(audio.AudioInvalid, match="素材已变化"):
        audio.audio_submit(snapshot, {"id": as_role.id("editor")})
    current = clips.get(clip["id"])
    assert current["text"] == snapshot["text"]
    assert (FILES_DIR / current["path"]).read_bytes() == _tiny_wav()
    assert jobs.claim_next("stale-audio", 60) is None
