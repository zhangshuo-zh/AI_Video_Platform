"""Project reference texture then refine its silhouette against each unmodified frame."""

from __future__ import annotations

import cv2 as cv
import numpy as np


def reference(path, source):
    original = cv.imread(str(path), cv.IMREAD_COLOR)
    if original is None:
        raise ValueError("无法读取部件参考图")
    rgb = cv.cvtColor(original, cv.COLOR_BGR2RGB)
    alpha = np.zeros(rgb.shape[:2], np.uint8)
    outline = source.get("outline") or source["corners"]
    cv.fillPoly(alpha, [np.asarray(outline, dtype=np.int32)], 255)
    rgb[alpha == 0] = 0
    return np.dstack([rgb, alpha]), np.asarray(source["corners"], dtype=np.float32)


def _connected(color, outside, min_pixels):
    # Retain only objects entering from outside the projected region. This keeps isolated
    # warm brass filigree on the prop from being interpreted as fingertips.
    count, labels, stats, _ = cv.connectedComponentsWithStats(
        np.asarray(color, dtype=np.uint8), connectivity=8
    )
    crossing = np.bincount(labels[outside], minlength=count)
    selected = (crossing >= min_pixels) & (stats[:, cv.CC_STAT_AREA] >= min_pixels * 2)
    selected[0] = False
    return selected[labels]


def _crossing_fabric(tile, u, axis, shape, hands, cloth):
    """Protect textured ridges that connect both sides in a similar colour family."""
    h, s, v = cv.split(cv.cvtColor(tile, cv.COLOR_RGB2HSV))
    # U is perpendicular to the prop. Exclude a shortcut around the ends of the
    # projected outline. Overlapping hue bins allow highlights on folds.
    left, right = u < -0.06, u > 1.06
    eligible = (s > 38) & (v > 17) & (axis > 0.12) & (axis < 0.88) & ~hands
    visible = shape & ~hands & ~cloth
    limit = min(0.5 * visible.sum(), visible.sum() - 0.10 * shape.sum())
    if limit < 1:
        return np.zeros_like(shape)
    result = np.zeros_like(shape)
    hue = h.astype(np.int16)
    kernel = np.ones((3, 3), np.uint8)
    for angle in range(0, 180, 20):
        delta = np.abs(hue - angle)
        color = eligible & ((delta < 18) | (delta > 162))
        if not (color & left).any() or not (color & right).any():
            continue
        field = cv.morphologyEx(np.asarray(color, dtype=np.uint8), cv.MORPH_CLOSE, kernel)
        labels, component = cv.connectedComponents(field)
        crosses = (np.bincount(component[left], minlength=labels) >= 9) & (
            np.bincount(component[right], minlength=labels) >= 9
        )
        crosses[0] = False
        count = np.bincount(component[visible], minlength=labels)
        crosses &= (count >= 12) & (count <= limit)
        result |= crosses[component]
    # A broad band with the same hue as most of the prop can be the jade hilt
    # itself, especially against a green robe. Keep only local transverse runs.
    result = cv.dilate(np.asarray(result, dtype=np.uint8), kernel) > 0
    return result if (result & visible).sum() <= limit else np.zeros_like(shape)


def occlusion(tile, shape, quad):
    r, g, b = cv.split(tile.astype(np.int16))
    # Chromaticity rather than raw skin brightness. Reject strongly saturated red lacquer,
    # highly yellow gold, and green ornaments.
    # Only grow through the sides of the selected part. At the axial ends the sword
    # often continues beyond the quad. Counting that continuation as fabric erases it.
    unit = np.asarray([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    m = cv.getPerspectiveTransform(quad, unit)
    yy, xx = np.ogrid[: tile.shape[0], : tile.shape[1]]
    denom = m[2, 0] * xx + m[2, 1] * yy + m[2, 2]
    u = (m[0, 0] * xx + m[0, 1] * yy + m[0, 2]) / np.maximum(denom, 1e-4)
    sides = (u < -0.07) | (u > 1.07)
    skin = (
        (r > 46)
        & (r > g + 7)
        & (g >= b - 4)
        & (r > b + 12)
        & ((g - b) < 1.36 * (r - g) + 8)
        & (r - b < 0.74 * r + 9)
    )
    kernel = np.ones((3, 3), np.uint8)
    skin = cv.morphologyEx(np.asarray(skin, dtype=np.uint8), cv.MORPH_CLOSE, kernel)
    # A brass guard can fall inside the broad warm-colour band. Require a connected
    # redder seed, then allow the softer band for creases in the immediate neighbourhood.
    seed = (skin > 0) & (r - g > 10) & (g - b < 0.81 * (r - g) + 2)
    fingers = _connected(
        cv.morphologyEx(np.asarray(seed, dtype=np.uint8), cv.MORPH_CLOSE, kernel), sides & ~shape, 9
    )
    hands = (cv.dilate(np.asarray(fingers, dtype=np.uint8), kernel, iterations=3) > 0) & (skin > 0)
    hands = cv.dilate(np.asarray(hands, dtype=np.uint8), kernel) > 0
    # A large smooth region continuing across a silhouette is a possible sleeve or
    # background, independent of hue. Do not assume the actor always wears green.
    high = cv.dilate(tile, kernel)
    low = cv.erode(tile, kernel)
    flat = (high - low).max(axis=2) < 21
    cloth = _connected(flat & ~hands, sides & ~shape, 16)
    cloth = (cv.dilate(np.asarray(cloth, dtype=np.uint8), kernel) > 0) & ~hands
    axis = (m[1, 0] * xx + m[1, 1] * yy + m[1, 2]) / np.maximum(denom, 1e-4)
    cloth |= _crossing_fabric(tile, u, axis, shape, hands, cloth) & ~hands
    return shape & hands, shape & cloth


def _resample(texture, matrix, size):
    """Average subpixel samples, keeping the exact mask raster and the centre of each pixel.

    A large engraved reference often projects to a strip only 20 px wide. Bilinear
    sampling alone causes phase-dependent glints even if the outline tracks well.
    """
    w, h = size
    # Bound the working set even when a narrow rotated part spans the whole frame.
    factor = 4 if w * h <= 120_000 else 2
    offset = (factor - 1) / 2
    zoom = np.asarray([[factor, 0, offset], [0, factor, offset], [0, 0, 1]], dtype=np.float64)
    samples = cv.warpPerspective(texture, zoom @ matrix, (w * factor, h * factor))
    reduced = cv.resize(samples, size, interpolation=cv.INTER_AREA)
    # RGB is premultiplied by the binary reference contour before interpolation.
    alpha = np.maximum(reduced[:, :, 3:4].astype(np.float32), 1)
    mapped = np.minimum(np.rint(reduced[:, :, :3] * (255.0 / alpha)), 255).astype(np.uint8)
    outline = cv.warpPerspective(texture[:, :, 3], matrix, size, flags=cv.INTER_LINEAR)
    return mapped, outline


def layer(frame, ref, q, texture_quad=None):
    h, w = frame.shape[:2]
    l, t = np.maximum(np.floor(q.min(axis=0)).astype(int) - 14, 0)
    r, b = np.minimum(np.ceil(q.max(axis=0)).astype(int) + 15, [w, h])
    tile = frame[t:b, l:r]
    projected = q - np.asarray([l, t], dtype=np.float32)
    texture, corners = ref
    m = cv.getPerspectiveTransform(corners, projected)
    image, outline = _resample(texture, m, (int(r - l), int(b - t)))
    polygon = np.zeros(tile.shape[:2], np.uint8)
    cv.fillConvexPoly(polygon, np.asarray(np.rint(projected), dtype=np.int32), 1)
    shape = (outline >= 128) & (polygon > 0)
    if texture_quad is not None and not np.array_equal(texture_quad, q):
        # Hold the verified silhouette and foreground fixed. Reproject engraving
        # only where the stabilized texture is valid; do not move the underlying hand mask.
        new = cv.getPerspectiveTransform(corners, texture_quad - np.asarray([l, t], np.float32))
        aligned, alpha = _resample(texture, new, (int(r - l), int(b - t)))
        weight = (alpha.astype(np.float32) / 255.0)[:, :, None]
        image = np.rint(image * (1 - weight) + aligned * weight).astype(np.uint8)
    hand, sleeve = occlusion(tile, shape, projected)
    region = (slice(t, b), slice(l, r))
    return region, image, shape, hand, sleeve


def composite(dest, review, patch, allowed, strength, *, feather=2.6):
    # Feather strictly *inside* permitted pixels, with a clean hard exclusion at the hand.
    inside = cv.distanceTransform(np.asarray(allowed, dtype=np.uint8), cv.DIST_L2, 3)
    alpha = (np.minimum(1.0, inside / feather) * strength)[:, :, None]
    selected = allowed & (inside > 0)
    blended = np.rint(dest * (1 - alpha) + patch * alpha).clip(0, 255).astype(np.uint8)
    dest[selected] = blended[selected]
    review[selected] = np.asarray(
        0.44 * review[selected] + 0.56 * np.asarray([8, 223, 151], dtype=np.float32), dtype=np.uint8
    )
    return int(selected.sum())
