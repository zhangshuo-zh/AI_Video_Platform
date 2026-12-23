"""Analytic geometry fixtures only. No project footage or services required."""

from math import dist

import pytest
from PIL import Image, ImageDraw, ImageOps

from services.training_pkg.pose_mount import mount

pytest.importorskip("cv2")


def carry(guard=True, belt=True, shade="black"):
    image = Image.new("RGB", (480, 640), (65, 102, 72))
    p = ImageDraw.Draw(image)
    if belt:
        p.rectangle((201, 242, 285, 264), fill=(8, 28, 20))
    p.line((252, 228, 220, 292), fill=(45, 133, 98), width=10)
    p.line((220, 292, 102, 528), fill=shade, width=18)
    if guard:
        p.line((202, 283, 238, 301), fill=(230, 170, 58), width=10)
    return image


@pytest.mark.parametrize("mirrored", [True, False])
def test_guard_shaft_and_independent_belt_crossing(mirrored):
    image = carry()
    data = mount(ImageOps.mirror(image) if mirrored else image, "carry")
    guard, tip = data["axis"]
    assert dist(guard, [259 if mirrored else 220, 292]) < 5
    assert dist(tip, [377 if mirrored else 102, 528]) < 6
    assert data["guard"]["point"] == guard
    assert data["sheath"]["axis"][1] == tip
    assert data["sheath"]["point"][1] > guard[1]
    assert dist(data["hanger"]["point"], [240, 253]) < 6
    assert data["hanger"]["state"] == "uncertain"


def test_require_wings_dark_sheath_and_belt():
    for img in (carry(guard=False), carry(belt=False), carry(shade="white")):
        assert not mount(img, "carry")
    assert not mount(carry(), "swing")


def test_detached_mount_is_only_a_hint_and_needs_separate_metal_and_lacquer():
    image = Image.new("RGB", (400, 480))
    p = ImageDraw.Draw(image)
    p.line((144, 365, 120, 420), fill=(114, 42, 22), width=12)
    p.ellipse((144, 330, 152, 338), fill=(25, 142, 107))
    p.ellipse((136, 356, 152, 372), fill=(25, 142, 107))
    assert not mount(image, "swing")
    p.rectangle((138, 346, 150, 351), fill=(164, 123, 41))
    data = mount(image, "swing")
    assert list(data) == ["hanger"]
    assert data["hanger"]["state"] == "uncertain"
    assert dist(data["hanger"]["point"], [148, 334]) < 2
