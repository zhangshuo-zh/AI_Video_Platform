"""Bind shot-local observations to approved side, end and reverse sources."""

from __future__ import annotations

import cv2 as cv
import numpy as np

from . import endface, masks, optical, reacquire, ornament


def load(folder, part):
    return {
        view: masks.reference(folder / (part["component"] + "-" + view + ".png"), source)
        for view, source in part.get("views", {}).items()
    }


def _signature(image, quad):
    tile = optical.canonical(cv.cvtColor(image[:, :, :3], cv.COLOR_RGB2GRAY), quad)
    return cv.GaussianBlur(tile, (7, 7), 1.5)


def select(frames, poses, primary, alternate):
    """Require sustained evidence for a different registered guard aspect."""
    main, side = (_signature(*ref) for ref in (primary, alternate))
    result = ["main"] * len(frames)
    for a, b in ornament.runs(poses):
        active = "main"
        streak = 0
        for i in range(a, b):
            tile = _signature(frames[i], poses[i])
            x, y = optical._similarity(tile, main), optical._similarity(tile, side)
            if active == "side":
                x, y = y, x
            streak = streak + 1 if y > 0.34 and y > x + 0.095 else 0
            if streak == 3:
                active = "side" if active == "main" else "main"
                result[i - 2 : i] = [active, active]
                streak = 0
            result[i] = active
    return result


def _set(row, info, view, reference):
    quad = info["quad"]
    row.update(
        state="reidentified" if view == "side" else "turned",
        view=view,
        reference=reference,
        corners=quad.round(2).tolist(),
        observation={k: v for k, v in info.items() if k != "quad"},
    )


def _prototype(frames, eligible):
    """Choose the most representative original observation, without using a painted result."""
    samples = []
    for i, row in eligible:
        q = np.asarray(row["corners"], np.float32)
        h, w = frames[i].shape[:2]
        if q.min() < 1 or q[:, 0].max() > w - 2 or q[:, 1].max() > h - 2:
            continue
        chip = optical.canonical(frames[i], q)
        samples.append((i, q, cv.resize(chip, (12, 12), interpolation=cv.INTER_AREA)))
    if len(samples) < 3:
        return None
    colors = np.asarray([s[2] for s in samples], np.float32)
    center = np.median(colors, axis=0)
    errors = np.abs(colors - center).mean(axis=(1, 2, 3))
    i, q, _ = samples[int(np.argmin(errors))]
    return i, q


def _suggest(video, start, rows, key, views, refs, auto, temporary):
    for view in ("side",) if key == "guard" else ("end", "reverse"):
        if view in views:
            continue
        selected = [
            (i, row) for i, row in enumerate(rows) if row.get("observation") and row["view"] == view
        ]
        prototype = _prototype(video, selected)
        if prototype is None:
            continue
        i, q = prototype
        auto["candidates"].append(
            dict(
                component=key,
                view=view,
                frame=start + i,
                corners=rows[i]["corners"],
                applied=temporary,
            )
        )
        if not temporary:
            continue
        # Isolate a single authorized component. Dark metal or gold only, never sample the hand.
        frame = video[i]
        x, y = np.maximum(np.floor(q.min(0)).astype(int) - 14, 0)
        u, v = np.ceil(q.max(0)).astype(int) + 15
        tile = frame[y:v, x:u]
        quad = q - np.asarray([x, y], np.float32)
        alpha = np.zeros(tile.shape[:2], np.uint8)
        cv.fillConvexPoly(alpha, np.rint(quad).astype(np.int32), 1)
        shape = alpha.astype(bool)
        hands, sleeves = masks.occlusion(tile, shape, quad)
        constrain(tile, shape, quad, rows[i])
        shape &= ~(hands | sleeves)
        if shape.sum() < max(24, 0.18 * alpha.sum()):
            auto["candidates"][-1]["applied"] = False
            continue
        rgba = np.dstack([tile, shape.astype(np.uint8) * 255])
        rgba[~shape] = 0
        refs[(key, start + i)] = (rgba, quad)
        for j, row in selected:
            # The source frame already contains the desired detail.
            row.update(sample=start + i, reference="sample" if j != i else "observe")


def bind(frames, tracks, auto, refs, variants, temporary=False):
    """Search only inside the current shot and keep unregistered surfaces unpainted."""
    cuts = auto["cuts"]
    auto["candidates"] = []
    for start, stop in zip(cuts, cuts[1:] + [len(frames)], strict=True):
        video = frames[start:stop]
        for key, t in tracks.items():
            rows = t["rows"][start:stop]
            poses = [
                np.asarray(row["corners"], np.float32) if row["corners"] else None for row in rows
            ]
            labels = [row["state"] for row in rows]
            views = variants.get(key, {})
            if key == "guard":
                if "side" in views:
                    chosen = select(video, poses, refs[key], views["side"])
                    for i, view in enumerate(chosen):
                        if view == "side":
                            rows[i].update(view=view, reference=view)
                if "lost" in labels:
                    grays = [cv.cvtColor(im, cv.COLOR_RGB2GRAY) for im in video]
                    for i, info in reacquire.follow(video, grays, poses, labels).items():
                        _set(rows[i], info, "side", "side" if "side" in views else "main")
                if auto["links"]:
                    for i in range(len(rows) - 1):
                        if rows[i].get("reference") != rows[i + 1].get("reference"):
                            auto["links"][start + i] = None
            if key == "sheath":
                for i, info in endface.follow(video, poses, labels).items():
                    view = info["view"]
                    _set(rows[i], info, view, view if view in views else "observe")
            _suggest(video, start, rows, key, views, refs, auto, temporary)
    auto["views"] = {key: sorted(views) for key, views in variants.items()}


def constrain(tile, shape, quad, row):
    """Keep the respective cap, dark tube or brass wings. Never widen existing support."""
    if row.get("state") == "reidentified":
        shape &= reacquire.metal(tile)
    if row.get("state") != "turned":
        return
    if row["view"] == "end":
        center = quad.mean(0)
        yy, xx = np.ogrid[: shape.shape[0], : shape.shape[1]]
        radius = 0.46 * np.linalg.norm(quad[1] - quad[0])
        shape &= endface._gold(tile) & ((xx - center[0]) ** 2 + (yy - center[1]) ** 2 <= radius**2)
    else:
        r, g, b = cv.split(tile.astype(np.int16))
        shape &= (r >= g) & (r > 23) & (g > b + 3) & (r < 131) & (g < 104)


def marker(review, row):
    if not (evidence := row.get("observation")):
        return
    p = tuple(evidence["point"])
    cv.polylines(
        review, [np.rint(row["corners"]).astype(np.int32)], True, (66, 224, 245), 1, cv.LINE_AA
    )
    cv.drawMarker(review, p, (66, 224, 245), cv.MARKER_CROSS, 10, 1, cv.LINE_AA)
