"""Resolve competing blade hypotheses before optical flow, within a single shot."""

from __future__ import annotations
from math import dist
import cv2 as cv
import numpy as np
from PIL import Image
from . import blade, optical, temporal


def pigment(reference):
    if reference is None:
        return None
    pixels = optical.canonical(*reference)
    hsv = cv.cvtColor(pixels[:, :, :3], cv.COLOR_RGB2HSV)
    h, s, v = cv.split(hsv)
    mask = (s > 30) & (v > 34) & (pixels[:, :, 3] > 150)
    if mask.mean() < 0.18:
        return None
    a = np.exp(h[mask].astype(float) * (np.pi * 1j / 90)).mean()
    return float(np.angle(a) * 90 / np.pi % 180) if abs(a) > 0.65 else None


def evidence(frame, hit, hue):
    """Search for exposed hilt along the axis and its surround, excluding the blade itself."""
    if hue is None:
        return 0.0
    w = hit["width"]
    u = np.subtract(hit["end"], hit["guard"]).astype(np.float32)
    u /= max(np.linalg.norm(u), 1.0)
    q = temporal.rectangle(np.asarray(hit["guard"]) - 5.8 * w * u, u, 3.4 * w, 8.8 * w)
    tile = optical.canonical(frame, q)
    h, s, v = cv.split(cv.cvtColor(tile, cv.COLOR_RGB2HSV))
    d = np.abs(h.astype(float) - hue)
    matches = (np.minimum(d, 180 - d) < 22) & (s > 43) & (v > 37)
    # Green or blue at the exposed grip is stronger evidence than a broad patch of robe.
    narrow = matches[:, 12:20].astype(np.float32)
    band = cv.blur(narrow, (7, 9)).max()
    return round(float(0.65 * band + 0.35 * matches.mean()), 4)


def distinct(hits):
    keep: list[dict] = []
    for hit in hits:
        if not blade.plausible(hit) or hit["support"] < 21:
            continue
        # During a draw the other hand can look like an opposing guard on the very same edge.
        if any(
            max(dist(x["guard"], hit["end"]), dist(x["end"], hit["guard"]))
            < 2.6 * max(x["width"], hit["width"])
            for x in keep
        ):
            continue
        if all(dist(x["guard"], hit["guard"]) > 1.75 * max(x["width"], hit["width"]) for x in keep):
            keep.append(hit)
    return keep[:4]


def choose(frame, choices, hue):
    if len(choices) < 2:
        return None, "unresolved"
    ranked = sorted([(evidence(frame, hit, hue), i) for i, hit in enumerate(choices)], reverse=True)
    (score, n), (other, _) = ranked[:2]
    pick = choices[n]
    if any(
        dist(hit["guard"], pick["guard"]) < 4.6 * max(pick["width"], hit["width"])
        for hit in choices
        if hit is not pick
    ):
        return None, "overlap"
    if score < 0.24 or score - other < 0.16:
        return None, "ambiguous"
    return pick, "matched"


def consistent(prev, hit):
    u = np.subtract(prev["end"], prev["guard"])
    v = np.subtract(hit["end"], hit["guard"])
    return dist(prev["guard"], hit["guard"]) < 4.4 * max(
        prev["width"], hit["width"]
    ) and u @ v > 0.65 * np.linalg.norm(u) * np.linalg.norm(v)


def associate(frames, hue):
    raw = [blade.proposals(Image.fromarray(f)) for f in frames]
    choices = [distinct(hits) for hits in raw]
    multi = [len(row) > 1 for row in choices]
    # A single split highlight cannot turn an entire shot into a two-person lock.
    crowded = any(sum(multi[i : i + 5]) >= 3 for i in range(len(multi)))
    if not crowded:
        single = [blade.choose(hits) for hits in raw]
        return returns(frames, [h if blade.plausible(h) else None for h in single])
    picked: list[dict | None] = [None] * len(frames)
    states = ["unresolved"] * len(frames)
    run: list[tuple[int, dict]] = []
    for i, (frame, candidates) in enumerate(zip(frames, choices, strict=True)):
        hit, reason = choose(frame, candidates, hue)
        if hit is None or (run and not consistent(run[-1][1], hit)):
            run = []
        if hit is None:
            states[i] = reason
            continue
        run.append((i, hit))
        if len(run) >= 3:
            for j, item in run[-3:]:
                picked[j] = item
                states[j] = "matched"
    return picked, states


def _fingerprint(frame, hit):
    u = np.subtract(hit["end"], hit["guard"]).astype(np.float32)
    u /= max(1.0, np.linalg.norm(u))
    width = hit["width"]
    q = temporal.rectangle(hit["guard"] - 2.2 * width * u, u, 3.5 * width, 7 * width)
    tile = optical.canonical(frame, q)
    return cv.resize(tile, (6, 10), interpolation=cv.INTER_AREA).astype(np.float32)


def returns(frames, picks):
    """Verify a new run after a long disappearance against the pre-gap grip, not its last location."""
    states = ["single"] * len(frames)
    seen: list[int] = []
    i = 0
    while i < len(frames):
        if not picks[i]:
            i += 1
            continue
        j = i + 1
        while j < len(frames) and picks[j] and consistent(picks[j - 1], picks[j]):
            j += 1
        if j - i == 1 and len(seen) >= 3 and i - seen[-1] >= 7:
            # Leave isolated signals to the existing independent three-frame detector.
            picks[i] = None
            i = j
            continue
        if len(seen) >= 3 and i - seen[-1] >= 7:
            library = [_fingerprint(frames[k], picks[k]) for k in seen[-6:]]

            def similar(hit, k):
                if not 0.53 < hit["width"] / picks[seen[-1]]["width"] < 1.85:
                    return False
                patch = _fingerprint(frames[k], hit)
                return any(
                    optical._similarity(patch.ravel(), ref.ravel()) > 0.48
                    and np.abs(patch - ref).mean() < 44
                    for ref in library
                )

            n = sum(similar(picks[k], k) for k in range(i, min(j, i + 3)))
            if j - i < 3 or n < 2:
                picks[i:j] = [None] * (j - i)
                states[i:j] = ["unverified"] * (j - i)
                i = j
                continue
            states[i:j] = ["returned"] * (j - i)
        seen.extend(range(i, j))
        i = j
    return picks, states
