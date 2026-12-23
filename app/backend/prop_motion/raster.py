"""Portable H.264 planar input. Round once in signed integer space before saturating."""

from __future__ import annotations

import hashlib

import numpy as np

CONVERSION = "planar8-q14-v1"
# Q14 [Y, V→R, U→G, V→G, U→B]. 8-bit full and studio swing, BT.601/709.
_FACTORS = {
    ("601", False): (19077, 26149, -6419, -13320, 33050),
    ("709", False): (19077, 29372, -3494, -8731, 34610),
    ("601", True): (16384, 22970, -5638, -11700, 29032),
    ("709", True): (16384, 25802, -3069, -7670, 30402),
}


def convert(y, u, v, matrix, full):
    """Co-sited nearest chroma expansion, deterministic for even-sized 420, 422 and 444."""
    h, w = y.shape
    if u.shape != v.shape or u.shape not in ((h // 2, w // 2), (h, w // 2), (h, w)):
        raise ValueError("色度采样尺寸无效")
    if u.shape[0] != h:
        u, v = u.repeat(2, axis=0), v.repeat(2, axis=0)
    if u.shape[1] != w:
        u, v = u.repeat(2, axis=1), v.repeat(2, axis=1)
    cy, rv, gu, gv, bu = _FACTORS[matrix, full]
    u = u.astype(np.int32) - 128
    v = v.astype(np.int32) - 128
    luma = (y.astype(np.int32) - (0 if full else 16)) * cy + 8192
    rgb = np.empty((h, w, 3), np.uint8)
    for i, chroma in enumerate((rv * v, gu * u + gv * v, bu * u)):
        rgb[:, :, i] = np.clip((luma + chroma) >> 14, 0, 255)
    return rgb


def profile(frame):
    fmt = frame.format.name
    if (
        fmt not in {"yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p"}
        or frame.colorspace not in (1, 2, 5, 6)
        or frame.color_range not in (0, 1, 2)
    ):
        return (fmt, int(frame.colorspace), int(frame.color_range), "native-rgb")
    matrix = "709" if frame.colorspace == 1 else "601"
    full = frame.color_range == 2 or fmt.startswith("yuvj")
    return (fmt, matrix, full, CONVERSION)


class Decoder:
    def __init__(self):
        self.profile = None
        self.rgb = hashlib.sha256()
        self.frames: list[str] = []

    def unpack(self, frame):
        fmt = profile(frame)
        if self.profile is not None and fmt != self.profile:
            raise ValueError("短片中途变更色彩格式，请先统一编码")
        self.profile = fmt
        if fmt[-1] == CONVERSION:
            # Never hash the stride padding. Different platforms align it differently.
            planes = [
                np.frombuffer(p, np.uint8, count=p.height * p.line_size).reshape(
                    p.height, p.line_size
                )[:, : p.width]
                for p in frame.planes
            ]
            y, u, v = planes
            result = convert(y, u, v, fmt[1], fmt[2])
        else:
            result = frame.to_ndarray(format="rgb24")
        buf = result.tobytes()
        self.frames.append(hashlib.sha256(buf).hexdigest())
        self.rgb.update(buf)
        return buf

    def receipt(self):
        return dict(profile=self.profile, sha256=self.rgb.hexdigest(), frames=self.frames)


def verify(frames, video):
    raster = video.get("raster")
    if (
        not raster
        or len(frames) != len(raster["frames"])
        or hashlib.sha256(frames).hexdigest() != raster["sha256"]
        or any(
            hashlib.sha256(frame).hexdigest() != digest
            for frame, digest in zip(frames, raster["frames"], strict=True)
        )
    ):
        raise ValueError("原片解码像素与逐帧回执不一致，请重新解码")
