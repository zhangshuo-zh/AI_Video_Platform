import pytest

from asset_studio_pkg import batches
from models import JobSubmitIn
from repositories.jobs import jobs
from repositories.model_center import model_center
from services import JobInvalid, prepare_job, submit_job
from test_engine_instances import comfyui_instance  # noqa: F401


QWEN = "qwen_image_2.1_int8_convrot"
COMFY = {"execution_mode": "local", "provider_code": "comfyui", "model_code": "comfyui-workflow"}


def project(client, commercial):
    response = client.post("/api/projects", json={"name": "许可证测试", "commercial_mode": commercial})
    assert response.status_code == 201, response.text
    assert response.json()["commercial_mode"] == commercial
    return response.json()["id"]


def submit(client, pid, **params):
    body = {"project_id": pid, "capability": "image", "prompt": "概念图", **COMFY, "params": params}
    result = client.post("/api/jobs", json=body)
    if result.status_code == 202:
        jobs.request_cancel(result.json()["id"])
    return result


def test_project_switch_and_qwen_checkpoint(as_role, comfyui_instance):
    client = as_role("editor")
    pid = project(client, 0)
    assert submit(client, pid, checkpoint=QWEN).status_code == 202
    url = f"/api/projects/{pid}"
    assert client.put(url, json={"name": "发行版", "commercial_mode": 2}).status_code == 422
    assert client.put(url, json={"name": "发行版", "commercial_mode": 1}).json()["commercial_mode"] == 1
    assert client.put(url, json={"name": "新版"}).json()["commercial_mode"] == 1
    blocked = submit(client, pid, checkpoint=QWEN)
    assert blocked.status_code == 422
    assert QWEN in blocked.json()["detail"] and "商业发行" in blocked.json()["detail"]


@pytest.mark.parametrize(("status", "kind", "selected", "expected"), [
    ("unverified", "apache2", "style.safetensors", 422),
    ("approved", "research_only", "style.safetensors", 422),
    ("approved", "non_commercial", "style.safetensors", 422),
    ("restricted", "mit", "style.safetensors", 422),
    ("approved", "unknown", "FLUX.1-dev.safetensors", 422),
    ("approved", "apache2", QWEN, 202),
])
def test_lora_license_ledger(as_role, comfyui_instance, status, kind, selected, expected):
    admin = as_role("admin")
    response = admin.post("/api/models", json={"capability": "image", "backend": "local",
                          "provider": "comfyui", "model_code": selected, "license_type": kind,
                          "license_source": "模型说明", "license_scope": "发行范围"})
    assert response.status_code == 201, response.text
    reg = response.json()["id"]
    try:
        item = response.json()["item"]
        assert (item["license_type"], item["license_review_status"]) == (kind, "unverified")
        url = f"/api/models/{reg}"
        assert admin.patch(url, json={"license_type": "custom"}).status_code == 422
        assert admin.patch(url, json={"license_review_status": "verified"}).status_code == 422
        assert admin.patch(url, json={"license_review_status": status}).status_code == 200
        item = next(i for i in admin.get("/api/models").json()["items"] if i["registration_id"] == reg)
        assert (item["license_type"], item["license_source"], item["license_scope"],
                item["license_review_status"]) == (kind, "模型说明", "发行范围", status)
        client = as_role("editor")
        assert submit(client, project(client, 0), lora=selected).status_code == 202
        result = submit(client, project(client, 1), lora=selected)
        assert result.status_code == expected, result.text
        if expected == 422:
            assert selected in result.json()["detail"]
    finally:
        model_center.delete(reg)


def test_prepared_route_rechecks_review_before_insert(as_role, register_tier, comfyui_instance):
    client = as_role("editor")
    pid = project(client, 1)
    reg = register_tier("image", "local", "comfyui", COMFY["model_code"])
    body = JobSubmitIn(project_id=pid, capability="image", prompt="角色", **COMFY)
    actor = as_role.id("editor")
    with pytest.raises(JobInvalid, match="商业发行"):
        prepare_job(body, actor)
    model_center.update(reg, {"license_type": "apache2", "license_review_status": "approved"})
    prepared = prepare_job(body, actor)
    model_center.update(reg, {"license_review_status": "restricted"})
    with pytest.raises(JobInvalid, match="商业发行"):
        submit_job(body, actor, prepared=prepared)


def test_batch_step_rejects_restricted_checkpoint(as_role, comfyui_instance):
    client = as_role("editor")
    pid = project(client, 1)
    asset = client.post(f"/api/projects/{pid}/assets", json={"kind": "prop", "name": "铜盘"})
    assert asset.status_code == 201, asset.text
    url = f"/api/projects/{pid}/assets/{asset.json()['id']}/generation-steps"
    step = {"purpose": "正面", "image_prompt": "铜盘", **COMFY, "params": {"checkpoint": QWEN}}
    response = client.post(url, json={"request_key": "license-test", "steps": [step]})
    assert response.status_code == 202, response.text
    batches.tick()
    result, = client.get(url).json()
    assert result["status"] == "failed" and result["job_id"] is None
    assert QWEN in result["error"] and "商业发行" in result["error"]


def test_default_route_uses_resolved_model(as_role, register_tier, provider_state):
    from test_jobs import _put_video

    code = "fastmetal-5b-qad"
    _put_video(as_role("admin"), local={"provider": "fastmetal", "model": code,
                                        "enabled": True, "is_default": True})
    reg = register_tier("video", "local", "fastmetal", code)
    model_center.update(reg, {"artifact_path": "/weights/FLUX.2-klein-9b.safetensors",
                              "license_review_status": "approved", "license_type": "unknown"})
    client = as_role("editor")
    result = client.post("/api/jobs", json={"project_id": project(client, 1), "capability": "video",
                                            "prompt": "镜头", "params": {}})
    assert result.status_code == 422
    assert code in result.json()["detail"] and "商业发行" in result.json()["detail"]
