import io
import json
import os
import sqlite3
import ssl
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.error import URLError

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


@pytest.mark.parametrize("error", [
    URLError(ssl.SSLError("The handshake operation timed out")),
    ssl.SSLError("The read operation timed out"),
])
def test_sync_reports_ssl_timeout(gemini_sync, monkeypatch, error):
    def timed_out(req, *, timeout):
        raise error

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", timed_out)
    with pytest.raises(cloud_models.CloudModelSyncError) as caught:
        cloud_models.sync_gemini_cloud_models()
    assert caught.value.status_code == 504
    assert not cloud_models._snapshot_path().exists()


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


def test_sync_all_registers_and_removes_retired(gemini_sync, monkeypatch, people):
    from repositories.model_center import model_center

    monkeypatch.setenv("FV_KEY_VOLC", "volc-key")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("VOLC_BASE_URL", "https://ark.example/api/v3")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai.example")
    calls = []

    def fake_open(req, *, timeout):
        calls.append(req.full_url)
        assert timeout == 10
        if "v1beta" in req.full_url:
            return io.BytesIO(json.dumps({"models": [_model("gemini-new-text", "generateContent"),
                                                     _model("gemini-4-argon", "generateContent")]}).encode())
        assert req.get_header("Authorization") in ("Bearer volc-key", "Bearer openai-key")
        ids = (["doubao-seedream-new", "doubao-seedream-5-0-260128"] if "ark.example" in req.full_url
               else ["gpt-image-new", "gpt-4"])
        return io.BytesIO(json.dumps({"data": [{"id": code} for code in ids]}).encode())

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    for provider, code in (("gemini", "gemini-4-argon"), ("ark", "doubao-seedream-5-0-260128")):
        model_center.create({"capability": "image", "backend": "cloud", "provider": provider, "model_code": code})
    disabled = model_center.find_registration("image", "cloud", "openai", "gpt-image-1")
    if disabled is None:
        disabled = model_center.create({"capability": "image", "backend": "cloud", "provider": "openai",
                                        "model_code": "gpt-image-1", "enabled": False})
    else:
        model_center.update(disabled["id"], {"enabled": False})
    model_center.update(disabled["id"], {"display_name": "手工名称", "note": "自定义备注"})

    result = cloud_models.sync_all_cloud_models(people["superadmin"]["id"], force=True)
    assert result["source"] == "gemini,volcengine,openai"
    assert result["deleted"] == 2
    assert result["added"] == 3 and result["removed_retired"] == 2
    assert result["registered"] > 0
    assert result["total"] == len(result["models"])
    for provider, capability, code in (("gemini", "image", "gemini-3.1-flash-image"),
                                       ("gemini", "text", "gemini-new-text"),
                                       ("volcengine", "image", "doubao-seedream-new"),
                                       ("openai", "image", "gpt-image-new")):
        row = model_center.find_registration(capability, "cloud", provider, code)
        assert row and row["enabled"] == 1 and row["source"] == "cloud"
        assert row["engine_code"] == provider and row["created_by"] == people["superadmin"]["id"]
    saved = model_center.registration(disabled["id"])
    assert saved["enabled"] == 0 and saved["display_name"] == "手工名称" and saved["note"] == "自定义备注"
    assert model_center.find_registration("image", "cloud", "gemini", "gemini-4-argon") is None
    assert model_center.find_registration("image", "cloud", "ark", "doubao-seedream-5-0-260128") is None
    assert "https://ark.example/api/v3/models" in calls
    assert "https://openai.example/v1/models" in calls


def test_sync_all_probe_failure_still_registers_curated(monkeypatch):
    monkeypatch.setattr(cloud_models.secret_store, "resolve", lambda name: ("key" if name == "FV_KEY_VOLC" else "", "env"))
    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", lambda *a, **kw: (_ for _ in ()).throw(OSError("offline")))
    result = cloud_models.sync_all_cloud_models()
    assert result["source"] == "volcengine"
    assert any(model["code"] == "doubao-seedream-5-5-261028" for model in result["models"])


def test_sync_registration_rolls_back_deletion_and_insert_on_write_failure(app, monkeypatch):
    from db import get_conn
    from repositories.model_center import model_center

    retired_code = "doubao-seedream-5-0-260128"
    new_codes = ("doubao-seedream-atomic-first", "doubao-seedream-atomic-second")
    retired = model_center.create({"capability": "image", "backend": "cloud", "provider": "volcengine",
                                   "model_code": retired_code})
    monkeypatch.setattr(cloud_models.secret_store, "resolve",
                        lambda name: ("key" if name == "FV_KEY_VOLC" else "", "env"))
    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", lambda *args, **kwargs: io.BytesIO(
        json.dumps({"data": [{"id": code} for code in new_codes]}).encode(),
    ))
    with get_conn() as conn:
        conn.execute("""CREATE TRIGGER reject_test_cloud_model BEFORE INSERT ON model_registration
                         WHEN NEW.model_code = 'doubao-seedream-atomic-second'
                         BEGIN SELECT RAISE(ABORT, 'test write failure'); END""")
    try:
        with pytest.raises((sqlite3.Error, cloud_models.CloudModelSyncError)) as exc:
            cloud_models.sync_all_cloud_models()
        assert model_center.registration(retired["id"]) is not None
        assert all(model_center.find_registration("image", "cloud", "volcengine", code) is None
                   for code in new_codes)
        assert isinstance(exc.value, cloud_models.CloudModelSyncError) and exc.value.status_code == 503
        assert "test write failure" not in str(exc.value)
    finally:
        with get_conn() as conn:
            conn.execute("DROP TRIGGER reject_test_cloud_model")
            conn.execute("DELETE FROM model_registration WHERE id = ? OR model_code IN (?, ?)",
                         (retired["id"], *new_codes))


def test_concurrent_cloud_sync_registers_each_model_once(app, monkeypatch):
    from repositories.model_center import model_center

    code = "gpt-image-concurrent-sync"
    both_fetching = threading.Barrier(2)
    monkeypatch.setattr(cloud_models.secret_store, "resolve",
                        lambda name: ("key" if name == "OPENAI_API_KEY" else "", "env"))

    def fake_open(req, *, timeout):
        both_fetching.wait(timeout=5)
        return io.BytesIO(json.dumps({"data": [{"id": code}]}).encode())

    monkeypatch.setattr(cloud_models.safenet, "safe_urlopen", fake_open)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(cloud_models.sync_all_cloud_models)
            second = pool.submit(cloud_models.sync_all_cloud_models)
            counts = sorted([first.result(timeout=10)["registered"], second.result(timeout=10)["registered"]])
        assert counts[0] == 0 < counts[1]
        rows = [row for row in model_center.registrations() if row["model_code"] == code]
        assert len(rows) == 1 and rows[0]["enabled"] == 1
    finally:
        row = model_center.find_registration("image", "cloud", "openai", code)
        if row is not None:
            model_center.delete(row["id"])
