"""Anatomical plausibility evidence. Hand labels and pose sides are independent signals."""

from __future__ import annotations

from math import dist
import numpy as np

from . import holder, ownership

SIDES = ("Left", "Right")


def bend(a, b):
    length = float(np.linalg.norm(a) * np.linalg.norm(b))
    if length < 1:
        return None
    return round(float(np.degrees(np.arccos(np.clip(a @ b / length, -1, 1)))), 1)


def _arm(people, pts, size):
    wrist = pts[0]
    center = pts[[0, 5, 9, 13, 17]].mean(0)
    scale = max(9.0, dist(pts[5], pts[17]), dist(wrist, center))
    options = []
    for i, person in enumerate(people):
        arms = np.array(person["arms"])
        span = dist(*arms[:, 0, :2])
        # Reject tiny hallucinated bodies in a crop of a fist.
        if span < max(1.5 * scale, 0.06 * min(size)) or dist(person["head"], center) < 2 * scale:
            continue
        for side, arm in zip(SIDES, arms, strict=True):
            s, e, w = arm[:, :2]
            if min(arm[:, 2]) < 0.28 or dist(s, e) < 0.8 * scale or dist(w, center) > 1.65 * scale:
                continue
            # A folded, idle arm can have a wrist close to the fist in projection.
            # Include upper-arm geometry, rather than assigning a wrist by distance alone.
            along = np.clip((center - s) @ (e - s) / max(1.0, (e - s) @ (e - s)), 0, 1)
            sleeve = dist(center, s + along * (e - s)) / span
            forward = pts[9] - wrist
            forearm = w - e
            aligned = (
                abs(center[0] - person["head"][0]) > 0.24 * span
                and dist(w, wrist) < 0.65 * scale
                and np.linalg.norm(forward) > 0.6 * scale
                and forearm @ forward > 0.69 * np.linalg.norm(forearm) * np.linalg.norm(forward)
                and arm[2, 2] > 0.82
            )
            cost = (
                (-1.45 if aligned else 0.0)
                + (0.64 * dist(center, w) + 0.20 * dist(wrist, w)) / scale
                + 1.42 * sleeve
                + 0.18 * (1 - arm[2, 2])
            )
            options.append((float(cost), i, side, arm))
    options.sort(key=lambda x: x[0])
    if not options or options[0][0] > 2.05:
        return None
    cost, i, side, arm = options[0]
    margin = options[1][0] - cost if len(options) > 1 else 2.0
    if margin < 0.18:
        return None
    return i, side, arm, round(float(margin), 2)


def inspect_hand(pts, arm, hit):
    """2-D warning signals only. Occlusion and foreshortening are not a pass."""
    wrist = pts[0]
    base = pts[[5, 9, 13, 17]].mean(0)
    reach = max(6.0, dist(pts[5], pts[17]), dist(wrist, base))
    forearm = arm[2, :2] - arm[1, :2]
    angle = (
        bend(forearm, base - wrist)
        if dist(arm[2, :2], wrist) <= 0.58 * reach
        and min(arm[:, 2]) >= 0.65
        and np.linalg.norm(forearm) > max(1.1 * reach, 0.60 * dist(*arm[:2, :2]))
        and dist(wrist, base) > 0.48 * reach
        else None
    )
    axis = np.subtract(hit["end"], hit["guard"]).astype(float)
    axis /= max(1.0, np.linalg.norm(axis))
    normal = np.array([-axis[1], axis[0]])
    offsets = (pts - hit["guard"]) @ normal
    scale = max(float(hit["width"]), 0.38 * reach)
    distance = round(abs(float(np.median(offsets[[5, 9, 13, 17]]))) / scale, 2)
    extended = _open(pts, reach)
    gap = bool(np.min(offsets[5:]) > 1.1 * scale or np.max(offsets[5:]) < -1.1 * scale)
    issues = []
    if angle is not None and angle >= 125:
        issues.append("wrist")
    if extended >= 3 or (gap and distance >= 2.2):
        issues.append("grip")
    return issues, dict(angle=angle, extended=extended, offset=distance)


def _exposed(arm, pts, rgb):
    if rgb is None:
        return False
    shoulder, elbow, wrist = arm[:, :2]
    # A long visible forearm can disambiguate an overlapping hidden wrist.
    if min(arm[:, 2]) < 0.8 or dist(elbow, wrist) < 0.75 * dist(shoulder, elbow):
        return False
    if dist(wrist, pts[0]) > max(dist(pts[0], pts[9]), dist(pts[5], pts[17])):
        return False
    samples = np.linspace(pts[0], elbow, 10)[2:-1].astype(int)
    if not ((samples >= 0) & (samples < rgb.shape[1::-1])).all():
        return False
    band = rgb[samples[:, 1], samples[:, 0]].astype(float)
    if np.min(band.mean(1)) < 40:
        return False
    # Check chroma continuity towards the elbow without assuming a skin colour.
    normalized = band / np.maximum(1, band.sum(1, keepdims=True))
    return bool(np.max(np.linalg.norm(normalized - normalized[0], axis=1)) < 0.075)


def _unsupported(people, pts, blades, rgb):
    # Open fingers and a displaced hilt may fail the ordinary grip association.
    # Do not infer handedness when the arm is uncertain.
    base = pts[[5, 9, 13, 17]].mean(0)
    scale = max(8.0, dist(pts[5], pts[17]), dist(pts[0], base))
    opened = _open(pts, scale)
    signals: list[tuple[int, int, str, float | None, int | None]] = []
    for j, p in enumerate(people):
        for i, limb in enumerate(p["arms"]):
            arm = np.array(limb)
            if dist(p["head"], base) < 2 * scale or min(arm[:, 2]) < 0.6:
                continue
            if _exposed(arm, pts, rgb):
                angle = bend(arm[2, :2] - arm[1, :2], base - pts[0])
                if angle is not None and angle >= 72 and dist(base, pts[0]) > 0.72 * scale:
                    signals.append((j, i, "wrist", angle, None))
            if opened >= 3 and dist(pts[0], arm[2, :2]) < 2.05 * scale:
                for idx, h in enumerate(blades):
                    if dist(h["guard"], base) < 3.6 * scale:
                        signals.append((j, i, "grip", None, idx))
    if len(signals) != 1:
        return None
    j, i, issue, angle, key = signals[0]
    return dict(
        person=j,
        arm=SIDES[i],
        head=people[j]["head"],
        guard=None if key is None else blades[key]["guard"],
        end=None,
        width=None,
        margin=0,
        issues=[issue],
        angle=angle,
        extended=opened,
        offset=None,
        fit=None,
        blade=key,
    )


def _open(pts, reach):
    extended = 0
    if dist(pts[8], pts[20]) < 1.34 * dist(pts[5], pts[17]):
        return 0
    for n in (5, 9, 13, 17):
        finger = pts[n : n + 4]
        opening = bend(finger[1] - finger[0], finger[-1] - finger[1])
        if (
            opening is not None
            and opening < 35
            and dist(pts[0], finger[-1]) > 1.32 * max(1.0, dist(pts[0], finger[0]))
            and dist(finger[0], finger[-1]) > 0.68 * reach
        ):
            extended += 1
    return extended


def measure(observation, hits, size, rgb=None):
    """Associate both actors independently, also when a wrong hand blocks prop tracking."""
    people = observation["people"]
    rows = []
    blades = ownership.distinct(hits)
    for j, coords in enumerate(observation["hands"]):
        pts = np.asarray(coords, float)
        if pts.shape != (21, 2) or not ((pts >= 0) & (pts < size)).all():
            continue
        candidate = _arm(people, pts, size)

        best = []
        for k, h in enumerate(blades):
            score = holder.grip_fit(pts, h, loose=True)
            if score is not None:
                best.append((score, k))
        best.sort()
        label, conf = observation["sides"][j]
        check = observation["mirrored"][j]
        verified = bool(check and check[0] == label and min(conf, check[1]) >= 0.80)
        hand = label if conf >= 0.80 and (check is None or verified) else None
        base = pts[[0, 5, 9, 13, 17]].mean(0)
        radius = max(9.0, np.linalg.norm(pts - base, axis=1).max())
        if not candidate or not best:
            signal = _unsupported(people, pts, blades, rgb)
            if signal:
                rows.append(
                    dict(
                        signal,
                        hand=hand,
                        score=conf,
                        mirror=verified,
                        center=base.round(1).tolist(),
                        radius=round(float(radius), 1),
                    )
                )
            continue
        if len(best) > 1 and best[1][0] - best[0][0] < 0.25:
            continue
        person, side, arm, margin = candidate
        score, k = best[0]
        hit = blades[k]
        issues, metrics = inspect_hand(pts, arm, hit)
        if hand and hand != side:
            issues.insert(0, "reversal")
        base = pts[[0, 5, 9, 13, 17]].mean(0)
        radius = max(9.0, np.linalg.norm(pts - base, axis=1).max())
        p = people[person]
        rows.append(
            dict(
                person=person,
                arm=side,
                hand=hand,
                score=conf,
                mirror=verified,
                head=p["head"],
                center=base.round(1).tolist(),
                radius=round(float(radius), 1),
                guard=hit["guard"],
                end=hit["end"],
                width=hit["width"],
                margin=margin,
                issues=issues,
                **metrics,
                fit=round(score, 3),
                blade=k,
            )
        )
    # With duplicate hands or two hands on one hilt, abstain from selecting a repair target.
    unique = []
    for row in rows:
        rivals = [
            x
            for x in rows
            if x is not row and (x["blade"] == row["blade"] or x["person"] == row["person"])
        ]
        if rivals:
            if any(
                x["hand"] != row["hand"]
                or x["person"] != row["person"]
                or dist(x["center"], row["center"]) > 0.65 * max(x["radius"], row["radius"])
                for x in rivals
            ):
                continue
            if row is not max(
                [x for x in rows if x["person"] == row["person"]],
                key=lambda x: (x["mirror"], x["score"]),
            ):
                continue
        unique.append(row)
    return unique


def attach(rows, cuts):
    """Require contiguous observations, a unique match and repeated support on both sides."""
    previous: list[dict] = []
    runs: dict[int, list[dict]] = {}
    last_id = 0
    for frame, group in enumerate(rows):
        if frame in cuts:
            previous = []

        def compatible(a, b):
            radius = max(a["radius"], b["radius"])
            return (
                bool(a["end"] and b["end"])
                and dist(a["head"], b["head"]) < 1.65 * radius
                and dist(a["guard"], b["guard"]) < 2.25 * radius
            )

        for row in group:
            near = [p for p in previous if compatible(p, row)]
            if len(near) == 1 and sum(compatible(near[0], q) for q in group) == 1:
                key = near[0]["track"]
            else:
                last_id += 1
                key = last_id
            row["track"] = key
            runs.setdefault(key, []).append(row)
        previous = group
    for run in runs.values():
        for j in range(3, len(run) - 2):
            a, b = run[j - 3 : j], run[j : j + 3]
            if not all(x["hand"] and x["mirror"] and "grip" not in x["issues"] for x in a + b):
                continue
            for field in ("hand",):
                if (
                    len({p[field] for p in a}) == len({p[field] for p in b}) == 1
                    and a[-1][field] != b[0][field]
                ):
                    b[0]["issues"].append("switch")
                    b[0]["transition"] = field
                    break


def summary(rows):
    return {
        key: sum(any(key in r["issues"] for r in group) for group in rows)
        for key in ("reversal", "wrist", "grip", "switch")
    }
