"""模型选型只读，不能串项目、串实例，也不能借浏览页面发起探测。"""
import json

import pytest

import engines
from db import get_conn
from repositories.engine_instances import engine_instances
from services import model_workspace
from services.hardware_fit import GIB
from test_production_cost import _job, scene as scene

URL = "/api/models/workspace"


@pytest.fixture
def node():
    iid = engine_instances.create(dict(engine_code="comfyui", display_name="测试隧道",
        gpu_name="A", cloud_provider="autodl", endpoint="http://127.0.0.1:18424",
        vram_gb=24, currency="CNY", hourly_price_micros=1580000, enabled=1))["id"]
    yield iid
    engine_instances.delete(iid)


def test_browsing_has_no_probe_or_secrets(as_role, monkeypatch, node):
    monkeypatch.setattr(engines, "probe", lambda *a, **k: pytest.fail("不得主动探测"))
    monkeypatch.setattr(model_workspace, "_machine_total_gb", lambda: 0)
    d = as_role("admin").get(URL).json()
    assert d["host"]["memory_gib"] is None and d["samples"] == [] and d["project_id"] is None
    item = next(n for n in d["nodes"] if n["id"] == node)
    assert "endpoint" not in item and "shared_secret_env" not in item
    assert item["cloud_provider"] == "autodl" and item["hourly_price_micros"] == 1580000


@pytest.mark.parametrize(("peak", "gpu", "risk"), [(20, "A", "room"), (23, "A", "tight"),
                                                   (25, "A", "over"), (18, "Other", "unknown"),
                                                   (40, "A", "unknown")])
def test_device_evidence_and_frozen_rental(scene, as_role, node, peak, gpu, risk):
    meter = dict(generation=dict(hourly_micros=1800000, gpu_name=gpu, currency="USD"),
                 provider=dict(comfy_metrics=dict(execution_ms=4000,
                     gpu=dict(total_bytes=32*GIB, peak_bytes=peak*GIB, samples=8))))
    jid = _job(scene, provider_code="comfyui", model_code="comfyui-video", engine_instance_id=node,
               resources_json=json.dumps(meter), elapsed_ms=5300)
    assert scene[0].get(URL).status_code == 403
    r = as_role("admin").get(URL, params={"project_id": scene[1]})
    assert r.status_code == 200, r.text
    sample = r.json()["samples"][0]
    assert sample["id"] == jid and sample["memory_risk"] == risk
    assert sample["rental_micros"] == 2000 and sample["rental_currency"] == "USD"
    assert sample["execution_ms"] == 4000 and sample["elapsed_ms"] == 5300
    assert not {"prompt_snapshot", "input_refs", "resources_json", "params_json"}.intersection(sample)


def test_samples_scoped_and_limited_by_route(scene, as_role, node):
    group = [_job(scene, provider_code="comfyui", engine_instance_id=node) for _ in range(8)]
    other = _job(scene, provider_code="comfyui", engine_instance_id=None, resources_json="{}")
    _job(scene, status="failed")
    with get_conn() as conn:
        conn.execute("UPDATE job SET project_id=NULL WHERE id=?", (group[-1],))
    client = as_role("admin")
    assert client.get(URL, params={"project_id": 2**63-1}).status_code in (403, 404)
    rows = client.get(URL, params={"project_id": scene[1]}).json()["samples"]
    assert [r["id"] for r in rows] == [other, *reversed(group[1:-1])]
    assert rows[0]["memory_risk"] == "unknown" and rows[0]["rental_micros"] is None


def test_cloud_loopback_cannot_control_local_processes(node, monkeypatch):
    import engine_launch
    import services
    from services.model_configuration import ModelOperationError

    for op in ("launch", "stop"):
        monkeypatch.setattr(engine_launch, op, lambda *a: pytest.fail("云隧道不允许本机控制"))
    for provider in ("autodl", "manual"):
        engine_instances.update(node, {"cloud_provider": provider})
        item = next(n for n in services.engines_payload()["items"] if n["id"] == node)
        assert not item["can_control"] and not item["launch_ready"]
        for operation in (services.launch_engine, services.stop_engine):
            with pytest.raises(ModelOperationError) as error:
                operation(node, {"id": 1})
            assert error.value.status_code == 422
    engine_instances.update(node, {"cloud_provider": "local"})
    assert engine_launch.local_instance(engine_instances.instance(node))
    engine_instances.update(node, {"enabled": False})
    with pytest.raises(ModelOperationError):
        services.launch_engine(node, {"id": 1})


def test_ollama_text_only_spec():
    import adapters
    adapter = adapters.find("text", "local", "ollama")
    assert not adapters.validate_params(adapter, "qwen3-vl:4b", {"temperature": .2, "max_tokens": 128})
    for invalid in ({"image": "not-for-text.png"}, {"think": True}, {"max_tokens": 2049}):
        assert adapters.validate_params(adapter, "qwen3-vl:4b", invalid)
    assert adapters.validate_params(adapter, "unspecified-vl", {})
