"""先查音视频轨边界。macOS 可额外比对单人唇部开合与声音能量节奏。"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from array import array
from pathlib import Path
from statistics import correlation, pstdev
from tempfile import TemporaryDirectory

from config import FFMPEG_BIN


def rhythm(lips, energy, *, hz=12):
    """按同一批有效嘴形比对正负半秒。24 Hz 另验远峰差，避免相邻帧削弱同一宽峰。"""
    size = min(len(lips), len(energy))
    radius = hz//2
    usable = [i for i in range(radius, size-radius) if 0 <= lips[i] <= 1.5]
    result = {"visible": sum(0 <= v <= 1.5 for v in lips), "samples": len(lips), "hz": hz}
    if len(usable) < max(24, round(1.4*hz)) or len(usable) < len(lips)*.45:
        return result
    mouth = [lips[i] for i in usable]
    if pstdev(mouth) < .035:
        return result
    scores = {}
    for delay in range(-radius, radius+1):
        sound = [energy[i+delay] for i in usable]
        if pstdev(sound) < 1.5:
            return result
        scores[delay] = correlation(mouth, sound)
    best = max(scores, key=scores.__getitem__)
    margin = scores[best] - max(s for k, s in scores.items() if abs(k-best) >= hz//6)
    result.update(correlation=round(scores[best], 3), margin=round(margin, 3),
                  start_ms=round(1000*usable[0]/hz), end_ms=round(1000*(usable[-1]+1)/hz))
    if scores[best] >= .60 and margin >= .10 and abs(best) < radius:
        result["lag_ms"] = round(best * 1000 / hz)
    return result


def lip_probe(path, demuxer, interval=None):
    if sys.platform != "darwin" or not shutil.which("swift") or not shutil.which("xcode-select"):
        return {}
    if subprocess.run(["xcode-select", "-p"], capture_output=True, timeout=3).returncode:
        return {}
    with TemporaryDirectory(prefix="fv-shot-lips-") as folder:
        seek = ["-ss", str(interval[0]/1000), "-t", str((interval[1]-interval[0])/1000)] if interval else []
        cmd = [FFMPEG_BIN, "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "1",
               "-protocol_whitelist", "file", "-f", demuxer, *seek, "-i", str(path),
               "-map", "0:v:0", "-vf", "fps=24,scale=672:672:force_original_aspect_ratio=decrease",
               "-frames:v", "288", "-q:v", "2", str(Path(folder)/"%04d.jpg"),
               "-map", "0:a:0", "-t", "12", "-ac", "1", "-ar", "24000",
               "-af", "highpass=f=140,lowpass=f=3800", "-f", "s16le", "pipe:1"]
        raw = subprocess.run(cmd, check=True, timeout=20, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        levels = array("h", raw.stdout)
        energy = [10*math.log10(1+sum(v*v for v in levels[i:i+1000])/1000)
                  for i in range(0, len(levels)-999, 1000)]
        script = Path(__file__).with_name("shot_lips.swift")
        points = subprocess.run(["swift", str(script), folder], check=True, timeout=30,
                                capture_output=True, text=True)
        return rhythm([float(x) for x in points.stdout.split()], energy, hz=24)


def check(info, path, demuxer, expect_audio, *, interval=None):
    if not info["has_audio"]:
        return (dict(state="risk", evidence="音画工作流缺少音轨，请检查解码与封装")
                if expect_audio else dict(state="na", evidence="无音轨，跳过音画比对"))
    v, a = info.get("video_start_time_ms"), info.get("audio_start_time_ms")
    vl, al = info.get("video_duration_ms"), info.get("audio_duration_ms")
    if v is None or a is None:
        return dict(state="unclear", evidence="轨道起点缺失，请人工听看")
    start = a-v
    end = start+al-vl if al and vl else None
    note = f"声音相对画面起点 {start:+} ms" + (f"，终点 {end:+} ms" if end is not None else "，终点未知")
    result = dict(start_delta_ms=start, end_delta_ms=end)
    if abs(start) >= 120 or end is not None and abs(end) >= 250:
        return dict(**result, state="risk", evidence=note+"。检查首尾及混音偏移")
    try:
        beat = lip_probe(path, demuxer, interval) if interval else lip_probe(path, demuxer)
    except (OSError, ValueError, subprocess.SubprocessError):
        beat = {}
    lag = beat.get("lag_ms")
    if lag is None:
        hint = "唇动与声音节奏证据不足" if beat else "未测唇动"
        return dict(**result, state="unclear", rhythm=beat, evidence=f"{note}。{hint}，请人工听看")
    lag += start
    offset = interval[0] if interval else 0
    result.update(start_ms=offset+beat.get("start_ms", 0), end_ms=offset+(beat.get("end_ms") or vl or 0), lag_ms=lag)
    return dict(**result, state="risk" if abs(lag) >= 250 else "clear", rhythm=beat,
                evidence=f"{note}。声音相对唇动约 {lag:+} ms，节奏相关 {beat['correlation']:.2f}，"
                         f"有效唇形 {beat['visible']}/{beat['samples']} 帧。仅作节奏提示，请听看对白")
