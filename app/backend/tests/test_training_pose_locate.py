"""Real pixels, but no project files or inference dependency."""

import base64
import hashlib
from io import BytesIO
import json
from math import dist
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
import pytest

from services.training_pkg import pose_locate, training_images as images, prop_refine


def sample():
    im = Image.new("RGB", (380, 288), "#192a3d")
    draw = ImageDraw.Draw(im)
    draw.rectangle((28, 102, 82, 182), fill="#d88562")
    draw.rectangle((82, 110, 109, 176), fill="#ceac52")
    draw.rectangle((110, 134, 235, 153), fill="#d8deeb")
    draw.rectangle((236, 130, 367, 157), fill="#483128")
    draw.rectangle((270, 122, 329, 163), fill="#dc886c")
    return im


def detect(im, pose="draw", hints=None):
    pytest.importorskip("cv2")
    return pose_locate.locate(im, pose, "left", "right", hints)


@pytest.mark.parametrize(
    "transform", [lambda a: a, ImageOps.mirror, lambda a: a.transpose(Image.Transpose.ROTATE_90)]
)
def test_rotated_and_reversed_blades(transform):
    im = sample()
    actual = detect(transform(im))
    for name, point in [("guard", (96, 144)), ("sheath", (235, 144))]:
        marker = Image.new("L", im.size)
        marker.putpixel(point, 255)
        target = transform(marker).getbbox()[:2]
        part = actual["parts"][name]
        assert part["state"] == "found" and dist(part["point"], target) < 6
    assert actual["parts"]["hanger"]["state"] != "found"


def test_axis_correction_rechecks_grip_and_forbids_sheath_on_swing():
    im = sample()
    manual = detect(im, "swing", [[98, 143], [239, 143]])
    assert manual["mode"] == "guided" and manual["axis"][0] == [98, 143]
    assert manual["parts"]["sheath"]["point"] is None
    assert not detect(im, hints=[[96, 142], [31, 142]])["axis"]
    assert not detect(Image.new("RGB", im.size, "white"), hints=[[96, 143], [201, 143]])["axis"]
    # A short line detached from the other hand may be a collar touching skin.
    collar = im.copy()
    collar.paste("#192a3d", (236, 0, 380, 288))
    assert detect(collar)["axis"] is None
    assert detect(collar, hints=[[98, 143], [221, 143]])["axis"]
    im.paste("#192a3d", (0, 0, 83, 288))
    assert not detect(im)["axis"]


def test_hints_checked_before_far_profile_skip():
    for value in [
        [],
        [[0, 1]],
        [[0, 0], [True, 222]],
        [[0, 0], [11, 1]],
        [[0, 0], [1, 288]],
        [[1.2, 2], [210, 200]],
    ]:
        with pytest.raises(ValueError, match="两点"):
            pose_locate.locate(sample(), "carry", "left", "right", value)
    result = pose_locate.locate(sample(), "carry", "left", "right", [[98, 144], [218, 144]])
    assert result["axis"] is None and all(p["state"] == "hidden" for p in result["parts"].values())


def test_api(as_role, fresh_project):
    key = fresh_project()
    url = f"/api/workbench/{key}/training/prop-locate"
    raw = BytesIO()
    sample().save(raw, "PNG")
    files = {"file": ("sword.png", raw.getvalue())}
    form = dict(side="left", hip="right", pose="carry")
    with as_role("viewer") as c:
        assert c.post(url, data=form, files=files).status_code == 403
    with as_role("admin") as c:
        for wrong, status in [
            (dict(pose="bad"), 422),
            (dict(hip="x"), 422),
            (dict(hints="null"), 409),
            (dict(hints="["), 409),
        ]:
            assert c.post(url, data=dict(form, **wrong), files=files).status_code == status
        res = c.post(url, data=form, files=files).json()
        assert res["status"] == "abstain" and res["mask"] is None
        assert Image.open(BytesIO(base64.b64decode(res["overlay"]))).size == sample().size
        assert (
            c.post(url.replace(f"/{key}/", "/9999999/"), data=form, files=files).status_code == 404
        )


def test_ready_binary():
    pytest.importorskip("cv2")
    f = BytesIO()
    sample().save(f, "PNG")
    f.seek(0)
    result = pose_locate.inspect(f, "draw", "left", "right", None)
    assert result["status"] == "review"
    mask = Image.open(BytesIO(base64.b64decode(result["mask"])))
    assert mask.mode == "L" and set(mask.get_flattened_data()) == {0, 255}
    assert mask.getpixel((100, 144)) == 255 and mask.getpixel((165, 144)) == 0


def test_batch_verifies_template_and_bound_receipt(monkeypatch, tmp_path):
    pytest.importorskip("cv2")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools"))
    from training_pose_refine import run

    ref = Image.new("RGB", (300, 300), "gold")
    ref.save(tmp_path / "ref.png")
    sample().save(tmp_path / "frame.png")
    corners = [(40, 30), (140, 30), (140, 100), (40, 100)]
    spec = prop_refine.Recipe.model_validate(
        dict(
            original="unused.png",
            proof="0" * 64,
            points=[[1, 1], [70, 98]],
            seeds=[123],
            prompt="guard",
            denoise=0.2,
            layers=[
                dict(
                    component="guard",
                    proof=images.image_digest(ref),
                    source=dict(ref="ref.png", corners=corners),
                    target=corners,
                )
            ],
        )
    )
    template = tmp_path / "template.json"
    template.write_text(spec.model_dump_json())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            [
                dict(key=p, pose=p, source="frame.png", side="left", hip="right")
                for p in ("carry", "swing")
            ]
        )
    )
    dest = tmp_path / "plan"
    records = run(manifest, template, dest)
    assert [r["status"] for r in records] == ["abstain", "review"]
    record = tmp_path / "ui.json"
    located = json.loads((dest / "swing" / "locate.json").read_text())
    manifest.write_text(json.dumps([dict(key="swing", source="frame.png", record=record.name)]))
    record.write_text(json.dumps(dict(located, proof="0" * 64)))
    with pytest.raises(ValueError, match="过期"):
        run(manifest, template, tmp_path / "stale")
    record.write_text(json.dumps(dict(located, source={"file": "other.png"}, hints=None)))
    (case,) = json.loads((dest / "cases.json").read_text())
    patch = tmp_path / "swing.png"
    Image.new("RGB", (640, 640), "blue").save(patch)
    receipt = tmp_path / "swing.json"
    receipt.write_text(
        json.dumps(dict(case, sha256=hashlib.sha256(patch.read_bytes()).hexdigest()))
    )
    replay = run(manifest, template, tmp_path / "checked", results=tmp_path)
    assert (
        replay[0]["restored"]["outside_changed"] == 0
        and replay[0]["restored"]["inside_changed"] > 0
    )
    receipt.write_text(json.dumps(dict(case, recipe="other")))
    with pytest.raises(ValueError, match="回执"):
        run(manifest, template, tmp_path / "bad", results=tmp_path)
