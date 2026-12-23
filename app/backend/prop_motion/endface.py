"""End-face observations when a long scabbard foreshortens during a turn."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import scabbard, temporal, optical


def _gold(tile):
    r, g, b = cv.split(tile.astype(np.int16))
    return (r >= g - 8) & (r > 112) & (g > 89) & (b < g - 17) & (g - b > 0.66 * (r - g))


def _disk(field, radius):
    size = 2 * round(radius) + 1
    disc = cv.getStructuringElement(cv.MORPH_ELLIPSE, (size, size)).astype(np.float32)
    return cv.filter2D(
        field.astype(np.float32), -1, disc / disc.sum(), borderType=cv.BORDER_CONSTANT
    )


def candidates(frame, prediction, width):
    h, w = frame.shape[:2]
    if not (0 <= prediction[0] < w and 0 <= prediction[1] < h):
        return
    x, y = np.maximum(np.floor(prediction - 5.0 * width).astype(int), 0)
    tile = frame[
        y : min(round(prediction[1] + 5 * width), h), x : min(round(prediction[0] + 5 * width), w)
    ]
    if min(tile.shape[:2]) < width * 1.5:
        return
    r, g, b = cv.split(tile.astype(np.int16))
    metal = _gold(tile)
    core = _disk(metal, width * 0.33)
    ring = _disk(metal, width * 0.78)
    skin = (r > 90) & (r > g + 14) & (g - b < (r - g) * 1.06 + 6) & (g > b - 5) & (b > 0.23 * r)
    grip = cv.boxFilter(
        skin.astype(np.float32), -1, (round(6 * width),) * 2, borderType=cv.BORDER_CONSTANT
    )
    signal = 1.25 * core - 0.83 * ring + 0.18 * _disk(g, width * 0.36) / 220
    valid = (core > 0.63) & (grip > 0.032) & (signal > 0.52)
    local = cv.dilate(signal, np.ones((max(3, int(width * 0.7)) | 1,) * 2, np.uint8))
    for a, d in np.argwhere(valid & (signal >= local)):
        center = np.asarray([x + d, y + a], np.float32)
        delta = float(np.linalg.norm(center - prediction) / width)
        if delta < 1.55 and min(x + d, y + a, w - 1 - x - d, h - 1 - y - a) > 0.38 * width:
            yield float(signal[a, d] - 0.42 * delta), center, float(core[a, d]), float(grip[a, d])


def stem(frame, center, width):
    angles = np.arange(48, dtype=np.float32) * np.pi / 24
    axes = np.column_stack([np.cos(angles), np.sin(angles)]).astype(np.float32)
    normals = np.column_stack([-axes[:, 1], axes[:, 0]])
    t = np.linspace(0.55, 3.25, 28, dtype=np.float32)
    off = np.linspace(-0.28, 0.28, 7, dtype=np.float32)
    pts = center + width * (
        t[None, :, None, None] * axes[:, None, None, :]
        + off[None, None, :, None] * normals[:, None, None, :]
    )
    data = cv.remap(
        frame,
        pts[..., 0].reshape(48, -1).astype(np.float32),
        pts[..., 1].reshape(48, -1).astype(np.float32),
        cv.INTER_LINEAR,
    ).reshape(48, len(t), len(off), 3)
    r, g, b = data.astype(np.int16).transpose(3, 0, 1, 2)
    dark = (r >= g) & (r > 23) & (g > b + 3) & (r < 131) & (g < 104)
    skin = (r > 84) & (r > g + 12) & (g - b < (r - g) * 1.16 + 4) & (g > b - 5) & (b > 0.22 * r)
    score = dark[:, :10].mean((1, 2)) + 0.4 * skin[:, 12:].mean((1, 2))
    j = score.argmax()
    return axes[j], round(float(score[j]), 3)


def follow(frames, poses, labels):
    """Only a verified extended side track can seed a turn. Ignore isolated discs."""
    found: dict[int, dict] = {}
    for stop in range(3, len(poses)):
        if labels[stop] != "lost" or labels[stop - 3 : stop] != ["independent"] * 3:
            continue
        last, direction = scabbard.direction(poses[stop - 1])
        prev, _ = scabbard.direction(poses[stop - 2])
        size = float(np.linalg.norm(poses[stop - 1][0] - poses[stop - 1][1]))
        if not 8 <= size <= 70:
            continue
        delta = last - prev
        last = last + direction * size * 0.34
        run = []
        for i in range(stop, len(poses)):
            if labels[i] != "lost":
                break
            hits = sorted(candidates(frames[i], last + 0.87 * delta, size), key=lambda x: -x[0])
            if not hits:
                break
            score, center, core, grip = hits[0]
            if score < 0.42 or any(
                s > score - 0.13 and np.linalg.norm(p - center) > size * 0.78
                for s, p, _, _ in hits[1:]
            ):
                break
            axis, barrel = stem(frames[i], center, size)
            delta = 0.7 * (center - last) + 0.3 * delta
            last = center
            run.append((i, center, axis, barrel, core, grip))
        if len(run) < 3:
            continue
        for j, (i, center, axis, barrel, core, grip) in enumerate(run):
            # A disc alone gives no roll angle. Require a turned stem on consecutive frames.
            turned = (
                barrel > 1.05
                and np.dot(axis, direction) < -0.4
                and any(
                    s > 1.05 and np.dot(v, axis) > 0.91 and i != other
                    for other, _, v, s, _, _ in run[max(0, j - 1) : j + 2]
                )
            )
            if turned:
                quad = temporal.rectangle(
                    center + axis * size * 1.01, axis, size * 0.68, size * 1.02
                )
            else:
                quad = temporal.rectangle(center, [0, 1], size * 0.76, size * 0.76)
            if not optical._within(quad, frames[i].shape[:2]):
                break
            found[i] = dict(
                quad=quad,
                view="reverse" if turned else "end",
                point=center.astype(int).tolist(),
                metal=round(core, 3),
                grip=round(grip, 3),
                stem=barrel,
            )
    return found
