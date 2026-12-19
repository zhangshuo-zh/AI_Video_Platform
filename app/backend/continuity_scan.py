"""在原片帧序内定位突变又返回的区域。保留两端正常锚帧供局部返工。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from config import FFMPEG_BIN

SIZE = 16*9*3
LIMIT = 4096


def _delta(a, b):
    return sum(abs(x-y) for x, y in zip(a, b, strict=True))/SIZE


def windows(data: bytes, fps: float) -> list[dict]:
    frames = [data[i:i+SIZE] for i in range(0, len(data), SIZE)]
    cuts = [i for i in range(1, len(frames)) if _delta(frames[i-1], frames[i]) >= 38]
    results: list[dict] = []
    for left, right in zip(cuts, cuts[1:]):
        # 至少两帧，一帧白闪交由单镜质检。两次切点之间必须显著偏离两侧。
        if right-left < 2 or right-left > 4*fps:
            continue
        outer = _delta(frames[left-1], frames[right])
        inner = frames[(right+left)//2]
        contrast = min(_delta(frames[left-1], inner), _delta(frames[right], inner))
        if contrast < 35 or outer > .65*contrast:
            continue
        results.append(interval(left-1, right+1, fps) | {
            "first_changed": left, "last_changed": right-1, "kind": "insert",
            "evidence": f"第 {left+1}–{right} 帧画面突变后回到原场景，请排除有意插镜"})
    return results[:8]


def interval(first, end, fps):
    return dict(start_frame=first, end_frame=end, start_ms=round(1000*first/fps), end_ms=round(1000*end/fps))


def scan(path: Path, info: dict) -> list[dict] | None:
    fps, count = info.get("fps"), info.get("frames")
    if not fps or not count or count > LIMIT or not 1 <= fps <= 120:
        return None
    cmd = [FFMPEG_BIN, "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "1",
           "-protocol_whitelist", "file", "-f", "matroska" if path.suffix.lower() in (".webm", ".mkv") else "mov",
           "-i", str(path), "-map", "0:v:0", "-an", "-sn", "-vf", "scale=16:9:flags=area,format=rgb24",
           "-fps_mode", "passthrough", "-frames:v", str(LIMIT+1), "-f", "rawvideo", "pipe:1"]
    data = subprocess.run(cmd, check=True, timeout=22, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    if len(data) != count*SIZE:
        return None
    return windows(data, fps)
