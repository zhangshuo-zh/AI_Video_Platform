"""按帧界校验闭合的 H.264 镜头。只读包与时间戳，不解码或重新压制已有画面。"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from config import FFPROBE_BIN

Execute = Callable[[list[str], str], str]


class UnsafeCut(ValueError):
    """无法证明可以无损复用，改用本次冻结时间线全量渲染。"""


@dataclass(frozen=True)
class PacketIndex:
    codec: str
    video: list[str]
    audio: str | None


def probe(path: Path, frames: list[int], fps: int, temp: Path, execute: Execute) -> PacketIndex:
    """逐镜摘要包含包顺序、相对展示时间和包内容，内存只保留一镜的时间戳。"""
    report = temp / (path.name + ".packets")
    execute([FFPROBE_BIN, "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
             "-show_data_hash", "sha256", "-show_entries",
             "stream=index,codec_name,time_base,extradata_hash:packet=stream_index,pts,dts,duration,flags,data_hash",
             "-of", "compact", "-o", str(report), str(path)], "核验逐镜编码与时间戳")
    chunks: list[str] = []
    stamps: set[int] = set()
    video = hashlib.sha256()
    audio = hashlib.sha256()
    has_audio = False
    codec = ""
    time_base = None
    unit = delay = count = start = 0
    with report.open(encoding="utf-8") as src:
        for line in src:
            if line.startswith("packet|stream_index=1|"):
                has_audio = True
                audio.update(line.encode())
                continue
            fields = dict(x.split("=", 1) for x in line.strip().split("|") if "=" in x)
            if line.startswith("stream|"):
                if fields.get("index") == "0" and fields["codec_name"] == "h264":
                    codec = fields["extradata_hash"]
                    time_base = Fraction(fields["time_base"])
                elif fields.get("index") == "1" and fields["codec_name"] == "aac":
                    audio.update(line.encode())
                else:
                    raise UnsafeCut("轨道格式变化")
                continue
            if not line.startswith("packet|"):
                continue
            pts, dts, duration = (int(fields[key]) for key in ("pts", "dts", "duration"))
            if not count:
                unit, delay = duration, -dts
            if (fields["stream_index"] != "0" or unit <= 0 or duration != unit or pts % unit
                    or dts != count * unit - delay or len(chunks) >= len(frames)):
                raise UnsafeCut("帧数或解码时钟不连续")
            size = frames[len(chunks)]
            offset = pts // unit - start
            if count == start and (offset or "K" not in fields["flags"]):
                raise UnsafeCut("镜头起点不是独立关键帧")
            if offset < 0 or offset >= size or offset in stamps:
                raise UnsafeCut("存在跨切点引用或显示时间重叠")
            stamps.add(offset)
            video.update(f"{offset}:{fields['data_hash']}".encode())
            count += 1
            if count == start + size:
                chunks.append(video.hexdigest())
                start = count
                stamps.clear()
                video = hashlib.sha256()
    if not codec or not time_base or time_base * unit * fps != 1 or len(chunks) != len(frames):
        raise UnsafeCut("帧率或时长不匹配")
    return PacketIndex(codec, chunks, audio.hexdigest() if has_audio else None)
