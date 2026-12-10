import json

import pytest
from PIL import Image

from config import FILES_DIR
from db import get_conn


def create_asset(client, project, kind="character"):
    response = client.post(f"/api/projects/{project}/assets", json={"kind": kind, "name": "拼版测试"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def seed_views(asset_id, slots, variant_id=None):
    folder = FILES_DIR / str(asset_id)
    folder.mkdir(parents=True, exist_ok=True)
    purposes = {}
    for index, (purpose, size, color) in enumerate(slots):
        path = f"{asset_id}/{index}.png"
        Image.new("RGBA", size, color).save(FILES_DIR / path)
        purposes[path] = purpose
    table = "asset" if variant_id is None else "asset_variant"
    with get_conn() as conn:
        conn.execute(f"UPDATE {table} SET ref_images=?, image_purposes=? WHERE id=?",
                     (json.dumps(list(purposes)), json.dumps(purposes), variant_id or asset_id))
    return purposes


@pytest.mark.parametrize("side,back", [("侧面90°", "背面180°"), ("侧面", "背面"), ("侧面细节", "背面细节")])
def test_three_views(as_role, fresh_project, side, back):
    editor = as_role("editor")
    asset = create_asset(editor, fresh_project())
    original = seed_views(asset, [(back, (10, 10), "blue"), ("封面定妆", (20, 10), "red"),
                                  (side, (5, 10), (0, 255, 0, 128))])
    res = editor.post(f"/api/assets/{asset}/compose-turnaround")
    assert res.status_code == 200, res.text
    path = res.json()["path"]
    assert res.json()["ref_images"] == [*original, path]
    with Image.open(FILES_DIR / path) as im:
        assert (im.format, im.size) == ("PNG", (1536, 864))
        assert im.getpixel((0, 303)) == (255, 255, 255)
        assert im.getpixel((0, 304)) == (255, 0, 0)
        assert im.getpixel((511, 559)) == (255, 0, 0)
        assert im.getpixel((768, 432)) == (127, 255, 127)
        assert im.getpixel((1152, 304)) == (0, 0, 255)
        assert im.getpixel((1151, 304)) == (255, 255, 255)
    assert all((FILES_DIR / ref).is_file() for ref in original)
    assert editor.get(f"/api/assets/{asset}").json()["image_purposes"] == {**original, path: "三视图"}


@pytest.mark.parametrize("second", ["侧面90°", "背面细节"])
def test_two_variant_views(as_role, fresh_project, second):
    editor = as_role("editor")
    project = fresh_project()
    asset = create_asset(editor, project)
    variant = editor.post(f"/api/assets/{asset}/variants", json={"name": "冬装", "variant_type": "outfit"}).json()["id"]
    sources = seed_views(asset, [("", (10, 10), "red"), (second, (10, 10), "blue")], variant)
    other = create_asset(editor, fresh_project())
    assert editor.post(f"/api/assets/{other}/compose-turnaround", json={"variant_id": variant}).status_code == 404
    res = editor.post(f"/api/assets/{asset}/compose-turnaround", json={"variant_id": variant})
    assert res.status_code == 200, res.text
    path = res.json()["path"]
    with Image.open(FILES_DIR / path) as im:
        assert im.getpixel((384, 432)) == (255, 0, 0)
        assert im.getpixel((1152, 432)) == (0, 0, 255)
    assert not editor.get(f"/api/assets/{asset}").json()["ref_images"]
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM asset_variant WHERE id=?", (variant,)).fetchone()
    assert json.loads(row["ref_images"]) == [*sources, path]
    assert json.loads(row["image_purposes"]) == {**sources, path: "三视图"}


def test_invalid_and_forbidden(as_role, fresh_project):
    editor = as_role("editor")
    project = fresh_project()
    prop = create_asset(editor, project, "prop")
    assert editor.post(f"/api/assets/{prop}/compose-turnaround").status_code == 422
    asset = create_asset(editor, project)
    url = f"/api/assets/{asset}/compose-turnaround"
    seed_views(asset, [("侧面", (4, 4), "red"), ("背面", (4, 4), "blue")])
    assert as_role("viewer").post(url).status_code == 403
    assert as_role("outsider").post(url).status_code in (403, 404)
    res = editor.post(url)
    assert res.status_code == 422
    assert "至少两张" in res.json()["detail"]
    refs = seed_views(asset, [("封面定妆", (4, 4), "red"), ("侧面", (4, 4), "blue")])
    (FILES_DIR / next(iter(refs))).write_bytes(b"invalid")
    assert editor.post(url).status_code == 422
    assert editor.get(f"/api/assets/{asset}").json()["ref_images"] == list(refs)


@pytest.mark.parametrize("slots,missing", [
    (["封面定妆", "侧面90°", "背面180°"], "面部特写"),
    (["封面定妆", "侧面90°", "背面细节"], "面部特写"),
    (["封面定妆", "侧面90°", "面部特写"], "背面180°"),
    (["侧面90°", "背面180°", "面部特写"], "封面定妆"),
])
def test_missing_slots(as_role, fresh_project, slots, missing):
    editor = as_role("editor")
    project = fresh_project()
    asset = create_asset(editor, project)
    seed_views(asset, [(slot, (4, 4), "white") for slot in slots])
    data = editor.get(f"/api/projects/{project}/assets/character-qa").json()
    assert [i["purpose"] for i in data["items"][0]["issues"] if i["code"] == "missing_slots"] == [missing]


def test_registration_failure_removes_sheet(as_role, fresh_project, monkeypatch):
    from asset_studio_pkg.images import compose_character_turnaround
    from services import asset_media

    editor = as_role("editor")
    asset = create_asset(editor, fresh_project())
    refs = seed_views(asset, [("封面定妆", (4, 4), "red"), ("侧面", (4, 4), "blue")])

    def fail_registration(*args):
        raise RuntimeError("登记失败")

    monkeypatch.setattr(asset_media, "set_image_purpose", fail_registration)
    with pytest.raises(RuntimeError, match="登记失败"):
        compose_character_turnaround(asset)
    assert editor.get(f"/api/assets/{asset}").json()["ref_images"] == list(refs)
    assert set((FILES_DIR / str(asset)).iterdir()) == {FILES_DIR / ref for ref in refs}


def test_auto_compose_after_three_views_imported(as_role, fresh_project):
    from asset_studio_pkg.images import _maybe_auto_compose_turnaround

    editor = as_role("editor")
    project = fresh_project()
    asset = create_asset(editor, project)
    seed_views(asset, [("封面定妆", (10, 10), "red"), ("侧面90°", (10, 10), "green")])
    asset_row = editor.get(f"/api/assets/{asset}").json()
    _maybe_auto_compose_turnaround(asset_row, None, "侧面90°")
    assert "三视图" not in editor.get(f"/api/assets/{asset}").json()["image_purposes"].values()

    seed_views(asset, [("封面定妆", (10, 10), "red"), ("侧面90°", (10, 10), "green"), ("背面180°", (10, 10), "blue")])
    asset_row = editor.get(f"/api/assets/{asset}").json()
    _maybe_auto_compose_turnaround(asset_row, None, "背面180°")
    purposes = editor.get(f"/api/assets/{asset}").json()["image_purposes"]
    assert list(purposes.values()).count("三视图") == 1
