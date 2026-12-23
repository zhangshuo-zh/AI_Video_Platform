"""Reacquire an exited guard from a moving pair of blade edges and a grip, without extrapolating."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import blade, optical, temporal


def metal(rgb):
    r, g, b = cv.split(rgb.astype(np.int16))
    return (r >= g - 4) & (g > b + 15) & (g - b > (r - g) * 0.82) & (r > 85)


def _find(rgb, gray, scale):
    hits = []
    for center, u, n, w, support in blade._pairs(gray):
        if not 0.29 * scale < w < 0.72 * scale or support < max(2.7 * w, scale * 1.24):
            continue
        strip = blade._sample(rgb, center, u, n, w)
        for sign in (1, -1):
            sample = strip if sign == 1 else strip[:, ::-1]
            brass = metal(sample).astype(np.float32)
            wings = np.minimum(brass[:7].mean(0), brass[-7:].mean(0))
            strength = cv.blur(wings[None], (max(3, round(0.45 * w)) | 1, 1))[0]
            # Guard must lie before the observed edge pair and after a broad skin patch.
            start = max(0, 900 - round(26 * w))
            for j in np.flatnonzero(
                (strength > 0.30)
                & (
                    strength
                    == cv.dilate(strength[None], np.ones((1, round(2 * w) | 1), np.uint8))[0]
                )
            ):
                if not start < j < 900 - 0.9 * w:
                    continue
                grip = blade._grip(sample, int(j), w)
                if grip < 0.21:
                    continue
                section = sample[8:-8, j + round(1.6 * w) : j + round(5 * w)]
                r, g, b = section.mean(0).T
                if ((b > r - 14) & (b > 51) & (g < b + 30)).mean() < 0.42:
                    continue
                axis = u * sign
                location = center + axis * (j - 900)
                quad = temporal.rectangle(location, axis, 2.94 * w, 0.97 * w)
                if not optical._within(quad, gray.shape):
                    continue
                weight = float(strength[j]) * min(1.0, 2.3 * grip) * min(1.0, support / (4 * w))
                hits.append((weight, quad, round(grip, 3), round(float(strength[j]), 3)))
    if not hits:
        return None
    hits.sort(key=lambda h: -h[0])
    score, q, skin, gold = hits[0]
    if any(s > 0.76 * score and np.linalg.norm((q - p).mean(0)) > scale for s, p, _, _ in hits[1:]):
        return None
    return dict(quad=q, grip=skin, metal=gold, point=np.rint(q.mean(0)).astype(int).tolist())


def _compatible(a, b):
    u, v = a["quad"], b["quad"]
    axis = u[2] - u[1]
    other = v[2] - v[1]
    w = np.linalg.norm(u[1] - u[0])
    return (
        0.62 * w < np.linalg.norm(v[1] - v[0]) < 1.64 * w
        and np.linalg.norm(u.mean(0) - v.mean(0)) < w * 1.69
        and np.dot(axis, other) > 0.81 * np.linalg.norm(axis) * np.linalg.norm(other)
    )


def follow(frames, grays, poses, labels):
    """Require an outward exit and at least three consecutive, mutually consistent hits."""
    found: dict[int, dict] = {}
    h, w = grays[0].shape
    for start in range(3, len(poses) - 2):
        if labels[start] != "lost" or any(x is None for x in poses[start - 3 : start]):
            continue
        a, _, last = poses[start - 3 : start]
        scale = float(np.linalg.norm(last[0] - last[1]))

        def edge(q):
            x, y = q.mean(0)
            return min(x, y, w - x, h - y)

        if edge(last) > 1.18 * scale or edge(last) > edge(a) - 0.12 * scale:
            continue
        # Estimate appearance only from the last visible part of this same guard.
        colors = [
            metal(optical.canonical(frames[i], poses[i])).mean()
            for i in range(max(0, start - 6), start)
            if poses[i] is not None
        ]
        if np.median(colors) < 0.21:
            continue
        run: list[tuple[int, dict]] = []
        for j in range(start, len(poses) + 1):
            stop = j == len(poses) or labels[j] != "lost"
            hit = None if stop else _find(frames[j], grays[j], scale)
            if not hit or (run and not _compatible(run[-1][1], hit)):
                if len(run) >= 3:
                    found.update(run)
                run = []
            if stop:
                break
            if hit:
                run.append((j, hit))
    return found
