"""Foreground exclusions, projective mapping, assisted axes and the real review boundary."""

import json
from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageDraw

import config
from services.training_pkg import (
    prop_axis,
    prop_fit,
    prop_geometry,
    repair_core as core,
    training_images as images,
)
from tests.test_training_repair import choice, current, submit
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch, decide


def sword(shift=0):
    image = Image.new("RGB", (440, 550), (42, 94, 76))
    draw = ImageDraw.Draw(image)
    draw.polygon([(215, 109), (241, 109), (206, 452), (180, 452)], fill=(12, 18, 19))
    draw.line((235, 43, 228, 119), fill=(91, 194, 128), width=15)
    draw.rectangle((199, 111, 255, 123), fill=(214, 162, 66))
    if shift:
        draw.rectangle((100, 55, 201, 244), fill=(135, 180, 122))
    return image


def test_automatic_axis_uses_image_edges():
    image = sword()
    axis = prop_axis.locate(image, [(227, 42), (201, 456)])
    assert 4.5 <= axis.angle <= 7.5 and axis.score > 0.5
    x, y = axis.point(0, axis.guard)
    assert abs(x - 228) < 7 and abs(y - 117) < 8
    with pytest.raises(ValueError, match="剑鞘"):
        prop_axis.locate(Image.new("RGB", image.size), [(230, 42), (195, 456)])
    with pytest.raises(ValueError, match="剑柄"):
        prop_axis.locate(image, [(100, 50), (105, 51)])


def test_inverse_transform_and_degenerate_quads():
    a = [(0, 0), (99, 0), (99, 99), (0, 99)]
    b = [(14, 15), (90, 8), (76, 78), (23, 67)]
    p, q, r, s, t, u, v, w = prop_geometry.coefficients(b, a)
    for (x, y), (x1, y1) in zip(b, a):
        assert (p * x + q * y + r) / (v * x + w * y + 1) == pytest.approx(x1)
        assert (s * x + t * y + u) / (v * x + w * y + 1) == pytest.approx(y1)
    im = Image.new("RGBA", (100, 100), "red")
    for points in (b[::-1], [b[1], b[0], *b[2:]], [b[0]] * 4, [*b[:3], (45, 120)]):
        with pytest.raises(ValueError):
            prop_geometry.project(
                im,
                prop_geometry.Perspective(source=a, target=points),
                (0, 0, 100, 100),
                (0, 0, 100, 100),
                im.size,
                im.size,
            )


def test_occlusion_is_enforced_on_mask_lock_and_import():
    original = sword(1)
    guide = Image.new("RGB", original.size, "orange")
    box = [(195, 92), (258, 92), (263, 135), (192, 135)]
    edit = core.Edit(
        proof=images.image_digest(original),
        points=box,
        target="sword",
        guide=dict(ref="1/ref", points=box, lock=True),
        perspective=dict(source=box, target=box),
        seam=True,
        preserve=[[(214, 128), (200, 98)], [(202, 100), (212, 100), (212, 122)]],
    )
    bounds, _, covered = core.region(original.size, edit)
    assert covered == 15 * 31
    crop, matte = core.prepare(original, edit, guide)
    x0, y0, x1, y1 = core.context(original.size, bounds)
    pixel = (int((207 - x0) * 640 / (x1 - x0)), int((111 - y0) * 640 / (y1 - y0)))
    assert matte.getpixel(pixel) == (0, 0, 0)
    result = core.merge(original, edit, crop, guide)
    assert (
        result.crop((200, 98, 215, 129)).tobytes() == original.crop((200, 98, 215, 129)).tobytes()
    )
    assert ImageChops.difference(result, original).getbbox()
    stats = core.compare(original, result, edit, guide)
    assert stats["covered"] == covered and stats["outside"] == 0 and stats["locked"] > 0
    result.putpixel((207, 111), (1, 2, 3))
    with pytest.raises(ValueError, match="选区外"):
        core.compare(original, result, edit, guide)
    for bad in [[(15, 15), (33, 70)], [(100, 50), (300, 160)], [(209, 98), (900, 100)]]:
        with pytest.raises(ValueError, match="遮挡保护"):
            core.region(original.size, edit.model_copy(update=dict(preserve=[bad])))


def test_sword_proposal_independent_reference_and_width():
    original, guide = sword(1), sword()
    line = [(236, 44), (192, 455)]
    body = prop_fit.Locate(
        proof=images.image_digest(original),
        target="sword",
        points=line,
        sleeve="left",
        guide=dict(ref="2/file", points=line, lock=True),
    )
    narrowed, measure, _ = prop_fit.propose(original, guide, body.model_copy(update={"width": 0.8}))
    fitted, _, _ = prop_fit.propose(original, guide, body.model_copy(update={"width": 1.2}))
    assert 4 < measure["source"]["angle"] < 8 and measure["target"]["guard"]
    assert fitted.perspective != narrowed.perspective and len(fitted.guide.points) > 4
    assert fitted.preserve and core.region(original.size, fitted)[2] > 0
    assert core.prepare(original, fitted, guide)[0].size == (640, 640)
    with pytest.raises(ValueError, match="直剑"):
        prop_fit.propose(original, guide, body.model_copy(update={"target": "other"}))


def test_locate_to_review_roundtrip(training, as_role, fresh_project):
    t = training
    other = fresh_project()
    _, b = t.plan["samples"]
    orig = sword(1)
    sword().save(config.FILES_DIR / b["ref"])
    raw = BytesIO()
    orig.save(raw, "PNG")
    with as_role("admin") as c:
        r = c.post(
            t.api + "/supplements/import",
            data={"spec": json.dumps(batch(t))},
            files={"file": ("sword.png", raw.getvalue())},
        )
        assert r.status_code == 201, r.text
        item = current(c, t)
        api = t.api + f"/supplements/{item['id']}/repair"
        locate = api + "/locate"
        points = [[236, 44], [192, 455]]
        guide = dict(ref=b["ref"], points=points, lock=True)
        spec = dict(
            proof=item["proof"],
            target="sword",
            points=points,
            guide=guide,
            sleeve="left",
            seam=True,
        )
        assert (
            c.post(locate.replace(t.api, f"/api/workbench/{other}/training"), json=spec).status_code
            == 409
        )
        assert c.post(locate, json=dict(spec, guide=dict(guide, ref="../bad"))).status_code == 409
        assert c.post(locate, json=dict(spec, proof="a" * 64)).status_code == 409
        assert c.post(locate, json=dict(spec, near=9)).status_code == 422
        r = c.post(locate, json=spec)
        assert r.status_code == 200, r.text
        proposal = r.json()
        assert proposal["mask"] and proposal["preview"] and proposal["covered"] > 0
        assert not current(c, t)["repair"]
        edit = core.Edit.model_validate(proposal["edit"])
        fixed = core.merge(orig, edit, Image.new("RGB", (640, 640), "green"), sword())
        assert submit(c, api, proposal["edit"], fixed).status_code == 201
        assert c.post(locate, json=spec).status_code == 409
        pending = current(c, t)
        assert pending["repair"]["stats"]["covered"] == proposal["covered"]
        assert c.post(api + "/review", json=choice(pending)).status_code == 200
        assert decide(c, t, item).status_code == 409
        assert decide(c, t, current(c, t)).status_code == 200


def test_four_corner_prop_and_stale_preservation():
    original = sword()
    box = [(130, 100), (230, 110), (213, 144), (125, 160)]
    body = prop_fit.Locate(
        mode="corners",
        target="pendant",
        points=box,
        proof=images.image_digest(original),
        guide=dict(ref="a/b", points=[(100, 100), (200, 100), (200, 200), (100, 200)], lock=True),
    )
    edit, stats, notes = prop_fit.propose(original, original, body)
    assert edit.perspective.target == box and not notes and not stats
    core.prepare(original, edit, original)
    with pytest.raises(ValueError, match="四个"):
        prop_fit.propose(original, original, body.model_copy(update=dict(points=box[:3])))
    with pytest.raises(ValueError, match="旧"):
        prop_fit.propose(original, original, body.model_copy(update=dict(preserve=[box])))


def test_reference_lock_downscale_filters_aliasing():
    # The fine print of a guard should become a midtone, not a sampling-phase-dependent stripe.
    piece = Image.new("RGBA", (240, 240), "white")
    draw = ImageDraw.Draw(piece)
    for x in range(2, 240, 4):
        draw.rectangle((x, 0, x + 1, 239), fill="black")
    frame = prop_geometry.Perspective(
        source=[(0, 0), (239, 0), (239, 239), (0, 239)], target=[(0, 0), (59, 0), (59, 59), (0, 59)]
    )
    args = piece, frame, (0, 0, 240, 240), (0, 0, 60, 60), (240, 240), (60, 60)
    raw = prop_geometry.project(*args)
    filtered = prop_geometry.project(*args, antialias=True)

    def spread(image):
        lo, hi = image.crop((5, 5, 55, 55)).getextrema()[0]
        return hi - lo

    assert spread(filtered) < 12 and spread(raw) > spread(filtered)


def test_neighbouring_edges_warn_even_if_primary_is_strong(monkeypatch):
    from dataclasses import replace

    image = sword()
    points = [(235, 43), (193, 452)]
    axis = replace(prop_axis.locate(image, points), score=0.99)
    shifted = replace(axis, x=axis.x + 18)
    monkeypatch.setattr(prop_axis, "locate", lambda im, pts: shifted if pts[0][0] < 235 else axis)
    assert prop_axis.unstable(image, points, axis)
    body = prop_fit.Locate(
        proof=images.image_digest(image),
        points=points,
        target="sword",
        guide=dict(ref="1/a", points=points),
    )
    _, _, notes = prop_fit.propose(image, image, body)
    assert any("待修图附近" in n for n in notes)
    monkeypatch.setattr(prop_axis, "locate", lambda *args: axis)
    assert not prop_axis.unstable(image, points, axis)


def test_every_protected_region_must_touch_the_original_mask():
    box = [(30, 20), (60, 70)]
    one = [(28, 25), (32, 30)]
    bounds, mask = core.selection((180, 180), box)
    assert prop_geometry.exclude(mask.copy(), bounds, (180, 180), [one, one]) == 18
    with pytest.raises(ValueError, match="未与重绘范围相交"):
        prop_geometry.exclude(mask, bounds, (180, 180), [one, [(10, 10), (23, 17)]])


def test_grid_shared_writer_and_replay(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools"))
    from training_repair_grid import prepare, replay, write_grid

    im = sword()
    im.save(tmp_path / "input.png")
    edit = core.Edit(
        target="sword",
        proof=images.image_digest(im),
        points=[(200, 100), (255, 136)],
        guide=dict(ref="@current", points=[(20, 140), (75, 176)]),
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([dict(key="s1", source="input.png", edit=edit.model_dump())]))
    rows = prepare(manifest, tmp_path / "grid")
    assert [r["key"] for r in rows] == ["s1-plain", "s1-weak", "s1-guided"]
    assert (tmp_path / "grid/input/compare-s1-ref.png").exists()

    def entry(mode):
        return ("s1", mode, "input.png", im, im, edit)

    args = [entry("a"), entry("b")]
    folder = tmp_path / "plans"
    write_grid(args, folder, "test")
    assert len(list((folder / "input").iterdir())) == 2
    for mode in ("a", "b"):
        Image.new("RGB", (640, 640), "orange").save(tmp_path / f"s1-{mode}.png")
    result = replay(folder / "test/cases.json", tmp_path, tmp_path, tmp_path / "replayed")
    assert len(result) == 2 and all(r["outside"] == 0 for r in result)
    with pytest.raises(ValueError, match="重复"):
        write_grid([args[0], args[0]], folder, "invalid")
