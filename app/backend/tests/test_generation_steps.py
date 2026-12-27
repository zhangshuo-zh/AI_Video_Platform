"""生成步骤模板只使用隔离库、清单价和本地模拟产物，不调用模型服务。"""
import hashlib
import json
from dataclasses import replace
from uuid import uuid4

import pytest

import adapters
from asset_studio_pkg import batches, generation_templates
from config import FILES_DIR
from repositories.content import assets
from repositories.jobs import jobs
from test_asset_generation_reliability import _finish
from test_asset_studio import PNG
from test_engine_instances import comfyui_instance  # noqa: F401


def _draft(client, project, style="2d"):
    result = client.post(f"/api/projects/{project}/assets", json={"kind": "character", "name": "景行"})
    assert result.status_code == 201, result.text
    aid = result.json()["id"]
    path = f"{aid}/cover.png"
    file = FILES_DIR / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(PNG)
    assets.replace_image_slot(aid, path, "封面定妆")
    return f"/api/projects/{project}/assets/{aid}/generation-steps", {
        "request_key": "template-1",
        "template": {"key": "character_turnaround", "version": 1, "style": style},
        "steps": [{"purpose": purpose, "image_prompt": purpose, "execution_mode": "local",
                   "provider_code": "comfyui", "model_code": "comfyui-workflow",
                   "params": {"image": path, "width": 768, "height": 1024}}
                  for purpose in ("侧面90°", "背面180°")],
    }


def _preview(client, url, body):
    result = client.post(f"{url}/preview", json=body)
    assert result.status_code == 200, result.text
    body["template"] = result.json()["template"]
    return result.json()


def test_frozen_template_uses_original_cover_for_both_steps(
        as_role, fresh_project, clean_queue, comfyui_instance, monkeypatch):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    assert client.post(url, json=body).status_code == 409
    quote = _preview(client, url, body)
    digest = hashlib.sha256(PNG).hexdigest()
    assert quote["reference_sha256"] == digest and quote["job_count"] == 2 and not quote["costs_micros"]
    assert quote["steps"][0]["engine_instance_id"] == comfyui_instance["id"]
    assert client.get(url).json() == []
    accepted = client.post(url, json=body)
    assert accepted.status_code == 202, accepted.text
    monkeypatch.setattr(generation_templates, "VERSION", 2)
    assert client.post(url + "/preview", json=body).status_code == 409
    monkeypatch.setenv("FASTVIDEO_PILOT_GENERATION_STEPS", "0")
    assert client.post(url, json=body).json() == accepted.json()
    assert client.post(url + "/preview", json=body).status_code == 404
    assert client.post(url, json={**body, "request_key": "new"}).status_code == 404
    batches.tick()
    steps = client.get(url).json()
    for step in steps:
        assert step["template"] == quote["template"]
        assert step["reference_sha256"] == digest
        job = jobs.get(step["job_id"])
        assert job["prompt_snapshot"].endswith("2D cel-shaded animation")
        assert json.loads(job["input_refs_json"])[-2:] == ["template:character_turnaround@1", f"source_sha256:{digest}"]
        _finish(step["job_id"])
    batches.tick()
    assert [step["status"] for step in client.get(url).json()] == ["imported", "imported"]
    aid = int(url.split("/")[-2])
    pid = assets.get(aid)["project_id"]
    receipts = client.get(f"/api/assets/{aid}?source_project_id={pid}").json()["image_sources"]
    assert len(receipts) == 2 and {r["job_id"] for r in receipts} == {step["job_id"] for step in steps}
    lineage = json.loads(assets.get(aid)["image_lineage_json"])
    assert len(lineage) == 2
    assert all(link["parent_path"] == quote["reference_path"] and link["parent_sha256"] == digest
               for link in lineage.values())
    assert client.post(url, json={"request_key": "ordinary", "steps": body["steps"]}).status_code == 202


def test_template_is_project_scoped_and_checks_input_at_preview_commit_and_dispatch(
        as_role, fresh_project, clean_queue, comfyui_instance):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    other_url, other = _draft(client, fresh_project(), "3d")
    other["steps"].pop()
    assert as_role("outsider").post(url + "/preview", json=body).status_code == 404
    assert client.post(other_url + "/preview", json=body).status_code == 409
    quote = _preview(client, url, body)
    next_quote = _preview(client, other_url, other)
    assert next_quote["steps"][0]["image_prompt"].endswith("3D animation render")
    assert next_quote["job_count"] == 1
    assert client.post(other_url, json={**other, "template": quote["template"]}).status_code == 409
    assert client.post(other_url, json=other).status_code == 202
    body["steps"][0]["params"]["width"] = 1024
    assert client.post(url, json=body).status_code == 409
    _preview(client, url, body)
    path = FILES_DIR / quote["reference_path"]
    path.write_bytes(PNG + b"changed")
    assert client.post(url, json=body).status_code == 409
    _preview(client, url, body)
    assert client.post(url, json=body).status_code == 202
    path.write_bytes(PNG)
    batches.tick()
    assert all(step["status"] == "failed" and not step["job_id"] for step in client.get(url).json())
    assert client.get(other_url).json()[0]["job_id"]


@pytest.mark.parametrize("bad", [
    {"purpose": "面部特写"}, {"purpose": "背面180°"}, {"depends_on_first": True},
    {"params": {"num_images": 10}}, {"params": {"width": 0}}, {"params": {"workflow_json": "{}"}},
])
def test_template_rejects_unexpected_inputs(as_role, fresh_project, comfyui_instance, bad):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    step = body["steps"][0]
    step.update({**bad, "params": {**step["params"], **bad.get("params", {})}})
    assert client.post(url + "/preview", json=body).status_code in (409, 422)
    assert client.get(url).json() == []


@pytest.fixture
def image_tier(register_tier, monkeypatch):
    """沿用清单里的真实单图参数与价格，临时模型码避免碰共享库已有的登记。"""
    find = adapters.find
    tiers = {}

    def lookup(capability, mode, provider):
        return tiers.get(provider) or find(capability, mode, provider)

    def register(provider, model):
        adapter = find("image", "cloud", provider)
        spec = next(m for m in adapter.models if m.code == model)
        code = f"step-test-{uuid4().hex}"
        tiers[provider] = replace(adapter, models=(replace(spec, code=code),))
        register_tier("image", "cloud", provider, code)
        return code

    monkeypatch.setattr(adapters, "find", lookup)
    return register


def test_template_budgets_per_currency_unknown_and_changed_prices(
        as_role, fresh_project, clean_queue, image_tier, monkeypatch):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    for step, provider, model in zip(body["steps"], ("gemini", "volcengine"),
                                     ("gemini-2.5-flash-image", "doubao-seedream-5-5-261028")):
        model = image_tier(provider, model)
        step.update(execution_mode="cloud", provider_code=provider, model_code=model)
    quote = _preview(client, url, body)
    assert quote["costs_micros"] == {"USD": 39000, "CNY": 230000}
    assert len(quote["blockers"]) == 2
    assert client.post(url, json=body).status_code == 422
    for step in body["steps"]:
        step["user_confirmed_cloud"] = True
    body["template"]["budgets_micros"] = {"USD": 38999, "CNY": 900000}
    assert _preview(client, url, body)["blockers"] == ["USD 预估费用超过预算"]
    assert client.post(url, json=body).status_code == 422
    body["template"]["budgets_micros"] = quote["costs_micros"]
    assert not _preview(client, url, body)["blockers"]
    find = adapters.find

    def no_prices(capability, mode, provider):
        adapter = find(capability, mode, provider)
        if provider == "gemini":
            return replace(adapter, models=tuple(replace(m, prices=()) for m in adapter.models))
        return adapter

    with monkeypatch.context() as patch:
        patch.setattr(adapters, "find", no_prices)
        assert client.post(url, json=body).status_code == 409
        unknown = _preview(client, url, body)
        assert unknown["unknown_count"] == 1 and unknown["costs_micros"] == {"CNY": 230000}
        assert client.post(url, json=body).status_code == 422
    assert client.get(url).json() == []
    _preview(client, url, body)
    assert client.post(url, json=body).status_code == 202
    batches.tick()
    queued = [jobs.get(step["job_id"]) for step in client.get(url).json()]
    assert {job["currency"]: job["cost_micros"] for job in queued} == quote["costs_micros"]



def test_dispatch_rejects_currency_change_even_if_unit_amount_stays_same(
        as_role, fresh_project, clean_queue, image_tier, monkeypatch):
    client = as_role("editor")
    url, body = _draft(client, fresh_project())
    body["steps"].pop()
    model = image_tier("gemini", "gemini-2.5-flash-image")
    body["steps"][0].update(execution_mode="cloud", provider_code="gemini", model_code=model,
                            user_confirmed_cloud=True)
    body["template"]["budgets_micros"] = {"USD": 39000}
    _preview(client, url, body)
    assert client.post(url, json=body).status_code == 202
    find = adapters.find

    def change_currency(capability, mode, provider):
        adapter = find(capability, mode, provider)
        return replace(adapter, models=tuple(
            replace(m, prices=tuple(replace(p, currency="CNY") for p in m.prices))
            for m in adapter.models))

    monkeypatch.setattr(adapters, "find", change_currency)
    batches.tick()
    failed, = client.get(url).json()
    assert not failed["job_id"] and "币种" in failed["error"]
