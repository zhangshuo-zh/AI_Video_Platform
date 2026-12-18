"""多镜设计、格号、原始帧保护、跨集边界与文件补偿。"""
import json
from contextlib import ExitStack
from io import BytesIO
from threading import BoundedSemaphore

import pytest
from fastapi import HTTPException
from PIL import Image

from config import FILES_DIR
from repositories.content import episodes, shots
from services import keyframe_board
from shot_frame_store import publish_frame
from tests.test_shots import _asset, _episode, _shot

COLORS = [(200, 0, 0), (0, 200, 0), (0, 0, 200), (255, 220, 0)]


def _image():
    image = Image.new("RGB", (129, 101))
    for i, color in enumerate(COLORS):
        x, y = i % 2 * 64, i // 2 * 50
        image.paste(color, (x, y, x + 65, y + 51))
    data = BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def _upload(client, eid, plan, image=None, **extra):
    payload = {"width": 129, "height": 101, **plan, **extra}
    return client.post(f"/api/episodes/{eid}/keyframe-board",
                       data={"plan": json.dumps(payload)},
                       files={"file": ("board.png", _image() if image is None else image)})


@pytest.fixture
def design(as_role, fresh_project):
    client = as_role("editor")
    pid, eid = _episode(fresh_project)
    asset_id = _asset(client, pid, "铜钥匙", "prop")
    rows = [_shot(client, eid, asset_ids=[asset_id]) for _ in COLORS]
    plan = {"version": 0, "guide": "雨夜旧码头", "columns": 2, "rows": 2, "inset": 1,
            "targets": [{"shot_id": s["id"], "expected_revision": s["revision"], "seq": s["seq"],
                         "cell": i, "direction": "右手持钥匙"} for i, s in enumerate(rows)]}
    return client, pid, eid, plan


def test_saved_guide_and_import_survive_reload_preserve_other_references(design):
    client, pid, eid, plan = design
    guide = f"/api/episodes/{eid}/keyframe-guide"
    assert client.get(guide).json() == {"version": 0, "targets": []}
    saved = client.put(guide, json=plan)
    assert saved.status_code == 200, saved.text
    assert saved.json() == client.get(guide).json()
    assert saved.json()["version"] == 1
    assert saved.json()["targets"][0]["direction"] == "右手持钥匙"
    assert client.put(guide, json=plan).status_code == 409
    assert _upload(client, eid, plan).status_code == 409
    plan = saved.json()
    first, second = plan["targets"][:2]
    first["cell"], second["cell"] = second["cell"], first["cell"]
    before = shots.set_frame_image(first["shot_id"], last_frame_image=f"shots/{pid}/tail.png")
    first["expected_revision"] = before["revision"]
    result = _upload(client, eid, plan)
    assert result.status_code == 200, result.text
    assert result.json()["version"] == 2
    dirs = set()
    for frame, target in zip(result.json()["frames"], plan["targets"], strict=True):
        sid = frame["shot_id"]
        shot = shots.get(sid)
        rel = shot["first_frame_image"]
        assert sid == target["shot_id"] and rel == frame["first_frame_image"]
        assert target["expected_revision"] + 1 == shot["revision"] == frame["revision"]
        assert rel.startswith(f"shots/{pid}/")
        assert client.get("/files/" + rel).status_code == 200
        dirs.add(rel)
        cell = target["cell"]
        with Image.open(FILES_DIR / rel) as image:
            assert image.size == (62, 48)
            assert image.getpixel((0, 0)) == image.getpixel((image.width - 1, image.height - 1)) == COLORS[cell]
    assert len(dirs) == 4
    after = shots.get(first["shot_id"])
    assert after["last_frame_image"] == before["last_frame_image"]
    assert after["asset_ids"] == before["asset_ids"]
    assert _upload(client, eid, plan).status_code == 409
    latest = client.get(guide).json()
    assert latest["version"] == 2
    assert latest["targets"][0]["expected_revision"] == after["revision"]
    assert _upload(client, eid, latest).status_code == 409
    latest["targets"] = [dict(latest["targets"][0], replace=True)]
    assert _upload(client, eid, latest).status_code == 200
    assert not client.get(guide).json()["targets"][0]["replace"]
    assert all((FILES_DIR / rel).exists() for rel in dirs)
    assert shots.get(first["shot_id"])["first_frame_image"] not in dirs


def test_access_and_cross_episode(as_role, design):
    client, pid, eid, plan = design
    outsider = as_role("outsider")
    guide = f"/api/episodes/{eid}/keyframe-guide"
    assert outsider.get(guide).status_code == 404
    assert outsider.put(guide, json=plan).status_code == 404
    assert _upload(outsider, eid, plan).status_code == 404
    assert _upload(as_role("viewer"), eid, plan).status_code == 403
    other = episodes.create(pid, "另一个单元")
    plan["targets"][0]["shot_id"] = _shot(client, other["id"])["id"]
    assert _upload(client, eid, plan).status_code == 409
    assert client.put(guide, json=plan).status_code == 409


def test_exif_orientation_precedes_asymmetric_cropping(design):
    client, _, eid, plan = design
    with Image.open(BytesIO(_image())) as source:
        data = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        source.save(data, format="PNG", exif=exif)
    result = _upload(client, eid, plan, data.getvalue(), width=101, height=129, inset_y=4)
    assert result.status_code == 200, result.text
    for frame, color in zip(result.json()["frames"], [2, 0, 3, 1], strict=True):
        with Image.open(FILES_DIR / frame["first_frame_image"]) as tile:
            assert tile.size == (48, 56)
            assert tile.getpixel((10, 10)) == COLORS[color]
            assert 274 not in tile.getexif()


def test_directory_symlink_is_not_a_frame_destination(design, tmp_path):
    client, pid, eid, plan = design
    directory = FILES_DIR / "shots" / str(pid)
    directory.parent.mkdir(parents=True, exist_ok=True)
    directory.symlink_to(tmp_path, target_is_directory=True)
    try:
        assert _upload(client, eid, plan).status_code == 409
        assert not list(tmp_path.iterdir())
    finally:
        directory.unlink()


def test_decode_resource_limit_and_release_on_error(design, monkeypatch):
    client, _, eid, plan = design
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(keyframe_board, "_decode_slots", slots)
    with slots:
        assert _upload(client, eid, plan).status_code == 429
    assert _upload(client, eid, plan, b"unreadable").status_code == 422
    assert _upload(client, eid, plan).status_code == 200


@pytest.mark.parametrize("invalid", ["duplicate-cell", "duplicate-shot", "empty", "overflow",
                                     "padding", "dimensions", "garbage", "motion"])
def test_bad_board_is_rejected(design, invalid):
    client, pid, eid, plan = design
    extra = {}
    image = None
    if invalid == "duplicate-cell":
        plan["targets"][1]["cell"] = 0
    elif invalid == "duplicate-shot":
        plan["targets"][1]["shot_id"] = plan["targets"][0]["shot_id"]
    elif invalid == "empty":
        plan["targets"] = []
    elif invalid == "overflow":
        plan["columns"] = 1
    elif invalid == "padding":
        plan["inset"] = 10
    elif invalid == "dimensions":
        extra["width"] = 128
    elif invalid == "garbage":
        image = b"bad"
    elif invalid == "motion":
        data = BytesIO()
        frame = Image.new("RGB", (129, 101))
        frame.save(data, format="PNG", save_all=True, append_images=[Image.new("RGB", frame.size, "red")])
        image = data.getvalue()
    assert _upload(client, eid, plan, image, **extra).status_code == 422
    assert not list((FILES_DIR / "shots" / str(pid)).glob("*.png"))


@pytest.mark.parametrize("change", ["seq", "revision", "guide", "access"])
def test_recheck_under_write_lock(design, change, monkeypatch):
    client, pid, eid, plan = design
    original = keyframe_board._slice_board
    ids = [t["shot_id"] for t in plan["targets"]]

    def race(*args):
        result = original(*args)
        if change == "seq":
            shots.reorder(eid, ids[::-1])
        elif change == "revision":
            shots.set_frame_image(ids[0], last_frame_image=f"shots/{pid}/end.png")
        elif change == "guide":
            episodes.set_keyframe_guide(eid, dict(plan, version=1))
        elif change == "access":
            def refused(*args):
                raise HTTPException(403, "权限已撤销")
            monkeypatch.setattr(keyframe_board.access, "recheck_permission", refused)
        return result

    monkeypatch.setattr(keyframe_board, "_slice_board", race)
    assert _upload(client, eid, plan).status_code == (403 if change == "access" else 409)
    assert not any(shots.get(sid)["first_frame_image"] for sid in ids)
    assert not list((FILES_DIR / "shots" / str(pid)).glob("*.png"))


def test_rollback_all_new_files_and_shot_revisions(design, monkeypatch):
    client, pid, eid, plan = design
    original = shots.set_frame_image

    def fail_third(sid, **kwargs):
        return None if sid == plan["targets"][2]["shot_id"] else original(sid, **kwargs)

    monkeypatch.setattr(shots, "set_frame_image", fail_third)
    assert _upload(client, eid, plan).status_code == 409
    assert not list((FILES_DIR / "shots" / str(pid)).glob("*.png"))
    assert keyframe_board.current_guide(eid)["version"] == 0
    for target in plan["targets"]:
        shot = shots.get(target["shot_id"])
        assert not shot["first_frame_image"]
        assert shot["revision"] == target["expected_revision"]


def test_named_frame_reuse_and_collision_protection(design):
    _, pid, _, _ = design
    staged = FILES_DIR / "staged-board.png"
    staged.write_bytes(_image())
    name = "a" * 64 + ".png"
    with ExitStack() as rollback:
        rel = publish_frame(staged, pid, rollback, name=name)
        with ExitStack() as second:
            assert publish_frame(staged, pid, second, name=name) == rel
        assert (FILES_DIR / rel).is_file()
        staged.unlink()
        staged.write_bytes(b"conflict")
        with pytest.raises(HTTPException) as exc:
            publish_frame(staged, pid, rollback, name=name)
        assert exc.value.status_code == 409
        with pytest.raises(ValueError):
            publish_frame(staged, pid, rollback, name="../" + name)
    assert not (FILES_DIR / rel).exists()
