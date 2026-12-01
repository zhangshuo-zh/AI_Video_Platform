import io
import json
import os
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from services import cloud_models


def _model(code, *methods, **fields):
    return {"name": f"models/{code}", "supportedGenerationMethods": list(methods), **fields}


@pytest.fixture
def gemini_sync(monkeypatch, tmp_path):
    monkeypatch.setattr(cloud_models, "_snapshot_path", lambda: tmp_path / "gemini.json")
    monkeypatch.setenv("GEMINI_BASE_URL", "http://127.0.0.1:8080/")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(cloud_models, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    return clock


def test_sync_filters_models_and_classifies_all_pages(gemini_sync, monkeypatch):
    endpoint = "http://127.0.0.1:8080/v1beta/models?pageSize=100"
    pages = {
        endpoint: {
            "models": [
                _model("gemini-4-hydrogen", "generateContent", displayName="Hydrogen"),
                _model("gemini-test-text", "generateContent", "countTokens", displayName="New Text"),
                _model("gemini-test-image-preview", "generateContent", displayName="New Image"),
                _model("gemini-4-argon", "generateContent"),
                _model("gemini-count-only", "countTokens"),
                *[_model(f"gemini-test-{kind}", "generateContent")
                  for kind in ("tts", "live", "transcribe", "computer-use", "embedding", "aqa")],
                _model("../invalid", "generateContent"),
                {"name": "invalid-no-prefix", "supportedGenerationMethods": ["generateContent"]},
            ],
            "nextPageToken": "next+page",
        },
        f"{endpoint}&pageToken=next%2Bpage": {
            "models": [
                _model("nano-banana-test", "generateContent"),
                _model("gemini-4-argon", "generateContent"),
                _model("gemini-test-text", "generateContent"),
            ],
        },
    }
    calls = []

    def fake_open(req, *, timeout):
        assert req.get_method() == "GET"
        assert req.get_header("X-goog-api-key") == "test-gemini-key"
        assert timeout == 10
        calls.append(req.full_url)
        return io.BytesIO(json.dumps(pages[req.full_url]).encode())

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    assert cloud_models.sync_gemini_cloud_models() == {
        "added": 3, "removed_retired": 1, "total": 4, "source": "gemini",
        "models": [
            {"code": "gemini-4-hydrogen", "label": "Hydrogen", "capability": "text"},
            {"code": "gemini-test-text", "label": "New Text", "capability": "text"},
            {"code": "gemini-test-image-preview", "label": "New Image", "capability": "image"},
            {"code": "nano-banana-test", "label": "nano-banana-test", "capability": "image"},
        ],
    }
    assert calls == list(pages)


def test_sync_respects_cache_ttl_force_and_key_rotation(gemini_sync, monkeypatch):
    used_keys = []

    def fake_open(req, *, timeout):
        used_keys.append(req.get_header("X-goog-api-key"))
        data = {"models": [_model(f"gemini-sync-{len(used_keys)}", "generateContent")]}
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    first = cloud_models.sync_gemini_cloud_models()
    gemini_sync.now = 3599
    cached = cloud_models.sync_gemini_cloud_models()
    assert cached == {**first, "source": "cache", "added": 0}
    assert len(used_keys) == 1

    gemini_sync.now = 3600
    assert cloud_models.sync_gemini_cloud_models()["models"][0]["code"] == "gemini-sync-2"
    assert cloud_models.sync_gemini_cloud_models(force=True)["models"][0]["code"] == "gemini-sync-3"

    monkeypatch.setenv("GEMINI_API_KEY", "different-test-key")
    assert cloud_models.sync_gemini_cloud_models()["models"][0]["code"] == "gemini-sync-4"
    assert used_keys == ["test-gemini-key"] * 3 + ["different-test-key"]


def test_worker_validates_discovered_model_in_another_process(tmp_path, monkeypatch):
    db_path = tmp_path / "platform.db"
    monkeypatch.setattr(cloud_models.config, "DB_PATH", db_path)
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-worker-key")
    monkeypatch.setenv("GEMINI_BASE_URL", "http://127.0.0.1:8080")
    model = "gemini-cross-process-test"
    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", lambda *args, **kwargs: io.BytesIO(
        json.dumps({"models": [_model(model, "generateContent")]}).encode()))
    assert cloud_models.sync_gemini_cloud_models()["source"] == "gemini"
    snapshot = cloud_models._snapshot_path()
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600
    assert "synthetic-worker-key" not in snapshot.read_text()
    result = subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
import worker
worker.runners.build = lambda *args: None
worker._validate({"id": 1, "capability": "text", "execution_mode": "cloud",
                  "provider_code": "gemini", "model_code": sys.argv[1], "params_json": "{}"}, Path("."))
""", model], env={**os.environ, "FASTVIDEO_DB": str(db_path)}, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    monkeypatch.setenv("GEMINI_API_KEY", "rotated-key")
    assert cloud_models.cached_gemini_cloud_models() == ()


def test_sync_deadline_is_shared_across_pages(gemini_sync, monkeypatch):
    timeouts = []

    def fake_open(req, *, timeout):
        timeouts.append(timeout)
        gemini_sync.now += 7
        return io.BytesIO(b'{"models":[],"nextPageToken":"next"}')

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    with pytest.raises(cloud_models.CloudModelSyncError) as error:
        cloud_models.sync_gemini_cloud_models()
    assert error.value.status_code == 504
    assert timeouts == [10, 5]
    assert not cloud_models._snapshot_path().exists()


def test_concurrent_forced_sync_shares_one_refresh(gemini_sync, monkeypatch):
    monkeypatch.setattr(cloud_models, "time", time)
    fetching = threading.Event()
    overlap = threading.Event()
    release = threading.Event()
    calls = []
    load = cloud_models._load_snapshot

    def observe(path):
        result = load(path)
        if fetching.is_set() and not release.is_set():
            overlap.set()
        return result

    def fake_open(req, *, timeout):
        calls.append(req.full_url)
        fetching.set()
        assert release.wait(4)
        return io.BytesIO(b'{"models":[]}')

    monkeypatch.setattr(cloud_models, "_load_snapshot", observe)
    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cloud_models.sync_gemini_cloud_models, force=True)
        try:
            assert fetching.wait(4)
            second = pool.submit(cloud_models.sync_gemini_cloud_models, force=True)
            assert overlap.wait(4)
        finally:
            release.set()
        assert first.result(timeout=5)["source"] == "gemini"
        assert second.result(timeout=5)["source"] == "cache"
    assert len(calls) == 1
