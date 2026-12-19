"""Seeded foreground extraction in original image space. No model calls or saved bitmap inputs."""

from __future__ import annotations

from collections import deque

from PIL import Image, ImageChops, ImageFilter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .prop_geometry import Point


class Foreground(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hands: list[Point] = Field(default_factory=list, max_length=6)
    sleeves: list[Point] = Field(default_factory=list, max_length=6)
    tolerance: int = Field(default=36, ge=12, le=64, strict=True)

    @model_validator(mode="after")
    def valid(self):
        seeds = self.hands + self.sleeves
        if not seeds or len(set(seeds)) != len(seeds):
            raise ValueError("请分别点选需要保留的手指或袖口，避免重复点")
        return self


def _grow(crop, seeds, threshold, hand):
    """Grow connected components across soft shading, stopping at sharp transitions."""
    xsize, ysize = crop.size
    pix = crop.load()
    selected = Image.new("L", crop.size)
    out = selected.load()
    assert out is not None and pix is not None
    palette = [pix[p] for p in seeds]
    # Local connectivity and the seed palette are both required. A nearby but disconnected
    # piece of brass must not get protected just because its colour resembles a finger.
    todo = deque(seeds)
    for p in seeds:
        out[p] = 255
    while todo:
        x, y = todo.popleft()
        r, g, b = pix[x, y]
        for u, v in ((x - 1, y), (x, y - 1), (x + 1, y), (x, y + 1)):
            if not (0 <= u < xsize and 0 <= v < ysize) or out[u, v]:
                continue
            a, c, d = pix[u, v]
            if max(abs(a - r), abs(c - g), abs(d - b)) > threshold + 12:
                continue
            if not any(_similar((a, c, d), base, threshold, hand) for base in palette):
                continue
            out[u, v] = 255
            todo.append((u, v))
    # Bridge a narrow knuckle crease and include the softer boundary pixels.
    return (
        selected.filter(ImageFilter.MaxFilter(3))
        .filter(ImageFilter.MinFilter(3))
        .filter(ImageFilter.MaxFilter(3))
    )


def _similar(pixel, base, threshold, hand):
    r, g, b = pixel
    a, c, d = base
    if hand and a > c + 9 and a > d + 15:
        if r <= g + 3 or r <= b + 9 or g + 5 < b:
            return False
        # Warm skin and lacquer can touch with similar brightness. Reject saturated red
        # lacquer and yellow metal if their hue is outside the user sample's range.
        if g - b < (r - g) * 0.12 - 2 or g - b > max((r - g) * 1.12 + 7, (c - d) * 1.4):
            return False
        if r - b > max(1.45 * (a - d), 35) or r - b > 0.68 * r + 8:
            return False
    # Separate luminance from chroma to keep shaded fingers and folded fabric together.
    if abs((r + g + b) - (a + c + d)) > threshold * (8 if hand else 5):
        return False
    scale = max(48, a + c + d)
    ratio = max(0.42, min(1.68, (r + g + b) / scale))
    return (
        max(
            abs((r - g) - (a - c) * ratio),
            abs((g - b) - (c - d) * ratio),
            abs((r - b) - (a - d) * ratio),
        )
        <= threshold
    )


def protect(image, bounds, mask, spec):
    """Return disjoint masks for audit and subtract the union from the caller's edit mask."""
    x, y, u, v = bounds
    box = max(0, x - 24), max(0, y - 24), min(image.width, u + 24), min(image.height, v + 24)
    if (box[2] - box[0]) * (box[3] - box[1]) > 700000:
        raise ValueError("遮挡识别范围过大，请按部件缩小选区")
    crop = image.crop(box).convert("RGB")
    offset = (x - box[0], y - box[1], u - box[0], v - box[1])
    output = {}
    for kind, seeds, label in [("hands", spec.hands, "手指"), ("sleeves", spec.sleeves, "袖口")]:
        if not seeds:
            continue
        local = [(a - box[0], b - box[1]) for a, b in seeds]
        if any(not (0 <= a < crop.width and 0 <= b < crop.height) for a, b in local):
            raise ValueError(f"{label}标记离选区太远，请点在遮挡处或外框周边 24 像素内")
        grown = _grow(crop, local, spec.tolerance, kind == "hands")
        hit = ImageChops.multiply(mask, grown.crop(offset))
        if not hit.getbbox():
            raise ValueError(f"{label}未接触可编辑范围，请检查颜色标记和其他保护区")
        output[kind] = hit
        mask.paste(0, mask=hit)
    if mask.histogram()[255] < 36:
        raise ValueError("前景保护覆盖过多，请降低容差或缩小保护区域")
    return output


def preview(original, bounds, frame, layers):
    tile = original.crop(frame).convert("RGB")
    for kind, color in [("hands", (245, 110, 86)), ("sleeves", (60, 154, 255))]:
        if kind in layers:
            tile.paste(
                color,
                (
                    bounds[0] - frame[0],
                    bounds[1] - frame[1],
                    bounds[2] - frame[0],
                    bounds[3] - frame[1],
                ),
                layers[kind].point(lambda p: p * 0.72),
            )
    tile.thumbnail((640, 640), Image.Resampling.LANCZOS)
    return tile


def counts(layers):
    return {name: mask.histogram()[255] for name, mask in layers.items()}
