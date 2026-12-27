"""资产中心摘要与基础参考相互隔离，权限仍由父资产列表决定。"""
import json
from uuid import uuid4

import pytest

from db import get_conn
from repositories.content import assets, variants


def test_library_opt_in_single_batch_and_order(as_role, fresh_project, monkeypatch):
    c = as_role("editor")
    pid = fresh_project()
    aid = assets.create(pid, "character", "甲", "", "")["id"]
    bid = assets.create(pid, "character", "乙", "", "")["id"]
    late = variants.create(asset_id=aid, variant_type="outfit", name="春装", sort_order=4)
    first = variants.create(asset_id=aid, variant_type="outfit", name="冬装", sort_order=1)
    ref = f"{aid}/coat.png"
    variants.add_image(first["id"], ref)
    with get_conn() as conn:
        conn.execute("UPDATE asset_variant SET image_purposes=? WHERE id=?",
                     (json.dumps({ref: "正面", "removed": "旧图"}), first["id"]))
    batches = []
    read = variants.library_forms

    def collect(ids):
        batches.append(set(ids))
        return read(ids)

    monkeypatch.setattr(variants, "library_forms", collect)
    url = f"/api/projects/{pid}/assets?scope=project"
    assert all(not row.get("library_forms") for row in c.get(url).json())
    assert not batches
    rows = {a["id"]: a for a in c.get(url + "&include_forms=true").json()}
    assert batches == [{aid, bid}]
    assert rows[bid]["library_forms"] == []
    assert not rows[aid]["ref_images"]
    assert rows[aid]["library_forms"] == [
        dict(id=first["id"], name="冬装", variant_type="outfit",
             ref_images=[ref], image_purposes={ref: "正面"}),
        dict(id=late["id"], name="春装", variant_type="outfit", ref_images=[], image_purposes={}),
    ]


def test_library_access_scope_and_kind(as_role, fresh_project, people):
    c = as_role("editor")
    pid = fresh_project()
    ids = []
    for owner in (pid, None, fresh_project()):
        aid = assets.create(owner, "scene", uuid4().hex, "", "")["id"]
        variants.create(asset_id=aid, variant_type="scene_view", name=f"夜景{aid}")
        ids.append(aid)
    url = f"/api/projects/{pid}/assets?include_forms=true"
    assert as_role("outsider").get(url).status_code == 404
    c.post(f"/api/projects/{pid}/members", json={"user_id": people["viewer"]["id"]})
    viewer = as_role("viewer")
    for scope, expected in (("project", ids[:1]), ("global", ids[1:2]), ("all", ids[:2])):
        rows = viewer.get(f"{url}&scope={scope}&kind=scene").json()
        assert {a["id"] for a in rows if a["id"] in ids} == set(expected)
        assert all(f["name"] != f"夜景{ids[2]}" for a in rows for f in a["library_forms"])
    assert viewer.get(url + "&scope=project&kind=prop").json() == []
    assert viewer.get(url + "&scope=unknown").status_code == 422


def test_image_sources_only_current_registered_copies(as_role, fresh_project):
    from tests.test_asset_studio import _image_job

    c = as_role("editor")
    pid = fresh_project()
    aid = assets.create(pid, "character", "试装", "", "")["id"]
    form = variants.create(asset_id=aid, variant_type="outfit", name="秋装")["id"]
    job, _ = _image_job(pid)
    path = f"{aid}/a.png"
    variants.add_image(form, path, source_job_id=job["id"])
    assets.record_candidate_import(aid, job["id"], form, 0, path)
    assets.record_candidate_import(aid, job["id"], 0, 1, path)
    url = f"/api/assets/{aid}"
    assert "image_sources" not in c.get(url).json()
    assert "image_sources" not in c.get(f"/api/projects/{pid}/assets?include_forms=true").json()[0]
    url += f"?source_project_id={pid}"
    assert c.get(url).json()["image_sources"] == [dict(
        path=path, job_id=job["id"], variant_id=form, artifact_index=0,
        model_code=job["model_code"], created_at=job["created_at"])]
    variants.remove_image(form, path)
    assert c.get(url).json()["image_sources"] == []


def test_global_image_sources_by_project_and_permission(as_role, fresh_project, monkeypatch):
    from repositories.users import users
    from tests.test_asset_studio import _image_job

    c = as_role("editor")
    a, b = fresh_project(), fresh_project()
    aid = assets.create(None, "scene", uuid4().hex, "", "")["id"]
    ids = []
    for pid in (a, b):
        job, _ = _image_job(pid)
        path = f"{aid}/{pid}.png"
        assets.add_image(aid, path)
        assets.record_candidate_import(aid, job["id"], 0, 0, path)
        ids.append(job["id"])
    url = f"/api/assets/{aid}?source_project_id={a}"
    assert [s["job_id"] for s in c.get(url).json()["image_sources"]] == ids[:1]
    assert as_role("outsider").get(url).status_code == 404
    read = users.permissions_for
    monkeypatch.setattr(users, "permissions_for", lambda u: set(read(u)) - {"job:read"})
    assert c.get(f"/api/assets/{aid}").status_code == 200
    assert c.get(url).status_code == 403


def test_append_receipts_survive_repeat_and_rollback(as_role, fresh_project, monkeypatch):
    from asset_studio_pkg import images
    from tests.test_asset_studio import _image_job

    c = as_role("editor")
    pid = fresh_project()
    aid = assets.create(pid, "prop", "同件追加", "", "")["id"]
    job, _ = _image_job(pid)
    url = f"/api/assets/{aid}"
    payload = {"job_id": job["id"], "artifact_index": 0}
    paths = {c.post(url + "/generated-images", json=payload).json()["path"] for _ in range(2)}
    assert len(paths) == 2
    result = c.get(url, params={"source_project_id": pid}).json()["image_sources"]
    assert len(result) == 2
    assert {s["path"] for s in result} == paths
    assert all(s["artifact_index"] == 0 and s["job_id"] == job["id"] for s in result)
    assert not assets.imported_candidate_paths(aid, job["id"], 0)
    other = fresh_project()
    assert c.get(url, params={"source_project_id": other}).status_code == 404

    def fail(*args):
        raise RuntimeError("receipt failure")

    monkeypatch.setattr(images, "record_import", fail)
    with pytest.raises(RuntimeError, match="receipt failure"):
        images.import_generated_image_tx(assets.get(aid), images.AssetImageImportIn(**payload))
    assert set(c.get(url).json()["ref_images"]) == paths
    assert {p.name for p in (images.FILES_DIR / str(aid)).iterdir()} == {p.split("/")[-1] for p in paths}
