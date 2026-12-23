"""Join a role's appearance to a hand and then a blade. No screen-side or track ID prior."""

from __future__ import annotations
from math import dist
import numpy as np
import cv2 as cv
from PIL import Image
from . import blade, ownership


def _quality(person):
    visible = [s for s in person["match"] if s is not None]
    if not visible:
        return 0.0
    return 0.55 * min(visible) + 0.45 * sum(visible) / len(visible)


def subject(people):
    ranking = sorted(people, key=_quality, reverse=True)
    if not ranking or _quality(ranking[0]) < 0.41:
        return None, "absent"
    if len(ranking) > 1 and _quality(ranking[0]) - _quality(ranking[1]) < 0.22:
        return None, "lookalike"
    return ranking[0], ""


def _limb(arm, hand):
    # Wrist-to-palm distance alone can jump to the other actor at a crossing.
    s, e, w = arm[:, :2]
    if arm[2, 2] < 0.38 or arm[1, 2] < 0.22 or arm[0, 2] < 0.3:
        return None
    palm = hand[[5, 9, 13, 17]].mean(0)
    scale = max(np.linalg.norm(hand[0] - palm), np.linalg.norm(hand[5] - hand[17]), 8.0)
    reach = np.linalg.norm(e - s) + np.linalg.norm(w - e)
    if not 1.2 * scale < reach < 22 * scale:
        return None
    offset = min(np.linalg.norm(hand[0] - w), np.linalg.norm(palm - w))
    stretch = np.linalg.norm(e - palm) / reach
    error = offset / scale + 0.36 * stretch
    if error > 1.86 or offset > 0.42 * reach:
        return None
    return float(error)


def hands(obs, target, size):
    pairs = []
    for index, pts in enumerate(obs["hands"]):
        hand = np.asarray(pts, float)
        if hand.shape != (21, 2) or not np.isfinite(hand).all():
            continue
        if not ((hand >= 0) & (hand < size)).all():
            continue
        options = []
        for person in obs["people"]:
            for arm in person["arms"]:
                a = np.asarray(arm, float)
                error = _limb(a, hand)
                if error is not None:
                    options.append((error, person is target, a))
        best = min((x for x in options if x[1]), key=lambda x: x[0], default=None)
        if not best or any(err < best[0] + 0.27 for err, own, _ in options if not own):
            continue
        pairs.append((index, best[2], hand))
    return pairs


def grip_fit(hand, hit, *, loose=False):
    u = np.subtract(hit["end"], hit["guard"]).astype(float)
    u /= max(1.0, np.linalg.norm(u))
    grip = hand[[5, 9, 13, 17]].mean(0)
    delta = hit["guard"] - grip
    w = hit["width"]
    scale = max(w, np.linalg.norm(hand[5] - hand[17]) * 0.4)
    along = float(delta @ u)
    cross = abs(delta[0] * u[1] - delta[1] * u[0])
    if not 1.15 * w < along < 7.6 * scale or cross > (3.1 if loose else 2.45) * scale:
        return None
    return float(cross / scale + 0.18 * abs(along / scale - 3.8))


def identify(obs, hits, size, draw=False):
    person, reason = subject(obs["people"])
    if person is None:
        return None, dict(reason=reason)
    limbs = hands(obs, person, size)
    if not limbs:
        return None, dict(reason="hand")
    links = []
    for hit in hits:
        if not blade.plausible(hit):
            continue
        for which, arm, hand in limbs:
            fit = grip_fit(hand, hit)
            if fit is None:
                continue
            # A competitor's fist on this same projected grip vetoes assignment.
            if any(
                j != which
                and (other := grip_fit(np.asarray(h), hit)) is not None
                and other <= fit + 0.3
                for j, h in enumerate(obs["hands"])
            ):
                continue
            links.append((hit, arm, hand, fit))
    if not links:
        return None, dict(reason="grip")
    hit, arm, hand, fit = links[0]
    if draw and len(obs["people"]) == 1:
        # Both ends of a short drawn blade can yield opposing hypotheses at the two fists.
        # Keep the stronger edge when the reverse spans the very same steel.
        links = [
            x
            for x in links
            if x[0] is hit
            or max(dist(x[0]["end"], hit["guard"]), dist(x[0]["guard"], hit["end"]))
            > 2.6 * max(x[0]["width"], hit["width"])
        ]
    if any(
        dist(other["guard"], hit["guard"]) > 2 * max(hit["width"], other["width"])
        and other["support"] > hit["support"] * 0.72
        and err <= fit + 0.32
        for other, _, _, err in links[1:]
    ):
        return None, dict(reason="competing")
    for h in hits:
        if h is hit or not blade.plausible(h) or h["support"] < 0.22 * hit["support"]:
            continue
        gap = dist(hit["guard"], h["guard"]) / max(h["width"], hit["width"])
        separate = any(
            grip_fit(np.asarray(hs), h) is not None
            and np.linalg.norm(np.asarray(hs)[0] - hand[0]) > 2 * hit["width"]
            for hs in obs["hands"]
        )
        if gap < 3.75 and separate and len(obs["people"]) > 1:
            return None, dict(reason="crossing")
        if gap < 3.75 and (gap > 1.8 or not ownership.consistent(h, hit)):
            return None, dict(reason="crossing")
    return hit, dict(
        reason="linked",
        head=person["head"],
        match=person["match"],
        arm=arm[:, :2].tolist(),
        hand=hand.tolist(),
        nearby=[h for h in obs["hands"] if h != hand.tolist()],
        blade=[hit["guard"], hit["end"]],
        width=hit["width"],
    )


def _bridge(observations, hits, picks, evidence, owners, size):
    # Permit an optical link over one or two lost edges only while the same
    # isolated arm and fingers are confirmed throughout. Never synthesize raw hits.
    for i in range(1, len(picks) - 1):
        if not picks[i - 1] or picks[i]:
            continue
        j = next((j for j in range(i + 1, min(i + 3, len(picks))) if picks[j]), None)
        if j is None or any(len(o["people"]) != 1 for o in observations[i - 1 : j + 1]):
            continue
        if any(hits[i:j]) or owners[i - 1] != "matched" or owners[j] != "matched":
            continue
        a, b = picks[i - 1], picks[j]
        if not ownership.consistent(a, b):
            continue
        records = []
        for k in range(i, j):
            t = (k - i + 1) / (j - i + 1)
            trial = {
                key: np.rint((1 - t) * np.array(a[key]) + t * np.array(b[key])).astype(int).tolist()
                for key in ("guard", "end")
            }
            trial.update(
                width=round((1 - t) * a["width"] + t * b["width"], 2), support=0.0, grip=0.0
            )
            signal, record = identify(observations[k], [trial], size)
            if signal is None:
                break
            record["reason"] = "flow"
            records.append(record)
        if len(records) == j - i:
            evidence[i:j] = records
            owners[i:j] = ["matched"] * (j - i)


def resolve(observations, hits, size, draw=False):
    picks = []
    evidence = []
    for obs, candidates in zip(observations, hits, strict=True):
        hit, record = identify(obs, candidates, size, draw)
        picks.append(hit)
        evidence.append(record)
    owners = ["unresolved"] * len(picks)
    # Require a run of direct hand/guard links on each side of a gap.
    i = 0
    last = None
    while i < len(picks):
        if not picks[i]:
            why = evidence[i]["reason"]
            if why in ("lookalike", "competing"):
                owners[i] = "ambiguous"
            if why == "crossing":
                owners[i] = "overlap"
            i += 1
            continue
        j = i + 1
        while j < len(picks) and picks[j] and ownership.consistent(picks[j - 1], picks[j]):
            j += 1
        if j - i < 3:
            for k in range(i, j):
                picks[k] = None
                evidence[k] = dict(reason="short")
        else:
            returned = last is not None and i - last >= 7
            for k in range(i, j):
                owners[k] = "returned" if returned and (j - i < 6 or k < i + 3) else "matched"
            last = j - 1
        i = j
    if not draw:
        _bridge(observations, hits, picks, evidence, owners, size)
    return picks, owners, evidence


def associate(frames, observations, mode):
    hits = [blade.proposals(Image.fromarray(f)) for f in frames]
    return resolve(observations, hits, (frames[0].shape[1], frames[0].shape[0]), mode == "draw")


def protect(mask, record):
    if "hand" not in record:
        return
    for hand in [record["hand"], *record.get("nearby", [])]:
        points = np.rint(hand).astype(np.int32)
        cv.fillConvexPoly(mask.view(np.uint8), cv.convexHull(points), 1)


def steel(shape, offset, record):
    if "blade" not in record:
        return
    start, end = np.asarray(record["blade"]) - offset
    u = end - start
    d = np.linalg.norm(u)
    if d <= 1.1 * record["width"]:
        return
    start = start + u / d * 1.1 * record["width"]
    cv.line(
        shape.view(np.uint8),
        tuple(np.rint(start).astype(int)),
        tuple(np.rint(end).astype(int)),
        0,
        max(1, round(record["width"] * 0.78)),
    )


def draw(review, record):
    if "hand" not in record:
        return
    arm = np.rint(record["arm"]).astype(np.int32)
    pts = np.rint(record["hand"]).astype(np.int32)
    color = (255, 204, 92)
    cv.polylines(review, [np.vstack((arm, pts[0]))], False, color, 2, cv.LINE_AA)
    for p in arm:
        cv.circle(review, tuple(p), 4, color, 1, cv.LINE_AA)
    for j in (1, 5, 9, 13, 17):
        cv.polylines(
            review, [np.vstack((pts[0], pts[j : j + 4]))], False, (83, 229, 255), 1, cv.LINE_AA
        )
    for p in pts:
        cv.circle(review, tuple(p), 1, (250, 250, 234), -1)
