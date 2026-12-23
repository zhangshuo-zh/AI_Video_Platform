"""Compare two unencoded previews of the same source. Run beside the numerical package."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2 as cv
import numpy as np

if (Path(__file__).resolve().parents[1] / "app/backend/prop_motion").is_dir():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/backend"))
from prop_motion import optical, raster


def load_clip(folder):
    receipt = json.loads((folder / "report.json").read_text())
    meta = receipt["video"]
    shape = (meta["count"], meta["height"], meta["width"], 3)

    def mapped(name):
        return np.memmap(folder / (name + ".rgb"), "uint8", "r", shape=shape)

    raw = mapped("frames")
    raster.verify(raw, meta)
    return receipt, raw, mapped("fixed")


def gray(clip, t):
    return cv.cvtColor(clip[t], cv.COLOR_RGB2GRAY)


def change(movie, i, quad, projected, left, right):
    t = optical.canonical(gray(movie, i), quad).astype(np.float32)
    v = optical.canonical(gray(movie, i + 1), projected).astype(np.float32)

    def detail(image):
        return image - cv.GaussianBlur(image, (7, 7), 1.35)

    left_detail, right_detail = detail(t), detail(v)
    return [
        float(np.abs(v - t).mean()),
        float(np.abs((v - right) - (t - left)).mean()),
        float(np.abs(right_detail - left_detail).mean()),
        float((np.abs(right_detail).mean() + np.abs(left_detail).mean()) * 0.5),
    ]


def compare(before, after):
    """Same raw detection, same photometric support, same transform for both treatments."""

    def template(folder):
        plan = json.loads((folder / "plan.json").read_text())
        guard = next(p for p in plan["tracks"] if p["component"] == "guard")
        return guard, hashlib.sha256((folder / "guard.png").read_bytes()).hexdigest()

    if template(before) != template(after):
        raise ValueError("剑格参考图或模板范围不同")
    first, raw, a = load_clip(before)
    second, _, b = load_clip(after)
    if (
        first["video"] != second["video"]
        or first["auto"]["cuts"] != second["auto"]["cuts"]
        or first["blend"] != second["blend"]
        or first["auto"]["mode"] != second["auto"]["mode"]
    ):
        raise ValueError("必须使用同一原片")
    paths = first["tracks"]["guard"]["rows"]
    peer = second["tracks"]["guard"]["rows"]
    if [x["raw"] for x in paths] != [x["raw"] for x in peer]:
        raise ValueError("两组原始定位不同")
    samples = []
    cv.setNumThreads(1)
    cv.setRNGSeed(133)
    for i, row in enumerate(paths[:-1]):
        if row["raw"] is None or i + 1 in first["auto"]["cuts"] or not paths[i + 1]["raw"]:
            continue
        quad = np.asarray(row["raw"], np.float32)

        start, finish = gray(raw, i), gray(raw, i + 1)
        result = optical._advance(start, finish, quad)
        if result is None or result[1] < 0.15:
            continue
        # Round subpixel flow onto a common grid before comparing either image.
        projected = np.rint(result[0] * 8) / 8
        left = optical.canonical(start, quad)
        right = optical.canonical(finish, projected)
        if optical._similarity(left, right) < 0.27:
            continue

        samples.append(
            {
                "frame": i,
                "before": change(a, i, quad, projected, left, right),
                "after": change(b, i, quad, projected, left, right),
            }
        )
    if not samples:
        raise ValueError("没有可配对的帧")

    def mean(k):
        scene, effect, texture, energy = np.mean([r[k] for r in samples], axis=0)
        return {
            "luma": float(scene),
            "effect": float(effect),
            "texture": float(texture),
            "energy": float(energy),
        }

    return {
        "protocol": "guard-pair-v2",
        "raster": first["video"]["raster"]["sha256"],
        "n": len(samples),
        "before": mean("before"),
        "after": mean("after"),
        "samples": samples,
    }


def inspect_regions(root, boxes):
    rows = []
    for k, probes in boxes.items():
        _, raw, fixed = load_clip(root / k)
        for kind, i, l, t, r, b in probes:
            if not (
                0 <= i < len(raw) and 0 <= l < r <= raw.shape[2] and 0 <= t < b <= raw.shape[1]
            ):
                raise ValueError("抽检框越界")
            old = raw[i, t:b, l:r]
            new = fixed[i, t:b, l:r]
            diff = np.any(old != new, axis=2)
            rows.append(
                {
                    "clip": k,
                    "kind": kind,
                    "frame": i,
                    "box": [l, t, r, b],
                    "count": diff.size,
                    "changed": int(diff.sum()),
                }
            )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--regions", type=Path)
    args = parser.parse_args()
    report = compare(args.baseline, args.candidate)
    if args.regions:
        report["regions"] = inspect_regions(
            args.candidate.parent, json.loads(args.regions.read_text())
        )
    print(json.dumps(report, allow_nan=False, indent=2))
