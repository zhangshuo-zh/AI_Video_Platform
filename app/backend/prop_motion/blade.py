"""Silver blade proposals from opposing edges. No fixed screen side or pose coordinates."""

from __future__ import annotations

from math import dist

import cv2 as cv
import numpy as np


def _pairs(gray):
    lines = cv.createLineSegmentDetector(0).detect(gray)[0]
    if lines is None:
        return
    lines = lines.reshape(-1, 2, 2)
    delta = lines[:, 1] - lines[:, 0]
    lens = np.linalg.norm(delta, axis=1)
    indices = np.argsort(-lens)[:160]
    indices = indices[lens[indices] > 19]
    lines, length = lines[indices], lens[indices]
    dirs = delta[indices] / length[:, None]
    centers = lines.mean(axis=1)
    # Opposite polarity distinguishes a narrow stripe from a single interrupted edge.
    i, j = np.where(np.triu(dirs @ dirs.T < -0.994, k=1))
    u = dirs[i] - dirs[j]
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    n = np.stack((-u[:, 1], u[:, 0]), axis=1)
    offset = centers[i] - centers[j]
    widths = np.abs((offset * n).sum(axis=1))
    gap = np.abs((offset * u).sum(axis=1))
    support = np.minimum(length[j], (length[i] + length[j]) / 2 - gap)
    good = (widths >= 5) & (widths <= 58) & (support > 15) & (support > widths * 0.63)
    for k in np.argsort(-support * good)[:75]:
        if good[k]:
            yield (
                (centers[i[k]] + centers[j[k]]) / 2,
                u[k],
                n[k],
                float(widths[k]),
                float(support[k]),
            )


def _sample(rgb, center, u, n, w):
    # Sample a fixed-width longitudinal strip, including both hands beyond the blade ends.
    xx = np.arange(-900, 901, dtype=np.float32)
    yy = np.arange(-12, 13, dtype=np.float32)[:, None] * (w / 10)
    return cv.remap(
        rgb, center[0] + xx * u[0] + yy * n[0], center[1] + xx * u[1] + yy * n[1], cv.INTER_LINEAR
    ).astype(np.int16)


def _spans(strip, w):
    r, g, b = strip[9:16].mean(axis=0).T
    steel = (r > 85) & (g > 92) & (b > 90) & (b > r - 12) & (g < r + 39) & (g < b + 16)
    # Allow highlights, reflections and brief crossings without joining disconnected rods.
    bridge = max(3, round(w * 0.38))
    steel = cv.morphologyEx(
        steel[None].astype("uint8"), cv.MORPH_CLOSE, np.ones((1, bridge | 1), "uint8")
    )[0]
    ends = np.flatnonzero(np.diff(np.r_[0, steel, 0])).reshape(-1, 2)
    for a, b in ends:
        if b - a >= max(21, 0.68 * w) and a < 901 + w and b > 899 - w:
            yield int(a), int(b)


def _grip(strip, start, w):
    block = strip[:, max(0, start - round(5.6 * w)) : max(0, start - round(0.75 * w))]
    if block.size == 0:
        return 0.0
    r, g, b = block.transpose(2, 0, 1)
    skin = (
        (r > 75)
        & (r > g + 9)
        & (g > b - 5)
        & (r > b + 15)
        & (g - b < (r - g) * 1.1 + 5)
        & (b > 0.30 * r)
    )
    # Require broad skin support, rather than a thin golden glint.
    return float(skin.mean())


def _candidate(strip, a, b, w, support, guided):
    grip = _grip(strip, a, w)
    if grip < 0.145:
        return None
    middle = strip[:, a:b].mean(axis=2)
    core = middle[9:16].mean(axis=0)
    flanks = np.stack([middle[2:6].mean(axis=0), middle[19:23].mean(axis=0)])
    contrast = np.abs(core - flanks)
    paired = (contrast.min(axis=0) > 20).mean()
    if paired < 0.28:
        return None
    # Brass ferrules protrude further along the blade than a flat jade crossguard.
    section = strip[:, max(0, a - round(2.15 * w)) : a]
    if not section.size:
        return None
    r, g, blue = section.transpose(2, 0, 1)
    gold = (r >= g) & (g > blue + 6) & (g - blue > (r - g) * 0.82) & (r > 46)
    jade = (g > r + 5) & (g > blue) & (g - r < 55) & (r > 67)

    def wings(field):
        return np.minimum(field[:6].mean(axis=0), field[-6:].mean(axis=0))

    metal = wings(gold)
    green = wings(jade)
    strength = cv.blur((metal + 0.65 * green)[None], (max(3, round(0.28 * w)), 1))[0]
    peak = int(strength.argmax())
    wing = strength[peak]
    if guided:
        strength = np.maximum(0.3, strength)
        wing = strength.max()
    if wing < 0.18:
        return None
    # Use the centre of the strongest band, not the first edge of a shiny rim.
    near = np.flatnonzero(strength >= 0.75 * wing)
    shift = section.shape[1] - np.average(near, weights=strength[near])
    core = section[7:18, -round(0.56 * w) :]
    if core.mean() < 63:
        return None
    if shift < w * 0.45 and not guided:
        return None
    score = (
        min(support, b - a, 170)
        * (0.4 + paired)
        * min(1.0, grip * 2.8)
        * min(1.0, w / 12)
        * wing
        * min(1.0, shift / w)
        * min(1.0, w / 17)
    )
    # A mouth needs a second hand AND a material break; ignore a blade cut off by the frame.
    far = strip[6:19, b : b + round(9 * w)]
    other = 0.0
    if far.shape[1] >= round(2 * w):
        rr, gg, bb = far.transpose(2, 0, 1)
        hand = (
            (rr > 83)
            & (rr > gg + 11)
            & (gg > bb - 5)
            & (rr > bb + 16)
            & (gg - bb < (rr - gg) * 0.94)
            & (bb > 0.30 * rr)
        )
        lip = far[:, : round(0.5 * w)]
        warm = (lip[:, :, 0] - lip[:, :, 2]).mean() > 20
        if warm or (15 < lip.mean() < 90):
            other = float(hand.mean())
    return score, a - shift, b, other


def proposals(image, hints=None):
    scale = min(1.0, 768 / max(image.size))
    rgb = np.array(image.resize(tuple(round(s * scale) for s in image.size)))
    gray = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
    candidates = []
    for center, u, n, w, support in _pairs(gray):
        strip = _sample(rgb, center, u, n, w)
        for a, b in _spans(strip, w):
            for direction in (1, -1):
                scored = (
                    _candidate(strip, a, b, w, support, hints is not None)
                    if direction == 1
                    else _candidate(
                        strip[:, ::-1], 1801 - b, 1801 - a, w, support, hints is not None
                    )
                )
                if not scored or (scored[0] < 10 and not hints):
                    continue
                score, start, end, other = scored
                ray = u * direction
                guard = center + ray * (start - 900)
                tip = center + ray * (end - 900)
                if hints:
                    origin, dest = np.array(hints) * scale
                    vec = dest - origin
                    if (
                        ray @ vec < 0.96 * np.linalg.norm(vec)
                        or np.linalg.norm(guard - origin) > w * 2.5
                    ):
                        continue
                    if (tip - origin) @ (vec / np.linalg.norm(vec)) < w:
                        continue
                    guard = origin
                    ray = vec / np.linalg.norm(vec)
                    tip = origin + ray * ((tip - origin) @ ray)
                candidates.append((score, guard, tip, w, other))
    candidates.sort(key=lambda c: -c[0])

    def point(p):
        return np.clip(np.rint(p / scale), [0, 0], np.array(image.size) - 1).astype(int).tolist()

    return [
        dict(
            guard=point(q),
            end=point(tip),
            width=round(w / scale, 2),
            support=round(float(score), 2),
            grip=round(float(other), 3),
        )
        for score, q, tip, w, other in candidates
    ]


def choose(hits, guided=False):
    if not hits:
        return None
    first = hits[0]
    if not guided and any(
        v["support"] > first["support"] * 0.77
        and dist(v["guard"], first["guard"]) > first["width"] * 2
        for v in hits[1:]
    ):
        return None
    return first


def detect(image, hints=None):
    return choose(proposals(image, hints), hints is not None)


def plausible(hit, guided=False):
    if not hit:
        return False
    length = dist(hit["guard"], hit["end"])
    return length > hit["width"] and (guided or hit["grip"] >= 0.1 or length >= 10 * hit["width"])


def visible(image, hints=None):
    hit = detect(image, hints)
    return hit if plausible(hit, hints is not None) else None
