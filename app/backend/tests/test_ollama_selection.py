"""模型列表、资产文本与看图执行共用同一组本地模型资格。"""
import time
from types import SimpleNamespace

import pytest

import engines
from repositories.model_center import model_center
from services import asset_random as ar
from services import asset_vision as av
from services.asset_vision_transport import _VisionError


FIRST = "http://127.0.0.1:11434"
SECOND = "http://127.0.0.1:11435"


@pytest.fixture
def catalog(monkeypatch):
    rows = [
        model_center.create({"capability": "text", "backend": "local", "provider": "ollama",
                             "model_code": name, "enabled": enabled})
        for name, enabled in [("blocked-vision:latest", False), ("my-embed", True)]
    ]
    names = {FIRST: ["blocked-vision", "my-embed:latest"], SECOND: ["my-text", "my-vision:latest"]}
    monkeypatch.setattr(ar.engine_instances, "instances", lambda: [
        {"engine_code": "ollama", "enabled": True, "endpoint": url} for url in names
    ])
    monkeypatch.setattr(engines, "probe", lambda code, endpoint, **kw: engines.EngineStatus(
        state="ok", detail="online", values={"models": names[endpoint]},
    ))
    monkeypatch.setattr(av, "_ollama_down", {})

    def request(url, **kwargs):
        if url.endswith("/api/tags"):
            return {"models": [{"name": name} for name in names[url.removesuffix("/api/tags")]]}
        assert url.endswith("/api/chat")
        return {"message": {"content": '{"name":"青岚","consistency_prompt":"青衣旅人"}'}}

    monkeypatch.setattr(ar, "_request", request)
    monkeypatch.setattr(av, "_request", request)
    monkeypatch.setattr(ar, "_pick_cloud_provider", lambda: pytest.fail("没有授权云端执行"))
    try:
        yield names
    finally:
        for row in rows:
            model_center.delete(row["id"])


def test_list_and_auto_execution_agree(catalog, as_role, seeded):
    client = as_role("editor")
    listing = client.get("/api/providers/available", params={"include_unregistered": True})
    options = {o["model"] for o in listing.json() if o["provider"] == "ollama"}
    result = client.post(f"/api/projects/{seeded['project_id']}/assets/random-character", json={})
    assert result.status_code == 200, result.text
    assert result.json()["model"] == "my-text"
    assert {"my-text", "my-vision:latest"} <= options
    assert options.isdisjoint({"my-embed", "my-embed:latest", "blocked-vision", "blocked-vision:latest"})
    assert av._ollama_model(None, time.monotonic() + 10) == (SECOND, "my-vision:latest")
    assert av._ollama_model("my-vision", time.monotonic() + 10) == (SECOND, "my-vision:latest")


@pytest.mark.parametrize("pick", [ar._ollama_endpoint_and_model, av._ollama_model])
@pytest.mark.parametrize("model", ["blocked-vision", "blocked-vision:latest", "my-embed:latest", "removed"])
def test_explicit_model_fails_closed(catalog, pick, model):
    with pytest.raises(_VisionError) as exc:
        pick(model, time.monotonic() + 10)
    assert exc.value.status_code == 422


def test_explicit_vision_model_requires_vision(catalog):
    with pytest.raises(_VisionError) as exc:
        av._ollama_model("my-text", time.monotonic() + 10)
    assert exc.value.status_code == 422


@pytest.mark.parametrize("models", [[], ["my-embed", "blocked-vision"]])
def test_no_eligible_models_never_silently_uses_cloud(catalog, as_role, seeded, models):
    catalog.clear()
    catalog[FIRST] = models
    result = as_role("editor").post(f"/api/projects/{seeded['project_id']}/assets/random-character", json={})
    assert result.status_code == 503
    with pytest.raises(_VisionError) as exc:
        av._ollama_model(None, time.monotonic() + 10)
    assert not exc.value.unavailable


def test_recheck_eligibility_after_auto_start(catalog, monkeypatch):
    catalog.pop(SECOND)
    launched = []

    def launch(code, endpoint):
        launched.append(endpoint)
        return SimpleNamespace(reachable=True, started=True)

    def request(url, **kwargs):
        if not launched:
            raise _VisionError(503, "离线", unavailable=True)
        return {"models": [{"name": name} for name in [*catalog[FIRST], "started-text"]]}

    monkeypatch.setattr(ar.engine_launch, "launch", launch)
    monkeypatch.setattr(ar, "_request", request)
    token = ar._ALLOW_AUTO_START.set(True)
    started = ar._OLLAMA_STARTED.set(False)
    try:
        assert ar._ollama_endpoint_and_model(None, time.monotonic() + 10) == (FIRST, "started-text")
        assert launched == [FIRST] and ar._OLLAMA_STARTED.get()
    finally:
        ar._ALLOW_AUTO_START.reset(token)
        ar._OLLAMA_STARTED.reset(started)


def test_auto_text_without_instance_never_calls_cloud(catalog, as_role, seeded, monkeypatch):
    catalog.clear()
    monkeypatch.setattr(ar.time, "sleep", lambda _: None)
    result = as_role("editor").post(f"/api/projects/{seeded['project_id']}/assets/random-character", json={})
    assert result.status_code == 503


def test_skip_disabled_instances_and_malformed_tags(catalog, monkeypatch):
    monkeypatch.setattr(ar.engine_instances, "instances", lambda: [
        {"engine_code": "ollama", "enabled": False, "endpoint": "http://disabled"},
        {"engine_code": "ollama", "enabled": True, "endpoint": "http://secret@local"},
        {"engine_code": "ollama", "enabled": True, "endpoint": "http://local:badport"},
        {"engine_code": "ollama", "enabled": True, "endpoint": FIRST + "/"},
        {"engine_code": "ollama", "enabled": True, "endpoint": FIRST},
        {"engine_code": "ollama", "enabled": True, "endpoint": SECOND},
    ])
    requests = []

    def request(url, **kwargs):
        requests.append(url)
        if url.startswith(FIRST):
            return {"models": [None, "my-vision", {}, {"name": "  "}]}
        return {"models": [{"name": "my-vision"}]}

    monkeypatch.setattr(av, "_request", request)
    assert av._ollama_model("my-vision:latest", time.monotonic() + 10) == (SECOND, "my-vision")
    assert requests == [FIRST + "/api/tags", SECOND + "/api/tags"]


@pytest.mark.parametrize("provider", ["ollama-api", "Ollama"])
def test_alias_cannot_bypass_disabled_ollama_model(catalog, as_role, register_tier, provider, monkeypatch):
    from services.errors import JobInvalid
    from services.jobs_pkg.admission import resolve_job_route

    # 同一模型存在两个旧登记，适配器认可的别名与省略的 :latest 均不能绕过停用。
    register_tier("text", "local", provider, "off-vision", enabled=False)
    register_tier("text", "local", "ollama", "off-vision:latest", enabled=True)
    catalog[FIRST] = ["off-vision:latest"]
    response = as_role("editor").get("/api/providers/available?include_unregistered=true")
    assert response.status_code == 200
    assert not any(o["model"].startswith("off-vision") for o in response.json())
    assert ar._ollama_endpoint_and_model(None, time.monotonic() + 10) == (SECOND, "my-text")
    assert av._ollama_model(None, time.monotonic() + 10) == (SECOND, "my-vision:latest")
    with pytest.raises(_VisionError, match="禁用"):
        ar._ollama_endpoint_and_model("off-vision", time.monotonic() + 10)
    monkeypatch.setattr(engines, "resolve_instance", lambda *args: {"endpoint": FIRST})
    with pytest.raises(JobInvalid, match="禁用|停用"):
        resolve_job_route("text", "local", "ollama", "off-vision:latest")
