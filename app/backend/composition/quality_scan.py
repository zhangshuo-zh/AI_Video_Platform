"""本机 FFmpeg 全片解码，一次扫描同时取画面区间、静音和样本电平。"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from tempfile import TemporaryFile

from config import FFMPEG_BIN

_NUMBER = r"(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)"
_EVENT = re.compile(r"(black|freeze|silence)_(start|end):\s*" + _NUMBER)
_LEVEL = re.compile(r"(mean|max)_volume:\s*" + _NUMBER + r" dB")


class ScanUnavailable(Exception):
    pass


def intervals(lines, end_ms: int) -> dict:
    starts: dict[str, int] = {}
    events: list[dict] = []
    levels = {}

    def finish(kind, stop):
        start = starts.pop(kind, None)
        if start is not None and stop > start:
            events.append({"kind": kind, "start_ms": start, "end_ms": stop})

    for line in lines:
        if not line.startswith(("[Parsed_", "[blackdetect ", "[freezedetect ", "[silencedetect ", "[volumedetect ")):
            continue
        for kind, edge, seconds in _EVENT.findall(line):
            time = min(end_ms, max(0, round(float(seconds) * 1000)))
            if edge == "start":
                starts[kind] = time
            else:
                finish(kind, time)
        match = _LEVEL.search(line)
        if match:
            levels[match[1] + "_db"] = float(match[2])
    # 停在最后一帧时 freezedetect 不会再输出 freeze_end。
    for kind in list(starts):
        finish(kind, end_ms)
    return {"events": sorted(events, key=lambda event: event["start_ms"]), **levels}


def scan(path: Path, info: dict) -> dict:
    cmd = [FFMPEG_BIN, "-hide_banner", "-nostdin", "-nostats", "-xerror",
           "-progress", "pipe:1", "-filter_threads", "2", "-threads", "2",
           "-protocol_whitelist", "file", "-f", "mov", "-i", str(path),
           "-map_metadata", "-1", "-map", "0:v:0", "-fps_mode", "passthrough",
           "-vf", "blackdetect=d=0.25:pix_th=0.05:pic_th=0.98,freezedetect=n=-50dB:d=1.5"]
    if info["has_audio"]:
        cmd += ["-map", "0:a:0", "-af", "silencedetect=n=-50dB:d=2,volumedetect"]
    cmd += ["-f", "null", "-"]
    with TemporaryFile() as log:
        try:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=log, timeout=180, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ScanUnavailable("全片检查超过 180 秒，请稍后重试") from exc
        except OSError as exc:
            raise ScanUnavailable("无法启动 FFmpeg，请检查本机配置") from exc
        log.seek(0)
        if result.returncode:
            error = log.read(65536)
            if b"No such filter" in error or b"Option not found" in error:
                raise ScanUnavailable("本机 FFmpeg 缺少质检所需的滤镜或参数")
            return {"decoded": False, "events": []}
        fields = dict(pair.split("=", 1) for pair in result.stdout.decode("ascii", "replace").splitlines()
                      if "=" in pair)
        frames = int(fields.get("frame") or 0)
        if not frames or fields.get("progress") != "end":
            return {"decoded": False, "events": []}
        data = intervals((line.decode("utf-8", "replace") for line in log),
                         info.get("video_duration_ms") or info["duration_ms"])
        if info["has_audio"] and ("mean_db" not in data or "max_db" not in data):
            raise ScanUnavailable("未取得音频电平，请确认 FFmpeg 能完整读取音轨")
        return {**data, "decoded": True, "decoded_frames": frames}
