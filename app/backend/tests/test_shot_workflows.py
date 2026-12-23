"""镜头工作流从可复用定义到实际执行器图的离线回归。"""
import json

import pytest

from config import FILES_DIR, JOBS_DIR
from db import get_conn
from repositories.content import assets, episodes, shots
from repositories.jobs import jobs
from runners_pkg.comfyui_workflow import _comfyui_workflow_payload
from schemas.shot_workflows import default_shot_stage
from test_artifact_state import _review


@pytest.fixture
def sample(fresh_project, as_role):
    pid = fresh_project()
    eid = episodes.create(pid, "雪夜")["id"]
    aid = assets.create(pid, "character", "沈遥", "", "青衣银扣")["id"]
    paths = [f"shots/{pid}/{name}.png" for name in ("first", "last")] + [f"{aid}/face.png", f"{aid}/robe.png"]
    for path in paths:
        dest = FILES_DIR / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(b"test")
    for path in paths[2:]:
        assets.add_image(aid, path)
    shot = shots.create(eid, "雪夜", "固定机位，行走后停步", 3, [aid], negative_prompt="blur",
                        first_frame_image=paths[0], last_frame_image=paths[1])
    return as_role("editor"), pid, shot, f"/api/shots/{shot['id']}/workflows", paths


def preview(sample, stage, style="cg", **extra):
    c, _, shot, url, _ = sample
    return c.post(url + "/preview", json=dict(style=style, stage=stage, revision=shot["revision"], **extra))


def test_four_styles_compile_to_real_graphs(sample):
    c, pid, shot, url, paths = sample
    res = c.get(url)
    assert res.status_code == 200, res.text
    library = res.json()
    assert [p["name"] for p in library["builtins"]] == ["国漫 CG", "真人影视", "日系赛璐璐", "国风水墨"]
    for item in library["builtins"]:
        definition = item["definition"]
        for i, stage in enumerate(definition["stages"]):
            response = preview(sample, stage, definition["style"])
            assert response.status_code == 200, response.text
            data = response.json()
            params = data["params"]
            assert item["description"] in data["prompt"] and "青衣银扣" in data["prompt"]
            assert params["seed"] == 121104
            assert params["image"] == paths[0 if i else 2]
            graph = _comfyui_workflow_payload(data["prompt"], params, init_filename="test.png", video=bool(i))
            if not i:
                assert graph["1"]["inputs"]["unet_name"] == params["checkpoint"]
            elif stage["model"] == "wan":
                assert params["last_frame_image"] == paths[1] and "sliding feet" in params["negative_prompt"]
                assert "end_image" in graph["5"]["inputs"]
            else:
                assert not {"negative_prompt", "steps", "cfg", "last_frame_image"}.intersection(params)
                assert graph["42"]["class_type"] == "SaveVideo"
    assert not jobs.ids_for_project(pid)
    assert shots.get(shot["id"])["revision"] == shot["revision"]


def test_multi_ref_order_replacement_and_isolation(sample):
    c, _, shot, url, paths = sample
    images = c.get(url).json()["images"]
    key = next(k for k, img in images.items() if img["path"] == paths[3])
    stage = dict(default_shot_stage("qwen"), refs=["character", "first", "last"],
                 blocks=[{"kind": "text", "value": "先握住玉笛"}, {"kind": "shot"}])
    result = preview(sample, stage, overrides={"0": key}).json()
    assert result["prompt"].startswith("先握住玉笛\n固定机位")
    p = result["params"]
    assert [p[k] for k in ("image", "image2", "image3")] == [paths[3], *paths[:2]]
    graph = _comfyui_workflow_payload(result["prompt"], p, init_filename="face.png")
    assert len([node for node in graph.values() if node["class_type"] == "LoadImage"]) == 3
    assert preview(sample, stage, overrides={"0": "../other.png"}).status_code == 422
    pinned = dict(stage, refs=[key, "first", "last"])
    assert preview(sample, pinned).json()["params"]["image"] == paths[3]
    assert preview(sample, pinned, overrides={"0": "none"}).status_code == 422
    assert preview(sample, default_shot_stage("ltx"), overrides={"1": key}).status_code == 422
    assert shots.get(shot["id"])["first_frame_image"] == paths[0]
    (FILES_DIR / paths[3]).unlink()
    assert preview(sample, stage, overrides={"0": key}).status_code == 422


def test_preset_revision_collision_and_portable_rebind(sample, fresh_project):
    c, pid, _, url, paths = sample
    presets = f"/api/projects/{pid}/shot-workflows"
    definition = c.get(url).json()["builtins"][0]["definition"]
    definition["stages"].reverse()
    spec = dict(name="夜景", definition=definition)
    r = c.post(presets, json=spec)
    assert r.status_code == 201, r.text
    key = r.json()["id"]
    assert c.post(presets, json=spec).status_code == 409
    spec.update(name="暮色", revision=1)
    spec["definition"]["stages"][0]["seed"] = 0
    target = f"{presets}/{key}"
    assert c.put(target, json=spec).json()["revision"] == 2
    assert c.put(target, json=spec).status_code == 409
    assert c.delete(target + "?revision=1").status_code == 409
    other = fresh_project()
    assert c.put(f"/api/projects/{other}/shot-workflows/{key}", json=spec).status_code == 409
    second = shots.create(episodes.create(pid, "另一集")["id"], "室内", "室内", 2, [], first_frame_image=paths[1])
    endpoint = f"/api/shots/{second['id']}/workflows"
    saved = c.get(endpoint).json()["presets"][0]
    assert saved["definition"] == spec["definition"] and paths[0] not in json.dumps(saved)
    result = preview((c, pid, second, endpoint, paths), saved["definition"]["stages"][0]).json()
    assert result["params"]["image"] == paths[1] and result["params"]["seed"] == 0
    assert "last_frame_image" not in result["params"] and "沈遥" not in result["prompt"]
    assert c.delete(target + "?revision=2").status_code == 204
    assert c.get(url).json()["presets"] == []


@pytest.mark.parametrize("model,bad", [("wan", {"frames": 50}), ("ltx", {"frames": 13}),
                                       ("ltx", {"width": 800}), ("ltx", {"steps": 30}),
                                       ("wan", {"workflow_json": "{}"}), ("klein", {"refs": ["first", "last"]}),
                                       ("qwen", {"refs": ["none", "first", "none"]}),
                                       ("wan", {"blocks": [{"kind": "motion", "value": "injected"}]}),
                                       ("wan", {"seed": True}), ("wan", {"refs": ["/etc/passwd", "last"]})])
def test_invalid_stages_rejected_before_save_or_preview(sample, model, bad):
    c, pid, *_ = sample
    stage = {**default_shot_stage(model), **bad}
    assert preview(sample, stage).status_code == 422
    assert c.post(f"/api/projects/{pid}/shot-workflows",
                  json=dict(name="bad", definition=dict(style="cg", stages=[stage]))).status_code == 422


def test_ltx_real_canvas_and_no_template_contamination(sample):
    for width in (1024, 1536):
        params = preview(sample, dict(default_shot_stage("ltx"), width=width)).json()["params"]
        assert json.loads(params["workflow_json"])["6"]["inputs"]["width"] == width // 2


def test_formal_slot_only_accepts_current_approved_image(sample, as_role):
    _, pid, shot, _, _ = sample
    stage = dict(default_shot_stage("wan"), refs=["formal", "none"])
    assert preview(sample, stage).status_code == 422
    uid = as_role.id("editor")
    jid = jobs.create(dict(project_id=pid, episode_id=shot["episode_id"], shot_id=shot["id"],
                           capability="image", kind="image", execution_mode="local", provider_code="mock",
                           model_code="mock-1", adapter_version="mock", prompt_snapshot="测试", params={},
                           input_refs=[], created_by=uid))["id"]
    path = f"{jid}/outputs/hero.png"
    dest = JOBS_DIR / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"keyframe")
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='succeeded',result_paths_json=? WHERE id=?", (json.dumps([path]), jid))
    assert preview(sample, stage).status_code == 422
    _review(jobs.get(jid), uid)
    assert preview(sample, stage).json()["params"]["image"] == path
    dest.write_bytes(b"replaced file")
    assert preview(sample, stage).status_code == 422
