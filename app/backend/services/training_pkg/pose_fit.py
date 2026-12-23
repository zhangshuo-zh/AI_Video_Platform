"""Transfer visible sword fittings, never previous-frame coordinates or a whole weapon."""

from __future__ import annotations

from dataclasses import dataclass
from math import dist, hypot, isfinite

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import prop_geometry as geo, prop_layers, prop_refine, training_images as images


@dataclass
class Regions:
    permission: Image.Image
    hands: Image.Image
    sleeves: Image.Image
    targets: dict[str, geo.Quad]
    reason: str

    @property
    def protected(self):
        return prop_layers.counts(dict(hands=self.hands, sleeves=self.sleeves))


def _target(image, detection, kind):
    part = detection["parts"].get(kind, {})
    if part.get("state") != "found" or not part.get("point"):
        return None
    # A drawn blade gives no evidence for a scabbard or a belt attachment.
    if kind == "sheath" and detection["pose"] not in {"carry", "draw"}:
        return None
    axis = part.get("axis") or detection.get("axis")
    if not axis:
        return None
    (x, y), (u, v) = axis
    length = hypot(u - x, v - y)
    center = part["point"]
    width = part.get("width") or detection["blade_width"] * (2.6 if kind == "guard" else 1.25)
    if not (isfinite(length) and length >= 2 and 6 <= width <= min(240, min(image.size) / 3)):
        return None
    # The reference top edge lies on the crossguard bar / scabbard mouth.
    # Quantise vectors once so even a small quad stays a parallelogram.
    dx, dy = (u - x) / length, (v - y) / length
    across = round(dy * width), round(-dx * width)
    height = width * (0.74 if kind == "guard" else 2.24)
    a, b = round(dx * height), round(dy * height)
    left, top = round(center[0] - across[0] / 2), round(center[1] - across[1] / 2)
    right, bottom = left + across[0], top + across[1]
    quad = [(left, top), (right, bottom), (right + a, bottom + b), (left + a, top + b)]
    try:
        geo.validate_quad(quad, image.size)
    except ValueError:
        return None
    return quad


def _outline(quad, kind):
    (x, y), (r, t), _, (l, b) = quad
    # The lower part of the guard source can include scabbard decoration.
    # Limit it to the crossbar and its central point even on a naked blade.
    shape = (
        [
            (-0.04, -0.24),
            (0.24, -0.24),
            (0.5, -0.36),
            (0.76, -0.24),
            (1.04, -0.24),
            (1.04, 0.22),
            (0.74, 0.15),
            (0.5, 0.36),
            (0.26, 0.18),
            (-0.04, 0.22),
        ]
        if kind == "guard"
        else [(-0.04, -0.02), (1.04, -0.02), (1.04, 1), (-0.04, 1)]
    )
    return [
        (round(x + u * (r - x) + v * (l - x)), round(y + u * (t - y) + v * (b - y)))
        for u, v in shape
    ]


def _mask(size, bounds, quad, kind):
    mask = Image.new("L", size)
    points = [(x - bounds[0], y - bounds[1]) for x, y in _outline(quad, kind)]
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask


def _connected(field, exterior, minimum):
    """Keep only components with support beyond the edit, excluding isolated warm engraving."""
    w, h = field.size
    src = bytearray(field.tobytes())
    outside = exterior.tobytes()
    out = bytearray(len(src))
    for i in range(len(src)):
        if not (src[i] and outside[i]):
            continue
        todo = [i]
        src[i] = 0
        group = []
        support = 0
        while todo:
            j = todo.pop()
            group.append(j)
            support += bool(outside[j])
            for k in (j - w, j + w, j - 1 if j % w else -1, j + 1 if j % w != w - 1 else -1):
                if 0 <= k < len(src) and src[k]:
                    src[k] = 0
                    todo.append(k)
        if support >= minimum:
            for j in group:
                out[j] = 255
    return Image.frombytes("L", (w, h), bytes(out))


def _foreground(tile, shape):
    """Local, deterministic foreground protection. No model or OpenCV needed by the API."""
    finger, fabric, evidence = bytearray(), bytearray(), bytearray()
    for r, g, b in tile.get_flattened_data():
        # As in prop_motion.masks, saturated gold fails the skin chromaticity test.
        finger.append(
            255
            if (
                r > 46
                and r > g + 7
                and g >= b - 4
                and r > b + 12
                and g - b < 1.1 * (r - g) + 5
                and r - b < 0.71 * r + 8
            )
            else 0
        )
        evidence.append(255 if r > 76 and r > g + 14 and g - b < 0.82 * (r - g) + 3 else 0)
        fabric.append(
            255 if max(g, b) > max(24, r * 1.16 + 4) or (r > 65 and r > max(g, b) * 2.1) else 0
        )
    expand, erode = ImageFilter.MaxFilter(3), ImageFilter.MinFilter(3)
    outside = ImageChops.invert(shape.filter(ImageFilter.MaxFilter(11)))
    skin = Image.frombytes("L", tile.size, bytes(finger)).filter(expand).filter(erode)
    # Require a connected redder seed outside the edit before growing over
    # shaded fingertips. Bronze relief can otherwise mimic shaded skin.
    red = Image.frombytes("L", tile.size, bytes(evidence))
    seeds = _connected(ImageChops.multiply(red, skin).filter(expand).filter(erode), outside, 15)
    hands = ImageChops.multiply(seeds.filter(ImageFilter.MaxFilter(9)), skin).filter(expand)
    # Protect continuous folds without selecting bright metallic highlights.
    # Avoid flooding along a carved green hilt through textured metal.
    high, low = tile.filter(expand), tile.filter(erode)
    r, g, b = ImageChops.subtract(high, low).split()
    flat = ImageChops.lighter(r, ImageChops.lighter(g, b)).point(lambda v: 255 if v < 23 else 0)
    fabric_mask = Image.frombytes("L", tile.size, bytes(fabric))
    smooth = ImageChops.multiply(flat, fabric_mask)
    cloth = _connected(smooth, outside, 12).filter(expand)
    sleeves = ImageChops.subtract(cloth, hands)
    return ImageChops.multiply(shape, hands), ImageChops.multiply(shape, sleeves)


def regions(image, detection) -> Regions:
    """Generate disjoint permitted and protected masks without opening any template."""
    if (
        image.mode != "RGB"
        or image.size != (detection["width"], detection["height"])
        or images.image_digest(image) != detection["proof"]
    ):
        raise ValueError("定位结果与当前原图不一致，请重新定位")
    if detection["pose"] not in {"carry", "hold", "draw", "swing"}:
        raise ValueError("未知持剑姿态")
    permission, hands, sleeves = (Image.new("L", image.size) for _ in range(3))
    targets = {}
    reason = "没有可确认的剑格或鞘口，请补充定位或保留原图"
    for kind in ("sheath", "guard"):
        quad = _target(image, detection, kind)
        if not quad:
            continue
        xs, ys = zip(*_outline(quad, kind))
        bounds = (
            max(0, min(xs) - 14),
            max(0, min(ys) - 14),
            min(image.width, max(xs) + 15),
            min(image.height, max(ys) + 15),
        )
        tile = image.crop(bounds)
        shape = _mask(tile.size, bounds, quad, kind)
        hand, cloth = _foreground(tile, shape)
        hands.paste(255, bounds, hand)
        sleeves.paste(255, bounds, cloth)
        visible = ImageChops.subtract(shape, ImageChops.lighter(hand, cloth))
        if visible.histogram()[255] < max(24, shape.histogram()[255] // 8):
            reason = "遮挡后可见范围不足，请保留原图"
            continue
        permission.paste(255, bounds, visible)
        targets[kind] = quad
    # If two regions meet, foreground wins across both projections.
    sleeves.paste(0, mask=hands)
    permission.paste(0, mask=hands)
    permission.paste(0, mask=sleeves)
    return Regions(permission, hands, sleeves, targets, "" if targets else reason)


def _source(template, kind):
    layers = [
        layer for layer in template.layers if layer.component == kind and not layer.finish_only
    ]
    if kind == "sheath":
        # The transferable mouth is short and wide, unlike the long sheath body.
        def aspect(layer):
            a, b, _, d = layer.source.corners
            return dist(a, d) / max(1, dist(a, b))

        layers = [layer for layer in layers if aspect(layer) <= 3]
    if len(layers) != 1:
        raise ValueError("模板需提供唯一的剑格或短鞘口参考，请检查部件")
    return layers[0]


def _compact_guard(quad, allowed, bounds, size):
    """Shorten the engraving along the blade only if the original bar is obstructed."""
    x, y = quad[0]
    dx, dy = quad[-1][0] - x, quad[-1][1] - y

    def shifted(height, offset):
        points = []
        for i, (u, v) in enumerate(quad):
            shift = offset + (height - 1 if i >= 2 else 0)
            points.append((round(u + shift * dx), round(v + shift * dy)))
        return points

    def integrity(candidate):
        # Sample the two wings and central relief in the original permission.
        a, b, _, d = candidate
        visible = 0
        count = 0
        lookup = allowed.load()
        for i in range(1, 30):
            for j in range(-4, 5):
                p = [
                    round(a[k] + (b[k] - a[k]) * i / 30 + (d[k] - a[k]) * j * 0.045) - bounds[k]
                    for k in (0, 1)
                ]
                visible += int(
                    0 <= p[0] < allowed.width
                    and 0 <= p[1] < allowed.height
                    and lookup[p[0], p[1]] > 0
                )
                count += 1
        return visible / count

    original = integrity(quad)
    if original > 0.86:
        return quad
    best, score = quad, original + 0.05
    for h in (0.82, 0.66, 0.50):
        for offset in (0, 0.055, -0.055, 0.105, -0.105):
            alternative = shifted(h, offset)
            try:
                geo.validate_quad(alternative, size)
            except ValueError:
                continue
            merit = integrity(alternative) - abs(offset) * 0.24 - (1 - h) * 0.09
            if merit > score:
                score, best = merit, alternative
    return best


def build(image, detection, template: prop_refine.Recipe, load_reference) -> prop_refine.Fitted:
    plan = regions(image, detection)
    bounds = plan.permission.getbbox()
    if not bounds:
        raise ValueError(plan.reason)
    allowed = plan.permission.crop(bounds)
    if max(allowed.size) > 2048:
        raise ValueError("可见部件相距过远，请分别精修")
    layers = []
    clips = {}
    for kind, quad in plan.targets.items():
        source = _source(template, kind)
        target = _compact_guard(quad, allowed, bounds, image.size) if kind == "guard" else quad
        layers.append(source.model_copy(update={"target": target}))
        clips[kind] = _mask(allowed.size, bounds, quad, kind)
    return prop_refine.render(
        image, bounds, allowed, layers, load_reference, fine=template.fine, clips=clips
    )
