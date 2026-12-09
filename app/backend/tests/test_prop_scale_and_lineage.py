import hashlib
import json

import pytest
from PIL import Image

import jobfiles
from asset_studio_pkg import batches
from config import FILES_DIR
from repositories.content import assets, variants
from repositories.jobs import jobs
from test_asset_studio import PNG
from test_asset_generation_reliability import _finish, _step
from test_turnaround_compose import create_asset, seed_views


def test_dimension_round_trip_and_missing_length(as_role, fresh_project):
    client = as_role("editor")
    body = {"kind": "prop", "name": "铜镜"}
    dims = {"length_mm": 245.75, "width_mm": 80, "thickness_mm": 5, "is_estimated": False}
    created = client.post(f"/api/projects/{fresh_project()}/assets", json={**body, "prop_dimensions": dims})
    assert created.status_code == 201
    assert created.json()["prop_dimensions"] == dims
    url = f"/api/assets/{created.json()['id']}"
    assert client.put(url, json=body).json()["prop_dimensions"] == dims
    dirty = {"length_mm": 0, "width_mm": True, "thickness_mm": -1, "is_estimated": "false", "extra": 10}
    assert client.put(url, json={**body, "prop_dimensions": dirty}).json()["prop_dimensions"] == {}
    assert client.get(url).json()["prop_dimensions"] == {}
    missing = client.post(url + "/prop-scale-card")
    assert missing.status_code == 422
    assert missing.json()["detail"] == "请先填写道具长度（mm）再生成尺度卡"
    assert client.get(url).json()["ref_images"] == []


def test_card_dimensions_slots_and_common_scale(as_role, fresh_project):
    client = as_role("editor")
    asset = create_asset(client, fresh_project(), "prop")
    url = f"/api/assets/{asset}"
    dims = {"length_mm": 340, "is_estimated": True}
    assert client.put(url, json={"kind": "prop", "name": "铜镜", "prop_dimensions": dims}).json()["prop_dimensions"] == dims
    refs = seed_views(asset, [("细节", (20, 20), "blue"), ("正面全貌", (20, 20), "red")])
    assert as_role("viewer").post(url + "/prop-scale-card").status_code == 403
    assert as_role("outsider").post(url + "/prop-scale-card").status_code == 404
    result = client.post(url + "/prop-scale-card")
    assert result.status_code == 200, result.text
    card = result.json()["path"]
    out = client.get(url).json()
    assert out["ref_images"] == [*refs, card]
    assert out["image_purposes"] == {**refs, card: "比例对照"}
    assert all((FILES_DIR / ref).is_file() for ref in refs)
    with Image.open(FILES_DIR / card) as im:
        assert (im.format, im.size) == ("PNG", (1024, 768))
        assert im.getpixel((0, 0)) == (255, 255, 255)
        assert im.getpixel((512, 290)) == (255, 0, 0)
        for y, mm in zip((480, 556, 632, 708), (340, 100, 180, 1700)):
            width = sum(im.getpixel((x, y)) != (255, 255, 255) for x in range(im.width))
            assert abs(width - 920 * mm / 1700) <= 1.5


def test_card_without_photo_and_wrong_kind(as_role, fresh_project):
    client = as_role("editor")
    project = fresh_project()
    asset = create_asset(client, project)
    assert client.post(f"/api/assets/{asset}/prop-scale-card").status_code == 422
    asset = client.post(f"/api/projects/{project}/assets", json={
        "name": "手环", "kind": "prop", "prop_dimensions": {"length_mm": 50},
    }).json()["id"]
    assert client.post(f"/api/assets/{asset}/prop-scale-card").status_code == 200


@pytest.mark.parametrize("use_variant", [False, True])
def test_turnaround_detects_replaced_and_modified_parent(as_role, fresh_project, use_variant):
    client = as_role("editor")
    asset = create_asset(client, fresh_project())
    url = f"/api/assets/{asset}"
    variant = None
    if use_variant:
        variant = client.post(url + "/variants", json={"name": "冬装", "variant_type": "outfit"}).json()["id"]
    refs = seed_views(asset, [("封面定妆", (12, 12), "red"), ("侧面", (8, 8), "blue")], variant)
    front = next(iter(refs))
    parent_bytes = (FILES_DIR / front).read_bytes()
    card = client.post(url + "/compose-turnaround", json={"variant_id": variant}).json()["path"]
    row = variants.get(variant) if use_variant else assets.get(asset)
    assert json.loads(row["image_lineage_json"]) == {
        card: {"parent_path": front, "parent_sha256": hashlib.sha256(parent_bytes).hexdigest()},
    }

    def stale():
        row = client.get(url + "/variants").json()[0] if use_variant else client.get(url).json()
        return row["stale_derived_paths"]

    assert stale() == []
    (FILES_DIR / front).write_bytes(b"changed")
    assert stale() == [card]
    (FILES_DIR / front).write_bytes(parent_bytes)
    assert stale() == []
    new = f"{asset}/new.png"
    (FILES_DIR / new).write_bytes(parent_bytes)
    if use_variant:
        variants.replace_image_slot(variant, new, "封面定妆", None)
    else:
        assets.replace_image_slot(asset, new, "封面定妆")
    assert stale() == [card]
    assert (FILES_DIR / front).exists()


@pytest.mark.parametrize("depends", [True, False])
def test_batch_records_non_lead_import(as_role, fresh_project, clean_queue, monkeypatch, depends):
    client = as_role("editor")
    project = fresh_project()
    asset = create_asset(client, project, "prop")
    url = f"/api/projects/{project}/assets/{asset}/generation-steps"
    steps = [_step("正面全貌"), _step("材质细节", depends_on_first=depends)]
    assert client.post(url, json={"request_key": "lineage", "steps": steps}).status_code == 202
    submit = batches.submit_generation
    # mock 模型仅支持无图请求。
    monkeypatch.setattr(batches, "submit_generation", lambda project, payload, actor:
                        submit(project, payload.model_copy(update={"params": {}}), actor))
    batches.tick()
    lead_job = client.get(url).json()[0]["job_id"]
    if depends:
        _finish(lead_job)
        batches.tick()
        batches.tick()
        _finish(client.get(url).json()[1]["job_id"])
    else:
        # 两个作业并行，第二张先入槽。首图入槽后应补记已完成的衍生图。
        assert jobs.claim_next("lead", 60)["id"] == lead_job
        jobs.set_running(lead_job, "lead")
        child_job = client.get(url).json()[1]["job_id"]
        assert jobs.claim_next("child", 60, limits={"global": 2, "per": {"image": 2}})["id"] == child_job
        jobs.set_running(child_job, "child")
        for job_id, worker in ((child_job, "child"), (lead_job, "lead")):
            output = jobfiles.job_dir(job_id) / "outputs" / "image.png"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(PNG)
            jobs.succeed(job_id, worker, "", [jobfiles.relative(output)], 0)
            batches.tick()
    batches.tick()
    row = assets.get(asset)
    parent, child = json.loads(row["ref_images"])
    assert json.loads(row["image_lineage_json"]) == {
        child: {"parent_path": parent, "parent_sha256": hashlib.sha256((FILES_DIR / parent).read_bytes()).hexdigest()},
    }
    assert client.get(f"/api/assets/{asset}").json()["stale_derived_paths"] == []
    (FILES_DIR / parent).unlink()
    assert client.get(f"/api/assets/{asset}").json()["stale_derived_paths"] == [child]


def test_random_prop_generates_estimated_dimensions():
    from services.asset_random import _concept_seed_hint, _parse_character_json

    hint = _concept_seed_hint("玉佩", [], "国漫厚涂", "仙侠", "", "prop")
    assert "prop_dimensions" in hint

    parsed = _parse_character_json(json.dumps({
        "name": "青玉双鱼佩",
        "summary": "随身佩戴的温润青玉佩。",
        "consistency_prompt": "青玉双鱼佩，主体为单个道具",
        "prop_dimensions": {"length_mm": 68, "width_mm": 42, "thickness_mm": 9},
    }), kind="prop")
    assert parsed["prop_dimensions"] == {
        "length_mm": 68,
        "width_mm": 42,
        "thickness_mm": 9,
        "is_estimated": True,
    }

    fallback = _parse_character_json(json.dumps({
        "name": "无尺寸木匣",
        "summary": "古朴木匣。",
        "consistency_prompt": "古朴木匣，主体为单个道具",
    }), kind="prop")
    assert fallback["prop_dimensions"]["length_mm"] == 220
    assert fallback["prop_dimensions"]["is_estimated"] is True

    char_parsed = _parse_character_json(json.dumps({
        "name": "测试角色",
        "summary": "角色简介。",
        "consistency_prompt": "测试角色",
        "prop_dimensions": {"length_mm": 100},
    }), kind="character")
    assert char_parsed["prop_dimensions"] == {}


def test_batch_delete_assets_partial_success_and_isolation(as_role, fresh_project):
    client = as_role("editor")
    p1 = fresh_project()
    p2 = fresh_project()
    a1 = client.post(f"/api/projects/{p1}/assets", json={"kind": "prop", "name": "可删道具1"}).json()["id"]
    a2 = client.post(f"/api/projects/{p1}/assets", json={"kind": "prop", "name": "被引用道具2"}).json()["id"]
    a3 = client.post(f"/api/projects/{p2}/assets", json={"kind": "prop", "name": "他项目道具3"}).json()["id"]

    ep = client.post(f"/api/projects/{p1}/episodes", json={"title": "第1集", "seq": 1}).json()["id"]
    client.post(f"/api/episodes/{ep}/shots", json={
        "seq": 1, "summary": "镜头1", "prompt": "测试", "duration": 4, "asset_ids": [a2],
    }).raise_for_status()

    resp = client.post(f"/api/projects/{p1}/assets/batch-delete", json={"asset_ids": [a1, a2, a3, a1]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted_ids"] == [a1]
    failed = {item["asset_id"]: item for item in body["failed"]}
    assert set(failed) == {a2, a3}
    assert failed[a2]["status_code"] == 409
    assert failed[a3]["status_code"] == 404
    assert client.get(f"/api/assets/{a1}").status_code == 404
    assert client.get(f"/api/assets/{a3}").status_code == 200
