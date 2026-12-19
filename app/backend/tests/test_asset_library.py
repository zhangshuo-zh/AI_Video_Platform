"""资产中心摘要与基础参考相互隔离，权限仍由父资产列表决定。"""
import json
from uuid import uuid4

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
