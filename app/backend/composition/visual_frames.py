"""整帧和局部共用的原片取帧，坐标采用左上、右下边界的千分比。"""
from __future__ import annotations

import base64
import subprocess
from pathlib import Path

from config import FFMPEG_BIN
from services.asset_vision_transport import _remaining

from .frame_seek import seek_window
from .service import CompositionConflict, CompositionInvalid


def valid_box(box):
    if len(box) != 4 or not all(type(n) is int and 0 <= n <= 1000 for n in box):
        return False
    x0, y0, x1, y1 = box
    return min(x1-x0, y1-y0) >= 60


def extract_frame(path: Path, ms: int, deadline: float, box=None) -> str:
    seek, frame_filter = seek_window(ms)
    if box is not None:
        # 依据实际解码帧的边界裁切，不能先将整幅压到 640 再放大。
        if not valid_box(box):
            raise CompositionInvalid("选框超出画面或过小，宽高至少为画面的 6%")
        x0, y0, x1, y1 = box
        x, y = f"floor(iw*{x0}/1000)", f"floor(ih*{y0}/1000)"
        frame_filter += (f",crop=w=floor(iw*{x1}/1000)-{x}:h=floor(ih*{y1}/1000)-{y}"
                         f":x={x}:y={y}:exact=1")
    cmd = [FFMPEG_BIN, "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
           "-ss", f"{seek/1000:.3f}", "-t", "0.250", "-protocol_whitelist", "file", "-f",
           "matroska" if path.suffix.lower() in (".mkv", ".webm") else "mov", "-i", str(path),
           "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-map_metadata", "-1", "-vf",
           frame_filter + ",scale=w='min(640,iw)':h='min(640,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
           "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1"]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=_remaining(deadline, 12))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CompositionConflict("视觉检查取帧失败，请检查本机 FFmpeg 和成片文件") from exc
    data = proc.stdout
    if proc.returncode or len(data) > 1_000_000 or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise CompositionConflict(f"未能读取第 {ms} 毫秒的画面，请检查成片")
    return base64.b64encode(data).decode("ascii")
