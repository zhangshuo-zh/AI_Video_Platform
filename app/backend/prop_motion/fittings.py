"""Belt candidate evidence shared by frame and video, independent of the hand-held blade."""


def pair(cv, np, rgb):
    """Look for paired jade fittings separated by metal along a lacquered scabbard."""
    r, g, b = np.moveaxis(rgb.astype("int16"), -1, 0)
    jade = (g > r * 1.35) & (g > b * 1.05) & (b > r * 1.1) & (g > 73)
    red = (r > g * 1.6) & (r > b * 1.45) & (r > 29)
    gold = (r > g) & (r <= 1.6 * g) & (g > b * 1.2) & (r > 68)
    h, w = red.shape
    jade[: round(h * 0.4)] = False
    stats = cv.connectedComponentsWithStats(jade.astype("uint8"))[2][1:]
    beads = [
        (x + a / 2, y + b / 2, a)
        for x, y, a, b, n in stats.tolist()
        if 0.009 * h <= a <= 0.046 * h and 0.6 * a <= b <= 1.5 * a and n >= 0.44 * a * b
    ]
    hits = []
    for x, y, a in beads[:50]:
        for u, v, d in beads[:50]:
            if not (a < d <= 3 * a and 1.6 * d < v - y < 4 * d and abs(u - x) < 4 * d):
                continue

            # Both a connecting metal band and the continuation of the red shaft are needed.
            def band(field, t):
                cx = round(u + t * (u - x))
                cy = round(v + t * (v - y))
                k = round(0.7 * d)
                if not (0 <= cx < w and 0 <= cy < h):
                    return 0
                return int(
                    field[max(0, cy - k) : min(h, cy + k), max(0, cx - k) : min(w, cx + k)].sum()
                )

            if band(gold, -0.4) > 0.035 * d * d and band(red, 0.55) > 0.23 * d * d:
                hits.append((x, y, u, v))
    return hits[0] if len(hits) == 1 else None


def jade(cv, np, rgb):
    hit = pair(cv, np, rgb)
    return hit[:2] if hit else None
