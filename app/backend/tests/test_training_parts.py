"""Persistent prop references and point-assisted foreground protection."""

import json
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

import config
from services.training_pkg import prop_layers, prop_parts, repair_core as core, training_images
from tests.test_training_repair import candidate, choice, current, submit
from tests.test_training_storage import training as training
from tests.test_training_supplements import batch

BOX = [(46, 48), (140, 48), (140, 135), (46, 135)]


def picture():
    im = Image.new("RGB", (320, 256), (80, 29, 25))
    draw = ImageDraw.Draw(im)
    draw.rectangle((70, 0, 85, 210), fill=(166, 102, 77))
    draw.rectangle((105, 0, 120, 210), fill=(28, 88, 66))
    draw.rectangle((129, 50, 139, 110), fill=(166, 102, 77))
    return im


def layered(im):
    return core.Edit(
        proof=training_images.image_digest(im),
        target="sword",
        points=BOX,
        guide=dict(ref="1/x", points=BOX, lock=True),
        foreground=dict(hands=[(78, 60)], sleeves=[(112, 78)]),
    )


def test_foreground_is_an_original_pixel_lock():
    im = picture()
    edit = layered(im)
    reference = Image.new("RGB", im.size, "white")
    evidence = {}
    crop, noise = core.prepare(im, edit, reference, evidence=evidence)
    assert evidence["foreground"] and set(evidence["layers"]) == {"hands", "sleeves"}
    b, mask, covered = core.region(im.size, edit, im)
    assert covered == sum(evidence["layers"].values())
    result = core.merge(im, edit, crop, reference)
    stats = core.compare(im, result, edit, reference)
    assert stats["covered"] == covered and stats["layers"] == evidence["layers"]
    for point in [(78, 88), (112, 66)]:
        assert result.getpixel(point) == im.getpixel(point)
        x, y, u, v = core.context(im.size, b)
        assert noise.getpixel(
            (int((point[0] - x) * 640 / (u - x)), int((point[1] - y) * 640 / (v - y)))
        ) == (0, 0, 0)
        tampered = result.copy()
        tampered.putpixel(point, (1, 2, 3))
        with pytest.raises(ValueError, match="选区外"):
            core.compare(im, tampered, edit, reference)
    # A disconnected patch of matching colour is not a second hand.
    assert mask.getpixel((134 - b[0], 75 - b[1])) == 255 and result.getpixel((58, 80)) == (
        255,
        255,
        255,
    )


def test_manual_and_point_protection_union():
    im = picture()
    edit = layered(im).model_copy(update={"preserve": [[(65, 48), (85, 60)]]})
    layers = {}
    _, mask, n = core.region(im.size, edit, im, layers=layers)
    assert n == 21 * 13 + sum(prop_layers.counts(layers).values())
    assert mask.histogram()[255] + n == mask.width * mask.height


@pytest.mark.parametrize(
    "raw",
    [
        {},
        dict(hands=[[20, 10]], sleeves=[[20, 10]]),
        dict(sleeves=[[8, 10]], tolerance=72),
        dict(hands=[[4, i] for i in range(7)]),
    ],
)
def test_seed_input_limits(raw):
    with pytest.raises(ValueError):
        prop_layers.Foreground(**raw)


def test_red_lacquer_is_not_a_finger():
    im = Image.new("RGB", (220, 210), (88, 37, 34))
    ImageDraw.Draw(im).rectangle((65, 0, 88, 159), fill=(134, 85, 61))
    edit = core.Edit(
        proof=training_images.image_digest(im),
        points=BOX,
        target="sword",
        foreground=dict(hands=[(75, 74)], tolerance=43),
    )
    _, mask, n = core.region(im.size, edit, im)
    assert 24 * 88 <= n <= 26 * 88 and mask.getpixel((50, 40)) == 255


def test_foreground_refuses_empty_or_broad_selections():
    im = picture()
    edit = layered(im)
    with pytest.raises(ValueError, match="待修原图"):
        core.region(im.size, edit)
    for pt, reason in [((310, 220), "太远"), ((20, 55), "太远")]:
        fg = prop_layers.Foreground(hands=[pt])
        with pytest.raises(ValueError, match=reason):
            core.region(im.size, edit.model_copy(update=dict(foreground=fg)), im)
    with pytest.raises(ValueError, match="覆盖过多"):
        core.region(
            im.size,
            edit.model_copy(update=dict(foreground=prop_layers.Foreground(sleeves=[(80, 70)]))),
            Image.new("RGB", im.size, "green"),
        )
    big = Image.new("RGB", (2100, 2100))
    with pytest.raises(ValueError, match="范围过大"):
        core.region(big.size, edit.model_copy(update=dict(points=[(5, 5), (995, 995)])), big)


def test_partial_projection_span():
    source = prop_parts.Source(ref="1/image", corners=[(0, 0), (90, 0), (80, 100), (10, 100)])
    placement = prop_parts.placement(source, BOX, "hilt", (40, 90))
    assert placement["perspective"].source == [(4, 40), (86, 40), (81, 90), (9, 90)]
    for span in [(90, 10), (1, 12), (0, 110), (True, 60)]:
        with pytest.raises(ValueError):
            prop_parts.Binding(template=1, version=1, component="hilt", span=span)


def register(c, t, item, api):
    request = dict(
        proof=item["proof"],
        name="青玉",
        component="hilt",
        source=dict(ref=t.plan["samples"][0]["ref"], corners=BOX),
    )
    response = c.post(api + "/template", json=request)
    assert response.status_code == 200, response.text
    binding = response.json()
    return request, binding


def test_catalog_is_scoped_and_versioned(training, as_role, fresh_project):
    t = training
    other = fresh_project()
    with as_role("admin") as c:
        item, api, _ = candidate(c, t)
        request, b = register(c, t, item, api)
        endpoint = api + "/template"
        assert c.post(endpoint, json=request).status_code == 409
        assert c.post(
            endpoint.replace(t.api, f"/api/workbench/{other}/training"), json=request
        ).status_code in (403, 404, 409)
        assert (
            c.post(
                endpoint, json=dict(request, source=dict(ref="@current", corners=BOX))
            ).status_code
            == 409
        )
        update = dict(request, template=b["id"], version=1, component="pendant")
        assert c.post(endpoint, json=update).json()["version"] == 2
        assert c.post(endpoint, json=update).status_code == 409
        template = current(c, t)["templates"][0]
        assert template["version"] == 2 and set(template["parts"]) == {"pendant", "hilt"}
        for i, k in enumerate(["hilt", "pendant"]):
            req = dict(
                template=b["id"], version=2 + i, component=k, proof=item["proof"], action="remove"
            )
            assert c.post(endpoint, json=req).status_code == 200
        assert not current(c, t)["templates"]


def test_template_cannot_reveal_or_replace_holdout():
    data = [
        dict(
            id=5,
            asset=3,
            version=2,
            name="佩剑",
            parts=dict(hilt=dict(proof="a" * 64, source=dict(ref="3/hidden.png", corners=BOX))),
        )
    ]
    row = dict(asset_id=3, spec=dict(sources={"3/hidden.png": "a" * 64}, repair_refs={}))
    assert prop_parts.visible(data, row)[0]["parts"] == {"hilt": None}
    binding = prop_parts.Binding(template=5, version=2, component="hilt")
    with pytest.raises(ValueError, match="部件缺失"):
        prop_parts.resolve(data, row, binding)
    assert not prop_parts.visible(data, dict(row, asset_id=4))


def test_template_locate_import_and_review(training, as_role):
    t = training
    with as_role("admin") as c:
        f = BytesIO()
        im = picture()
        im.save(f, "PNG")
        res = c.post(
            t.api + "/supplements/import",
            data={"spec": json.dumps(batch(t))},
            files={"file": ("hero.png", f.getvalue())},
        )
        assert res.status_code == 201, res.text
        item = current(c, t)
        api = t.api + f"/supplements/{item['id']}/repair"
        req, b = register(c, t, item, api)
        spec = dict(
            mode="part",
            part=dict(template=b["id"], version=1, component="hilt"),
            target="sword",
            points=BOX,
            proof=item["proof"],
            foreground=dict(hands=[[77, 70]], sleeves=[[110, 80]]),
        )
        r = c.post(api + "/locate", json=spec)
        assert r.status_code == 200, r.text
        located = r.json()
        assert located["foreground"] and located["covered"] == sum(located["layers"].values())
        edit = core.Edit.model_validate(located["edit"])
        assert edit.guide.lock and edit.guide.ref == req["source"]["ref"]
        tampered = edit.model_dump(mode="json")
        tampered["guide"]["lock"] = False
        assert c.post(api + "/preview", json=tampered).status_code == 409
        tampered = edit.model_dump(mode="json")
        tampered["perspective"]["source"][0] = [0, 0]
        assert c.post(api + "/preview", json=tampered).status_code == 409
        guide = Image.open(config.FILES_DIR / edit.guide.ref).convert("RGB")
        out = core.merge(im, edit, Image.new("RGB", (640, 640), "yellow"), guide)
        bad = out.copy()
        bad.putpixel((77, 70), (9, 9, 9))
        assert submit(c, api, located["edit"], bad).status_code == 409
        assert submit(c, api, located["edit"], out).status_code == 201
        row = current(c, t)
        assert row["repair"]["stats"]["layers"] == located["layers"]
        assert row["repair"]["stats"]["locked"] == located["locked"] > 0
        assert c.post(api + "/review", json=choice(row)).status_code == 200
        assert current(c, t)["status"] == "pending" and current(c, t)["repair_count"] == 1


def test_version_and_file_drift_invalidate_placement(training, as_role):
    t = training
    with as_role("admin") as c:
        item, api, _ = candidate(c, t)
        req, b = register(c, t, item, api)
        spec = dict(
            mode="part",
            part=dict(template=b["id"], version=1, component="hilt"),
            target="sword",
            points=BOX,
            proof=item["proof"],
        )
        located = c.post(api + "/locate", json=spec).json()["edit"]
        update = dict(req, template=b["id"], version=1, component="guard")
        assert c.post(api + "/template", json=update).status_code == 200
        assert c.post(api + "/preview", json=located).status_code == 409
        spec["part"]["version"] = 2
        Image.new("RGB", (256, 256), "orange").save(config.FILES_DIR / req["source"]["ref"])
        assert c.post(api + "/locate", json=spec).status_code == 409
