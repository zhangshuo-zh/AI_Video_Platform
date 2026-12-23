"""Track a small belt fitting by appearance. Never propagate an invisible point."""

from __future__ import annotations
import cv2 as cv
import numpy as np

from . import fittings


def _seeds(frames):
    seeds: list[list[int] | None] = []
    for frame in frames:
        h, w = frame.shape[:2]
        scale = min(1.0, 768 / h, 896 / w)
        small = (
            frame
            if scale == 1
            else cv.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv.INTER_AREA)
        )
        pair = fittings.pair(cv, np, small)
        if not pair:
            seeds.append(None)
            continue
        x, y, u, v = pair
        # The bright spot lies on the outer edge. Move towards the centre of the cap.
        seeds.append([round((x + 0.12 * (u - x)) / scale), round((y + 0.05 * (v - y)) / scale)])
    return seeds


def _match(frame, gray, bank, radius):
    h, w = gray.shape
    candidates = []
    for x, y, ref in bank:
        # A local search, never a global hunt across other props or faces.
        l, t = max(0, x - 6 * radius), max(0, y - 6 * radius)
        tile = gray[t : y + 6 * radius, l : x + 6 * radius]
        scores = cv.matchTemplate(tile, ref, cv.TM_CCOEFF_NORMED)
        _, score, _, (a, b) = cv.minMaxLoc(scores)
        if score < 0.61:
            continue
        cx, cy = l + a + radius, t + b + radius
        if cy < h * 0.38 or cx >= w:
            continue
        k = max(3, round(radius * 0.70))
        r, g, blue = cv.split(frame[cy - k : cy + k, cx - k : cx + k].astype(np.int16))
        jade = (g > r * 1.12) & (blue > r * 1.01) & (g >= 44)
        # A blue-green sleeve can mimic a cap in grayscale. Also require the warm metal rim.
        rim = (r > g) & (g > blue + 5) & (r > 35)
        if rim.mean() > 0.035 and 0.065 < jade.mean() < 0.68 and (r < 68).mean() > 0.18:
            candidates.append((score, cx, cy))
    candidates.sort(reverse=True)
    if not candidates:
        return None
    best, x, y = candidates[0]
    if any(s > best - 0.045 and np.hypot(u - x, v - y) > radius for s, u, v in candidates[1:]):
        return None
    return [x, y]


def locate(frames, grays):
    """Input must be a single shot. Require a pair of independent seeds and temporal support."""
    seeds = _seeds(frames)
    radius = max(7, round(frames.shape[1] * 0.023))
    bank = []
    for i, p in enumerate(seeds):
        if not p or not any(
            q and j != i and np.linalg.norm(np.subtract(q, p)) < 1.4 * radius
            for j, q in enumerate(seeds)
            if abs(j - i) <= 2
        ):
            continue
        x, y = p
        if min(x, y) < radius:
            continue
        tile = grays[i][y - radius : y + radius, x - radius : x + radius]
        if tile.shape == (radius * 2, radius * 2) and tile.std() > 12:
            bank.append((x, y, tile))
    if len(bank) < 2:
        return [dict(point=None, state="unseen", seed=p) for p in seeds]
    bank = [bank[i] for i in np.linspace(0, len(bank) - 1, min(len(bank), 6), dtype=int)]
    observations = [_match(frame, g, bank, radius) for frame, g in zip(frames, grays, strict=True)]
    rows = []
    for i, (seed, p) in enumerate(zip(seeds, observations, strict=True)):
        if p and not any(
            q and np.linalg.norm(np.subtract(p, q)) < radius
            for j, q in enumerate(observations)
            if abs(i - j) == 1
        ):
            p = None
        state = "hidden" if p is None else "seen" if seed else "recovered"
        rows.append(dict(point=p, state=state, seed=seed))
    return rows
