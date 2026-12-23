"""Read-only, single-frame pose inspection shared by browser and batch fitting."""

import base64
from io import BytesIO
import json
from math import dist
from typing import Literal

from PIL import Image, ImageDraw

from . import character_constraints, pose_fit, pose_mount, training_images as images

Pose = Literal["carry", "hold", "draw", "swing"]


def _check(image, hints):
    if hints is None:
        return
    if (
        not isinstance(hints, list)
        or len(hints) != 2
        or any(
            not isinstance(p, list)
            or len(p) != 2
            or any(type(v) is not int or not 0 <= v < limit for v, limit in zip(p, image.size))
            for p in hints
        )
        or dist(*hints) < max(12, max(image.size) * 0.025)
    ):
        raise ValueError("请在图内依次标注剑格中心和沿剑尖方向的点，两点不要太近")


def _blade(image, pose, hints):
    try:
        from . import pose_blade
    except ImportError as exc:
        raise ValueError("定位需启用镜头局部细查依赖（requirements-shot-detail.txt）") from exc
    result = pose_mount.mount(image, pose)
    if pose == "carry":
        if hints:
            # Do not invent fittings from a line crossing a sleeve. Require a dark scabbard.
            if (
                "axis" not in result
                or dist(hints[0], result["axis"][0]) > result["blade_width"] * 2
            ):
                return {k: v for k, v in result.items() if k == "hanger"}
            a, b = result["axis"]
            c, d = hints
            if sum((y - x) * (v - u) for x, y, u, v in zip(a, b, c, d)) < 0.94 * dist(a, b) * dist(
                c, d
            ):
                return {}
            # A newly aimed guard invalidates an independently estimated mouth.
            result.pop("sheath", None)
            result["axis"] = hints
            result["guard"]["point"] = c
            result["guard"]["note"] = "沿可见剑鞘手动校正剑格"
        return result
    return {**result, **pose_blade.parts(image, pose, hints)}


def locate(image, pose: Pose, side, hip, hints=None):
    if (
        pose not in ("carry", "hold", "draw", "swing")
        or hip not in ("left", "right")
        or side not in ("left", "right")
    ):
        raise ValueError("请指定有效的姿态、朝向和佩剑侧")
    _check(image, hints)
    hidden = pose == "carry" and character_constraints.near_hip(side) != hip
    result = {} if hidden else _blade(image, pose, hints)
    parts = {}
    for name in ("guard", "sheath", "hanger"):
        state, note = "uncertain", "证据不足，请核对原图"
        if hidden:
            state, note = "hidden", "佩剑在远侧，保留原图，不将腰饰当作佩剑"
        elif name == "sheath" and pose in ("swing", "hold"):
            note = "手持姿态不沿剑刃补鞘，需单独核对"
        elif name == "hanger":
            note = "未确认腰带与剑鞘的连接，禁止补挂扣"
        parts[name] = result.get(name, dict(point=None, state=state, note=note))
    return dict(
        proof=images.image_digest(image),
        width=image.width,
        height=image.height,
        pose=pose,
        side=side,
        hip=hip,
        mode="guided" if hints else "auto",
        parts=parts,
        axis=result.get("axis"),
        blade_width=result.get("blade_width", 0),
    )


def overlay(image, record, plan):
    out = image.copy()
    for matte, color in [
        (plan.permission, "#1bddaf"),
        (plan.hands, "#ed8654"),
        (plan.sleeves, "#509deb"),
    ]:
        out.paste(color, (0, 0, *image.size), matte.point(lambda v: v // 3))
    draw = ImageDraw.Draw(out)
    radius = max(5, max(image.size) // 95)
    if record["axis"]:
        draw.line([tuple(v) for v in record["axis"]], "#e3f2ff", width=max(1, radius // 4))
    for k, color in [("guard", "#ffd450"), ("sheath", "#5efbef"), ("hanger", "#ed8aed")]:
        p = record["parts"][k]["point"]
        if p:
            x, y = p
            draw.ellipse(
                (x - radius, y - radius, x + radius, y + radius),
                outline=color,
                width=max(2, radius // 3),
            )
    return out


def _png(image: Image.Image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def inspect(stream, pose, side, hip, hints):
    image = images.decode(stream, remaining=8_000_000, pixel_exact=True)
    try:
        points = json.loads(hints) if hints is not None else None
    except ValueError as exc:
        raise ValueError("两点校正格式错误") from exc
    if hints is not None and points is None:
        raise ValueError("两点校正格式错误")
    data = locate(image, pose, side, hip, points)
    plan = pose_fit.regions(image, data)
    valid = bool(plan.permission.getbbox())
    return dict(
        data,
        protected=plan.protected,
        targets=list(plan.targets),
        reason=plan.reason,
        status="review" if valid else "abstain",
        overlay=_png(overlay(image, data, plan)),
        mask=_png(plan.permission) if valid else None,
    )
