import io
import json
from types import SimpleNamespace

import pytest

from services import cloud_models


def _model(code, *methods, **fields):
    return {"name": f"models/{code}", "supportedGenerationMethods": list(methods), **fields}


@pytest.fixture
def gemini_sync(monkeypatch):
    monkeypatch.setattr(cloud_models, "_cache", None)
    monkeypatch.setenv("GEMINI_BASE_URL", "http://127.0.0.1:8080/")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(cloud_models, "time", SimpleNamespace(monotonic=lambda: clock.now))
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
