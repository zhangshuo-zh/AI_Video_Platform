"""Evaluate one or more actors in a still or sequence with the same source observations."""

from __future__ import annotations

import cv2 as cv
import numpy as np
from PIL import Image

from . import anatomy, blade, skeleton


def inspect(models, source):
    h, w = source.shape[:2]
    scale = min(1.0, 768 / max(w, h))
    a = (
        source
        if scale == 1
        else cv.resize(source, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    )
    obs = skeleton.observe(models, a, [None, None], verify_side=True)
    rows = anatomy.measure(obs, blade.proposals(Image.fromarray(a)), a.shape[1::-1], a)
    for r in rows:
        for key in ("head", "guard", "end", "center"):
            if r[key] is None:
                continue
            r[key] = (np.asarray(r[key]) / scale).round(1).tolist()
        for key in ("width", "radius"):
            if r[key] is not None:
                r[key] = round(r[key] / scale, 1)
    return rows


def _distance(a, b):
    return float(np.linalg.norm(np.subtract(a, b)))


def _unit(row):
    delta = np.subtract(row["end"], row["guard"])
    return delta / max(1.0, np.linalg.norm(delta))


def matches(row, peer):
    # Only accept a nearly identical view of the same actor and blade.
    return (
        row["end"] is not None
        and peer["end"] is not None
        and row["arm"] == peer["arm"] == peer["hand"]
        and peer["mirror"]
        and not peer["issues"]
        and _unit(row) @ _unit(peer) > 0.990
        and _distance(row["guard"], peer["guard"]) < row["radius"] * 0.56
        and _distance(row["center"], peer["center"]) < row["radius"] * 0.88
        and _distance(row["head"], peer["head"]) < row["radius"] * 1.32
        and 0.64 < peer["radius"] / row["radius"] < 1.62
    )


def _patch(source, donor, row, peer):
    """Transfer only a compatible grip. Keep pixels beyond the mask bit-exact."""
    if donor.shape != source.shape or not matches(row, peer):
        return None
    h, w = source.shape[:2]
    shift = np.subtract(row["guard"], peer["guard"])
    radius = max(row["radius"], peer["radius"])
    if np.linalg.norm(shift) < 0.10 * radius:
        shift = np.zeros(2)
    u = _unit(row)
    guard = np.asarray(row["guard"])
    mid = guard - u * radius * 2.15
    x, y = np.rint(mid).astype(int)
    r = int(np.ceil(3.1 * radius))
    x0, y0, x1, y1 = int(max(0, x - r)), int(max(0, y - r)), int(min(w, x + r)), int(min(h, y + r))
    selection = np.s_[y0:y1, x0:x1]
    raw = source[selection]
    if not raw.size:
        return None
    replacement = cv.warpAffine(
        donor,
        np.array([[1, 0, shift[0] - x0], [0, 1, shift[1] - y0]], dtype=np.float32),
        (x1 - x0, y1 - y0),
    )
    yy, xx = np.mgrid[y0:y1, x0:x1]
    delta = np.array([xx - guard[0], yy - guard[1]])
    along = -np.einsum("i,ijk->jk", u, delta)
    cross = np.abs(np.einsum("i,ijk->jk", [-u[1], u[0]], delta))
    room = along / max(row["width"], peer["width"])
    # Include the entire trailing grip. Cutting through its axis leaves a doubled pommel.
    band = 1.62 - 0.52 * np.clip((along / radius - 2.2) / 1.35, 0, 1)
    alpha = np.minimum.reduce(
        [(band - cross / radius) / 0.34, (room - 0.87) / 0.42, (4.34 - along / radius) / 0.36]
    ).clip(0, 1)
    if max(np.max(alpha[[0, -1], :]), np.max(alpha[:, [0, -1]])) >= 0.5:
        return None
    alpha *= np.minimum.reduce([xx, yy, w - 1 - xx, h - 1 - yy]).clip(0, 8) / 8
    outer = alpha < 0.1
    difference = np.abs(
        cv.GaussianBlur(raw, (9, 9), 2).astype(float) - cv.GaussianBlur(replacement, (9, 9), 2)
    )
    if not outer.any() or difference[outer].mean() > 19 or np.mean(difference[outer] > 35) > 0.16:
        return None
    alpha = alpha[:, :, None]
    out = source.copy()
    out[selection] = np.rint(raw + alpha * (replacement.astype(float) - raw)).astype(np.uint8)
    changed = np.any(out != source, axis=2)
    if not changed.any() or changed.sum() > w * h * 0.095:
        return None
    return out, dict(box=[x0, y0, x1, y1], pixels=int(changed.sum()))


def propose(models, source, rows, donors, *, budget=None):
    # Never guess a new hand in overlap, at a cut, or on an uncertain arm.
    issues = [r for r in rows if r["issues"]]
    if len(issues) != 1:
        return None
    row = issues[0]
    if not row["mirror"] or row["margin"] < 0.24 or row["issues"] == ["switch"]:
        return None
    if any(
        q is not row and _distance(row["center"], q["center"]) < 3 * row["radius"] for q in rows
    ):
        return None
    attempts = 0
    for donor, peers, label in donors:
        choices = [peer for peer in peers if matches(row, peer)]
        if len(choices) != 1:
            continue
        result = _patch(source, donor, row, choices[0])
        if result is None:
            continue
        attempts += 1
        if attempts > 6:
            break
        if budget is not None:
            if budget[0] <= 0:
                return None
            budget[0] -= 1
        out, change = result
        again = inspect(models, out)
        # A missed hand or a newly broken neighbour must not turn into a pass.
        if len(again) != len(rows) or not any(matches(row, p) for p in again):
            continue
        if any(p["issues"] for p in again):
            continue
        if not all(
            any(
                _distance(q["center"], p["center"]) < q["radius"] * 0.96
                and q["arm"] == p["arm"]
                and q["hand"] == p["hand"]
                for p in again
            )
            for q in rows
            if q is not row
        ):
            continue
        return out, dict(**change, source=label, after=again)
    return None


def same_grips(expected, observed):
    if not expected or len(expected) != len(observed) or any(p["issues"] for p in observed):
        return False

    def near(a, b):
        return (
            a["hand"]
            and a["mirror"]
            and b["mirror"]
            and a["arm"] == a["hand"] == b["arm"] == b["hand"]
            and a["end"]
            and b["end"]
            and _distance(a["center"], b["center"]) < a["radius"] * 0.7
            and _distance(a["guard"], b["guard"]) < a["radius"] * 0.6
            and _distance(a["head"], b["head"]) < a["radius"]
        )

    return all(sum(bool(near(a, b)) for b in observed) == 1 for a in expected) and all(
        sum(bool(near(a, b)) for a in expected) == 1 for b in observed
    )
