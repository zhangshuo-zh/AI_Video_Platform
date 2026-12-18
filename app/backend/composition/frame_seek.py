"""播放器与 FFmpeg 统一取时间点之前的最近一帧，只反转末端小段。"""


def seek_window(point_ms: int) -> tuple[int, str]:
    seek_ms = max(0, point_ms - 200)
    return seek_ms, f"select='lte(t,{(point_ms - seek_ms) / 1000:.3f})',reverse"
