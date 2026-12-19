"""Convert two approximate sword strokes to a reviewable foreground and perspective proposal."""

from __future__ import annotations

from math import hypot
from typing import Literal

from pydantic import Field

from . import prop_axis, repair_core as core
from .prop_geometry import Perspective, exclude


class Locate(core.Edit):
    mode: Literal["sword", "corners", "part"] = "sword"
    width: float = Field(default=1, ge=0.75, le=1.35, strict=True)
    near: float = Field(default=0.90, ge=0.7, le=1.20, strict=True)
    sleeve: Literal["none", "left", "right"] = "none"


def _shape(axis):
    # Normalized silhouette of a round pommel, grip, two guard wings, then the collar.
    # The reference stroke and detected guard determine both scale and orientation.
    profile = [
        (-0.49, 0.20),
        (-0.42, 0.065),
        (-0.19, 0.013),
        (0.13, 0),
        (0.41, 0.045),
        (0.52, 0.12),
        (0.50, 0.20),
        (0.39, 0.24),
        (0.48, 0.30),
        (0.38, 0.38),
        (0.37, 0.86),
        (1, 0.90),
        (1.14, 0.94),
        (1.09, 1.00),
        (0.52, 1.04),
        (0.49, 1.29),
        (-0.49, 1.29),
        (-0.49, 1.11),
        (-1.04, 1.035),
        (-1.07, 0.96),
        (-0.45, 0.875),
        (-0.39, 0.37),
        (-0.45, 0.30),
        (-0.36, 0.24),
    ]
    return [axis.point((x + 0.18 * t) * axis.guard * 0.24, axis.guard * t) for x, t in profile]


def _fit(src, dst, width, near):
    # Separate crosswise scale from foreshortening along the grip. Keep the guard on its anchor.
    length = max(78, dst.guard)
    w = max(25, min(28, dst.width)) * width
    top = dst.guard - length + 0.16 * w
    fraction = 1 / 1.29
    ratio = near / dst.taper
    height = length * (1 + (ratio - 1) * fraction) / (ratio * fraction)
    bottom = top + height
    source = [
        src.point((1.2 * x + 0.18 * t) * src.guard * 0.24, src.guard * t)
        for x, t in [(-1, 0), (1, 0), (1, 1.29), (-1, 1.29)]
    ]
    target = [
        dst.point(x * 1.2 * w * m, y)
        for x, y, m in [(-1, top, ratio), (1, top, ratio), (1, bottom, 1), (-1, bottom, 1)]
    ]
    contour = [
        (-0.63, top - 3),
        (0.63, top - 3),
        (0.66, top + length * 0.3),
        (0.54, top + length * 0.63),
        (1.48, dst.guard - 0.44 * w),
        (1.56, dst.guard + 0.30 * w),
        (1.44, dst.guard + 0.82 * w),
        (0.72, bottom + 2),
        (-0.70, bottom + 2),
        (-0.78, dst.guard + 0.61 * w),
        (-1.38, dst.guard + 0.36 * w),
        (-1.36, dst.guard - 0.38 * w),
        (-0.55, top + length * 0.65),
    ]
    return [dst.point(x * w, y) for x, y in contour], Perspective(source=source, target=target)


def _sleeve(image, axis, bounds, side):
    # A long, nearly vertical edge beside the hilt may be a cuff. Require user opt-in and review.
    x0, y0, x1, y1 = bounds
    cx, cy = axis.point(0, axis.guard)
    sign = -1 if side == "left" else 1
    unit = hypot(axis.dx, axis.dy)
    pix = image.load()
    best = None
    ys = [round(cy + i * unit) for i in range(-42, 42, 2) if 0 <= cy + i * unit <= image.height - 1]
    if len(ys) < 20:
        return None
    for distance in range(19, 40):
        x = cx + sign * unit * distance
        for slope in range(-12, 13):
            grad = []
            for y in ys:
                col = round(x + (y - cy) * slope / 40)
                if 2 <= col < image.width - 2:
                    grad.append(prop_axis.contrast(pix[col - 2, y], pix[col + 2, y]))
            if len(grad) < len(ys) * 0.9:
                continue
            score = sum(grad) / len(ys) - 0.22 * abs(distance - 28)
            if sum(val >= 15 for val in grad) >= 0.55 * len(ys) and (not best or score > best[0]):
                best = score, x, slope
    if not best or best[0] < 20:
        return None
    _, x, slope = best

    def edge(y):
        return max(x0, min(x1 - 1, round(x + (y - cy) * slope / 40) - sign))

    outside = x0 if side == "left" else x1 - 1
    return [(outside, y0), (edge(y0), y0), (edge(y1 - 1), y1 - 1), (outside, y1 - 1)]


def propose(original, reference, body):
    if not body.guide or body.guide.ref == core.CURRENT or reference is None:
        raise ValueError("请选择独立道具参考图")
    if body.perspective or body.preserve:
        raise ValueError("重新定位前请清除旧的贴合或保护区")
    spec = body.model_dump(exclude={"mode", "width", "near", "sleeve"})
    guide = dict(spec["guide"], angle=0)
    notes = []
    metrics = {}
    if body.mode == "corners":
        if len(body.points) != 4 or len(body.guide.points) != 4:
            raise ValueError("请各选四个对应的角点")
        fit = Perspective(source=body.guide.points, target=body.points)
    else:
        if body.target != "sword":
            raise ValueError("轴线定位仅适用于直剑，其他道具请选择四角贴合")
        dst = prop_axis.locate(original, body.points)
        src = prop_axis.locate(reference, body.guide.points)
        outline, fit = _fit(src, dst, body.width, body.near)
        spec["points"] = outline
        guide["points"] = _shape(src)
        metrics = dict(source=src.summary(), target=dst.summary())
        if min(src.score, dst.score) < 0.55:
            notes.append("一侧剑鞘边缘较弱，请放大核对剑格与鞘口。")
        for name, image, line, axis in (
            ("待修图", original, body.points, dst),
            ("参考图", reference, body.guide.points, src),
        ):
            if prop_axis.unstable(image, line, axis):
                notes.append(f"{name}附近有多条疑似边缘，请核对绿色轮廓或改用四角贴合。")
        if body.sleeve != "none":
            bounds, mask = core.selection(original.size, outline)
            protected = _sleeve(original, dst, bounds, body.sleeve)
            if protected:
                try:
                    exclude(mask, bounds, original.size, [protected])
                    spec["preserve"] = [protected]
                except ValueError:
                    pass
            if not spec["preserve"]:
                notes.append("未检出与选区相交的可靠袖边，请手动补画保护区。")
    spec.update(guide=guide, perspective=fit)
    edit = core.Edit.model_validate(spec)
    return edit, metrics, notes
