"""Conservative evidence for studio silhouettes. Never infer a joint from a silhouette."""
from PIL import Image

SIZE = (96, 128)


def _mask(image, *, depth=False):
    # Estimate the background independently per row (gradient backdrops and depth floors).
    pixels = image.convert('RGB').resize(SIZE, Image.Resampling.BILINEAR).load()
    w, h = SIZE
    shape = set()
    unstable = 0
    for y in range(3, h - 5):
        left, right = pixels[1, y], pixels[w - 2, y]
        if max(abs(a - b) for a, b in zip(left, right)) > 52:
            unstable += 1
        for x in range(3, w - 3):
            rgb = pixels[x, y]
            if depth:
                visible = rgb[0] > max(left[0], right[0]) + 42
            else:
                visible = max(abs(c - (l + (r - l) * x / w)) for c, l, r in zip(rgb, left, right)) > 48
            if visible:
                shape.add((x, y))
    if unstable > h // 4 or not w*h*.10 <= len(shape) <= w*h*.58:
        return set()
    return shape


def _overlap(observed, control):
    return round(len(observed & control) / len(observed | control), 3)


def alignment(image, depth):
    """A broad mismatch is a reason to review, never a reason to approve."""
    if image.width * 4 != image.height * 3:
        return None
    observed, target = _mask(image), _mask(depth, depth=True)
    if not observed or not target:
        return None
    flipped = {(SIZE[0] - 1 - x, y) for x, y in target}
    return dict(iou=_overlap(observed, target), mirror=_overlap(observed, flipped))
