"""Conservative near-hip guard and independent belt fitting cues for a sheathed sword."""

from __future__ import annotations

from math import hypot

from prop_motion.fittings import jade
from . import prop_axis


def _dark(image, axis):
    """Require a dark shaft with two persistent shoulders and a transverse highlight."""
    strip = prop_axis._strip(image, axis.point(0, 0), axis.point(0, prop_axis.LENGTH))
    pixels = strip.convert("L").load()
    width = axis.width

    def at(k, y):
        return pixels[prop_axis.MID + round(k * width), prop_axis.TOP + y]

    def flank(y):
        center = sum(at(k, y) for k in (-0.23, 0, 0.23)) / 3
        return min(at(-0.8, y), at(0.8, y)) - center

    support = sorted(flank(y) for y in range(144, 320, 4))
    wing = []
    for k in (-0.48, 0.48):
        center = axis.guard
        wing.append(
            sum(
                at(k, center + i) - (at(k, center + i + 14) + at(k, center + i - 14)) / 2
                for i in range(-3, 4)
            )
            / 7
        )
    crest = sum(at(0, axis.guard + i) for i in range(-3, 4)) / 7
    shaft = sum(at(0, y) for y in range(144, 320, 4)) / len(support)
    if support[len(support) // 5] >= 14 and min(wing) > 4 and max(wing) > 15 and crest > shaft + 33:
        return support[len(support) // 2] + min(wing)
    return 0


def _belt(axis, edges):
    """Look for interrupted belt lines on either side of the hilt above the guard."""
    x, y = axis.point(0, axis.guard)
    width = axis.width * hypot(axis.dx, axis.dy)
    bands: dict[int, list[float]] = {-1: [], 1: []}
    for a, b, u, v in edges:
        cy = (b + v) / 2
        if not (width < y - cy < 4 * width and abs(a - u) > width * 0.6):
            continue
        tx = x + (cy - y) * axis.dx / axis.dy
        distance = ((a + u) / 2 - tx) / width
        if 0.25 <= abs(distance) <= 2.8:
            bands[1 if distance > 0 else -1].append(cy)
    if not bands[-1] or not bands[1]:
        return None
    top, bottom = min(bands[-1] + bands[1]), max(bands[-1] + bands[1])
    if not 0.55 * width <= bottom - top <= 2.7 * width:
        return None
    cy = (top + bottom) / 2
    return (x + (cy - y) * axis.dx / axis.dy, cy)


def _axes(cv, rgb, image):
    lines = cv.createLineSegmentDetector(0).detect(cv.cvtColor(rgb, cv.COLOR_RGB2GRAY))[0]
    if lines is None:
        return
    h = image.height
    seeds = []
    edges = []
    for x, y, u, v in lines.reshape(-1, 4).tolist():
        if y > v:
            x, y, u, v = u, v, x, y
        dx, dy = u - x, v - y
        size = hypot(dx, dy)
        if dy < 0.2 * abs(dx):
            edges.append((x, y, u, v))
        # Near-vertical clothing seams often satisfy an edge pair, even on both sides.
        if (
            0.2 * h <= size <= 0.6 * h
            and 0.25 * h < y < 0.6 * h
            and v > h * 0.63
            and 0.73 * size < dy < 0.99 * size
        ):
            seeds.append((size, x, y, dx, dy))
    for _, x, y, dx, dy in sorted(seeds, reverse=True)[:8]:
        for k in (-0.04, 0.04):
            a, b = x + k * dy, y - k * dx
            points = [(round(a - dx * 0.3), round(b - dy * 0.3)), (round(a + dx), round(b + dy))]
            try:
                axis = prop_axis.locate(image, points)
                if axis.score < 0.66:
                    continue
                strength = _dark(image, axis)
            except ValueError:
                continue
            if strength and (belt := _belt(axis, edges)):
                yield strength, axis, belt


def mount(image, pose):
    """Only use a visible scabbard to orient the guard in the carry pose."""
    try:
        import cv2 as cv
        import numpy as np
    except ImportError:
        return {}
    scaled = image.copy()
    scaled.thumbnail((896, 768))
    scale = image.height / scaled.height
    scaled = scaled.convert("RGB")
    rgb = np.asarray(scaled)

    def pt(p):
        return [round(p[0] * image.width / scaled.width), round(p[1] * scale)]

    result = {}
    belt = jade(cv, np, rgb)
    if belt:
        result["hanger"] = dict(
            state="uncertain", point=pt(belt), note="玉饰与漆鞘相接，需复核腰带挂点，不替换"
        )
    if pose != "carry":
        return result
    axes = sorted(_axes(cv, rgb, scaled), key=lambda pair: -pair[0])
    if not axes:
        return result
    strength, axis, crossing = axes[0]
    width = axis.width * hypot(axis.dx, axis.dy)
    center = axis.point(0, axis.guard)
    for other, candidate, _ in axes[1:]:
        x, y = candidate.point(0, candidate.guard)
        if other > strength * 0.75 and hypot(x - center[0], y - center[1]) > width:
            return result
    guard = pt(center)
    result["hanger"] = dict(
        state="uncertain", point=pt(crossing), note="柄轴与腰带交汇处，需核对挂扣，不替换"
    )
    tip = pt(axis.point(0, prop_axis.LENGTH))
    mouth = pt(axis.point(0, axis.guard + axis.width * 0.42))
    if not all(
        0 <= x < image.width and 0 <= y < image.height for x, y in (guard, tip, mouth, pt(crossing))
    ):
        return {}
    return dict(
        result,
        axis=[guard, tip],
        blade_width=round(width * scale * 0.8, 2),
        guard=dict(state="found", point=guard, note="深色长鞘与横向剑格相交"),
        sheath=dict(
            state="found", point=mouth, axis=[mouth, tip], note="沿鞘身双边估算鞘口，需复核"
        ),
    )
