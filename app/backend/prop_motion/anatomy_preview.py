"""Standalone grip QC. Input is either one still or the shared canonical RGB stream."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import cv2 as cv
import numpy as np
from PIL import Image

from . import anatomy, anatomy_repair as repair, anatomy_recheck, skeleton, temporal


def photo(path):
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))


def locate(frame, crop):
    """Allow screen scaling. Never infer which shoulder from a hand-only screenshot."""
    h, w = frame.shape[:2]
    y, x = crop.shape[:2]
    base = cv.cvtColor(frame, cv.COLOR_RGB2GRAY)
    needle = cv.cvtColor(crop, cv.COLOR_RGB2GRAY)
    if np.std(needle) < 7:
        raise ValueError("局部截图细节不足")
    best: tuple[float, list[int] | None] = (-1.0, None)
    for r in np.geomspace(0.38, min(3.0, w / x, h / y), 56):
        size = (round(x * r), round(y * r))
        if min(size) < 22 or max(size) > max(w, h) or size[0] > w or size[1] > h:
            continue
        target = cv.resize(needle, size, interpolation=cv.INTER_AREA if r < 1 else cv.INTER_LINEAR)
        _, score, _, (left, top) = cv.minMaxLoc(cv.matchTemplate(base, target, cv.TM_CCOEFF_NORMED))
        if score > best[0]:
            best = (score, [left, top, left + size[0], top + size[1]])
    if best[0] < 0.86:
        raise ValueError("截图与全图无法可靠匹配，请选同一帧")
    return dict(score=round(best[0], 4), box=best[1])


def _inside(row, box):
    x, y = row["center"]
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def check_still(models, folder):
    frame = photo(folder / "input.png")
    rows = repair.inspect(models, frame)
    report: dict = dict(rows=[rows], cuts=[0], size=list(frame.shape[1::-1]), repairs={})
    focus = folder / "focus.png"
    if focus.exists():
        report["focus"] = locate(frame, photo(focus))
    path = folder / "reference.png"
    if path.exists():
        donor = photo(path)
        if donor.shape != frame.shape:
            raise ValueError("候选图与原图尺寸须一致")
        ref = repair.inspect(models, donor)
        targets = [r for r in rows if r["issues"]]
        if not focus.exists() or all(_inside(r, report["focus"]["box"]) for r in targets):
            result = repair.propose(models, frame, rows, [(donor, ref, "reference")])
            if result:
                out, report["repairs"][0] = result
                Image.fromarray(out).save(folder / "proposal.png")
    return report


def _automatic_donors(frames, rows, start, end, i):
    # Use nearby matched observations only in the very same uninterrupted track.
    for jump in (-1, 1, -2, 2, -3, 3, -4, 4, -5, 5, -6, 6, -7, 7, -8, 8):
        j = i + jump
        if start <= j < end:
            peers = [
                p for p in rows[j] if any(r["issues"] and r["track"] == p["track"] for r in rows[i])
            ]
            if peers:
                yield frames[j], peers, j


def check_clip(models, folder, *, observations=None):
    meta = json.loads((folder / "meta.json").read_text())
    w, h, n = meta["width"], meta["height"], meta["count"]
    frames = np.memmap(folder / "frames.rgb", mode="r", dtype=np.uint8, shape=(n, h, w, 3))
    shots = list(temporal.shots([cv.cvtColor(f, cv.COLOR_RGB2GRAY) for f in frames]))
    cuts = [a for a, _ in shots]
    rows = (
        [anatomy.measure(o, b, (w, h), f) for f, (o, b) in zip(frames, observations, strict=True)]
        if observations is not None
        else [repair.inspect(models, f) for f in frames]
    )
    retries = anatomy_recheck.fill(models, frames, rows, shots)
    anatomy.attach(rows, cuts)
    changes = {}
    ref = folder / "reference.png"
    donors = []
    if ref.exists():
        donor = photo(ref)
        if abs(donor.shape[1] / donor.shape[0] - w / h) > 0.005:
            raise ValueError("参考图需要与原片宽高比一致")
        donor = cv.resize(donor, (w, h), interpolation=cv.INTER_AREA)
        donors = [(donor, repair.inspect(models, donor), "reference")]
    tentative = {}
    budget = [60]
    with (folder / "fixed.rgb").open("w+b") as fixed:
        for start, end in shots:
            for i in range(start, end):
                frame = frames[i]
                candidates = donors + list(_automatic_donors(frames, rows, start, end, i))
                result = (
                    repair.propose(models, frame, rows[i], candidates, budget=budget)
                    if any(r["issues"] for r in rows[i])
                    else None
                )
                if result:
                    frame, tentative[i] = result
                fixed.write(frame.tobytes())
        # An isolated replacement during a longer fault creates a visible hand flash.
        # Promote a temporal edit only as a complete, independently rechecked run.
        for start, end in shots:
            i = start
            while i < end:
                if i not in tentative:
                    i += 1
                    continue
                j = i + 1
                while j < end and j in tentative:
                    j += 1

                def overlaps(f, g):
                    return any(
                        set(r["issues"]) - {"switch"} and r["track"] == other["track"]
                        for r in rows[f]
                        for other in rows[g]
                        if other["issues"]
                    )

                partial = (i > start and overlaps(i - 1, i)) or (j < end and overlaps(j, j - 1))
                if j - i >= 3 and not partial:
                    changes.update({f: tentative[f] for f in range(i, j)})
                else:
                    fixed.seek(i * w * h * 3)
                    fixed.write(frames[i:j].tobytes())
                i = j
    return dict(
        size=[w, h],
        rows=rows,
        cuts=cuts,
        repairs=changes,
        retry_checks=retries,
        fps=meta["fps"],
        checks=60 - budget[0],
        limited=budget[0] == 0,
    )


def analyze(models, folder, *, observations=None):
    started = time.monotonic()
    report = (
        check_still(models, folder)
        if (folder / "input.png").is_file()
        else check_clip(models, folder, observations=observations)
    )
    rows = report["rows"]
    report.update(
        engine="hand-qc-1",
        counts=anatomy.summary(rows),
        unknown=sum(not r for r in rows),
        seconds=round(time.monotonic() - started, 3),
    )
    (folder / "quality.json").write_text(json.dumps(report, allow_nan=False))
    return report


def recheck_candidate(models, folder):
    """Re-measure every changed frame after H.264 compression. A missing hand is not success."""
    m = json.loads((folder / "meta.json").read_text())
    r = json.loads((folder.parent / "quality.json").read_text())
    frames = np.memmap(
        folder / "frames.rgb",
        mode="r",
        dtype=np.uint8,
        shape=(m["count"], m["height"], m["width"], 3),
    )
    if (
        r["size"] != [m["width"], m["height"]]
        or len(r["rows"]) != len(frames)
        or r["fps"] != m["fps"]
    ):
        raise ValueError("编码后尺寸或时基变化")
    result = {}
    for key, change in r["repairs"].items():
        ok, out = anatomy_recheck.verify(models, frames[int(key)], change["after"])
        result[key] = dict(ok=ok, after=out)
    (folder / "validation.json").write_text(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    cv.setNumThreads(1)
    try:
        with skeleton.detectors() as models:
            if sys.argv[1] == "verify":
                recheck_candidate(models, Path(sys.argv[2]))
            else:
                analyze(models, Path(sys.argv[1]))
    except ValueError as exc:
        print(str(exc))
        raise SystemExit(2) from None
