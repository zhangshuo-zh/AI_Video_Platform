"""Find an exposed silver strip between two brass fittings. Never recolour an open blade."""

from __future__ import annotations

import cv2 as cv
import numpy as np


def _runs(flags):
    return np.flatnonzero(np.diff(np.r_[0, flags, 0])).reshape(-1, 2)


def between(frame, point, direction, width):
    # Sample an oriented swath at native pixels. No later operation can grow this mask.
    if not 6 <= width <= min(90, min(frame.shape[:2]) / 8):
        return None
    origin = np.asarray(point, dtype=np.float32)
    u = np.asarray(direction, dtype=np.float32)
    n = np.asarray([u[1], -u[0]], dtype=np.float32)
    half = round(1.5 * width)
    t = np.arange(round(6.8 * width), dtype=np.float32)
    s = np.arange(-half, half + 1, dtype=np.float32)[:, None]
    x = origin[0] + u[0] * t + n[0] * s
    y = origin[1] + u[1] * t + n[1] * s
    strip = cv.remap(frame, x, y, cv.INTER_LINEAR)
    r, g, b = cv.split(strip.astype(np.int16))
    neutral = (r > 120) & (g > 124) & (b > 121) & (abs(r - b) < 30) & (abs(g - b) < 21)
    gold = (r > 111) & (r >= g - 4) & (r > b + 25) & (g > b + 10)
    core = slice(half - round(width * 0.22), half + round(width * 0.22) + 1)
    # Allow the scabbard to have a slightly different angle than the sword.
    evidence = neutral[core].mean(axis=0) > 0.42
    for start, stop in _runs(evidence):
        if not (
            width * 0.65 <= start <= 3.2 * width and 0.72 * width <= stop - start <= 3.7 * width
        ):
            continue
        before = gold[core, max(0, start - round(width)) : start]
        after = gold[:, stop : stop + round(0.9 * width)]
        if not after.size or before.mean() < 0.24 or after.mean() < 0.055:
            continue
        centers = []
        for j in range(start, stop):
            bands = [
                (a, b)
                for a, b in _runs(neutral[:, j])
                if a <= half + width * 0.25
                and b >= half - width * 0.25
                and 0.48 * width <= b - a <= 1.62 * width
            ]
            if bands:
                a, b = max(bands, key=lambda item: item[1] - item[0])
                centers.append((j, (a + b - 1) / 2 - half, b - a))
        if len(centers) < max(5, 0.55 * (stop - start)):
            continue
        ts, cs, sizes = np.transpose(centers)
        slope, offset = np.polyfit(ts, cs, 1)
        if abs(slope) > 0.24 or np.std(cs - slope * ts) > width * 0.22:
            continue
        radius = np.clip(np.median(sizes) * 0.52, 0.41 * width, 0.67 * width)
        # Beyond the second rim require a continuation in dark lacquer, not another bright blade.
        tail = round(stop + 1.35 * width)
        z = round(half + slope * tail + offset)
        if tail >= len(t) or not radius <= z < 2 * half - radius:
            continue
        check = strip[z - int(radius * 0.58) : z + int(radius * 0.58) + 1, tail - 2 : tail + 2]
        if not 9 < check.mean() < 103:
            continue
        mid = origin + u * (start + stop) / 2 + n * (slope * (start + stop) / 2 + offset)
        axis = u + slope * n
        axis /= np.linalg.norm(axis)
        return dict(
            center=mid.tolist(),
            unit=axis.tolist(),
            length=float(stop - start),
            width=float(2 * radius),
        )
    return None


def restore(tile, origin, gap, reference):
    """Extend visible lacquer through neutral pixels only. Preserve both metal rims."""
    cx, cy = np.subtract(gap["center"], origin)
    u, v = gap["unit"]
    yy, xx = np.ogrid[: tile.shape[0], : tile.shape[1]]
    along = (xx - cx) * u + (yy - cy) * v
    cross = (xx - cx) * v - (yy - cy) * u
    r, g, b = cv.split(tile.astype(np.int16))
    valid = (np.abs(along) <= gap["length"] * 0.5 + 3) & (np.abs(cross) <= gap["width"] * 0.74)
    silver = (r > 92) & (g > 95) & (b > 92) & (np.abs(r - b) < 34) & (np.abs(g - b) < 24)
    # Keep the antialiased transition next to the blade inside the same narrow
    # swath. Mid-tone contour pixels must also touch the neutral core.
    core = valid & silver
    adjacent = cv.dilate(core.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    rim = (r > 58) & (g > 60) & (b > 58) & (np.abs(r - b) < 26) & (np.abs(g - b) < 22)
    region = core | (valid & adjacent & rim)
    # Flat colour sampled from the lower portion of this template, with cylindrical shading.
    texture, corners = reference
    center = ((corners[0] + corners[1]) * 0.2 + (corners[2] + corners[3]) * 0.3).round().astype(int)
    x, y = center
    sample = texture[max(y - 3, 0) : y + 4, max(x - 3, 0) : x + 4]
    colors = sample[:, :, :3][sample[:, :, 3] > 127]
    if not colors.size:
        return region & False, tile
    tone = np.median(colors, axis=0).clip(15, 85)
    z = cross / gap["width"]
    shine = 12 + 32 * np.exp(-(((z - 0.18) / 0.17) ** 2))
    mapped = np.clip(tone * (1 - 0.82 * np.abs(z[:, :, None])) + shine[:, :, None], 0, 255).astype(
        "uint8"
    )
    return region, mapped
