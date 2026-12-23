"""Marker-free fitting, only in shot-local windows with independent image evidence."""

from __future__ import annotations

import numpy as np
import cv2 as cv


from . import belt, holder, ownership, optical, seam, temporal, scabbard, ornament


def crossbar(frame, center, axis, width):
    """Refine the height of a jade disc by requiring jade at both wings, away from the handle."""
    u = np.asarray(axis, np.float32)
    v = np.asarray([u[1], -u[0]], np.float32)
    d = np.linspace(-0.72, 0.94, 43, dtype=np.float32)
    s = np.linspace(-1.3, 1.3, 49, dtype=np.float32)
    grid = np.asarray(center, np.float32) + width * (d[:, None, None] * u + s[None, :, None] * v)
    rgb = cv.remap(frame, grid[:, :, 0], grid[:, :, 1], cv.INTER_LINEAR)
    r, g, b = cv.split(rgb.astype(np.int16))
    jade = (g > r + 6) & (g > b - 3) & (g > 65) & (r > 45) & (g - r < 56)
    gold = (r > 97) & (g > b + 9) & (r > b + 13) & (r - g < (g - b) * 1.35)
    across = jade | gold
    both = np.minimum(across[:, :11].mean(axis=1), across[:, -11:].mean(axis=1))
    central = jade[:, 11:-11].mean(axis=1)
    evidence = (both > 0.37) & (central > 0.34)
    groups = np.flatnonzero(np.diff(np.r_[0, evidence, 0])).reshape(-1, 2)
    weights = both * central
    spans = [(i, j) for i, j in groups if 3 <= j - i <= 36]
    if not spans:
        return None
    i, j = max(spans, key=lambda ij: weights[ij[0] : ij[1]].sum())
    if weights[i:j].max() < 0.33:
        return None
    move = np.average(d[i:j], weights=weights[i:j])
    return np.asarray(center, np.float32) + u * width * move


def _parts(frame, hit, mode):
    if hit is None:
        return {}
    u = np.subtract(hit["end"], hit["guard"]).astype(np.float32)
    u /= np.linalg.norm(u)
    w = hit["width"]
    across = w * (3.4 if mode == "swing" else 2.7)
    center = hit["guard"]
    depth = 0.48 * across
    if mode == "draw" and hit["grip"] >= 0.1:
        disc = crossbar(frame, center, u, w)
        if disc is not None:
            center = disc
            depth = 0.31 * across
    parts = {"guard": temporal.rectangle(center, u, across, depth)}
    if mode == "draw" and hit["grip"] >= 0.1:
        parts["sheath"] = temporal.rectangle(hit["end"] + u * w, u, 1.22 * w, 2 * w)
    return parts


def _supported(raw, shape):
    # Discard isolated glints and large scale jumps before flow can spread them.
    def near(p, q):
        if q is None:
            return False
        w = np.linalg.norm(p[0] - p[1])
        return (
            0.59 * w < np.linalg.norm(q[0] - q[1]) < 1.69 * w
            and np.linalg.norm((q - p).mean(axis=0)) < 2.5 * w
            and np.dot(q[1] - q[0], p[1] - p[0]) > 0
        )

    def plausible(i, q):
        widths = [np.linalg.norm(r[0] - r[1]) for r in raw[max(0, i - 5) : i + 6] if r is not None]
        return len(widths) < 5 or np.linalg.norm(q[0] - q[1]) <= 1.45 * np.median(widths)

    return [
        q
        if q is not None
        and plausible(i, q)
        and optical._within(q, shape)
        and any(near(q, raw[j]) for j in range(max(i - 2, 0), min(i + 3, len(raw))) if j != i)
        else None
        for i, q in enumerate(raw)
    ]


def _gaps(frames, grays, poses):
    def find(i, q):
        edge = q[:2].mean(axis=0)
        u = q.mean(axis=0) - edge
        w = float(np.linalg.norm(u))
        # Wrist rotation can separate the axis of the scabbard from the blade.
        u = u / max(0.01, w)
        normal = np.asarray([u[1], -u[0]], dtype=np.float32)
        for offset in (0.0, 0.1, -0.1, 0.16, -0.16):
            v = u + offset * normal
            gap = seam.between(frames[i], edge, v / np.linalg.norm(v), w)
            if gap:
                return gap
        return None

    gaps = [find(i, q) if q is not None else None for i, q in enumerate(poses)]
    # Near the start of a draw the blade can be too short to detect. Check the fittings
    # again in each original frame; a prediction by itself never authorizes painting.
    for i, q in enumerate(poses):
        if gaps[i] is None:
            continue
        for step in (-1, 1):
            end = min(len(poses), i + 6) if step > 0 else max(-1, i - 6)
            for j, estimate in temporal.walk(grays, i, end, step, q):
                if gaps[j]:
                    break
                gap = find(j, estimate)
                if not gap:
                    break
                gaps[j] = gap
    return [
        g
        if g
        and any(
            h
            and abs(j - i) == 1
            and np.linalg.norm(np.subtract(g["center"], h["center"])) < g["length"] * 0.7
            for j, h in enumerate(gaps)
        )
        else None
        for i, g in enumerate(gaps)
    ]


def measure(frames, spec, grip=None, observations=None):
    gray = [cv.cvtColor(f, cv.COLOR_RGB2GRAY) for f in frames]
    tracks: dict = {p["component"]: ([], [], []) for p in spec["tracks"]}
    owners = []
    joints = []
    hue = ownership.pigment(grip)
    points = []
    seams: list[dict | None] = []
    cuts = []
    links: list = []
    illumination: list[int | None] = []
    support = []
    for start, end in temporal.shots(gray):
        cuts.append(start)
        gs = gray[start:end]
        video = frames[start:end]
        points.extend(belt.locate(video, gs))
        if observations is not None:
            picks, identities, evidence = holder.associate(
                video, observations[start:end], spec["auto"]
            )
            joints.extend(evidence)
        else:
            picks, identities = ownership.associate(video, hue)
        owners.extend(identities)
        disputed = [s not in ("matched", "single", "returned") for s in identities]
        boxes = [_parts(f, hit, spec["auto"]) for f, hit in zip(video, picks, strict=True)]
        for key, (all_raw, all_final, states) in tracks.items():
            raw = _supported([parts.get(key) for parts in boxes], gs[0].shape)
            final, labels = temporal.stabilize(gs, raw, spec["smooth"])
            if key == "sheath":
                final, labels = scabbard.follow(video, final, labels)
                if observations is None and all(st in ("single", "returned") for st in identities):
                    scabbard.resume(video, final, labels)
            for i, blocked in enumerate(disputed):
                if blocked:
                    final[i], labels[i] = None, "conflict"
            if key == "guard" and spec["auto"] == "swing":
                support.extend([q.round(2).tolist() if q is not None else None for q in final])
                part_links = [None] * len(gs)
                final = ornament.polish(final, gs, spec["smooth"], part_links)
                links.extend(part_links)
                illumination.extend(
                    ornament.tones(gs, final) if spec["smooth"] else [None] * len(gs)
                )
            all_raw.extend(raw)
            all_final.extend(final)
            states.extend(labels)
            if key == "sheath":
                seams.extend(
                    None if disputed[i] else g for i, g in enumerate(_gaps(video, gs, raw))
                )
    return tracks, dict(
        mode=spec["auto"],
        ownership=owners,
        holder=joints,
        links=links,
        support=support or [None] * len(frames),
        tones=illumination or [None] * len(frames),
        mounts=points,
        cuts=cuts,
        seams=seams or [None] * len(frames),
    )
