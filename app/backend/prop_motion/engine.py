"""Bounded preview in the FastVideo environment. All regions come from the raw frames."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import cv2 as cv
import numpy as np

from . import (
    masks,
    holder,
    skeleton,
    optical,
    automatic,
    seam,
    temporal,
    ornament,
    raster,
    detail,
    scabbard,
    identity,
    texture,
)


def _spans(rows):
    intervals: list[dict] = []
    for i, row in enumerate(rows):
        state = row["state"]
        if not intervals or intervals[-1]["state"] != state:
            intervals.append(dict(first=i, last=i, state=state))
        else:
            intervals[-1]["last"] = i
    return intervals


def _point_rows(raw, poses, states, scores):
    def corners(q):
        return None if q is None else q.round(2).tolist()

    return [
        dict(
            state=state,
            score=s,
            raw=corners(r),
            corners=corners(p),
            hand=0,
            sleeve=0,
            painted=0,
            overlap=0,
        )
        for r, p, state, s in zip(raw, poses, states, scores, strict=True)
    ]


def _track(frames, track, amount):
    n, h, w = frames.shape[:3]
    for m in track["marks"]:
        q = np.asarray(m["corners"])
        if not 0 <= m["frame"] < n or q.min() < 0 or q[:, 0].max() >= w or q[:, 1].max() >= h:
            raise ValueError("标记的帧号或角点超出视频范围")
    raw, poses, states, scores = optical.follow(frames, track["marks"], amount)
    keys = {m["frame"] for m in track["marks"]}
    return dict(
        component=track["component"],
        rows=_point_rows(raw, poses, states, scores),
        raw_jitter=optical.jitter(raw, keys),
        smooth_jitter=optical.jitter(poses, keys),
        marks=sorted(keys),
        span=track["span"],
    )


def _measure(frames, spec, grip=None, observations=None):
    paths, auto = automatic.measure(frames, spec, grip, observations)
    tracks = {}
    cuts = {j for i in auto["cuts"] for j in (i - 1, i)}
    for part in spec["tracks"]:
        key = part["component"]
        raw, final, states = paths[key]
        matched = [q if base is not None else None for q, base in zip(final, raw, strict=True)]
        tracks[key] = dict(
            component=key,
            span=part["span"],
            marks=[],
            rows=_point_rows(raw, final, states, [None] * len(raw)),
            raw_jitter=optical.jitter(raw, cuts),
            smooth_jitter=optical.jitter(matched, cuts),
        )
    if "sheath" in tracks:
        scabbard.taper(tracks["sheath"]["rows"], auto["cuts"])
    return tracks, auto


def _mouth(ref):
    # Keep a full scabbard for lacquer sampling but only fit its top ferrule at the mouth.
    texture, corners = ref
    w = np.linalg.norm(corners[0] - corners[1])
    length = np.linalg.norm(corners[0] - corners[-1])
    visible = corners.copy()
    edge = corners[:2][::-1]
    visible[2:] = edge + (corners[2:] - edge) * min(1.0, 1.65 * w / max(length, 1.0))
    return texture, visible


def _paint(frame, i, refs, tracks, strength, auto=None):
    # Build a global front layer before compositing the first part. Another part cannot
    # paint over a protected finger, even if two fitted quadrilaterals overlap.
    result = frame.copy()
    review = frame.copy()
    hands = np.zeros(frame.shape[:2], bool)
    cloth = np.zeros_like(hands)
    painted = np.zeros_like(hands)
    regions = []
    gap = auto["seams"][i] if auto else None
    if gap:
        q = temporal.rectangle(gap["center"], gap["unit"], 1.55 * gap["width"], gap["length"])
        l, t = np.maximum(np.floor(q.min(axis=0)).astype(int) - 12, 0)
        r, b = np.minimum(np.ceil(q.max(axis=0)).astype(int) + 13, frame.shape[:2][::-1])
        region = (slice(t, b), slice(l, r))
        shape, patch = seam.restore(frame[region], (l, t), gap, refs["sheath"])
        skin, sleeve = masks.occlusion(
            frame[region], shape, q - np.asarray([l, t], dtype=np.float32)
        )
        hands[region] |= skin
        cloth[region] |= sleeve
        gap.update(painted=0, before=0, after=0)
        regions.append((gap, region, patch, shape))
    for key, track in tracks.items():
        row = track["rows"][i]
        if row["corners"] is None:
            continue
        quad = np.asarray(row["corners"], dtype=np.float32)
        if row["state"] in ("review", "conflict"):
            cv.polylines(review, [np.asarray(quad, dtype=np.int32)], True, (255, 184, 53), 2)
            continue
        view = row.get("reference", "main")
        if view == "observe":
            continue
        ref = _mouth(refs[key]) if auto and key == "sheath" else refs[key]
        if view != "main":
            ref = refs[(key, row["sample"] if view == "sample" else view)]
        if auto and key == "guard" and auto.get("support") and auto["support"][i] is not None:
            surface = np.asarray(auto["support"][i], np.float32)
            region, patch, shape, hand, sleeve = masks.layer(frame, ref, surface, quad)
        else:
            region, patch, shape, hand, sleeve = masks.layer(frame, ref, quad)
        if auto:
            offset = np.asarray([region[1].start, region[0].start], np.float32)
            identity.constrain(frame[region], shape, quad - offset, row)
            if auto.get("holder") and auto["mode"] == "swing":
                holder.steel(shape, offset, auto["holder"][i])
            # Keep the blade unpainted and do not stamp a gold fitting across a green robe.
            r, g, b = cv.split(frame[region].astype(np.int16))
            shape &= ~(
                ((g > r * 1.6) & (g > b + 8) & (r < 75))
                | ((b >= r - 13) & (b > 143) & (g > b - 16))
            )
        if auto and key == "guard" and auto.get("tones"):
            patch = ornament.light(patch, shape, auto["tones"][i])
        if row.get("observation"):
            # A motion-blurred wing must not receive the full sharpness of a static master.
            if row["state"] == "reidentified":
                patch = cv.GaussianBlur(patch, (5, 5), 0.72)
            row["view_blend"] = 0.56 if row["state"] == "reidentified" else 0.65
        hands[region] |= hand
        cloth[region] |= sleeve
        regions.append((row, region, patch, shape))
    if auto and auto.get("holder"):
        holder.protect(hands, auto["holder"][i])
    cloth &= ~hands
    front = hands | cloth
    for row, region, patch, shape in regions:
        row.update(
            hand=int((hands[region] & shape).sum()),
            sleeve=int((cloth[region] & shape).sum()),
            overlap=int((shape & painted[region]).sum()),
        )
        allowed = shape & ~front[region] & ~painted[region]
        if gap is not None and row is gap:
            before = shape & (frame[region].min(axis=2) > 140)
            row["before"] = int(before.sum())
            if allowed.sum() >= 0.65 * shape.sum() and allowed.sum() >= 24:
                row["painted"] = masks.composite(
                    result[region],
                    review[region],
                    patch,
                    allowed,
                    min(1.0, 1.23 * strength),
                    feather=1.0,
                )
                painted[region] |= allowed
            row["after"] = int((before & (result[region].min(axis=2) > 140)).sum())
            continue
        if allowed.sum() < max(20, shape.sum() * 0.1):
            if row.get("observation") or row.get("state") == "resumed":
                row["reference"] = "observe"
                continue
            row["state"] = "occluded"
            continue
        if auto and (row.get("observation") or row.get("reference") == "side"):
            patch = texture.adapt(frame[region], patch, allowed, row)
        row["painted"] = masks.composite(
            result[region],
            review[region],
            patch,
            allowed,
            strength * row.get("opacity", 1.0) * row.get("view_blend", 1.0),
        )
        painted[region] |= allowed
    for area, color in [(hands, [250, 88, 76]), (cloth, [62, 148, 253])]:
        review[area] = np.asarray(
            0.33 * review[area] + 0.67 * np.asarray(color, dtype=np.float32), dtype=np.uint8
        )
    if auto:
        for t in tracks.values():
            identity.marker(review, t["rows"][i])
    if auto and auto.get("holder"):
        holder.draw(review, auto["holder"][i])
    if auto and (point := auto["mounts"][i]["point"]):
        cv.circle(review, tuple(point), 10, (209, 108, 255), 2, cv.LINE_AA)
    changed = np.any(result != frame, axis=2)
    bad = int((changed & (~painted | front)).sum())
    if bad:
        raise ValueError("检测到保护区被修改，已停止输出")
    return (
        result,
        review,
        dict(
            painted=int(painted.sum()),
            changed=int(changed.sum()),
            hand=int(hands.sum()),
            sleeve=int(cloth.sum()),
            outside=bad,
        ),
    )


def render(folder, *, palette=None):
    started = time.monotonic()
    cv.setNumThreads(1)
    cv.setRNGSeed(41)
    cv.ocl.setUseOpenCL(False)
    meta = json.loads((folder / "meta.json").read_text())
    spec = json.loads((folder / "plan.json").read_text())
    shape = (meta["count"], meta["height"], meta["width"], 3)
    frames = np.memmap(folder / "frames.rgb", np.uint8, "r", shape=shape)
    raster.verify(frames, meta)
    if [shape[2], shape[1]] != spec["size"]:
        raise ValueError("预览尺寸与解码视频不符，请检查旋转信息")
    refs = {}
    tracks = {}
    for part in spec["tracks"]:
        key = part["component"]
        if key not in ("guard", "hilt", "sheath", "pendant") or key in refs:
            raise ValueError("请检查部件类型和重复项")
        refs[key] = masks.reference(folder / (key + ".png"), part["source"])
        if not spec.get("auto"):
            tracks[key] = _track(frames, part, spec["smooth"])
    auto = None
    if spec.get("auto"):
        grip = masks.reference(folder / "grip.png", spec["grip"]) if spec.get("grip") else None
        observations = None
        if spec.get("holder"):
            portrait = None if palette is not None else cv.imread(str(folder / "portrait.png"))
            if palette is None and portrait is None:
                raise ValueError("持剑人定妆图不可用")
            observations = skeleton.scan(
                frames, portrait[:, :, ::-1].copy() if portrait is not None else None, palette
            )
        tracks, auto = _measure(frames, spec, grip, observations)
        variants = {part["component"]: identity.load(folder, part) for part in spec["tracks"]}
        identity.bind(frames, tracks, auto, refs, variants, spec.get("sample_views", False))
        for key, views in variants.items():
            refs.update({(key, view): ref for view, ref in views.items()})
    else:
        optical.couple_guard(frames, tracks)
    totals = []
    with (folder / "fixed.rgb").open("wb") as fixed, (folder / "review.rgb").open("wb") as overlay:
        stream = (
            _paint(frame, i, refs, tracks, spec["blend"], auto) for i, frame in enumerate(frames)
        )
        if auto and auto["links"]:
            stream = detail.finish(
                stream, frames, auto["links"], spec["smooth"] * min(1.0, spec["blend"] / 0.8)
            )
        for output, review, stat in stream:
            fixed.write(output.tobytes())
            overlay.write(review.tobytes())
            totals.append(stat)
    for track in tracks.values():
        track["spans"] = _spans(track["rows"])
    report = dict(
        video=meta,
        tracks=tracks,
        frames=totals,
        seconds=round(time.monotonic() - started, 3),
        blend=spec["blend"],
        smooth=spec["smooth"],
        engine="flow-10" if spec.get("holder") else "flow-9" if auto else "flow-5",
    )
    if auto:
        report["auto"] = auto
    (folder / "report.json").write_text(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    try:
        render(Path(sys.argv[1]))
    except ValueError as exc:
        print(str(exc))
        raise SystemExit(2) from None
