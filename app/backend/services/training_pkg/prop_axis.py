"""Fit a long straight accessory from two rough endpoints using opposite scabbard edges."""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, degrees, hypot

from PIL import Image

# Normalize to a bounded strip. All other coordinates are original, unscaled image pixels.
LENGTH = 360
MID = 80
TOP = 60


@dataclass(frozen=True)
class Axis:
    x: float
    y: float
    dx: float
    dy: float
    width: float
    guard: float
    taper: float
    score: float

    def point(self, cross, along):
        return (
            round(self.x + self.dy * cross + self.dx * along),
            round(self.y - self.dx * cross + self.dy * along),
        )

    @property
    def angle(self):
        return round(degrees(atan2(-self.dx, self.dy)), 2)

    def summary(self):
        return dict(
            angle=self.angle,
            guard=self.point(0, self.guard),
            width=round(self.width, 1),
            support=round(self.score, 2),
            taper=round(self.taper, 3),
        )


def _strip(image, a, b):
    dx, dy = (b[0] - a[0]) / LENGTH, (b[1] - a[1]) / LENGTH
    if hypot(dx, dy) * LENGTH < 64 or any(
        not (0 <= x < image.width and 0 <= y < image.height) for x, y in (a, b)
    ):
        raise ValueError("请从剑柄顶端沿剑鞘拖至鞘尾，至少 64 像素")
    params = (dy, dx, a[0] - MID * dy - TOP * dx, -dx, dy, a[1] + MID * dx - TOP * dy)
    return image.transform(
        (MID * 2, TOP + LENGTH),
        Image.Transform.AFFINE,
        params,
        Image.Resampling.BILINEAR,
        fillcolor=(128, 128, 128),
    )


def contrast(a, b):
    return min(75, max(abs(x - y) for x, y in zip(a, b)))


def _pair(strip):
    # A long, consistent pair wins over a short highlight, one sleeve edge or a belt.
    pix = strip.load()
    rows = range(136, 329, 6)
    profiles = [
        [0] * 3 + [contrast(pix[x - 2, y + TOP], pix[x + 2, y + TOP]) for x in range(3, 157)]
        for y in rows
    ]
    candidates = []
    for x in range(MID - 40, MID + 41):
        for slant in range(-22, 23, 2):
            total = hits = 0
            for i, row in enumerate(profiles):
                value = row[x + round(slant * i / (len(profiles) - 1))]
                total += value
                hits += value >= 10
            candidates.append((total / len(profiles), x - MID, slant, hits / len(profiles)))
    pairs = []
    for side in (-1, 1):
        possible = [c for c in candidates if 1 <= side * c[1] <= 31]
        pairs.append(
            [
                entry
                for x in range(1, 32)
                for entry in sorted(
                    [c for c in possible if c[1] == x * side],
                    key=lambda c: c[0] - 0.4 * abs(c[2]),
                    reverse=True,
                )[:4]
            ]
        )
    best = None
    for left in pairs[0]:
        for right in pairs[1]:
            w = right[1] - left[1]
            drift = right[2] - left[2]
            if not (14 <= w <= 40 and abs(drift) <= w * 0.22 and 13 <= w + drift <= 42):
                continue
            bias = abs(left[1] + right[1]) / 2
            if bias > 10 or abs(left[1] + right[1] + left[2] + right[2]) > 25:
                continue
            merit = (
                0.65 * min(left[0], right[0])
                + 0.35 * max(left[0], right[0])
                - 0.70 * abs(w - 26)
                - 0.83 * bias
                - 0.48 * abs(left[2] + right[2])
                - 1.1 * abs(drift)
            )
            if best is None or merit > best[0]:
                best = merit, left, right
    if best is None or best[0] < 8 or min(best[1][3], best[2][3]) < 0.15:
        raise ValueError("未找到连贯的剑鞘双边，请顺着整把剑重新划线或改用手动描边")
    _, left, right = best
    offset = (right[1] + left[1]) / 2
    slope = (right[2] + left[2]) / 384
    width = right[1] - left[1]
    taper = max(0.91, min(1.09, 1 + (right[2] - left[2]) / width * 0.6))
    # Do not extrapolate a short shadow as a large lateral displacement at the pommel.
    start = max(-6.0, min(6.0, offset - 136 * slope))
    return start, slope, width, taper, min(left[3], right[3])


def _guard(strip, width):
    # Look for warm metal on BOTH wings of the guard, penalizing continuous belt lines.
    pix = strip.load()
    scores = []

    def metal(x, y):
        r, g, b = pix[x + MID, y + TOP]
        brass = min(1, (r - b - 8) / 43, (r - g + 8) / 20, (r - 58) / 80)
        jade = min(0.8, (g - r - 14) / 40, (g - 122) / 65)
        return max(0, brass, jade)

    for y in range(18, 122):
        wings = []
        for sign in (-1, 1):
            wing = [metal(sign * x, y) for x in range(round(width * 0.35), round(width * 1.10))]
            outer = [metal(sign * x, y) for x in range(round(width * 1.32), round(width * 1.7))]
            wings.append(sum(wing) / len(wing) - 0.65 * sum(outer) / len(outer))
        scores.append(0.7 * min(wings) + 0.3 * max(wings))
    strength, center = max(
        (sum(scores[i - 4 : i + 5]) / 9, i + 18) for i in range(4, len(scores) - 4)
    )
    if strength < 0.085:
        raise ValueError("剑格位置不清楚，建议改用四角贴合或手动描边")
    return center


def locate(image, points):
    if len(points) != 2:
        raise ValueError("请只指定剑柄顶端、剑鞘尾端两个点")
    a, b = points
    start, slope, width, taper, score = _pair(_strip(image, a, b))
    dx, dy = (b[0] - a[0]) / LENGTH, (b[1] - a[1]) / LENGTH
    axis = Axis(
        a[0] + dy * start,
        a[1] - dx * start,
        dx + dy * slope,
        dy - dx * slope,
        width,
        0,
        taper,
        score,
    )
    aligned = _strip(image, axis.point(0, 0), axis.point(0, LENGTH))
    guard = _guard(aligned, width)
    return Axis(axis.x, axis.y, axis.dx, axis.dy, width, guard, taper, score)


def unstable(image, points, axis):
    """Perturb both endpoints together to catch plausible edges on a neighbouring fold."""
    (x, y), (u, v) = points
    length = hypot(u - x, v - y)
    step = max(1, round(length / 60))
    dx, dy = (step, 0) if abs(v - y) >= abs(u - x) else (0, step)
    cx, cy = axis.point(0, axis.guard)
    valid = False
    for sign in (-1, 1):
        shifted = [(a + sign * dx, b + sign * dy) for a, b in points]
        try:
            other = locate(image, shifted)
        except ValueError:
            continue
        valid = True
        ox, oy = other.point(0, other.guard)
        rotation = (axis.angle - other.angle + 180) % 360 - 180
        if hypot(ox - cx, oy - cy) > max(3, length * 0.027) or abs(rotation) > 3:
            return True
    return not valid
