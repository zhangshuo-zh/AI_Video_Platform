"""Motion-compensated, bidirectional detail transfer restricted to the current approved pixels."""

from __future__ import annotations

import numpy as np
import cv2 as cv


def tile(frame, fixed):
    changed = np.any(fixed != frame, axis=2)
    x, y, w, h = cv.boundingRect(changed.astype(np.uint8))
    if not w or not h:
        return None
    area = (slice(y, y + h), slice(x, x + w))
    return (np.array([x, y], np.float32), area, fixed[area].astype(np.float32), changed[area])


def _mapped(tiles, links, i, direction, radius):
    """Compose transforms to sample original tiles once. A hole blocks all deeper donors."""
    _, _, _, mask = tiles[i]
    size = mask.shape[::-1]
    valid = mask.copy()
    transform = np.eye(3)
    j = i
    for step in range(1, radius + 1):
        other = j + direction
        if tiles.get(other) is None or not links[min(j, other)]:
            break
        a, b = links[min(j, other)]
        if direction == 1:
            a, b = b, a
        offset, _, color, allowed = tiles[other]
        matrix = cv.getPerspectiveTransform(
            np.asarray(a, np.float32) - offset, np.asarray(b, np.float32) - tiles[j][0]
        )
        transform = transform @ matrix
        inside = cv.warpPerspective(allowed.astype(np.float32), transform, size)
        valid &= inside > 0.999
        if not valid.any():
            break
        yield step, cv.warpPerspective(color, transform, size), valid.copy()
        j = other


def refine(fixed, current, neighbors, strength):
    if current is None or not strength:
        return 0
    _, area, color, mask = current
    total = color.copy()
    weights = np.ones(mask.shape, np.float32)
    for step, warped, inside in neighbors:
        delta = np.abs(warped - color).mean(axis=2)
        valid = mask & inside & (delta < 72)
        w = (valid * strength * 1.35 / (step**0.7) / (1 + (delta / 58) ** 2)).astype(np.float32)
        total += warped * w[:, :, None]
        weights += w
    valid = mask & (weights > 1.0)
    if not valid.any():
        return 0
    image = total / weights[:, :, None]
    # Restore local contrast using only verified samples, with a hard detail limit.
    mean = cv.GaussianBlur(image * mask[:, :, None], (9, 9), 2.25)
    support = cv.GaussianBlur(mask.astype(np.float32), (9, 9), 2.25)
    mean /= np.maximum(0.01, support[:, :, None])
    detail = np.clip((image - mean) * 0.90, -27.0, 27.0)
    values = np.rint(image + detail * strength).clip(0, 255).astype(np.uint8)
    fixed[area][valid] = values[valid]
    return int(valid.sum())


def _output(pending, frames, neighbors, strength):
    index, previous, view = pending
    fixed, _, stat = previous
    stat["stabilized"] = refine(fixed, view, neighbors, strength)
    if stat["stabilized"]:
        changed = np.any(fixed != frames[index], axis=2)
        stat["changed"] = int(changed.sum())
        if int((view[3] & changed[view[1]]).sum()) != stat["changed"]:
            raise ValueError("稳定纹样超出已核准贴合范围")
    return previous


def finish(source, frames, links, strength):
    """Only original tiles may contribute, including across more than one verified link."""
    from itertools import chain

    radius = 3
    tiles: dict[int, tuple | None] = {}
    pending: dict[int, tuple] = {}

    def output(i):
        neighbors = chain(_mapped(tiles, links, i, -1, radius), _mapped(tiles, links, i, 1, radius))
        entry = pending.pop(i)
        result = _output((i, entry, tiles[i]), frames, neighbors, strength)
        tiles.pop(i - radius, None)
        return result

    for i, entry in enumerate(source):
        tiles[i] = tile(frames[i], entry[0])
        pending[i] = entry
        if i >= radius:
            yield output(i - radius)
    for i in list(pending):
        yield output(i)
