"""Bidirectional, bounded sparse flow for independently moving rigid parts. RGB frames."""

from __future__ import annotations

import cv2 as cv
import numpy as np


def canonical(gray, quad):
    """Texture along the object, independent of its rotation and screen scale."""
    dest = np.asarray([[0, 0], [31, 0], [31, 63], [0, 63]], dtype=np.float32)
    warp = cv.getPerspectiveTransform(np.asarray(quad, dtype=np.float32), dest)
    return cv.warpPerspective(gray, warp, (32, 64), flags=cv.INTER_LINEAR)


def _features(gray, quad):
    mask = np.zeros_like(gray)
    cv.fillConvexPoly(mask, np.asarray(np.rint(quad), dtype=np.int32), 255)
    mask = cv.dilate(mask, np.ones((5, 5), np.uint8))
    pts = cv.goodFeaturesToTrack(gray, 72, 0.012, 3, mask=mask, blockSize=5)
    return pts


def _advance(before, after, quad):
    # Independent forward / reverse flows reject newly occluded points.
    pts = _features(before, quad)
    if pts is None or len(pts) < 5:
        return None
    opts: dict = dict(
        winSize=(19, 19),
        maxLevel=3,
        criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 24, 0.02),
    )
    dest, ok, err = cv.calcOpticalFlowPyrLK(before, after, pts, np.empty_like(pts), **opts)
    back, reverse, _ = cv.calcOpticalFlowPyrLK(after, before, dest, np.empty_like(dest), **opts)
    fb = np.linalg.norm(back - pts, axis=2)
    good = ((ok > 0) & (reverse > 0) & (fb <= 1.8) & (err <= 33)).ravel()
    if good.sum() < 4:
        return None
    matrix, valid = cv.estimateAffinePartial2D(
        pts[good], dest[good], method=cv.RANSAC, ransacReprojThreshold=2.3, maxIters=120
    )
    if matrix is None or valid.sum() < 4 or not np.isfinite(matrix).all():
        return None
    scale = np.linalg.norm(matrix[:, 0])
    if not 0.82 <= scale <= 1.20 or matrix[0, 0] < 0.72 * scale:
        return None
    updated = cv.transform(quad[None], matrix)[0]
    support = float(valid.sum() / len(pts))
    spread = np.ptp(pts[good][valid.ravel() > 0, 0], axis=0)
    length = np.linalg.norm(np.ptp(quad, axis=0))
    fraction = min(1.0, np.linalg.norm(spread) / max(1.0, 0.6 * length))
    return updated, float(support * fraction)


def _similarity(a, b):
    left = a.astype(np.float32)
    right = b.astype(np.float32)
    # Normalized correlation. Near-constant patches cannot validate a lock.
    left -= left.mean()
    right -= right.mean()
    corr = float(np.mean(left * right) / max(float(left.std() * right.std()), 20.0))
    return max(0.0, corr)


def _align(gray, seed, q):
    # Estimate translation in canonical coordinates. This bounds accumulated drift without
    # forcing the orientation of the first frame on a rotating sword.
    w, h = 32, 64
    pad = 7
    dest = np.asarray([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32) + pad
    m = cv.getPerspectiveTransform(q, dest)
    tile = cv.warpPerspective(gray, m, (w + 2 * pad, h + 2 * pad))
    score = cv.matchTemplate(tile, seed, cv.TM_CCOEFF_NORMED)
    _, peak, _, (x, y) = cv.minMaxLoc(score)
    if peak > 0.57 and seed.std() > 7 and abs(x - pad) < pad and abs(y - pad) < pad:
        translated = cv.perspectiveTransform(
            (dest + np.asarray([x - pad, y - pad], dtype=np.float32))[None], np.linalg.inv(m)
        )[0]
        delta = (translated - q).mean(axis=0)
        q = q + delta * min(0.62, 3 / max(0.01, float(np.linalg.norm(delta))))
    return q


def _within(q, shape):
    h, w = shape
    if not np.isfinite(q).all():
        return False
    frame = np.asarray([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    overlap, _ = cv.intersectConvexConvex(q, frame)
    return overlap >= 0.48 * cv.contourArea(q)


def _pass(frames, start, stop, step, quad):
    prev = cv.cvtColor(frames[start], cv.COLOR_RGB2GRAY)
    q = np.asarray(quad, dtype=np.float32)
    ref = canonical(prev, q)
    start_area = cv.contourArea(q)
    prev_tiny = cv.resize(prev, (48, 32), interpolation=cv.INTER_AREA)
    for i in range(start + step, stop, step):
        gray = cv.cvtColor(frames[i], cv.COLOR_RGB2GRAY)
        tiny = cv.resize(gray, (48, 32), interpolation=cv.INTER_AREA)
        if float(cv.absdiff(tiny, prev_tiny).mean()) > 41:
            return
        result = _advance(prev, gray, q)
        if result is None:
            return
        nxt, support = result
        if support < 0.23 or not 0.36 * start_area <= cv.contourArea(nxt) <= start_area * 2.5:
            return
        nxt = _align(gray, ref, nxt)
        if not _within(nxt, gray.shape):
            return
        patch = canonical(gray, nxt)
        adjacent = _similarity(patch, canonical(prev, q))
        similarity = _similarity(patch, ref)
        if adjacent < 0.29 or (similarity < 0.16 and adjacent < 0.72):
            return
        score = round(0.38 * support + 0.32 * adjacent + 0.30 * similarity, 4)
        if score < 0.39:
            return
        yield i, nxt, score, similarity
        q, prev, prev_tiny = nxt, gray, tiny


def jitter(poses, indices=None):
    """Mean center acceleration in px/frame². Never span gaps or correction anchors."""
    values = []
    for i in range(1, len(poses) - 1):
        triple = poses[i - 1 : i + 2]
        if any(p is None for p in triple) or (indices and i in indices):
            continue
        acc = triple[0] - 2 * triple[1] + triple[2]
        values.append(float(np.linalg.norm(acc.mean(axis=0))))
    return round(sum(values) / len(values), 4) if values else None


def smooth(poses, anchors, amount):
    result = list(poses)
    for i in range(1, len(poses) - 1):
        if i in anchors or any(p is None for p in poses[i - 1 : i + 2]):
            continue
        accel = poses[i - 1] - 2 * poses[i] + poses[i + 1]
        # Keep the correction small at a real change of direction. No delay at steady speed.
        peak = float(np.linalg.norm(accel, axis=1).max())
        result[i] = poses[i] + accel * min(0.23 * amount, 1.6 / max(0.01, peak))
    return result


def follow(frames, marks, strength):
    anchors = {m["frame"]: np.asarray(m["corners"], dtype=np.float32) for m in marks}
    n = len(frames)
    observations: list = [[] for _ in range(n)]
    ordered = sorted(anchors)
    for k, start in enumerate(ordered):
        for step, end in [
            (1, ordered[k + 1] if k + 1 < len(ordered) else n),
            (-1, ordered[k - 1] if k else -1),
        ]:
            for i, q, score, sim in _pass(frames, start, end, step, anchors[start]):
                observations[i].append((q, score, sim, abs(i - start)))
    raw: list = [None] * n
    states = ["lost"] * n
    scores = [0.0] * n
    for i, opts in enumerate(observations):
        if i in anchors:
            raw[i], states[i], scores[i] = anchors[i], "anchor", 1.0
        elif opts:
            pose, score, sim, _ = max(opts, key=lambda item: item[1] - 0.004 * item[3])
            status = "ok" if score >= 0.55 and sim >= 0.29 else "review"
            if len(opts) == 2:
                a, b = opts
                dist = np.linalg.norm(a[0] - b[0], axis=1).mean()
                limit = max(4.0, 0.08 * np.linalg.norm(np.ptp(pose, axis=0)))
                if dist < limit:
                    pose = (a[0] * b[3] + b[0] * a[3]) / (a[3] + b[3])
                else:
                    status = "conflict"
            raw[i], states[i], scores[i] = pose, status, score
    filtered = smooth(raw, anchors, strength)
    return raw, filtered, states, scores


def _neighbor_support(old, tile):
    """Allow small changes in registration during a turn, without shifting the mesh."""
    direct = _similarity(old, tile)
    if direct >= 0.39 or direct < 0.25:
        return direct
    # Require a stronger match at the centre when using an offset. A noisy border
    # or near-flat guard is insufficient evidence to follow the handle.
    core = old[3:-3, 2:-2]
    if core.std() < 10:
        return direct
    scores = cv.matchTemplate(tile, core, cv.TM_CCOEFF_NORMED)
    return max(direct, float(scores.max()) - 0.12)


def couple_guard(frames, tracks):
    """A lost guard can use the handle's transform if appearance corroborates it.
    Never couple the sheath, which must move independently as the blade is drawn.
    """
    if not {"hilt", "guard"} <= tracks.keys():
        return
    hilt = tracks["hilt"]["rows"]
    guard = tracks["guard"]["rows"]
    anchor = None
    for i, (h, g) in enumerate(zip(hilt, guard, strict=True)):
        if h["state"] not in ("ok", "anchor") or h["score"] < 0.62:
            anchor = None
            continue
        q = np.asarray(h["corners"], dtype=np.float32)
        if g["state"] in ("ok", "anchor"):
            edge = np.asarray(g["corners"], dtype=np.float32)
            if (
                np.linalg.norm(q[2:].mean(axis=0) - edge.mean(axis=0))
                < np.linalg.norm(q[0] - q[1]) * 1.25
            ):
                anchor = (q, edge)
            else:
                anchor = None
            continue
        if anchor is None or g["state"] == "conflict":
            continue
        ref, base = anchor
        matrix, _ = cv.estimateAffinePartial2D(ref, q)
        if matrix is None:
            continue
        guess = cv.transform(base[None], matrix)[0]
        if not _within(guess, frames.shape[1:3]):
            continue
        tile = canonical(cv.cvtColor(frames[i], cv.COLOR_RGB2GRAY), guess)
        prev = guard[i - 1]
        if prev["state"] not in ("ok", "anchor", "linked"):
            continue
        old = canonical(cv.cvtColor(frames[i - 1], cv.COLOR_RGB2GRAY), np.asarray(prev["corners"], dtype=np.float32))
        support = _neighbor_support(old, tile)
        # A small shift in the initial two clicks can put the last patch on a
        # glint. Require corroboration from a second, already accepted observation.
        if 0.30 <= support < 0.39 and i >= 2 and prev["state"] == "linked":
            older = guard[i - 2]
            prior = canonical(
                cv.cvtColor(frames[i - 2], cv.COLOR_RGB2GRAY), np.asarray(older["corners"], dtype=np.float32)
            )
            second = _similarity(prior, tile)
            if second >= 0.4 and cv.absdiff(prior, tile).mean() < 39:
                support = (support + second) / 2
        if support >= 0.39 and cv.absdiff(old, tile).mean() < 39 and tile.std() > 10:
            g.update(
                corners=guess.round(2).tolist(),
                state="linked",
                score=round(min(support, h["score"]), 4),
            )
