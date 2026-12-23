"""Portable six-view prop library. Never resolve an imported filename or touch training sets."""

from __future__ import annotations

import base64
import hashlib
import io
from typing import Literal
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from db import transaction
from repositories import prop_atlas as repo
from . import prop_geometry as geo, prop_holder, prop_parts, sample_fill

LIMIT = 4 * 1024**2
SLOTS = {"grip", "guard", "side", "sheath", "end", "reverse"}


class Layer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    png: str = Field(max_length=2_000_000)
    corners: geo.Quad
    outline: geo.Points = Field(min_length=3)
    origin: Literal["original", "illustrated"]


class Package(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    format: Literal["prop-atlas-1"]
    name: str = Field(min_length=1, max_length=50)
    views: dict[str, Layer] = Field(min_length=6, max_length=6)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool = Field(strict=True)
    version: int = Field(strict=True, gt=0, le=2**31 - 1)
    proof: str = Field(pattern="^[a-f0-9]{64}$")


def normalize(data):
    if not 0 < len(data) <= LIMIT:
        raise ValueError("标准包最大 4 MiB")
    try:
        package = Package.model_validate_json(data)
    except ValidationError as exc:
        raise ValueError("标准包格式无效，请检查名称和六个部件") from exc
    if set(package.views) != SLOTS:
        raise ValueError("需要剑柄、剑格正侧面、剑鞘正面、端面及背面")
    for slot in sorted(SLOTS):
        layer = package.views[slot]
        try:
            raw = base64.b64decode(layer.png, validate=True)
            with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
                if (
                    min(im.size) < 16
                    or max(im.size) > 1600
                    or im.width * im.height > 700000
                    or getattr(im, "is_animated", False)
                    or im.mode != "RGB"
                ):
                    raise ValueError("需要尺寸合规的单张 RGB 图")
                im.load()
                clean = Image.frombytes("RGB", im.size, im.tobytes())
        except (OSError, ValueError, Image.DecompressionBombError, SyntaxError) as exc:
            raise ValueError("请检查标准包中各视角的静态 RGB PNG") from exc
        geo.validate_quad(layer.corners, clean.size)
        if any(x >= clean.width or y >= clean.height for x, y in layer.outline):
            raise ValueError("部件轮廓超出图像")
        buf = io.BytesIO()
        clean.save(buf, format="PNG")
        layer.png = base64.b64encode(buf.getvalue()).decode()
        if len(layer.png) > 2_000_000:
            raise ValueError("单个视角过大")
    package.views = dict(sorted(package.views.items()))
    payload = package.model_dump_json().encode()
    if len(payload) > LIMIT:
        raise ValueError("整理后的标准包超过 4 MiB")
    return package.name, hashlib.sha256(payload).hexdigest(), payload


def register(project, asset, actor, upload):
    name, proof, payload = normalize(upload.file.read(LIMIT + 1))
    with transaction() as c:
        sample_fill.authorize(project, actor)
        return repo.add(c, project, asset, name, proof, payload, actor)


def read(project, key):
    saved = repo.read(project, key)
    if hashlib.sha256(saved["package"]).hexdigest() != saved["proof"]:
        raise ValueError("标准包内容已变化，请重新导入")
    return saved


def detail(project, key):
    saved = read(project, key)
    return dict(
        proof=saved["proof"],
        version=saved["version"],
        package=saved["package"].decode(),
        binding=prop_holder.binding(project, saved["asset_id"]),
    )


def sign(project, key, actor, body):
    with transaction() as c:
        sample_fill.authorize(project, actor)
        read(project, key)
        return repo.sign(c, project, key, actor, body)


def plan(project, key, spec, folder=None):
    atlas = read(project, key)
    if (
        not spec.auto
        or spec.sample_views
        or atlas["proof"] != spec.proof
        or any(t.template != key or t.version != atlas["version"] for t in spec.tracks)
    ):
        raise ValueError("标准包或版本不符，请刷新后重试自动跟踪")
    if spec.holder:
        prop_holder.binding(project, atlas["asset_id"], expected=spec.holder, folder=folder)
    layers = Package.model_validate_json(atlas["package"]).views

    def materialize(slot, stem):
        layer = layers[slot]
        if folder is not None:
            (folder / (stem + ".png")).write_bytes(base64.b64decode(layer.png, validate=True))
        return dict(corners=layer.corners, outline=layer.outline)

    tracks = []
    for track in spec.tracks:
        part = track.component
        tracks.append(
            dict(
                component=part,
                source=materialize(part, part),
                span=track.span,
                views={v: materialize(v, part + "-" + v) for v in prop_parts.VIEWS[part]},
                marks=[],
            )
        )
    return dict(
        tracks=tracks,
        grip=materialize("grip", "grip"),
        size=spec.size,
        auto=spec.auto,
        smooth=spec.smooth,
        blend=spec.blend,
        sample_views=False,
        holder=spec.holder,
        atlas=dict(proof=spec.proof, version=atlas["version"], approved=bool(atlas["approved"])),
    )
