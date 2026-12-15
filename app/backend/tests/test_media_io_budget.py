import asyncio
import hashlib
import io
import json
import wave
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile

from composition import foley_store as fs


def test_stream_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(fs, "JOBS_DIR", tmp_path)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((2, 2, 48000, 0, "NONE", ""))
        wav.writeframes(bytes(48000 * 4 * 2))
    data = buf.getvalue()

    class Bounded(io.BytesIO):
        def read(self, n=-1):
            assert 0 <= n <= 262144
            return super().read(n)

        def seek(self, *args):
            pytest.fail("不能回头重读")

    recipe = json.dumps({"duration": 2, "tracks": {k: {} for k in fs.SOURCES}, "cues": []})
    keys = [f"source-{k}" for k in fs.SOURCES] + [f"mix-{k}" for k in fs.TRACKS]

    def save(raw):
        return fs.save(1, recipe, {k: UploadFile(Bounded(raw), size=len(raw)) for k in keys})

    first = fs.revision_dir(1, save(data)["revision"])
    second = fs.revision_dir(1, save(data)["revision"])
    manifest = json.loads((second / "tracks.json").read_text())
    assert len(manifest) == 10
    for key in keys:
        assert manifest[key]["sha256"] == hashlib.sha256(data).hexdigest()
        assert (first / f"{key}.wav").samefile(second / f"{key}.wav")
    with pytest.raises(HTTPException) as exc:
        save(data[:-4])
    assert exc.value.status_code == 422
    assert fs.latest(1)["revision"] == second.name
    assert not list(first.parent.glob(".*"))


def test_export_disconnect_and_disk_full(monkeypatch):
    from threading import BoundedSemaphore
    from routers import compositions as api

    monkeypatch.setattr(api, "_export_slots", BoundedSemaphore(1))
    monkeypatch.setattr(api.compositions, "get", lambda _: {"project_id": 7})
    monkeypatch.setattr(api.access, "ensure", lambda *_: None)
    paths = []

    def build(_, path):
        paths.append(path)
        path.write_bytes(b"zip")
        return "test.zip"

    monkeypatch.setattr(api.exporter, "build_export_bundle_zip", build)
    response = api.export_composition_bundle(1)
    with pytest.raises(HTTPException) as busy:
        api.export_composition_bundle(1)
    assert busy.value.status_code == 429

    async def disconnect(message):
        raise OSError("disconnect")

    async def receive():
        await asyncio.Event().wait()

    with pytest.raises(OSError):
        asyncio.run(response({"type": "http", "method": "GET", "headers": []}, receive, disconnect))
    assert not Path(response.path).parent.exists()

    def full(_, path):
        import errno
        paths.append(path)
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(api.exporter, "build_export_bundle_zip", full)
    with pytest.raises(HTTPException) as exc:
        api.export_composition_bundle(1)
    assert exc.value.status_code == 507
    assert not paths[-1].parent.exists()
