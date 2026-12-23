"""Track a visible metal scabbard mouth independently after the blade leaves it."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import optical, temporal


def direction(q):
    lip = q[:2].mean(axis=0)
    axis = q[2:].mean(axis=0) - lip
    return lip, axis / max(0.01, np.linalg.norm(axis))


def _evidence(rgb, point, unit, width):
    # Exclude an isolated highlight: require a metal barrel, dark binding and grip
    # in that order. All distances are measured on the current barrel.
    normal = np.asarray([-unit[1], unit[0]], np.float32)
    t = np.arange(0, 8, 0.1, dtype=np.float32)[None, :, None]
    n = np.linspace(-0.58, 0.58, 17, dtype=np.float32)[:, None, None]
    grid = point + width * (t * unit + n * normal)
    strip = cv.remap(
        rgb, grid[:, :, 0].astype(np.float32), grid[:, :, 1].astype(np.float32), cv.INTER_LINEAR
    )
    r, g, b = cv.split(strip.astype(np.int16))
    brass = (r > 95) & (g > b + 10) & (r > b + 22) & (g - b > 0.7 * (r - g))
    dark = (r < 106) & (g < 100) & (b < 100) & (r + g + b > 31)
    skin = (r > 82) & (g > b - 5) & (r > g + 9) & (g - b < 1.16 * (r - g) + 5) & (b > 0.28 * r)
    core = brass[4:-4, 4:21].mean()
    if core < 0.6:
        return False
    for i in range(20, 53, 2):
        if dark[3:-3, i : i + 6].mean() > 0.43 and skin[:, i + 6 : i + 24].mean() > 0.15:
            return True
    return False


def locate(frame, guess, nominal, *, wide=False):
    origin, heading = direction(guess)
    width = np.linalg.norm(guess[1] - guess[0])
    lo = np.floor(np.minimum(origin, origin + heading * 6 * width) - 2 * width)
    hi = np.ceil(np.maximum(origin, origin + heading * 6 * width) + 2 * width)
    x, y = np.maximum(lo.astype(int), 0)
    right, bottom = np.minimum(hi.astype(int), frame.shape[:2][::-1])
    if wide:
        x, y, right, bottom = 0, 0, frame.shape[1], frame.shape[0]
    if right - x < 2 * width or bottom - y < 2 * width:
        return None
    tile = frame[y:bottom, x:right]
    r, g, b = cv.split(tile.astype(np.int16))
    gold = (r > 100) & (g > b + 18) & (r > b + 34) & (g - b > 0.82 * (r - g)) & (r >= g - 6)
    mask = cv.morphologyEx(gold.astype(np.uint8), cv.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, labels, stats, _ = cv.connectedComponentsWithStats(mask)
    choices = []
    for j in np.argsort(-stats[1:, 4])[:10] + 1:
        if stats[j, 4] < width * width * 0.85:
            continue
        pts = np.argwhere(labels == j)[:, ::-1].astype(np.float32)
        u, v, cx, cy = cv.fitLine(pts, cv.DIST_L2, 0, 0.01, 0.01).ravel()
        axis = np.asarray([u, v], np.float32)
        if np.dot(axis, heading) < 0:
            axis = -axis
        if np.dot(axis, heading) < 0.89:
            continue
        normal = np.asarray([-axis[1], axis[0]], np.float32)
        delta = pts - np.asarray([cx, cy], np.float32)
        forward = delta @ axis
        start, end = np.percentile(forward, [1, 99])
        cross = delta[forward < start + 0.55 * (end - start)] @ normal
        if not len(cross):
            continue
        a, bound = np.percentile(cross, [2, 98])
        diameter = float(bound - a + 1)
        if not (
            0.69 * width < diameter < 1.63 * width
            and 0.66 * nominal < diameter < 1.85 * nominal
            and 2.25 * diameter < end - start < 6.7 * diameter
        ):
            continue
        lip = np.asarray([x + cx, y + cy], np.float32) + axis * start + normal * (a + bound) / 2
        if not wide and np.linalg.norm(lip - origin) > 0.97 * width:
            continue
        if not _evidence(frame, lip, axis, diameter):
            continue
        size = 0.6 * width + 0.4 * diameter
        quad = temporal.rectangle(lip + axis * 0.82 * size, axis, size, size * 1.64)
        if optical._within(quad, frame.shape[:2]):
            choices.append(quad)
    return choices[0] if len(choices) == 1 else None


def follow(frames, poses, labels):
    """Use two consistent prior observations. No prediction survives without current-frame support."""
    result = list(poses)
    status = list(labels)
    streak = 0
    nominal = 0.0
    for i, q in enumerate(poses):
        if q is not None:
            streak += 1
            nominal = np.linalg.norm(q[0] - q[1])
            continue
        if labels[i] != "lost" or streak < 2:
            streak = 0
            continue
        p, last = result[i - 2 : i]
        if (
            not 0.65
            < np.linalg.norm(last[0] - last[1]) / max(1.0, np.linalg.norm(p[0] - p[1]))
            < 1.45
        ):
            streak = 0
            continue
        delta = direction(last)[0] - direction(p)[0]
        if np.linalg.norm(delta) > nominal:
            streak = 0
            continue
        candidate = locate(frames[i], last + 0.68 * delta, nominal)
        if candidate is None:
            streak = 0
            continue
        result[i] = candidate
        status[i] = "independent"
    return result, status


def taper(rows, cuts):
    """Ease out on the last supported frames. Never extend coverage past the loss."""
    boundaries = set(cuts)
    for stop, row in enumerate(rows):
        if row["state"] != "lost" or stop in boundaries:
            continue
        for step in range(1, min(stop, 3) + 1):
            j = stop - step
            if rows[j]["state"] != "independent" or j + 1 in boundaries:
                break
            rows[j]["opacity"] = step / 4


def resume(frames, poses, labels):
    """Search the entire shot after the fitting leaves frame, requiring a unique supported run."""
    anchor = None
    run: list[tuple[int, np.ndarray]] = []
    for i, (f, q) in enumerate(zip(frames, poses, strict=True)):
        if q is not None or labels[i] != "lost":
            run = []
            anchor = None
            continue
        if anchor is None and i >= 3 and all(v is not None for v in poses[i - 3 : i]):
            last = poses[i - 1]
            width = float(np.linalg.norm(last[0] - last[1]))
            h, w = f.shape[:2]

            def edge(box):
                x, y = box.mean(0)
                return min(x, y, w - x, h - y)

            if (
                edge(last) < max(5 * width, 0.34 * min(h, w))
                and edge(last) < edge(poses[i - 3]) - 0.12 * width
            ):
                anchor = (i, last, width)
        if not anchor or i - anchor[0] < 3:
            continue
        _, last, width = anchor
        candidate = locate(f, last, width, wide=True)
        if candidate is None:
            run = []
            continue
        if run and np.linalg.norm((candidate - run[-1][1]).mean(0)) > 3.0 * width:
            run = []
        run.append((i, candidate))
        if len(run) >= 3:
            for k, quad in run[-3:]:
                poses[k], labels[k] = quad, "resumed"
