"""Pose transfer and foreground locks with a single multi-part identity and no model."""

import pytest
from PIL import Image, ImageChops

from services.training_pkg import pose_fit, prop_refine, training_images as images


def _detection(image, pose="draw"):
    return dict(
        pose=pose,
        mode="auto",
        proof=images.image_digest(image),
        axis=[[96, 100], [240, 100]],
        blade_width=20,
        width=image.width,
        height=image.height,
        parts=dict(
            guard=dict(point=[96, 100], state="found"),
            sheath=dict(point=[196, 100], state="found"),
            hanger=dict(point=[48, 40], state="found"),
        ),
    )


@pytest.fixture
def sword():
    image = Image.new("RGB", (300, 260), "#707070")
    ref = Image.new("RGB", (200, 200), "red")
    ref.paste("blue", (80, 10, 111, 78))
    ref.paste("lime", (130, 10, 150, 162))
    proof = images.image_digest(ref)
    stale = [(12, 16), (62, 16), (62, 44), (12, 44)]

    def layer(name, left, width, height, finish=False):
        corners = [(left, 10), (left + width, 10), (left + width, 10 + height), (left, 10 + height)]
        return dict(
            component=name,
            source=dict(ref="ref.png", corners=corners),
            target=stale,
            proof=proof,
            finish_only=finish,
        )

    spec = prop_refine.Recipe.model_validate(
        dict(
            original="another-frame.png",
            proof="a" * 64,
            points=[(7, 7), (89, 65)],
            preserve=[[(82, 82), (122, 122)]],
            seeds=[1],
            prompt="sword",
            denoise=0.2,
            layers=[
                layer("sheath", 130, 19, 151),
                layer("hilt", 20, 10, 40),
                layer("sheath", 80, 30, 67),
                layer("guard", 16, 52, 40),
                layer("pendant", 21, 10, 10),
                layer("sheath", 90, 14, 30, True),
            ],
        )
    )
    return image, ref, spec


def test_template_source_reused_new_axis_and_separate_mouth(sword):
    image, ref, spec = sword
    before = spec.model_dump()
    det = _detection(image)
    det["parts"]["sheath"]["axis"] = [[196, 100], [196, 198]]
    seen = []
    fit = pose_fit.build(image, det, spec, lambda key: seen.append(key) or ref)
    assert seen == ["ref.png"]
    assert spec.model_dump() == before
    assert fit.draft.getpixel((100, 99)) == (255, 0, 0)
    assert fit.draft.getpixel((196, 128)) == (0, 0, 255)
    assert fit.permission.getpixel((199, 182)) == 0  # No long sheath.
    assert fit.permission.getpixel((46, 40)) == 0  # No chain from the carrying pose.
    assert fit.permission.getpixel((145, 99)) == 0  # No bridge between the two islands.
    assert fit.permission.getpixel((224, 100)) == 0  # Independent scabbard angle.
    assert fit.permission.tobytes() == pose_fit.regions(image, det).permission.tobytes()
    # A second frame can face the opposite way, even with the same recipe.
    det["axis"][1] = [20, 100]
    rotated = pose_fit.build(image, det, spec, lambda _: ref)
    assert rotated.draft.getpixel((92, 99)) == (255, 0, 0)
    assert rotated.coverage.getpixel((100, 99)) == 0


@pytest.mark.parametrize("pose", ["hold", "swing"])
def test_never_mount_on_drawn_sword_even_if_detected(sword, pose):
    image, ref, spec = sword
    det = _detection(image, pose)
    plan = pose_fit.regions(image, det)
    assert set(plan.targets) == {"guard"}
    spec.layers = [layer for layer in spec.layers if layer.component == "guard"]
    fit = pose_fit.build(image, det, spec, lambda _: ref)
    assert fit.permission.crop((116, 0, 300, 260)).getbbox() is None
    assert fit.coverage.getpixel((48, 40)) == 0
    assert fit.permission.getpixel((96, 100)) == 255


@pytest.mark.parametrize("state", ["uncertain", "hidden", "absent"])
def test_no_guess_on_far_side_or_weak_evidence(sword, state):
    image, _, spec = sword
    det = _detection(image, "carry")
    det["parts"]["guard"]["state"] = det["parts"]["sheath"]["state"] = state
    plan = pose_fit.regions(image, det)
    assert plan.reason and not plan.targets and plan.permission.getbbox() is None
    with pytest.raises(ValueError, match="定位"):
        pose_fit.build(image, det, spec, lambda _: pytest.fail("No reference needed"))


def test_mouth_can_stand_alone_and_needs_a_short_source(sword):
    image, ref, spec = sword
    det = _detection(image)
    det["parts"]["guard"]["state"] = "hidden"
    det["axis"] = None
    assert not pose_fit.regions(image, det).targets
    det["parts"]["sheath"]["axis"] = [[196, 100], [208, 198]]
    assert set(pose_fit.regions(image, det).targets) == {"sheath"}
    spec.layers.pop(2)
    with pytest.raises(ValueError, match="短鞘口"):
        pose_fit.build(image, det, spec, lambda _: ref)


def test_hand_and_cuff_win_over_generation_and_metal(sword):
    image, ref, spec = sword
    image.paste((209, 147, 119), (50, 83, 150, 92))
    image.paste((26, 101, 59), (50, 108, 150, 119))
    image.paste((209, 147, 119), (97, 98, 102, 103))  # isolated warm engraving
    det = _detection(image)
    plan = pose_fit.regions(image, det)
    assert all(value > 0 for value in plan.protected.values())
    assert plan.hands.getpixel((100, 86)) and plan.sleeves.getpixel((100, 112))
    assert not ImageChops.multiply(plan.hands, plan.sleeves).getbbox()
    assert plan.permission.getpixel((100, 100))
    fit = pose_fit.build(image, det, spec, lambda _: ref)
    foreground = ImageChops.lighter(plan.hands, plan.sleeves)
    assert not ImageChops.multiply(foreground, fit.permission).getbbox()
    assert not ImageChops.multiply(foreground, fit.coverage).getbbox()
    for output in (fit.draft, fit.restore(Image.new("RGB", image.size, "white"))):
        difference = ImageChops.difference(image, output)
        assert difference.getbbox()
        assert not Image.composite(
            difference, Image.new("RGB", image.size), fit.permission.point(lambda v: 255 - v)
        ).getbbox()
        assert output.getpixel((100, 100)) == (255, 0, 0)


def test_fully_covered_or_out_of_frame_is_not_allowed(sword):
    image, _, _ = sword
    image.paste((210, 142, 120), (36, 38, 170, 177))
    det = _detection(image, "swing")
    plan = pose_fit.regions(image, det)
    assert plan.protected["hands"] and not plan.targets and not plan.permission.getbbox()
    det["parts"]["guard"]["point"] = [4, 8]
    assert not pose_fit.regions(image, det).targets
    det["parts"]["guard"]["point"] = [150, 198]
    det["axis"] = [[150, 198], [150, 198]]
    assert not pose_fit.regions(image, det).targets


def test_no_stale_coordinates_or_substituted_source(sword):
    image, ref, spec = sword
    det = _detection(image)
    ref.putpixel((0, 0), (1, 2, 3))
    with pytest.raises(ValueError, match="参考图"):
        pose_fit.build(image, det, spec, lambda _: ref)
    image.putpixel((0, 0), (1, 2, 3))
    with pytest.raises(ValueError, match="原图"):
        pose_fit.regions(image, det)


def test_bronze_relief_crossing_boundary_is_not_a_hand(sword):
    image, _, _ = sword
    # Shaded bronze reaches beyond the fitted crossbar but has no redder skin seed.
    image.paste((75, 61, 45), (85, 39, 111, 161))
    plan = pose_fit.regions(image, _detection(image, "swing"))
    assert plan.protected["hands"] == 0
    assert plan.permission.getpixel((93, 94))


def test_guard_can_shorten_without_widening_the_original_permission():
    quad = [(30, 80), (120, 80), (120, 140), (30, 140)]
    mask = Image.new("L", (150, 160), 255)
    box = (0, 0, *mask.size)
    assert pose_fit._compact_guard(quad, mask, box, mask.size) == quad
    mask.paste(0, (0, 0, 150, 78))
    before = mask.tobytes()
    adjusted = pose_fit._compact_guard(quad, mask, box, mask.size)
    assert 0 < adjusted[3][1] - adjusted[0][1] < 60
    assert mask.tobytes() == before
