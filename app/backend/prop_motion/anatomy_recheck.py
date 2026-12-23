"""Retry short gaps on the actual pixels. A neighbouring hand is never a measurement."""

from math import dist
import cv2 as cv

from . import anatomy_repair as repair


def _close(a, b):
    radius = max(a["radius"], b["radius"])
    return bool(
        a["end"]
        and b["end"]
        and a["arm"] == b["arm"]
        and dist(a["head"], b["head"]) < radius
        and dist(a["guard"], b["guard"]) < 0.72 * radius
        and dist(a["center"], b["center"]) < 1.3 * radius
    )


def _isolated(row, group):
    return not any(
        peer is not row
        and (
            dist(row["head"], peer["head"]) < 2 * row["radius"]
            or dist(row["center"], peer["center"]) < 3 * row["radius"]
        )
        for peer in group
    )


def _span(groups, left, right):
    for a in groups[left]:
        if not (a["end"] and a["mirror"] and a["hand"] and _isolated(a, groups[left])):
            continue
        ends = [b for b in groups[right] if _close(a, b)]
        if len(ends) != 1:
            continue
        b = ends[0]
        if not (b["mirror"] and b["hand"] and _isolated(b, groups[right])):
            continue
        if any(h["mirror"] and _close(h, a) for row in groups[left + 1 : right] for h in row):
            continue
        yield a, b


def variant(image, method):
    return (
        cv.GaussianBlur(image, (3, 3), 0.58)
        if method == "smooth"
        else cv.convertScaleAbs(image, beta=10)
    )


def verify(models, frame, expected):
    """Only retry dropped detections, never dismiss an observed contradiction."""
    out = repair.inspect(models, frame)
    if len(out) < len(expected) and not any(p["issues"] for p in out):
        for method in ("smooth", "light"):
            fresh = repair.inspect(models, variant(frame, method))
            if any(p["issues"] for p in fresh):
                return False, fresh
            if repair.same_grips(expected, fresh):
                return True, [dict(q, retry=method) for q in fresh]
    return repair.same_grips(expected, out), out


def fill(models, frames, groups, shots):
    """Only one- or two-frame holes, with unique physical anchors on both sides."""
    original = [list(group) for group in groups]
    checks = 0
    for start, end in shots:
        for left in range(start, end - 2):
            for right in range(left + 2, min(end, left + 4)):
                for a, b in _span(original, left, right):
                    for i in range(left + 1, right):
                        others = [p for p in groups[i] if _close(p, a)]
                        if len(others) > 1 or any(p["mirror"] or p["issues"] for p in others):
                            continue
                        for method in ("smooth", "light"):
                            if checks >= 36:
                                return checks
                            checks += 1
                            img = variant(frames[i], method)
                            fresh = repair.inspect(models, img)
                            choices = [p for p in fresh if _close(p, a) and _close(p, b)]
                            if len(choices) != 1:
                                continue
                            peer = choices[0]
                            if not (
                                peer["mirror"]
                                and peer["hand"] in (a["hand"], b["hand"])
                                and _isolated(peer, fresh)
                            ):
                                continue
                            group = [p for p in groups[i] if p not in others]
                            if len(group) >= 5 or not _isolated(peer, group):
                                continue
                            groups[i] = group + [dict(peer, retry=method)]
                            break
    return checks
