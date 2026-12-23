"""Local residual retention under the same front mask. No edits outside support."""

from __future__ import annotations
import cv2 as cv
import numpy as np


def _fine(rgb, allowed):
    """Normalized blur refuses samples from excluded sleeves or holes in the projected atlas."""
    weights = allowed.astype(np.float32)
    value = rgb.astype(np.float32)
    denom = cv.GaussianBlur(weights, (7, 7), 1.35)
    smoothed = cv.GaussianBlur(value * weights[:, :, None], (7, 7), 1.35)
    return value - smoothed / np.maximum(0.001, denom[:, :, None])


def adapt(frame, patch, allowed, row):
    # Keep the original high frequencies wherever registration or foreshortening
    # makes overwriting real engraving risky. The atlas still supplies low bands.
    a, b = _fine(frame, allowed), _fine(patch, allowed)
    orig = np.mean(np.abs(a), axis=2)
    lost = float(orig[allowed].mean())
    strength = float(np.mean(np.abs(b[allowed])))
    agreement = float(
        (a[allowed] * b[allowed]).sum()
        / max(1.0, np.linalg.norm(a[allowed]) * np.linalg.norm(b[allowed]))
    )
    mismatch = float(np.clip(0.8 - agreement, 0, 1))
    keep = min(0.94, 0.55 + 0.34 * mismatch + 0.1 * max(0.0, 1 - strength / max(0.1, lost)))
    side = row.get("view") == "side"
    if side:
        keep *= 0.48
    old = frame.astype(np.float32)
    base = patch.astype(np.float32)
    # Partial prototypes carry lighting from another pose. Limit chroma and
    # low-frequency changes before transferring the verified layer.
    delta = base - old + keep * (np.clip(a, -32, 32) - np.clip(b, -32, 32))
    delta = np.clip(delta, -165.0, 165.0) if side else np.clip(delta, -50.0, 50.0)
    weight = 1.0 if side else 0.85 if row.get("reference") == "sample" else 0.68
    result = old + delta * weight
    row["texture"] = dict(
        retain=round(keep, 4), source=round(lost, 4), reference=round(strength, 4)
    )
    return np.rint(result).clip(0, 255).astype(np.uint8)
