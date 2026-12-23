"""Body and hand observations from RGB. The optional runtime only loads for bound previews."""

from __future__ import annotations
import importlib
import sys
from contextlib import contextmanager, ExitStack

import cv2 as cv
import numpy as np


from .joint_runtime import runtime_dir


def _region(frame, center, radius):
    h, w = frame.shape[:2]
    x, y = np.rint(center).astype(int)
    dx, dy = np.maximum(np.rint(radius), 2).astype(int)
    if x < 0 or x >= w or y < 0 or y >= h:
        return np.empty((0, 3), np.uint8)
    return frame[max(y - dy, 0) : y + dy, max(x - dx, 0) : x + dx].reshape(-1, 3)


def swatches(frame, points):
    # Restrict hair and costume samples to this person's head and upper torso.
    head = points[0, :2]
    a, b = points[11:13, :2]
    base = (a + b) / 2
    r = max(
        12.0,
        float(np.linalg.norm(points[7, :2] - points[8, :2])),
        0.46 * float(np.linalg.norm(base - head)),
    )
    top = head + np.array([0, -0.54 * r])
    hair = _region(frame, top, [0.62 * r, 0.42 * r])
    coat = _region(
        frame,
        base + np.array([0, 0.54 * r]),
        [max(r * 0.6, np.linalg.norm(a - b) * 0.45), 0.48 * r],
    )
    return hair, coat


def _colors(region, hair=False):
    if not len(region):
        return np.zeros(180)
    hsv = cv.cvtColor(region.reshape(-1, 1, 3), cv.COLOR_RGB2HSV).reshape(-1, 3).astype(float)
    h, s, v = hsv.T
    if hair:
        s = np.where((h > 3) & (h < 22) & (v > 100) & (s < 175), 0, s)
    votes = np.bincount(h.astype(int), weights=(s > 52) * (v > 24) * (s / 255), minlength=180)
    return votes / len(region)


def _dominant(region, hair=False):
    votes = _colors(region, hair)
    window = sum(np.roll(votes, i) for i in range(-10, 11))
    if window.max() < 0.055:
        return None
    # Weighted centre over the nearest hue cluster, including wrap at red.
    i = int(window.argmax())
    offset = (np.arange(180) - i + 90) % 180 - 90
    return round(i + np.average(offset, weights=votes * (abs(offset) < 14))) % 180


def _match(region, hue, hair=False):
    if hue is None:
        return None
    votes = _colors(region, hair)
    distance = np.abs((np.arange(180) - hue + 90) % 180 - 90)
    return round(
        float(np.minimum(1, (votes * np.clip((25 - distance) / 12, 0, 1)).sum() / 0.18)), 3
    )


def _bodies(mp, body, frame):
    h, w = frame.shape[:2]
    detections = body.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=frame))
    return [
        np.asarray([[p.x * w, p.y * h, p.visibility] for p in person])
        for person in detections.pose_landmarks
        if person[0].visibility > 0.5
    ]


@contextmanager
def detectors():
    root = runtime_dir()
    site = str(root / "python")
    if site not in sys.path:
        sys.path.append(site)
    try:
        mp = importlib.import_module("mediapipe")

        v = mp.tasks.vision
        with ExitStack() as stack:
            body = stack.enter_context(
                v.PoseLandmarker.create_from_options(
                    v.PoseLandmarkerOptions(
                        base_options=mp.tasks.BaseOptions(model_asset_path=str(root / "pose.task")),
                        num_poses=4,
                        min_pose_detection_confidence=0.22,
                        min_pose_presence_confidence=0.22,
                    )
                )
            )
            hand = stack.enter_context(
                v.HandLandmarker.create_from_options(
                    v.HandLandmarkerOptions(
                        base_options=mp.tasks.BaseOptions(
                            model_asset_path=str(root / "landmarker.task")
                        ),
                        num_hands=5,
                        min_hand_detection_confidence=0.23,
                        min_hand_presence_confidence=0.2,
                    )
                )
            )
            yield mp, body, hand
    except (ImportError, RuntimeError, OSError) as e:
        raise ValueError("持剑人跟踪环境不可用，请检查姿态与手部模型") from e


def palette(models, frame):
    mp, body, _ = models
    people = _bodies(mp, body, frame)
    if len(people) != 1:
        raise ValueError("请选用能清晰辨认单人头肩的封面定妆图")
    colors = [_dominant(region, i == 0) for i, region in enumerate(swatches(frame, people[0]))]
    if not any(c is not None for c in colors):
        raise ValueError("定妆图无法提供可靠配色，请换用彩色单人定妆图")
    return colors


def observe(models, frame, colors, *, verify_side=False):
    mp, body, hand = models
    h, w = frame.shape[:2]
    people = []
    bodies = _bodies(mp, body, frame)
    found = hand.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=frame))
    # Wide duels often suppress a profile body behind the more frontal one.
    # Rescan only a half with an uncovered palm; merge by head location.
    if len(bodies) < 2 and w > h and len(found.hand_landmarks) >= 2:
        for lo, hi in [(0, round(0.59 * w)), (round(0.41 * w), w)]:
            if not any(lo <= handmarks[9].x * w < hi for handmarks in found.hand_landmarks):
                continue
            if any(lo <= q[0, 0] < hi for q in bodies):
                continue
            for q in _bodies(mp, body, np.ascontiguousarray(frame[:, lo:hi])):
                q[:, 0] += lo
                if all(np.linalg.norm(q[0, :2] - z[0, :2]) > 0.17 * h for z in bodies):
                    bodies.append(q)
    for p in bodies:
        match = [
            _match(area, hue, i == 0)
            for i, (area, hue) in enumerate(zip(swatches(frame, p), colors, strict=True))
        ]
        people.append(
            dict(
                head=p[0, :2].round(1).tolist(),
                match=match,
                arms=[p[[i, i + 2, i + 4]].round(2).tolist() for i in (11, 12)],
            )
        )
    hands = [
        np.round([[p.x * w, p.y * h] for p in row], 1).tolist() for row in found.hand_landmarks
    ]
    sides = [(h[0].category_name, round(float(h[0].score), 3)) for h in found.handedness]
    mirrored: list[tuple[str, float] | None] = [None] * len(hands)
    if verify_side and hands:
        # Re-detect after reflection. Match by MCP centre, never by detector order.
        mirror = hand.detect(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(frame[:, ::-1]))
        )
        for i, original in enumerate(hands):
            palm = np.asarray(original)[[0, 5, 9, 13, 17]]
            scale = max(6.0, float(np.ptp(palm, axis=0).max()))
            options = []
            for pts, choice in zip(mirror.hand_landmarks, mirror.handedness, strict=True):
                flipped = np.array([[(1 - p.x) * w, p.y * h] for p in pts])[[0, 5, 9, 13, 17]]
                distance = np.linalg.norm(palm - flipped, axis=1).mean()
                if distance < 0.55 * scale:
                    label = "Right" if choice[0].category_name == "Left" else "Left"
                    options.append((distance, label, round(float(choice[0].score), 3)))
            if options:
                mirrored[i] = min(options)[1:]
    return dict(people=people, hands=hands, sides=sides, mirrored=mirrored)


def scan(frames, portrait, colors=None):
    with detectors() as models:
        if colors is None:
            colors = palette(models, portrait)
        return [observe(models, f, colors) for f in frames]
