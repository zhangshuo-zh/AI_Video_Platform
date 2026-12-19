"""Bounded preview in the FastVideo environment. All regions come from the raw frames."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import cv2 as cv
import numpy as np

from . import masks, optical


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


def _paint(frame, i, refs, tracks, strength):
    # Build a global front layer before compositing the first part. Another part cannot
    # paint over a protected finger, even if two fitted quadrilaterals overlap.
    result = frame.copy()
    review = frame.copy()
    hands = np.zeros(frame.shape[:2], bool)
    cloth = np.zeros_like(hands)
    painted = np.zeros_like(hands)
    regions = []
    for key, track in tracks.items():
        row = track["rows"][i]
        if row["corners"] is None:
            continue
        quad = np.asarray(row["corners"], dtype=np.float32)
        if row["state"] in ("review", "conflict"):
            cv.polylines(review, [np.asarray(quad, dtype=np.int32)], True, (255, 184, 53), 2)
            continue
        region, patch, shape, hand, sleeve = masks.layer(frame, refs[key], quad)
        hands[region] |= hand
        cloth[region] |= sleeve
        regions.append((row, region, patch, shape))
    cloth &= ~hands
    front = hands | cloth
    for row, region, patch, shape in regions:
        row.update(
            hand=int((hands[region] & shape).sum()),
            sleeve=int((cloth[region] & shape).sum()),
            overlap=int((shape & painted[region]).sum()),
        )
        allowed = shape & ~front[region] & ~painted[region]
        if allowed.sum() < max(20, shape.sum() * 0.1):
            row["state"] = "occluded"
            continue
        row["painted"] = masks.composite(result[region], review[region], patch, allowed, strength)
        painted[region] |= allowed
    for area, color in [(hands, [250, 88, 76]), (cloth, [62, 148, 253])]:
        review[area] = np.asarray(0.33 * review[area] + 0.67 * np.asarray(color, dtype=np.float32), dtype=np.uint8)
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


def render(folder):
    started = time.monotonic()
    cv.setNumThreads(1)
    cv.setRNGSeed(41)
    cv.ocl.setUseOpenCL(False)
    meta = json.loads((folder / "meta.json").read_text())
    spec = json.loads((folder / "plan.json").read_text())
    shape = (meta["count"], meta["height"], meta["width"], 3)
    frames = np.memmap(folder / "frames.rgb", np.uint8, "r", shape=shape)
    if [shape[2], shape[1]] != spec["size"]:
        raise ValueError("预览尺寸与解码视频不符，请检查旋转信息")
    refs = {}
    tracks = {}
    for part in spec["tracks"]:
        key = part["component"]
        if key not in ("guard", "hilt", "sheath", "pendant") or key in refs:
            raise ValueError("请检查部件类型和重复项")
        refs[key] = masks.reference(folder / (key + ".png"), part["source"])
        tracks[key] = _track(frames, part, spec["smooth"])
    optical.couple_guard(frames, tracks)
    totals = []
    with (folder / "fixed.rgb").open("wb") as fixed, (folder / "review.rgb").open("wb") as overlay:
        for i, frame in enumerate(frames):
            output, review, stat = _paint(frame, i, refs, tracks, spec["blend"])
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
        engine="flow-5",
    )
    (folder / "report.json").write_text(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    try:
        render(Path(sys.argv[1]))
    except ValueError as exc:
        print(str(exc))
        raise SystemExit(2) from None
