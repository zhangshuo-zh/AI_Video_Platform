"""Stabilize rigid ornament geometry and its illumination in object space only."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import optical


def runs(poses):
    transitions = np.diff([0, *[int(q is not None) for q in poses], 0])
    yield from np.flatnonzero(transitions).reshape(-1, 2).tolist()


def _links(grays, data):
    """Neighbour displacements inferred from observed source texture, never from our render."""
    pairs = []
    for i, q in enumerate(data[:-1]):
        hit = optical._advance(grays[i], grays[i + 1], q)
        if not hit or hit[1] < 0.18:
            continue
        nxt, support = hit
        size = np.linalg.norm(q[1] - q[0])
        error = np.linalg.norm(nxt - data[i + 1], axis=1).mean()
        if error > 0.26 * size:
            continue
        forward = optical._similarity(
            optical.canonical(grays[i], q), optical.canonical(grays[i + 1], nxt)
        )
        if forward < 0.38:
            continue
        back = optical._advance(grays[i + 1], grays[i], nxt)
        if back is None or np.linalg.norm(back[0] - q, axis=1).mean() > 2.5:
            continue
        pairs.append((i, nxt - q, float(min(support * 2.0, 1.0) * forward)))
    return pairs


def _regularize(points, amount, pairs, follow):
    n = len(points)
    diff = np.diff(np.eye(n), n=2, axis=0)
    system = np.eye(n) + amount * (diff.T @ diff)
    rhs = points.reshape(n, -1).astype(float)
    for i, delta, confidence in pairs:
        weight = follow * confidence
        system[i : i + 2, i : i + 2] += weight * np.array([[1.0, -1.0], [-1.0, 1.0]])
        rhs[i] -= weight * delta.ravel()
        rhs[i + 1] += weight * delta.ravel()
    return np.linalg.solve(system, rhs).reshape(points.shape)


def polish(poses, grays, strength, links):
    shape = grays[0].shape
    if not strength:
        return poses
    result = list(poses)
    for first, stop in runs(poses):
        if stop - first < 4:
            continue
        data = np.asarray(poses[first:stop])
        centers = data.mean(axis=1, keepdims=True)
        offsets = data - centers
        # The engraved pattern needs steadier scale and angle than the centre path.
        pairs = _links(grays[first:stop], data)
        for i, delta, _ in pairs:
            links[first + i] = [data[i].tolist(), (data[i] + delta).tolist()]
        shifts = [(i, d.mean(axis=0, keepdims=True), w) for i, d, w in pairs]
        turns = [(i, d - d.mean(axis=0), w) for i, d, w in pairs]
        target = _regularize(centers, 1.7 * strength, shifts, 17.0 * strength) + _regularize(
            offsets, 1.6 * strength, turns, 22.0 * strength
        )
        for i, (base, fit) in enumerate(zip(data, target, strict=True)):
            delta = fit - base
            width = np.linalg.norm(base[0] - base[1])
            limit = min(6.0, width * 0.13)
            amount = min(1.0, limit / max(0.01, np.linalg.norm(delta, axis=1).max()))
            new = (base + delta * amount).astype(np.float32)
            if (
                np.all(np.sum((base - centers[i]) * (new - centers[i]), axis=1) > 0)
                and cv.isContourConvex(new)
                and optical._within(new, shape)
                and 0.78 * cv.contourArea(base)
                <= cv.contourArea(new)
                <= 1.24 * cv.contourArea(base)
            ):
                result[i + first] = new
    return result


def tones(gray, poses):
    """Compute light from the unmodified prop, without borrowing pixels from adjacent hands."""
    levels: list[int | None] = [None] * len(poses)
    for first, stop in runs(poses):
        samples = [
            float(np.median(optical.canonical(gray[i], poses[i])[10:-10, 4:-4]))
            for i in range(first, stop)
        ]
        for i in range(len(samples)):
            window = samples[max(0, i - 4) : i + 5]
            levels[first + i] = int(round(float(np.median(window))))
    return levels


def light(patch, shape, level):
    if level is None or not shape.any():
        return patch
    lum = cv.cvtColor(patch, cv.COLOR_RGB2GRAY)
    # Offset only the base tone. Keep the engraving's contrast and mask unchanged.
    lift = np.clip((level - float(np.median(lum[shape]))) * 0.76, -55.0, 25.0)
    return np.clip(np.rint(patch.astype(np.float32) + lift), 0, 255).astype(np.uint8)
