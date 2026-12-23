"""Optional FastVideo-environment regression checks. No project, GPU, models or network."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2 as cv
import numpy as np

if __package__:
    from . import prop_motion_score
    from ._harness import BACKEND
else:
    import prop_motion_score
    from _harness import BACKEND

sys.path.insert(0, str(BACKEND))
from prop_motion import engine, masks, optical, raster

QUAD = np.float32([[35, 84], [35, 52], [171, 52], [171, 84]])


def nonuniform():
    rng = np.random.default_rng(4821)
    original = rng.integers(10, 230, (144, 224), dtype=np.uint8)
    return np.repeat(original[:, :, None], 3, axis=2)


def movement():
    image = nonuniform()
    steps = [0, 3, 5, 9, 11, 15, 18, 22, 24]
    clip = np.stack([np.roll(image, d, axis=1) for d in steps])
    marks = [{"frame": i, "corners": (QUAD + [steps[i], 0]).tolist()} for i in (0, 8)]
    raw, smooth, states, _scores = optical.follow(clip, marks, 1)
    assert states[0] == states[-1] == "anchor" and states[1:8] == ["ok"] * 7, states
    assert (
        max(np.max(np.abs(q - QUAD - [x, 0])) for q, x in zip(raw, steps, strict=True))
        < 1.2
    )
    assert optical.jitter(smooth) < optical.jitter(raw)
    assert np.array_equal(raw[8], smooth[8])
    assert all(
        np.linalg.norm(a - b, axis=1).max() <= 1.601
        for a, b in zip(raw, smooth, strict=True)
    )
    clip[4] = 0
    _, _, states, _ = optical.follow(clip, marks, 1)
    assert states[4] == "lost" and states[5] == "ok"
    _, _, states, _ = optical.follow(clip, marks[:1], 1)
    assert states[4:] == ["lost"] * 5
    _, _, states, _ = optical.follow(np.zeros_like(clip), marks[:1], 1)
    assert states[1:] == ["lost"] * 8
    assert optical.jitter([QUAD, None, QUAD]) is None
    assert optical.jitter([QUAD, QUAD + 7, QUAD], {1}) is None
    print("motion, smooth bounds, cut, reacquisition and flat input OK")


def occlusion():
    frame = nonuniform()
    frame[:, 78:93] = [177, 107, 74]
    frame[:, 118:132] = [32, 104, 83]
    frame[57:69, 147:162] = [177, 107, 74]
    alpha = np.zeros(frame.shape[:2], np.uint8)
    cv.fillConvexPoly(alpha, QUAD.astype(np.int32), 255)
    ref = np.dstack((np.full_like(frame, 241), alpha)), QUAD

    def track(state):
        return {"rows": [{"state": state, "corners": QUAD.tolist(), "painted": 0}]}

    parts = {"hilt": track("anchor"), "guard": track("ok")}
    result, _, stat = engine._paint(frame, 0, dict.fromkeys(parts, ref), parts, 0.9)
    assert stat["outside"] == 0 and stat["hand"] and stat["sleeve"] and stat["changed"]
    assert parts["guard"]["rows"][0]["painted"] == 0
    assert np.array_equal(result[alpha == 0], frame[alpha == 0])
    for x in (85, 124):
        assert np.array_equal(result[:, x], frame[:, x]), x
    assert not np.array_equal(result[63, 154], frame[63, 154])
    for state in ["conflict", "review"]:
        saved, _, stat = engine._paint(frame, 0, {}, {"hilt": track(state)}, 1)
        assert not stat["changed"] and np.array_equal(saved, frame)
    print("skin, sleeve, internal brass, overlap and no-write on uncertainty OK")


def texture_and_linkage():
    # Strong vertical texture. A flat-region-only detector misses the entire band.
    frame = nonuniform()
    frame[:, 94:110:2] = [30, 99, 37]
    frame[:, 95:110:2] = [79, 185, 72]
    shape = np.zeros(frame.shape[:2], np.uint8)
    cv.fillConvexPoly(shape, QUAD.astype(np.int32), 1)
    _, cloth = masks.occlusion(frame, shape.astype(bool), QUAD)
    assert cloth[63:75, 96:108].all()
    handle = np.float32([[31, 78], [31, 58], [122, 58], [122, 78]])
    guard = np.float32([[118, 95], [118, 41], [146, 41], [146, 95]])

    def row(q, state):
        return {
            "corners": q.tolist() if q is not None else None,
            "state": state,
            "score": 1.0,
        }

    parts = {
        "hilt": {"rows": [row(handle, "ok") for _ in range(4)]},
        "guard": {
            "rows": [
                row(guard, "anchor"),
                row(None, "lost"),
                row(guard, "conflict"),
                row(None, "lost"),
            ]
        },
        "sheath": {"rows": [row(None, "lost") for _ in range(4)]},
    }
    clip = np.stack([frame, frame, frame, frame])
    optical.couple_guard(clip, parts)
    assert [r["state"] for r in parts["guard"]["rows"]] == [
        "anchor",
        "linked",
        "conflict",
        "lost",
    ]
    assert all(r["state"] == "lost" for r in parts["sheath"]["rows"])
    clip[1] = 0
    parts["guard"]["rows"][1] = row(None, "lost")
    optical.couple_guard(clip, parts)
    assert parts["guard"]["rows"][1]["state"] == "lost"
    print(
        "textured occlusion, verified linkage, disagreement and independent sheath OK"
    )


def antialiasing():
    """A half-pixel translation must not invert engraved stripes after downsampling."""
    template = np.full((128, 160, 4), 255, np.uint8)
    template.reshape(128, 40, 4, 4)[:, :, :2, :3] = 0
    template[:, :4, :] = 0
    target = (40, 32)
    first = np.diag([0.25, 0.25, 1.0])
    second = first.copy()
    second[0, 2] = 0.5
    inner = (slice(2, -2), slice(2, -2))
    original = [cv.warpPerspective(template, m, target) for m in (first, second)]
    assert cv.absdiff(original[0], original[1])[inner][:, :, 0].mean() > 200
    outputs = []
    for i, matrix in enumerate((first, second)):
        tile, alpha = masks._resample(template, matrix, target)
        assert np.array_equal(alpha, original[i][:, :, 3])
        outputs.append(tile[inner])
    assert cv.absdiff(*outputs).max() <= 1
    assert abs(outputs[0].mean() - 127.5) <= 1
    print("subpixel phase, contour and reduced texture flicker OK")


def paired(folder, meta):
    # A decoded textured clip must match itself. Exercise the same comparison
    # as the cloud runner, including provenance and mixed-input rejection.
    track = {"component": "guard", "source": {"corners": QUAD.tolist()}, "marks": []}
    data = {
        "video": meta,
        "auto": {"cuts": [0], "mode": "swing"},
        "blend": 0.8,
        "tracks": {"guard": {"rows": [{"raw": QUAD.tolist()}] * meta["count"]}},
    }
    for side in ("before", "after"):
        root = folder / side
        root.mkdir()
        (root / "report.json").write_text(json.dumps(data))
        (root / "plan.json").write_text(json.dumps({"tracks": [track]}))
        (root / "guard.png").write_bytes(b"identical")
        for key in ("fixed", "frames"):
            (root / f"{key}.rgb").write_bytes((folder / "frames.rgb").read_bytes())
    before, after = folder / "before", folder / "after"
    score = prop_motion_score.compare(before, after)
    assert score["n"] == meta["count"] - 1 and score["before"] == score["after"]
    assert score["after"]["effect"] == 0 and score["after"]["energy"] > 0

    def reject(reason):
        try:
            prop_motion_score.compare(before, after)
        except ValueError as exc:
            assert reason in str(exc)
        else:
            raise AssertionError(reason)

    (after / "guard.png").write_bytes(b"changed")
    reject("模板")
    (after / "guard.png").write_bytes(b"identical")
    (after / "report.json").write_text(json.dumps(dict(data, blend=0.25)))
    reject("同一原片")
    (after / "report.json").write_text(json.dumps(data))
    (after / "frames.rgb").write_bytes(bytes(224 * 144 * 3 * meta["count"]))
    reject("逐帧")
    print("paired comparison, changed reference, blend and decoded bytes OK")


def codec():
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        count = 9
        (folder / "meta.json").write_text(
            json.dumps({"width": 224, "height": 144, "count": count, "rate": "16/1"})
        )
        for name in ["fixed", "review"]:
            (folder / (name + ".rgb")).write_bytes(nonuniform().tobytes() * count)

        def run(mode, ok=True):
            p = subprocess.run(
                [sys.executable, "-m", "prop_motion.codec", mode, temp],
                check=False,
                capture_output=True,
                cwd=BACKEND,
                timeout=30,
            )
            assert (p.returncode == 0) == ok, (p.stdout, p.stderr)

        run("encode")
        path = folder / "input.mp4"
        path.write_bytes((folder / "fixed.mp4").read_bytes())
        run("decode")
        meta = json.loads((folder / "meta.json").read_text())
        assert (meta["count"], meta["fps"], meta["sha256"]) == (
            count,
            16,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        assert (folder / "frames.rgb").stat().st_size == count * 224 * 144 * 3
        assert meta["raster"]["profile"][-1] == raster.CONVERSION
        raster.verify(
            np.memmap(
                folder / "frames.rgb",
                mode="r",
                dtype=np.uint8,
                shape=(count, 144, 224, 3),
            ),
            meta,
        )
        paired(folder, meta)
        path.write_bytes(b"not a video")
        run("decode", False)
        path.write_bytes(b"0000ftypcorrupt")
        run("decode", False)
        print("isolated MP4 roundtrip, time base, digest and invalid input OK")


if __name__ == "__main__":
    cv.setNumThreads(1)
    movement()
    occlusion()
    texture_and_linkage()
    antialiasing()
    codec()
