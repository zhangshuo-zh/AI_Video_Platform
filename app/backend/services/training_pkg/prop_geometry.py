"""Shared image-space quadrilaterals, inverse projective sampling and foreground exclusion."""

from __future__ import annotations

from typing import Annotated

from PIL import Image, ImageChops, ImageDraw, ImageFilter
from pydantic import BaseModel, ConfigDict, Field

Coord = Annotated[int, Field(ge=0, le=8192, strict=True)]
Point = tuple[Coord, Coord]
Points = Annotated[list[Point], Field(min_length=2, max_length=64)]
Quad = Annotated[list[Point], Field(min_length=4, max_length=4)]


class Perspective(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Quad
    target: Quad


def validate_quad(quad, size):
    for i, (x, y) in enumerate(quad):
        a, b = quad[i - 1]
        c, d = quad[(i + 1) % 4]
        if not (0 <= x < size[0] and 0 <= y < size[1]):
            raise ValueError("透视角点超出原图，请重新定位")
        if (x - a) * (d - y) - (y - b) * (c - x) < 16:
            raise ValueError("请在两张图上按左上、右上、右下、左下顺时针标出凸四边形")


def coefficients(outline, source):
    """Pillow samples output coordinates in the input frame, so solve output -> input."""
    rows = []
    for (x, y), (u, v) in zip(outline, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    for i in range(8):
        pivot = max(range(i, 8), key=lambda j: abs(rows[j][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        scale = rows[i][i]
        if abs(scale) < 1e-8:
            raise ValueError("透视角点接近重合，请重新选择")
        rows[i] = [x / scale for x in rows[i]]
        for j in range(8):
            if j != i:
                rows[j] = [a - rows[j][i] * b for a, b in zip(rows[j], rows[i])]
    return tuple(row[-1] for row in rows)


def project(piece, frame, source_box, target_box, source_size, target_size, *, antialias=False, fine=False):
    validate_quad(frame.source, source_size)
    validate_quad(frame.target, target_size)

    def relative(points, box):
        return [(x - box[0] + 0.5, y - box[1] + 0.5) for x, y in points]

    coeff = coefficients(relative(frame.target, target_box), relative(frame.source, source_box))
    width, height = target_box[2] - target_box[0], target_box[3] - target_box[1]
    if min(1 + coeff[6] * x + coeff[7] * y for x in (0, width) for y in (0, height)) < 0.12:
        raise ValueError("透视过强，请调整角点或缩小选区")
    # Only the final reference lock uses supersampling. The noise mask and model inputs
    # remain byte-identical so a cloud patch can be replayed without another inference.
    factor = 1
    # A small link may occupy just a few pixels of a multi-part projection.
    if fine or (antialias and (piece.width > width or piece.height > height)):
        factor = min(4, max(1, 2048 // max(width, height)))
    scaled = tuple(v if i in (2, 5) else v / factor for i, v in enumerate(coeff))
    result = piece.transform(
        (width * factor, height * factor),
        Image.Transform.PERSPECTIVE,
        scaled,
        Image.Resampling.BICUBIC,
    )
    if factor > 1:
        result = result.resize((width, height), Image.Resampling.LANCZOS)
    if not result.getbbox():
        raise ValueError("透视贴合未落在选区，请重新定位")
    return result


def exclude(mask, bounds, size, regions):
    """Foreground wins over both diffusion and reference locks, including overlapping exclusions."""
    if not regions:
        return 0
    n = mask.histogram()[255]
    # Test each shape against the original silhouette, including overlapping manual boxes.
    silhouette = mask.copy() if len(regions) > 1 else None
    for region in regions:
        layer = Image.new("L", mask.size, 255) if silhouette else mask
        draw = ImageDraw.Draw(layer)
        if any(x >= size[0] or y >= size[1] for x, y in region):
            raise ValueError("遮挡保护区超出原图")
        coords = [(x - bounds[0], y - bounds[1]) for x, y in region]
        if len(coords) == 2:
            (x, y), (u, v) = coords
            draw.rectangle((min(x, u), min(y, v), max(x, u), max(y, v)), fill=0)
        else:
            draw.polygon(coords, fill=0)
        if silhouette:
            if ImageChops.multiply(silhouette, layer).histogram()[255] == n:
                raise ValueError("遮挡保护区未与重绘范围相交")
            mask.paste(0, mask=ImageChops.invert(layer))
    count = mask.histogram()[255]
    if count < 36:
        raise ValueError("遮挡保护后可修像素不足")
    if n == count:
        raise ValueError("遮挡保护区未与重绘范围相交")
    return n - count


def extend_edges(crop, offset, mask, piece):
    """Continue short runs of adjacent cloth under the seam, without copying a rectangular patch."""
    if mask.width * mask.height > 1024**2:
        raise ValueError("修边范围过大，请缩小局部选区")
    # Gate the fill on exposed warm metal. Keep original folds and belt detail between runs.
    alpha = piece.getchannel("A")
    pix = crop.load()
    ox, oy = offset
    gate = Image.new("L", mask.size)
    for y in range(mask.height):
        for x in range(mask.width):
            if not mask.getpixel((x, y)) or alpha.getpixel((x, y)) >= 180:
                continue
            r, g, b = pix[ox + x, oy + y]
            if r > 50 and r - g > 2 and r - b > 16:
                gate.putpixel((x, y), 255)
    # Prefer continuing vertical folds over stretching a patch across their highlights.
    expanded = gate.filter(ImageFilter.MaxFilter(3))
    adjacent = alpha.filter(ImageFilter.MaxFilter(15))
    original = crop.copy().load()
    for y in range(mask.height):
        for x in range(mask.width):
            if not (
                mask.getpixel((x, y)) and expanded.getpixel((x, y)) and adjacent.getpixel((x, y))
            ):
                continue
            if alpha.getpixel((x, y)) >= 180:
                continue
            candidates = []
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                for length in range(1, 16):
                    a, b = x + dx * length, y + dy * length
                    if not (0 <= ox + a < crop.width and 0 <= oy + b < crop.height):
                        break
                    if 0 <= a < mask.width and 0 <= b < mask.height:
                        if alpha.getpixel((a, b)) >= 180:
                            break
                        if expanded.getpixel((a, b)):
                            continue
                    color = original[ox + a, oy + b]
                    if color[0] > color[1] + 5 and color[0] > color[2] + 12:
                        continue
                    weight = (1 if dx else 2) / length**2
                    candidates.append((weight, color))
                    break
            if candidates:
                total = sum(w for w, _ in candidates)
                pix[ox + x, oy + y] = tuple(
                    round(sum(c[i] * w for w, c in candidates) / total) for i in range(3)
                )
