"""用原帧时间寻找大面积亮暗突变并迅速回跳，排除单向切镜和小范围光效。"""
from __future__ import annotations

import re
import subprocess
from tempfile import TemporaryFile

from config import FFMPEG_BIN

PIXELS = 24*14
LIMIT = 4096


def flashes(frames, times):
    windows: list[tuple[int, int]] = []
    previous = None
    for i in range(1, len(frames)):
        delta = [b-a for a, b in zip(frames[i-1], frames[i], strict=True)]
        mean = sum(delta)/PIXELS
        if abs(mean) < 22:
            continue
        sign = 1 if mean > 0 else -1
        if sum(d*sign >= 16 for d in delta) < PIXELS*.65:
            continue
        if previous:
            pos, direction = previous
            if sign != direction and 0 < times[i]-times[pos] <= 180:
                windows.append((times[pos-1], times[i]))
        previous = i, sign
    return windows


def check(path, demuxer, info):
    cmd = [FFMPEG_BIN, "-nostdin", "-hide_banner", "-nostats", "-threads", "2", "-filter_threads", "1",
           "-protocol_whitelist", "file", "-f", demuxer, "-i", str(path), "-map", "0:v:0", "-an", "-sn",
           "-vf", "scale=24:14:flags=area,format=gray,showinfo", "-fps_mode", "passthrough",
           "-frames:v", str(LIMIT+1), "-t", "91", "-f", "rawvideo", "pipe:1"]
    with TemporaryFile() as log:
        data = subprocess.run(cmd, timeout=30, check=True, stderr=log, stdout=subprocess.PIPE).stdout
        log.seek(0)
        stamps = [round(float(m[1])*1000) for line in log if
                  (m := re.search(rb"showinfo.*?\bn:\s*\d+.*?pts_time:\s*([^\s]+)", line))]
    if len(stamps) < 3 or len(data) != len(stamps)*PIXELS or any(
            b <= a for a, b in zip(stamps, stamps[1:])):
        return dict(state="unclear", evidence="帧数或时间戳不足，无法判断闪烁")
    times = [t-stamps[0] for t in stamps]
    incomplete = (len(times) > LIMIT or (info.get("frames") or 0) > len(times)
                  or (info.get("video_duration_ms") or info.get("duration_ms") or 0) > 91000)
    spans = flashes([data[i:i+PIXELS] for i in range(0, len(data), PIXELS)], times)
    result: dict = dict(frames=len(times), events=len(spans), partial=incomplete)
    if spans:
        result.update(state="risk", windows_ms=spans[:12], start_ms=max(0, spans[0][0]-150),
                      end_ms=min(times[-1], spans[0][1]+250),
                      recurrent=len(spans) >= 3 and spans[-1][1]-spans[0][0] >= 500,
                      evidence=f"{len(times)} 帧内有 {len(spans)} 次大面积亮暗回跳，请核实闪电或特效")
    elif incomplete:
        result.update(state="unclear", evidence=f"只读到前 {len(times)} 帧，未覆盖全片")
    else:
        result.update(state="clear", evidence=f"逐帧检查 {len(times)} 帧，未见大面积亮暗回跳")
    return result
