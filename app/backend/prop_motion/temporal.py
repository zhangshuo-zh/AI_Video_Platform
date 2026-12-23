"""Fuse observations in object coordinates, never across cuts or unverified occlusion."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import optical


def shots(grays):
    first = 0
    prev = None
    for i, g in enumerate(grays):
        tile = cv.resize(g, (48, 32), interpolation=cv.INTER_AREA)
        if prev is not None and cv.absdiff(tile, prev).mean() > 41:
            yield first, i
            first = i
        prev = tile
    yield first, len(grays)


def rectangle(center, unit, width, length):
    u = np.asarray(unit, dtype=np.float32)
    c = np.asarray(center, dtype=np.float32)
    n = np.asarray([u[1], -u[0]], dtype=np.float32) * width * 0.5
    a, b = c - u * length * 0.5, c + u * length * 0.5
    return np.asarray([a - n, a + n, b + n, b - n], dtype=np.float32)


def walk(grays, start, stop, step, quad):
    """Short bidirectional searches in the unpainted images, checked at every step."""
    last = grays[start]
    reference = optical.canonical(last, quad)
    if reference.std() < 7:
        return
    area = cv.contourArea(quad)
    if area < 24:
        return
    q = quad
    for j in range(start + step, stop, step):
        gray = grays[j]
        hit = optical._advance(last, gray, q)
        if hit is None:
            return
        nxt, support = hit
        if (
            support < 0.15
            or not 0.52 * area <= cv.contourArea(nxt) <= 1.72 * area
            or not optical._within(nxt, gray.shape)
        ):
            return
        sample = optical.canonical(gray, nxt)
        if sample.std() < 7 or optical._similarity(sample, reference) < 0.27:
            return
        yield j, nxt
        last, q = gray, nxt


def _agree(a, b):
    radius = max(4.0, 0.23 * np.linalg.norm(a[1] - a[0]))
    return np.linalg.norm(a - b, axis=1).mean() < radius and np.dot(a[1] - a[0], b[1] - b[0]) > 0


def _fill(grays, raw, keys):
    poses = list(raw)
    states = ["lost" if q is None else "anchor" if i in keys else "ok" for i, q in enumerate(poses)]
    indices = [i for i, q in enumerate(raw) if q is not None]
    for start, stop in zip(indices, indices[1:]):
        if not 1 < stop - start <= 6:
            continue
        forward = dict(walk(grays, start, stop, 1, poses[start]))
        backward = dict(walk(grays, stop, start, -1, poses[stop]))
        for i in range(start + 1, stop):
            if i not in forward or i not in backward:
                continue
            a, b = forward[i], backward[i]
            if _agree(a, b):
                poses[i] = (a * (stop - i) + b * (i - start)) / (stop - start)
                states[i] = "recovered"
            else:
                states[i] = "conflict"
    return poses, states


def _consensus(samples, q):
    # Robust centre rejects one-frame outliers (glints and shimmering weapon edges).
    points = np.asarray(samples)
    middle = np.median(points, axis=0)
    dist = np.linalg.norm(points - middle, axis=2).mean(axis=1)
    scale = max(2.0, np.linalg.norm(q[1] - q[0]) * 0.10)
    weights = 1.0 / (1 + (dist / scale) ** 2)
    return np.average(points, axis=0, weights=weights).astype(np.float32)


def stabilize(grays, raw, strength=1.0, keys=()):
    """The caller passes one cut-free span. Gaps need agreement, smoothing alone cannot fill them."""
    if not strength:
        return list(raw), ["lost" if q is None else "ok" for q in raw]
    poses, states = _fill(grays, raw, keys)
    votes = [[] if q is None else [q] for q in poses]
    for i, q in enumerate(poses):
        if q is None:
            continue
        for step in (-1, 1):
            end = min(len(poses), i + 5) if step > 0 else max(-1, i - 5)
            for j, projected in walk(grays, i, end, step, q):
                if poses[j] is None:
                    break
                if (
                    np.linalg.norm((projected - poses[j]).mean(axis=0))
                    > np.linalg.norm(q[0] - q[1]) * 0.62
                ):
                    break
                if np.dot(projected[1] - projected[0], poses[j][1] - poses[j][0]) <= 0:
                    break
                votes[j].append(projected)
                if j in keys:
                    break
    filtered = []
    for i, q in enumerate(poses):
        if q is None or i in keys or len(votes[i]) < 3 or not strength:
            filtered.append(q)
            continue
        target = _consensus(votes[i], q)
        # Reflections can double the measured blade width without a corresponding
        # zoom. Use only the contiguous local neighbourhood for the scale prior.
        widths = []
        for direction in (-1, 1):
            for distance in range(1, 6):
                j = i + direction * distance
                if not 0 <= j < len(poses) or poses[j] is None:
                    break
                widths.append(np.linalg.norm(poses[j][0] - poses[j][1]))
        if len(widths) >= 4:
            scale = np.median(widths) / max(1.0, np.linalg.norm(target[0] - target[1]))
            center = target.mean(axis=0)
            target = center + (target - center) * np.clip(scale, 0.63, 1.46)
        delta = target - q
        # Bound corrections in original pixels. A fast true movement follows flow, not a camera average.
        limit = min(10.0, np.linalg.norm(q[1] - q[0]) * 0.27)
        corrected = q + delta * (
            strength * min(1.0, limit / max(0.01, np.linalg.norm(delta, axis=1).max()))
        )
        filtered.append(
            corrected.astype(np.float32) if optical._within(corrected, grays[i].shape) else q
        )
    # With a stationary part flow from the moving fingers may add shake. Keep
    # observations when the matched centres became less stable.
    matched = [b if a is not None else None for a, b in zip(raw, filtered, strict=True)]
    if (optical.jitter(matched) or 0) > (optical.jitter(raw) or 0):
        filtered = [a if a is not None else b for a, b in zip(raw, filtered, strict=True)]
    return filtered, states
